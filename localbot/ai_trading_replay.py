"""Chronological forecast replay with a constant-price baseline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean, median

from sniper.engine import load_csv
from .ai_trading import MAX_BARS, MIN_BARS, RESEARCH_INDICATORS, closed_bars, forecast, research_indicators


def direct_result(indexed, decision_at, duration, fold_end, direction, *, source_period=60):
    """Settle the next-bar entry against contiguous observed candles."""
    entry = decision_at + source_period
    expiry = entry + duration
    if expiry > fold_end:
        return None
    bars = [indexed.get(stamp) for stamp in range(entry, expiry, source_period)]
    if any(bar is None for bar in bars):
        return None
    opening, closing = bars[0][0], bars[-1][3]
    if opening == closing:
        return 'draw'
    return 'win' if (closing > opening) == (direction == 'UP') else 'loss'


def replay(candles, source_period, period, indicators=()):
    if (source_period,period) not in ((60,60),(60,300),(300,300)):
        raise ValueError('unsupported_replay_period')
    indexed={int(c.timestamp.timestamp()):tuple(map(float,(c.open,c.high,c.low,c.close))) for c in candles}
    if len(indexed)!=len(candles) or any(t%source_period for t in indexed):
        raise ValueError('duplicate_or_misaligned_replay_candle')
    times=sorted(indexed)
    if not times:
        raise ValueError('replay_requires_candles')
    boundary=times[int(len(times)*.8)]
    stages={'walk_forward':[], 'final_holdout':[]}
    data_end = times[-1] + source_period
    for end in range(times[0]//period*period+period,data_end-3*period+1,period):
        if end<boundary<=end+3*period:
            continue
        bars=closed_bars(indexed,source_period,period,end)[-MAX_BARS:]
        if len(bars)<MIN_BARS:
            continue
        future=closed_bars(indexed,source_period,period,end+3*period)[-3:]
        if len(future)!=3 or future[0][0]!=end:
            continue
        result=forecast(bars,period)
        stages['final_holdout' if end>=boundary else 'walk_forward'].append((result,future))
    report={}
    for name,rows in stages.items():
        by_horizon={}
        for index in range(3):
            examples=[(prediction, prediction['points'][index], future[index][4]) for prediction,future in rows]
            directional=[(p,x,y) for p,x,y in examples if x['close']!=p['reference_price'] and p['direction']!='NEUTRAL']
            normalized=[abs(x['close']-y)/p['indicators']['atr'] for p,x,y in examples if p['indicators']['atr']>0]
            by_horizon[index+1]={
                'count':len(examples),'directional_count':len(directional),
                'directional_accuracy':fmean((x['close']-p['reference_price'])*(y-p['reference_price'])>0
                                            for p,x,y in directional) if directional else None,
                'mae':fmean(abs(x['close']-y) for p,x,y in examples) if examples else None,
                'constant_price_mae':fmean(abs(p['reference_price']-y) for p,x,y in examples) if examples else None,
                'normalized_mae':fmean(normalized) if normalized else None,
                'range_coverage':fmean(x['low']<=y<=x['high'] for p,x,y in examples) if examples else None,
            }
        report[name]={'evaluated':len(rows),'neutral_rate':fmean(p['direction']=='NEUTRAL' for p,_ in rows) if rows else None,
                      'median_compute_ms':median(sum(p['compute_ms'].values()) for p,_ in rows) if rows else None,
                      'horizons':by_horizon}
    latest=closed_bars(indexed,source_period,period,times[-1]+source_period)
    direct = {}
    for name, rows in stages.items():
        counts = {'win': 0, 'loss': 0, 'draw': 0, 'missing': 0, 'abstained': 0}
        if source_period != 60:
            direct[name] = {'state':'unavailable','reason':'next_minute_entry_requires_m1'}
            continue
        fold_end = boundary if name == 'walk_forward' else data_end
        for prediction, _ in rows:
            direction = prediction['direction']
            if direction == 'NEUTRAL':
                counts['abstained'] += 1
                continue
            outcome = direct_result(indexed, prediction['source_close'], period, fold_end, direction)
            counts[outcome or 'missing'] += 1
        decisive = counts['win'] + counts['loss']
        direct[name] = {'state':'evaluated', **counts, 'win_rate_excluding_draws':
                        counts['win']/decisive if decisive else None}
    return {'period_seconds':period,'split_timestamp':boundary,'metrics':report,'parameters_fitted':False,
            'direct_next_minute':{'entry_delay_seconds':60,'basis':'closed_ohlc_proxy',
                                  'execution_verified':False,'folds':direct},
            'latest_research_indicators':research_indicators(latest,indicators)}


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--csv',required=True,type=Path)
    cli.add_argument('--asset',required=True)
    cli.add_argument('--kind',required=True,choices=('synthetic','observed-unverified'))
    cli.add_argument('--market',required=True,choices=('otc','regular','synthetic'))
    cli.add_argument('--source-period',choices=(60,300),default=60,type=int)
    cli.add_argument('--indicator',action='append',default=[],
                     choices=(*RESEARCH_INDICATORS,'volume_oscillator','weis_waves_volume'))
    args=cli.parse_args()
    if (args.kind=='synthetic')!=(args.market=='synthetic'):
        cli.error('synthetic inputs require --market synthetic')
    candles,digest=load_csv(args.csv,args.source_period)
    print(json.dumps({'asset':args.asset,'market':args.market,'kind':args.kind,'sha256':digest,
                      'range_is_calibrated':False,'execution_verified':False,
                      'contexts':[replay(candles,args.source_period,p,args.indicator) for p in (60,300) if p>=args.source_period]},
                     indent=2,allow_nan=False))


if __name__=='__main__':
    main()
