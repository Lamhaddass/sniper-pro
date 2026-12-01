"""Causality, economic arithmetic, gates, audit joins and end-to-end checks."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal as D
import csv
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from sniper.__main__ import generate, main
from sniper.engine import Config, load_csv, signals, simulate
from sniper.intelligence import (ABSTAIN, AgentConfig, AgentResult, DecisionAgent, MarketRegimeAgent,
                                PriceActionAgent, RiskGateAgent, RiskState, TechnicalAgent, atr,
                                build_features, macd)
from sniper.ml import LocalModel, train_local
from sniper.research_cli import html_report, load_agent_config, write_report
from sniper.reviewers import FutureReviewer, ReviewerConfig
from sniper.walkforward import WalkConfig, aggregate, expectancy, simulate_agents, walk_forward
from test_engine import candles


class IndicatorsAndAgents(unittest.TestCase):
    def setUp(self):
        self.f = {"index": 50, "open": 100., "high": 102., "low": 100., "close": 102., "prior_high": 101., "prior_low": 99.,
                  "ema_fast": 101., "ema_slow": 100., "rsi": 60., "macd": 0.8, "macd_signal": 0.5,
                  "macd_histogram": 0.3, "atr": 1., "efficiency": 0.6}

    def test_atr_seed_gap_and_wilder_hand_calculation(self):
        data = candles([10, 12, 11, 15])  # TR = 0,2,1,4
        out = atr(data, 3)
        self.assertEqual(out[:3], [None, None, 1.0])
        self.assertEqual(out[3], 2.0)
        data[1] = replace(data[1], open=D(12), low=D(12), high=D(12), close=D(12))
        self.assertEqual(atr(data, 2)[1], 1.0)  # Gap is included even with zero range.

    def test_macd_known_linear_values_and_warmup(self):
        line, smooth, hist = macd([1., 2., 3., 4., 5.], 2, 3, 2)
        self.assertEqual(line[:2], [None, None])
        self.assertAlmostEqual(line[2], 0.5)
        self.assertIsNone(smooth[2])
        self.assertAlmostEqual(smooth[3], 0.5)
        self.assertAlmostEqual(hist[4], 0.)

    def test_price_action_both_directions_and_abstention(self):
        self.assertEqual(PriceActionAgent().evaluate(self.f).vote, "UP")
        self.assertEqual(PriceActionAgent().evaluate(dict(self.f, close=98., open=100., high=100., low=98.)).vote, "DOWN")
        self.assertEqual(PriceActionAgent().evaluate(dict(self.f, close=100.1)).vote, ABSTAIN)
        self.assertEqual(PriceActionAgent().evaluate({}).reasons, ("warmup",))

    def test_technical_consensus_and_extremes(self):
        self.assertEqual(TechnicalAgent().evaluate(self.f).vote, "UP")
        self.assertEqual(TechnicalAgent().evaluate(dict(self.f, ema_fast=99., rsi=40., macd_histogram=-.3)).vote, "DOWN")
        self.assertEqual(TechnicalAgent().evaluate(dict(self.f, rsi=80.)).vote, ABSTAIN)
        self.assertEqual(TechnicalAgent().evaluate(dict(self.f, macd_histogram=-.3)).vote, ABSTAIN)
        self.assertEqual(TechnicalAgent().evaluate({}).vote, ABSTAIN)

    def test_regime_range_and_trend(self):
        self.assertEqual(MarketRegimeAgent().evaluate(self.f).vote, "ALLOW")
        self.assertEqual(MarketRegimeAgent().evaluate(dict(self.f, efficiency=.01)).vote, ABSTAIN)
        self.assertEqual(MarketRegimeAgent().evaluate({}).vote, ABSTAIN)

    def test_risk_each_gate_has_structured_reason(self):
        cfg, ac = Config(), AgentConfig()
        state = RiskState(D(100), D(100))
        gate = RiskGateAgent(ac)
        self.assertEqual(gate.evaluate(self.f, cfg, state).vote, "ALLOW")
        cases = [({"atr": 0.}, cfg, state, "volatility_outside_limits"),
                 ({"high": 110.}, cfg, state, "abnormal_bar_range"),
                 ({}, replace(cfg, payout=D(".6")), state, "payout_below_floor"),
                 ({}, replace(cfg, fee=D(".8")), state, "cost_consumes_winning_payout"),
                 ({}, cfg, RiskState(D(0), D(100)), "insufficient_balance"),
                 ({}, cfg, RiskState(D(80), D(100)), "drawdown_limit"),
                 ({}, cfg, RiskState(D(100), D(100), cooldown_until=51), "loss_streak_cooldown"),
                 ({}, cfg, RiskState(D(100), D(100), blocked_until_entry=52), "outstanding_simulation")]
        for change, c, s, reason in cases:
            with self.subTest(reason=reason):
                result = gate.evaluate(dict(self.f, **change), c, s)
                self.assertEqual(result.vote, "BLOCK")
                self.assertIn(reason, result.reasons)

    def test_ensemble_vetoes_disagreement_and_optional_ml_abstention(self):
        up = AgentResult("pa", "UP", .7, ("test",), {})
        down = replace(up, agent="technical", vote="DOWN")
        allow = AgentResult("gate", "ALLOW", 1., ("test",), {})
        decision = DecisionAgent()
        self.assertEqual(decision.evaluate(up, up, allow, allow).vote, "UP")
        self.assertEqual(decision.evaluate(up, down, allow, allow).vote, ABSTAIN)
        self.assertEqual(decision.evaluate(up, up, allow, replace(allow, vote="BLOCK")).reasons, ("risk_veto",))
        self.assertEqual(decision.evaluate(up, up, replace(allow, vote=ABSTAIN), allow).vote, ABSTAIN)
        self.assertEqual(decision.evaluate(up, up, allow, allow, replace(up, vote=ABSTAIN)).vote, ABSTAIN)

    def test_scores_explicitly_not_probabilities(self):
        result = PriceActionAgent().evaluate(self.f).json()
        self.assertIn("not a calibrated", result["score_semantics"])
        for score in (-1, 2, float("nan")):
            with self.assertRaises(ValueError):
                AgentResult("test", ABSTAIN, score, (), {})

    def test_configuration_rejects_invalid_values(self):
        for changes in ({"atr_period": 0}, {"macd_fast": 50}, {"min_efficiency": 2.}, {"max_bar_atr": float("nan")},
                        {"min_payout": D("NaN")}, {"max_drawdown_fraction": D(0)}, {"max_loss_streak": True}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(AgentConfig(), **changes).validate()

    def test_ml_predicts_both_directions_and_abstains_at_equal_distance(self):
        model = LocalModel((0,)*5, (1,)*5, (1, .2, .3, 2, .6), (-1, -.2, -.3, -2, .6), {"fit_end_exclusive": 40})
        self.assertEqual(model.evaluate(self.f).vote, 'UP')
        down = dict(self.f, ema_fast=99., rsi=40., macd_histogram=-.3, close=98., open=100.)
        self.assertEqual(model.evaluate(down).vote, 'DOWN')
        middle = dict(self.f, ema_fast=100., rsi=50., macd_histogram=0., close=100., open=100.)
        self.assertEqual(model.evaluate(middle).vote, ABSTAIN)

    def test_future_reviewers_are_disabled_interfaces_for_both_providers(self):
        for provider in ("gpt-6", "claude"):
            reviewer = FutureReviewer(ReviewerConfig(provider, "user-configured-model"))
            result = reviewer.review({"secret": "never transmitted"})
            self.assertEqual(result.vote, ABSTAIN)
            self.assertFalse(result.evidence["network_enabled"])
            with self.assertRaises(ValueError):
                FutureReviewer(ReviewerConfig(provider, "", True))


class Research(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"synthetic.csv"
            generate(path, 900, 42)
            cls.data, sha = load_csv(path, 60)
        cls.meta = {"kind": "synthetic", "source": "Gaussian/sine seed42; NOT MARKET DATA", "sha256": sha}
        cls.cfg, cls.ac, cls.wc = Config(), AgentConfig(), WalkConfig(120, 150, 5, .2)
        cls.features = build_features(cls.data)
        cls.report = walk_forward(cls.data, cls.cfg, cls.ac, cls.wc, cls.meta)

    def test_features_are_prefix_invariant_and_unchanged_by_future(self):
        prefix = self.data[:200]
        self.assertEqual(build_features(prefix), self.features[:200])
        future = [replace(c, open=c.open*2, high=c.high*2, low=c.low*2, close=c.close*2) for c in self.data[200:]]
        self.assertEqual(build_features(prefix+future)[:200], self.features[:200])

    def test_ml_labels_scaler_and_predictions_are_chronological(self):
        cfg = replace(self.cfg, expiry_bars=3)
        model = train_local(self.data[:300], self.features[:300], cfg, 300)
        self.assertIsNotNone(model)
        self.assertLess(model.training["last_label_exit_index"], 300)
        self.assertEqual(model.training["last_signal_index"]+3, model.training["last_label_exit_index"])
        self.assertEqual(model.evaluate(self.features[299]).reasons, ("not_out_of_sample",))
        examples = [self.features[i] for i in range(33, 297) if self.data[i+3].close != self.data[i+1].open]
        expected_mean = sum((f["ema_fast"]-f["ema_slow"])/f["atr"] for f in examples)/len(examples)
        self.assertAlmostEqual(model.means[0], expected_mean)
        # Future values cannot alter fitted transform, centroid, or model ID.
        changed = self.data[:300]+[replace(c, close=c.close*10) for c in self.data[300:]]
        other = train_local(changed, build_features(changed), cfg, 300)
        self.assertEqual(model.snapshot(), other.snapshot())

    def test_ml_missing_classes_abstains(self):
        flat = candles([100]*200)
        self.assertIsNone(train_local(flat, build_features(flat), Config(), 200))

    def test_ml_enabled_has_model_snapshots_and_respects_embargo(self):
        report = walk_forward(self.data, self.cfg, self.ac, replace(self.wc, ml_enabled=True), self.meta)
        for fold in report["walk_forward"]+[report["final_holdout"]]:
            self.assertEqual(fold["ml_status"], "trained")
            self.assertEqual(fold["first_test_signal"]-fold["fit_end_exclusive"], self.wc.gap_bars)
            self.assertLess(fold["model"]["training"]["last_label_exit_index"], fold["fit_end_exclusive"])
        self.assertTrue(all(any(a["agent"] == "ml" for a in log["agents"]) for log in report["signal_logs"]))

    def test_later_fold_and_final_holdout_cannot_change_earlier_audits(self):
        boundary = self.report["walk_forward"][0]["test_end_exclusive"]
        changed = self.data[:boundary]+[replace(c, open=c.open*D('1.1'), high=c.high*D('1.1'), low=c.low*D('1.1'), close=c.close*D('1.1')) for c in self.data[boundary:]]
        for ml in (False, True):
            wc = replace(self.wc, ml_enabled=ml)
            original = walk_forward(self.data, self.cfg, self.ac, wc, self.meta)
            altered = walk_forward(changed, self.cfg, self.ac, wc, self.meta)
            self.assertEqual(original["walk_forward"][0], altered["walk_forward"][0])
            self.assertEqual([l for l in original["signal_logs"] if l["fold"] == "walk-1"], [l for l in altered["signal_logs"] if l["fold"] == "walk-1"])

    def test_holdout_prices_cannot_change_any_walkforward_result_or_holdout_model(self):
        wc = replace(self.wc, ml_enabled=True)
        original = walk_forward(self.data, self.cfg, self.ac, wc, self.meta)
        boundary = original["holdout_start"]
        changed = self.data[:boundary]+[replace(c, open=c.open*2, high=c.high*2, low=c.low*2, close=c.close*2) for c in self.data[boundary:]]
        altered = walk_forward(changed, self.cfg, self.ac, wc, self.meta)
        self.assertEqual(original["walk_forward"], altered["walk_forward"])
        self.assertEqual(original["final_holdout"]["model"], altered["final_holdout"]["model"])

    def test_multi_bar_expiry_and_nonzero_costs_use_same_contract(self):
        cfg = replace(self.cfg, expiry_bars=4, fee=D('.03'), adverse_bps=D('.05'))
        report = walk_forward(self.data, cfg, self.ac, self.wc, self.meta)
        for f in report["walk_forward"]+[report["final_holdout"]]:
            for version in ('v02', 'v03'):
                last = -1
                for t in f[version]['ledger']:
                    self.assertEqual(t['exit_index'], t['signal_index']+4)
                    self.assertGreater(t['entry_index'], last)
                    self.assertLess(t['exit_index'], f['test_end_exclusive'])
                    expected = D('.77') if t['outcome']=='WIN' else (D('-1.03') if t['outcome']=='LOSS' else D('-.03'))
                    self.assertEqual(D(t['pnl_units']), expected)
                    last = t['exit_index']

    def test_final_holdout_never_enters_walkforward_training(self):
        report = self.report
        for f in report["walk_forward"]:
            self.assertLessEqual(f["test_end_exclusive"], report["holdout_start"])
            self.assertLess(f["fit_end_exclusive"], f["test_start"])
        self.assertLess(report["final_holdout"]["fit_end_exclusive"], report["holdout_start"])

    def test_baseline_is_exact_preserved_v02_policy_on_same_windows(self):
        old = signals(self.data, self.cfg)
        for fold in self.report["walk_forward"]+[self.report["final_holdout"]]:
            expected = simulate(self.data, old, self.cfg, fold["test_start"], fold["test_end_exclusive"])
            for key, value in expected.items():
                actual = fold["v02"][key]
                if key == 'ledger':
                    actual = [{k:v for k,v in t.items() if k!='signal_id'} for t in actual]
                self.assertEqual(actual, value)

    def test_ledgers_audits_economics_and_boundaries_reconcile(self):
        logs = {l["signal_id"]: l for l in self.report["signal_logs"]}
        self.assertEqual(len(logs), len(self.report["signal_logs"]))
        self.assertGreater(sum(f["v03"]["trades"] for f in self.report["walk_forward"]), 0)
        for fold in self.report["walk_forward"]+[self.report["final_holdout"]]:
            for version in ("v02", "v03"):
                r = fold[version]
                self.assertEqual(sum((D(t["pnl_units"]) for t in r["ledger"]), D(0)), D(r["net_units"]))
                balance = self.cfg.initial_balance
                last_exit = -1
                for t in r["ledger"]:
                    self.assertEqual(t["entry_index"], t["signal_index"]+1)
                    self.assertGreater(t["entry_index"], last_exit)
                    self.assertGreaterEqual(t["entry_index"], fold["test_start"])
                    self.assertLess(t["exit_index"], fold["test_end_exclusive"])
                    balance += D(t["pnl_units"])
                    self.assertEqual(balance, D(t["balance_units"]))
                    last_exit = t["exit_index"]
                    if version == "v03":
                        self.assertEqual(logs[t["signal_id"]]["simulation_status"], "SIMULATED")
                        self.assertEqual(logs[t["signal_id"]]["agents"][-1]["vote"], t["direction"])
                        self.assertEqual(logs[t["signal_id"]]["data_sha256"], self.meta["sha256"])

    def test_risk_state_never_reads_unsettled_outcomes_and_cooldown_is_enforced(self):
        data = candles(range(120, 100, -1))
        features = [dict(index=i, close=float(c.close), high=float(c.high), low=float(c.low), atr=1.) for i, c in enumerate(data)]
        cfg = replace(Config(), expiry_bars=3)
        ac = replace(AgentConfig(), max_loss_streak=1, cooldown_bars=2)
        seen = {}
        def forced(f, cfg, ac, state, model, ml_enabled):
            seen[f["index"]] = str(state.balance)
            risk = RiskGateAgent(ac).evaluate(f, cfg, state)
            direction = AgentResult("forced_test", "UP", 1., ("fixture",), {})
            allow = replace(risk, agent="regime", vote="ALLOW")
            return [risk, DecisionAgent().evaluate(direction, direction, allow, risk)]
        provenance = {"run_id": "test", "data_sha256": "test", "config_sha256": "test", "code_sha256": "test"}
        with patch("sniper.walkforward.local_agents", side_effect=forced):
            result, logs = simulate_agents(data, features, cfg, ac, 1, len(data), provenance, "test")
        self.assertEqual([seen[i] for i in (0, 1, 2)], ["100"]*3)
        self.assertEqual(seen[3], "99")
        self.assertEqual(result["ledger"][0]["exit_index"], 3)
        self.assertGreaterEqual(result["ledger"][1]["signal_index"], 6)
        self.assertTrue(any("loss_streak_cooldown" in l["agents"][0]["reasons"] for l in logs))

    def test_expectancy_break_even_refunds_and_fees(self):
        cfg = replace(Config(), fee=D(".1"))
        result = expectancy({"trades": 4, "wins": 2, "losses": 1, "ties": 1, "net_units": ".2"}, cfg)
        self.assertEqual(D(result["observed_expectancy_units_per_trade"]), D(".05"))
        self.assertEqual(D(result["breakeven_win_rate_no_refunds"]), D("1.1")/D("1.8"))
        self.assertEqual(D(result["breakeven_decisive_win_rate_at_observed_refunds"]), D("3.4")/D("5.4"))
        empty = expectancy({"trades": 0, "wins": 0, "losses": 0, "ties": 0, "net_units": "0"}, cfg)
        self.assertIsNone(empty["observed_expectancy_units_per_trade"])
        pooled = aggregate([result, empty], cfg)
        self.assertEqual(pooled["trades"], 4)
        self.assertEqual(pooled["net_units"], "0.2")

    def test_flat_data_honestly_reports_zero_trades(self):
        report = walk_forward(candles([100]*400), self.cfg, self.ac, self.wc, self.meta)
        self.assertEqual(report["final_holdout"]["v03"]["trades"], 0)
        self.assertIsNone(report["final_holdout"]["v03"]["win_rate_excluding_refunds"])
        self.assertIn("N/A", html_report(report))

    def test_input_metadata_and_walk_config_fail_closed(self):
        with self.assertRaises(ValueError):
            walk_forward(self.data, data={"kind": "real"})
        for changes in ({"gap_bars": -1}, {"min_train": 20}, {"test_bars": 0}, {"holdout_fraction": float("nan")}, {"ml_enabled": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                walk_forward(self.data, self.cfg, self.ac, replace(self.wc, **changes), self.meta)

    def test_repeat_runs_are_deterministic(self):
        self.assertEqual(self.report, walk_forward(self.data, self.cfg, self.ac, self.wc, self.meta))

    def test_report_serialization_and_escaping_no_overwrite(self):
        report = dict(self.report, data=dict(self.meta, source="<script>unsafe</script>"))
        with tempfile.TemporaryDirectory() as root:
            out = Path(root)/"report"
            write_report(report, out)
            with self.assertRaises(FileExistsError):
                write_report(report, out)
            parsed = json.loads((out/"report.json").read_text())
            audit = [json.loads(line) for line in (out/"signals.jsonl").read_text().splitlines()]
            self.assertEqual(parsed["audit"]["records"], len(audit))
            with (out/"trades.csv").open(newline="") as stream:
                trades = list(csv.DictReader(stream))
            self.assertEqual(len(trades), sum(f[v]["trades"] for f in report["walk_forward"]+[report["final_holdout"]] for v in ("v02", "v03")))
            html = (out/"report.html").read_text(encoding="utf-8")
            self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", html)
            self.assertNotIn("<script>", html)

    def test_cli_end_to_end_both_modes_without_network(self):
        with tempfile.TemporaryDirectory() as root, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            root = Path(root)
            sample = root/"bars.csv"
            generate(sample, 500, 7)
            with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")), patch("socket.create_connection", side_effect=AssertionError("network forbidden")):
                for ml in (False, True):
                    out = root/str(ml)
                    args = ["research", "--csv", str(sample), "--kind", "synthetic", "--source", "synthetic seed7", "--out", str(out), "--min-train", "120"]+(["--ml"] if ml else [])
                    self.assertEqual(main(args), 0)
                    self.assertEqual(main(args), 2)
                    self.assertTrue((out/"signals.jsonl").is_file())
                self.assertEqual(main(["research", "--csv", "https://example.com/bars.csv", "--kind", "user-csv-unverified", "--source", "test", "--out", str(root/"bad")]), 2)

    def test_agent_config_override_and_unknown_key(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"config.json"
            path.write_text('{"min_payout":"0.75","max_loss_streak":2}')
            self.assertEqual(load_agent_config(path).min_payout, D(".75"))
            path.write_text('{"network_enabled": true}')
            with self.assertRaises(ValueError):
                load_agent_config(path)


if __name__ == "__main__":
    unittest.main()
