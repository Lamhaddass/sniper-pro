"""Bounded local catalogue refresh jobs; no prices, orders or credentials."""
from copy import deepcopy
from threading import RLock
import math
import re
import secrets
import time


class CatalogRefresh:
    TIMEOUT_SECONDS = 45
    REASONS = frozenset(('end_reached', 'visible_only', 'scroll_limit', 'timeout',
                         'interrupted', 'menu_unavailable', 'no_new_rows'))

    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = RLock()
        self.job = None

    def _now(self):
        value = self.clock()
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('invalid_catalog_refresh_clock')
        return value

    def _expire(self, now):
        if self.job and self.job['state'] in ('queued', 'running'):
            age = now - self.job['requested_at']
            if age < 0 or age >= self.TIMEOUT_SECONDS:
                self.job.update(state='failed', reason='timeout', finished_at=now)

    def request(self):
        with self.lock:
            now = self._now()
            self._expire(now)
            if not self.job or self.job['state'] not in ('queued', 'running'):
                self.job = {'id': secrets.token_hex(12), 'state': 'queued',
                            'requested_at': now, 'started_at': None,
                            'finished_at': None, 'reason': None, 'count': 0}
            return deepcopy(self.job)

    def claim(self):
        with self.lock:
            now = self._now()
            self._expire(now)
            if not self.job or self.job['state'] != 'queued':
                return None
            self.job.update(state='running', started_at=now)
            return deepcopy(self.job)

    def finish(self, payload):
        fields = {'id', 'state', 'reason', 'count'}
        if (not isinstance(payload, dict) or set(payload) != fields
                or not isinstance(payload['id'], str)
                or not re.fullmatch('[a-f0-9]{24}', payload['id'])
                or not isinstance(payload['state'], str)
                or payload['state'] not in ('complete', 'partial', 'failed')
                or not isinstance(payload['reason'], str)
                or payload['reason'] not in self.REASONS
                or type(payload['count']) is not int or not 0 <= payload['count'] <= 500
                or (payload['state'] == 'complete') != (payload['reason'] == 'end_reached')):
            raise ValueError('invalid_catalog_refresh_result')
        with self.lock:
            now = self._now()
            self._expire(now)
            if not self.job or payload['id'] != self.job['id']:
                raise ValueError('catalog_refresh_stale')
            if self.job['state'] != 'running':
                raise ValueError('catalog_refresh_not_running')
            self.job.update(state=payload['state'], reason=payload['reason'],
                            count=payload['count'], finished_at=now)
            return deepcopy(self.job)

    def status(self):
        with self.lock:
            self._expire(self._now())
            return deepcopy(self.job) if self.job else {'state': 'idle'}
