"""Select which already observed market to inspect next."""
from collections import deque
from pathlib import Path
import json
import math
import re
import time
from threading import RLock


class SignalRotation:
    def __init__(self, root):
        self.path = Path(root) / 'signal-rotation.json'
        self.failure_path = Path(root) / 'signal-rotation-failures.json'
        self.lock = RLock()
        self.enabled = False
        self.reason = 'off'
        self.context = None
        self.since = 0
        self.last_attempt = None
        self.recent = deque(maxlen=12)
        self.radar_attempts = deque(maxlen=32)
        self.failed_until = {}
        self.wait_until = 0
        self.abstain_streak = 0
        self.last_poll = None
        try:
            if self.failure_path.stat().st_size <= 10000:
                saved = json.loads(self.failure_path.read_text(encoding='utf-8'))
                if isinstance(saved, dict) and len(saved) <= 100:
                    self.failed_until = {asset: until for asset, until in saved.items()
                                         if isinstance(asset, str) and re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?', asset)
                                         and type(until) in (int, float) and math.isfinite(until)}
        except (OSError, ValueError, TypeError):
            pass
        try:
            self.enabled = json.loads(self.path.read_text(encoding='utf-8')) == {'enabled': True}
        except (OSError, ValueError):
            pass
        if self.enabled:
            self.reason = 'waiting'

    def settings(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('invalid_signal_rotation')
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix('.tmp')
            temp.write_text(json.dumps({'enabled': enabled}), encoding='utf-8')
            temp.replace(self.path)
            self.enabled = enabled
            self.context = None
            self.last_attempt = None
            self.recent.clear()
            self.failed_until.clear()
            self._save_failures()
            self.reason = 'waiting' if enabled else 'off'
            return self.status()

    def status(self):
        with self.lock:
            return {'enabled': self.enabled, 'state': self.reason,
                    'remaining_seconds': max(0, math.ceil(self.wait_until-time.time())),
                    'abstain_streak': self.abstain_streak,
                    'last_poll': self.last_poll,
                    'temporarily_skipped': len(self.failed_until)}

    def hold(self,reason,until=None):
        if reason not in ('waiting_signal_entry','waiting_signal_outcome','waiting_touch','waiting_chart'):raise ValueError('invalid_signal_rotation')
        with self.lock:
            self.reason=reason
            self.wait_until=float(until) if type(until) in (int,float) and math.isfinite(until) else 0
            return self.status()

    def mark_failed(self, asset, now):
        """Skip an unselectable automatic target briefly; retain manual choice."""
        with self.lock:
            if self.enabled and isinstance(asset, str):
                # A failed DOM selection normally means that one filtered row
                # was not available yet. Keep the scanner moving and retry the
                # asset after one rotation lap instead of parking it for long.
                self.failed_until[asset] = now + 60
                self.last_attempt = None
                self._save_failures()

    def radar_target(self, candidates, inventory, current, now):
        with self.lock:
            if not self.enabled:
                return None
            for item in candidates:
                asset = item['asset']
                key = (asset, item['period_seconds'], item['source_close'])
                if (asset == current or asset not in inventory or key in self.radar_attempts
                        or now < self.failed_until.get(asset, 0)):
                    continue
                self.radar_attempts.append(key)
                if asset in self.recent:
                    self.recent.remove(asset)
                self.recent.append(asset)
                self.last_attempt = now
                self.reason = 'switching'
                self.wait_until = 0
                return item
            return None

    def _save_failures(self):
        try:
            self.failure_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.failure_path.with_suffix('.tmp')
            temp.write_text(json.dumps(self.failed_until), encoding='utf-8')
            temp.replace(self.failure_path)
        except OSError:
            pass  # In-memory backoff still protects this process.

    def choose(self, *, now, chart, current, inventory, watchlist, diagnostic, payout, recent_prices):
        with self.lock:
            if not self.enabled or not current or not chart.get('fresh'):
                return None
            # Reloads and observation receipts may replace context_id while the
            # visible market is unchanged. Keep the rotation clock tied to the
            # actual chart identity instead.
            chart_period = chart.get('step_seconds') or 60
            period = min(chart_period,300)
            identity = (current, chart_period, chart.get('account_mode'))
            if identity != self.context:
                self.context = identity
                self.since = now
                if current not in self.recent:
                    self.recent.append(current)
            age = now - self.since
            # A newly selected chart may have only history or a partial first bar.
            # Give passive ticks time to close two complete bars before rotating.
            unqualified = payout not in ('payout_allowed','payout_duration_mismatch')
            wait = 0 if unqualified else period * 2 + 12
            max_wait = wait + min(period,60)
            self.wait_until = self.since + wait
            self.abstain_streak = diagnostic.get('abstain_streak', 0)
            if (self.last_attempt is not None and now - self.last_attempt < (1 if unqualified else 20)) or age < wait:
                self.reason = 'waiting'
                return None
            two_abstentions = diagnostic.get('state')=='alert_abstained' and self.abstain_streak>=2
            if not unqualified and not two_abstentions and age < max_wait:
                self.reason = 'waiting_for_two_abstains'
                self.wait_until = self.since + max_wait
                return None
            remaining = {asset: until for asset, until in self.failed_until.items() if now < until}
            if len(remaining) != len(self.failed_until):
                self.failed_until = remaining
                self._save_failures()
            alternatives = set(inventory) - {current}
            if watchlist and watchlist != ['*']:
                alternatives.intersection_update(watchlist)
            candidates = alternatives - self.failed_until.keys()
            if not candidates:
                self.reason = 'waiting'
                self.wait_until = min((self.failed_until[asset] for asset in alternatives),default=0)
                return None
            rank = {asset: index for index, asset in enumerate(self.recent)}
            target = min(candidates, key=lambda asset: (asset in rank, asset not in recent_prices,
                                                        rank.get(asset, -1), asset.endswith(' (OTC)')!=current.endswith(' (OTC)'), asset))
            if target in self.recent:
                self.recent.remove(target)
            self.recent.append(target)
            self.last_attempt = now
            self.reason = 'switching'
            return target
