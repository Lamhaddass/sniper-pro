"""Bounded explicit synchronization of 1M/5M chart and expiry settings."""
from copy import deepcopy
from threading import RLock
import secrets,time

class DurationSync:
 def __init__(self,clock=time.time):self.clock=clock;self.lock=RLock();self.job=None
 def _expire(self):
  if self.job and self.job['state'] in ('queued','running') and self.clock()-self.job['requested_at']>=25:self.job.update(state='failed',reason='timeout')
 def request(self,payload,*,settings=None):
  if not isinstance(payload,dict) or set(payload)!={'seconds'} or type(payload['seconds']) is not int or payload['seconds'] not in (60,300):raise ValueError('duration_sync_invalid')
  with self.lock:
   self._expire()
   if self.job and self.job['state'] in ('queued','running'):raise ValueError('duration_sync_busy')
   self.job={'id':secrets.token_hex(12),'seconds':payload['seconds'],'state':'queued','reason':None,'requested_at':self.clock()}
   if settings is not None:self.job['settings']=deepcopy(settings)
   return deepcopy(self.job)
 def status(self):
  with self.lock:self._expire();return deepcopy(self.job) if self.job else {'state':'idle'}
 def claim(self):
  with self.lock:
   self._expire()
   if not self.job or self.job['state']!='queued':return None
   self.job['state']='running';return deepcopy(self.job)
 def cancel(self):
  with self.lock:
   self._expire()
   if self.job and self.job['state'] in ('queued','running'):self.job.update(state='failed',reason='interrupted')
   return deepcopy(self.job) if self.job else {'state':'idle'}
 def cancel_settings(self):
  with self.lock:
   if self.job and self.job.get('settings'):self.cancel()
 def finish(self,payload):
  base={'id','state','reason'}
  if not isinstance(payload,dict) or set(payload) not in (base,base|{'fields'}) or payload['state'] not in ('complete','failed') or payload['reason'] not in ('matched','expiry_locked','amount_unverified','unavailable','interrupted','timeout') or (payload['state']=='complete')!=(payload['reason']=='matched'):raise ValueError('duration_sync_invalid_result')
  with self.lock:
   self._expire()
   if not self.job or payload['id']!=self.job['id'] or self.job['state']!='running':raise ValueError('duration_sync_stale')
   settings=self.job.get('settings')
   fields=payload.get('fields')
   if 'fields' in payload:
    if not settings or not isinstance(fields,dict) or set(fields)!={'candles','timer','investment_matched'} or type(fields['investment_matched']) is not bool:
     raise ValueError('duration_sync_invalid_result')
    if any(value is not None and (type(value) is not int or not 1<=value<=359999) for value in (fields['candles'],fields['timer'])):
     raise ValueError('duration_sync_invalid_result')
   if settings and payload['state']=='complete' and (not fields or fields['candles']!=settings['chart_seconds'] or fields['timer']!=settings['seconds'] or not fields['investment_matched']):
    raise ValueError('duration_sync_invalid_result')
   if fields:self.job['fields']=deepcopy(fields)
   self.job.update(state=payload['state'],reason=payload['reason']);return deepcopy(self.job)
