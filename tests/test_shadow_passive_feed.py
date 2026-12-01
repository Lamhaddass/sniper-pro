from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from localbot.auto_shadow import AutoShadowMode


class ShadowPassiveFeedTests(TestCase):
    def test_backend_candles_drive_shadow_with_no_manual_snapshot(self):
        now = datetime(2026, 11, 19, 5, tzinfo=timezone.utc)
        bars = [
            dict(time=(now - timedelta(minutes=i)).isoformat(), open=1, high=2, low=1, close=2)
            for i in range(55, -1, -1)
        ]
        view = {
            'chart': {'asset': 'EUR/USD', 'otc': True, 'fresh': True,
                      'step_seconds': 60, 'context_id': 'demo-chart'},
            'raw_price_connected': True, 'snapshot': None,
            'raw_source': {'chart': bars, 'data': {
                'kind': 'quotex-browser-observed', 'capture': {'synthetic': False},
                'workspace_binding': {'context_id': 'demo-chart'},
            }},
        }
        shadow = AutoShadowMode(None)
        shadow.enable()
        with patch('localbot.auto_shadow.utcnow', return_value=now):
            with patch.object(shadow.engine, 'analyze_shadow', wraps=shadow.engine.analyze_shadow) as analyze:
                record = shadow.analyze_live(view, asset='EUR/USD (OTC)')
                self.assertTrue(record['no_live_dispatch'])
                self.assertEqual(record['candle_close_timestamp'], int(now.timestamp()))
                self.assertEqual(len(analyze.call_args.args[0]), 55)
                self.assertIsNone(shadow.analyze_live(view, asset='EUR/USD (OTC)'))
                view['raw_source']['data']['kind'] = 'quotex-history-observed'
                self.assertIsNone(shadow.analyze_live(view))
                analyze.assert_called_once()
