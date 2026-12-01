"""Fresh visible payout gate. Demo by default; Real observation is explicit opt-in."""
from copy import deepcopy
from datetime import datetime,timezone
from threading import RLock
import re

MIN_PAYOUT_BPS=8000
RADAR_MIN_PAYOUT_BPS=MIN_PAYOUT_BPS
MAX_AGE_SECONDS=5

class PayoutGuard:
    def __init__(self,binding,account_modes=('demo',),*,minimum_payout_bps=MIN_PAYOUT_BPS):
        if not account_modes or not set(account_modes)<= {'demo','real'}:raise ValueError('invalid_account_modes')
        self.binding=binding;self.account_modes=tuple(account_modes);self.lock=RLock();self.current=None
        self.minimum_payout_bps=minimum_payout_bps
    def update(self,payload,now=None):
        now=now or datetime.now(timezone.utc);context=self.binding.view(now)
        with self.lock:
            self.current=None  # Invalid or empty evidence can never keep a former permission alive.
            if not isinstance(payload,dict) or set(payload)!={'context_id','quote','adapter_sha256'} or not re.fullmatch('[a-f0-9]{64}',str(payload.get('adapter_sha256'))):raise ValueError('invalid_payout_evidence')
            if not context or not context['fresh'] or context['state']!='observed' or context['account_mode'] not in self.account_modes or context['context_id']!=payload['context_id']:return self.status(now)
            q=payload['quote']
            if q is None:return self.status(now)
            if not isinstance(q,dict) or set(q)!={'asset','duration_seconds','payout_bps','basis'}:raise ValueError('invalid_payout_evidence')
            name=context['asset']+(' (OTC)' if context['otc'] else '') if context['asset'] else None
            if q['asset']!=name or q['basis']!='visible_selected_asset_and_duration' or type(q['duration_seconds']) is not int or q['duration_seconds'] not in (60,300) or type(q['payout_bps']) is not int or not 0<=q['payout_bps']<=10000:raise ValueError('invalid_payout_evidence')
            self.current=dict(q,context_id=context['context_id'],observed_at=now.isoformat(),adapter_sha256=payload['adapter_sha256'])
            return self.status(now)
    def check(self,asset,duration=None,now=None):
        now=now or datetime.now(timezone.utc);context=self.binding.view(now)
        with self.lock:q=deepcopy(self.current)
        reason='payout_unknown'
        if not context or not context['fresh'] or context['state']!='observed' or context['account_mode'] not in self.account_modes:reason='payout_demo_required'
        elif q:
            if q['context_id']!=context['context_id'] or q['asset']!=asset:reason='payout_identity_mismatch'
            elif not 0<=(now-datetime.fromisoformat(q['observed_at'])).total_seconds()<MAX_AGE_SECONDS:reason='payout_stale'
            elif duration is not None and q['duration_seconds']!=duration:reason='payout_duration_mismatch'
            elif q['payout_bps']<self.minimum_payout_bps:reason='payout_below_minimum'
            else:reason='payout_allowed'
        return {'allowed':reason=='payout_allowed','reason':reason,'minimum_payout_bps':self.minimum_payout_bps,'quote':q,'is_winning_probability':False}
    def status(self,now=None):
        context=self.binding.view(now);asset=context['asset']+(' (OTC)' if context['otc'] else '') if context and context['asset'] else ''
        return self.check(asset,None,now)
