"""AI AUTO STRATEGY — Market regime detection and strategy selection.

This module implements an adaptive strategy engine that:
- Detects market regime from live candle data
- Selects appropriate validated strategies per regime
- Operates in shadow mode (diagnostic only, no live dispatch)
- Preserves existing MANUAL strategy mode completely
"""

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from math import isfinite, sqrt
from typing import Optional, List, Dict, Any, Tuple
from collections import deque

from .analysis import snapshot
from .chart_binding import utcnow
from .market_intelligence import analyze as analyze_market
from .signal_presentation import timeframe
from .gale_plan import MAX_ALERT_AGE_SECONDS
from .alert_policy import evaluate as evaluate_alert, validate_policy
from .signal_session import SignalSession, validate_delivery


class MarketRegime(str, Enum):
    """Market regime classifications."""
    UPTREND = "UPTREND"
    DOWNTREND = "DOWNTREND"
    RANGE = "RANGE"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    UNCERTAIN = "UNCERTAIN"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class StrategyType(str, Enum):
    """Available strategy types."""
    TREND_FOLLOWING = "TREND_FOLLOWING"
    PULLBACK_CONFIRMATION = "PULLBACK_CONFIRMATION"
    BREAKOUT_CONFIRMATION = "BREAKOUT_CONFIRMATION"
    RANGE_MEAN_REVERSION = "RANGE_MEAN_REVERSION"
    NO_TRADE = "NO_TRADE"


@dataclass(frozen=True)
class RegimeEvidence:
    """Evidence supporting a regime classification."""
    regime: MarketRegime
    confidence: float  # 0.0 to 1.0
    timestamp: str  # ISO format UTC
    asset: str
    timeframe_seconds: int
    features: Dict[str, Any]
    reasoning: List[str]


@dataclass(frozen=True)
class StrategyDecision:
    """Strategy selection decision with evidence."""
    regime: MarketRegime
    strategy: StrategyType
    confidence: float
    regime_evidence: RegimeEvidence
    reasoning: List[str]
    absta: bool = False  # True if abstaining


class AutoStrategyConfig:
    """Configuration for AI AUTO strategy engine."""
    
    def __init__(self):
        # Regime detection thresholds
        self.trend_min_efficiency = 0.20
        self.trend_min_separation_atr = 0.20
        self.high_volatility_atr_fraction = 0.015
        self.min_bars_for_regime = 50
        
        # Strategy eligibility per regime
        self.regime_strategies = {
            MarketRegime.UPTREND: [
                StrategyType.TREND_FOLLOWING,
                StrategyType.PULLBACK_CONFIRMATION,
                StrategyType.BREAKOUT_CONFIRMATION,
            ],
            MarketRegime.DOWNTREND: [
                StrategyType.TREND_FOLLOWING,
                StrategyType.PULLBACK_CONFIRMATION,
                StrategyType.BREAKOUT_CONFIRMATION,
            ],
            MarketRegime.RANGE: [
                StrategyType.RANGE_MEAN_REVERSION,
                StrategyType.NO_TRADE,
            ],
            MarketRegime.HIGH_VOLATILITY: [
                StrategyType.NO_TRADE,
            ],
            MarketRegime.UNCERTAIN: [
                StrategyType.NO_TRADE,
            ],
            MarketRegime.INSUFFICIENT_DATA: [
                StrategyType.NO_TRADE,
            ],
        }
        
        # Feature computation windows
        self.atr_period = 14
        self.regime_lookback = 20
        self.pa_lookback = 5


