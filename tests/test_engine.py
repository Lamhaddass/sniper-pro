import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import io
import json
from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
import socket
import tempfile
import unittest
from unittest.mock import patch

from sniper.engine import Candle, Config, backtest, ema, load_csv, rsi, settle, signals, simulate
from sniper.__main__ import generate, html_report, main


def candles(values):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    result = []
    for i, v in enumerate(values):
        op = D(str(values[max(0, i - 1)]))
        close = D(str(v))
        result.append(Candle(start + timedelta(minutes=i), op, max(op, close), min(op, close), close))
    return result


class Indicators(unittest.TestCase):
    def test_ema_known_seed_and_recursion(self):
        self.assertEqual(ema([1, 2, 3, 4], 3), [None, None, 2.0, 3.0])

    def test_rsi_known_extremes_and_flat(self):
        self.assertEqual(rsi([1, 2, 3, 4], 3), [None, None, None, 100.0])
        self.assertEqual(rsi([4, 3, 2, 1], 3)[-1], 0)
        self.assertEqual(rsi([1, 1, 1, 1], 3)[-1], 50)

    def test_wilder_rsi_hand_calculation(self):
        # First 3 changes +1,-1,+2 => average gain 1, loss 1/3 => RSI 75.
        # Next change -1 => avg gain 2/3, avg loss 5/9 => RSI 54.54545.
        values = rsi([1, 2, 1, 3, 2], 3)
        self.assertAlmostEqual(values[3], 75)
        self.assertAlmostEqual(values[4], 54.545454545)

    def test_prefix_signals_unchanged_by_future(self):
        data = candles([100 + (i % 7) + i / 100 for i in range(150)])
        self.assertEqual(signals(data[:80], Config()), signals(data, Config())[:80])
        changed = data[:80] + candles([999] * 70)
        self.assertEqual(signals(data, Config())[:80], signals(changed, Config())[:80])

    def test_warmup_and_flat_no_trade(self):
        self.assertEqual(set(signals(candles([100] * 100), Config())), {"NO TRADE"})


