"""Registry of actually received pair streams; never invents unobserved feeds."""
from copy import deepcopy
from hashlib import sha256
from datetime import datetime
from pathlib import Path
from threading import RLock
import json,math,re,os
from .chart_binding import utcnow,INTERVALS,ORIGINS
from .live_feed import LiveFeed


class PairBinding:
    def __init__(self,parent,asset,otc,period):self.parent=parent;self.asset=asset;self.otc=otc;self.period=period
    def view(self,now=None):
        original=self.parent.view(now)
        if not original:return None
        value=dict(original,asset=self.asset,otc=self.otc,step_seconds=self.period,binding_basis='passively_received_pair_under_visible_account',parent_context_id=original['context_id'])
        value['context_id']=sha256(json.dumps([original['context_id'],self.asset,self.otc,self.period]).encode()).hexdigest()
        return value


class MarketWatch:
    CATALOG_MAX_AGE_SECONDS=900
    def __init__(self,parent,root,payout_guard=None):
        self.parent=parent;self.root=Path(root);self.lock=RLock();self.streams={};self.live={};self.catalog=set();self.last_at=None;self.payout_guard=payout_guard
        self.catalog_path=self.root/'catalog.json';self.discovery=None;self.catalog_from_cache=False;self.catalog_storage_error=None
        if self.catalog_path.is_file():
            try:
                value=json.loads(self.catalog_path.read_text(encoding='utf-8'))
                if not isinstance(value,dict) or set(value)!={'version','pairs','discovery'} or type(value['version']) is not int or value['version']!=1:raise ValueError('invalid_pair_catalog_storage')
                names=self._names(value['pairs']);discovery=self._stored_discovery(value['discovery'])
                if discovery and discovery['pair_count']>len(names):raise ValueError('invalid_pair_catalog_storage')
                self.catalog=set(names);self.discovery=discovery;self.catalog_from_cache=True
            except (ValueError,OSError,TypeError,KeyError):self.catalog_storage_error='invalid_pair_catalog_storage'

    @staticmethod
    def _names(names):
        if not isinstance(names,list) or len(names)>500 or any(not isinstance(n,str) or not re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?',n) for n in names):raise ValueError('invalid_pair_catalog')
        return sorted(set(names))

    @classmethod
    def _discovery(cls,value,names,now):
        fields={'source','complete','reason','page_origin','page_path','scanned_rows'}
        if not isinstance(value,dict) or set(value)!=fields or value['source'] not in ('visible_asset_menu','visible_selected_asset'):raise ValueError('invalid_pair_discovery')
        if type(value['complete']) is not bool or value['reason'] not in ('end_reached','visible_only','scroll_limit','timeout','interrupted','menu_unavailable','no_new_rows'):raise ValueError('invalid_pair_discovery')
        if value['complete'] and (value['source']!='visible_asset_menu' or value['reason']!='end_reached'):raise ValueError('invalid_pair_discovery')
        if value['page_origin'] not in ORIGINS or not isinstance(value['page_path'],str) or not re.fullmatch(r'/(?:[a-z]{2}(?:-[A-Z]{2})?/)?(?:demo-trade|trade)/?',value['page_path']):raise ValueError('invalid_pair_discovery')
        if type(value['scanned_rows']) is not int or value['scanned_rows']!=len(names) or not 0<=value['scanned_rows']<=500:raise ValueError('invalid_pair_discovery')
        return dict(value,observed_at=now.isoformat(),pair_count=len(names))

    @classmethod
    def _stored_discovery(cls,value):
        if value is None:return None
        fields={'source','complete','reason','page_origin','page_path','scanned_rows','observed_at','pair_count'}
        if not isinstance(value,dict) or set(value)!=fields or type(value['pair_count']) is not int or not 0<=value['pair_count']<=500:raise ValueError('invalid_pair_catalog_storage')
        stamp=datetime.fromisoformat(value['observed_at'])
        if stamp.tzinfo is None:raise ValueError('invalid_pair_catalog_storage')
        base={k:value[k] for k in fields-{'observed_at','pair_count'}}
        if value['source']=='visible_labels':
            if value['complete'] is not False or value['reason']!='visible_only' or value['page_origin'] is not None or value['page_path'] is not None or type(value['scanned_rows']) is not int or value['scanned_rows']!=value['pair_count']:raise ValueError('invalid_pair_catalog_storage')
        else:cls._discovery(base,['AAA/BBB']*value['pair_count'],stamp)
        return deepcopy(value)

    def _save_catalog(self,names,discovery):
        # Names and public provenance only. No market prices, account values or credentials.
        value={'version':1,'pairs':sorted(names),'discovery':discovery};temporary=self.catalog_path.with_suffix('.tmp')
        try:
            self.root.mkdir(parents=True,exist_ok=True)
            with temporary.open('w',encoding='utf-8') as handle:
                json.dump(value,handle,ensure_ascii=False,allow_nan=False);handle.flush();os.fsync(handle.fileno())
            os.replace(temporary,self.catalog_path)
        except OSError:
            self.catalog_storage_error='pair_catalog_write_failed';raise ValueError('pair_catalog_write_failed') from None
        self.catalog=set(names);self.discovery=deepcopy(discovery);self.catalog_storage_error=None

    def observe_pairs(self,payload,now=None):
        # Names only. A menu can cover the Demo badge; catalog discovery must
        # never manufacture a price stream or relax the separate Demo gate.
        if not isinstance(payload,dict) or set(payload) not in ({'pairs','adapter_sha256'},{'pairs','adapter_sha256','discovery'}) or not re.fullmatch('[a-f0-9]{64}',str(payload.get('adapter_sha256'))):raise ValueError('invalid_pair_catalog')
        now=now or utcnow();names=self._names(payload['pairs'])
        evidence=self._discovery(payload['discovery'],names,now) if 'discovery' in payload else None
        with self.lock:
            merged=set(sorted(self.catalog|set(names))[:500])
            # A closed picker exposes only the current label. It must not erase
            # the evidence from a completed/partial menu traversal.
            richer=self.discovery and self.discovery['source']=='visible_asset_menu'
            replace_evidence=evidence is not None and (evidence['source']=='visible_asset_menu' or not richer)
            next_discovery=evidence if replace_evidence else self.discovery
            if next_discovery is None and names:next_discovery={'source':'visible_labels','complete':False,'reason':'visible_only','page_origin':None,'page_path':None,'scanned_rows':len(names),'pair_count':len(names),'observed_at':now.isoformat()}
            if merged!=self.catalog or next_discovery!=self.discovery:self._save_catalog(merged,next_discovery)
            if replace_evidence or names and not richer:self.catalog_from_cache=False
        return self.inventory(now)
    def update(self,payload,now=None):
        try:return self._update(payload,now)
        except (ValueError,TypeError,OverflowError) as exc:
            self.invalidate();raise ValueError(str(exc)) from None
    def _update(self,payload,now=None):
        now=now or utcnow();parent=self.parent.view(now)
        if not isinstance(payload,dict) or set(payload)!={'context_id','books','catalog','adapter_sha256'}:raise ValueError('invalid_watch_payload')
        if not parent or not parent['fresh'] or parent['context_id']!=payload['context_id'] or parent['state']!='observed' or parent['account_mode'] not in ('demo','real'):raise ValueError('watch_observed_account_required')
        if not isinstance(payload['books'],list) or len(payload['books'])>32 or not isinstance(payload['catalog'],list) or len(payload['catalog'])>500:raise ValueError('invalid_watch_payload')
        if not re.fullmatch('[a-f0-9]{64}',str(payload['adapter_sha256'])):raise ValueError('invalid_adapter_digest')
        names=[]
        for name in payload['catalog']:
            if not isinstance(name,str) or not re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?',name):raise ValueError('invalid_watch_pair')
            names.append(name)
        updated=set();recomputed=False
        with self.lock:
            merged=set(sorted(self.catalog|set(names))[:500])
            if merged!=self.catalog:self._save_catalog(merged,self.discovery)
            self.last_at=now.isoformat()
            for item in payload['books']:
                if not isinstance(item,dict):raise ValueError('invalid_watch_book')
                item=dict(item);live=item.pop('live',None);symbol=item.get('symbol');period=item.get('period')
                if not isinstance(symbol,str) or not re.fullmatch(r'[A-Z]{6}(?:_otc)?',symbol) or type(period) is not int or period not in INTERVALS:raise ValueError('invalid_watch_pair')
                asset=symbol[:3]+'/'+symbol[3:6];otc=symbol.endswith('_otc');name=asset+(' (OTC)' if otc else '');key=(name,period)
                if key in updated:raise ValueError('duplicate_watch_pair')
                updated.add(key)
                if name not in self.catalog:self._save_catalog(set(sorted(self.catalog|{name})[:500]),self.discovery)
                if key not in self.streams:
                    if len(self.streams)>=32:self.streams.pop(next(iter(self.streams)))
                    binding=PairBinding(self.parent,asset,otc,period);self.streams[key]=LiveFeed(binding,self.root/sha256(str(key).encode()).hexdigest()[:20],self.payout_guard,account_modes=('demo','real'))
                stream=self.streams[key];item['context_id']=stream.binding.view(now)['context_id'];item['adapter_sha256']=payload['adapter_sha256']
                response=stream.update(item,now);recomputed|=response.get('recomputed',False)
                if stream.current and stream.current.get('snapshot'):
                    stream.current['snapshot']['data'].update(binding_mode='passive_pair_stream',parent_context_id=parent['context_id'])
                self.live.pop(key,None)
                if live is not None:
                    required={'time','open','high','low','close','last_tick','complete_open_observed'}
                    if not isinstance(live,dict) or set(live)!=required or type(live['time']) is not int or live['time']%period or type(live['complete_open_observed']) is not bool:raise ValueError('invalid_forming_observation')
                    if any(type(live[k]) not in (int,float) or not math.isfinite(live[k]) or live[k]<=0 for k in ('open','high','low','close','last_tick')):raise ValueError('invalid_forming_observation')
                    if not live['low']<=min(live['open'],live['close'])<=max(live['open'],live['close'])<=live['high'] or not -3<=now.timestamp()-live['last_tick']<10 or not live['time']<=now.timestamp()<live['time']+period or not live['time']<=live['last_tick']<live['time']+period:raise ValueError('invalid_forming_observation')
                    self.live[key]=dict(live,closed=False,used_for_signal=False,progress=(now.timestamp()-live['time'])/period)
            for key,stream in self.streams.items():
                if key not in updated:
                    with stream.lock:stream.current=None;stream.raw_current=None
                    self.live.pop(key,None)
        return {'recomputed':recomputed,'received_streams':len(updated),'catalog_count':len(self.catalog)}
    def views(self,now=None):
        now=now or utcnow();result=[]
        with self.lock:
            for key,stream in self.streams.items():
                chart=stream.binding.view(now);view=stream.overlay({'chart':chart,'state':'watch_waiting','snapshot':None,'agents':[],'price_feed_connected':False},now)
                live=self.live.get(key)
                view['live']=deepcopy(live) if live and live['time']<=now.timestamp()<live['time']+key[1] and (view.get('price_feed_connected') or view.get('raw_price_connected')) else None
                result.append(view)
        return result
    def inventory(self,now=None):
        now=now or utcnow()
        with self.lock:
            discovery=deepcopy(self.discovery)
            if discovery:
                age=(now-datetime.fromisoformat(discovery['observed_at'])).total_seconds()
                empty_failed_scan=discovery['source']=='visible_asset_menu' and not discovery['complete'] and discovery['pair_count']==0
                discovery.update(from_cache=self.catalog_from_cache,stale=self.catalog_from_cache or empty_failed_scan or not 0<=age<self.CATALOG_MAX_AGE_SECONDS,age_seconds=max(0,age))
            return {'pairs':sorted(self.catalog),'catalog_count':len(self.catalog),'discovery':discovery,'catalog_storage_error':self.catalog_storage_error,'coverage':'actually_observed_symbols_only','all_broker_pairs_verified':False,'maximum_fresh_streams':32}
    def invalidate(self):
        with self.lock:
            for stream in self.streams.values():
                with stream.lock:stream.current=None;stream.raw_current=None
            self.live.clear()
