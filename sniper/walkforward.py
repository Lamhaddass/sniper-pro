"""Expanding, purged walk-forward evaluations and a final chronological holdout."""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from .engine import Config, settle, signals, simulate
from .intelligence import AgentConfig, RiskState, build_features, local_agents
from .ml import train_local


def json_safe(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def digest(value):
    return sha256(json.dumps(json_safe(value), sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def code_digest():
    files = sorted(Path(__file__).parent.glob("*.py"))
    return digest({p.name: sha256(p.read_bytes()).hexdigest() for p in files})


@dataclass(frozen=True)
class WalkConfig:
    min_train: int = 300
    test_bars: int = 200
    gap_bars: int = 5
    holdout_fraction: float = 0.2
    ml_enabled: bool = False

    def validate(self, n, cfg, ac):
        for name in ("min_train", "test_bars", "gap_bars"):
            v = getattr(self, name)
            if type(v) is not int or v < (0 if name == "gap_bars" else 1):
                raise ValueError(f"{name} has an invalid value")
        if type(self.ml_enabled) is not bool:
            raise ValueError("ml_enabled must be boolean")
        if not isfinite(self.holdout_fraction) or not 0.1 <= self.holdout_fraction <= 0.4:
            raise ValueError("holdout_fraction must be in [0.1,0.4]")
        warmup = max(cfg.slow, cfg.rsi_period+1, ac.macd_slow+ac.macd_signal-1, ac.regime_lookback+1, ac.atr_period, ac.pa_lookback+1)
        if self.min_train < warmup+cfg.expiry_bars+40:
            raise ValueError("min_train must cover warmup, expiry, and 40 possible training examples")
        dev_end = int(n*(1-self.holdout_fraction))
        first = self.min_train+self.gap_bars+1
        if self.test_bars < cfg.expiry_bars or dev_end-first < cfg.expiry_bars or n-dev_end < cfg.expiry_bars:
            raise ValueError("insufficient bars for walk-forward and a separate final holdout")


def expectancy(result, cfg):
    n = result["trades"]
    result["observed_expectancy_units_per_trade"] = str(Decimal(result["net_units"])/n) if n else None
    result["breakeven_win_rate_no_refunds"] = str((cfg.stake+cfg.fee)/(cfg.stake*(1+cfg.payout)))
    # Fee applies to refunded ties too. Conditional decisive-trade threshold includes them.
    decisive = result["wins"]+result["losses"]
    result["breakeven_decisive_win_rate_at_observed_refunds"] = str((cfg.stake*decisive+cfg.fee*n)/(cfg.stake*(1+cfg.payout)*decisive)) if decisive else None
    return result


def simulate_agents(candles, features, cfg, ac, start, end, provenance, fold_id, model=None, ml_enabled=False):
    """Risk state is updated ONLY when a settlement is already known at signal time."""
    state = RiskState(cfg.initial_balance, cfg.initial_balance)
    ledger, logs = [], []
    skipped = Counter()
    pending = None
    max_drawdown = Decimal(0)

    def resolve(position):
        nonlocal max_drawdown
        direction, e, x = position["direction"], position["entry_index"], position["exit_index"]
        adjust = cfg.adverse_bps/10000
        entry = candles[e].open*(1+adjust if direction == "UP" else 1-adjust)
        outcome, pnl = settle(direction, entry, candles[x].close, cfg)
        state.balance += pnl
        state.peak = max(state.peak, state.balance)
        max_drawdown = max(max_drawdown, state.peak-state.balance)
        state.loss_streak = state.loss_streak+1 if outcome == "LOSS" else 0
        if state.loss_streak >= ac.max_loss_streak:
            state.cooldown_until = x+ac.cooldown_bars+1
            state.loss_streak = 0
        ledger.append(dict(position, signal_available_at=candles[e].timestamp.isoformat(),
                           entry_time=candles[e].timestamp.isoformat(), expiry_time=(candles[x].timestamp+timedelta(seconds=cfg.step_seconds)).isoformat(),
                           entry=str(entry), exit=str(candles[x].close), outcome=outcome,
                           pnl_units=str(pnl), balance_units=str(state.balance)))

    for e in range(start, end):
        s = e-1
        if pending is not None and pending["exit_index"] <= s:
            resolve(pending)
            pending = None
        agent_results = local_agents(features[s], cfg, ac, state, model, ml_enabled)
        decision = agent_results[-1]
        signal_id = digest({"run": provenance["run_id"], "fold": fold_id, "signal_index": s})
        status = "ABSTAIN"
        if decision.vote in ("UP", "DOWN"):
            x = e+cfg.expiry_bars-1
            if x >= end:
                status = "INCOMPLETE_EXPIRY"
            else:
                status = "SIMULATED"
                pending = {"signal_id": signal_id, "signal_index": s, "entry_index": e, "exit_index": x, "direction": decision.vote}
                state.blocked_until_entry = x+1
        skipped[status] += 1
        logs.append({"signal_id": signal_id, "run_id": provenance["run_id"], "fold": fold_id,
                     "signal_index": s, "available_at": candles[e].timestamp.isoformat(), "data_sha256": provenance["data_sha256"],
                     "config_sha256": provenance["config_sha256"], "code_sha256": provenance["code_sha256"],
                     "model_sha256": model.snapshot()["model_sha256"] if model else None,
                     "agents": [a.json() for a in agent_results], "simulation_status": status})
    if pending is not None:
        resolve(pending)
    wins = sum(t["outcome"] == "WIN" for t in ledger)
    losses = sum(t["outcome"] == "LOSS" for t in ledger)
    result = {"start_index": start, "end_index_exclusive": end,
              "start_time": candles[start].timestamp.isoformat(),
              "end_time_exclusive": (candles[end-1].timestamp+timedelta(seconds=cfg.step_seconds)).isoformat(),
              "trades": len(ledger), "wins": wins, "losses": losses, "ties": len(ledger)-wins-losses,
              "win_rate_excluding_refunds": wins/(wins+losses) if wins+losses else None,
              "net_units": str(state.balance-cfg.initial_balance), "ending_balance_units": str(state.balance),
              "max_closed_trade_drawdown_units": str(max_drawdown), "evaluation_bars": end-start,
              "signal_coverage": len(ledger)/(end-start), "statuses": dict(skipped), "ledger": ledger}
    return expectancy(result, cfg), logs


def aggregate(results, cfg):
    counts = {key: sum(r[key] for r in results) for key in ("trades", "wins", "losses", "ties")}
    net = sum((Decimal(r["net_units"]) for r in results), Decimal(0))
    decisive = counts["wins"]+counts["losses"]
    return expectancy(dict(counts, net_units=str(net), win_rate_excluding_refunds=counts["wins"]/decisive if decisive else None,
                           folds=len(results), balance_policy="each fold resets; pooled net is not a continuous equity curve"), cfg)


def walk_forward(candles, cfg=Config(), ac=AgentConfig(), wc=WalkConfig(), data=None):
    cfg.validate()
    ac.validate()
    wc.validate(len(candles), cfg, ac)
    if not data or data.get("kind") not in ("synthetic", "user-csv-unverified") or not data.get("sha256") or not data.get("source", "").strip():
        raise ValueError("explicit dataset kind, source and SHA-256 required")
    features = build_features(candles, cfg, ac)
    baseline = signals(candles, cfg)
    configs = json_safe({"simulation": asdict(cfg), "agents": asdict(ac), "walkforward": asdict(wc)})
    provenance = {"data_sha256": data["sha256"], "config_sha256": digest(configs), "code_sha256": code_digest()}
    provenance["run_id"] = digest(dict(provenance, data=data))
    dev_end = int(len(candles)*(1-wc.holdout_fraction))
    windows = []
    for start in range(wc.min_train+wc.gap_bars+1, dev_end, wc.test_bars):
        end = min(start+wc.test_bars, dev_end)
        if end-start >= cfg.expiry_bars:
            windows.append((f"walk-{len(windows)+1}", start, end))
    windows.append(("final-holdout", dev_end, len(candles)))
    folds, logs = [], []
    for name, start, end in windows:
        fit_end = start-1-wc.gap_bars
        # Defense in depth: training has no access to later candles or feature rows.
        model = train_local(candles[:fit_end], features[:fit_end], cfg, fit_end) if wc.ml_enabled else None
        result, audit = simulate_agents(candles, features, cfg, ac, start, end, provenance, name, model, wc.ml_enabled)
        old = expectancy(simulate(candles, baseline, cfg, start, end), cfg)
        old["signal_coverage"] = old["trades"]/(end-start)
        baseline_entries = {t['signal_index'] for t in old['ledger']}
        for log in audit:
            log['baseline_vote'] = baseline[log['signal_index']]
            log['baseline_simulated'] = log['signal_index'] in baseline_entries
        for trade in old['ledger']:
            trade['signal_id'] = audit[trade['signal_index']-(start-1)]['signal_id']
        folds.append({"id": name, "fit_end_exclusive": fit_end, "first_test_signal": start-1,
                      "gap_bars": wc.gap_bars, "test_start": start, "test_end_exclusive": end,
                      "ml_status": "disabled" if not wc.ml_enabled else ("trained" if model else "abstains_insufficient_training"),
                      "model": model.snapshot() if model else None, "v03": result, "v02": old})
        logs.extend(audit)
    report = {"version": "0.3.0-demo", "mode": "OFFLINE_DEMO_ONLY", "data": dict(data, provenance_verified=False),
              "candles": len(candles), "config": configs, "provenance": provenance, "holdout_start": dev_end,
              "walk_forward": folds[:-1], "final_holdout": folds[-1],
              "walk_forward_pooled": {v: aggregate([f[v] for f in folds[:-1]], cfg) for v in ("v02", "v03")},
              "signal_logs": logs,
              "limitations": [
                  "Synthetic data verifies implementation only; no real-market predictive edge or profit is established.",
                  "User CSV labels and rights are unverified; there is no live feed or Quotex connection.",
                  "Scores and centroid margins are heuristic support, not calibrated winning probabilities.",
                  "No parameter selection or calibration on test/holdout. Repeated manual tuning on these reports contaminates evaluation.",
                  "Final holdout is separated from walk-forward tests. Expanding training may include earlier walk-forward outcomes.",
                  "Every fold and final holdout resets balance. Pooled net is a sum of independent experiments, not one equity curve.",
                  "Both versions share bars, payout, fee, entry adjustment and expiry; V0.3 adds conservative gates, V0.2 retains its original policy.",
                  "Entry is next open with zero latency; fixed payout, fees, refunds and adverse bps are assumptions, not broker-specific execution.",
                  "Overlapping and cross-boundary simulations are excluded; cooldown and drawdown state use only settled past trades.",
                  "No API access is assumed free. GPT-6/Claude reviewers are disabled interfaces and never affect decisions.",
                  "Telegram and cloud hosting are outside V0.3. Licensed data, permission checks and genuine out-of-sample evaluation remain pending."]}
    return json_safe(report)
