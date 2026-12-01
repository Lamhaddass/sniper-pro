"""Serial PAPER execution. Capital receipts are authoritative; never broker orders."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
from decimal import Decimal,InvalidOperation
from hashlib import sha256
from pathlib import Path
from threading import RLock,Event,Thread
import json,re,secrets,time,os,shutil
from .alert_policy import evaluate,validate_policy
from .telegram_alerts import eligible
from .auto_settings import DEFAULT_AUTO,COUNTS,RUNTIMES,money,validate_auto,migrate_settings,floor_for,capital_view,amount_for
from .paper_capital import PaperCapital
from .paper_source import LocalSyntheticSource

class AutoPaper:
    def __init__(self,provider,policy_provider,payout_guard,root,notify=None,clock=time.time,background=True,entry_gate=None):
        self.provider=provider;self.policy_provider=policy_provider;self.guard=payout_guard;self.root=Path(root);self.path=self.root/'state.json';self.notify=notify or (lambda event:None);self.clock=clock
        self.lock=RLock();self.stop_event=Event();self.wake=Event();self.thread=None;self.owner=None;self.local=LocalSyntheticSource();self.entry_gate=entry_gate
        self.config=deepcopy(DEFAULT_AUTO);self.enabled=False;self.enabled_at=0;self.session=None;self.active=None;self.ledger=None;self.history=[];self.trades=[];self.seen=[];self.events=[];self.event_ids=set();self.recovered_rows=0
        self.reason='auto_off';self.storage_error=False;self.execution_ready=True;self.migration_backup_needed=False
        try:
            self.root.mkdir(parents=True,exist_ok=True);self.owner=(self.root/'engine.lock').open('a+b');self.owner.seek(0);self.owner.write(b'0');self.owner.flush();self.owner.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.owner.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.owner.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            if self.owner:self.owner.close();self.owner=None
            self.storage_error=True;self.execution_ready=False;self.reason='auto_owned_by_other_process';return
        if self.path.exists():
            try:
                v=json.loads(self.path.read_text(encoding='utf-8'));assert type(v['version']) is int and v['version'] in (1,2,3)
                self.config,migrated=migrate_settings(v['config']);self.migration_backup_needed=v['version']<3 or migrated
                self.session=v['session'];self.active=v['active'];self.seen=v['seen'];self.history=v.get('history',v.get('trades',[]));self.events=v.get('events',[])
                assert self.session is None or isinstance(self.session,dict)
                assert self.active is None or isinstance(self.active,dict)
                assert isinstance(self.seen,list) and all(isinstance(i,str) for i in self.seen)
                assert isinstance(self.history,list) and all(isinstance(t,dict) for t in self.history)
                assert isinstance(self.events,list) and all(isinstance(e,dict) and isinstance(e.get('event_id'),str) and e.get('state') in ('queued','attempted','local_channel_accepted','notification_unknown','local_only') for e in self.events)
                self.event_ids={e['event_id'] for e in self.events}
                if v['version']<3:
                    if self.session:self.session=dict(self.session,legacy=True,state='LEGACY_READ_ONLY')
                    if self.active:self.active=dict(self.active,state='UNKNOWN',legacy=True);self.session['state']='FROZEN'
                elif self.session and not self.session.get('legacy'):
                    assert re.fullmatch('[a-f0-9]{24}',self.session['id'])
                    ledger_path=self.root/'sessions'/self.session['id']/'capital.json'
                    if not ledger_path.is_file():raise ValueError('missing_capital_ledger')
                    self.ledger=PaperCapital(ledger_path,self.session['config'])
                    self._validate_recovered()
                self.reason='auto_restart_confirmation_required'
                if self.active and self.active.get('phase')=='WAITING':self.active=None;self.reason='auto_pending_cancelled_on_restart'
                self._reconcile()
                if self.ledger and not self.session['state'].startswith('FROZEN'):self.session['state']='SETTLING' if self.active else 'STOPPED'
            except (OSError,ValueError,KeyError,TypeError,AssertionError,ArithmeticError):
                self.storage_error=True;self.execution_ready=False;self.reason='auto_storage_invalid';self.active=None
        if background:self.thread=Thread(target=self._loop,daemon=True,name='auto-paper-observer');self.thread.start()

    def save(self):
        if self.storage_error:raise ValueError(self.reason)
        if self.migration_backup_needed and self.path.exists():
            backup=self.path.with_name('state.legacy-'+sha256(self.path.read_bytes()).hexdigest()[:12]+'.json')
            if not backup.exists():shutil.copy2(self.path,backup)
            self.migration_backup_needed=False
        value={'version':3,'config':self.config,'session':self.session,'active':self.active,'history':self.history,'trades':self.trades,'seen':self.seen,'events':self.events}
        temp=self.path.with_suffix('.tmp')
        with temp.open('w',encoding='utf-8') as handle:json.dump(value,handle,ensure_ascii=False,allow_nan=False);handle.flush();os.fsync(handle.fileno())
        os.replace(temp,self.path)

    def _write_failed(self):
        self.enabled=False;self.storage_error=True;self.execution_ready=False;self.reason='auto_storage_write_failed'
        raise ValueError(self.reason) from None

    def _control_save(self):
        try:self.save()
        except OSError:self._write_failed()

    def _validate_recovered(self):
        s=self.session;cfg=validate_auto(s['config'], allow_legacy=True);validate_policy(s['policy'])
        assert self.ledger.state['config']==cfg
        assert s['source_kind']==('LOCAL_SYNTHETIC' if cfg['mode']=='paper_local' else 'OBSERVED_DEMO')
        assert s['state'] in ('RUNNING','SETTLING','STOPPED','FROZEN','FROZEN_ACKNOWLEDGED')
        assert s['deadline'] is None or type(s['deadline']) in (int,float) and Decimal(str(s['deadline'])).is_finite()
        for row in list(self.ledger.state['settlements'].values())+([self.ledger.state['reserved']] if self.ledger.state['reserved'] else []):
            c=row['context'];assert c['id']==row['trade_id'] and c['session_id']==s['id'] and c['source_kind']==s['source_kind']
            assert re.fullmatch('[a-f0-9]{24}',c['cycle_id']) and re.fullmatch('[a-f0-9]{64}',c['source_sha256'])
            assert c['vote'] in ('UP','DOWN') and isinstance(c['asset'],str) and c['asset']
            assert type(c['stage']) is int and 0<=c['stage']<=cfg['gale_levels']
            assert Decimal(c['stake'])==Decimal(row['amount']) and c['payout_bps']==row['payout_bps']
            assert Decimal(c['entry_price']).is_finite() and Decimal(c['entry_price'])>0
            entry=datetime.fromisoformat(c['entry_at']);expiry=datetime.fromisoformat(c['expiry_at']);observed=datetime.fromisoformat(c['entry_observed_at'])
            assert all(t.tzinfo for t in (entry,expiry,observed)) and (expiry-entry).total_seconds()==cfg['duration_seconds'] and 0<=(observed-entry).total_seconds()<=5
            if 'result' in row:
                exit_at=datetime.fromisoformat(c['exit_observed_at']);assert exit_at.tzinfo and 0<=(exit_at-expiry).total_seconds()<=5
                assert c['state']==row['result'] and Decimal(c['exit_price']).is_finite() and Decimal(c['exit_price'])>0
                op,cl=Decimal(c['entry_price']),Decimal(c['exit_price'])
                assert row['result']==('DRAW' if op==cl else 'WIN' if (cl>op)==(c['vote']=='UP') else 'LOSS')
            else:assert c['state'] in ('OPEN','UNKNOWN')

    def _reconcile(self):
        self.trades=deepcopy(self.history)
        if not self.ledger:return
        book=self.ledger.status();s=self.session;s.update(balance=book['balance'],floor=book['floor'],initial_capital=book['reference_capital'],net=str(Decimal(book['balance'])-Decimal(book['reference_capital'])),entries=book['settlement_count']+bool(book['active']))
        for identity,row in self.ledger.state['settlements'].items():
            context=deepcopy(row.get('context',{}));context.update(id=identity,state=row['result'],phase='CLOSED',stake=row['amount'],payout_bps=row['payout_bps'],net=row['net'],capital_after=row['capital_after']);self.trades.append(context)
        reserved=book['active']
        if reserved and reserved.get('context',{}).get('state')=='UNKNOWN':
            unknown=deepcopy(reserved['context']);unknown.update(id=reserved['trade_id'],phase='OPEN',stake=reserved['amount'],payout_bps=reserved['payout_bps']);self.trades.append(unknown)
        if reserved and s['state']!='FROZEN_ACKNOWLEDGED':
            self.active=deepcopy(reserved.get('context',{}));self.active.update(id=reserved['trade_id'],phase='OPEN',stake=reserved['amount'],payout_bps=reserved['payout_bps'])
            if self.active.get('state')=='UNKNOWN':s['state']='FROZEN'
        elif self.active and self.active.get('phase')=='OPEN':self.active=None

    def configure(self,value):
        with self.lock:
            if self.enabled or self.active:raise ValueError('auto_stop_before_configure')
            old=self.config;self.config=validate_auto(value)
            try:self.save()
            except OSError:self.config=old;self._write_failed()
            return self.status()

    def start(self,value=None):
        with self.lock:
            if self.storage_error:raise ValueError(self.reason)
            if self.enabled:raise ValueError('auto_stop_before_configure')
            if self.active:raise ValueError('auto_position_unresolved')
            cfg=validate_auto(value if value is not None else self.config);policy=deepcopy(self.policy_provider());policy.update(duration_seconds=cfg['duration_seconds'],watchlist=['*'],entry_policy='next_minute');policy=validate_policy(policy)
            identity=secrets.token_hex(12)
            try:ledger=PaperCapital(self.root/'sessions'/identity/'capital.json',cfg)
            except OSError:self._write_failed()
            self.history=deepcopy(self.trades);self.config=cfg;self.ledger=ledger;now=self.clock();self.seen=[];self.active=None;self.recovered_rows=0
            self.session={'id':identity,'started_at':self._iso(now),'deadline':now+cfg['runtime_seconds'] if cfg['runtime_seconds'] else None,'config':deepcopy(cfg),'policy':policy,'state':'RUNNING','cycles':0,'source_kind':'LOCAL_SYNTHETIC' if cfg['mode']=='paper_local' else 'OBSERVED_DEMO'}
            self.enabled=True;self.enabled_at=now;self.reason='auto_waiting_signal';self._reconcile();self._control_save();self.wake.set();return self.status()

    def resume(self):
        with self.lock:
            if self.storage_error:raise ValueError(self.reason)
            if self.enabled:raise ValueError('auto_stop_before_configure')
            if not self.session or self.active or not self.ledger or self.session['state'].startswith('FROZEN'):raise ValueError('auto_position_unresolved')
            if self.session['config']!=self.config:raise ValueError('auto_new_session_required')
            reason=self._limit()
            if reason and reason!='auto_stop_loss_triggered':raise ValueError(reason)
            try:
                if self.ledger.status()['stop_loss_triggered']:self.ledger.reactivate()
            except OSError:self._write_failed()
            self.enabled=True;self.enabled_at=self.clock();self.session['state']='RUNNING';self.session.pop('ended_at',None);self.reason='auto_waiting_signal';self._control_save();self.wake.set();return self.status()

    def stop(self,reason='auto_manual_off'):
        self.enabled=False
        with self.lock:
            self.enabled=False;self.reason=reason
            if self.active and self.active.get('phase')=='WAITING':self.active=None
            if self.session:self.session['state']='SETTLING' if self.active and self.active.get('state')!='UNKNOWN' else 'FROZEN' if self.active else 'STOPPED'
            if self.session and not self.active:self.session['ended_at']=self._iso(self.clock())
            if self.session and reason not in ('auto_manual_off',):
                identity='CONTROL:'+self.session['id']+':'+reason
                if identity not in self.event_ids:
                    self.events.append({'event_id':identity,'kind':'STOP_LOSS_TRIGGERED' if reason=='auto_stop_loss_triggered' else 'EMERGENCY_STOP' if reason=='auto_emergency_stop' else 'SESSION_STOP','reason':reason,'at':self._iso(self.clock()),'session_id':self.session['id'],'state':'local_only','execution_enabled':False});self.event_ids.add(identity)
            self._control_save();return self.status()

    def emergency_stop(self):return self.stop('auto_emergency_stop')

    def _limit(self,stake=None):
        if not self.session or not self.ledger:return 'auto_no_session'
        cfg=self.session['config'];book=self.ledger.status()
        if self.session['deadline'] and self.clock()>=self.session['deadline']:return 'auto_time_limit'
        if cfg['max_entries'] and self.session['entries']>=cfg['max_entries']:return 'auto_entry_limit'
        if book['stop_loss_triggered']:return 'auto_stop_loss_triggered'
        if stake is not None:
            if stake>1000:return 'auto_stage_amount_limit'
            if not Decimal(cfg['min_stake'])<=stake<=Decimal(cfg['max_stake']):return 'auto_amount_bounds'
            if stake>Decimal(book['free_capital']):return 'auto_insufficient_capital'
            if Decimal(book['free_capital'])-stake<Decimal(book['floor']):return 'auto_loss_floor'
        return None

    @staticmethod
    def _iso(stamp):return datetime.fromtimestamp(stamp,timezone.utc).isoformat()

    @staticmethod
    def views(root):
        result={}
        for view in root.get('watch_views',[])+[root]:
            c=view.get('chart') or {};name=c.get('asset','')+(' (OTC)' if c.get('otc') else '') if c.get('asset') else None
            if name and (name not in result or view.get('live')):result[name]=view
        return result

    @staticmethod
    def tick(view,at,now,local=False):
        if not view:return None
        c=view.get('chart') or {};q=view.get('live')
        if not c.get('fresh') or c.get('account_mode')!=('paper_local' if local else 'demo') or not q or not (view.get('raw_price_connected') or view.get('price_feed_connected')):return None
        stamp=q.get('last_tick');price=q.get('close')
        if type(stamp) not in (int,float) or type(price) not in (int,float,str) or not at<=stamp<=at+5 or not 0<=now-stamp<3:return None
        try:value=Decimal(str(price))
        except InvalidOperation:return None
        return (stamp,value) if value.is_finite() and value>0 else None

    def _quote(self,name,stamp):
        return self.local.quote(name,self.config['duration_seconds'],stamp.timestamp()) if self.config['mode']=='paper_local' else self.guard.check(name,self.config['duration_seconds'],stamp)

    def quote_status(self):
        return self._quote(self.config['pair'] if self.config['pair_mode']=='manual' else 'EUR/USD',datetime.fromtimestamp(self.clock(),timezone.utc)) if self.config['mode']=='paper_local' else self.guard.status()

    def _source(self,now):
        return self.local.view(now,self.config,self.session['policy'].get('ml_enabled',False)) if self.config['mode']=='paper_local' else self.provider()

    def _decision(self,view,now,new=True):
        s=view.get('snapshot');c=view.get('chart') or {}
        if not s or not view.get('price_feed_connected') or not c.get('fresh'):return None
        data=s.get('data') or {}
        if not re.fullmatch('[a-f0-9]{64}',str(data.get('sha256'))):return None
        selected=evaluate(s,self.session['policy'])
        if self.config['mode']=='paper_demo':
            if not eligible(dict(view,snapshot=selected),datetime.fromtimestamp(now,timezone.utc),self.enabled_at if new else 0,False):return None
        elif c.get('account_mode')!='paper_local' or data.get('kind')!='synthetic' or data.get('capture',{}).get('synthetic') is not True:return None
        if new:
            if self.config['mode']=='paper_demo':
                if not eligible(dict(view,snapshot=selected),datetime.fromtimestamp(now,timezone.utc),self.enabled_at,False):return None
            else:
                if c.get('account_mode')!='paper_local' or data.get('kind')!='synthetic' or data.get('capture',{}).get('synthetic') is not True:return None
                at=datetime.fromisoformat(selected['available_at']).timestamp()
                if not self.enabled_at<=at<=now or now-at>=50:return None
        else:
            at=datetime.fromisoformat(selected['available_at']).timestamp()
            if not 0<=now-at<max(10,c.get('step_seconds',60)) or c.get('account_mode')!=('paper_local' if self.config['mode']=='paper_local' else 'demo'):return None
        return selected if selected['decision']['vote'] in ('UP','DOWN') else None

    def _event(self,kind,trade):
        identity=kind+':'+trade['id']
        if identity in self.event_ids:return
        event={'event_id':identity,'kind':kind,'at':self._iso(self.clock()),'trade':deepcopy(trade),'session_id':self.session['id'],'capital':trade.get('capital_before',self.session['balance']) if kind=='OPENED' else trade.get('capital_after',self.session['balance']),'basis':'LOCAL_SYNTHETIC_PAPER' if trade.get('source_kind',self.session.get('source_kind'))=='LOCAL_SYNTHETIC' else 'PAPER_OBSERVED_TICKS_NOT_BROKER_ORDERS','execution_enabled':False,'state':'queued'}
        self.events.append(event);self.event_ids.add(identity);self.save()

    def _flush(self):
        for event in self.events:
            if event['state']!='queued':continue
            event['state']='attempted';self.save()
            try:self.notify(deepcopy(event));event['state']='local_channel_accepted'
            except Exception:event['state']='notification_unknown'
            self.save()

    def step(self):
        with self.lock:
            if self.storage_error or self.stop_event.is_set():return
            self._reconcile();self._recover_events()
            if not self.enabled and not self.active:self._flush();return
            now=self.clock();stamp=datetime.fromtimestamp(now,timezone.utc)
            if self.enabled:
                reason=self._limit()
                if reason:self.stop(reason)
            root=self._source(now);views=self.views(root);local=self.config['mode']=='paper_local'
            if self.stop_event.is_set():return
            if not local and (root.get('chart') or {}).get('account_mode')=='real' and self.enabled:self.stop('auto_demo_required')
            if self.active:
                a=self.active
                if a.get('legacy') or a.get('state')=='UNKNOWN':self._flush();return
                when=datetime.fromisoformat(a['entry_at'] if a['phase']=='WAITING' else a['expiry_at']).timestamp();view=views.get(a['asset'])
                if now<when:self._flush();return
                if a['phase']=='WAITING':
                    if not self.enabled:return
                    guard=self._quote(a['asset'],stamp)
                    if not guard['allowed']:self.stop(guard['reason']);return
                    if a['stage']:
                        decision=self._decision(view,now,False)
                        if not decision or decision['decision']['vote']!=a['vote']:self.active=None;self.reason='auto_gale_market_changed';self.save();return
                        losses=sum((-Decimal(t['net']) for t in self.trades if t.get('cycle_id')==a['cycle_id'] and t.get('state')=='LOSS'),Decimal(0))
                        try:a['stake']=str(amount_for(self.config,self.session['balance'],a['stage'],a['base_stake'],losses,guard['quote']['payout_bps']))
                        except ValueError as exc:self.stop(str(exc));return
                    reason=self._limit(Decimal(a['stake']))
                    if reason:self.stop(reason);return
                    tick=self.tick(view,when,now,local)
                    if not tick:
                        if now>when+5:self.active=None;self.reason='auto_missed_entry';self.save()
                        return
                    context=dict(a,phase='OPEN',state='OPEN',source_kind=self.session['source_kind'],capital_before=self.session['balance'],entry_price=str(tick[1]),entry_observed_at=self._iso(tick[0]),payout_bps=guard['quote']['payout_bps'],source_payout=deepcopy(guard['quote']))
                    if self.entry_gate is not None and self.entry_gate(deepcopy(context)) is not True:
                        self.reason='auto_visual_confirmation_required';self.save();return
                    if not self.enabled:return
                    self.ledger.reserve(a['id'],a['stake'],guard['quote']['payout_bps'],context)
                    self._reconcile();self.reason='auto_position_open';self.save();self._event('OPENED',self.active)
                    if self.ledger.status()['stop_loss_triggered']:self.stop('auto_stop_loss_triggered')
                    self._flush();return
                tick=self.tick(view,when,now,local)
                if not tick:
                    if now>when+5:
                        self.ledger.mark_unknown(a['id']);self.enabled=False;self.session['state']='FROZEN';self.reason='auto_position_unresolved';self._reconcile();self.save();self._event('RESULT',self.active)
                    self._flush();return
                op,cl=Decimal(a['entry_price']),tick[1];result='DRAW' if op==cl else 'WIN' if (cl>op)==(a['vote']=='UP') else 'LOSS'
                self.ledger.settle(a['id'],result,{'state':result,'phase':'CLOSED','exit_price':str(cl),'exit_observed_at':self._iso(tick[0])})
                self.active=None;self._reconcile();closed=next(t for t in self.trades if t.get('id')==a['id']);self.reason='auto_waiting_signal' if self.enabled else self.reason;self.save();self._event('RESULT',closed)
                reason=self._limit() if self.enabled else None
                if reason:self.stop(reason)
                elif result=='LOSS' and a['stage']<self.config['gale_levels'] and self.enabled:
                    guard=self._quote(a['asset'],stamp)
                    if not guard['allowed']:self.stop(guard['reason']);self._flush();return
                    losses=sum((-Decimal(t['net']) for t in self.trades if t.get('cycle_id')==a['cycle_id'] and t.get('state')=='LOSS'),Decimal(0))
                    try:planned=amount_for(self.config,self.session['balance'],a['stage']+1,a['base_stake'],losses,guard['quote']['payout_bps'])
                    except ValueError as exc:self.stop(str(exc));self._flush();return
                    limit=self._limit(planned)
                    if limit:self.stop(limit);self._flush();return
                    self.active={k:deepcopy(a[k]) for k in ('asset','vote','signal_id','cycle_id','source_sha256','policy','session_id','base_stake')};self.active.update(id=secrets.token_hex(12),phase='WAITING',stage=a['stage']+1,stake=a['stake'],entry_at=a['expiry_at'],expiry_at=self._iso(when+self.config['duration_seconds']))
                    self.active['stake']=str(planned)
                    self.reason='auto_waiting_entry';self.save()
                elif not self.enabled:self.session['state']='STOPPED';self.session['ended_at']=self._iso(now);self.save()
                self._flush();return
            if not self.enabled:self._flush();return
            candidates=[];self.reason='auto_waiting_signal'
            for name,view in views.items():
                if self.config['pair_mode']=='manual' and name!=self.config['pair']:continue
                guard=self._quote(name,stamp)
                if not guard['allowed']:self.reason=guard['reason'];continue
                selected=self._decision(view,now)
                if not selected:continue
                identity=sha256(json.dumps([self.config['mode'],name,selected['available_at'],selected['assumptions']['step_seconds']]).encode()).hexdigest()
                if identity in self.seen:continue
                candidates.append((-guard['quote']['payout_bps'],-selected['decision']['evidence'].get('research',{}).get('agreeing_factors',0),name,identity,selected,guard))
            if not candidates:self._flush();return
            _,_,name,identity,s,guard=min(candidates,key=lambda row:row[:3])
            try:
                stake=amount_for(self.config,self.session['balance']);reason=self._limit(stake)
                if reason:self.stop(reason);return
                if self.config['reserve_cycle']:
                    exposure=Decimal(0)
                    for stage in range(self.config['gale_levels']+1):exposure+=amount_for(self.config,Decimal(self.session['balance'])-exposure,stage,stake,exposure,guard['quote']['payout_bps'])
                    if Decimal(self.session['balance'])-exposure<Decimal(self.ledger.status()['floor']):self.stop('auto_cycle_reserve');return
            except ValueError as exc:self.stop(str(exc));return
            entry=datetime.fromisoformat(s['planned_entry_at']);self.seen.append(identity);self.session['cycles']+=1
            self.active={'id':secrets.token_hex(12),'phase':'WAITING','session_id':self.session['id'],'cycle_id':secrets.token_hex(12),'stage':0,'base_stake':str(stake),'asset':name,'vote':s['decision']['vote'],'stake':str(stake),'entry_at':entry.isoformat(),'expiry_at':(entry+timedelta(seconds=self.config['duration_seconds'])).isoformat(),'signal_id':s['signal_id'],'source_sha256':s['data']['sha256'],'policy':deepcopy(self.session['policy'])}
            self.reason='auto_waiting_entry';self.save();self._flush()

    def _recover_events(self):
        if not self.ledger:return
        rows=self.trades[len(self.history):]
        for row in rows[self.recovered_rows:]:
            if not row.get('entry_price'):continue
            opened=deepcopy(row);opened.update(state='OPEN',phase='OPEN');opened.pop('net',None);opened.pop('capital_after',None)
            self._event('OPENED',opened);self._event('RESULT',row)
        self.recovered_rows=len(rows)
        if self.active and self.active.get('phase')=='OPEN':
            self._event('OPENED',self.active)
            if self.active.get('state')=='UNKNOWN':self._event('RESULT',self.active)

    def acknowledge_unknown(self):
        with self.lock:
            if self.enabled or not self.active or self.active.get('state')!='UNKNOWN':raise ValueError('auto_position_unresolved')
            self.active=None;self.session['state']='FROZEN_ACKNOWLEDGED';self.reason='auto_unknown_acknowledged';self.save();return self.status()

    def status(self):
        with self.lock:
            self._reconcile();s=deepcopy(self.session);a=deepcopy(self.active);book=self.ledger.status() if self.ledger else None;reserved=book['reserved'] if book else a.get('stake','0') if a else '0'
            can_resume=bool(self.execution_ready and not self.enabled and self.ledger and s and not a and not s['state'].startswith('FROZEN') and s['config']==self.config and self._limit() in (None,'auto_stop_loss_triggered') and Decimal(book['drawdown_percent'])<Decimal(self.config['loss_stop_percent']))
            remaining=max(0,s['deadline']-self.clock()) if s and s.get('deadline') else None
            return {'execution_ready':self.execution_ready,'execution_block_reason':None if self.execution_ready else self.reason,'settings_version':2,'engine_version':3,'capital_view':book,'config':deepcopy(self.config),'enabled':self.enabled,'reason':self.reason,'session':s,'remaining_seconds':remaining,'active':a,'reserved':reserved,'free_capital':book['free_capital'] if book else None,'trades':deepcopy(self.trades[-100:]),'source_kind':('LOCAL_SYNTHETIC' if self.config['mode']=='paper_local' else 'OBSERVED_DEMO'),'can_resume':can_resume,'minimum_payout_bps':7001,'mode':'PAPER_DEMO_ONLY','broker_execution_enabled':False,'broker_balance_read':False,'events':deepcopy(self.events[-30:])}

    def _loop(self):
        while not self.stop_event.is_set():
            self.wake.wait(.5);self.wake.clear()
            if self.stop_event.is_set():break
            try:self.step()
            except Exception as exc:
                with self.lock:
                    self.enabled=False;self.reason='auto_storage_write_failed' if isinstance(exc,OSError) else 'auto_local_error'
                    if isinstance(exc,OSError):self.storage_error=True;self.execution_ready=False

    def close(self):
        self.stop_event.set();self.wake.set()
        if self.thread:self.thread.join(timeout=10)
        if self.owner and not (self.thread and self.thread.is_alive()):self.owner.close();self.owner=None
