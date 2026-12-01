"""Prospective comparison of the Radar's original entry with a closed-bar retest."""
from datetime import datetime
from math import isfinite

from .ai_trading_replay import direct_result
from .radar_timeframes import shallow_breakout_reason, shallow_extended_break


TIMING_STUDY_VERSION = 'radar-retest-1'
LIVE_ENTRY_GUARD_VERSION = 'retest-live-3'


def timing_trial(snapshot, review, now):
    policy = snapshot.get('alert_policy') or {}
    data = snapshot.get('data') or {}
    binding = data.get('workspace_binding') or {}
    direction = (snapshot.get('decision') or {}).get('vote')
    period = policy.get('duration_seconds')
    if (policy.get('version') != '1.2-balanced-fast' or policy.get('analysis_mode') != 'indicators'
            or policy.get('entry_policy') != 'next_minute' or period not in (60,300)
            or binding.get('step_seconds') != period or binding.get('source_scope') != 'radar'
            or binding.get('account_mode') != 'real' or direction not in ('UP', 'DOWN')
            or data.get('kind') != 'quotex-browser-observed'
            or (data.get('capture') or {}).get('synthetic') is not False):
        return None
    frames = review.get('timeframes') or {}
    frame = frames.get(str(period)) or {}
    geometry = frame.get('entry_timing') or {}
    source_close = frame.get('source_close')
    travel, depth = geometry.get('travel_to_range'), geometry.get('break_to_range')
    level = frame.get('resistance' if direction == 'UP' else 'support')
    if (type(source_close) is not int or source_close % period or frame.get('relation') != 'aligned'
            or not all(type(v) in (int, float) and isfinite(v) for v in (travel, depth, level))
            or level <= 0):
        return None
    entry = source_close + period
    available=datetime.fromisoformat(snapshot['available_at'])
    planned=datetime.fromisoformat(snapshot['planned_entry_at'])
    if (available.utcoffset() is None or planned.utcoffset() is None
            or available.timestamp() != source_close or planned.timestamp() != entry
            or not source_close <= now.timestamp() < entry):
        return None
    hold_reason = ('unconfirmed_setup_extension' if review.get('reason') == 'setup_unconfirmed'
                   and shallow_extended_break(geometry)
                   else shallow_breakout_reason(snapshot['decision'], frames, source_close, period))
    return {
        'version': TIMING_STUDY_VERSION, 'decision': 'wait' if hold_reason else 'keep',
        'guard_version': LIVE_ENTRY_GUARD_VERSION, 'hold_reason': hold_reason,
        'checked_at': now.isoformat(), 'source_close': source_close, 'original_entry': entry, 'period_seconds':period,
        'direction': direction, 'level': level, 'travel_to_range': travel, 'break_to_range': depth,
    }


def advance_timing_trial(trial, state, bars, cutoff):
    """Use only a contemporaneous retest and the exact subsequent entry candle."""
    confirmation_close = trial['original_entry']
    period = trial.get('period_seconds',60)
    shadow_entry = confirmation_close + period
    if state == 'waiting':
        if cutoff < confirmation_close:
            return state, None
        # Once the new entry would already have started, late history is
        # useful for archaeology but cannot qualify a forward opportunity.
        if cutoff >= shadow_entry:
            return 'unobserved_retest', None
        retest = bars.get(trial['source_close'])
        if retest is None:
            return state, None
        opening, high, low, close = retest
        level = trial['level']
        if trial['direction'] == 'UP':
            held, touched, continued = close > level, low <= level, close > opening
        else:
            held, touched, continued = close < level, high >= level, close < opening
        if not held:
            return 'rejected', None
        if not (touched and continued):
            return 'expired', None
        return 'reconfirmed', None
    if state == 'reconfirmed':
        result = direct_result(bars, confirmation_close, period, cutoff, trial['direction'], source_period=period)
        if result:
            return state, result
        if cutoff >= shadow_entry + period + 120:
            return state, 'unknown'
    return state, None