class Settlement(unittest.TestCase):
    def test_both_directions_and_asymmetric_payout(self):
        cfg = Config()
        self.assertEqual(settle("UP", D(100), D(101), cfg), ("WIN", D("0.80")))
        self.assertEqual(settle("UP", D(100), D(99), cfg), ("LOSS", D(-1)))
        self.assertEqual(settle("DOWN", D(100), D(99), cfg), ("WIN", D("0.80")))
        self.assertEqual(settle("DOWN", D(100), D(101), cfg), ("LOSS", D(-1)))

    def test_ties_and_costs(self):
        cfg = replace(Config(), fee=D("0.1"))
        self.assertEqual(settle("UP", D(100), D(100), cfg), ("TIE", D("-0.1")))
        self.assertEqual(settle("UP", D(100), D(100), replace(cfg, tie="loss")), ("LOSS", D("-1.1")))

    def test_invalid_configuration(self):
        for changes in ({"fast": 21}, {"payout": D("NaN")}, {"fee": D("-1")}, {"stake": D(0)}, {"expiry_bars": 0}, {"split": float("nan")}, {"adverse_bps": D(10000)}, {"tie": "win"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(Config(), **changes).validate()


class Simulator(unittest.TestCase):
    def test_next_open_and_expiry_are_exact(self):
        data = candles([100, 110, 90, 120, 130])
        data[1] = replace(data[1], open=D(105))
        result = simulate(data, ["UP", "NO TRADE", "NO TRADE", "NO TRADE", "NO TRADE"], Config(), 0, 5)
        trade = result["ledger"][0]
        self.assertEqual((trade["signal_index"], trade["entry_index"], trade["exit_index"]), (0, 1, 1))
        self.assertEqual(trade["entry"], "105")
        self.assertEqual(trade["expiry_time"], data[2].timestamp.isoformat())

    def test_no_overlap_and_unresolved_tail_excluded(self):
        result = simulate(candles(range(100, 108)), ["UP"] * 8, replace(Config(), expiry_bars=3), 0, 8)
        self.assertEqual([(t["entry_index"], t["exit_index"]) for t in result["ledger"]], [(1, 3), (4, 6)])
        self.assertEqual(result["skipped"], {"overlap": 4, "incomplete_expiry": 1, "insufficient_balance": 0})

    def test_stop_when_balance_cannot_cover_next_stake(self):
        cfg = replace(Config(), initial_balance=D(2))
        result = simulate(candles(range(110, 100, -1)), ["UP"] * 10, cfg, 0, 10)
        self.assertEqual(result["trades"], 2)
        self.assertEqual(result["ending_balance_units"], "0")
        self.assertEqual(result["max_closed_trade_drawdown_units"], "2")

    def test_adverse_price_adjustment_can_turn_win_into_loss(self):
        data = candles([100, 100.5, 101])
        result = simulate(data, ["UP", "NO TRADE", "NO TRADE"], replace(Config(), adverse_bps=D(100)), 0, 3)
        self.assertEqual(result["losses"], 1)

    def test_holdout_boundaries_and_development_independence(self):
        data = candles([100 + (i % 9) + i / 200 for i in range(160)])
        cfg = replace(Config(), expiry_bars=4)
        report = backtest(data, cfg)
        split = report["split_index"]
        for t in report["development"]["ledger"]:
            self.assertLess(t["exit_index"], split)
        for t in report["holdout"]["ledger"]:
            self.assertGreaterEqual(t["entry_index"], split)
        changed = data[:split] + [replace(c, close=D(1000)) for c in data[split:]]
        self.assertEqual(report["development"], backtest(changed, cfg)["development"])

    def test_zero_trades_and_break_even(self):
        report = backtest(candles([100] * 120), Config())
        self.assertIsNone(report["holdout"]["win_rate_excluding_refunds"])
        self.assertEqual(report["holdout"]["net_units"], "0")
        self.assertAlmostEqual(float(report["breakeven_win_rate_no_refunds"]), 1 / 1.8)

    def test_small_dataset_rejected(self):
        with self.assertRaises(ValueError):
            backtest(candles([100] * 10), Config())


class CsvAndCli(unittest.TestCase):
    def write_csv(self, root, rows):
        path = Path(root) / "bars.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            csv.writer(stream).writerows([["timestamp", "open", "high", "low", "close"], *rows])
        return path

    def test_bad_rows_rejected(self):
        base = ["2024-01-01T00:00:00Z", "1", "2", "0.5", "1"]
        cases = [
            [["2024-01-01T00:00:00", *base[1:]]],
            [[base[0], "NaN", *base[2:]]],
            [[base[0], "1", "0.8", "0.5", "1"]],
            [base, base],
            [base, ["2024-01-01T00:02:00Z", *base[1:]]],
            [base, ["2023-12-31T23:59:00Z", *base[1:]]],
            [[base[0], "-1", *base[2:]]],
            [[base[0], "1e9999", "1e9999", "1", "1"]],
            [[base[0], "1", "2"]],
        ]
        with tempfile.TemporaryDirectory() as root:
            for rows in cases:
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    load_csv(self.write_csv(root, rows), 60)

    def test_sample_reproducible_and_digest_matches(self):
        import hashlib
        with tempfile.TemporaryDirectory() as root:
            a, b = Path(root) / "a.csv", Path(root) / "b.csv"
            generate(a, 200, 42)
            generate(b, 200, 42)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            rows, digest = load_csv(a, 60)
            self.assertEqual(len(rows), 200)
            self.assertEqual(digest, hashlib.sha256(a.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                generate(a)

    def test_full_cli_without_network_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as root, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            sample, out = Path(root) / "sample.csv", Path(root) / "result"
            with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")), patch("socket.create_connection", side_effect=AssertionError("network forbidden")):
                self.assertEqual(main(["sample", "--out", str(sample), "--bars", "200"]), 0)
                args = ["backtest", "--csv", str(sample), "--out", str(out), "--kind", "synthetic", "--source", "<script>test</script>"]
                self.assertEqual(main(args), 0)
                self.assertEqual(main(args), 2)
            report = json.loads((out / "report.json").read_text())
            self.assertEqual(report["mode"], "OFFLINE_DEMO_ONLY")
            self.assertGreater(report["development"]["trades"], 0)
            self.assertGreater(report["holdout"]["trades"], 0)
            html = (out / "report.html").read_text()
            self.assertIn("&lt;script&gt;test&lt;/script&gt;", html)
            self.assertNotIn("<script>", html)
            self.assertTrue((out / "trades.csv").exists())

    def test_no_live_command(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            main(["live"])
        self.assertEqual(exc.exception.code, 2)

    def test_invalid_decimal_flag_is_a_readable_argument_error(self):
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exc:
            main(["backtest", "--csv", "sample.csv", "--out", "out", "--kind", "synthetic", "--source", "test", "--payout", "abc"])
        self.assertEqual(exc.exception.code, 2)
        self.assertIn("expected a decimal number", errors.getvalue())

    def test_network_url_not_accepted_as_dataset(self):
        with tempfile.TemporaryDirectory() as root, redirect_stderr(io.StringIO()):
            self.assertEqual(main(["backtest", "--csv", "https://example.com/data.csv", "--out", str(Path(root) / "out"), "--source", "test", "--kind", "user-csv-unverified"]), 2)


if __name__ == "__main__":
    unittest.main()
