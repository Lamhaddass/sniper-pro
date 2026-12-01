"""Deterministic M1 candle context for the Manual strategy."""
from math import isfinite

MANUAL_CONTEXT_VERSION = 'manual-candle-context-1'
SETUPS = ('fresh_impulse', 'confirmed_retest', 'failed_breakout', 'late_extension',
          'trend_pullback', 'range_chop', 'unclear')


def candle_patterns(bars, scale):
    """Describe price shapes. Their interpretation is handled by the setup."""
    _, opening, high, low, close = bars[-1]
    _, previous_open, _, _, previous_close = bars[-2]
    span = high - low
    body = abs(close - opening)
    if span < .10 * scale:
        return []
    if body <= .10 * span:
        return ['doji']
    top, bottom = max(opening, close), min(opening, close)
    patterns = []
    upper, lower = (high - top) / span, (bottom - low) / span
    if body <= .35 * span:
        if lower >= .55:
            patterns.append('lower_wick_rejection')
        elif upper >= .55:
            patterns.append('upper_wick_rejection')
        elif min(upper, lower) >= .20:
            patterns.append('spinning_top')
    if body >= .35 * scale and bottom <= min(previous_open, previous_close) and top >= max(previous_open, previous_close):
        if (close - opening) * (previous_close - previous_open) < 0:
            patterns.append('bullish_engulfing' if close > opening else 'bearish_engulfing')
    if high < bars[-2][2] and low > bars[-2][3]:
        patterns.append('inside_bar')
    first, middle, last = bars[-3:]
    if abs(middle[4] - middle[1]) <= .25 * scale:
        if first[4] - first[1] <= -.60 * scale and close - opening >= .50 * scale and close > (first[1] + first[4]) / 2:
            patterns.append('morning_reversal')
        elif first[4] - first[1] >= .60 * scale and close - opening <= -.50 * scale and close < (first[1] + first[4]) / 2:
            patterns.append('evening_reversal')
    return patterns


def candle_context(bars, as_of, candidate, period=60):
    """Assess a contiguous sequence of ten closed candles."""
    bars = bars[-10:]
    if len(bars) != 10 or any(bar[0] != as_of - (10-index)*period for index,bar in enumerate(bars)):
        return None
    scale = sum(max(bar[2]-bar[3], abs(bar[2]-prev[4]), abs(bar[3]-prev[4]))
                for prev,bar in zip(bars, bars[1:-1])) / 8
    if not isfinite(scale) or scale <= 0:
        return None

    last = bars[-1]
    moves = [(bar[4] - previous[4]) / scale for previous,bar in zip(bars[-7:],bars[-6:])]
    distance = sum(abs(delta) for delta in moves)
    efficiency = abs(sum(moves))/distance if distance else 0
    significant = [delta for delta in moves if abs(delta) >= .15]
    reversals = sum(a*b < 0 for a,b in zip(significant,significant[1:]))
    patterns = candle_patterns(bars, scale)
    if candidate not in ('UP','DOWN') and last[4] == last[1]:
        choppy = efficiency <= .35 and reversals >= 3
        return {'version':MANUAL_CONTEXT_VERSION, 'as_of':as_of, 'direction':'ABSTAIN',
                'setup':'range_chop' if choppy else 'unclear',
                'plan':'wait' if choppy else 'observe', 'patterns':patterns,
                'efficiency':round(efficiency,3), 'reversals':reversals}
    if candidate in ('UP','DOWN'):
        side = 1 if candidate == 'UP' else -1
    else:
        side = 1 if last[4] >= last[1] else -1
    direction = 'UP' if side == 1 else 'DOWN'
    # Orient the same tests toward both support breaks and resistance breaks.
    oriented = [(side*b[1], side*(b[2] if side==1 else b[3]),
                 side*(b[3] if side==1 else b[2]), side*b[4]) for b in bars]
    opening, extreme, floor, close = oriented[-1]
    edge = max(bar[1] for bar in oriented[:-1])
    travel = (close - min(bar[2] for bar in oriented[-8:-1])) / scale
    body = (close - opening) / scale
    depth = (close - edge) / scale
    wick = (extreme - close) / scale
    level = edge
    setup, plan = 'unclear', 'observe'

    # Freeze the level before the possible breakout and check the subsequent closes.
    for index in (8, 7):
        baseline = max(bar[1] for bar in oriented[:index])
        breakout_close = oriented[index][3]
        following = oriented[index+1:]
        if (breakout_close - baseline) / scale < .15:
            continue
        if close < baseline:
            setup, plan, level = 'failed_breakout', 'wait', baseline
            break
        if (all(bar[3] >= baseline for bar in following) and
                min(bar[2] for bar in following) <= baseline + .20*scale and body >= .25):
            setup, plan, level = 'confirmed_retest', 'confirm', baseline
            break

    if setup == 'unclear':
        if extreme > edge and depth < 0 and wick >= .35 and opening <= edge:
            setup, plan = 'failed_breakout', 'wait'
        elif travel >= 2.75 and -.35 <= depth <= .35:
            setup, plan = 'late_extension', 'wait'
        elif .20 <= depth and body >= .70 and wick <= .25 and travel < 2.75:
            setup, plan = 'fresh_impulse', 'watch'
        elif efficiency <= .35 and reversals >= 3:
            setup, plan = 'range_chop', 'wait'
        elif (side*sum(moves) >= 1.15 and any(side*d <= -.22 for d in moves[-4:-1])
              and body >= .25 and close > oriented[-3][3]):
            setup, plan = 'trend_pullback', 'watch'

    return {'version':MANUAL_CONTEXT_VERSION, 'setup':setup, 'plan':plan,
            'direction':direction, 'as_of':as_of, 'level':side*level,
            'patterns':patterns, 'travel_to_range':round(travel,3),
            'level_distance_to_range':round((close-level)/scale,3),
            'efficiency':round(efficiency,3), 'reversals':reversals}
