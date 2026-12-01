"""Bind research files to observed chart metadata without claiming a price feed."""
from datetime import datetime,timezone
from hashlib import sha256
import json,re,secrets
from threading import Lock

ORIGINS={'https://quotex.com','https://www.quotex.com','https://qxbroker.com','https://www.qxbroker.com'}
INTERVALS={5,10,15,30,60,120,180,300,600,900,1800,3600,14400,86400}
TTL_SECONDS=10
AGENTS=('price_action','technical','market_regime','risk_gate','ml','decision')

def utcnow():return datetime.now(timezone.utc)

def asset_identity(value):
    if not isinstance(value,str):raise ValueError('invalid_chart_asset')
    name=value.strip().upper()
    otc=name.endswith(' (OTC)') or name.endswith(' OTC')
    if otc:name=re.sub(r'\s+(?:\(OTC\)|OTC)$','',name)
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9./ _-]{0,39}',name):raise ValueError('invalid_chart_asset')
    return name,otc

class ChartBinding:
    def __init__(self):self.lock=Lock();self.current=None

    def update(self,payload,now=None):
        now=now or utcnow()
        fields={'state','asset','otc','step_seconds','account_mode','page_origin'}
        if not isinstance(payload,dict) or set(payload)!=fields:raise ValueError('invalid_chart_context')
        value=dict(payload)
        if value['state'] not in ('observed','unavailable'):raise ValueError('invalid_chart_context')
        if value['account_mode'] not in ('demo','real','unknown'):raise ValueError('invalid_chart_context')
        if value['page_origin'] is not None and value['page_origin'] not in ORIGINS:raise ValueError('invalid_chart_origin')
        if value['asset'] is not None:
            name,otc=asset_identity(value['asset'])
            if otc or name!=value['asset'] or type(value['otc']) is not bool:raise ValueError('invalid_chart_asset')
        elif value['otc'] is not None:raise ValueError('invalid_chart_context')
        interval=value['step_seconds']
        if interval is not None and (type(interval) is not int or interval not in INTERVALS):raise ValueError('invalid_chart_interval')
        if value['state']=='observed' and value['page_origin'] not in ORIGINS:raise ValueError('invalid_chart_origin')
        with self.lock:
            previous=self.current
            age=(now-datetime.fromisoformat(previous['received_at'])).total_seconds() if previous else None
            same=previous and 0<=age<=TTL_SECONDS and all(previous[k]==value[k] for k in fields)
            value['context_id']=previous['context_id'] if same else sha256(
                json.dumps([value,secrets.token_hex(16)],sort_keys=True,separators=(',',':')).encode()
            ).hexdigest()
            value['context_started_at']=previous.get('context_started_at',now.isoformat()) if same else now.isoformat()
            value['received_at']=now.isoformat()
            value['price_feed_connected']=False
            self.current=value
        return self.view(now)

    def view(self,now=None):
        now=now or utcnow()
        with self.lock:value=dict(self.current) if self.current else None
        if value is None:return None
        value['age_seconds']=(now-datetime.fromisoformat(value['received_at'])).total_seconds()
        value['fresh']=0<=value['age_seconds']<=TTL_SECONDS
        return value

    def bind(self,requested,cfg,data,now=None):
        if requested is None:return None
        if not isinstance(requested,dict) or set(requested)!={'context_id'}:raise ValueError('invalid_chart_binding')
        chart=self.view(now)
        if not chart or not chart['fresh']:raise ValueError('chart_context_stale')
        if chart['state']!='observed' or chart['asset'] is None or chart['step_seconds'] is None:raise ValueError('chart_identity_unavailable')
        if chart['account_mode'] not in ('demo','real'):raise ValueError('chart_account_unverified')
        if requested['context_id']!=chart['context_id']:raise ValueError('chart_changed')
        if data['kind']=='synthetic':raise ValueError('synthetic_cannot_bind_to_broker')
        if asset_identity(data['asset'])!=(chart['asset'],chart['otc']):raise ValueError('chart_asset_mismatch')
        if cfg.step_seconds!=chart['step_seconds']:raise ValueError('chart_interval_mismatch')
        return {key:chart[key] for key in ('context_id','asset','otc','step_seconds','page_origin','account_mode','received_at')}

    def summary(self,jobs,now=None):
        now=now or utcnow();chart=self.view(now)
        reason='no_bound_data';snapshot=None;job_id=None
        if not chart or chart['state']!='observed':reason='chart_unavailable'
        elif not chart['fresh']:reason='chart_context_stale'
        elif chart['account_mode'] not in ('demo','real'):reason='chart_account_unverified'
        elif chart['asset'] is None or chart['step_seconds'] is None:reason='chart_identity_unavailable'
        else:
            bound=[job for job in jobs if job.get('workspace_binding')]
            matching=[job for job in bound if job['workspace_binding']['context_id']==chart['context_id']]
            if bound and not matching:reason='chart_changed'
            ready=[job for job in matching if job.get('status')=='complete' and job.get('result')]
            if ready:
                job=max(ready,key=lambda value:value['created_at']);candidate=job['result']['snapshot']
                binding=job['workspace_binding']
                try:
                    available=datetime.fromisoformat(candidate['available_at'])
                    age=(now-available).total_seconds()
                    same=(asset_identity(candidate['asset'])==(chart['asset'],chart['otc']) and candidate['assumptions']['step_seconds']==chart['step_seconds'] and candidate['data'].get('workspace_binding')==binding)
                except (ValueError,KeyError,TypeError):same=False;age=-1
                if not same:reason='chart_binding_mismatch'
                elif age<0 or age>max(10,chart['step_seconds']*2):reason='chart_data_stale'
                elif candidate['data']['kind']=='synthetic':reason='synthetic_cannot_bind_to_broker'
                else:reason='bound_csv_research';snapshot=candidate;job_id=job['id']
            elif any(job.get('status') in ('queued','running') for job in matching):reason='bound_analysis_running'
        return {'state':reason,'chart':chart,'snapshot':snapshot,'job_id':job_id,
                'agents':snapshot['agents'] if snapshot else [{'agent':name,'vote':'ABSTAIN','score':0,'reasons':[reason],'evidence':{'numeric_price_feed_connected':False}} for name in AGENTS],
                'actionable':False,'execution_enabled':False,'price_feed_connected':False,'source_provenance_verified':False}
