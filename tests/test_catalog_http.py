"""Catalogue refresh over real loopback HTTP; public synthetic names only."""
import unittest

from localbot.alert_policy import DEFAULT_POLICY, validate_policy
import test_visual_http as http_fixture


class CatalogHTTPTests(unittest.TestCase):
    setUp = http_fixture.VisualHTTPTests.setUp
    tearDown = http_fixture.VisualHTTPTests.tearDown
    request = http_fixture.VisualHTTPTests.request

    def catalog(self, action, payload=None, overrides=None):
        return self.request('POST', '/api/workspace/catalog/' + action,
                            {} if payload is None else payload, overrides)

    def test_request_and_claim_require_valid_host_origin_and_local_token(self):
        invalid = [({'Host': 'outside.invalid'}, 421),
                   ({'Origin': 'https://outside.invalid'}, 403),
                   ({'Origin': 'null'}, 403),
                   ({'X-Local-Token': '0' * 64}, 403)]
        for headers, expected in invalid:
            with self.subTest(action='request', headers=headers):
                code, _, _ = self.catalog('request', overrides=headers)
                self.assertEqual(code, expected)
                self.assertEqual(self.state.catalog_refresh.status(), {'state': 'idle'})
        code, _, job = self.catalog('request')
        self.assertEqual(code, 200)
        for headers, expected in invalid:
            with self.subTest(action='claim', headers=headers):
                code, _, _ = self.catalog('claim', overrides=headers)
                self.assertEqual(code, expected)
                self.assertEqual(self.state.catalog_refresh.status()['state'], 'queued')
        code, _, claimed = self.catalog('claim')
        self.assertEqual(code, 200)
        self.assertEqual(claimed['job']['id'], job['id'])
        self.assertEqual(claimed['job']['state'], 'running')

    def test_completed_public_catalogue_is_visible_without_creating_feeds_or_notifications(self):
        names = ['EUR/USD', 'EUR/USD (OTC)', 'USD/JPY']
        code, _, queued = self.catalog('request')
        self.assertEqual(code, 200)
        code, _, claimed = self.catalog('claim')
        self.assertEqual(code, 200)
        self.assertEqual(claimed['job']['id'], queued['id'])
        self.assertEqual(claimed['inventory']['pairs'], [])
        evidence = {'source': 'visible_asset_menu', 'complete': True,
                    'reason': 'end_reached', 'page_origin': 'https://quotex.com',
                    'page_path': '/en/demo-trade', 'scanned_rows': len(names)}
        code, _, listed = self.request('POST', '/api/workspace/pairs',
                                       {'pairs': names, 'adapter_sha256': 'a' * 64,
                                        'discovery': evidence})
        self.assertEqual(code, 200)
        self.assertEqual(listed['pairs'], names)
        code, _, complete = self.catalog('finish', dict(
            id=queued['id'], state='complete', reason='end_reached', count=len(names)))
        self.assertEqual(code, 200)
        self.assertEqual(complete['state'], 'complete')
        code, _, market = self.request('GET', '/api/market/overview')
        self.assertEqual(code, 200)
        inventory = market['inventory']
        self.assertEqual(inventory['pairs'], names)
        self.assertEqual(inventory['catalog_count'], 3)
        self.assertTrue(inventory['discovery']['complete'])
        self.assertEqual(inventory['discovery']['reason'], 'end_reached')
        self.assertEqual(inventory['refresh']['id'], queued['id'])
        self.assertEqual(inventory['refresh']['state'], 'complete')
        self.assertEqual(inventory['refresh']['count'], 3)
        self.assertFalse(inventory['all_broker_pairs_verified'])
        self.assertEqual(inventory['maximum_fresh_streams'], 32)
        self.assertEqual(market['pairs'], [])
        self.assertEqual(self.state.market_watch.streams, {})
        self.assertEqual(self.state.market_watch.live, {})
        self.assertIsNone(self.state.payout_guard.current)
        self.assertFalse(self.state.telegram.enabled)
        self.assertIsNone(self.state.telegram.api)
        self.assertIsNone(self.state.auto_trade_channel.status()['last_delivery'])
        self.assertTrue(self.state.market_watch.catalog_path.is_file())

    def test_exact_routes_and_strict_payloads_do_not_alias_or_consume_pending_work(self):
        for route in ('request/extra', 'nested/request', 'unknown', 'nested/claim'):
            with self.subTest(route=route):
                code, _, value = self.catalog(route)
                self.assertEqual(code, 404)
                self.assertEqual(value, {'error': 'not_found'})
                self.assertEqual(self.state.catalog_refresh.status(), {'state': 'idle'})
        self.assertEqual(self.request('GET', '/api/workspace/catalog/request')[0], 404)
        for action in ('request', 'claim'):
            for payload in ({'extra': True}, [], 'request'):
                with self.subTest(action=action, payload=payload):
                    self.assertEqual(self.catalog(action, payload)[0], 400)
                    self.assertEqual(self.state.catalog_refresh.status(), {'state': 'idle'})
        _, _, queued = self.catalog('request')
        _, _, running = self.catalog('claim')
        self.assertEqual(running['job']['id'], queued['id'])
        good = dict(id=queued['id'], state='complete', reason='end_reached', count=3)
        for change in ({'count': True}, {'count': 501}, {'reason': []},
                       {'state': 'complete', 'reason': 'timeout'}, {'extra': 'ignored'}):
            with self.subTest(change=change):
                code, _, value = self.catalog('finish', dict(good, **change))
                self.assertEqual(code, 400)
                self.assertIn('error', value)
                self.assertEqual(self.state.catalog_refresh.status()['state'], 'running')


class CatalogueWatchlistBoundaryTests(unittest.TestCase):
    def test_selecting_up_to_500_catalogue_names_keeps_501_and_duplicates_invalid(self):
        # Deliberate schema fixtures, not a claimed list of available currencies.
        names = []
        for number in range(501):
            left = ''.join(chr(65 + digit) for digit in
                           (number // (26 * 26), number // 26 % 26, number % 26))
            names.append(left + '/USD')
        value = validate_policy(dict(DEFAULT_POLICY, watchlist=names[:500]))
        self.assertEqual(value['watchlist'], names[:500])
        with self.assertRaisesRegex(ValueError, 'alert_invalid_watchlist'):
            validate_policy(dict(DEFAULT_POLICY, watchlist=names))
        with self.assertRaisesRegex(ValueError, 'alert_invalid_watchlist'):
            validate_policy(dict(DEFAULT_POLICY, watchlist=names[:499] + [names[0]]))
        self.assertEqual(validate_policy(dict(DEFAULT_POLICY, watchlist=['*']))['watchlist'], ['*'])


if __name__ == '__main__':
    unittest.main()
