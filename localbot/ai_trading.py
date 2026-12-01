"""Deterministic AI Trading forecasts from time-aligned closed OHLC."""
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import isfinite, sqrt, tanh
from pathlib import Path
from statistics import fmean, pstdev
from threading import RLock
from time import perf_counter
import json
import sqlite3

from sniper.engine import Candle, ema, rsi
from sniper.intelligence import atr, macd
from decimal import Decimal

VERSION = 'ai-trading-v2.2'
SETTINGS = {60: (7, (5, 13, 4)), 300: (14, (12, 26, 9))}
MIN_BARS = 51
MAX_BARS = 100

# Research indicators are opt-in and carry no extra votes in fusion.
RESEARCH_INDICATORS = {
    'sma': (20, lambda b: fmean(row[4] for row in b)),
    'momentum': (11, lambda b: b[-1][4]-b[0][4]),
    'roc': (11, lambda b: 100*(b[-1][4]/b[0][4]-1)),
    'donchian': (20, lambda b: (min(row[3] for row in b), max(row[2] for row in b))),
    'bulls_power': (14, lambda b: b[-1][2]-ema([row[4] for row in b],13)[-1]),
    'bears_power': (14, lambda b: b[-1][3]-ema([row[4] for row in b],13)[-1]),
}


def research_indicators(bars, names):
    results={}
    for name in names:
        if name in ('volume_oscillator','weis_waves_volume'):
            results[name]={'state':'unavailable','reason':'volume_not_observed'}
            continue
        size, calculate=RESEARCH_INDICATORS[name]
        results[name]=({'state':'ready','value':calculate(bars[-size:])} if len(bars)>=size
                       else {'state':'warming_up','required':size})
    return results


