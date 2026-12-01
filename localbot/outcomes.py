"""Prospective OHLC signal outcomes from exact closed market bars."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
from decimal import Decimal,InvalidOperation
from hashlib import sha256
from pathlib import Path
from time import sleep
import json,secrets
from .gale_plan import plan
from .telegram_language import DEFAULT_LANGUAGE, telegram_language, telegram_words
from .entry_stability import entry_recheck

TERMINAL={'WIN','LOSS','DRAW','UNKNOWN'}
OUTCOME_CAPTURE_GRACE=timedelta(seconds=30)
OUTCOME_REVIEW_INTERVAL=timedelta(minutes=5)
OUTCOME_REVIEW_LIMIT=10
CYCLE_STATES={'READY','GALE_0_ACTIVE','GALE_1_WAITING','GALE_1_ACTIVE','GALE_2_WAITING','GALE_2_ACTIVE','RESOLVED_WIN','RESOLVED_LOSS','UNRESOLVED'}

def get_cycle_state(row, now):
    if not row or row.get('manually_resolved'):
        return 'READY'
    st = row.get('state')
    if st == 'WIN':
        return 'RESOLVED_WIN'
    if st == 'LOSS':
        return 'RESOLVED_LOSS'
    if st in ('UNKNOWN', 'DRAW'):
        return 'UNRESOLVED'
    stages = row.get('stages', [])
    if not stages:
        return 'READY'
    s0 = stages[0]
    t0_end = datetime.fromisoformat(s0['expiry_at'])
    if s0['state'] == 'PENDING':
        return 'GALE_0_ACTIVE' if now < t0_end else 'GALE_1_WAITING'
    if s0['state'] == 'WIN':
        return 'RESOLVED_WIN'
    if s0['state'] in ('UNKNOWN', 'DRAW'):
        return 'UNRESOLVED'
    if len(stages) > 1:
        s1 = stages[1]
        t1_start = datetime.fromisoformat(s1['entry_at'])
        t1_end = datetime.fromisoformat(s1['expiry_at'])
        if s1['state'] == 'PENDING':
            if now < t1_start:
                return 'GALE_1_WAITING'
            if now < t1_end:
                return 'GALE_1_ACTIVE'
            return 'GALE_2_WAITING' if len(stages)>2 else 'GALE_1_WAITING'
        if s1['state'] == 'WIN':
            return 'RESOLVED_WIN'
        if s1['state'] in ('UNKNOWN', 'DRAW'):
            return 'UNRESOLVED'
        if len(stages)==2 and s1['state']=='LOSS':
            return 'RESOLVED_LOSS'
        if len(stages) > 2:
            s2 = stages[2]
            t2_start = datetime.fromisoformat(s2['entry_at'])
            if s2['state'] == 'PENDING':
                return 'GALE_2_ACTIVE' if now >= t2_start else 'GALE_2_WAITING'
            if s2['state'] == 'WIN':
                return 'RESOLVED_WIN'
            if s2['state'] == 'LOSS':
                return 'RESOLVED_LOSS'
            if s2['state'] in ('UNKNOWN', 'DRAW'):
                return 'UNRESOLVED'
    return 'UNRESOLVED'

class OutcomeBook:
    def __init__(self,root,*,broker_history_only=False):
        self.path=Path(root)/'outcomes.json';self.rows=[];self.batch=None;self.error=None
        self.broker_history_only=broker_history_only
        self._review_identity=None
        self._outcome_review=None
        if self.path.exists():
            try:
                v=json.loads(self.path.read_text(encoding='utf-8'))
                if v.get('version')!=1 or not isinstance(v['rows'],list) or len(v['rows'])>1000:raise ValueError()
                self.rows=v['rows'];self.batch=v['batch']
                for row in self.rows:
                    row.setdefault('channel_message_id',None);row.setdefault('channel_chat_id',None)
                    row.setdefault('channel_annotation_state','not_mirrored');row.setdefault('channel_annotated_version',None)
                if self.batch and self.batch.get('state')=='complete':self.batch.setdefault('pause_consumed',True)
            except (OSError,ValueError,KeyError,TypeError):self.error='outcome_storage_invalid'

    def review_recent(self, now, profile_id, bot_id):
        identity=(profile_id,bot_id)
        review=self._outcome_review
        if (review and self._review_identity==identity
                and timedelta(0)<=now-review['checked_at']<OUTCOME_REVIEW_INTERVAL):
            return review
        rows=[row for row in reversed(self.rows)
              if row.get('profile_id')==profile_id and row.get('bot_id')==bot_id and row.get('message_id')]
        recent=rows[:OUTCOME_REVIEW_LIMIT]
        confirmed_both=0
        awaiting_edits=0
        for row in recent:
            annotation=self.annotation(row)
            if not annotation:
                continue
            version=sha256(annotation.encode()).hexdigest()
            primary_done=(row.get('annotation_state')=='entry_cancelled' or row.get('annotated_version')==version)
            channel_done=(row.get('channel_annotation_state')=='entry_cancelled'
                          or row.get('channel_annotated_version')==version)
            if row.get('channel_message_id') and primary_done and channel_done:
                confirmed_both+=1
            if not primary_done or (row.get('channel_message_id') and not channel_done):
                awaiting_edits+=1
        self._review_identity=identity
        self._outcome_review={
            'checked_at':now,'recent_ids':frozenset(row['id'] for row in recent),
            'archive_ids':frozenset(row['id'] for row in rows
                if row['state']=='UNKNOWN' or row['state']=='PENDING' and row.get('history_recovery')),
            'status':{'checked_at':now.isoformat(),'interval_seconds':int(OUTCOME_REVIEW_INTERVAL.total_seconds()),
                      'limit':OUTCOME_REVIEW_LIMIT,'checked':len(recent),
                      'unknown':sum(row['state']=='UNKNOWN' for row in recent),
                      'confirmed_both':confirmed_both,'awaiting_edits':awaiting_edits},
        }
        return self._outcome_review

    def outcome_review_status(self, profile_id, bot_id):
        if self._outcome_review and self._review_identity==(profile_id,bot_id):
            return dict(self._outcome_review['status'])
        return None

    def save(self):
        if self.error:raise ValueError(self.error)
        self.path.parent.mkdir(parents=True,exist_ok=True);temp=self.path.with_suffix('.tmp')
        temp.write_text(json.dumps({'version':1,'rows':self.rows,'batch':self.batch},ensure_ascii=False,allow_nan=False),encoding='utf-8')
        for delay in (.04,.08,.16):
            try:
                temp.replace(self.path)
                return
            except PermissionError:
                sleep(delay)
        temp.replace(self.path)
    def arm(self,now,limit=10,payout='0.80',pause_after=True):
        if self.batch and self.batch['state'] in ('collecting','settling'):raise ValueError('outcome_batch_running')
        if type(limit) is not int or not 1<=limit<=100 or type(pause_after) is not bool:raise ValueError('outcome_invalid_batch')
        try:p=Decimal(str(payout))
        except InvalidOperation:raise ValueError('outcome_invalid_batch') from None
        if not p.is_finite() or not 0<p<=1:raise ValueError('outcome_invalid_batch')
        self.batch={'id':secrets.token_hex(12),'started_at':now.isoformat(),'limit':limit,'payout':str(p),'pause_after':pause_after,'pause_consumed':False,'state':'collecting','ids':[]};self.save();return self.public()
    def add(self,snapshot,message_id,profile_id,bot_id,text,photo,markup,now,delivery_session_id=None,*,channel_message_id=None,channel_chat_id=None,recipient_chat_id=None,radar_review=None,channel_delivery=None,receipt_times=None,language=DEFAULT_LANGUAGE):
        if snapshot['decision']['vote'] not in ('UP','DOWN') or type(message_id) is not int or message_id<=0:return
        if (channel_message_id is None)!=(channel_chat_id is None) or channel_message_id is not None and (type(channel_message_id) is not int or channel_message_id<=0 or type(channel_chat_id) is not int or channel_chat_id>=0):raise ValueError('outcome_invalid_channel_receipt')
        if any(r['signal_id']==snapshot['signal_id'] and r['profile_id']==profile_id for r in self.rows):return
        entry=snapshot.get('planned_entry_at',snapshot['available_at']);duration=snapshot.get('alert_policy',{}).get('duration_seconds',snapshot['assumptions']['step_seconds'])
        stages=plan(datetime.fromisoformat(entry),duration,snapshot['decision']['vote'])
        batch=self.batch if not delivery_session_id and self.batch and self.batch['state']=='collecting' and len(self.batch['ids'])<self.batch['limit'] else None
        row={'id':secrets.token_hex(12),'signal_id':snapshot['signal_id'],'asset':snapshot['asset'],'vote':snapshot['decision']['vote'],'accepted_at':now.isoformat(),'entry_at':entry,'duration_seconds':duration,'source_sha256':snapshot.get('data',{}).get('sha256'),'source_kind':snapshot.get('data',{}).get('kind'),'profile_id':profile_id,'bot_id':bot_id,'message_id':message_id,'channel_message_id':channel_message_id,'channel_chat_id':channel_chat_id,'caption':text,'photo':bool(photo),'markup':markup,'batch_id':batch['id'] if batch else None,'payout_assumption':batch['payout'] if batch else '.80','base_stake_units':'1','state':'PENDING','stages':[dict(s,state='PENDING') for s in stages],'net_units':'0','annotation_state':'pending','annotated_version':None,'channel_annotation_state':'pending' if channel_message_id else 'not_mirrored','channel_annotated_version':None,'basis':'OBSERVED_OHLC_PROXY_NOT_BROKER_FILLS','execution_enabled':False}
        row['telegram_language']=telegram_language(language)
        self.rows.append(row)
        if receipt_times:
            row.update(bot_accepted_at=receipt_times.get('bot_accepted_at'),
                       channel_accepted_at=receipt_times.get('channel_accepted_at'))
        if channel_delivery:
            row['channel_delivery']=dict(channel_delivery)
        source_binding=snapshot.get('data',{}).get('workspace_binding') or {}
        row.update(policy=deepcopy(snapshot.get('alert_policy',{})),source_available_at=snapshot['available_at'],
                   delivery_session_id=delivery_session_id,source_account_mode=source_binding.get('account_mode','demo'),
                   source_page_origin=source_binding.get('page_origin'),recipient_chat_id=recipient_chat_id,
                   source_scope=source_binding.get('source_scope'),
                   cycle_state='GALE_0_ACTIVE',manually_resolved=False)
        strategy = snapshot.get('strategy_source') or {}
        if strategy:
            row['strategy_origin'] = {key: strategy[key] for key in
                                      ('engine', 'version', 'pipeline_version', 'strategy') if key in strategy}
            row['strategy_origin']['chart_period_seconds'] = snapshot['assumptions']['step_seconds']
        if row['source_scope']=='radar' and radar_review:
            row['radar_review']=dict(radar_review)
        if snapshot.get('entry_stability_study'):
            row['entry_stability_study']=deepcopy(snapshot['entry_stability_study'])
        if snapshot.get('entry_guard_version'):
            row['entry_guard_version']=snapshot['entry_guard_version']
        if snapshot.get('session_program'):
            row['session_program']=deepcopy(snapshot['session_program'])
        if snapshot.get('direct_quality_study'):
            row['direct_quality_study']=deepcopy(snapshot['direct_quality_study'])
        context = (snapshot['decision'].get('evidence') or {}).get('manual_candle_context')
        if context:
            row['manual_candle_context'] = deepcopy(context)
        if batch:
            batch['ids'].append(row['id'])
            if len(batch['ids'])>=batch['limit']:batch['state']='settling'
        # Never evict an unresolved record.
        if len(self.rows)>1000:
            old=next((r for r in self.rows if r['state'] in TERMINAL and r['batch_id']!=(self.batch or {}).get('id')),None)
            if old:self.rows.remove(old)
        self.save()
    def should_pause(self):
        if self.batch and self.batch['pause_after'] and not self.batch.get('pause_consumed',False) and len(self.batch['ids'])>=self.batch['limit']:
            self.batch['pause_consumed']=True;self.save();return True
        return False

    def radar_comparison(self,version):
        cohorts={'current':[],'proposed':[]}
        contexts={}
        for row in self.rows:
            review=row.get('radar_review') or {}
            if row.get('source_scope')!='radar' or review.get('version')!=version:
                continue
            stage=row['stages'][0]['state']
            context=(review.get('timeframes') or {}).get('300') or {}
            key=context.get('relation') or context.get('state') or 'unavailable'
            contexts.setdefault(key,[]).append(stage)
            cohorts['current'].append(stage)
            if review.get('selected') is True:cohorts['proposed'].append(stage)
        report={}
        def tally(stages):
            return {'signals':len(stages),**{state.lower():stages.count(state)
                    for state in ('WIN','LOSS','DRAW','PENDING','UNKNOWN')}}
        for name,stages in cohorts.items():report[name]=tally(stages)
        return {'version':version,'mode':'shadow','basis':'accepted_radar_alerts_direct_only',
                'five_minute_contexts':{key:tally(values) for key,values in contexts.items()},**report}

    def signal_window(self, profile_id, bot_id, now, delivery_session_id=None, *, exclude_radar=False):
        """Gate the current session's GALE cycle without erasing older unknown outcomes."""
        blocker=None
        for row in reversed(self.rows):
            if row['profile_id']!=profile_id or row['bot_id']!=bot_id or not row.get('stages'):
                continue
            if exclude_radar and row.get('source_scope')=='radar':
                continue
            if delivery_session_id is not None and row.get('delivery_session_id')!=delivery_session_id:
                continue
            if row.get('manually_resolved'):
                continue
            c_state=get_cycle_state(row,now)
            if c_state in ('RESOLVED_WIN','RESOLVED_LOSS'):
                if c_state=='RESOLVED_WIN' and row['stages'][0]['state']=='WIN':
                    cooldown=datetime.fromisoformat(row['stages'][0]['expiry_at'])+timedelta(seconds=60)
                    if now<cooldown:
                        return {'state':'alert_post_win_cooldown','cycle_state':c_state,
                                'asset':row['asset'],'signal_id':row['signal_id'],
                                'cycle_id':row['id'],'until':cooldown.isoformat()}
                continue
            final_end=datetime.fromisoformat(row['stages'][-1]['expiry_at'])
            if c_state=='UNRESOLVED' or row['state'] in ('UNKNOWN','DRAW'):
                # No leg can still be open after the final expiry and the same
                # 120-second missing-bar grace used by advance(). Preserve the
                # UNKNOWN/DRAW ledger state; only release the signal schedule.
                if now<final_end+timedelta(seconds=120):
                    return {'state':'alert_outcome_unresolved','cycle_state':'UNRESOLVED',
                            'asset':row['asset'],'signal_id':row['signal_id'],'cycle_id':row['id'],
                            'until':(final_end+timedelta(seconds=120)).isoformat(),'outcome':row['state']}
                continue
            initial=row['stages'][0]
            direct_end=datetime.fromisoformat(initial['expiry_at'])
            if now>=final_end:
                continue
            waiting_direct=now<direct_end
            deadline=initial['expiry_at'] if waiting_direct else row['stages'][-1]['expiry_at']
            if blocker is None or deadline>blocker['until']:
                stage_idx=0 if waiting_direct else (1 if c_state in ('GALE_1_WAITING','GALE_1_ACTIVE') else 2)
                blocker={'state':'alert_waiting_direct' if waiting_direct else 'alert_waiting_gale',
                         'cycle_state':c_state,'asset':row['asset'],'until':deadline,
                         'stage':stage_idx,'signal_id':row['signal_id'],'cycle_id':row['id']}
        return blocker

    def chart_signal_entry(self, profile_id, bot_id, session_id, chart, asset, now):
        for row in reversed(self.rows):
            if (row.get('asset')!=asset or row.get('profile_id')!=profile_id
                    or row.get('bot_id')!=bot_id or row.get('delivery_session_id')!=session_id
                    or row.get('source_account_mode')!=chart['account_mode']
                    or row.get('source_page_origin')!=chart['page_origin']
                    or row.get('manually_resolved') or row.get('state')!='PENDING'
                    or type(row.get('message_id')) is not int or row['message_id']<=0):
                continue
            try:
                accepted=datetime.fromisoformat(row['accepted_at'])
                entry=datetime.fromisoformat(row['entry_at'])
                if accepted<=now<entry:
                    return entry.timestamp()
            except (KeyError,TypeError,ValueError):
                continue
        return None

    def chart_outcome_hold(self, profile_id, bot_id, session_id, chart, asset, now):
        """Retain a foreground pair through the first still-pending candle."""
        for row in reversed(self.rows):
            if (row.get('source_scope') is not None or row.get('source_kind')!='quotex-browser-observed'
                    or row.get('asset')!=asset or row.get('profile_id')!=profile_id
                    or row.get('bot_id')!=bot_id or row.get('delivery_session_id')!=session_id
                    or row.get('source_account_mode')!=chart.get('account_mode')
                    or row.get('source_page_origin')!=chart.get('page_origin')
                    or row.get('manually_resolved') or row.get('state')!='PENDING'
                    or type(row.get('message_id')) is not int or row['message_id']<=0):
                continue
            stage=next((s for s in row.get('stages',()) if s.get('state')=='PENDING'),None)
            if not stage:
                continue
            try:
                accepted=datetime.fromisoformat(row['accepted_at'])
                deadline=datetime.fromisoformat(stage['expiry_at'])+OUTCOME_CAPTURE_GRACE
                if accepted<=now<deadline:
                    return deadline.timestamp()
            except (KeyError,TypeError,ValueError):
                continue
        return None

    def radar_chart_candidate(self, profile_id, bot_id, session_id, chart, policy, now):
        watchlist=policy.get('watchlist') or ['*']
        for row in reversed(self.rows):
            if (row.get('source_scope')!='radar' or row.get('profile_id')!=profile_id
                    or row.get('bot_id')!=bot_id or row.get('delivery_session_id')!=session_id
                    or row.get('source_account_mode')!=chart['account_mode']
                    or row.get('source_page_origin')!=chart['page_origin']
                    or row.get('duration_seconds')!=policy['duration_seconds']
                    or row.get('manually_resolved') or row.get('state')!='PENDING'
                    or type(row.get('message_id')) is not int or row['message_id']<=0
                    or (watchlist!=['*'] and row['asset'] not in watchlist)):
                continue
            try:
                entry=datetime.fromisoformat(row['entry_at'])
                available=datetime.fromisoformat(row.get('source_available_at') or row['entry_at'])
                accepted=datetime.fromisoformat(row['accepted_at'])
                deadline=entry if entry>available else min(
                    datetime.fromisoformat(row['stages'][0]['expiry_at']),accepted+timedelta(seconds=15))
                actionable=accepted<=now<deadline
            except (KeyError,IndexError,TypeError,ValueError):
                continue
            if actionable:
                return {'asset':row['asset'],'period_seconds':row['duration_seconds'],
                        'source_close':available.timestamp(),'expires_at':deadline.timestamp()}
        return None

    def resolve_unresolved(self, cycle_id, resolution='RESOLVED_LOSS', note='manual_recovery', operator='owner', now=None):
        row=next((r for r in self.rows if r['id']==cycle_id or r.get('signal_id')==cycle_id),None)
        if not row:raise ValueError('cycle_not_found')
        now_dt=now or datetime.now(timezone.utc)
        c_state=get_cycle_state(row,now_dt)
        if c_state!='UNRESOLVED' and row.get('state') not in ('UNKNOWN','DRAW'):raise ValueError('cycle_not_unresolved')
        if resolution not in ('RESOLVED_LOSS','RESOLVED_WIN','RESOLVED_CANCELLED','LOSS','WIN'):raise ValueError('invalid_resolution')
        norm_res='WIN' if resolution in ('RESOLVED_WIN','WIN') else 'LOSS'
        row['manually_resolved']=True;row['manual_resolution']=norm_res;row['manual_recovery_note']=str(note)[:200]
        row['manual_recovery_by']=str(operator)[:50];row['manual_recovered_at']=now_dt.isoformat();row['state']=norm_res
        for s in row.get('stages',[]):
            if s.get('state')=='PENDING':s['state']='SKIPPED'
        row['cycle_state']='RESOLVED_'+norm_res;self.save();return deepcopy(row)
    @staticmethod
    def bars(view):
        s=view.get('snapshot') or view.get('raw_source') or {};chart=view.get('chart') or {}
        mode=chart.get('account_mode')
        if not (view.get('price_feed_connected') or view.get('raw_price_connected')) or mode not in ('demo','real') or not chart.get('fresh') or s.get('data',{}).get('kind')!='quotex-browser-observed' or s.get('data',{}).get('capture',{}).get('synthetic') is not False:return None
        binding=s.get('data',{}).get('workspace_binding') or {}
        if binding.get('account_mode','demo')!=mode:return None
        period=s.get('assumptions',{}).get('step_seconds')
        if type(period) is not int or period<60 or period%60:return None
        rows=view.get('observed_chart') or s.get('chart',[])
        result={}
        try:
            for b in rows:
                t=datetime.fromisoformat(b['time']);op,hi,lo,cl=[Decimal(str(b[k])) for k in ('open','high','low','close')]
                if t.utcoffset()!=timedelta(0) or t.timestamp()%period or any(not n.is_finite() or n<=0 for n in (op,hi,lo,cl)) or not lo<=min(op,cl)<=max(op,cl)<=hi or t in result:return None
                result[t]={'open':op,'close':cl,'time':t.isoformat()}
            return s['asset'],period,result,s.get('data',{}).get('sha256'),mode,binding.get('page_origin') or chart.get('page_origin'),binding.get('source_scope')
        except (KeyError,ValueError,TypeError,InvalidOperation):return None
    @staticmethod
    def _settle_stage(row,stage,source,needed,now,verified):
        op,cl=source[2][needed[0]]['open'],source[2][needed[-1]]['close']
        outcome='DRAW' if op==cl else 'WIN' if (cl>op)==(row['vote']=='UP') else 'LOSS'
        stake=Decimal(stage['multiplier'])
        net=stake*Decimal(row['payout_assumption']) if outcome=='WIN' else -stake if outcome=='LOSS' else Decimal(0)
        digest=sha256(json.dumps([{**source[2][t],'open':str(source[2][t]['open']),
                                   'close':str(source[2][t]['close'])} for t in needed],sort_keys=True).encode()).hexdigest()
        stage.update(state=outcome,entry_price=str(op),exit_price=str(cl),net_units=str(net),
                     observed_at=now.isoformat(),source_sha256=source[3],bars_sha256=digest)
        if verified:
            stage['settlement_evidence']='broker_closed_history'
        row['net_units']=str(Decimal(row['net_units'])+net)
        return outcome

    def reconcile_history(self,cycle_id,history,now):
        previous=next((row for row in self.rows if row['id']==cycle_id),None)
        if not previous or previous.get('manually_resolved') or previous.get('state') not in TERMINAL:
            raise ValueError('invalid_reconciliation_cycle')
        asset,period,bars,_,mode,origin,scope=history
        duration=previous['duration_seconds']
        if (asset!=previous['asset'] or mode!=previous.get('source_account_mode') or
                origin!=previous.get('source_page_origin') or scope!=previous.get('source_scope') or
                type(period) is not int or period<=0 or duration%period):
            raise ValueError('invalid_reconciliation_history')
        entry=datetime.fromisoformat(previous['entry_at'])
        plan_stages=plan(entry,duration,previous['vote'],legacy=len(previous['stages'])==3)
        last_end=datetime.fromisoformat(plan_stages[-1]['expiry_at'])
        exact=[entry+timedelta(seconds=i*period) for i in range((last_end-entry)//timedelta(seconds=period))]
        if now<last_end or any(t not in bars for t in exact):
            raise ValueError('incomplete_reconciliation_history')
        original=deepcopy(previous)
        corrected={**previous,'stages':plan_stages,'state':'PENDING','net_units':'0'}
        for stage in plan_stages:
            start=datetime.fromisoformat(stage['entry_at'])
            needed=[start+timedelta(seconds=i*period) for i in range(duration//period)]
            outcome=self._settle_stage(corrected,stage,history,needed,now,True)
            if outcome!='LOSS' or stage is plan_stages[-1]:
                corrected['state']=outcome
                break
        for stage in plan_stages:
            stage.setdefault('state','SKIPPED')
        corrected['cycle_state']=get_cycle_state(corrected,now)
        corrected['settlement_reconciliation']={
            'checked_at':now.isoformat(),'previous_state':original['state'],'previous_stages':original['stages'],
        }
        previous.update(corrected)
        try:self.save()
        except (OSError,ValueError):
            previous.clear()
            previous.update(original)
            raise
        return True

    def advance(self,views,now,*,cycle_id=None,history=None):
        sources={}
        if not self.broker_history_only:
            for view in views:
                value=self.bars(view)
                if value:sources[(value[0],value[1],value[4],value[5],value[6])]=value
        if history is not None:
            sources[(history[0],history[1],history[4],history[5],history[6])]=history
        changed=False
        for row in self.rows:
            if cycle_id is not None and row['id']!=cycle_id:continue
            if cycle_id is None:
                recheck=entry_recheck(row,views,now)
                if recheck:
                    row['entry_stability_study']['recheck']=recheck
                    changed=True
            recovering=(history is not None and row['state']=='UNKNOWN' and not row.get('manually_resolved'))
            if row['state'] in TERMINAL and not recovering:continue
            # Only completed source bars; duration must be exactly divisible by period.
            origin=row.get('source_page_origin')
            candidates=sorted((v for (asset,period,mode,page,scope),v in sources.items() if asset==row['asset']
                               and mode==row.get('source_account_mode','demo') and row['duration_seconds']%period==0
                               and (origin is None or origin==page) and scope==row.get('source_scope')),key=lambda v:v[1])
            for stage in row['stages']:
                retrying=recovering and stage['state']=='UNKNOWN' and stage.get('reason')=='missing_exact_completed_bars'
                if stage['state']!='PENDING' and not retrying:continue
                start=datetime.fromisoformat(stage['entry_at']);end=datetime.fromisoformat(stage['expiry_at'])
                if now<end:break
                for source in candidates:
                    period=source[1]
                    needed=[start+timedelta(seconds=i*period) for i in range(row['duration_seconds']//period)]
                    if all(t in source[2] and t+timedelta(seconds=period)<=now for t in needed):break
                else:
                    if cycle_id is not None or now<end+timedelta(seconds=120):break
                    stage.update(state='UNKNOWN',reason='missing_exact_completed_bars');row['state']='UNKNOWN';changed=True;break
                if retrying:
                    recovering=False;row['state']='PENDING';stage.pop('reason',None)
                    row['history_recovery']=True
                    for later in row['stages']:
                        if later['stage']>stage['stage'] and later['state']=='SKIPPED':later['state']='PENDING'
                outcome=self._settle_stage(row,stage,source,needed,now,source is history)
                changed=True
                if outcome!='LOSS':row['state']=outcome;break
                if stage is row['stages'][-1]:row['state']='LOSS'
            if row['state'] in TERMINAL:
                row['cycle_state']=get_cycle_state(row,now)
                for s in row['stages']:
                    if s['state']=='PENDING':s['state']='SKIPPED'
        if self.batch and self.batch['state']=='settling' and all(r['state'] in TERMINAL for r in self.rows if r['id'] in self.batch['ids']):self.batch['state']='complete';self.batch['finished_at']=now.isoformat();changed=True
        if changed:self.save()
        return changed
    @staticmethod
    def annotation(row):
        completed=[s for s in row['stages'] if s['state'] in TERMINAL]
        if not completed:return None
        labels=telegram_words(row.get('telegram_language'))['outcome']
        icons={'WIN':'✅','LOSS':'❌','DRAW':'➖','UNKNOWN':'❔'}
        lines=[]
        for stage in completed:
            name='DIRECT' if stage['stage']==0 else f"GALE {stage['stage']} ×{stage['multiplier']}"
            state=stage['state']
            lines.append(f'{name} · {labels[state]} {icons[state]}')
        return row['caption']+'\n\n'+'\n'.join(lines)
    def public(self,delivery_session_id=None):
        fields=('id','asset','vote','accepted_at','entry_at','duration_seconds','batch_id','payout_assumption','state','stages','net_units','annotation_state','basis','execution_enabled')
        rows=[{k:deepcopy(r[k]) for k in fields} for r in self.rows]
        now=datetime.now(timezone.utc)
        for public,private in zip(rows,self.rows):
            public.update({k:deepcopy(private.get(k)) for k in ('signal_id','source_sha256','policy','source_available_at','delivery_session_id','manually_resolved')})
            public['source_account_mode']=private.get('source_account_mode','demo')
            cancellation = private.get('entry_cancellation') or {}
            if cancellation:
                public['entry_cancellation'] = {
                    key: receipt.get('state') for key,receipt in cancellation['destinations'].items()
                }
            if private.get('source_scope')=='radar':public['source_scope']='radar'
            public['cycle_state']=get_cycle_state(private,now)
            pending=next((stage for stage in private['stages'] if stage['state']=='PENDING'),None)
            public['waiting_for_candles']=bool(pending and private['state']=='PENDING'
                                               and now>=datetime.fromisoformat(pending['expiry_at']))
        cohort=[r for r in rows if r['delivery_session_id']==delivery_session_id] if delivery_session_id else [r for r in rows if r['batch_id']==(self.batch or {}).get('id')] if self.batch else []
        stats={'signals':len(cohort),'direct_wins':sum(r['stages'][0]['state']=='WIN' for r in cohort),'gale1_wins':sum(len(r['stages'])>1 and r['stages'][1]['state']=='WIN' for r in cohort),'gale2_wins':sum(len(r['stages'])>2 and r['stages'][2]['state']=='WIN' for r in cohort),'losses':sum(r['state']=='LOSS' for r in cohort),'draws':sum(r['state']=='DRAW' for r in cohort),'unknown':sum(r['state']=='UNKNOWN' for r in cohort),'pending':sum(r['state']=='PENDING' for r in cohort),'net_units':str(sum((Decimal(r['net_units']) for r in cohort),Decimal(0)))}
        for stage,name in enumerate(('direct','gale1','gale2')):
            stats[name+'_losses']=sum(len(r['stages'])>stage and r['stages'][stage]['state']=='LOSS' for r in cohort)
        stats.update(stage_wins=sum(s['state']=='WIN' for r in cohort for s in r['stages']),stage_losses=sum(s['state']=='LOSS' for r in cohort for s in r['stages']),stage_draws=sum(s['state']=='DRAW' for r in cohort for s in r['stages']),groups_net_positive=sum(r['state'] in TERMINAL and Decimal(r['net_units'])>0 for r in cohort),groups_net_negative=sum(r['state'] in TERMINAL and Decimal(r['net_units'])<0 for r in cohort))
        return {'batch':deepcopy(self.batch),'stats':stats,'rows':rows[-100:],'error':self.error,'basis':'OBSERVED_OHLC_PROXY_NOT_BROKER_FILLS','execution_enabled':False}
