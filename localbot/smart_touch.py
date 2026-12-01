"""Live account observation and operator-confirmed field preparation. No order adapter."""
from copy import deepcopy
from datetime import datetime,timezone
from decimal import Decimal,ROUND_DOWN
from hashlib import sha256
from pathlib import Path
from threading import RLock
import json,os,re,secrets,time
from .alert_policy import evaluate,validate_policy
from .auto_settings import money

DEFAULT_TOUCH={'account_mode':'demo','execution_mode':'confirmation','preparation_enabled':False,'amount_mode':'fixed','amount':'1','percent':'1','min_amount':'1','max_amount':'1000'}
CHART_SETTINGS={'chart_asset':None,'chart_duration_seconds':None,'chart_timer_seconds':None}

def validate_touch(value):
    if not isinstance(value,dict) or not (set(DEFAULT_TOUCH)<=set(value)<=set(DEFAULT_TOUCH)|set(CHART_SETTINGS)) or value['account_mode'] not in ('demo','real') or value['execution_mode'] not in ('confirmation','automatic') or type(value['preparation_enabled']) is not bool or value['amount_mode'] not in ('fixed','percent'):raise ValueError('touch_invalid_settings')
    if value['execution_mode']=='automatic' and value['preparation_enabled']:raise ValueError('touch_automatic_unavailable')
    result={**CHART_SETTINGS,**value}
    asset=result['chart_asset'];duration=result['chart_duration_seconds'];timer=result['chart_timer_seconds']
    if (asset is None)!=(duration is None) or asset is not None and (
        not isinstance(asset,str) or not re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?',asset)
        or type(duration) is not int or duration not in (60,300)
    ):raise ValueError('touch_invalid_settings')
    if timer is not None and (asset is None or type(timer) is not int or timer not in (60,300)):
        raise ValueError('touch_invalid_settings')
    for key in ('amount','min_amount','max_amount'):result[key]=str(money(value[key]))
    result['percent']=str(money(value['percent'],Decimal('.01'),100))
    if Decimal(result['min_amount'])>Decimal(result['max_amount']):raise ValueError('touch_invalid_settings')
    return result

