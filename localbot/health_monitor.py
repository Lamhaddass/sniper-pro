"""Bounded local health journal shared by the desktop and Telegram worker."""
from collections import deque
from datetime import datetime, timezone
import json
from threading import Lock
import time


TARGETS = ('chart', 'radar', 'switch', 'bot', 'channel')
DESKTOP_STATES = {
    'waiting', 'warming', 'healthy', 'stale', 'retrying', 'limit', 'login', 'blocked',
    'unavailable', 'manual', 'payout', 'following',
}
STATES = DESKTOP_STATES | {
    'idle', 'paused', 'unconfigured', 'switching', 'selected', 'timeout',
    'failed', 'recovered', 'rate_limited', 'unconfirmed', 'expired',
}
QUIET_STATES = {
    'healthy', 'waiting', 'warming', 'idle', 'manual', 'payout', 'following',
    'switching', 'selected', 'paused', 'unconfigured',
}
OPERATIONS = {'feed', 'pair', 'delivery', 'edit'}

def delivery_health(code):
    if code in ('telegram_forbidden', 'telegram_unauthorized'):
        return 'blocked'
    if code == 'telegram_rate_limited':
        return 'rate_limited'
    if code in ('telegram_invalid_response', 'telegram_delivery_unknown', 'telegram_redirect_rejected'):
        return 'unconfirmed'
    return 'failed'


class HealthMonitor:
    def __init__(self, root, clock=time.time):
        self.path = root / 'health-journal.json'
        self.clock = clock
        self.lock = Lock()
        self.current = {}
        self.recovering = set()
        self.events = deque(maxlen=48)
        try:
            if self.path.stat().st_size < 32768:
                for event in json.loads(self.path.read_text(encoding='utf-8')):
                    if (type(event) is dict and set(event) == {'target', 'state', 'at', 'operation'}
                            and event['target'] in TARGETS and event['state'] in STATES
                            and event['operation'] in OPERATIONS
                            and isinstance(event['at'], str) and len(event['at']) <= 35):
                        self.events.append(event)
        except (OSError, ValueError, TypeError):
            pass

    def desktop(self, payload):
        if (not isinstance(payload, dict) or set(payload) != {'target', 'state'}
                or payload['target'] not in ('chart', 'radar')
                or not isinstance(payload['state'], str) or payload['state'] not in DESKTOP_STATES):
            raise ValueError('invalid_health_observation')
        self.observe(payload['target'], payload['state'])

    def _record(self, target, state, now, operation):
        self.events.append({
            'target': target, 'state': state, 'operation': operation,
            'at': datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='seconds'),
        })
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix('.tmp')
            temp.write_text(json.dumps(list(self.events)), encoding='utf-8')
            temp.replace(self.path)
        except OSError:
            pass

    def observe(self, target, state, operation=None):
        operation = operation or ('feed' if target in ('chart', 'radar') else 'pair' if target == 'switch' else 'delivery')
        if target not in TARGETS or state not in STATES or operation not in OPERATIONS:
            return
        now = self.clock()
        key = target, operation
        with self.lock:
            previous = self.current.get(target, ('idle', now, None))
            self.current[target] = state, now, operation
            if state == 'retrying' or target == 'switch' and state in ('timeout', 'failed'):
                self.recovering.add(key)
            if state in ('healthy', 'warming', 'recovered', 'selected') and key in self.recovering:
                self.recovering.discard(key)
                self._record(target, 'recovered', now, operation)
            elif (state,operation) != (previous[0],previous[2]) and state not in QUIET_STATES:
                self._record(target, state, now, operation)
            if target != 'switch' and state in ('blocked', 'failed', 'expired', 'unconfirmed', 'limit', 'login'):
                self.recovering.discard(key)

    def snapshot(self):
        now = self.clock()
        with self.lock:
            states = {}
            for target in TARGETS:
                state, seen, operation = self.current.get(target, ('idle', now, None))
                if target in ('chart', 'radar') and target in self.current and now - seen > 24:
                    if state != 'unavailable':
                        self._record(target, 'unavailable', now, 'feed')
                    state = 'unavailable'
                    self.current[target] = state, seen, operation
                states[target] = state
            return {'states': states, 'events': list(reversed(self.events))}
