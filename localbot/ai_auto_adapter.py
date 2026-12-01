"""Bridge closed Quotex candles + AI AUTO engine into Telegram Bot 1 snapshots."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math
from typing import Any, Dict, List, Optional

from sniper.engine import Candle
from .auto_strategy import AutoStrategyEngine, MarketRegime, StrategyType
from .decision_pipeline import PIPELINE_VERSION, agent_consensus


def _parse_closed_candles(rows: List[Dict[str, Any]], period_seconds: int, now: datetime) -> List[Candle]:
    """Parse strictly closed OHLC rows without fabricating or leaking forming bars."""
    if not isinstance(rows, list) or type(period_seconds) is not int or period_seconds < 60 or period_seconds % 60:
        return []
    candles: List[Candle] = []
    for row in rows:
        if not isinstance(row, dict):
            return []
        ts_val = row.get('time')
        try:
            if isinstance(ts_val, str):
                ts = datetime.fromisoformat(ts_val.replace('Z', '+00:00'))
            elif type(ts_val) in (int, float) and math.isfinite(ts_val):
                ts = datetime.fromtimestamp(int(ts_val), tz=timezone.utc)
            else:
                return []
            if ts.utcoffset() != timedelta(0):
                return []
            op = Decimal(str(row['open']))
            hi = Decimal(str(row['high']))
            lo = Decimal(str(row['low']))
            cl = Decimal(str(row['close']))
        except (KeyError, ValueError, TypeError, InvalidOperation, OverflowError):
            return []
        if any(not x.is_finite() or x <= 0 for x in (op, hi, lo, cl)):
            return []
        if not lo <= min(op, cl) <= max(op, cl) <= hi:
            return []
        if ts + timedelta(seconds=period_seconds) > now:
            continue
        candles.append(Candle(ts, op, hi, lo, cl))
    return candles


def _decision_to_vote(regime: MarketRegime, strategy: StrategyType, abstaining: bool, candles: List[Candle]) -> str:
    """Map an AI AUTO strategy decision to CALL (UP), PUT (DOWN), or ABSTAIN without loosening thresholds."""
    if abstaining or strategy == StrategyType.NO_TRADE:
        return 'ABSTAIN'
    if regime == MarketRegime.UPTREND:
        return 'UP'
    if regime == MarketRegime.DOWNTREND:
        return 'DOWN'
    if regime == MarketRegime.RANGE and strategy == StrategyType.RANGE_MEAN_REVERSION and len(candles) >= 20:
        recent = candles[-20:]
        high = max(float(c.high) for c in recent)
        low = min(float(c.low) for c in recent)
        span = high - low
        if span > 0:
            pos = (float(recent[-1].close) - low) / span
            if pos < 0.3:
                return 'UP'
            if pos > 0.7:
                return 'DOWN'
    return 'ABSTAIN'


def _confirm_closed_bar_direction(vote: str, strategy: StrategyType, features: Dict[str, Any]):
    """Require timely, independent candle evidence before a Telegram direction."""
    pattern = features.get('pattern_vote', 'ABSTAIN')
    trend = features.get('trend_vote', 'ABSTAIN')
    momentum = features.get('momentum_vote', 'ABSTAIN')
    recent = features.get('recent_bar_vote', 'ABSTAIN')
    reasons = features.get('pattern_reasons') or []
    atr = features.get('atr') or 0
    close = features.get('last_close')
    barrier = features.get('resistance' if vote == 'UP' else 'support')
    distance_atr = None
    if atr and close is not None and barrier is not None:
        distance_atr = (barrier - close if vote == 'UP' else close - barrier) / atr
    evidence = {'recent_bar': recent, 'pattern': pattern, 'trend': trend,
                'momentum': momentum, 'barrier_distance_atr': distance_atr,
                'pattern_reasons': reasons}
    if strategy == StrategyType.PULLBACK_CONFIRMATION:
        # A pullback becomes an entry only after momentum has realigned with
        # the dominant trend. This blocks repeated trend entries while the
        # reversal is already accelerating against them.
        if trend != vote or momentum != vote or (pattern in ('UP', 'DOWN') and pattern != vote):
            return 'ai_auto_directional_conflict', evidence
        if abs(features.get('momentum_change') or 0) >= 2.0:
            return 'ai_auto_counter_momentum', evidence
        return None, evidence

    if strategy == StrategyType.RANGE_MEAN_REVERSION:
        if recent != vote:
            return 'ai_auto_recent_candle_conflict', evidence
        reversal_barrier = features.get('support' if vote == 'UP' else 'resistance')
        reversal_dist = None
        if atr and close is not None and reversal_barrier is not None:
            reversal_dist = abs(close - reversal_barrier) / atr
        evidence['reversal_distance_atr'] = reversal_dist
        if (pattern in ('UP', 'DOWN') and pattern != vote) or reversal_dist is None or not 0 <= reversal_dist <= 1.0:
            return 'ai_auto_range_reversal_unconfirmed', evidence
        if momentum != vote and abs(features.get('momentum_change') or 0) >= 0.75:
            return 'ai_auto_counter_momentum', evidence
    else:
        confirmations=sum(value==vote for value in (recent,trend,momentum,pattern))
        if recent != vote or confirmations<2 or pattern in ('UP', 'DOWN') and pattern != vote:
            return 'ai_auto_directional_conflict', evidence
        if strategy == StrategyType.BREAKOUT_CONFIRMATION:
            expected = 'resistance_breakout' if vote == 'UP' else 'support_breakdown'
            if pattern != vote or expected not in reasons:
                return 'ai_auto_breakout_unconfirmed', evidence
        elif distance_atr is not None and abs(distance_atr) <= 0.75 and pattern != vote:
            return 'ai_auto_near_barrier_unconfirmed', evidence
    return None, evidence


def evaluate_ai_auto_snapshot(
    source: Dict[str, Any],
    policy: Dict[str, Any],
    *,
    engine: Optional[AutoStrategyEngine] = None,
    now: Optional[datetime] = None,
    observed_chart: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Produce a TelegramAlerts-compatible snapshot from AI AUTO using existing thresholds."""
    engine = engine or AutoStrategyEngine()
    now = now or datetime.now(timezone.utc)
    period = (source.get('assumptions') or {}).get('step_seconds', 60)
    asset = source.get('asset', '')
    duration = (policy or {}).get('duration_seconds', period)
    entry_policy = (policy or {}).get('entry_policy', 'closed_bar')
    available_at = source.get('available_at')
    planned_entry = available_at
    if available_at and entry_policy == 'next_minute':
        try:
            planned_entry = (datetime.fromisoformat(available_at) + timedelta(seconds=60)).isoformat()
        except ValueError:
            planned_entry = available_at

    rows = observed_chart if observed_chart else (source.get('chart') or [])
    candles = _parse_closed_candles(rows, period, now) if type(duration) is int and duration in (60, 300) else []

    confirmation_evidence = {}
    if len(candles) < engine.config.min_bars_for_regime:
        vote = 'ABSTAIN'
        regime_name = MarketRegime.INSUFFICIENT_DATA.value
        strategy_name = StrategyType.NO_TRADE.value
        regime_conf = 0.0
        strategy_conf = 0.0
        reasons = ['ai_auto_insufficient_candles']
    else:
        regime_ev = engine.detect_regime(candles[-200:], period, now, asset)
        decision = engine.select_strategy(regime_ev, candles[-200:], period, now)
        vote = _decision_to_vote(regime_ev.regime, decision.strategy, decision.absta, candles[-200:])
        regime_name = regime_ev.regime.value
        strategy_name = decision.strategy.value
        regime_conf = round(float(regime_ev.confidence), 4)
        strategy_conf = round(float(decision.confidence), 4)
        if vote in ('UP', 'DOWN'):
            blocker, agent_evidence = agent_consensus(source, vote, strategy=strategy_name)
            if not blocker:
                blocker, closed_bar_evidence = _confirm_closed_bar_direction(vote, decision.strategy, regime_ev.features)
            else:
                closed_bar_evidence = {}
            confirmation_evidence = {'agents': agent_evidence, 'closed_bar': closed_bar_evidence}
            if blocker:
                vote = 'ABSTAIN'
                reasons = [blocker]
            else:
                reasons = [f'ai_auto_{strategy_name.lower()}']
        else:
            reasons = ['ai_auto_abstain']

    out = dict(source)
    out['baseline_decision'] = source.get('decision')
    out['alert_policy'] = dict(policy) if isinstance(policy, dict) else {}
    if planned_entry:
        out['planned_entry_at'] = planned_entry
    out['strategy_source'] = {
        'engine': 'ai-auto',
        'regime': regime_name,
        'strategy': strategy_name,
        'regime_confidence': regime_conf,
        'strategy_confidence': strategy_conf,
        'experimental': True,
        'profitability_verified': False,
        'directional_confirmation': 'confirmed' if vote in ('UP', 'DOWN') else 'abstained',
        'pipeline_version': PIPELINE_VERSION,
    }
    out['decision'] = {
        'vote': vote,
        'reasons': reasons,
        'evidence': {
            'selected_indicator_votes': {'ai_auto': vote},
            'regime': regime_name,
            'strategy': strategy_name,
            'regime_confidence': regime_conf,
            'strategy_confidence': strategy_conf,
            'closed_bar_confirmation': confirmation_evidence,
        },
    }
    return out
