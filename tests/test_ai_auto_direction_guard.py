"""Causal direction checks for AI AUTO Telegram alerts."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from localbot.ai_auto_adapter import _confirm_closed_bar_direction
from localbot.auto_strategy import AutoStrategyEngine, MarketRegime, StrategyType
from sniper.engine import Candle


def candle(index, open_, high, low, close):
    return Candle(datetime(2026, 11, 20, 12, tzinfo=timezone.utc) + timedelta(minutes=index),
                  *(Decimal(str(value)) for value in (open_, high, low, close)))


def test_breakout_requires_latest_closed_candle_not_earlier_peak():
    bars = [candle(i, 1.000, 1.005, 0.995, 1.001) for i in range(21)]
    bars[-3] = candle(18, 1.010, 1.013, 1.009, 1.012)
    bars[-1] = candle(20, 1.009, 1.011, 1.008, 1.010)
    _, breakout = AutoStrategyEngine()._analyze_pullback_breakout(bars, MarketRegime.UPTREND)
    assert breakout == 0.3


def test_downtrend_breakout_uses_new_low_and_can_confirm_sell():
    bars = [candle(i, 1.000, 1.005, 0.995, 0.999) for i in range(20)]
    bars.append(candle(20, 0.996, 0.997, 0.990, 0.991))
    _, breakout = AutoStrategyEngine()._analyze_pullback_breakout(bars, MarketRegime.DOWNTREND)
    assert breakout == 0.8
    features = {'pattern_vote': 'DOWN', 'pattern_reasons': ['support_breakdown'],
                'trend_vote': 'DOWN', 'momentum_vote': 'DOWN', 'recent_bar_vote': 'DOWN',
                'atr': 0.001, 'last_close': 0.991, 'support': 0.995}
    assert _confirm_closed_bar_direction('DOWN', StrategyType.BREAKOUT_CONFIRMATION, features)[0] is None


def test_preentry_cad_chf_bar_below_resistance_abstains_from_call():
    # Observed 20 Nov 2026 at 15:21 UTC: only information available before entry.
    features = {'pattern_vote': 'ABSTAIN', 'pattern_reasons': ['no_confirmed_pattern'],
                'trend_vote': 'UP', 'momentum_vote': 'UP', 'recent_bar_vote': 'UP',
                'momentum_change': 1.52, 'atr': 0.000702,
                'last_close': 0.61807, 'resistance': 0.61848}
    reason, evidence = _confirm_closed_bar_direction('UP', StrategyType.TREND_FOLLOWING, features)
    assert reason == 'ai_auto_near_barrier_unconfirmed'
    assert 0 < evidence['barrier_distance_atr'] < 0.75


def test_weak_close_just_above_resistance_also_needs_confirmation():
    features = {'pattern_vote': 'ABSTAIN', 'pattern_reasons': ['no_confirmed_pattern'],
                'trend_vote': 'UP', 'momentum_vote': 'UP', 'recent_bar_vote': 'UP',
                'atr': 0.001, 'last_close': 1.0102, 'resistance': 1.0100}
    assert _confirm_closed_bar_direction('UP', StrategyType.TREND_FOLLOWING, features)[0] == 'ai_auto_near_barrier_unconfirmed'


def test_range_call_against_latest_down_candle_abstains():
    # The later 15:25 CAD/CHF CALL had recent, trend and momentum votes DOWN.
    features = {'pattern_vote': 'ABSTAIN', 'pattern_reasons': ['no_confirmed_pattern'],
                'trend_vote': 'DOWN', 'momentum_vote': 'DOWN', 'recent_bar_vote': 'DOWN',
                'momentum_change': -0.69, 'atr': 0.0007,
                'last_close': 0.61586, 'support': 0.61513}
    reason, _ = _confirm_closed_bar_direction('UP', StrategyType.RANGE_MEAN_REVERSION, features)
    assert reason == 'ai_auto_recent_candle_conflict'


def test_confirmed_up_breakout_remains_eligible():
    features = {'pattern_vote': 'UP', 'pattern_reasons': ['resistance_breakout'],
                'trend_vote': 'UP', 'momentum_vote': 'UP', 'recent_bar_vote': 'UP',
                'atr': 0.001, 'last_close': 1.011, 'resistance': 1.010}
    assert _confirm_closed_bar_direction('UP', StrategyType.BREAKOUT_CONFIRMATION, features)[0] is None


def test_pullback_confirmation_waits_for_momentum_to_realign_with_trend():
    features = {'pattern_vote': 'ABSTAIN', 'pattern_reasons': ['no_confirmed_pattern'],
                'trend_vote': 'UP', 'momentum_vote': 'DOWN', 'recent_bar_vote': 'DOWN',
                'momentum_change': -0.35, 'atr': 0.001, 'last_close': 1.010}
    reason, evidence = _confirm_closed_bar_direction('UP', StrategyType.PULLBACK_CONFIRMATION, features)
    assert reason == 'ai_auto_directional_conflict'
    features['momentum_vote']='UP'
    assert _confirm_closed_bar_direction('UP', StrategyType.PULLBACK_CONFIRMATION, features)[0] is None


def test_range_mean_reversion_allows_bounce_near_support_without_complex_pattern():
    features = {'pattern_vote': 'ABSTAIN', 'pattern_reasons': ['no_confirmed_pattern'],
                'trend_vote': 'ABSTAIN', 'momentum_vote': 'UP', 'recent_bar_vote': 'UP',
                'momentum_change': 0.15, 'atr': 0.001, 'last_close': 1.0002, 'support': 1.0000}
    reason, evidence = _confirm_closed_bar_direction('UP', StrategyType.RANGE_MEAN_REVERSION, features)
    assert reason is None

