"""Read-only browser-observed candles. No broker account, orders or network client."""
from collections import deque
from copy import deepcopy
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from hashlib import sha256
import json,math,re
from threading import Lock

from sniper.engine import Candle,Config
from sniper.intelligence import AgentConfig,build_features
from .analysis import snapshot
from .chart_binding import AGENTS,utcnow
from .market_intelligence import analyze as analyze_market
from .entry_stability import SAMPLE_WINDOW_SECONDS, sampled_movement


def fresh_market_tick(value,now):
    return type(value) in (int,float) and math.isfinite(value) and -3<=now.timestamp()-value<10


def candle_prices(row):
    if any(type(row[k]) not in (int,float,str) for k in ('open','high','low','close')):raise ValueError('invalid_candle_price')
    op,hi,lo,cl=[Decimal(str(row[k])) for k in ('open','high','low','close')]
    if any(not x.is_finite() or x<=0 or not math.isfinite(float(x)) or float(x)==0 for x in (op,hi,lo,cl)):raise ValueError('invalid_candle_price')
    if not lo<=min(op,cl)<=max(op,cl)<=hi:raise ValueError('invalid_ohlc')
    return op,hi,lo,cl


class LiveFeed:
    def __init__(self,binding,root,payout_guard=None,account_modes=('demo',),*,source_scope=None):
        if not account_modes or not set(account_modes)<= {'demo','real'}:raise ValueError('invalid_account_modes')
        self.binding=binding;self.account_modes=tuple(account_modes);self.root=root;self.lock=Lock();self.current=None;self.raw_current=None;self.payout_guard=payout_guard
        self.source_scope=source_scope
        self.entry_samples=deque(maxlen=256);self.sample_context=None

    def update(self,payload,now=None):
        now=now or utcnow();chart=self.binding.view(now)
        required={'state','context_id','bars','symbol','period','last_tick','event','schema','adapter_sha256'}
        try:
            observing=isinstance(payload,dict) and payload.get('state')=='observing'
            historical=isinstance(payload,dict) and payload.get('state')=='history_only'
            price=None
            preview=isinstance(payload,dict) and (observing or payload.get('state')=='ready' and 'last_price' in payload)
            if historical:required.add('last_price')
            if preview:
                required.add('last_price')
                if 'forming' in payload:required.add('forming')
            if not isinstance(payload,dict) or set(payload)!=required:raise ValueError('invalid_browser_candles')
            if not chart or not chart['fresh'] or chart['context_id']!=payload['context_id']:raise ValueError('chart_changed')
            if chart['state']!='observed':raise ValueError('chart_unavailable')
            if chart['account_mode'] not in self.account_modes:raise ValueError('chart_demo_required')
            if not re.fullmatch('[a-f0-9]{64}',str(payload['adapter_sha256'])):raise ValueError('invalid_adapter_digest')
            if payload['state'] not in ('ready','waiting','observing','history_only'):raise ValueError('invalid_feed_state')
            if payload['state']=='waiting':
                with self.lock:
                    self.entry_samples.clear();self.sample_context=None
                    self.raw_current=None;self.current={'context_id':chart['context_id'],'state':'browser_feed_waiting','snapshot':None,'received_at':now.isoformat(),'bars':0}
                return {'state':'browser_feed_waiting'}
            expected=(chart['asset'] or '').replace('/','')+('_otc' if chart['otc'] else '')
            if payload['symbol']!=expected or payload['period']!=chart['step_seconds'] or type(payload['period']) is not int:raise ValueError('chart_binding_mismatch')
            if observing:
                if (payload['event'],payload['schema'])!=('observed_ticks','tick_ohlc'):raise ValueError('unknown_candle_schema')
            elif payload['event'] not in ('history/list/v2','history/load') or payload['schema'] not in ('v2_time_open_close_high_low','named_ohlc'):raise ValueError('unknown_candle_schema')
            if preview:
                price=payload['last_price']
                if type(price) not in (int,float) or not math.isfinite(price) or price<=0:raise ValueError('invalid_candle_price')
            tick=payload['last_tick']
            if historical:
                price=payload['last_price']
                if price is not None and (type(price) not in (int,float) or not math.isfinite(price) or price<=0):raise ValueError('invalid_candle_price')
                if not fresh_market_tick(tick,now):price=None;tick=None
            elif not fresh_market_tick(tick,now):raise ValueError('browser_feed_stale')
            raw=payload['bars'];period=payload['period']
            if not isinstance(raw,list) or not (0 if observing else 1)<=len(raw)<=500:raise ValueError('invalid_browser_candles')
            candles=[]
            for row in raw:
                if not isinstance(row,dict) or set(row)!={'time','open','high','low','close'}:raise ValueError('invalid_browser_candles')
                t=row['time']
                if type(t) is not int or not 1500000000<=t<2200000000 or t%period:raise ValueError('invalid_candle_time')
                op,hi,lo,cl=candle_prices(row)
                if candles and (t<=candles[-1].timestamp.timestamp() if historical else t-candles[-1].timestamp.timestamp()!=period):raise ValueError('candle_gap')
                if t+period>now.timestamp() or (not historical and t+period>tick+3):raise ValueError('forming_or_future_candle')
                candles.append(Candle(datetime.fromtimestamp(t,timezone.utc),op,hi,lo,cl))
            if not historical and raw and now.timestamp()-(raw[-1]['time']+period)>period*2:raise ValueError('browser_feed_stale')
            fingerprint=sha256(json.dumps(raw,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            guard=self.payout_guard.check(chart['asset']+(' (OTC)' if chart['otc'] else ''),None,now) if self.payout_guard else None
            key=chart['context_id']+fingerprint+payload['adapter_sha256']+str(guard['quote']['payout_bps'] if guard and guard.get('quote') else '')
            data={'kind':'quotex-browser-observed','source':'Passive market frames received by the user-opened Quotex '+chart['account_mode'].title()+' chart; not an independent licensed feed',
                  'asset':chart['asset']+(' (OTC)' if chart['otc'] else ''),'sha256':fingerprint,
                  'workspace_binding':{k:chart[k] for k in ('context_id','asset','otc','step_seconds','page_origin','account_mode')},
                  'capture':{'method':'browser_received_market_frames','event':payload['event'],'schema':payload['schema'],'adapter_sha256':payload['adapter_sha256'],'account_mode_basis':'visible rendered '+chart['account_mode'].title()+' badge; not account authentication',
                             'synthetic':False,'independently_verified':False,'payout_basis':'fixed research assumption 0.80; not read from the broker'}}
            if self.source_scope:data['workspace_binding']['source_scope']=self.source_scope
            if chart.get('binding_basis'):data.update(binding_mode='passive_pair_stream',parent_context_id=chart.get('parent_context_id'),binding_basis=chart['binding_basis'])
            rows=[{'time':c.timestamp.isoformat(),**{k:str(getattr(c,k)) for k in ('open','high','low','close')}} for c in candles]
            if historical:
                data.update(kind='quotex-history-observed',source='Historic OHLC received from the open chart; display only')
                data['capture'].update(method='browser_received_historical_market_frames',payout_basis=None)
                entry={'context_id':chart['context_id'],'received_at':now.isoformat(),'last_tick':tick}
                source={'asset':data['asset'],'assumptions':{'step_seconds':period},'data':data,'chart':rows,'last_price':price}
                with self.lock:
                    self.entry_samples.clear();self.sample_context=None
                    self.raw_current=dict(entry,source=source,historical=True)
                    self.current=dict(entry,state='browser_history_observation',snapshot=None,bars=len(raw))
                return {'state':'browser_history_observation','bars':len(raw),'recomputed':False}
            live=None
            if 'forming' in payload:
                partial=payload['forming']
                if not isinstance(partial,dict) or set(partial)!={'time','open','high','low','close'}:raise ValueError('invalid_forming_observation')
                start=partial['time']
                if type(start) is not int or start%period or not start<=tick<start+period or (raw and raw[-1]['time']>=start):raise ValueError('invalid_forming_observation')
                op,hi,lo,cl=candle_prices(partial)
                if cl!=Decimal(str(price)):raise ValueError('invalid_forming_observation')
                live={'time':start,'open':float(op),'high':float(hi),'low':float(lo),'close':float(cl),'closed':False,'used_for_signal':False}
            if preview and period in (60,300):
                with self.lock:
                    if self.sample_context!=chart['context_id']:
                        self.sample_context=chart['context_id'];self.entry_samples.clear()
                    if not self.entry_samples or self.entry_samples[-1][0]<tick:
                        self.entry_samples.append((tick,price))
                    while self.entry_samples and self.entry_samples[0][0]<tick-SAMPLE_WINDOW_SECONDS:
                        self.entry_samples.popleft()
            if observing:
                data.update(kind='quotex-tick-observed',source='Chart-only OHLC accumulated from live price ticks in this session')
                data['capture'].update(method='passive_ticks_aggregated',payout_basis=None)
                entry={'context_id':chart['context_id'],'received_at':now.isoformat(),'last_tick':tick}
                source={'asset':data['asset'],'assumptions':{'step_seconds':period},'data':data,'chart':rows,'last_price':price}
                with self.lock:
                    self.raw_current=dict(entry,source=source,live=live)
                    self.current=dict(entry,state='browser_tick_observation',snapshot=None,bars=len(raw))
                return {'state':'browser_tick_observation','bars':len(raw),'recomputed':False}
            if guard:data['payout_guard_required']=True
            with self.lock:self.raw_current={'context_id':chart['context_id'],'received_at':now.isoformat(),'last_tick':tick,'live':live,'source':{'asset':data['asset'],'assumptions':{'step_seconds':period},'data':data,'chart':rows,'last_price':price}}
            if guard and not guard['allowed']:
                with self.lock:self.current={'context_id':chart['context_id'],'state':guard['reason'],'snapshot':None,'received_at':now.isoformat(),'last_tick':tick,'bars':len(raw)}
                return {'state':guard['reason'],'bars':len(raw),'recomputed':False}
            with self.lock:
                if self.current and self.current.get('key')==key:
                    self.current.update(received_at=now.isoformat(),last_tick=tick)
                    return {'state':self.current['state'],'bars':len(raw),'recomputed':False}
            cfg=Config(step_seconds=period)
            if guard:
                from dataclasses import replace
                cfg=replace(cfg,payout=Decimal(guard['quote']['payout_bps'])/10000)
                data['capture']['payout_basis']='visible selected asset and duration; not independently verified';data['capture']['payout']=guard['quote']
            ac=AgentConfig()
            frames=build_features(candles,cfg,ac)
            result=snapshot(candles,cfg,ac,data,False,now,frames=frames)
            result['intelligence']=analyze_market(candles,period,now,frames=frames)
            result.update(mode='BROWSER_OBSERVED_RESEARCH_ONLY',freshness='browser_observed_closed_bars')
            entry={'key':key,'context_id':chart['context_id'],'state':'browser_candles_analysis','snapshot':result,'received_at':now.isoformat(),'last_tick':tick,'bars':len(raw),'observed_chart':rows}
            self.root.mkdir(parents=True,exist_ok=True)
            # Latest evidence only; append bounded signal provenance on a new completed bar.
            temp=self.root/'latest.tmp';temp.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8');temp.replace(self.root/'latest.json')
            log=self.root/'signals.jsonl'
            if log.exists() and log.stat().st_size>2_000_000:log.replace(self.root/'signals.previous.jsonl')
            with log.open('a',encoding='utf-8') as stream:stream.write(json.dumps({k:result[k] for k in ('signal_id','asset','available_at','analyzed_at','decision','provenance','data')},ensure_ascii=False,allow_nan=False)+'\n')
            with self.lock:self.current=entry
            return {'state':entry['state'],'bars':len(raw),'recomputed':True}
        except (ValueError,InvalidOperation,OverflowError,TypeError) as exc:
            reason=str(exc)
            with self.lock:
                self.entry_samples.clear();self.sample_context=None
                self.raw_current=None;self.current={'context_id':chart['context_id'] if chart else None,'state':'browser_feed_invalid','snapshot':None,'received_at':now.isoformat(),'bars':0,'error':reason if re.fullmatch('[a-z_]{3,60}',reason) else 'invalid_browser_candles'}
            raise ValueError(str(exc)) from exc

    def overlay(self,base,now=None):
        now=now or utcnow();chart=base['chart']
        with self.lock:
            entry=deepcopy(self.current);raw=deepcopy(self.raw_current)
            samples=tuple(self.entry_samples) if chart and self.sample_context==chart.get('context_id') else ()
        if not entry:return base
        reason=entry['state'];result=None
        if not chart or not chart['fresh']:reason='chart_context_stale'
        elif chart['state']!='observed':reason='chart_unavailable'
        elif chart['context_id']!=entry['context_id']:reason='chart_changed'
        elif chart['account_mode'] not in self.account_modes:reason='chart_demo_required'
        elif not 0<=(now-datetime.fromisoformat(entry['received_at'])).total_seconds()<10:reason='browser_feed_stale'
        elif entry.get('snapshot'):
            candidate=entry['snapshot'];age=(now-datetime.fromisoformat(candidate['available_at'])).total_seconds()
            if not fresh_market_tick(entry['last_tick'],now) or age<0 or age>chart['step_seconds']*2:reason='browser_feed_stale'
            else:result=candidate;result['age_seconds']=age
        name=chart['asset']+(' (OTC)' if chart['otc'] else '') if chart and chart['asset'] else ''
        guard=self.payout_guard.check(name,None,now) if self.payout_guard else None
        if guard and not guard['allowed']:
            if result is not None:reason=guard['reason']
            result=None
        raw_ok=bool(raw and chart and chart['fresh'] and chart['state']=='observed' and chart['account_mode'] in self.account_modes and chart['context_id']==raw['context_id'] and 0<=(now-datetime.fromisoformat(raw['received_at'])).total_seconds()<10 and (raw.get('historical') or fresh_market_tick(raw['last_tick'],now)))
        raw_source=raw['source'] if raw_ok else None
        if raw_source and raw.get('historical') and not fresh_market_tick(raw['last_tick'],now):raw_source['last_price']=None
        agents=result['agents'] if result else [{'agent':name,'vote':'ABSTAIN','score':0,'reasons':[reason],'evidence':{}} for name in AGENTS]
        live=raw.get('live') if raw_ok else None
        if live and not live['time']<=now.timestamp()<live['time']+chart['step_seconds']:live=None
        atr=(((result or {}).get('intelligence') or {}).get('trend') or {}).get('atr')
        movement=sampled_movement(samples,now.timestamp(),atr) if result and samples else None
        return dict(base,chart=dict(chart,price_feed_connected=result is not None) if chart else None,state=reason,snapshot=result,job_id=None,agents=agents,price_feed_connected=result is not None,
                    payout=guard,raw_price_connected=raw_ok,raw_source=raw_source,observed_chart=raw_source['chart'] if raw_source else [],live=live,entry_movement=movement,feed={'kind':'quotex-browser-observed','bars':entry['bars'],'received_at':entry['received_at'],'last_tick':entry.get('last_tick'),'error':entry.get('error') if reason=='browser_feed_invalid' else None},actionable=False,execution_enabled=False)
