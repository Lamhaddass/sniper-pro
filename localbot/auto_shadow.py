"""AI AUTO STRATEGY — Shadow Mode Integration.

This module integrates the AI AUTO engine into the live data pipeline
as a shadow/diagnostic mode that produces diagnostic decisions without
affecting the live MANUAL strategy or Telegram delivery.
"""

from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List, Set, Tuple
from copy import deepcopy
import logging
import json
import threading
import time

from .auto_strategy import AutoStrategyEngine, AutoStrategyConfig
from .auto_backtest import WalkForwardBacktest
from .chart_binding import utcnow
from .live_feed import LiveFeed


@dataclass
class ShadowDecision:
    """Shadow mode diagnostic decision record."""
    timestamp: str
    asset: str
    timeframe_seconds: int
    manual_decision: Dict[str, Any]  # Current MANUAL strategy decision
    auto_decision: Dict[str, Any]    # AI AUTO diagnostic decision
    regime: str
    regime_confidence: float
    strategy: str
    strategy_confidence: float
    agreement: bool  # Whether both agree on direction
    diagnostic_only: bool = True
    # Additional metadata for debugging
    candle_close_timestamp: int = 0
    analysis_duration_ms: int = 0
    error: Optional[str] = None


class AutoShadowMode:
    """Shadow mode coordinator for AI AUTO strategy.
    
    Runs in parallel with MANUAL mode, producing diagnostic decisions
    without affecting live signal delivery or Telegram delivery.
    """
    
    def __init__(self, bot_state, config=None):
        self.bot_state = bot_state
        self.engine = AutoStrategyEngine(config)
        self.enabled = False
        self.history: List[Dict] = []
        self.max_history = 1000
        self._last_analysis: Optional[Dict] = None
        # Candle-close gating and deduplication
        self._analyzed_candles: Set[str] = set()  # asset|timeframe|close_timestamp
        self._last_analyzed_timestamp: Dict[str, int] = {}  # asset|timeframe -> last close timestamp
        self._analysis_errors: List[Dict] = []
        self._max_errors = 100
        self._last_health_check = 0
        self.logger = logging.getLogger(__name__)
        # Thread safety for concurrent access
        self._lock = threading.RLock()
        # In-flight tracking
        self._in_flight: Set[str] = set()
        self._analysis_semaphore = threading.Semaphore(1)  # Prevent concurrent analyses
        
    def enable(self):
        """Enable shadow mode."""
        self.enabled = True
        
    def disable(self):
        """Disable shadow mode."""
        self.enabled = False
        
    def _make_candle_key(self, asset: str, timeframe_seconds: int, close_timestamp: int) -> str:
        """Create a unique key for a closed candle."""
        return f"{asset}|{timeframe_seconds}|{close_timestamp}"
    
    def _get_latest_closed_candle(self, candles: List) -> Optional[Any]:
        """Get the most recent fully closed candle from the candle list."""
        if not candles:
            return None
        # The last candle in the list is the most recent
        # A candle is considered "closed" if its close timestamp + period <= now
        now = utcnow().timestamp()
        for candle in reversed(candles):
            candle_close = int(candle.timestamp.timestamp()) + self._get_candle_period(candles)
            if candle_close <= now:
                return candle
        return None
    
    def _get_candle_period(self, candles: List) -> int:
        """Get the candle period from the candle list."""
        if len(candles) < 2:
            return 60  # default
        return int(candles[-1].timestamp.timestamp() - candles[-2].timestamp.timestamp())
    
    def _record_error(self, error_category: str, asset: str, timeframe_seconds: int, 
                      candle_timestamp: Optional[int], error_msg: str):
        """Record an error with structured diagnostics."""
        error_record = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'error_category': error_category,
            'asset': asset,
            'timeframe_seconds': timeframe_seconds,
            'candle_timestamp': candle_timestamp,
            'error_message': error_msg,
            'last_successful_analysis': self._last_analysis.get('timestamp') if self._last_analysis else None,
            'shadow_mode_health': 'degraded' if len(self._analysis_errors) > 5 else 'healthy'
        }
        self._analysis_errors.append(error_record)
        # Keep only last max_errors
        if len(self._analysis_errors) > self._max_errors:
            self._analysis_errors = self._analysis_errors[-self._max_errors:]
        
        # Log error
        self.logger.error(
            f"Shadow Mode Error [{error_category}] asset={asset} timeframe={timeframe_seconds}s "
            f"candle_ts={candle_timestamp} error={error_msg}"
        )
    
    def _record_health(self, asset: str, timeframe_seconds: int, candle_timestamp: int, success: bool):
        """Record health check data."""
        now = utcnow().timestamp()
        self._last_health_check = now
        if not success:
            # Will be handled by _record_error
            pass

    def analyze_live(self, snapshot: Dict[str, Any], candles: List = None, period_seconds: int = 60, asset: str = '') -> Optional[Dict[str, Any]]:
        """Analyze closed candles verified by the backend's passive market feed."""
        if not self.enabled:
            return None
        chart = snapshot.get('chart') or {}
        source = snapshot.get('raw_source') or {}
        data = source.get('data') or {}
        binding = data.get('workspace_binding') or {}
        period = chart.get('step_seconds')
        market = chart.get('asset')
        if (not market or type(period) is not int or period <= 0 or not chart.get('fresh')
                or not snapshot.get('raw_price_connected')
                or data.get('kind') != 'quotex-browser-observed'
                or data.get('capture', {}).get('synthetic') is not False
                or not chart.get('context_id') or binding.get('context_id') != chart['context_id']):
            return None
        market += ' (OTC)' if chart.get('otc') else ''
        if asset and (asset != market or period_seconds != period):
            return None
        key = None
        close = None
        try:
            closed = self._convert_observed_chart(source.get('chart') or [])
            now = utcnow()
            closed = [bar for bar in closed if bar.timestamp.timestamp() + period <= now.timestamp()]
            if len(closed) < 50:
                return None
            close = int(closed[-1].timestamp.timestamp()) + period
            candidate = self._make_candle_key(market, period, close)
            with self._lock:
                if candidate in self._analyzed_candles or candidate in self._in_flight:
                    return None
                self._in_flight.add(candidate)
                key = candidate
            analysis = self.engine.analyze_shadow(closed[-200:], period, market, now)
            manual = (snapshot.get('snapshot') or {}).get('decision', {})
            record = {
                'timestamp': now.isoformat(), 'asset': market,
                'timeframe': f'{period//60}M' if period % 60 == 0 else f'{period}s',
                'manual_decision': {'vote': manual.get('vote', 'ABSTAIN'), 'reasons': manual.get('reasons', [])},
                'auto_decision': {
                    'strategy': analysis.get('selected_strategy', 'NO_TRADE'),
                    **{name: analysis.get(name, default) for name, default in (
                        ('regime', 'UNKNOWN'), ('regime_confidence', 0.0), ('strategy_confidence', 0.0),
                        ('regime_reasoning', []), ('strategy_reasoning', []))}
                },
                'agreement': False, 'diagnostic_only': True, 'no_live_dispatch': True,
                'candle_close_timestamp': close, 'analysis_duration_ms': 0,
            }
            with self._lock:
                self._record_health(market, period, close, True)
                self._analyzed_candles.add(key)
                self._last_analysis = record
                self.history.append(record)
                if len(self.history) > self.max_history:
                    self.history.pop(0)
            return record
        except Exception as error:
            self._record_error(type(error).__name__, market, period, close, str(error))
            return None
        finally:
            if key is not None:
                with self._lock:
                    self._in_flight.discard(key)
    
    def get_last_analysis(self) -> Optional[Dict]:
        """Get last shadow analysis for UI display."""
        return self._last_analysis
    
    def get_history(self, limit: int = 100) -> List[Dict]:
        """Get recent shadow decisions."""
        return self.history[-limit:] if self.history else []
    
    def get_stats(self) -> Dict[str, Any]:
        """Get shadow mode statistics."""
        if not self.history:
            return {'enabled': self.enabled, 'total_analyses': 0}
        
        total = len(self.history)
        agreements = sum(1 for h in self.history if h.get('agreement', False))
        
        return {
            'enabled': self.enabled,
            'total_analyses': total,
            'agreements': agreements,
            'agreement_rate': agreements / total if total > 0 else 0,
            'last_analysis': self._last_analysis
        }
    
    def _convert_observed_chart(self, raw_candles: List[Dict]) -> List:
        """Convert observed chart data to candle objects for analysis."""
        from datetime import datetime, timezone
        from decimal import Decimal
        
        class Candle:
            def __init__(self, timestamp, open_, high, low, close):
                self.timestamp = timestamp
                self.open = Decimal(str(open_))
                self.high = Decimal(str(high))
                self.low = Decimal(str(low))
                self.close = Decimal(str(close))
        
        candles = []
        for row in raw_candles:
            # raw_candles from observed_chart have: index, time, open, high, low, close, ema_fast, ema_slow
            time_str = row.get('time')
            if isinstance(time_str, str):
                timestamp = datetime.fromisoformat(time_str.replace('Z', '+00:00'))
            else:
                timestamp = datetime.fromtimestamp(time_str, tz=timezone.utc)
            
            candles.append(Candle(
                timestamp=timestamp,
                open_=row.get('open', 0),
                high=row.get('high', 0),
                low=row.get('low', 0),
                close=row.get('close', 0)
            ))
        return candles


# Integration function for live_feed.py
def create_shadow_mode(bot_state) -> 'AutoShadowMode':
    """Factory function to create shadow mode from BotState."""
    return AutoShadowMode(bot_state)


def run_shadow_analysis(bot_state, snapshot: Dict) -> Optional[Dict]:
    """Run shadow analysis if enabled, return diagnostic info."""
    if not hasattr(bot_state, '_shadow_mode') or bot_state._shadow_mode is None:
        bot_state._shadow_mode = AutoShadowMode(bot_state)
    
    shadow = bot_state._shadow_mode
    if not shadow.enabled:
        return None
        
    return shadow.analyze_live(snapshot)
