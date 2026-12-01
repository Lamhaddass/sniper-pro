"""Causal indicators and a deliberately simplified fixed-payout simulator."""

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
import csv
import math


@dataclass(frozen=True)
class Candle:
    timestamp: datetime  # UTC bar OPEN time; all input bars must be completed.
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class Config:
    fast: int = 9
    slow: int = 21
    rsi_period: int = 14
    expiry_bars: int = 1
    payout: Decimal = Decimal("0.80")  # Net profit per stake on a win.
    stake: Decimal = Decimal("1")
    initial_balance: Decimal = Decimal("100")
    fee: Decimal = Decimal("0")  # Fixed cost in virtual units per resolved trade.
    adverse_bps: Decimal = Decimal("0")
    tie: str = "refund"
    step_seconds: int = 60
    split: float = 0.7

    def validate(self):
        for name in ("fast", "slow", "rsi_period", "expiry_bars", "step_seconds"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.fast >= self.slow:
            raise ValueError("fast must be less than slow")
        for name in ("payout", "stake", "initial_balance", "fee", "adverse_bps"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{name} must be a finite Decimal")
        if not Decimal("0") < self.payout <= Decimal("1"):
            raise ValueError("payout must be in (0, 1]")
        if self.stake <= 0 or self.initial_balance < self.stake + self.fee:
            raise ValueError("initial balance must cover positive stake and fee")
        if self.fee < 0 or not Decimal("0") <= self.adverse_bps < Decimal("10000"):
            raise ValueError("fee must be nonnegative; adverse_bps must be in [0, 10000)")
        if self.tie not in ("refund", "loss"):
            raise ValueError("tie must be refund or loss")
        if not math.isfinite(self.split) or not 0.5 <= self.split <= 0.9:
            raise ValueError("split must be in [0.5, 0.9]")


def load_csv(path: Path, step_seconds: int) -> tuple[list[Candle], str]:
    """Reject unsorted, duplicate, missing, nonfinite, or malformed bars; never fill."""
    path = Path(path)
    if step_seconds <= 0:
        raise ValueError("step_seconds must be positive")
    candles = []
    raw = path.read_bytes()
    # Parse the same byte snapshot whose digest is recorded, avoiding file races.
    import io
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if reader.fieldnames != ["timestamp", "open", "high", "low", "close"]:
        raise ValueError("CSV header must be timestamp,open,high,low,close")
    for line, row in enumerate(reader, 2):
        try:
            if None in row or any(v is None for v in row.values()):
                raise ValueError("wrong column count")
            stamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
                raise ValueError("timestamps must explicitly use UTC (Z or +00:00)")
            stamp = stamp.astimezone(timezone.utc)
            values = [Decimal(row[k]) for k in ("open", "high", "low", "close")]
            if any(not v.is_finite() or v <= 0 for v in values):
                raise ValueError("prices must be finite and positive")
            if any(not math.isfinite(float(v)) or float(v) == 0 for v in values):
                raise ValueError("price outside indicator numeric range")
            op, hi, lo, cl = values
            if not lo <= min(op, cl) <= max(op, cl) <= hi:
                raise ValueError("invalid OHLC bounds")
            if candles and stamp - candles[-1].timestamp != timedelta(seconds=step_seconds):
                raise ValueError("duplicate, unsorted, or missing bar; use a contiguous segment")
            candles.append(Candle(stamp, op, hi, lo, cl))
        except (ValueError, InvalidOperation, OverflowError) as exc:
            raise ValueError(f"Invalid CSV row {line}: {exc}") from exc
    if not candles:
        raise ValueError("CSV contains no candles")
    return candles, sha256(raw).hexdigest()


def ema(values: list[float], period: int) -> list[float | None]:
    """SMA seed at period-1, followed by the standard causal EMA recursion."""
    if period < 1:
        raise ValueError("period must be positive")
    result = [None] * len(values)
    if len(values) >= period:
        current = sum(v / period for v in values[:period])
        result[period - 1] = current
        alpha = 2 / (period + 1)
        for i in range(period, len(values)):
            current = alpha * values[i] + (1 - alpha) * current
            result[i] = current
    return result


def rsi(values: list[float], period: int) -> list[float | None]:
    """Wilder RSI, seeded with period changes; flat prices return 50."""
    if period < 1:
        raise ValueError("period must be positive")
    result = [None] * len(values)
    if len(values) <= period:
        return result
    changes = [values[i] - values[i - 1] for i in range(1, period + 1)]
    gain = sum(max(c, 0) / period for c in changes)
    loss = sum(max(-c, 0) / period for c in changes)
    for i in range(period, len(values)):
        if i > period:
            change = values[i] - values[i - 1]
            gain = gain * ((period - 1) / period) + max(change, 0) / period
            loss = loss * ((period - 1) / period) + max(-change, 0) / period
        result[i] = 50.0 if gain == loss == 0 else (100.0 if loss == 0 else 100 - 100 / (1 + gain / loss))
    return result


def signals(candles: list[Candle], config: Config) -> list[str]:
    config.validate()
    values = [float(c.close) for c in candles]
    fast, slow, strength = ema(values, config.fast), ema(values, config.slow), rsi(values, config.rsi_period)
    result = []
    for a, b, r in zip(fast, slow, strength):
        if a is None or b is None or r is None:
            result.append("NO TRADE")
        elif a > b and 50 <= r <= 70:
            result.append("UP")
        elif a < b and 30 <= r <= 50:
            result.append("DOWN")
        else:
            result.append("NO TRADE")
    return result


def settle(direction: str, entry: Decimal, exit_price: Decimal, cfg: Config):
    """Returns outcome and net P/L in virtual units; never sends an order."""
    if direction not in ("UP", "DOWN"):
        raise ValueError("direction must be UP or DOWN")
    if exit_price == entry:
        outcome = "TIE" if cfg.tie == "refund" else "LOSS"
    else:
        win = exit_price > entry if direction == "UP" else exit_price < entry
        outcome = "WIN" if win else "LOSS"
    gross = cfg.stake * cfg.payout if outcome == "WIN" else (-cfg.stake if outcome == "LOSS" else Decimal(0))
    return outcome, gross - cfg.fee


def simulate(candles, decisions, cfg, start, end):
    """[start,end) bounds entries AND settlements; one outstanding position."""
    cfg.validate()
    if len(decisions) != len(candles) or not 0 <= start < end <= len(candles):
        raise ValueError("invalid simulation bounds or decision count")
    balance = peak = cfg.initial_balance
    drawdown = Decimal(0)
    trades = []
    blocked_until = start
    skipped = {"overlap": 0, "incomplete_expiry": 0, "insufficient_balance": 0}
    # A signal on bar s is known only at its close; entry is bar s+1 open.
    for entry_index in range(max(1, start), end):
        signal_index = entry_index - 1
        direction = decisions[signal_index]
        if direction == "NO TRADE":
            continue
        if direction not in ("UP", "DOWN"):
            raise ValueError("invalid decision")
        if entry_index < blocked_until:
            skipped["overlap"] += 1
            continue
        exit_index = entry_index + cfg.expiry_bars - 1
        if exit_index >= end:
            skipped["incomplete_expiry"] += 1
            continue
        if balance < cfg.stake + cfg.fee:
            skipped["insufficient_balance"] += 1
            continue
        adjustment = cfg.adverse_bps / Decimal(10000)
        entry = candles[entry_index].open * (1 + adjustment if direction == "UP" else 1 - adjustment)
        outcome, pnl = settle(direction, entry, candles[exit_index].close, cfg)
        balance += pnl
        peak = max(peak, balance)
        drawdown = max(drawdown, peak - balance)
        trades.append({
            "signal_index": signal_index, "entry_index": entry_index, "exit_index": exit_index,
            "signal_available_at": candles[entry_index].timestamp.isoformat(),
            "entry_time": candles[entry_index].timestamp.isoformat(),
            "expiry_time": (candles[exit_index].timestamp + timedelta(seconds=cfg.step_seconds)).isoformat(),
            "direction": direction, "entry": str(entry), "exit": str(candles[exit_index].close),
            "outcome": outcome, "pnl_units": str(pnl), "balance_units": str(balance),
        })
        blocked_until = exit_index + 1
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    ties = len(trades) - wins - losses
    return {
        "start_index": start, "end_index_exclusive": end,
        "start_time": candles[start].timestamp.isoformat(),
        "end_time_exclusive": (candles[end - 1].timestamp + timedelta(seconds=cfg.step_seconds)).isoformat(),
        "trades": len(trades), "wins": wins, "losses": losses, "ties": ties,
        "win_rate_excluding_refunds": wins / (wins + losses) if wins + losses else None,
        "net_units": str(balance - cfg.initial_balance), "ending_balance_units": str(balance),
        "max_closed_trade_drawdown_units": str(drawdown), "skipped": skipped, "ledger": trades,
    }


def backtest(candles: list[Candle], cfg: Config) -> dict:
    cfg.validate()
    split = int(len(candles) * cfg.split)
    warmup = max(cfg.slow, cfg.rsi_period + 1)
    if split <= warmup + cfg.expiry_bars or len(candles) - split < cfg.expiry_bars + 1:
        raise ValueError("not enough candles for warmup and separate evaluation periods")
    decisions = signals(candles, cfg)
    return {
        "mode": "OFFLINE_DEMO_ONLY", "version": "0.2.0-demo",
        "model": "EMA trend + Wilder RSI; fixed parameters; no AI model",
        "config": {k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(cfg).items()},
        "candles": len(candles), "split_index": split,
        "breakeven_win_rate_no_refunds": str((cfg.stake + cfg.fee) / (cfg.stake * (1 + cfg.payout))),
        "development": simulate(candles, decisions, cfg, 0, split),
        "holdout": simulate(candles, decisions, cfg, split, len(candles)),
        "limitations": [
            "Synthetic results verify plumbing only; user CSV provenance is unverified.",
            "No Quotex quotes, payout history, tick precision, latency, or execution are verified.",
            "Entry at next bar open with zero latency is an idealized assumption.",
            "Fixed payout, fixed stake, fee, adverse entry adjustment, and tie rule are assumptions.",
            "Each period starts with a fresh virtual balance; cross-boundary positions are excluded.",
            "Holdout uses causal pre-split history for indicator warmup; no parameter search is performed.",
            "Repeatedly choosing settings after viewing holdout results invalidates its independence.",
            "Closed-trade drawdown is not intratrade risk; no predictive accuracy or profit is established.",
        ],
    }