class AutoStrategyEngine:
    """AI AUTO Strategy Engine — shadow mode only."""
    
    def __init__(self, config: Optional[AutoStrategyConfig] = None):
        self.config = config or AutoStrategyConfig()
        self._regime_cache: Dict[str, RegimeEvidence] = {}
        self._decision_cache: Dict[str, StrategyDecision] = {}
        
    def detect_regime(self, candles: List[Any], period_seconds: int, 
                      now: datetime, asset: str) -> RegimeEvidence:
        """Detect market regime from completed candles.
        
        Args:
            candles: List of completed candle objects with open/high/low/close/timestamp
            period_seconds: Candle period in seconds (60 or 300)
            now: Current UTC time
            asset: Asset symbol (e.g., "EUR/USD (OTC)")
            
        Returns:
            RegimeEvidence with regime classification and evidence
        """
        # Validate inputs
        if not candles or len(candles) < self.config.min_bars_for_regime:
            return RegimeEvidence(
                regime=MarketRegime.INSUFFICIENT_DATA,
                confidence=0.0,
                timestamp=now.isoformat(),
                asset=asset,
                timeframe_seconds=period_seconds,
                features={},
                reasoning=[f"Need at least {self.config.min_bars_for_regime} candles, got {len(candles)}"]
            )
        
        # Validate all candles are completed and valid
        if any(c.timestamp + timedelta(seconds=period_seconds) > now for c in candles):
            # Filter out forming/future candles
            candles = [c for c in candles if c.timestamp + timedelta(seconds=period_seconds) <= now]
            
        if len(candles) < self.config.min_bars_for_regime:
            return RegimeEvidence(
                regime=MarketRegime.INSUFFICIENT_DATA,
                confidence=0.0,
                timestamp=now.isoformat(),
                asset=asset,
                timeframe_seconds=period_seconds,
                features={},
                reasoning=[f"Insufficient completed candles after filtering"]
            )
        
        # Use market_intelligence.analyze for regime detection
        try:
            intelligence = analyze_market(candles, period_seconds, now, include_models=False)
            
            regime_state = intelligence.get('regime', {}).get('state', 'RANGE_OR_UNCLEAR')
            efficiency = intelligence.get('regime', {}).get('efficiency', 0.0)
            ema_fast = intelligence.get('trend', {}).get('ema_fast')
            ema_slow = intelligence.get('trend', {}).get('ema_slow')
            separation_atr = intelligence.get('trend', {}).get('separation_atr', 0.0)
            atr = intelligence.get('trend', {}).get('atr')
            momentum_change = intelligence.get('momentum', {}).get('change_3_bars_atr', 0.0)
            
            features = {
                'efficiency': efficiency,
                'ema_separation_atr': separation_atr,
                'atr': atr or 0.0,
                'momentum_change': momentum_change,
                'ema_fast': ema_fast or 0.0,
                'ema_slow': ema_slow or 0.0,
                'trend_vote': intelligence.get('trend', {}).get('vote', 'ABSTAIN'),
                'momentum_vote': intelligence.get('momentum', {}).get('vote', 'ABSTAIN'),
                'pattern_vote': intelligence.get('pattern', {}).get('vote', 'ABSTAIN'),
                'pattern_reasons': intelligence.get('pattern', {}).get('reasons', []),
                'recent_bar_vote': intelligence.get('recent_bar', {}).get('vote', 'ABSTAIN'),
                'recent_body_fraction': intelligence.get('recent_bar', {}).get('body_fraction', 0.0),
                'last_close': float(candles[-1].close),
                'resistance': intelligence.get('pattern', {}).get('resistance'),
                'support': intelligence.get('pattern', {}).get('support'),
            }
            
            reasoning = []
            
            # Classify regime based on evidence
            if efficiency >= self.config.trend_min_efficiency and separation_atr >= self.config.trend_min_separation_atr:
                trend = intelligence.get('trend', {}).get('vote', 'ABSTAIN')
                if trend == 'UP':
                    regime = MarketRegime.UPTREND
                    confidence = min(1.0, efficiency + separation_atr)
                    reasoning.append(f"Strong uptrend: efficiency={efficiency:.3f}, separation_atr={separation_atr:.3f}")
                elif trend == 'DOWN':
                    regime = MarketRegime.DOWNTREND
                    confidence = min(1.0, efficiency + separation_atr)
                    reasoning.append(f"Strong downtrend: efficiency={efficiency:.3f}, separation_atr={separation_atr:.3f}")
                else:
                    regime = MarketRegime.RANGE
                    confidence = 0.5
                    reasoning.append(f"Trend indicators conflict")
            elif efficiency < 0.18:
                regime = MarketRegime.RANGE
                confidence = 0.6
                reasoning.append(f"Low efficiency ({efficiency:.3f}) suggests ranging market")
            else:
                regime = MarketRegime.UNCERTAIN
                confidence = 0.3
                reasoning.append(f"Inconclusive regime: efficiency={efficiency:.3f}, separation={separation_atr:.3f}")
            
            # Check for high volatility
            atr_value = atr or 0.0
            if atr_value > 0:
                # Approximate ATR fraction from close price (need close price)
                # This is approximate - real implementation would use actual close price
                pass
            
            return RegimeEvidence(
                regime=regime,
                confidence=confidence,
                timestamp=now.isoformat(),
                asset=asset,
                timeframe_seconds=period_seconds,
                features=features,
                reasoning=reasoning
            )
            
        except Exception as e:
            return RegimeEvidence(
                regime=MarketRegime.UNCERTAIN,
                confidence=0.0,
                timestamp=now.isoformat(),
                asset=asset,
                timeframe_seconds=period_seconds,
                features={},
                reasoning=[f"Regime detection error: {str(e)}"]
            )
    
    def select_strategy(self, regime_evidence: RegimeEvidence, 
                        candles: List[Any], period_seconds: int,
                        now: datetime) -> StrategyDecision:
        """Select appropriate strategy for detected regime.
        
        Args:
            regime_evidence: Detected regime with evidence
            candles: Completed candles
            period_seconds: Candle period
            now: Current time
            
        Returns:
            StrategyDecision with selected strategy and evidence
        """
        regime = regime_evidence.regime
        eligible_strategies = self.config.regime_strategies.get(regime, [StrategyType.NO_TRADE])
        
        # Enhanced strategy selection with pullback/breakout detection for trending markets
        if regime in (MarketRegime.UPTREND, MarketRegime.DOWNTREND):
            return self._select_trending_strategy(regime_evidence, candles, period_seconds, now)
            
        elif regime == MarketRegime.RANGE:
            return self._select_range_strategy(regime_evidence, candles, period_seconds, now)
            
        elif regime == MarketRegime.HIGH_VOLATILITY:
            return StrategyDecision(
                regime=regime,
                strategy=StrategyType.NO_TRADE,
                confidence=0.9,
                regime_evidence=regime_evidence,
                reasoning=["High volatility - abstaining for safety"],
                absta=True
            )
            
        else:  # UNCERTAIN or INSUFFICIENT_DATA
            return StrategyDecision(
                regime=regime,
                strategy=StrategyType.NO_TRADE,
                confidence=0.0,
                regime_evidence=regime_evidence,
                reasoning=[f"Regime {regime.value} - insufficient evidence for trading"],
                absta=True
            )

    def _select_trending_strategy(self, regime_evidence: RegimeEvidence, 
                                  candles: List[Any], period_seconds: int,
                                  now: datetime) -> StrategyDecision:
        """Select strategy for trending markets (UPTREND/DOWNTREND).
        
        Analyzes pullback vs breakout patterns based on recent candles.
        """
        regime = regime_evidence.regime
        direction = "UP" if regime == MarketRegime.UPTREND else "DOWN"
        
        # Analyze recent candles for pullback/breakout patterns
        pullback_score, breakout_score = self._analyze_pullback_breakout(candles, regime)
        
        if breakout_score > pullback_score and breakout_score > 0.6:
            # Strong breakout pattern
            strategy = StrategyType.BREAKOUT_CONFIRMATION
            reasoning = [f"Breakout confirmed in {regime.value.lower()} - breakout score: {breakout_score:.2f}"]
            confidence = regime_evidence.confidence * 0.85
        elif pullback_score > breakout_score and pullback_score > 0.6:
            # Pullback in trend
            strategy = StrategyType.PULLBACK_CONFIRMATION
            reasoning = [f"Pullback detected in {regime.value.lower()} - pullback score: {pullback_score:.2f}"]
            confidence = regime_evidence.confidence * 0.8
        else:
            # Default trend following
            strategy = StrategyType.TREND_FOLLOWING
            reasoning = [f"Trending market ({regime.value}) - using trend-following strategy"]
            confidence = regime_evidence.confidence * 0.8
            
        return StrategyDecision(
            regime=regime,
            strategy=strategy,
            confidence=confidence,
            regime_evidence=regime_evidence,
            reasoning=reasoning,
            absta=(strategy == StrategyType.NO_TRADE)
        )

    def _analyze_pullback_breakout(self, candles: List[Any], regime: MarketRegime) -> Tuple[float, float]:
        """Analyze recent candles for pullback vs breakout patterns.
        
        Returns:
            Tuple of (pullback_score, breakout_score) both in [0, 1]
        """
        if len(candles) < 21:
            return 0.0, 0.0
        last = candles[-1]
        prior = candles[-21:-1]
        direction = 1 if regime == MarketRegime.UPTREND else -1
        recent_change = float(last.close - candles[-4].close)
        recent_direction = 1 if recent_change > 0 else -1 if recent_change < 0 else 0
        pullback_score = 0.7 if recent_direction == -direction else 0.2
        # Only the latest completed candle can confirm a new boundary break.
        # A breakout by any earlier candle is stale evidence for this entry.
        if direction == 1:
            breakout = last.close > max(c.high for c in prior) and last.close > last.open
        else:
            breakout = last.close < min(c.low for c in prior) and last.close < last.open
        return pullback_score, 0.8 if breakout else 0.3

    def _select_range_strategy(self, regime_evidence: RegimeEvidence, 
                               candles: List[Any], period_seconds: int,
                               now: datetime) -> StrategyDecision:
        """Select strategy for ranging markets."""
        regime = regime_evidence.regime
        
        # Analyze range boundaries and mean reversion potential
        if len(candles) >= 20:
            recent = candles[-20:]
            highs = [float(c.high) for c in recent]
            lows = [float(c.low) for c in recent]
            closes = [float(c.close) for c in recent]
            
            range_high = max(highs)
            range_low = min(lows)
            current_close = closes[-1]
            
            # Check proximity to range boundaries
            range_size = range_high - range_low
            if range_size > 0:
                position = (closes[-1] - range_low) / range_size
                
                # Near support or resistance -> mean reversion opportunity
                if position < 0.3 or position > 0.7:
                    strategy = StrategyType.RANGE_MEAN_REVERSION
                    reasoning = ["Ranging market near boundary - mean reversion opportunity"]
                    confidence = regime_evidence.confidence * 0.8
                    return StrategyDecision(
                        regime=MarketRegime.RANGE,
                        strategy=strategy,
                        confidence=confidence,
                        regime_evidence=regime_evidence,
                        reasoning=reasoning,
                        absta=False
                    )
        
        # Default: mean reversion for ranging markets
        return StrategyDecision(
            regime=MarketRegime.RANGE,
            strategy=StrategyType.RANGE_MEAN_REVERSION,
            confidence=regime_evidence.confidence * 0.7,
            regime_evidence=regime_evidence,
            reasoning=["Ranging market detected - using mean reversion strategy"],
            absta=False
        )
    
    def analyze_shadow(self, candles: List[Any], period_seconds: int,
                       asset: str, now: datetime) -> Dict[str, Any]:
        """Run shadow analysis - produces diagnostic decisions only.
        
        This is the main entry point for shadow mode operation.
        Returns diagnostic info without any live dispatch.
        
        Returns:
            Dict with regime, strategy, confidence, and diagnostic info
        """
        now = now or utcnow()
        
        # Detect regime
        regime_evidence = self.detect_regime(candles, period_seconds, now, asset)
        
        # Select strategy
        strategy_decision = self.select_strategy(regime_evidence, candles, period_seconds, now)
        
        # Compare with current fixed strategy (MANUAL mode)
        # This would need access to the current signal snapshot
        # For now, return diagnostic info
        
        return {
            'mode': 'AI_AUTO_SHADOW',
            'timestamp': now.isoformat(),
            'asset': asset,
            'timeframe_seconds': period_seconds,
            'regime': regime_evidence.regime.value,
            'regime_confidence': regime_evidence.confidence,
            'regime_reasoning': regime_evidence.reasoning,
            'selected_strategy': strategy_decision.strategy.value,
            'strategy_confidence': strategy_decision.confidence,
            'strategy_reasoning': strategy_decision.reasoning,
            'abstaining': strategy_decision.absta,
            'regime_features': regime_evidence.features,
            'candles_analyzed': len(candles) if candles else 0,
            'diagnostic_only': True,
            'no_live_dispatch': True,
        }


# Convenience function for integration
def analyze_auto_strategy(candles, period_seconds, asset, now=None, config=None):
    """Main entry point for AI AUTO shadow analysis."""
    engine = AutoStrategyEngine(config)
    return engine.analyze_shadow(candles, period_seconds, asset, now)
