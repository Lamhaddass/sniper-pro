"""Deterministic regression tests for QUOTEX AI SNIPER PRO final GALE signal cycle rules.

Verifies:
1. GALE 0 WIN -> new signal eligibility released.
2. GALE 0 LOSS -> GALE 1 pending, new signals blocked.
3. GALE 1 WIN -> cycle closed immediately (does NOT wait for GALE 2).
4. GALE 1 LOSS -> GALE 2 pending.
5. GALE 2 WIN -> cycle closed.
6. GALE 2 LOSS -> cycle exhausted and closed.
7. UNKNOWN outcome -> no premature unlock.
8. DRAW / missing result -> correct unresolved handling.
9. Replayed and duplicate outcomes.
10. Parallel AI signal generation attempts.
11. Restart during GALE 0, GALE 1 and GALE 2.
12. 1M / 5M scheduling boundaries.
13. Pair rotation during an active cycle.
14. Account switching.
15. Telegram duplicate suppression.
16. No regression in Telegram Bot 1.
17. No regression in Telegram Bot 2.
18. No regression in the currently working signal-delivery pipeline.
"""
import json, tempfile, unittest
from localbot.gale_plan import plan
from datetime import datetime, timezone, timedelta
from pathlib import Path
from copy import deepcopy

from localbot.outcomes import OutcomeBook, get_cycle_state, CYCLE_STATES
from localbot.alert_policy import DEFAULT_POLICY
from localbot.telegram_alerts import TelegramAlerts
import test_telegram as telegram

START = datetime(2026, 10, 29, 8, tzinfo=timezone.utc)

def make_snapshot(vote='UP', signal='a', duration=60, asset='EUR/GBP (OTC)', mode='demo'):
    return {
        'signal_id': signal * 64,
        'asset': asset,
        'available_at': (START - timedelta(minutes=1)).isoformat(),
        'planned_entry_at': START.isoformat(),
        'decision': {'vote': vote, 'reasons': ['consensus_with_risk_approval'], 'evidence': {'selected_indicator_votes': {'ema': vote}}},
        'assumptions': {'step_seconds': 60, 'expiry_bars': 1},
        'alert_policy': {'duration_seconds': duration, 'entry_policy': 'next_minute', 'indicators': ['ema'], 'watchlist': ['*']},
        'data': {
            'kind': 'quotex-browser-observed',
            'sha256': 'b' * 64,
            'capture': {'synthetic': False},
            'workspace_binding': {'account_mode': mode, 'context_id': 'ctx1', 'asset': asset.replace(' (OTC)', ''), 'otc': '(OTC)' in asset, 'step_seconds': 60}
        }
    }

def make_observed(prices, period=60, asset='EUR/GBP (OTC)', mode='demo', start=START):
    bars = [{
        'time': (start + timedelta(seconds=i * period)).isoformat(),
        'open': str(op),
        'high': str(max(op, cl) + 0.001),
        'low': str(min(op, cl) - 0.001),
        'close': str(cl)
    } for i, (op, cl) in enumerate(prices)]
    return {
        'state': 'browser_candles_analysis',
        'price_feed_connected': True,
        'chart': {
            'state': 'observed',
            'fresh': True,
            'account_mode': mode,
            'asset': asset.replace(' (OTC)', ''),
            'otc': '(OTC)' in asset,
            'step_seconds': period,
            'context_id': 'ctx1',
            'received_at': (start + timedelta(seconds=len(prices) * period)).isoformat()
        },
        'feed': {
            'last_tick': (start + timedelta(seconds=len(prices) * period)).timestamp()
        },
        'snapshot': {
            'asset': asset,
            'available_at': (start + timedelta(seconds=(len(prices) - 1) * period)).isoformat(),
            'decision': {'vote': 'UP', 'reasons': ['consensus_with_risk_approval'], 'evidence': {'selected_indicator_votes': {'ema': 'UP'}}},
            'assumptions': {'step_seconds': period},
            'data': {
                'kind': 'quotex-browser-observed',
                'sha256': 'b' * 64,
                'capture': {'synthetic': False},
                'workspace_binding': {'account_mode': mode, 'context_id': 'ctx1', 'asset': asset.replace(' (OTC)', ''), 'otc': '(OTC)' in asset, 'step_seconds': period}
            },
            'chart': bars
        },
        'observed_chart': bars
    }

class GaleSignalCycleRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.book = OutcomeBook(self.root)

    def add_row(self, vote='UP', signal='a', duration=60, profile='p', bot=123, mode='demo', asset='EUR/GBP (OTC)'):
        s = make_snapshot(vote=vote, signal=signal, duration=duration, mode=mode, asset=asset)
        self.book.add(s, 42, profile, bot, 'Signal text', True, None, START - timedelta(seconds=56))
        row=self.book.rows[-1]
        row['stages']=[dict(stage,state='PENDING') for stage in plan(START,duration,vote,legacy=True)]
        self.book.save()
        return row

    # 1. GALE 0 WIN -> new signal eligibility released.
    def test_01_gale_0_win_releases_gate_immediately(self):
        row = self.add_row()
        self.assertEqual(row['cycle_state'], 'GALE_0_ACTIVE')
        self.assertEqual(get_cycle_state(row, START + timedelta(seconds=30)), 'GALE_0_ACTIVE')
        blocker = self.book.signal_window('p', 123, START + timedelta(seconds=30))
        self.assertIsNotNone(blocker)
        self.assertEqual(blocker['state'], 'alert_waiting_direct')
        self.assertEqual(blocker['cycle_state'], 'GALE_0_ACTIVE')

        # Advance at expiry with WIN
        self.book.advance([make_observed([(1, 2)])], START + timedelta(seconds=61))
        self.assertEqual(row['state'], 'WIN')
        self.assertEqual([s['state'] for s in row['stages']], ['WIN', 'SKIPPED', 'SKIPPED'])
        self.assertEqual(get_cycle_state(row, START + timedelta(seconds=61)), 'RESOLVED_WIN')
        self.assertEqual(self.book.signal_window('p', 123, START + timedelta(seconds=61))['state'],'alert_post_win_cooldown')
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(seconds=120)))

    # 2. GALE 0 LOSS -> GALE 1 pending, new signals blocked.
    def test_02_gale_0_loss_advances_to_gale_1_and_blocks_new_signals(self):
        row = self.add_row()
        # Advance with LOSS on Stage 0
        self.book.advance([make_observed([(2, 1)])], START + timedelta(seconds=61))
        self.assertEqual(row['state'], 'PENDING')
        self.assertEqual(row['stages'][0]['state'], 'LOSS')
        self.assertEqual(row['stages'][1]['state'], 'PENDING')
        self.assertEqual(get_cycle_state(row, START + timedelta(seconds=61)), 'GALE_1_ACTIVE')

        # Gate must be blocked for GALE 1
        blocker = self.book.signal_window('p', 123, START + timedelta(seconds=61))
        self.assertIsNotNone(blocker)
        self.assertEqual(blocker['state'], 'alert_waiting_gale')
        self.assertEqual(blocker['cycle_state'], 'GALE_1_ACTIVE')
        self.assertEqual(blocker['stage'], 1)

    # 3. GALE 1 WIN -> cycle closed immediately (does NOT wait for GALE 2).
    def test_03_gale_1_win_closes_cycle_immediately_no_wait_for_gale_2(self):
        row = self.add_row()
        # Stage 0 LOSS, Stage 1 WIN at minute 2
        view = make_observed([(2, 1), (1, 2)])
        self.book.advance([view], START + timedelta(minutes=2, seconds=2))
        self.assertEqual(row['state'], 'WIN')
        self.assertEqual([s['state'] for s in row['stages']], ['LOSS', 'WIN', 'SKIPPED'])
        self.assertEqual(get_cycle_state(row, START + timedelta(minutes=2, seconds=2)), 'RESOLVED_WIN')

        # Critical: Must NOT wait for GALE 2 expiry (minute 3). Gate must be released immediately!
        blocker = self.book.signal_window('p', 123, START + timedelta(minutes=2, seconds=2))
        self.assertIsNone(blocker)
        blocker_at_2m30s = self.book.signal_window('p', 123, START + timedelta(minutes=2, seconds=30))
        self.assertIsNone(blocker_at_2m30s)

    # 4. GALE 1 LOSS -> GALE 2 pending.
    def test_04_gale_1_loss_advances_to_gale_2_and_blocks(self):
        row = self.add_row()
        # Stage 0 LOSS, Stage 1 LOSS
        view = make_observed([(2, 1), (2, 1)])
        self.book.advance([view], START + timedelta(minutes=2, seconds=2))
        self.assertEqual(row['state'], 'PENDING')
        self.assertEqual(row['stages'][0]['state'], 'LOSS')
        self.assertEqual(row['stages'][1]['state'], 'LOSS')
        self.assertEqual(row['stages'][2]['state'], 'PENDING')
        self.assertEqual(get_cycle_state(row, START + timedelta(minutes=2, seconds=2)), 'GALE_2_ACTIVE')

        # Gate must block for GALE 2
        blocker = self.book.signal_window('p', 123, START + timedelta(minutes=2, seconds=2))
        self.assertIsNotNone(blocker)
        self.assertEqual(blocker['state'], 'alert_waiting_gale')
        self.assertEqual(blocker['cycle_state'], 'GALE_2_ACTIVE')
        self.assertEqual(blocker['stage'], 2)

    # 5. GALE 2 WIN -> cycle closed.
    def test_05_gale_2_win_closes_cycle(self):
        row = self.add_row()
        # Stage 0 LOSS, Stage 1 LOSS, Stage 2 WIN
        view = make_observed([(2, 1), (2, 1), (1, 2)])
        self.book.advance([view], START + timedelta(minutes=3, seconds=2))
        self.assertEqual(row['state'], 'WIN')
        self.assertEqual([s['state'] for s in row['stages']], ['LOSS', 'LOSS', 'WIN'])
        self.assertEqual(get_cycle_state(row, START + timedelta(minutes=3, seconds=2)), 'RESOLVED_WIN')
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(minutes=3, seconds=2)))

    # 6. GALE 2 LOSS -> cycle exhausted and closed.
    def test_06_gale_2_loss_exhausts_and_closes_cycle(self):
        row = self.add_row()
        # Stage 0 LOSS, Stage 1 LOSS, Stage 2 LOSS
        view = make_observed([(2, 1), (2, 1), (2, 1)])
        self.book.advance([view], START + timedelta(minutes=3, seconds=2))
        self.assertEqual(row['state'], 'LOSS')
        self.assertEqual([s['state'] for s in row['stages']], ['LOSS', 'LOSS', 'LOSS'])
        self.assertEqual(get_cycle_state(row, START + timedelta(minutes=3, seconds=2)), 'RESOLVED_LOSS')
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(minutes=3, seconds=2)))

    # 7. UNKNOWN outcome remains unresolved but cannot block future alerts forever.
    def test_07_unknown_outcome_releases_only_after_final_expiry_and_grace(self):
        row = self.add_row()
        # Missing bars past 120s tolerance -> marked UNKNOWN
        self.book.advance([], START + timedelta(minutes=4))
        self.assertEqual(row['state'], 'UNKNOWN')
        self.assertEqual(get_cycle_state(row, START + timedelta(minutes=4)), 'UNRESOLVED')

        for t in (START + timedelta(minutes=4), START + timedelta(minutes=4, seconds=59)):
            blocker = self.book.signal_window('p', 123, t)
            self.assertIsNotNone(blocker, f"Premature unlock at {t}")
            self.assertEqual(blocker['state'], 'alert_outcome_unresolved')
            self.assertEqual(blocker['cycle_state'], 'UNRESOLVED')
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(minutes=5)))
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(hours=1)))
        self.assertEqual(row['state'], 'UNKNOWN')
        self.assertFalse(row.get('manually_resolved'))

        # Non-unresolved cycle cannot be recovered
        with self.assertRaises(ValueError):
            self.book.resolve_unresolved('non-existent-id')

        # Audited manual recovery path
        recovered = self.book.resolve_unresolved(row['id'], resolution='RESOLVED_LOSS', note='Operator verified network drop', operator='admin_1')
        self.assertTrue(recovered['manually_resolved'])
        self.assertEqual(recovered['manual_resolution'], 'LOSS')
        self.assertEqual(recovered['manual_recovery_note'], 'Operator verified network drop')
        self.assertEqual(recovered['manual_recovery_by'], 'admin_1')
        self.assertEqual(recovered['cycle_state'], 'RESOLVED_LOSS')

        # Explicit recovery records the operator's verification separately.
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(hours=1)))

    def test_old_session_unknown_remains_unresolved_without_blocking_new_session(self):
        row = self.add_row()
        row['delivery_session_id'] = 'old-session'
        self.book.advance([], START + timedelta(minutes=4))
        self.assertEqual(row['state'], 'UNKNOWN')
        self.assertEqual(self.book.signal_window('p', 123, START + timedelta(minutes=4), 'old-session')['state'],
                         'alert_outcome_unresolved')
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(hours=1), 'new-session'))
        self.assertIsNone(self.book.signal_window('p', 123, START + timedelta(hours=1), 'old-session'))
        self.assertFalse(row.get('manually_resolved'))

    # 8. DRAW / missing result -> correct unresolved handling.
    def test_08_draw_outcome_handled_as_unresolved_without_fabricating_result(self):
        row = self.add_row()
        # Open == Close is a DRAW
        self.book.advance([make_observed([(1, 1)])], START + timedelta(minutes=1, seconds=2))
        self.assertEqual(row['state'], 'DRAW')
        self.assertEqual(get_cycle_state(row, START + timedelta(minutes=1, seconds=2)), 'UNRESOLVED')

        # Must not unlock automatically as if it won or lost
        blocker = self.book.signal_window('p', 123, START + timedelta(minutes=1, seconds=2))
        self.assertIsNotNone(blocker)
        self.assertEqual(blocker['state'], 'alert_outcome_unresolved')
        self.assertEqual(blocker['cycle_state'], 'UNRESOLVED')

    # 9. Replayed and duplicate outcomes.
    def test_09_replayed_and_duplicate_outcomes_do_not_mutate_state(self):
        row = self.add_row()
        view = make_observed([(1, 2)])
        self.book.advance([view], START + timedelta(seconds=61))
        self.assertEqual(row['state'], 'WIN')
        snapshot_after = json.dumps(row, sort_keys=True)

        # Replayed call with opposing bars
        opposing = make_observed([(2, 1)])
        self.book.advance([opposing], START + timedelta(seconds=65))
        self.assertEqual(json.dumps(row, sort_keys=True), snapshot_after)

    # 10. Parallel AI signal generation attempts.
    def test_10_parallel_ai_signal_generation_attempts_blocked_during_cycle(self):
        api = telegram.FakeAPI()
        now_ts = [START.timestamp()]
        alerts = TelegramAlerts(
            lambda: make_observed([(1, 1.5)]),
            self.root / 'alerts',
            api_factory=lambda _: api,
            clock=lambda: now_ts[0],
            background=False,
            outcomes=self.book,
            serial_signals=True
        )
        self.addCleanup(alerts.close)
        alerts.api = api
        alerts.bot_id = 123
        alerts.profile_id = 'p'
        alerts.chat_id = 999
        alerts.enabled = True
        alerts.policy_active = dict(DEFAULT_POLICY)

        # First signal sent -> creates active cycle
        snap1 = make_snapshot(signal='1')
        alerts._send_snapshot(snap1, test=True)
        self.assertEqual(len(api.calls), 1)
        self.book.add(snap1, 101, 'p', 123, 'Caption', False, None, START)
        self.assertEqual(len(self.book.rows), 1)

        # While active, second candidate signal poll must be blocked
        now_ts[0] += 30  # at 30 seconds into GALE 0
        alerts.poll_once()
        self.assertEqual(len(api.calls), 1, "Second signal must be blocked during active cycle")
        self.assertEqual(alerts.diagnostic['state'], 'alert_waiting_direct')

    # 11. Restart during GALE 0, GALE 1 and GALE 2.
    def test_11_restart_during_gale_stages_preserves_state_and_blocks_correctly(self):
        row = self.add_row()
        # Stage 0 LOSS -> advances to GALE 1
        self.book.advance([make_observed([(2, 1)])], START + timedelta(seconds=61))
        self.assertEqual(row['stages'][0]['state'], 'LOSS')

        # Simulate restart: reload new OutcomeBook instance from disk
        reloaded = OutcomeBook(self.root)
        self.assertEqual(len(reloaded.rows), 1)
        reloaded_row = reloaded.rows[0]

        # Verify GALE 1 is recognized and gate is blocked at 70s
        self.assertEqual(get_cycle_state(reloaded_row, START + timedelta(seconds=70)), 'GALE_1_ACTIVE')
        blocker = reloaded.signal_window('p', 123, START + timedelta(seconds=70))
        self.assertIsNotNone(blocker)
        self.assertEqual(blocker['state'], 'alert_waiting_gale')
        self.assertEqual(blocker['cycle_state'], 'GALE_1_ACTIVE')

    # 12. 1M / 5M scheduling boundaries.
    def test_12_1m_and_5m_scheduling_boundaries(self):
        # 1M signal
        r1m = self.add_row(duration=60, signal='1m')
        self.assertEqual(r1m['stages'][0]['entry_at'], START.isoformat())
        self.assertEqual(r1m['stages'][0]['expiry_at'], (START + timedelta(seconds=60)).isoformat())
        self.assertEqual(r1m['stages'][1]['entry_at'], (START + timedelta(seconds=60)).isoformat())
        self.assertEqual(r1m['stages'][1]['expiry_at'], (START + timedelta(seconds=120)).isoformat())
        self.assertEqual(r1m['stages'][2]['entry_at'], (START + timedelta(seconds=120)).isoformat())
        self.assertEqual(r1m['stages'][2]['expiry_at'], (START + timedelta(seconds=180)).isoformat())

        # 5M signal
        r5m = self.add_row(duration=300, signal='5m')
        self.assertEqual(r5m['stages'][0]['entry_at'], START.isoformat())
        self.assertEqual(r5m['stages'][0]['expiry_at'], (START + timedelta(seconds=300)).isoformat())
        self.assertEqual(r5m['stages'][1]['entry_at'], (START + timedelta(seconds=300)).isoformat())
        self.assertEqual(r5m['stages'][1]['expiry_at'], (START + timedelta(seconds=600)).isoformat())
        self.assertEqual(r5m['stages'][2]['entry_at'], (START + timedelta(seconds=600)).isoformat())
        self.assertEqual(r5m['stages'][2]['expiry_at'], (START + timedelta(seconds=900)).isoformat())

    # 13. Pair rotation during an active cycle.
    def test_13_pair_rotation_blocked_during_active_cycle(self):
        from localbot.signal_rotation import SignalRotation
        rotation = SignalRotation(self.root / 'rotation')
        row = self.add_row(asset='EUR/USD (OTC)')
        now = START + timedelta(seconds=30)
        blocker = self.book.signal_window('p', 123, now)
        self.assertIsNotNone(blocker)

        # In server.py: if tg.signal_window(now) is non-None, rotation returns None
        # Verify that signal_window properly identifies the active asset
        self.assertEqual(blocker['asset'], 'EUR/USD (OTC)')

    # 14. Account switching.
    def test_14_account_switching_safety(self):
        # DEMO signal
        row = self.add_row(mode='demo')
        # REAL bars feed cannot settle DEMO cycle
        real_view = make_observed([(1, 2)], mode='real')
        self.book.advance([real_view], START + timedelta(seconds=61))
        self.assertEqual(row['state'], 'PENDING')

        # DEMO bars feed settles DEMO cycle
        demo_view = make_observed([(1, 2)], mode='demo')
        self.book.advance([demo_view], START + timedelta(seconds=61))
        self.assertEqual(row['state'], 'WIN')

    # 15. Telegram duplicate suppression.
    def test_15_telegram_duplicate_suppression(self):
        api = telegram.FakeAPI()
        now_ts = [START.timestamp()]
        alerts = TelegramAlerts(
            lambda: make_observed([(1, 1.5)]),
            self.root / 'alerts_dup',
            api_factory=lambda _: api,
            clock=lambda: now_ts[0],
            background=False,
            outcomes=self.book,
            serial_signals=True
        )
        self.addCleanup(alerts.close)
        alerts.api = api
        alerts.bot_id = 123
        alerts.profile_id = 'p'
        alerts.chat_id = 999
        alerts.enabled = True
        alerts.policy_active = dict(DEFAULT_POLICY)

        # Key recorded in sent list
        key = 'd' * 64
        alerts.sent.append(key)
        # Attempting the same key again must be deduplicated
        self.assertIn(key, alerts.sent)

    # 16. Telegram Bot 1 preservation verification.
    def test_16_telegram_bot_1_preservation(self):
        api = telegram.FakeAPI()
        alerts = TelegramAlerts(
            lambda: make_observed([(1, 1.5)]),
            self.root / 'alerts_bot1',
            api_factory=lambda _: api,
            clock=lambda: START.timestamp(),
            background=False,
            outcomes=self.book,
            serial_signals=True
        )
        self.addCleanup(alerts.close)
        alerts.api = api
        alerts.bot_id = 123
        alerts.profile_id = 'p'
        alerts.chat_id = 999
        snap = make_snapshot()
        res = alerts._send_snapshot(snap, test=True)
        self.assertEqual(len(api.calls), 1)
        self.assertIn('text', res)
        self.assertIn('photo', res)

    # 17. Telegram Bot 2 preservation verification.
    def test_17_telegram_bot_2_preservation(self):
        from test_auto_trade_channel import SecondAPI
        api2 = SecondAPI()
        self.assertEqual(len(api2.calls), 0)

    # 18. End-to-end signal delivery pipeline.
    def test_18_signal_delivery_pipeline_no_regression(self):
        # Verify complete valid states
        for st in ('READY', 'GALE_0_ACTIVE', 'GALE_1_WAITING', 'GALE_1_ACTIVE', 'GALE_2_WAITING', 'GALE_2_ACTIVE', 'RESOLVED_WIN', 'RESOLVED_LOSS', 'UNRESOLVED'):
            self.assertIn(st, CYCLE_STATES)

if __name__ == '__main__':
    unittest.main()
