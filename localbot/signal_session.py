"""Persistent delivery limits for the original signal bot; never a trading ledger."""
from copy import deepcopy
from pathlib import Path
from threading import RLock
import json,math,os,re,secrets,time
from .alert_policy import validate_policy,policy_id
from .auto_settings import RUNTIMES

DEFAULT_DELIVERY={'max_signals':0,'runtime_seconds':0}

def validate_delivery(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULT_DELIVERY):raise ValueError('signal_invalid_settings')
    if type(value['max_signals']) is not int or not 0<=value['max_signals']<=100 or type(value['runtime_seconds']) is not int or value['runtime_seconds'] not in RUNTIMES:raise ValueError('signal_invalid_settings')
    return dict(value)

class SignalSession:
    def __init__(self,root,clock=time.time):
        self.root=Path(root);self.path=self.root/'signal-control.json';self.clock=clock;self.lock=RLock();self.error=None
        self.value={'version':1,'config':dict(DEFAULT_DELIVERY),'session':None}
        if self.path.exists():
            try:
                value=json.loads(self.path.read_text(encoding='utf-8'));self._validate(value);self.value=value
                s=value['session']
                if s:
                    for row in s['entries']:
                        if row['state']=='pending':row['state']='unknown';s['counts']['unknown']+=1
                    if s['state']=='RUNNING':s['state']='RESTART_REQUIRED'
            except (OSError,ValueError,TypeError,KeyError,ArithmeticError):self.error='signal_storage_invalid'

    def _now(self):
        now=self.clock()
        if type(now) not in (int,float) or not math.isfinite(now):raise ValueError('signal_invalid_clock')
        return now

    @staticmethod
    def _validate(value):
        if not isinstance(value,dict) or set(value)!={'version','config','session'} or type(value['version']) is not int or value['version']!=1:raise ValueError('signal_storage_invalid')
        validate_delivery(value['config']);s=value['session']
        if s is None:return
        if not isinstance(s,dict) or set(s)!={'id','policy','identity_hash','started_at','deadline','state','config','counts','entries'}:raise ValueError('signal_storage_invalid')
        validate_delivery(s['config']);validate_policy(s['policy'])
        if not re.fullmatch('[a-f0-9]{24}',str(s['id'])) or not re.fullmatch('[a-f0-9]{64}',str(s['identity_hash'])) or s['state'] not in ('RUNNING','PAUSED','RESTART_REQUIRED','UNCERTAIN'):raise ValueError('signal_storage_invalid')
        if type(s['started_at']) not in (int,float) or not math.isfinite(s['started_at']):raise ValueError('signal_storage_invalid')
        expected=s['started_at']+s['config']['runtime_seconds'] if s['config']['runtime_seconds'] else None
        if s['deadline']!=expected:raise ValueError('signal_storage_invalid')
        counts=s['counts'];rows=s['entries']
        if not isinstance(counts,dict) or set(counts)!={'attempted','accepted','unknown','rejected'} or any(type(n) is not int or n<0 for n in counts.values()) or not isinstance(rows,list) or len(rows)>1000:raise ValueError('signal_storage_invalid')
        keys=set();pending=0;seen={'accepted':0,'unknown':0,'rejected':0}
        for row in rows:
            if not isinstance(row,dict) or set(row)!={'key','state','receipt_id'} or not re.fullmatch('[a-f0-9]{64}',str(row['key'])) or row['key'] in keys or row['state'] not in ('pending','accepted','unknown','rejected'):raise ValueError('signal_storage_invalid')
            keys.add(row['key'])
            if row['state']=='accepted':
                if type(row['receipt_id']) is not int or row['receipt_id']<=0:raise ValueError('signal_storage_invalid')
            elif row['receipt_id'] is not None:raise ValueError('signal_storage_invalid')
            if row['state']=='pending':pending+=1
            else:seen[row['state']]+=1
        if pending>1 or counts['attempted']!=sum(counts[k] for k in ('accepted','unknown','rejected'))+pending or any(seen[k]>counts[k] for k in seen):raise ValueError('signal_storage_invalid')
        used=counts['accepted']+counts['unknown']+pending
        if s['config']['max_signals'] and used>s['config']['max_signals']:raise ValueError('signal_storage_invalid')

    def _write(self,path,value):
        path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix('.tmp')
        with temp.open('w',encoding='utf-8') as handle:json.dump(value,handle,ensure_ascii=False,allow_nan=False);handle.flush();os.fsync(handle.fileno())
        os.replace(temp,path)

    def _commit(self,value):
        if self.error:raise ValueError(self.error)
        self._validate(value)
        try:self._write(self.path,value)
        except OSError:self.error='signal_storage_write_failed';raise ValueError(self.error) from None
        self.value=deepcopy(value)

    @property
    def active(self):return self.value['session'] is not None

    def _phase(self,s,now):
        if not s:return 'IDLE'
        pending=sum(r['state']=='pending' for r in s['entries']);used=s['counts']['accepted']+s['counts']['unknown']+pending
        if s['config']['max_signals'] and used>=s['config']['max_signals'] and not pending:return 'LIMIT_REACHED'
        if s['deadline'] is not None and now>=s['deadline']:return 'TIME_REACHED'
        return s['state']

    def status(self):
        with self.lock:
            s=self.value['session'];now=self._now();phase=self._phase(s,now)
            if not s:return {'ready':not self.error,'error':self.error,'config':deepcopy(self.value['config']),'session':None}
            counts=s['counts'];pending=sum(r['state']=='pending' for r in s['entries']);used=counts['accepted']+counts['unknown']+pending
            public={k:deepcopy(s[k]) for k in ('id','policy','started_at','deadline','config')}
            public.update(state=phase,counts=dict(counts,pending=pending,used=used),remaining_count=max(0,s['config']['max_signals']-used) if s['config']['max_signals'] else None,remaining_seconds=max(0,s['deadline']-now) if s['deadline'] is not None else None,can_resume=not self.error and not pending and phase in ('PAUSED','RESTART_REQUIRED','UNCERTAIN'))
            return {'ready':not self.error,'error':self.error,'config':deepcopy(self.value['config']),'session':public}

    def matches(self,policy,config,identity):
        s=self.value['session'];return bool(s and policy_id(s['policy'])==policy_id(policy) and s['config']==validate_delivery(config) and s['identity_hash']==identity)

    def start(self,policy,config,identity):
        policy=validate_policy(policy);config=validate_delivery(config)
        if not re.fullmatch('[a-f0-9]{64}',str(identity)):raise ValueError('signal_destination_unavailable')
        with self.lock:
            if self.error:raise ValueError(self.error)
            old=self.value['session']
            if old and any(row['state']=='pending' for row in old['entries']):raise ValueError('signal_delivery_in_flight')
            if old:
                try:self._write(self.root/'signal-sessions'/(old['id']+'.json'),self.value)
                except OSError:self.error='signal_storage_write_failed';raise ValueError(self.error) from None
            now=self._now();s={'id':secrets.token_hex(12),'policy':policy,'identity_hash':identity,'started_at':now,'deadline':now+config['runtime_seconds'] if config['runtime_seconds'] else None,'state':'RUNNING','config':config,'counts':{'attempted':0,'accepted':0,'unknown':0,'rejected':0},'entries':[]}
            self._commit({'version':1,'config':config,'session':s});return self.status()

    def resume(self,policy,config,identity):
        with self.lock:
            if not self.matches(policy,config,identity):raise ValueError('signal_new_session_required')
            status=self.status()['session']
            if not status['can_resume']:raise ValueError('signal_'+status['state'].lower())
            value=deepcopy(self.value);value['session']['state']='RUNNING';self._commit(value);return self.status()

    def pause(self,uncertain=False):
        with self.lock:
            if not self.active:return self.status()
            value=deepcopy(self.value);value['session']['state']='UNCERTAIN' if uncertain else 'PAUSED';self._commit(value);return self.status()

    def allow(self,key=None):
        with self.lock:
            s=self.value['session']
            if self.error or not s or self._phase(s,self._now())!='RUNNING':return False
            if key is not None:return any(r['key']==key and r['state']=='pending' for r in s['entries'])
            pending=any(r['state']=='pending' for r in s['entries']);used=s['counts']['accepted']+s['counts']['unknown']
            return not pending and (not s['config']['max_signals'] or used<s['config']['max_signals'])

    def reserve(self,key):
        if not re.fullmatch('[a-f0-9]{64}',str(key)):raise ValueError('signal_invalid_key')
        with self.lock:
            if not self.allow():raise ValueError('signal_session_not_running')
            s=self.value['session']
            if any(row['key']==key for row in s['entries']):raise ValueError('signal_already_attempted')
            value=deepcopy(self.value);s=value['session'];s['entries']=s['entries'][-999:]+[{'key':key,'state':'pending','receipt_id':None}];s['counts']['attempted']+=1;self._commit(value);return self.status()

    def finish(self,key,state,receipt_id=None,*,keep_running=False):
        if state not in ('accepted','unknown','rejected') or state=='accepted' and (type(receipt_id) is not int or receipt_id<=0) or state!='accepted' and receipt_id is not None:raise ValueError('signal_invalid_receipt')
        with self.lock:
            value=deepcopy(self.value);s=value['session'];row=next((r for r in s['entries'] if r['key']==key),None) if s else None
            if not row:raise ValueError('signal_unknown_attempt')
            if row['state']!='pending':
                if row['state']==state and row['receipt_id']==receipt_id:return self.status()
                raise ValueError('signal_receipt_conflict')
            row.update(state=state,receipt_id=receipt_id);s['counts'][state]+=1
            if state=='unknown' and not keep_running:s['state']='UNCERTAIN'
            self._commit(value);return self.status()
