"""Real loopback HTTP contract for the owned mock; synthetic prices only."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from threading import Thread
import http.client
import json
import tempfile
import unittest

from localbot.alert_policy import DEFAULT_POLICY
from localbot.server import BotState, make_server
from localbot.visual_mock import VisualMock, DEFAULT_MOCK
from test_visual_mock import SyntheticSource


class VisualHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='sniper-visual-http-')
        self.state = BotState(self.temp.name)
        self.source = SyntheticSource()
        self.policy = dict(DEFAULT_POLICY, analysis_mode='indicators')
        self.state.visual_mock.close()
        self.state.visual_mock = VisualMock(self.state.root / 'visual-mock',
                                            lambda: self.policy, lambda: self.source)
        self.server = make_server(self.state, 0)
        self.port = self.server.server_address[1]
        self.origin = 'http://127.0.0.1:' + str(self.port)
        self.thread = Thread(target=self.server.serve_forever,
                             kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.state.close()
        self.temp.cleanup()

    def request(self, method, route, payload=None, overrides=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)
        headers = {'Origin': self.origin, 'X-Local-Token': self.state.token,
                   'Content-Type': 'application/json'}
        headers.update(overrides or {})
        try:
            body = json.dumps(payload).encode() if payload is not None else None
            conn.request(method, route, body=body, headers=headers)
            response = conn.getresponse()
            content = response.read()
            if response.getheader('Content-Type', '').startswith('application/json'):
                content = json.loads(content)
            return response.status, dict(response.getheaders()), content
        finally:
            conn.close()

    def post(self, action, payload=None, overrides=None):
        code, _, value = self.request('POST', '/api/visual-mock/' + action,
                                      {} if payload is None else payload, overrides)
        return code, value

    def prepared(self, **config):
        code, _ = self.post('start', {'config': dict(DEFAULT_MOCK, **config)})
        self.assertEqual(code, 200)
        code, value = self.post('seek')
        self.assertEqual(code, 200)
        self.assertEqual(value['phase'], 'READY')
        return value

    @staticmethod
    def click_payload(value):
        plan = value['plan']
        return {'session_id': plan['session_id'], 'plan_id': plan['id'],
                'revision': value['revision'], 'amount': plan['stake'],
                'duration_seconds': plan['duration_seconds'], 'direction': plan['vote'],
                'payout_bps': plan['payout_bps']}

    def test_mock_page_has_same_origin_token_and_exact_assets(self):
        code, headers, html = self.request('GET', '/visual-mock')
        self.assertEqual(code, 200)
        self.assertIn(self.state.token.encode(), html)
        self.assertNotIn(b'__LOCAL_TOKEN__', html)
        self.assertIn(b'id="lab-canvas"', html)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIn("connect-src 'self'", headers['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        for path, media in [('/assets/visual-mock.js', 'text/javascript'),
                            ('/assets/visual-mock.css', 'text/css'),
                            ('/assets/visual-recognition.cjs', 'text/javascript')]:
            code, head, body = self.request('GET', path)
            self.assertEqual(code, 200)
            self.assertTrue(head['Content-Type'].startswith(media))
            self.assertEqual(head['X-Content-Type-Options'], 'nosniff')
            self.assertGreater(len(body), 100)

    def test_visual_assets_do_not_expose_parent_paths_or_unlisted_files(self):
        for route in ('/assets/../visual_mock.py', '/assets/%2e%2e/server.py',
                      '/assets/visual-mock.js/../../server.py',
                      '/assets/visual-recognition.cjs/extra', '/desktop/main.cjs',
                      '/api/visual-mock/place'):
            code, _, value = self.request('GET', route)
            self.assertEqual(code, 404)
            self.assertEqual(value, {'error': 'not_found'})

    def test_actual_prepared_place_rejects_wrong_host_origin_and_token(self):
        plan = self.prepared()
        payload = self.click_payload(plan)
        invalid = [({'Host': 'outside.invalid'}, 421),
                   ({'Origin': 'https://outside.invalid'}, 403),
                   ({'Origin': 'null'}, 403),
                   ({'X-Local-Token': '0' * 64}, 403)]
        for headers, expected in invalid:
            code, _ = self.post('place', payload, headers)
            self.assertEqual(code, expected)
            self.assertEqual(self.state.visual_mock.engine.session['entries'], 0)
            self.assertEqual(self.state.visual_mock.status()['ledger']['reserved'], '0')
        self.assertEqual(self.post('unexpected/place', payload)[0], 400)
        self.assertEqual(self.state.visual_mock.engine.session['entries'], 0)
        code, opened = self.post('place', payload)
        self.assertEqual(code, 200)
        self.assertEqual(opened['phase'], 'OPEN')
        self.assertEqual(opened['ledger']['reserved'], payload['amount'])

    def test_unknown_actions_extra_fields_and_nonlocal_modes_do_not_start(self):
        for action, body in [('unknown', {}), ('start', {'unexpected': True}),
                             ('start', {'config': dict(DEFAULT_MOCK, mode='paper_demo')}),
                             ('start', {'config': dict(DEFAULT_MOCK, mode='real')}),
                             ('status', {'url': 'https://quotex.com'})]:
            code, value = self.post(action, body)
            self.assertEqual(code, 400)
            self.assertIn('error', value)
        self.assertFalse(self.state.visual_mock.status()['enabled'])
        self.assertIsNone(self.state.visual_mock.engine.session)

    def test_http_visual_ledger_does_not_send_telegram(self):
        bot2_before = deepcopy(self.state.auto_trade_channel.status())
        value = self.prepared(stake='2.50')
        self.assertEqual(self.post('place', self.click_payload(value))[0], 200)
        code, settled = self.post('settle')
        self.assertEqual(code, 200)
        self.assertEqual(settled['result'], 'WIN')
        self.assertEqual(Decimal(settled['ledger']['balance']), Decimal('102.00'))
        self.assertEqual(settled['ledger']['settlement_count'], 1)
        self.assertEqual(settled['basis'], 'LOCAL_SYNTHETIC_VISUAL_MOCK')
        self.assertTrue(settled['synthetic'])
        self.assertFalse(settled['broker_execution_enabled'])
        self.assertFalse(settled['telegram_enabled'])
        self.assertEqual(self.state.auto_trade_channel.status(), bot2_before)
        self.assertFalse((self.state.root/'auto-paper').exists())
        self.assertFalse((self.state.root/'auto-telegram').exists())
        self.assertIsNone(self.state.telegram.api)

    def test_http_click_requires_bound_payout_and_current_plan_contract(self):
        self.source.bps = 8500
        state = self.prepared()
        payload = self.click_payload(state)
        old_wire = dict(payload)
        old_wire.pop('payout_bps')
        self.assertEqual(self.post('place', old_wire)[0], 400)
        self.source.bps = 8000
        self.assertEqual(self.post('place', payload)[0], 400)
        self.assertEqual(self.state.visual_mock.engine.session['entries'], 0)
        code, refreshed = self.post('status')
        self.assertEqual(code, 200)
        self.assertEqual(self.post('place', self.click_payload(refreshed))[0], 200)
        self.assertEqual(self.state.visual_mock.engine.active['payout_bps'], 8000)

    def test_http_emergency_stop_prevents_next_entry_but_settles_open(self):
        state = self.prepared(gale_levels=1)
        payload = self.click_payload(state)
        self.assertEqual(self.post('place', payload)[0], 200)
        code, stopped = self.post('stop')
        self.assertEqual(code, 200)
        self.assertFalse(stopped['enabled'])
        self.assertEqual(stopped['phase'], 'OPEN')
        self.assertEqual(self.post('place', payload)[0], 400)
        code, result = self.post('settle')
        self.assertEqual(code, 200)
        self.assertEqual(result['ledger']['settlement_count'], 1)
        self.assertFalse(result['enabled'])
        self.assertIsNone(result['active'])

    def test_http_five_minute_plan_retains_exact_duration_through_settlement(self):
        state = self.prepared(duration_seconds=300)
        self.assertEqual(state['plan']['duration_seconds'], 300)
        code, opened = self.post('place', self.click_payload(state))
        self.assertEqual(code, 200)
        self.assertEqual((datetime.fromisoformat(opened['active']['expiry_at'])
                          - datetime.fromisoformat(opened['active']['entry_at'])).total_seconds(), 300)
        code, closed = self.post('settle')
        self.assertEqual(code, 200)
        self.assertEqual(closed['virtual_time'], datetime.fromisoformat(opened['active']['expiry_at']).timestamp())
        self.assertEqual(closed['ledger']['settlement_count'], 1)
