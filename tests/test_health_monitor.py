from unittest import TestCase

from localbot.health_monitor import HealthMonitor

import test_paper_channel as http_fixture


def test_recovery_is_reported_after_fresh_ticks_and_history_survives_restart(tmp_path):
    clock = [1_000]
    monitor = HealthMonitor(tmp_path, lambda: clock[0])
    for state in ('stale', 'retrying', 'waiting', 'healthy'):
        monitor.desktop({'target': 'radar', 'state': state})
        clock[0] += 1
    result = monitor.snapshot()
    assert result['states']['radar'] == 'healthy'
    assert [event['state'] for event in result['events']] == ['recovered', 'retrying', 'stale']
    clock[0] += 24
    assert monitor.snapshot()['states']['radar'] == 'unavailable'
    assert HealthMonitor(tmp_path).snapshot()['events'][0]['state'] == 'unavailable'


def test_switch_timeout_is_cleared_by_the_next_confirmed_selection(tmp_path):
    monitor = HealthMonitor(tmp_path)
    for state in ('switching', 'selected', 'timeout', 'switching', 'selected'):
        monitor.observe('switch', state)
    result = monitor.snapshot()
    assert result['states']['switch'] == 'selected'
    assert [event['state'] for event in result['events']] == ['recovered', 'timeout']


class TestHealthHTTP(TestCase):
    setUp = http_fixture.AutoHTTP.setUp
    tearDown = http_fixture.AutoHTTP.tearDown
    post = http_fixture.AutoHTTP.post

    def test_health_endpoint_only_accepts_known_desktop_state_enums(self):
        path = '/api/workspace/health'
        self.assertEqual(self.post(path, {}, False)[0], 403)
        self.assertEqual(self.post(path, {'target': 'bot', 'state': 'healthy'})[0], 400)
        self.assertEqual(self.post(path, {'target': 'chart', 'state': 'healthy', 'url': 'hidden'})[0], 400)
        self.assertEqual(self.post(path, {'target': 'chart', 'state': 'blocked'})[0], 200)
        status, payload = self.post(path, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload['states']['chart'], 'blocked')
        self.assertEqual(payload['states']['bot'], 'unconfigured')
        self.assertNotIn('token', str(payload))
