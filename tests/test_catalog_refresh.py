"""Catalogue refresh coordination with a deterministic clock; no broker access."""
from concurrent.futures import ThreadPoolExecutor
import re
import unittest

from localbot.catalog_refresh import CatalogRefresh


class CatalogRefreshTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.queue = CatalogRefresh(lambda: self.now)

    def finish(self, job, state='complete', reason='end_reached', count=43):
        return self.queue.finish(dict(id=job['id'], state=state, reason=reason, count=count))

    def test_initial_idle_does_not_claim_or_create_a_job(self):
        self.assertEqual(self.queue.status(), {'state': 'idle'})
        self.assertIsNone(self.queue.claim())

    def test_request_is_unique_and_repeat_requests_share_pending_identity(self):
        job = self.queue.request()
        self.assertTrue(re.fullmatch('[a-f0-9]{24}', job['id']))
        self.assertEqual(job['state'], 'queued')
        self.now += 20
        self.assertEqual(self.queue.request(), job)
        self.queue.claim()
        self.assertEqual(self.queue.request()['id'], job['id'])
        self.assertEqual(self.queue.status()['requested_at'], 1000)

    def test_concurrent_requests_create_one_pending_job(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(lambda _: self.queue.request(), range(32)))
        self.assertEqual(len({job['id'] for job in jobs}), 1)

    def test_concurrent_claims_have_exactly_one_owner(self):
        job = self.queue.request()
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(lambda _: self.queue.claim(), range(32)))
        nonempty = [claim for claim in claims if claim]
        self.assertEqual(len(nonempty), 1)
        self.assertEqual(nonempty[0]['id'], job['id'])
        self.assertEqual(nonempty[0]['state'], 'running')

    def test_finish_requires_claim_before_result(self):
        job = self.queue.request()
        with self.assertRaisesRegex(ValueError, 'catalog_refresh_not_running'):
            self.finish(job)
        self.assertEqual(self.queue.status()['state'], 'queued')

    def test_success_records_result_and_does_not_allow_duplicate_finish(self):
        job = self.queue.request()
        self.queue.claim()
        self.now += 5
        result = self.finish(job)
        self.assertEqual((result['state'], result['count'], result['finished_at']), ('complete', 43, 1005))
        with self.assertRaisesRegex(ValueError, 'catalog_refresh_not_running'):
            self.finish(job)
        self.assertNotEqual(self.queue.request()['id'], job['id'])

    def test_partial_and_failed_results_are_explicit_and_retryable(self):
        for state, reason, count in [('partial', 'scroll_limit', 37), ('partial', 'no_new_rows', 9),
                                     ('failed', 'menu_unavailable', 0), ('failed', 'interrupted', 0)]:
            with self.subTest(state=state, reason=reason):
                job = self.queue.request()
                self.queue.claim()
                result = self.finish(job, state, reason, count)
                self.assertEqual((result['state'], result['reason'], result['count']), (state, reason, count))
                self.assertIsNone(self.queue.claim())

    def test_timeout_boundary_covers_queued_and_running(self):
        for running in (False, True):
            with self.subTest(running=running):
                queue = CatalogRefresh(lambda: self.now)
                queue.request()
                if running:
                    queue.claim()
                self.now += 44.999
                self.assertIn(queue.status()['state'], ('queued', 'running'))
                self.now += .001
                self.assertEqual(queue.status()['state'], 'failed')
                self.assertEqual(queue.status()['reason'], 'timeout')
                self.assertIsNone(queue.claim())

    def test_timed_out_job_is_not_revived_by_a_late_result(self):
        job = self.queue.request()
        self.queue.claim()
        self.now += 45
        with self.assertRaisesRegex(ValueError, 'catalog_refresh_not_running'):
            self.finish(job)
        retry = self.queue.request()
        self.assertNotEqual(retry['id'], job['id'])
        self.queue.claim()
        with self.assertRaisesRegex(ValueError, 'catalog_refresh_stale'):
            self.finish(job)
        self.assertEqual(self.queue.status()['state'], 'running')

    def test_backwards_clock_fails_pending_job_without_extending_deadline(self):
        self.queue.request()
        self.now -= 1
        self.assertEqual(self.queue.status()['state'], 'failed')
        self.assertEqual(self.queue.status()['reason'], 'timeout')

    def test_return_values_are_detached_from_internal_state(self):
        result = self.queue.request()
        result['state'] = 'complete'
        self.assertEqual(self.queue.status()['state'], 'queued')
        claimed = self.queue.claim()
        claimed['count'] = 500
        self.assertEqual(self.queue.status()['count'], 0)

    def test_invalid_results_cannot_change_the_running_job(self):
        job = self.queue.request()
        self.queue.claim()
        base = dict(id=job['id'], state='complete', reason='end_reached', count=43)
        changes = [dict(count=True), dict(count=-1), dict(count=501), dict(count='43'),
                   dict(reason='invented'), dict(state='running'), dict(id='wrong'),
                   dict(state='partial'), dict(reason='timeout'), dict(extra='ignored'),
                   dict(reason=[]), dict(reason={}), dict(state=[])]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.queue.finish(dict(base, **change))
            self.assertEqual(self.queue.status()['state'], 'running')
        for value in (None, [], {}, {'id': job['id']}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.queue.finish(value)

    def test_bad_clock_never_creates_a_job(self):
        for value in (float('nan'), float('inf'), True, '1000'):
            with self.subTest(value=value):
                queue = CatalogRefresh(lambda: value)
                with self.assertRaisesRegex(ValueError, 'invalid_catalog_refresh_clock'):
                    queue.request()
                self.assertIsNone(queue.job)


if __name__ == '__main__':
    unittest.main()
