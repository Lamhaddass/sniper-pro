"""Infinite deterministic LOCAL synthetic prices, separate from observed broker data."""
from datetime import datetime,timezone,timedelta
from decimal import Decimal
from hashlib import sha256
from math import sin
import json
from sniper.engine import Candle,Config
from sniper.intelligence import AgentConfig
from .analysis import snapshot
from .market_intelligence import analyze

class LocalSyntheticSource:
    def __init__(self):self.cache={}
    @staticmethod
    def price(stamp):
        # Seed/version42: known deterministic mock market; never called a market quote.
        x=stamp/60
        return Decimal(str(round(1.2+.006*sin(x/31)+.0015*sin(x/4.7)+.00012*sin(stamp/7),7)))
    def quote(self,asset,duration,now):
        return {'allowed':True,'reason':'payout_allowed','minimum_payout_bps':8000,'is_winning_probability':False,'quote':{'asset':asset,'duration_seconds':duration,'payout_bps':8000,'basis':'LOCAL_SYNTHETIC_SIMULATOR_CONTRACT','observed_at':datetime.fromtimestamp(now,timezone.utc).isoformat()}}
    def view(self,now,config,ml_enabled=False):
        asset=config['pair'] if config['pair_mode']=='manual' else 'EUR/USD';minute=int(now)//60*60;key=(asset,minute,ml_enabled)
        ctx={'state':'observed','asset':asset.replace(' (OTC)',''),'otc':asset.endswith(' (OTC)'),'step_seconds':60,'account_mode':'paper_local','context_id':sha256(('LOCAL42:'+asset).encode()).hexdigest(),'fresh':True,'received_at':datetime.fromtimestamp(now,timezone.utc).isoformat()}
        if key not in self.cache:
            candles=[]
            for t in range(minute-300*60,minute,60):
                prices=[self.price(t+s) for s in range(60)];candles.append(Candle(datetime.fromtimestamp(t,timezone.utc),prices[0],max(prices),min(prices),prices[-1]))
            rows=[{'time':c.timestamp.isoformat(),'open':str(c.open),'high':str(c.high),'low':str(c.low),'close':str(c.close)} for c in candles]
            data={'kind':'synthetic','source':'Local synthetic oscillator v42; NOT broker or real-market data','asset':asset,'sha256':sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest(),'capture':{'synthetic':True,'independently_verified':False}}
            value=snapshot(candles,Config(),AgentConfig(),data,False,datetime.fromtimestamp(now,timezone.utc));value['intelligence']=analyze(candles,60,datetime.fromtimestamp(now,timezone.utc),include_models=ml_enabled)
            self.cache={key:value}
        s=self.cache[key]
        return {'state':'local_synthetic_analysis','chart':ctx,'snapshot':s,'price_feed_connected':True,'raw_price_connected':True,'feed':{'last_tick':now},'live':{'time':minute,'last_tick':now,'close':str(self.price(now))},'source_kind':'LOCAL_SYNTHETIC','watch_views':[]}
