from copy import deepcopy
from pathlib import Path
from datetime import timedelta
import unittest,tempfile,json
from unittest.mock import patch
from localbot.payout_guard import PayoutGuard
from localbot.live_feed import LiveFeed
import test_live_feed as feeds
import test_telegram as tg

class PayoutTests(unittest.TestCase):
    setUp=feeds.BrowserFeedTests.setUp
    def quote(self,bps=8000,duration=60):
        return {'context_id':self.chart['context_id'],'adapter_sha256':'b'*64,'quote':{'asset':'EUR/USD (OTC)','duration_seconds':duration,'payout_bps':bps,'basis':'visible_selected_asset_and_duration'}}
    def test_exact_seventy_is_allowed_and_sixty_nine_point_ninety_nine_is_not(self):
        g=PayoutGuard(self.binding)
        for bps,expected in ((7000,False),(7999,False),(8000,True),(9500,True)):
            g.update(self.quote(bps),feeds.NOW);self.assertEqual(g.check('EUR/USD (OTC)',60,feeds.NOW)['allowed'],expected)
        self.assertFalse(g.check('EUR/USD',60,feeds.NOW)['allowed']);self.assertFalse(g.check('EUR/USD (OTC)',300,feeds.NOW)['allowed'])
    def test_unknown_expired_real_or_changed_context_never_keeps_previous_permission(self):
        g=PayoutGuard(self.binding);self.assertFalse(g.status(feeds.NOW)['allowed']);g.update(self.quote(),feeds.NOW);later=feeds.NOW+timedelta(seconds=5);self.binding.update(self.context,later);self.assertEqual(g.check('EUR/USD (OTC)',60,later)['reason'],'payout_stale')
        self.binding.update(self.context,feeds.NOW);g.update(self.quote(),feeds.NOW);g.update(dict(self.quote(),quote=None),feeds.NOW);self.assertFalse(g.status(feeds.NOW)['allowed'])
        self.binding.update(dict(self.context,account_mode='real'),feeds.NOW);g.update(self.quote(),feeds.NOW);self.assertFalse(g.status(feeds.NOW)['allowed'])
    def test_malformed_override_or_wrong_identity_invalidates_permission(self):
        g=PayoutGuard(self.binding)
        for mutation in ({'minimum_payout_bps':0},{'quote':dict(self.quote()['quote'],asset='USD/JPY')},{'quote':dict(self.quote()['quote'],payout_bps=True)},{'quote':dict(self.quote()['quote'],basis='hidden_api')}):
            g.update(self.quote(),feeds.NOW)
            with self.assertRaises(ValueError):g.update(dict(self.quote(),**mutation),feeds.NOW)
            self.assertFalse(g.status(feeds.NOW)['allowed'])
    def test_no_analysis_is_computed_without_a_verified_payout(self):
        g=PayoutGuard(self.binding);feed=LiveFeed(self.binding,Path(self.temp.name)/'strict',g)
        with patch('localbot.live_feed.snapshot',side_effect=AssertionError('analysis forbidden')),patch('localbot.live_feed.analyze_market',side_effect=AssertionError('analysis forbidden')):
            feed.update(self.payload,feeds.NOW);g.update(self.quote(7000),feeds.NOW);feed.update(self.payload,feeds.NOW)
        self.assertIsNone(feed.overlay(self.binding.summary([],feeds.NOW),feeds.NOW)['snapshot']);self.assertIsNotNone(feed.raw_current)
    def test_allowed_source_uses_visible_payout_and_drop_immediately_hides_cached_analysis(self):
        g=PayoutGuard(self.binding);g.update(self.quote(9500),feeds.NOW);feed=LiveFeed(self.binding,Path(self.temp.name)/'strict',g);feed.update(self.payload,feeds.NOW);v=feed.overlay(self.binding.summary([],feeds.NOW),feeds.NOW)
        self.assertEqual(str(v['snapshot']['assumptions']['payout']),'0.95');self.assertTrue(v['snapshot']['data']['payout_guard_required'])
        g.update(self.quote(6900),feeds.NOW);v=feed.overlay(self.binding.summary([],feeds.NOW),feeds.NOW);self.assertIsNone(v['snapshot']);self.assertTrue(v['raw_price_connected']);self.assertFalse(v['price_feed_connected']);self.assertEqual(v['state'],'payout_below_minimum')

class SignalRecheck(unittest.TestCase):
    setUp=tg.TelegramTests.setUp
    pair=tg.TelegramTests.pair
    activate=tg.TelegramTests.activate
    sends=tg.TelegramTests.sends
    def test_last_moment_guard_prevents_transmission_without_inventing_a_win_probability(self):
        self.activate();self.alerts.live_guard=lambda _:False;self.alerts.poll_once();self.assertFalse(self.sends());self.assertEqual(self.alerts.last,'telegram_payout_blocked')
    def test_separate_bot_identity_guard_rejects_connection_before_saving(self):
        self.alerts.identity_guard=lambda _:False
        with self.assertRaisesRegex(tg.TelegramError,'separate_bot'):self.alerts.connect(tg.FAKE_TOKEN)
        self.assertFalse(self.alerts.status()['configured'])
