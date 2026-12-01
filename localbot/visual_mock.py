"""Owned visual lab: injected-clock synthetic paper engine, never broker orders.

The browser's BUY/SELL canvas is an execution adapter for this separate book.
Preparing a plan does not reserve money. Only an exact, current UI submission
can grant the engine's one-shot entry gate. Screenshots are verified by the
desktop controller; this module additionally validates the submitted contract.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import RLock
import json
import math
import os

from .alert_policy import DEFAULT_POLICY
from .auto_paper import AutoPaper
from .auto_settings import DEFAULT_AUTO, validate_auto, money, decimal_value
from .paper_source import LocalSyntheticSource


DEFAULT_MOCK = dict(DEFAULT_AUTO, mode='paper_local', capital='100',
                    runtime_seconds=0, max_entries=10)
DEFAULT_RISK = {'daily_gross_loss': '100', 'consecutive_losses': 10, 'signal_age_seconds': 50}
INITIAL_TIME = datetime(2026, 10, 30, 8, 0, 2, tzinfo=timezone.utc).timestamp()


def validate_visual_risk(value):
    if (not isinstance(value, dict) or set(value) != set(DEFAULT_RISK)
            or type(value['consecutive_losses']) is not int or not 1 <= value['consecutive_losses'] <= 100
            or type(value['signal_age_seconds']) is not int or not 1 <= value['signal_age_seconds'] <= 50):
        raise ValueError('visual_invalid_risk')
    return dict(value, daily_gross_loss=str(decimal_value(value['daily_gross_loss'], '.01', 1_000_000_000,
                                                         'visual_invalid_risk')))


class VisualMock:
    """Single-owner local lab, isolated from observed-Demo and Telegram books."""

    def __init__(self, root, policy_provider=None, source_factory=LocalSyntheticSource):
        self.root = Path(root)
        self.path = self.root / 'mock-clock.json'
        self.lock = RLock()
        self.now = INITIAL_TIME
        self.revision = 0
        self.risk = dict(DEFAULT_RISK)
        self.error = None
        self.authorized = None
        self.last_rejection = None
        self.closed = False
        engine_exists = (self.root / 'engine' / 'state.json').exists()
        if self.path.exists():
            try:
                value = json.loads(self.path.read_text(encoding='utf-8'))
                fields = {'version', 'clock', 'revision'}
                if (not isinstance(value, dict)
                        or (value.get('version'), set(value)) not in ((1, fields), (2, fields | {'risk'}))
                        or type(value['clock']) not in (int, float)
                        or not math.isfinite(value['clock'])
                        or not INITIAL_TIME <= value['clock'] <= INITIAL_TIME + 20 * 366 * 86400
                        or type(value['revision']) is not int or value['revision'] < 0):
                    raise ValueError('invalid_clock')
                self.now, self.revision = value['clock'], value['revision']
                if value['version'] == 2:
                    self.risk = validate_visual_risk(value['risk'])
            except (OSError, ValueError, KeyError, TypeError):
                self.error = 'visual_storage_invalid'
        elif engine_exists:
            self.error = 'visual_storage_invalid'
        self.policy_provider = policy_provider or (lambda: dict(
            DEFAULT_POLICY, analysis_mode='research', ml_enabled=False,
            entry_policy='next_minute', watchlist=['*']))
        self.engine = AutoPaper(
            lambda: (_ for _ in ()).throw(AssertionError('visual mock must never read broker')),
            self.policy_provider, None, self.root / 'engine', clock=lambda: self.now,
            background=False, entry_gate=self._entry_gate)
        self.engine.local = source_factory()

    def _entry_gate(self, context):
        grant = self.authorized
        self.authorized = None
        return bool(grant and context['id'] == grant['plan_id']
                    and context['session_id'] == grant['session_id']
                    and context['vote'] == grant['direction']
                    and Decimal(context['stake']) == Decimal(grant['amount'])
                    and type(grant['payout_bps']) is int
                    and 8000 <= grant['payout_bps'] <= 10000
                    and context['payout_bps'] == grant['payout_bps'])

    def _persist(self):
        temp = self.path.with_suffix('.tmp')
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with temp.open('w', encoding='utf-8') as handle:
                json.dump({'version': 2, 'clock': self.now, 'revision': self.revision, 'risk': self.risk},
                          handle, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.path)
        except OSError:
            self.engine.enabled = False
            self.error = 'visual_storage_write_failed'
            raise ValueError(self.error) from None

    def _ready(self):
        if self.closed:
            raise ValueError('visual_closed')
        if self.error:
            raise ValueError(self.error)
        if not self.engine.execution_ready:
            raise ValueError(self.engine.reason)

    def _change(self):
        self.revision += 1
        self._persist()

    def _engine_call(self, method, *args):
        try:
            return method(*args)
        except OSError:
            self.engine.enabled = False
            self.error = 'visual_storage_write_failed'
            raise ValueError(self.error) from None
        except ValueError:
            if not self.engine.execution_ready:
                self.error = self.engine.reason
            raise
        except Exception:
            self.engine.enabled = False
            self.error = 'visual_engine_failed'
            raise

    def _view(self):
        cfg = self.engine.config if self.engine.session else DEFAULT_MOCK
        return self.engine.local.view(self.now, cfg, bool((self.engine.session or {}).get('policy', {}).get('ml_enabled')))

    def _plan(self, state):
        active = state['active']
        if not state['enabled'] or not active or active['phase'] != 'WAITING':
            return None
        guard = self.engine._quote(active['asset'], datetime.fromtimestamp(self.now, timezone.utc))
        quote = guard.get('quote') or {}
        return dict(id=active['id'], plan_id=active['id'], session_id=active['session_id'],
                    asset=active['asset'], vote=active['vote'], direction=active['vote'],
                    stake=active['stake'], amount=active['stake'], stage=active['stage'],
                    duration_seconds=self.engine.config['duration_seconds'],
                    payout_bps=quote.get('payout_bps') if guard.get('allowed') else None,
                    account_mode='PAPER', entry_at=active['entry_at'], expiry_at=active['expiry_at'],
                    signal_id=active['signal_id'], source_sha256=active['source_sha256'],
                    signal_available_at=(datetime.fromisoformat(active['entry_at'])-
                                         timedelta(seconds=0 if active['stage'] else 60)).isoformat())

    def _risk_view(self, plan=None):
        day=datetime.fromtimestamp(self.now,timezone.utc).date()
        closed=[row for row in self.engine.trades if row.get('phase')=='CLOSED']
        losses=sum((-Decimal(row['net']) for row in closed if row['state']=='LOSS'
                    and datetime.fromisoformat(row['exit_observed_at']).date()==day), Decimal(0))
        streak=0
        for row in reversed(closed):
            if row['state']!='LOSS':
                break
            streak+=1
        reason=None
        if streak>=self.risk['consecutive_losses']:
            reason='visual_consecutive_loss_limit'
        elif losses>=Decimal(self.risk['daily_gross_loss']) or (plan and losses+Decimal(plan['stake'])>Decimal(self.risk['daily_gross_loss'])):
            reason='visual_daily_loss_limit'
        elif plan and not 0<=self.now-datetime.fromisoformat(plan['signal_available_at']).timestamp()<self.risk['signal_age_seconds']:
            reason='visual_stale_signal'
        return {'limits':dict(self.risk, max_concurrent_trades=1),'day_utc':day.isoformat(),
                'gross_loss':str(losses),'consecutive_losses':streak,'block_reason':reason}

    def _reject(self, plan, reason):
        self.last_rejection={'session_id':plan['session_id'],'plan_id':plan['id'],
                             'revision':self.revision,'reason':reason}
        raise ValueError(reason)

    def status(self):
        with self.lock:
            try:
                state = self.engine.status()
            except (ValueError, KeyError, TypeError, ArithmeticError):
                self.engine.enabled = False
                self.error = 'visual_storage_invalid'
                state = {'enabled': False, 'execution_ready': False, 'reason': self.error,
                         'session': None, 'active': None, 'trades': [], 'capital_view': None,
                         'events': []}
            critical_error = ('visual_closed' if self.closed else self.error
                              or (state['reason'] if not state['execution_ready'] else None))
            view = self._view() if not critical_error else {}
            chart = (view.get('snapshot') or {}).get('chart', [])[-60:]
            plan = self._plan(state) if not critical_error else None
            active = state['active']
            result = state['trades'][-1]['state'] if state['trades'] else 'NONE'
            phase = ('OPEN' if active and active['phase'] == 'OPEN' else 'READY' if plan
                     else 'CLOSED' if result != 'NONE' else 'OFF')
            return {'basis': 'LOCAL_SYNTHETIC_VISUAL_MOCK', 'synthetic': True,
                    'account_mode': 'PAPER', 'broker_execution_enabled': False,
                    'telegram_enabled': False, 'revision': self.revision,
                    'virtual_time': self.now,
                    'virtual_time_iso': datetime.fromtimestamp(self.now, timezone.utc).isoformat(),
                    'enabled': state['enabled'], 'execution_ready': state['execution_ready'] and not critical_error,
                    'session_id': (state['session'] or {}).get('id'), 'phase': phase,
                    'plan': plan, 'active': active, 'trades': state['trades'][-20:],
                    'ledger': state['capital_view'], 'chart': chart,
                    'config': deepcopy(self.engine.config if state['session'] else DEFAULT_MOCK),
                    'risk': self._risk_view(plan) if not critical_error else None,
                    'last_rejection': deepcopy(self.last_rejection),
                    'policy': deepcopy((state['session'] or {}).get('policy')),
                    'reason': critical_error or state['reason'], 'error': critical_error,
                    'result': result, 'events': state['events']}

    def dispatch(self, action, payload):
        if not isinstance(payload, dict):
            raise ValueError('visual_invalid_request')
        if action == 'stop' and not payload:
            # Cooperative cancellation reaches the existing engine before a
            # slow source operation releases this lab's serialization lock.
            self.engine.enabled = False
            self.authorized = None
        with self.lock:
            if action == 'status' and not payload:
                return self.status()
            self._ready()
            if action == 'start':
                if set(payload) - {'config','risk'}:
                    raise ValueError('visual_invalid_request')
                cfg = validate_auto(payload.get('config', DEFAULT_MOCK))
                risk = validate_visual_risk(payload.get('risk', DEFAULT_RISK))
                if cfg['mode'] != 'paper_local':
                    raise ValueError('visual_local_only')
                if self.engine.enabled or self.engine.active:
                    raise ValueError('visual_stop_before_start')
                self.risk = risk
                self.last_rejection = None
                self._change()
                self._engine_call(self.engine.start, cfg)
            elif action == 'seek' and not payload:
                if not self.engine.enabled:
                    raise ValueError('visual_start_required')
                if self.engine.active:
                    if self.engine.active['phase'] != 'WAITING':
                        raise ValueError('visual_position_open')
                    return self.status()
                block=self._risk_view()['block_reason']
                if block:
                    raise ValueError(block)
                self._change()
                # Bounded virtual time; no retrospectively filled entry. Once a
                # plan exists the clock freezes until the visible UI submits it.
                for index in range(121):
                    if index:
                        self.now = int(self.now) // 60 * 60 + 62
                        self._persist()
                    self._engine_call(self.engine.step)
                    if self.engine.active or not self.engine.enabled:
                        break
            elif action == 'place':
                required = {'session_id', 'plan_id', 'revision', 'amount',
                            'duration_seconds', 'direction', 'payout_bps'}
                if set(payload) != required:
                    raise ValueError('visual_invalid_request')
                if type(payload['revision']) is not int or payload['revision'] != self.revision:
                    raise ValueError('visual_stale_revision')
                state = self.engine.status()
                plan = self._plan(state)
                if not plan:
                    raise ValueError('visual_no_plan')
                if payload['session_id']!=plan['session_id'] or payload['plan_id']!=plan['id']:
                    raise ValueError('visual_plan_mismatch')
                self.last_rejection = None
                if type(plan['payout_bps']) is not int or not 8000 <= plan['payout_bps'] <= 10000:
                    self._reject(plan,'payout_unknown_or_below_minimum')
                if (payload['direction'] != plan['vote']
                        or type(payload['duration_seconds']) is not int
                        or payload['duration_seconds'] != plan['duration_seconds']
                        or type(payload['payout_bps']) is not int
                        or payload['payout_bps'] != plan['payout_bps']
                        or money(payload['amount']) != Decimal(plan['stake'])):
                    self._reject(plan,'visual_plan_mismatch')
                block=self._risk_view(plan)['block_reason']
                if block:
                    self._reject(plan,block)
                when = datetime.fromisoformat(plan['entry_at']).timestamp()
                if self.now > when + 5:
                    self._reject(plan,'visual_missed_entry')
                self.now = max(self.now, when)
                self._change()
                self.authorized = deepcopy(payload)
                try:
                    self._engine_call(self.engine.step)
                finally:
                    self.authorized = None
                opened = self.engine.active
                if not opened or opened['phase'] != 'OPEN' or opened['id'] != plan['id']:
                    raise ValueError('visual_entry_rejected:' + self.engine.reason)
            elif action == 'settle' and not payload:
                active = self.engine.active
                if not active or active['phase'] != 'OPEN' or active.get('state') == 'UNKNOWN':
                    raise ValueError('visual_no_open_position')
                expiry = datetime.fromisoformat(active['expiry_at']).timestamp()
                self.now = max(self.now, expiry)
                self._change()
                self._engine_call(self.engine.step)
            elif action == 'stop' and not payload:
                self.authorized = None
                self._change()
                self._engine_call(self.engine.emergency_stop)
            else:
                raise ValueError('visual_invalid_request')
            return self.status()

    def close(self):
        self.authorized = None
        self.closed = True
        self.engine.enabled = False
        self.engine.stop_event.set()
        # Hold the ownership lease until any request already using the engine
        # has finished; background=False does not imply no HTTP worker exists.
        with self.lock:
            self.engine.close()
