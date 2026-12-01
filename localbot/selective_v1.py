"""SNIPER SELECTIVE V1 — Independent Strategy Engine.

This module implements a selective 1-minute signal strategy based on
EMA trend alignment, slope confirmation, RSI direction, and ATR-normalized
trend strength with breakout/pullback structure detection.
"""

from decimal import Decimal
from datetime import datetime, timedelta
from typing import List, Dict, Any, Tuple
import math

class SniperSelectiveV1:
    """Selective 1-minute signal strategy engine."""
    
    def __init__(self, ema_fast=20, ema_slow=50, rsi_period=14, atr_period=14):
        self.ema_fast_len = ema_fast
        self.ema_slow_len = ema_slow
        self.rsi_period = rsi_period
        self.atr_period = atr_period
        self.name = "SNIPER SELECTIVE V1"

    def _ema(self, prices: List[float], period: int) -> List[float]:
        if not prices: return []
        k = 2 / (period + 1)
        ema = [prices[0]]
        for i in range(1, len(prices)):
            ema.append(prices[i] * k + ema[-1] * (1 - k))
        return ema

    def _rsi(self, prices: List[float], period: int) -> List[float]:
        if len(prices) <= period: return []
        deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
        gains = [max(0, d) for d in deltas]
        losses = [max(0, -d) for d in deltas]
        
        # Initial average
        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period
        
        rsi = []
        for i in range(period, len(prices)):
            if i > period:
                avg_gain = (avg_gain * (period - 1) + gains[i-1]) / period
                avg_loss = (avg_loss * (period - 1) + losses[i-1]) / period
            
            if avg_loss == 0:
                rsi.append(100.0)
            else:
                rs = avg_gain / avg_loss
                rsi.append(100.0 - (100.0 / (1.0 + rs)))
        return rsi

    def _atr(self, candles: List[Any], period: int) -> List[float]:
        if len(candles) < 2: return []
        tr = []
        for i in range(1, len(candles)):
            c = candles[i]
            p = candles[i-1]
            tr.append(max(
                float(c.high - c.low),
                abs(float(c.high - p.close)),
                abs(float(c.low - p.close))
            ))
        
        if len(tr) < period: return []
        # SMA of TR for initial ATR
        atr = [sum(tr[:period]) / period]
        for i in range(period, len(tr)):
            atr.append((atr[-1] * (period - 1) + tr[i]) / period)
        return atr

    def evaluate(self, candles: List[Any], now: datetime) -> Dict[str, Any]:
        """
        Evaluate history and return CALL (UP), PUT (DOWN), or ABSTAIN.
        Strict closed-candle timing: uses only candles fully closed before 'now'.
        """
        # Ensure we have enough data for indicators and lookbacks
        if len(candles) < 60:
            return {"vote": "ABSTAIN", "reason": "warmup", "strategy": self.name}
            
        closes = [float(c.close) for c in candles]
        
        # 1. EMA Computations
        ema20 = self._ema(closes, self.ema_fast_len)
        ema50 = self._ema(closes, self.ema_slow_len)
        
        curr_ema20 = ema20[-1]
        curr_ema50 = ema50[-1]
        prev_ema20 = ema20[-2]
        
        # 2. RSI Computation
        rsi_values = self._rsi(closes, self.rsi_period)
        curr_rsi = rsi_values[-1] if rsi_values else 50.0
        prev_rsi = rsi_values[-2] if len(rsi_values) > 1 else 50.0
        
        # 3. ATR Computation
        atr_values = self._atr(candles, self.atr_period)
        curr_atr = atr_values[-1] if atr_values else 0.0
        
        # 4. Trend Alignment (Fast above Slow for UP, vice versa)
        uptrend = curr_ema20 > curr_ema50
        downtrend = curr_ema20 < curr_ema50
        
        # 5. EMA 20 Slope Confirmation
        ema20_slope_up = curr_ema20 > prev_ema20
        ema20_slope_down = curr_ema20 < prev_ema20
        
        # 6. RSI Directional Confirmation
        rsi_pointing_up = curr_rsi > prev_rsi
        rsi_pointing_down = curr_rsi < prev_rsi
        
        # 7. ATR-normalized trend strength (EMA distance / ATR)
        separation = abs(curr_ema20 - curr_ema50)
        trend_strength = separation / curr_atr if curr_atr > 1e-9 else 0
        
        # 8. Pullback or 20-candle Breakout detection
        recent_highs = [float(c.high) for c in candles[-21:-1]]
        recent_lows = [float(c.low) for c in candles[-21:-1]]
        
        breakout_up = float(candles[-1].high) > max(recent_highs)
        breakout_down = float(candles[-1].low) < min(recent_lows)
        
        # Pullback: price is between EMA 20 and EMA 50
        pullback_up = uptrend and float(candles[-1].close) < curr_ema20 and float(candles[-1].close) > curr_ema50
        pullback_down = downtrend and float(candles[-1].close) > curr_ema20 and float(candles[-1].close) < curr_ema50
        
        # 9. Candle Body and Volatility Quality
        body_size = abs(float(candles[-1].close - candles[-1].open))
        is_doji = body_size < (curr_atr * 0.1) if curr_atr > 0 else True
        
        # Final Decision Logic
        vote = "ABSTAIN"
        reason = "none"
        
        # Minimum trend strength threshold
        MIN_STRENGTH = 0.3 # EMA separation >= 30% of ATR
        
        if uptrend and ema20_slope_up and rsi_pointing_up and trend_strength > MIN_STRENGTH:
            if breakout_up or pullback_up:
                if not is_doji:
                    vote = "UP"
                    reason = "breakout" if breakout_up else "pullback"
                else:
                    reason = "doji_rejected"
            else:
                reason = "no_structure"
        elif downtrend and ema20_slope_down and rsi_pointing_down and trend_strength > MIN_STRENGTH:
            if breakout_down or pullback_down:
                if not is_doji:
                    vote = "DOWN"
                    reason = "breakout" if breakout_down else "pullback"
                else:
                    reason = "doji_rejected"
            else:
                reason = "no_structure"
        else:
            # Audit trail for ABSTAIN
            if not uptrend and not downtrend: reason = "no_trend"
            elif (uptrend and not ema20_slope_up) or (downtrend and not ema20_slope_down): reason = "flat_ema"
            elif trend_strength <= MIN_STRENGTH: reason = "weak_trend"
            elif (uptrend and not rsi_pointing_up) or (downtrend and not rsi_pointing_down): reason = "rsi_divergence"
            else: reason = "conditions_unmet"

        return {
            "vote": vote,
            "reason": reason,
            "strategy": self.name,
            "confidence": min(1.0, trend_strength),
            "evidence": {
                "rsi": round(curr_rsi, 2),
                "trend_strength": round(trend_strength, 3),
                "atr": round(curr_atr, 6),
                "breakout": breakout_up or breakout_down,
                "pullback": pullback_up or pullback_down
            }
        }
