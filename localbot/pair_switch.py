"""Single bounded request to select a user-chosen visible instrument."""
from copy import deepcopy
from threading import RLock
import re,secrets,time

class PairSwitch:
    def __init__(self,inventory,clock=time.time):
        self.inventory=inventory;self.clock=clock;self.lock=RLock();self.job=None
        self.health_event=lambda target,state:None
    def _expire(self):
        if self.job and self.job['state'] in ('queued','running') and self.clock()-self.job['requested_at']>=25:
            self.job.update(state='failed',reason='timeout')
            self.health_event('switch','timeout')
    def request(self,payload,*,rotation_from=None,duration_seconds=60,allow_unrecognized_current=False,radar_expires_at=None):
        if not isinstance(payload,dict) or set(payload)!={'asset'} or not isinstance(payload['asset'],str) or not re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?',payload['asset']):raise ValueError('pair_switch_invalid')
        with self.lock:
            self._expire()
            if payload['asset'] not in self.inventory().get('pairs',[]):raise ValueError('pair_switch_unknown')
            if self.job and self.job['state'] in ('queued','running'):
                if rotation_from or not self.job.get('rotation_from') or self.job['state']!='queued':
                    raise ValueError('pair_switch_busy')
            self.job={'id':secrets.token_hex(12),'asset':payload['asset'],'state':'queued','reason':None,'requested_at':self.clock(),'duration_seconds':duration_seconds}
            if rotation_from:self.job['rotation_from']=rotation_from
            if allow_unrecognized_current:self.job['allow_unrecognized_current']=True
            if radar_expires_at is not None:self.job['radar_expires_at']=radar_expires_at
            return deepcopy(self.job)
    def status(self):
        with self.lock:self._expire();return deepcopy(self.job) if self.job else {'state':'idle'}
    def claim(self):
        with self.lock:
            self._expire()
            if not self.job or self.job['state']!='queued':return None
            self.job['state']='running'
            self.health_event('switch','switching')
            return deepcopy(self.job)
    def cancel(self,*,rotation_only=False):
        with self.lock:
            self._expire()
            if self.job and self.job['state'] in ('queued','running') and (not rotation_only or self.job.get('rotation_from')):
                self.job.update(state='failed',reason='interrupted')
                self.health_event('switch','idle')
            return deepcopy(self.job) if self.job else {'state':'idle'}
    def finish(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'id','state','reason'} or not isinstance(payload['id'],str) or not re.fullmatch('[a-f0-9]{24}',payload['id']) or payload['state'] not in ('complete','failed') or payload['reason'] not in ('selected','already_selected','not_found','ambiguous','interrupted','unavailable','timeout') or (payload['state']=='complete')!=(payload['reason'] in ('selected','already_selected')):raise ValueError('pair_switch_invalid_result')
        with self.lock:
            self._expire()
            if not self.job or self.job['id']!=payload['id'] or self.job['state']!='running':raise ValueError('pair_switch_stale')
            self.job.update(state=payload['state'],reason=payload['reason'])
            if payload['state']=='complete':
                self.health_event('switch','selected')
            elif payload['reason']!='interrupted':
                self.health_event('switch','timeout' if payload['reason']=='timeout' else 'failed')
            else:
                self.health_event('switch','idle')
            return deepcopy(self.job)