class SmartTouch:
    def __init__(self,root,binding,provider,policy_provider,payout_guard,clock=time.time,*,timeframe_confirmation=None):
        self.root=Path(root);self.binding=binding;self.provider=provider;self.policy_provider=policy_provider;self.guard=payout_guard;self.clock=clock;self.lock=RLock();self.config={**DEFAULT_TOUCH,**CHART_SETTINGS};self.error=None;self.account=None;self.job=None
        self.timeframe_confirmation=timeframe_confirmation
        self.armed=None
        self.activity=[]
        try:
            path=self.root/'settings.json'
            if path.exists():
                saved=json.loads(path.read_text(encoding='utf-8'))
                if isinstance(saved,dict):
                    if set(saved)==set(DEFAULT_TOUCH)-{'account_mode'}:saved['account_mode']='demo'
                    if type(saved.get('preparation_enabled')) is bool:saved['preparation_enabled']=False
                self.config=validate_touch(saved)
        except (OSError,ValueError):self.error='touch_storage_invalid'

    def configure(self,value):
        cfg=validate_touch(value)
        with self.lock:
            if self.error:raise ValueError(self.error)
            if self.job and self.job['state']=='running':raise ValueError('touch_busy')
            try:
                self.root.mkdir(parents=True,exist_ok=True);temp=self.root/'settings.tmp'
                with temp.open('w',encoding='utf-8') as f:json.dump(cfg,f,allow_nan=False);f.flush();os.fsync(f.fileno())
                os.replace(temp,self.root/'settings.json')
            except OSError:self.error='touch_storage_write_failed';raise ValueError(self.error) from None
            self.armed=None
            self.config=cfg;self.job=None;return self.status()

    def arm_preparation(self,payload):
        """Authorize bounded field preparation on the currently observed chart."""
        if (not isinstance(payload,dict) or set(payload)!={'account_mode','max_preparations','freshness_seconds'}
                or payload['account_mode'] not in ('demo','real')
                or type(payload['max_preparations']) is not int or not 1<=payload['max_preparations']<=100
                or type(payload['freshness_seconds']) is not int or not 1<=payload['freshness_seconds']<=50):
            raise ValueError('touch_invalid_settings')
        with self.lock:
            self._check_arm()
            if self.armed or self.job and self.job['state'] in ('queued','running'):
                raise ValueError('touch_busy')
            if not self.notifications_armed():
                raise ValueError('touch_preparation_disabled')
            self.chart_settings_request()
            cash=self._cash()
            if not cash or cash['account_mode']!=payload['account_mode']:
                raise ValueError('touch_account_mismatch')
            self.armed=dict(payload,context_id=cash['context_id'],armed_at=self.clock(),count=0,signals=set())
            self._event('ARMED')
            return self.status()

    def _event(self,state,job=None):
        plan=(job or {}).get('plan',{})
        self.activity.append({'at':datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),
                              'state':state,'asset':plan.get('asset'),'signal_id':plan.get('signal_id'),
                              'account_mode':plan.get('account_mode') or (self.armed or {}).get('account_mode'),
                              'reason':(job or {}).get('reason')})
        del self.activity[:-20]

    def _check_arm(self):
        arm=self.armed
        if not arm:
            return
        cash=self._cash()
        if not cash or cash['context_id']!=arm['context_id'] or cash['account_mode']!=arm['account_mode']:
            if self.job and self.job.get('armed') and self.job['state'] in ('queued','running'):
                self.job.update(state='blocked',reason='touch_plan_changed')
                self._event('BLOCKED',self.job)
            self._event('DISARMED')
            self.armed=None

    def _new_job(self,plan,armed=False):
        self.job={'id':secrets.token_hex(12),'state':'queued','requested_at':self.clock(),
                  'plan':plan,'reason':'touch_queued','armed':armed}
        armed_state=self.armed
        if armed_state:
            armed_state['signals'].add(plan['signal_id'])
            armed_state['count']+=1
        self._event('SIGNAL_APPROVED',self.job)

    def update_account(self,payload):
        now=datetime.fromtimestamp(self.clock(),timezone.utc);context=self.binding.view(now)
        with self.lock:
            self.account=None
            required={'context_id','observation','adapter_sha256'}
            if not isinstance(payload,dict) or set(payload) not in (required,required|{'controls'}) or not re.fullmatch('[a-f0-9]{64}',str(payload.get('adapter_sha256'))):raise ValueError('touch_invalid_observation')
            o=payload['observation']
            if o is None:
                self._check_arm()
                return {'state':'unavailable'}
            if not isinstance(o,dict) or set(o)!={'state','account_mode','balance','currency','basis'} or o['basis']!='visible_account_badge':raise ValueError('touch_invalid_observation')
            if o['state']!='observed' or not context or not context['fresh'] or context['state']!='observed' or context['context_id']!=payload['context_id'] or context['account_mode']!=o['account_mode'] or o['account_mode'] not in ('demo','real'):
                self._check_arm()
                return {'state':'unavailable'}
            balance=money(o['balance'],0,1000000000)
            if o['currency'] not in ('$','€','£','USD','EUR','GBP'):raise ValueError('touch_invalid_observation')
            controls=payload.get('controls')
            if controls is not None:
                if not isinstance(controls,dict) or set(controls)!={'timer','amount'}:
                    raise ValueError('touch_invalid_observation')
                timer=controls['timer']
                if timer is not None and (type(timer) is not int or not 0<timer<=359999):
                    raise ValueError('touch_invalid_observation')
                controls={'timer':timer,'amount':str(money(controls['amount'],0,1000000000)) if controls['amount'] is not None else None}
            a=dict(o,balance=str(balance),context_id=context['context_id'],observed_at=now.isoformat());a['id']=sha256(json.dumps([a['account_mode'],a['currency'],a['balance'],a['context_id'],payload['adapter_sha256']]).encode()).hexdigest();self.account=a
            if controls is not None:self.account['controls']=controls
            self._check_arm()
            return {'state':'observed'}

    def _cash(self):
        a=deepcopy(self.account);now=datetime.fromtimestamp(self.clock(),timezone.utc);context=self.binding.view(now)
        if not a or not context or not context['fresh'] or context['context_id']!=a['context_id'] or context['account_mode']!=a['account_mode'] or not 0<=(now-datetime.fromisoformat(a['observed_at'])).total_seconds()<5:return None
        return a

    def observed_balance(self,context_id):
        with self.lock:
            a=self._cash()
            if not a or a['context_id']!=context_id:return None
            return {k:a[k] for k in ('balance','currency','observed_at')}

    def _amount(self,cash):
        if self.config['amount_mode']=='fixed':return Decimal(self.config['amount'])
        return (Decimal(cash['balance'])*Decimal(self.config['percent'])/100).quantize(Decimal('.01'),rounding=ROUND_DOWN)

    def _amount_error(self,cash,amount):
        if not Decimal(self.config['min_amount'])<=amount<=Decimal(self.config['max_amount']):
            return 'touch_amount_bounds'
        if amount>Decimal(cash['balance']):return 'touch_insufficient_balance'
        return None

    def chart_settings_request(self):
        """Snapshot a request to set visible form fields."""
        with self.lock:
            if self.error:raise ValueError(self.error)
            if self.job and self.job['state'] in ('queued','running'):raise ValueError('touch_busy')
            cash=self._cash()
            if not cash:raise ValueError('touch_waiting_account')
            if cash['account_mode']!=self.config['account_mode']:raise ValueError('touch_account_mismatch')
            chart=self.binding.view(datetime.fromtimestamp(self.clock(),timezone.utc))
            asset=self.config['chart_asset']
            duration=self.config['chart_duration_seconds']
            if not chart or not asset or chart['context_id']!=cash['context_id'] or asset!=(chart.get('asset') or '')+(' (OTC)' if chart['otc'] else ''):
                raise ValueError('touch_chart_mismatch')
            amount=self._amount(cash)
            error=self._amount_error(cash,amount)
            if error:raise ValueError(error)
            return {'seconds':self.config['chart_timer_seconds'] or duration,'chart_seconds':duration,
                    'asset':asset,'account_mode':cash['account_mode'],'balance':cash['balance'],
                    'currency':cash['currency'],'amount':str(amount)}

    def _plan(self):
        if self.error:return None,self.error
        cash=self._cash()
        if not cash:return None,'touch_waiting_account'
        if cash['account_mode']!=self.config['account_mode']:return None,'touch_account_mismatch'
        view=self.provider();chart=view.get('chart') or {};snapshot=view.get('snapshot');policy=validate_policy(self.policy_provider());current_name=(chart.get('asset') or '')+(' (OTC)' if chart.get('otc') else '')
        duration=self.config.get('chart_duration_seconds')
        if duration is not None:
            if current_name!=self.config['chart_asset'] or chart.get('step_seconds')!=duration:return None,'touch_chart_mismatch'
            policy=dict(policy,duration_seconds=self.config['chart_timer_seconds'] or duration)
        if chart.get('context_id')==cash['context_id']:
            current_quote=self.guard.check(current_name,policy['duration_seconds'],datetime.fromtimestamp(self.clock(),timezone.utc))
            if not current_quote['allowed']:return None,current_quote['reason']
        if not snapshot or not view.get('price_feed_connected') or chart.get('context_id')!=cash['context_id']:return None,'touch_waiting_signal'
        data=snapshot.get('data') or {}
        bound=data.get('workspace_binding') or {};name=chart.get('asset','')+(' (OTC)' if chart.get('otc') else '')
        if data.get('kind')!='quotex-browser-observed' or data.get('capture',{}).get('synthetic') is not False or bound.get('account_mode')!=cash['account_mode'] or bound.get('context_id')!=cash['context_id'] or snapshot.get('asset')!=name:return None,'touch_waiting_signal'
        selected=evaluate(snapshot,policy)
        if self.timeframe_confirmation:
            selected=self.timeframe_confirmation(selected,view,datetime.fromtimestamp(self.clock(),timezone.utc))
        asset=selected['asset']
        if policy.get('watchlist') and policy['watchlist']!=['*'] and asset not in policy['watchlist']:return None,'touch_pair_not_selected'
        quote=self.guard.check(asset,policy['duration_seconds'],datetime.fromtimestamp(self.clock(),timezone.utc))
        if not quote['allowed']:return None,quote['reason']
        if selected['decision']['vote'] not in ('UP','DOWN'):return None,'touch_waiting_signal'
        stamp=datetime.fromisoformat(selected['available_at']).timestamp();entry=datetime.fromisoformat(selected.get('planned_entry_at',selected['available_at'])).timestamp()
        if not 0<=self.clock()-stamp<50 or entry-self.clock()<10:return None,'touch_signal_expired'
        amount=self._amount(cash)
        error=self._amount_error(cash,amount)
        if error:return None,error
        cfg=sha256(json.dumps(self.config,sort_keys=True).encode()).hexdigest();identity=sha256(json.dumps([selected['signal_id'],cash['id'],str(amount),quote['quote']['payout_bps'],entry,cfg]).encode()).hexdigest()
        return {'id':identity,'account_mode':cash['account_mode'],'account_id':cash['id'],'observed_balance':cash['balance'],'context_id':cash['context_id'],'asset':asset,'vote':selected['decision']['vote'],'amount':str(amount),'currency':cash['currency'],'duration_seconds':policy['duration_seconds'],'payout_bps':quote['quote']['payout_bps'],'entry_at':selected['planned_entry_at'],'expiry_at':selected['planned_expiry_at'] if 'planned_expiry_at' in selected else datetime.fromtimestamp(entry+policy['duration_seconds'],timezone.utc).isoformat(),'signal_id':selected['signal_id'],'source_sha256':data.get('sha256'),'available_at':selected['available_at'],'broker_execution_enabled':False},'touch_plan_ready'

    def status(self):
        with self.lock:
            self._check_arm()
            plan,reason=self._plan()
            self._expire_job()
            state_reason='touch_automatic_unavailable' if self.config['execution_mode']=='automatic' else 'touch_preparation_disabled' if not self.config['preparation_enabled'] and plan else reason
            cash=self._cash();preview=None
            if cash:
                preview_amount=self._amount(cash)
                preview={'amount':str(preview_amount),'currency':cash['currency'],'within_bounds':Decimal(self.config['min_amount'])<=preview_amount<=Decimal(self.config['max_amount']),'within_displayed_balance':preview_amount<=Decimal(cash['balance'])}
            arm=self.armed
            age=round(self.clock()-datetime.fromisoformat(plan['available_at']).timestamp(),1) if plan else None
            chart=self.binding.view(datetime.fromtimestamp(self.clock(),timezone.utc)) if cash else None
            asset=(chart['asset']+(' (OTC)' if chart['otc'] else '')) if chart and chart.get('asset') else None
            armable=bool(cash and cash['account_mode']==self.config['account_mode'] and asset
                         and asset==self.config['chart_asset'] and self.notifications_armed())
            controller={'state':'ARMED' if arm else 'DISARMED','age_seconds':age,'can_arm':armable,
                        'limit_reached':bool(arm and arm['count']>=arm['max_preparations']),
                        'limits':{key:arm[key] for key in ('count','max_preparations','freshness_seconds')} if arm else None,
                        'asset':asset,'chart_seconds':chart.get('step_seconds') if chart else None,
                        'activity':deepcopy(self.activity)}
            return {'config':deepcopy(self.config),'account':cash,'amount_preview':preview,'plan':plan,'reason':state_reason,'job':deepcopy(self.job),'controller':controller,'capabilities':{'live_observation':True,'field_preparation':True,'broker_order_execution':False,'automatic_execution':False},'can_prepare':bool(plan and self.config['preparation_enabled'] and self.config['execution_mode']=='confirmation' and not self.error),'error':self.error}

    def _expire_job(self):
        job=self.job
        if not job or job['state'] not in ('queued','running'):
            return
        arm=self.armed if job.get('armed') else None
        signal_age=self.clock()-datetime.fromisoformat(job['plan']['available_at']).timestamp()
        if (not 0<=self.clock()-job['requested_at']<15
                or arm and not 0<=signal_age<arm['freshness_seconds']):
            job.update(state='blocked',reason='touch_signal_expired')
            self._event('BLOCKED',job)

    def stop(self):
        with self.lock:
            self._event('DISARMED')
            self.armed=None
            if self.job and self.job['state'] in ('queued','running'):self.job.update(state='blocked',reason='touch_plan_changed')
            return self.configure(dict(self.config,preparation_enabled=False))

    def request(self,plan_id):
        with self.lock:
            if self.config['execution_mode']!='confirmation':raise ValueError('touch_automatic_unavailable')
            if not self.config['preparation_enabled']:raise ValueError('touch_preparation_disabled')
            plan,reason=self._plan()
            if not plan or plan['id']!=plan_id:raise ValueError(reason if not plan else 'touch_plan_changed')
            if self.job and self.job['state']=='prepared' and self.job['plan']['id']==plan_id:raise ValueError('touch_already_prepared')
            if self.job and self.job['state'] in ('queued','running'):return self.status()
            if self.armed:
                raise ValueError('touch_busy')
            self._new_job(plan)
            return self.status()

    def notifications_armed(self):
        with self.lock:
            return not self.error and self.config['preparation_enabled'] and self.config['execution_mode']=='confirmation'

    def approved_notification(self):
        """Return only a recently approved plan that still matches the live context."""
        with self.lock:
            self._check_arm()
            self._expire_job()
            if not self.notifications_armed() or not self.job or self.job['state'] not in ('queued','running','prepared'):
                return None
            if not 0<=self.clock()-self.job['requested_at']<15:return None
            plan,_=self._plan()
            if not plan or plan['id']!=self.job['plan']['id']:return None
            chart=self.binding.view(datetime.fromtimestamp(self.clock(),timezone.utc))
            if not chart or not chart['fresh'] or chart['context_id']!=plan['context_id']:return None
            fields=('asset','vote','account_mode','available_at','entry_at','expiry_at','duration_seconds','signal_id','broker_execution_enabled','amount','currency')
            return {k:plan[k] for k in fields}|{'approval_id':self.job['id'],'approved_at':self.job['requested_at'],
                   'timeframe_seconds':chart['step_seconds']}

    def claim(self):
        with self.lock:
            state=self.status()
            arm=self.armed
            plan=state['plan']
            if arm and plan and (not self.job or self.job['state'] not in ('queued','running')):
                available=datetime.fromisoformat(plan['available_at']).timestamp()
                if (available>=arm['armed_at'] and 0<=self.clock()-available<arm['freshness_seconds']
                        and plan['signal_id'] not in arm['signals'] and arm['count']<arm['max_preparations']):
                    self._new_job(plan,armed=True)
            if not self.job or self.job['state']!='queued':return None
            plan,reason=self._plan()
            if not plan or plan['id']!=self.job['plan']['id']:self.job.update(state='blocked',reason='touch_plan_changed');return None
            self.job['state']='running'
            self._event('PREPARING',self.job)
            return deepcopy(self.job)

    def finish(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'id','state','reason'} or payload['state'] not in ('prepared','blocked','unknown') or payload['reason'] not in ('touch_fields_prepared','touch_fields_unverified','touch_plan_changed','touch_signal_expired'):raise ValueError('touch_invalid_result')
        with self.lock:
            self._check_arm()
            self._expire_job()
            if not self.job or self.job['id']!=payload['id'] or self.job['state']!='running':raise ValueError('touch_stale_request')
            if payload['state']=='prepared':
                plan,_=self._plan()
                if not plan or plan['id']!=self.job['plan']['id']:payload=dict(payload,state='blocked',reason='touch_plan_changed')
            self.job.update(state=payload['state'],reason=payload['reason'])
            event={'prepared':'READY','blocked':'BLOCKED','unknown':'UNKNOWN'}[payload['state']]
            self._event(event,self.job)
            return self.status()