class ForecastHistory:
    """Persist forecast and outcome separately. Identical IDs are never overwritten."""
    def __init__(self, path):
        self.path=Path(path)

    def record(self,result,chart):
        with closing(sqlite3.connect(self.path,timeout=.2,isolation_level=None)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS forecasts (id TEXT PRIMARY KEY, scope TEXT, source_close INTEGER, body TEXT)')
            db.execute('CREATE INDEX IF NOT EXISTS forecast_scope ON forecasts(scope,source_close)')
            scope, source_close=self.scope(result,chart),result['source_close']
            record={**result,'indicators':{key:value for key,value in result['indicators'].items()
                                           if key not in ('ema_series','band_series')}}
            db.execute('INSERT OR IGNORE INTO forecasts SELECT ?,?,?,? WHERE NOT EXISTS '
                       '(SELECT 1 FROM forecasts WHERE scope=? AND source_close=?)',
                       (result['id'],scope,source_close,json.dumps(record,allow_nan=False),scope,source_close))

    @staticmethod
    def scope(result,chart):
        return json.dumps([chart.get(k) for k in ('asset','otc','account_mode','page_origin')]+[result['period_seconds']])

    def settle(self,result,chart,bars):
        period=result['period_seconds']
        closes={bar[0]+period:bar[4] for bar in bars}
        with closing(sqlite3.connect(self.path,timeout=.2,isolation_level=None)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS outcomes (id TEXT, time INTEGER, actual REAL, error REAL, PRIMARY KEY(id,time))')
            scope=self.scope(result,chart)
            for id, body in db.execute('SELECT id,body FROM forecasts WHERE scope=? AND source_close>=? AND source_close<?',
                                      (scope,result['source_close']-3*period,result['source_close'])):
                prediction=json.loads(body)
                for point in prediction['points']:
                    actual=closes.get(point['time'])
                    if actual is not None:
                        db.execute('INSERT OR IGNORE INTO outcomes VALUES (?,?,?,?)',
                                   (id,point['time'],actual,abs(actual-point['close'])))


def parse_rows(rows, period, cutoff):
    indexed = {}
    try:
        for row in rows[-500:]:
            time = datetime.fromisoformat(row['time'])
            stamp = time.timestamp()
            if time.utcoffset() is None or stamp % period:
                return {}
            if stamp + period > cutoff:
                continue
            values = tuple(float(row[k]) for k in ('open', 'high', 'low', 'close'))
            o, h, l, c = values
            if not all(isfinite(v) and v > 0 for v in values) or not l <= min(o, c) <= max(o, c) <= h:
                return {}
            if stamp in indexed and indexed[stamp] != values:
                return {}
            indexed[int(stamp)] = values
    except (TypeError, ValueError, OverflowError, KeyError):
        return {}
    return indexed


def closed_bars(indexed, source_period, period, cutoff):
    if source_period > period:
        return []
    end = cutoff // period * period
    bars = []
    for slot in range(end-period, end-period*(MAX_BARS+1), -period):
        group = [indexed.get(t) for t in range(slot, slot+period, source_period)]
        if any(row is None for row in group):
            break
        bars.append((slot, group[0][0], max(row[1] for row in group),
                     min(row[2] for row in group), group[-1][3]))
    return bars[::-1]


def wilder(values, period=14):
    if len(values) < period:
        return []
    result = [fmean(values[:period])]
    for value in values[period:]:
        result.append(result[-1] + (value-result[-1])/period)
    return result


def directional_index(bars):
    tr, plus, minus = [], [], []
    for before, after in zip(bars, bars[1:]):
        _, _, high, low, _ = after
        tr.append(max(high-low, abs(high-before[4]), abs(low-before[4])))
        up, down = high-before[2], before[3]-low
        plus.append(up if up > max(down, 0) else 0)
        minus.append(down if down > max(up, 0) else 0)
    pairs = [(100*p/t, 100*m/t) if t else (0, 0)
             for t, p, m in zip(wilder(tr), wilder(plus), wilder(minus))]
    dx = [100*abs(p-m)/(p+m) if p+m else 0 for p,m in pairs]
    return wilder(dx)[-1], *pairs[-1]


def features(bars, period):
    close = [bar[4] for bar in bars]
    candles = [Candle(datetime.fromtimestamp(t, timezone.utc), *(Decimal(str(v)) for v in values))
               for t, *values in bars]
    curves = {f'ema{n}': ema(close, n) for n in (9,21,50)}
    atrs = atr(candles)
    _, _, hist = macd(close, *SETTINGS[period][1])
    bands = []
    for i in range(19, len(close)):
        window = close[i-19:i+1]
        mean, deviation = fmean(window), 2*pstdev(window)
        bands.append((mean-deviation, mean, mean+deviation))
    adx, plus, minus = directional_index(bars)
    return {'ema': {k: v[-1] for k,v in curves.items()},
            'ema_series': {k: [[bar[0]+period,v] for bar,v in zip(bars,curve) if v is not None]
                           for k,curve in curves.items()},
            'slopes': {k: v[-1]-v[-2] for k,v in curves.items()},
            'rsi': rsi(close, SETTINGS[period][0])[-1], 'macd': hist[-1],
            'macd_change': hist[-1]-hist[-2], 'atr': atrs[-1], 'atr_prior': atrs[-2],
            'bands': bands[-1], 'bands_prior': bands[-2],
            'band_series': [[bar[0]+period,*band] for bar,band in zip(bars[19:],bands)],
            'adx': adx, 'di_plus': plus, 'di_minus': minus,
            'volume': None}


def moving_average_context(bar, features):
    """Read the existing EMA stack once. Distances and slopes are ATR-normalized."""
    _, opening, high, low, close = bar
    atr=features['atr']
    fast, middle, slow=(features['ema'][name] for name in ('ema9','ema21','ema50'))
    if atr<=0 or max(fast,middle,slow)-min(fast,middle,slow)<.25*atr:
        return {'state':'compressed','direction':'NEUTRAL'}
    side=1 if fast>middle>slow else -1 if fast<middle<slow else 0
    slopes=[(features['ema'][name]-features['ema_series'][name][-4][1])/(3*atr)
            for name in ('ema9','ema21')]
    slopes.append(features['slopes']['ema50']/atr)
    if not side or min(side*(fast-middle),side*(middle-slow))<.06*atr or any(side*s<=0 for s in slopes):
        return {'state':'transition','direction':'NEUTRAL'}

    distance=side*(close-fast)/atr
    if side*(close-middle)<=0 or (distance<=0 and side*(close-opening)<=0):
        return {'state':'transition','direction':'NEUTRAL'}
    if distance>=2 and side*(close-middle)>=2.75*atr:
        state='extended'
    else:
        edge=low if side==1 else high
        tested_band=side*(edge-fast)<=.2*atr and side*(edge-middle)>=-.25*atr
        recovered=distance>=.05 and side*(close-opening)>0
        state='pullback' if tested_band and recovered else 'aligned'
    return {'state':state,'direction':'UP' if side==1 else 'DOWN',
            'slope_atr':dict(zip(('ema9','ema21','ema50'),(round(x,4) for x in slopes))),
            'distance_from_fast_atr':round(distance,3)}


def agents(bars, f, period):
    _, o,h,l,c = bars[-1]
    previous = bars[-2]
    scale = max(f['atr'], c*1e-12)
    e = f['ema']
    trend = (.65*(e['ema9']-e['ema21']) + .35*(e['ema21']-e['ema50']))/scale
    ema_vote = tanh(trend/2 + f['slopes']['ema9']/scale)
    di_vote = (f['di_plus']-f['di_minus'])/max(1, f['di_plus']+f['di_minus'])
    di_vote *= min(1, f['adx']/40)
    span = h-l
    body = (c-o)/span if span else 0
    upper, lower = h-max(o,c), min(o,c)-l
    engulf = c>o and previous[4]<previous[1] and o<=previous[4] and c>=previous[1]
    engulf_down = c<o and previous[4]>previous[1] and o>=previous[4] and c<=previous[1]
    candle_vote = tanh((c-o)/scale + (lower-upper)/scale*.35 + .25*(int(engulf)-int(engulf_down)))
    prior = bars[-21:-1]
    support, resistance = min(b[3] for b in prior),max(b[2] for b in prior)
    confirmed_breakout = 0
    before_break = bars[-22:-2]
    if before_break:
        previous_resistance = max(b[2] for b in before_break)
        previous_support = min(b[3] for b in before_break)
        if previous[4] > previous_resistance and c > previous_resistance:
            confirmed_breakout = 1
        elif previous[4] < previous_support and c < previous_support:
            confirmed_breakout = -1
    peaks, troughs = [], []
    for i in range(2, len(prior)-2):
        neighbors = prior[i-2:i]+prior[i+1:i+3]
        if all(prior[i][2]>bar[2] for bar in neighbors):peaks.append(prior[i][2])
        if all(prior[i][3]<bar[3] for bar in neighbors):troughs.append(prior[i][3])
    swings = [values[-1]-values[-2] for values in (peaks,troughs) if len(values)>=2]
    breakout = 1 if c>resistance else -1 if c<support else 0
    structure = tanh(sum(swings)/scale/2+breakout)
    low, mid, high = f['bands']
    width = high-low
    width_change = width-(f['bands_prior'][2]-f['bands_prior'][0])
    atr_ratio = f['atr']/f['atr_prior'] if f['atr_prior'] else 1
    volatility = 'abnormal' if span>3*scale else 'high' if span>1.7*scale or atr_ratio>1.15 else 'low' if width<2*scale or not f['atr'] else 'normal'
    regime = ('unstable' if volatility=='abnormal' else 'breakout' if breakout else
              'strong_uptrend' if f['adx']>=25 and ema_vote>.35 else
              'strong_downtrend' if f['adx']>=25 and ema_vote<-.35 else
              'compression' if volatility=='low' and width_change<=0 else
              'sideways' if f['adx']<18 else 'weak_trend')
    velocity = (c-bars[-4][4])/3
    bodies = [bar[4]-bar[1] for bar in bars[-6:]]
    body_sides = [body > 0 for body in bodies if body != 0]
    flips = sum(a != b for a,b in zip(body_sides,body_sides[1:]))
    travel = sum(abs(body) for body in bodies)
    efficiency = abs(sum(bodies))/travel if travel else 0
    choppy = flips >= 4 or (flips >= 2 and efficiency <= .35)
    return {
        'trend': {'score':ema_vote,'di_score':di_vote,'strength':abs(ema_vote),'slope':f['slopes']['ema9'],
                  'moving_average':moving_average_context(bars[-1],f)},
        'momentum': {'macd_score':tanh(4*f['macd']/scale+2*f['macd_change']/scale),
                     'rsi_score':(f['rsi']-50)/50,'acceleration':f['macd_change'],
                     'exhaustion':max(0, (abs(f['rsi']-50)-20)/30)},
        'price_action': {'score':candle_vote,'body_fraction':body,'upper_wick':upper,'lower_wick':lower,
                         'high':h,'low':l,
                         'engulfing':'UP' if engulf else 'DOWN' if engulf_down else None,'doji':abs(body)<.1},
        'volatility': {'state':volatility,'atr':f['atr'],'atr_ratio':atr_ratio,'band_width':width,'band_expansion':width_change,
                       'band_score':tanh((c-mid)/(width/2)) if width else 0},
        'structure': {'score':structure,'support':support,'resistance':resistance,'breakout':breakout,
                      'confirmed_breakout':confirmed_breakout,
                      'swing_highs':peaks[-2:],'swing_lows':troughs[-2:]},
        'pressure_velocity': {'basis':'closed_ohlc','velocity_per_second':velocity/period,
                              'acceleration':velocity-(previous[4]-bars[-5][4])/3},
        'regime': {'state':regime,'choppy':choppy,'body_flips_6':flips,'body_efficiency_6':efficiency},
        'timing': {'source_close':bars[-1][0]+period,'valid_until':bars[-1][0]+2*period},
    }


def forecast(bars, period):
    start = perf_counter()
    f = features(bars, period)
    features_end = perf_counter()
    a = agents(bars,f,period)
    agents_end = perf_counter()
    trend, momentum, volatility = (a[k] for k in ('trend','momentum','volatility'))
    inputs = [(trend['score'],.25),((a['structure']['score']+a['price_action']['score'])/2,.25),
              (momentum['macd_score'],.15),(momentum['rsi_score'],.10),(trend['di_score'],.10),
              (volatility['band_score'],.10)]
    bullish=sum(max(0,v)*weight for v,weight in inputs)
    bearish=sum(max(0,-v)*weight for v,weight in inputs)
    score=(bullish-bearish)/(1+.05*abs(volatility['atr_ratio']-1)+.35*(volatility['state']=='abnormal'))
    direction='NEUTRAL' if a['regime']['choppy'] else 'UP' if score>=.18 else 'DOWN' if score<=-.18 else 'NEUTRAL'
    c=bars[-1][4]
    scale=max(f['atr'],c*1e-12)
    velocity=a['pressure_velocity']['velocity_per_second']*period
    drift=max(-.65*scale,min(.65*scale,
        .45*score*scale+.3*velocity+.15*f['slopes']['ema9']+.1*a['pressure_velocity']['acceleration']))
    if direction=='NEUTRAL':
        drift*=.25
    prior_error=fmean(abs(y[4]-x[4]) for x,y in zip(bars[-21:-1],bars[-20:]))
    width=max(scale,1.5*prior_error)*(1.3 if volatility['state']=='abnormal' else 1)
    source_close=a['timing']['source_close']
    points=[]
    for horizon in (1,2,3):
        estimate=max(c*.01,c+drift*sum(.8**k for k in range(horizon)))
        spread=width*sqrt(horizon)
        points.append({'time':source_close+horizon*period,'close':estimate,
                       'low':max(0,estimate-spread),'high':estimate+spread})
    return {'state':'ready','direction':direction,'score':round(100*abs(score),2),
            'bullish_score':round(100*bullish,2),'bearish_score':round(100*bearish,2),
            'reference_price':c,'period_seconds':period,'source_close':source_close,
            'expires_at':source_close+period,'points':points,'indicators':f,'agents':a,
            'calibrated_probability':False,'version':VERSION,
            'compute_ms':{'indicators':(features_end-start)*1000,'agents':(agents_end-features_end)*1000,
                          'fusion_projection':(perf_counter()-agents_end)*1000}}


class AITrading:
    def __init__(self, history=None):
        self.cache=OrderedDict()
        self.lock=RLock()
        self.history=history
        self.history_error=None

    def analyze(self, source, view, now):
        chart=view.get('chart') or {}
        source_data=source.get('data') or {}
        provenance=source_data.get('workspace_binding') or {}
        period=chart.get('step_seconds')
        asset=chart.get('asset')
        tick=(view.get('feed') or {}).get('last_tick')
        clock=now.timestamp()
        states={str(p):{'state':'unavailable','reason':'disconnected'} for p in SETTINGS}
        if not view.get('price_feed_connected') or not chart.get('fresh') or not asset or period not in SETTINGS:
            return states
        if source_data.get('kind')!='quotex-browser-observed' or (source_data.get('capture') or {}).get('synthetic') is not False:
            return {str(p):{'state':'unavailable','reason':'unverified_source'} for p in SETTINGS}
        if any(chart.get(k)!=provenance.get(k) for k in ('context_id','asset','otc','step_seconds','account_mode')):
            return {str(p):{'state':'unavailable','reason':'chart_mismatch'} for p in SETTINGS}
        if type(tick) not in (int,float) or not 0<=clock-tick<10:
            return {str(p):{'state':'unavailable','reason':'stale_data'} for p in SETTINGS}
        rows=view.get('observed_chart') or source.get('chart') or []
        data=parse_rows(rows,period,int(clock))
        for target in SETTINGS:
            bars=closed_bars(data,period,target,int(clock))
            if len(bars)<MIN_BARS:
                states[str(target)]={'state':'warming_up','bars':len(bars),'required':MIN_BARS,
                                     'reason':'native_lower_timeframe_required' if target<period else 'insufficient_contiguous_candles'}
                continue
            digest=sha256(json.dumps(bars,separators=(',',':')).encode()).hexdigest()
            key=(asset,chart['otc'],chart['account_mode'],chart.get('page_origin'),target,digest)
            with self.lock:
                result=self.cache.get(key)
                if result is None:
                    result=forecast(bars,target)
                    result.update(asset=source['asset'],otc=chart['otc'],created_at=clock,
                                  source_basis='native' if target==period else 'aggregated_m1',
                                  source_sha256=digest)
                    result['id']=sha256(repr((VERSION,key,result['source_close'])).encode()).hexdigest()
                    self.cache[key]=result
                    if len(self.cache)>128:
                        self.cache.popitem(last=False)
                    if self.history:
                        try:
                            self.history.record(result,chart)
                            self.history.settle(result,chart,bars)
                            self.history_error=None
                        except (OSError,sqlite3.Error):
                            self.history_error='forecast_history_unavailable'
            forming=view.get('live') or {}
            provisional=None
            if (type(forming.get('close')) in (int,float) and isfinite(forming['close'])
                    and type(forming.get('time')) is int and forming['time']<=tick<forming['time']+period):
                provisional={'price':forming['close'],'delta_from_reference':forming['close']-result['reference_price'],
                             'basis':'forming_tick_preview','used_for_forecast':False}
            states[str(target)]={**result,'tick_age_seconds':clock-tick,
                                 'remaining_seconds':max(0,result['expires_at']-clock),'provisional':provisional}
        return states

    def evaluate(self, source, view, now, policy):
        contexts=self.analyze(source,view,now)
        period=source['assumptions']['step_seconds']
        target=policy.get('duration_seconds',period)
        current=contexts.get(str(target),{})
        available_at=source.get('available_at')
        try:
            closed_at=datetime.fromisoformat(available_at)
        except (TypeError,ValueError):
            closed_at=None
        aligned=closed_at is not None and closed_at.utcoffset()==timedelta(0) and current.get('source_close')==closed_at.timestamp()
        direction=current.get('direction')
        ready=current.get('state')=='ready' and aligned
        regime=(current.get('agents') or {}).get('regime',{})
        reason=('ai_trading_choppy_market' if regime.get('choppy') else 'ai_trading_fusion') if ready else current.get('reason','ai_trading_waiting_aligned_close')
        decision={'vote':direction if ready and direction in ('UP','DOWN') else 'ABSTAIN',
                  'reasons':[reason],
                  'evidence':{'selected_indicator_votes':{},'forecast_id':current.get('id'),
                              'analysis_period_seconds':target,'score':current.get('score'),
                              'regime':regime.get('state'),'body_flips_6':regime.get('body_flips_6'),
                              'body_efficiency_6':regime.get('body_efficiency_6')}}
        result={**source,'decision':decision,'alert_policy':dict(policy),'ai_trading':contexts,
                'strategy_source':{'engine':'ai-auto','version':VERSION,'history_error':self.history_error}}
        if closed_at is not None and policy.get('entry_policy')=='next_minute':
            result['planned_entry_at']=(closed_at+timedelta(seconds=60)).isoformat()
        return result
