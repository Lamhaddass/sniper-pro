"""Independent deterministic research agents. Scores are NOT win probabilities."""

from dataclasses import asdict, dataclass
from decimal import Decimal
from math import isfinite

from .engine import Config, ema, rsi

ABSTAIN = "ABSTAIN"


@dataclass(frozen=True)
class AgentResult:
    agent: str
    vote: str
    score: float
    reasons: tuple[str, ...]
    evidence: dict
    version: str = "0.3.0"
    score_semantics: str = "heuristic support only; not a calibrated winning probability"

    def __post_init__(self):
        if self.vote not in ("UP", "DOWN", "ALLOW", "BLOCK", ABSTAIN):
            raise ValueError("invalid agent vote")
        if not isfinite(self.score) or not 0 <= self.score <= 1:
            raise ValueError("score must be finite in [0,1]")

    def json(self):
        return asdict(self)


@dataclass(frozen=True)
class AgentConfig:
    pa_lookback: int = 5
    regime_lookback: int = 20
    atr_period: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    min_efficiency: float = 0.20
    min_trend_atr: float = 0.20
    min_atr_fraction: float = 0.00001
    max_atr_fraction: float = 0.02
    max_bar_atr: float = 3.0
    min_payout: Decimal = Decimal("0.7001")
    max_loss_streak: int = 3
    cooldown_bars: int = 10
    max_drawdown_fraction: Decimal = Decimal("0.20")

    def validate(self):
        for name in ("pa_lookback", "regime_lookback", "atr_period", "macd_fast", "macd_slow", "macd_signal", "max_loss_streak", "cooldown_bars"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.macd_fast >= self.macd_slow:
            raise ValueError("MACD fast must be less than slow")
        for name in ("min_efficiency", "min_trend_atr", "min_atr_fraction", "max_atr_fraction", "max_bar_atr"):
            v = getattr(self, name)
            if not isfinite(v) or v <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.min_efficiency > 1 or self.min_atr_fraction >= self.max_atr_fraction:
            raise ValueError("invalid efficiency or ATR bounds")
        if not isinstance(self.min_payout, Decimal) or not self.min_payout.is_finite() or not 0 < self.min_payout <= 1:
            raise ValueError("min_payout must be a finite Decimal in (0,1]")
        if not isinstance(self.max_drawdown_fraction, Decimal) or not self.max_drawdown_fraction.is_finite() or not 0 < self.max_drawdown_fraction <= 1:
            raise ValueError("drawdown fraction must be a finite Decimal in (0,1]")


def atr(candles, period=14):
    """Wilder ATR: first TR is high-low; SMA seed of period TRs."""
    if period < 1:
        raise ValueError("period must be positive")
    tr = [float(c.high - c.low) if i == 0 else max(float(c.high - c.low), abs(float(c.high - candles[i-1].close)), abs(float(c.low - candles[i-1].close))) for i, c in enumerate(candles)]
    out = [None] * len(tr)
    if len(tr) >= period:
        value = sum(v / period for v in tr[:period])
        out[period-1] = value
        for i in range(period, len(tr)):
            value = value * ((period-1) / period) + tr[i] / period
            out[i] = value
    return out


def macd(values, fast=12, slow=26, signal=9):
    if not 0 < fast < slow or signal < 1:
        raise ValueError("invalid MACD periods")
    a, b = ema(values, fast), ema(values, slow)
    line = [None if x is None or y is None else x-y for x, y in zip(a, b)]
    valid = [v for v in line if v is not None]
    smooth = [None] * min(len(values), slow-1) + ema(valid, signal)
    histogram = [None if x is None or y is None else x-y for x, y in zip(line, smooth)]
    return line, smooth, histogram


def build_features(candles, cfg=Config(), ac=AgentConfig()):
    """Prefix invariant: no centered windows, fill from future, or full-data scaling."""
    cfg.validate()
    ac.validate()
    close = [float(c.close) for c in candles]
    fast, slow = ema(close, cfg.fast), ema(close, cfg.slow)
    strength, volatility = rsi(close, cfg.rsi_period), atr(candles, ac.atr_period)
    line, smooth, hist = macd(close, ac.macd_fast, ac.macd_slow, ac.macd_signal)
    result = []
    for i, c in enumerate(candles):
        frame = {"index": i, "close": close[i], "open": float(c.open), "high": float(c.high), "low": float(c.low),
                 "ema_fast": fast[i], "ema_slow": slow[i], "rsi": strength[i], "atr": volatility[i],
                 "macd": line[i], "macd_signal": smooth[i], "macd_histogram": hist[i]}
        if i >= ac.pa_lookback:
            past = candles[i-ac.pa_lookback:i]
            frame.update(prior_high=max(float(p.high) for p in past), prior_low=min(float(p.low) for p in past))
        if i >= ac.regime_lookback:
            path = sum(abs(close[j]-close[j-1]) for j in range(i-ac.regime_lookback+1, i+1))
            frame["efficiency"] = min(1.0, abs(close[i]-close[i-ac.regime_lookback]) / path) if path else 0.0
        numeric = [v for v in frame.values() if v is not None]
        if not all(isfinite(v) for v in numeric):
            raise ValueError("indicator numeric overflow; rescale input prices")
        result.append(frame)
    return result


class PriceActionAgent:
    def evaluate(self, f):
        ev = {k: f.get(k) for k in ("open", "high", "low", "close", "prior_high", "prior_low")}
        if f.get("prior_high") is None:
            return AgentResult("price_action", ABSTAIN, 0, ("warmup",), ev)
        width = f["high"] - f["low"]
        body = abs(f["close"]-f["open"]) / width if width else 0
        ev["body_fraction"] = body
        if body < 0.35:
            return AgentResult("price_action", ABSTAIN, 0, ("indecisive_candle",), ev)
        if f["close"] > f["prior_high"] and f["close"] > f["open"]:
            return AgentResult("price_action", "UP", body, ("close_above_prior_high",), ev)
        if f["close"] < f["prior_low"] and f["close"] < f["open"]:
            return AgentResult("price_action", "DOWN", body, ("close_below_prior_low",), ev)
        return AgentResult("price_action", ABSTAIN, 0, ("no_confirmed_breakout",), ev)


class TechnicalAgent:
    def evaluate(self, f):
        ev = {k: f.get(k) for k in ("ema_fast", "ema_slow", "rsi", "macd", "macd_signal", "macd_histogram", "atr")}
        if any(v is None for v in ev.values()):
            return AgentResult("technical", ABSTAIN, 0, ("warmup",), ev)
        if f["atr"] <= 0:
            return AgentResult("technical", ABSTAIN, 0, ("zero_volatility",), ev)
        up = f["ema_fast"] > f["ema_slow"] and 50 <= f["rsi"] <= 70 and f["macd_histogram"] > 0
        down = f["ema_fast"] < f["ema_slow"] and 30 <= f["rsi"] <= 50 and f["macd_histogram"] < 0
        if up or down:
            score = min(1.0, abs(f["ema_fast"]-f["ema_slow"]) / f["atr"])
            return AgentResult("technical", "UP" if up else "DOWN", score, ("ema_rsi_macd_aligned",), ev)
        return AgentResult("technical", ABSTAIN, 0, ("indicators_disagree_or_rsi_extreme",), ev)


class MarketRegimeAgent:
    def __init__(self, config=AgentConfig()):
        config.validate()
        self.config = config

    def evaluate(self, f):
        ev = {k: f.get(k) for k in ("efficiency", "atr", "ema_fast", "ema_slow")}
        if any(v is None for v in ev.values()):
            return AgentResult("market_regime", ABSTAIN, 0, ("warmup",), ev)
        separation = abs(f["ema_fast"]-f["ema_slow"]) / f["atr"] if f["atr"] > 0 else 0
        ev["ema_separation_atr"] = separation
        trend = f["efficiency"] >= self.config.min_efficiency and separation >= self.config.min_trend_atr
        ev["regime"] = "TREND" if trend else "RANGE_OR_UNCLEAR"
        return AgentResult("market_regime", "ALLOW" if trend else ABSTAIN, f["efficiency"] if trend else 0,
                           ("trend_supported" if trend else "range_or_unclear",), ev)


@dataclass
class RiskState:
    balance: Decimal
    peak: Decimal
    loss_streak: int = 0
    cooldown_until: int = -1
    blocked_until_entry: int = 0


class RiskGateAgent:
    def __init__(self, config=AgentConfig()):
        config.validate()
        self.config = config

    def evaluate(self, f, cfg, state):
        ac = self.config
        reasons = []
        vol = f.get("atr")
        ev = {"balance_units": str(state.balance), "peak_units": str(state.peak), "payout": str(cfg.payout),
              "loss_streak": state.loss_streak, "cooldown_until": state.cooldown_until}
        if vol is None:
            reasons.append("atr_warmup")
        else:
            fraction = vol / f["close"]
            bar_atr = (f["high"]-f["low"]) / vol if vol > 0 else None
            ev.update(atr_fraction=fraction, bar_atr=bar_atr)
            if not ac.min_atr_fraction <= fraction <= ac.max_atr_fraction:
                reasons.append("volatility_outside_limits")
            if bar_atr is None or bar_atr > ac.max_bar_atr:
                reasons.append("abnormal_bar_range")
        if cfg.payout < ac.min_payout:
            reasons.append("payout_below_floor")
        if cfg.fee >= cfg.stake * cfg.payout:
            reasons.append("cost_consumes_winning_payout")
        if state.balance < cfg.stake + cfg.fee:
            reasons.append("insufficient_balance")
        if state.peak - state.balance >= state.peak * ac.max_drawdown_fraction:
            reasons.append("drawdown_limit")
        if f["index"] < state.cooldown_until:
            reasons.append("loss_streak_cooldown")
        if f["index"] + 1 < state.blocked_until_entry:
            reasons.append("outstanding_simulation")
        return AgentResult("risk_gate", "BLOCK" if reasons else "ALLOW", 0 if reasons else 1,
                           tuple(reasons) if reasons else ("local_risk_checks_passed",), ev)


class DecisionAgent:
    def evaluate(self, pa, technical, regime, risk, ml=None):
        agents = [pa, technical, regime, risk] + ([ml] if ml is not None else [])
        ev = {a.agent: {"vote": a.vote, "score": a.score} for a in agents}
        if risk.vote != "ALLOW":
            return AgentResult("decision", ABSTAIN, 0, ("risk_veto",), ev)
        if regime.vote != "ALLOW":
            return AgentResult("decision", ABSTAIN, 0, ("regime_abstention",), ev)
        if pa.vote not in ("UP", "DOWN") or pa.vote != technical.vote:
            return AgentResult("decision", ABSTAIN, 0, ("directional_consensus_missing",), ev)
        if ml is not None and ml.vote != pa.vote:
            return AgentResult("decision", ABSTAIN, 0, ("optional_ml_not_aligned",), ev)
        # Equal support average is a descriptive score, never mapped to a payout edge.
        voters = [pa, technical] + ([ml] if ml is not None else [])
        return AgentResult("decision", pa.vote, sum(a.score for a in voters)/len(voters), ("consensus_with_risk_approval",), ev)


def local_agents(f, cfg, ac, state, model=None, ml_enabled=False):
    pa, technical = PriceActionAgent().evaluate(f), TechnicalAgent().evaluate(f)
    regime, risk = MarketRegimeAgent(ac).evaluate(f), RiskGateAgent(ac).evaluate(f, cfg, state)
    ml = None
    if ml_enabled:
        ml = model.evaluate(f) if model is not None else AgentResult("ml", ABSTAIN, 0, ("training_unavailable",), {})
    decision = DecisionAgent().evaluate(pa, technical, regime, risk, ml)
    return [pa, technical, regime, risk] + ([ml] if ml else []) + [decision]
