from tempfile import TemporaryDirectory
import unittest

from localbot.signal_rotation import SignalRotation


class SignalRotationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.rotation = SignalRotation(folder.name)
        self.folder = folder.name
        self.fields = {
            'chart': {'context_id': 'chart', 'fresh': True, 'step_seconds': 60},
            'current': 'EUR/USD',
            'inventory': ['EUR/USD', 'GBP/USD', 'USD/JPY'],
            'watchlist': ['*'],
            'diagnostic': {'state': 'alert_abstained', 'abstain_streak': 2},
            'payout': 'payout_allowed',
            'recent_prices': {'USD/JPY'},
        }

    def choose(self, now, **overrides):
        return self.rotation.choose(now=now, **dict(self.fields, **overrides))

    def test_underpaid_chart_immediately_moves_past_rejected_target(self):
        self.rotation.settings(True)
        rejected = dict(payout='payout_below_minimum', diagnostic={'state':'alert_directional'})
        self.assertEqual(self.choose(100, **rejected), 'USD/JPY')
        self.rotation.mark_failed('USD/JPY', 100)
        self.assertEqual(self.choose(101, **rejected), 'GBP/USD')

    def test_unmatched_or_unknown_payout_is_skipped_without_analysis_wait(self):
        for reason in ('payout_unknown','payout_identity_mismatch','payout_stale'):
            self.rotation.settings(True)
            self.assertEqual(self.choose(100,payout=reason,diagnostic={}), 'USD/JPY')

    def test_planned_entry_exposes_the_hold_reason_and_countdown(self):
        self.rotation.settings(True);status=self.rotation.hold('waiting_signal_entry',10**12)
        self.assertEqual(status['state'],'waiting_signal_entry');self.assertGreater(status['remaining_seconds'],0)
        with self.assertRaises(ValueError):self.rotation.hold('unknown')

    def test_waits_for_two_candles_then_prefers_a_recently_observed_candidate(self):
        self.assertIsNone(self.choose(100))
        self.rotation.settings(True)
        self.assertIsNone(self.choose(101))
        self.assertIsNone(self.choose(172))
        self.assertIsNone(self.choose(173))
        self.assertEqual(self.choose(233), 'USD/JPY')
        self.assertIsNone(self.choose(235))

    def test_rotates_only_within_watchlist(self):
        self.rotation.settings(True)
        self.choose(100)
        self.assertIsNone(self.choose(200, diagnostic={'state': 'alert_directional'}))
        self.assertEqual(self.choose(301, watchlist=['GBP/USD']), 'GBP/USD')

    def test_waits_for_two_complete_live_bars_when_source_is_warming_up(self):
        self.rotation.settings(True)
        self.assertIsNone(self.choose(100))
        self.assertIsNone(self.choose(231))
        self.assertEqual(self.choose(232), 'USD/JPY')

    def test_waiting_source_or_one_abstain_does_not_freeze_rotation(self):
        self.rotation.settings(True)
        self.assertIsNone(self.choose(100, diagnostic={'state':'alert_waiting_source'}))
        self.assertIsNone(self.choose(291, diagnostic={'state':'alert_abstained','abstain_streak':1}))
        self.assertEqual(self.rotation.status()['state'],'waiting_for_two_abstains')
        self.assertEqual(self.choose(292, diagnostic={'state':'alert_waiting_source'}), 'USD/JPY')

    def test_missing_chart_interval_does_not_block_rotation(self):
        self.rotation.settings(True)
        chart=dict(self.fields['chart'],step_seconds=None)
        self.assertEqual(self.choose(100,chart=chart,payout='payout_unknown'),'USD/JPY')

    def test_failed_automatic_asset_is_skipped_temporarily_without_changing_watchlist(self):
        self.rotation.settings(True)
        self.assertIsNone(self.choose(100))
        self.rotation.mark_failed('USD/JPY', 110)
        self.assertEqual(self.choose(150, payout='payout_below_minimum'), 'GBP/USD')
        self.assertEqual(self.choose(171, payout='payout_below_minimum'), 'USD/JPY')

    def test_failed_target_backoff_survives_restart_and_user_can_clear_it(self):
        self.rotation.settings(True)
        self.rotation.mark_failed('USD/JPY', 100)
        restored = SignalRotation(self.folder)
        self.assertEqual(restored.status()['temporarily_skipped'], 1)
        restored.settings(True)
        self.assertEqual(SignalRotation(self.folder).status()['temporarily_skipped'], 0)

    def test_explicit_off_persists_and_an_unknown_account_cannot_offer_a_chart(self):
        self.rotation.settings(True)
        restored = SignalRotation(self.folder)
        self.assertTrue(restored.status()['enabled'])
        self.assertIsNone(self.choose(100, chart={'fresh': False}))
        self.rotation.settings(False)
        self.assertFalse(SignalRotation(self.folder).status()['enabled'])
