"""Exercise the diagnostic HTTP route with a private-pair fixture."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from localbot.telegram_alerts import TelegramAlerts
from test_telegram import FAKE_TOKEN, FakeAPI
from tools import verify_telegram_delivery


class TelegramRouteTest(TestCase):
    def test_selected_pair_receives_one_test_without_enabling_signals(self):
        class PairedVault:
            def get(self):
                return {'token': FAKE_TOKEN, 'id': 'fixture', 'bot_id': 123456,
                        'username': 'SniperLocalTestBot', 'chat_id': 7654321}

            def public(self):
                return {'selected': 'fixture'}

        transport = FakeAPI()
        with patch.object(verify_telegram_delivery,'TelegramVault',return_value=PairedVault()), patch.object(
            verify_telegram_delivery,'TelegramAlerts',
            side_effect=lambda *args, **kwargs: TelegramAlerts(*args, **kwargs, api_factory=lambda _:transport)
        ):
            receipt = verify_telegram_delivery.verify(Path('unused'), 'SniperLocalTestBot')
        self.assertEqual([name for name, _ in transport.calls],['getMe','sendMessage'])
        self.assertIn('TEST',transport.calls[-1][1]['text'])
        self.assertFalse(receipt['alerts_enabled'])
        self.assertFalse(receipt['device_receipt_verified'])
        self.assertNotIn('7654321',str(receipt))
