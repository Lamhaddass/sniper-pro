"""Owned visual-lab backend: synthetic fixtures, private temporary books only."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
import json
import tempfile
import time
import unittest

from localbot.visual_mock import VisualMock, DEFAULT_MOCK, INITIAL_TIME
from localbot.alert_policy import DEFAULT_POLICY
import test_alert_policy as fixtures


class SyntheticSource:
    """Deterministic directional fixture, deliberately not real-market data."""
    def __init__(self, vote='UP', trend=None):
        self.vote = vote
        self.trend = trend if trend is not None else 1 if vote == 'UP' else -1
        self.bps = 8000
        self.missing_tick = False

    def quote(self, asset, duration, now):
        return {'allowed': self.bps >= 8000, 'reason': 'payout_allowed',
                'quote': {'asset': asset, 'duration_seconds': duration,
                          'payout_bps': self.bps, 'basis': 'LOCAL_SYNTHETIC_TEST'}}

    def price(self, now):
        return Decimal('100') + Decimal(int(now - INITIAL_TIME) // 60) * self.trend / 100

    def view(self, now, config, ml_enabled=False):
        minute = int(now) // 60 * 60
        value = fixtures.source(datetime.fromtimestamp(minute, timezone.utc))
        asset = config['pair'] if config['pair_mode'] == 'manual' else 'EUR/USD'
        value['chart'].update(account_mode='paper_local', asset=asset.replace(' (OTC)', ''),
                              otc=asset.endswith(' (OTC)'))
        snap = value['snapshot']
        snap.update(asset=asset, data={'kind': 'synthetic', 'sha256': 'a' * 64,
                                      'capture': {'synthetic': True}})
        if self.vote == 'DOWN':
            snap['agents'][0]['evidence'].update(ema_fast=.9, rsi=40, macd_histogram=-.01)
        if self.vote == 'ABSTAIN':
            snap['agents'][0]['evidence'].update(ema_fast=1.1, rsi=50, macd_histogram=0)
        snap['chart'] = [{'time': datetime.fromtimestamp(t, timezone.utc).isoformat(),
                          'open': str(self.price(t)), 'close': str(self.price(t + 59)),
                          'high': str(max(self.price(t), self.price(t + 59))),
                          'low': str(min(self.price(t), self.price(t + 59)))}
                         for t in range(minute - 65 * 60, minute, 60)]
        value.update(raw_price_connected=True,
                     live=None if self.missing_tick else {'last_tick': now, 'close': str(self.price(now))})
        return value


class VisualMockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = SyntheticSource()
        self.policy = dict(DEFAULT_POLICY, analysis_mode='indicators')
        self.lab = VisualMock(self.root, lambda: self.policy, lambda: self.source)
        self.addCleanup(lambda: self.lab.close())

    def start(self, **settings):
        return self.lab.dispatch('start', {'config': dict(DEFAULT_MOCK, **settings)})

    def plan(self, **settings):
        self.start(**settings)
        state = self.lab.dispatch('seek', {})
        self.assertEqual(state['phase'], 'READY')
        return state

    def payload(self, state=None):
        state = state or self.lab.status()
        plan = state['plan']
        return dict(session_id=plan['session_id'], plan_id=plan['id'],
                    revision=state['revision'], amount=plan['stake'],
                    duration_seconds=plan['duration_seconds'], direction=plan['vote'],
                    payout_bps=plan['payout_bps'])

    def restart(self):
        self.lab.close()
        self.lab = VisualMock(self.root, lambda: self.policy, lambda: self.source)

    def test_default_is_off_with_explicit_local_synthetic_basis(self):
        state = self.lab.dispatch('status', {})
        self.assertFalse(state['enabled'])
        self.assertTrue(state['synthetic'])
        self.assertEqual(state['account_mode'], 'PAPER')
        self.assertFalse(state['broker_execution_enabled'])
        self.assertFalse(state['telegram_enabled'])
        self.assertIsNone(state['ledger'])

    def test_start_rejects_observed_and_real_modes(self):
        for mode in ('paper_demo', 'real'):
            with self.assertRaises(ValueError):
                self.start(mode=mode)
        self.assertFalse(self.lab.status()['enabled'])

    def test_unknown_extra_and_nonobject_requests_are_rejected(self):
        for action, value in [('status', {'extra': 1}), ('start', {'unknown': 1}),
                              ('seek', None), ('place', {}), ('unknown', {})]:
            with self.assertRaises(ValueError):
                self.lab.dispatch(action, value)

    def test_risk_budget_blocks_place_with_explicit_rejection_and_no_reservation(self):
        risk={'daily_gross_loss':'0.50','consecutive_losses':2,'signal_age_seconds':50}
        self.lab.dispatch('start', {'risk':risk})
        state=self.lab.dispatch('seek', {})
        self.assertEqual(state['risk']['block_reason'],'visual_daily_loss_limit')
        with self.assertRaisesRegex(ValueError,'visual_daily_loss_limit'):
            self.lab.dispatch('place', self.payload(state))
        observed=self.lab.status()
        self.assertEqual(observed['last_rejection']['plan_id'],state['plan']['id'])
        self.assertIsNone(observed['ledger']['active'])
        self.assertEqual(observed['ledger']['settlement_count'],0)
        self.restart()
        self.assertEqual(self.lab.status()['risk']['limits'],dict(risk,max_concurrent_trades=1))
        self.assertFalse(self.lab.status()['enabled'])

    def test_one_settled_loss_enforces_streak_cap_before_next_plan(self):
        self.source.trend=-1
        risk={'daily_gross_loss':'100','consecutive_losses':1,'signal_age_seconds':50}
        self.lab.dispatch('start', {'risk':risk})
        self.lab.dispatch('seek', {})
        self.lab.dispatch('place', self.payload())
        settled=self.lab.dispatch('settle', {})
        self.assertEqual(settled['trades'][-1]['state'],'LOSS')
        self.assertEqual(settled['risk']['consecutive_losses'],1)
        with self.assertRaisesRegex(ValueError,'visual_consecutive_loss_limit'):
            self.lab.dispatch('seek', {})
        self.assertIsNone(self.lab.status()['plan'])

    def test_seek_prepares_without_reserving_or_incrementing_entries(self):
        state = self.plan()
        self.assertEqual(state['ledger']['reserved'], '0')
        self.assertEqual(state['ledger']['settlement_count'], 0)
        self.assertEqual(self.lab.engine.session['entries'], 0)
        self.assertEqual(state['plan']['payout_bps'], 8000)
        self.assertEqual(state['plan']['account_mode'], 'PAPER')

    def test_repeated_status_and_seek_do_not_change_prepared_revision(self):
        state = self.plan()
        revision, plan_id, stamp = state['revision'], state['plan']['id'], state['virtual_time']
        for _ in range(3):
            value = self.lab.dispatch('seek', {})
            self.assertEqual((value['revision'], value['plan']['id'], value['virtual_time']),
                             (revision, plan_id, stamp))

    def test_up_canvas_submission_commits_one_ledger_reservation(self):
        state = self.plan(stake='2.50')
        opened = self.lab.dispatch('place', self.payload(state))
        self.assertEqual(opened['phase'], 'OPEN')
        self.assertEqual(opened['active']['vote'], 'UP')
        self.assertEqual(opened['ledger']['reserved'], '2.50')
        self.assertEqual(self.lab.engine.session['entries'], 1)
        self.assertEqual(opened['active']['id'], state['plan']['id'])

    def test_up_settlement_uses_recorded_prices_and_decimal_arithmetic(self):
        self.plan(stake='2.50')
        self.lab.dispatch('place', self.payload())
        result = self.lab.dispatch('settle', {})
        trade = result['trades'][-1]
        self.assertEqual(trade['state'], 'WIN')
        self.assertGreater(Decimal(trade['exit_price']), Decimal(trade['entry_price']))
        self.assertEqual(Decimal(result['ledger']['balance']), Decimal('102.00'))

    def test_down_submission_and_downward_price_result_are_actual_fixture_win(self):
        self.source.vote = 'DOWN'
        self.source.trend = -1
        state = self.plan()
        self.assertEqual(state['plan']['vote'], 'DOWN')
        self.lab.dispatch('place', self.payload())
        result = self.lab.dispatch('settle', {})
        self.assertEqual(result['trades'][-1]['state'], 'WIN')
        self.assertLess(Decimal(result['trades'][-1]['exit_price']),
                        Decimal(result['trades'][-1]['entry_price']))

    def test_duplicate_and_concurrent_clicks_cannot_create_two_entries(self):
        self.plan()
        payload = self.payload()
        def click(_):
            try:
                self.lab.dispatch('place', payload)
                return 'accepted'
            except ValueError:
                return 'rejected'
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(click, range(8)))
        self.assertEqual(results.count('accepted'), 1)
        self.assertEqual(self.lab.engine.session['entries'], 1)

    def test_mismatching_fields_never_open(self):
        self.plan()
        base = self.payload()
        for change in ({'amount': '2'}, {'duration_seconds': 300}, {'direction': 'DOWN'},
                       {'payout_bps': 8500}, {'payout_bps': True},
                       {'session_id': '0' * 24}, {'plan_id': '0' * 24},
                       {'revision': base['revision'] - 1}, {'revision': True}):
            with self.assertRaises(ValueError):
                self.lab.dispatch('place', dict(base, **change))
        self.assertEqual(self.lab.engine.session['entries'], 0)
        self.assertEqual(self.lab.status()['ledger']['reserved'], '0')

    def test_payout_drop_after_preparation_rejects_click(self):
        self.plan()
        payload = self.payload()
        self.source.bps = 7999
        with self.assertRaisesRegex(ValueError, 'payout_unknown_or_below_minimum'):
            self.lab.dispatch('place', payload)
        self.assertEqual(self.lab.engine.session['entries'], 0)

    def test_abstaining_source_never_forces_an_order_to_make_demo_pass(self):
        self.source.vote = 'ABSTAIN'
        self.start()
        state = self.lab.dispatch('seek', {})
        self.assertIsNone(state['plan'])
        self.assertEqual(self.lab.engine.session['entries'], 0)
        self.assertLessEqual(state['virtual_time'] - INITIAL_TIME, 120 * 60)

    def test_count_limit_is_honored_by_shared_engine(self):
        self.plan(max_entries=1)
        self.lab.dispatch('place', self.payload())
        state = self.lab.dispatch('settle', {})
        self.assertFalse(state['enabled'])
        self.assertEqual(state['reason'], 'auto_entry_limit')
        with self.assertRaisesRegex(ValueError, 'visual_start_required'):
            self.lab.dispatch('seek', {})

    def test_stop_before_click_cancels_pending_and_invalidates_revision(self):
        self.plan()
        payload = self.payload()
        state = self.lab.dispatch('stop', {})
        self.assertFalse(state['enabled'])
        self.assertIsNone(state['plan'])
        with self.assertRaises(ValueError):
            self.lab.dispatch('place', payload)
        self.assertEqual(self.lab.engine.session['entries'], 0)

    def test_stop_after_click_still_allows_existing_position_to_settle(self):
        self.plan()
        self.lab.dispatch('place', self.payload())
        state = self.lab.dispatch('stop', {})
        self.assertEqual(state['phase'], 'OPEN')
        result = self.lab.dispatch('settle', {})
        self.assertEqual(result['ledger']['settlement_count'], 1)
        self.assertFalse(result['enabled'])
        self.assertIsNone(result['active'])

    def test_5m_duration_is_bound_to_plan_and_actual_exit(self):
        self.plan(duration_seconds=300)
        opened = self.lab.dispatch('place', self.payload())
        entry = datetime.fromisoformat(opened['active']['entry_at'])
        expiry = datetime.fromisoformat(opened['active']['expiry_at'])
        self.assertEqual((expiry - entry).total_seconds(), 300)
        result = self.lab.dispatch('settle', {})
        self.assertEqual(result['virtual_time'], expiry.timestamp())

    def test_gale_is_prepared_only_after_loss_and_gets_separate_click(self):
        self.source.trend = -1
        self.plan(gale_levels=1)
        self.lab.dispatch('place', self.payload())
        state = self.lab.dispatch('settle', {})
        self.assertEqual(state['result'], 'LOSS')
        self.assertEqual(state['phase'], 'READY')
        self.assertEqual(state['plan']['stage'], 1)
        self.assertEqual(Decimal(state['plan']['stake']), 2)
        self.assertEqual(self.lab.engine.session['entries'], 1)
        self.lab.dispatch('place', self.payload())
        self.assertEqual(self.lab.engine.session['entries'], 2)

    def test_restart_open_restores_exact_clock_entry_and_remains_off(self):
        self.plan()
        opened = self.lab.dispatch('place', self.payload())
        self.restart()
        current = self.lab.status()
        self.assertFalse(current['enabled'])
        self.assertEqual(current['virtual_time'], opened['virtual_time'])
        self.assertEqual(current['active']['id'], opened['active']['id'])
        self.assertEqual(current['active']['entry_price'], opened['active']['entry_price'])
        result = self.lab.dispatch('settle', {})
        self.assertEqual(result['ledger']['settlement_count'], 1)
        self.assertFalse(result['enabled'])

    def test_restart_pending_cancels_intent_and_old_click_is_rejected(self):
        self.plan()
        payload = self.payload()
        self.restart()
        self.assertIsNone(self.lab.status()['plan'])
        with self.assertRaises(ValueError):
            self.lab.dispatch('place', payload)
        self.assertEqual(self.lab.engine.session['entries'], 0)

    def test_committed_entry_survives_engine_checkpoint_crash_without_reentry(self):
        self.plan()
        original = self.lab.engine.ledger.reserve
        def cut(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('simulated process exit after capital commit')
        with patch.object(self.lab.engine.ledger, 'reserve', side_effect=cut):
            with self.assertRaises(RuntimeError):
                self.lab.dispatch('place', self.payload())
        self.restart()
        self.assertFalse(self.lab.status()['enabled'])
        self.assertEqual(self.lab.engine.session['entries'], 1)
        self.lab.dispatch('settle', {})
        self.assertEqual(self.lab.status()['ledger']['settlement_count'], 1)

    def test_missing_or_corrupt_clock_does_not_reinvent_open_entry_time(self):
        self.plan()
        self.lab.dispatch('place', self.payload())
        self.lab.close()
        self.lab.path.write_text('{corrupt', encoding='utf-8')
        self.restart()
        state = self.lab.status()
        self.assertEqual(state['error'], 'visual_storage_invalid')
        self.assertFalse(state['execution_ready'])
        with self.assertRaisesRegex(ValueError, 'visual_storage_invalid'):
            self.lab.dispatch('settle', {})

    def test_critical_clock_write_failure_prevents_any_entry(self):
        self.plan()
        payload = self.payload()
        with patch('localbot.visual_mock.os.replace', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(ValueError, 'visual_storage_write_failed'):
                self.lab.dispatch('place', payload)
        self.assertFalse(self.lab.status()['enabled'])
        self.assertEqual(self.lab.engine.session['entries'], 0)

    def test_chart_has_only_last_60_completed_synthetic_candles(self):
        state = self.plan()
        self.assertEqual(len(state['chart']), 60)
        self.assertTrue(all(datetime.fromisoformat(c['time']).timestamp() + 60
                            <= state['virtual_time'] for c in state['chart']))

    def test_second_owner_is_rejected_without_touching_first_engine(self):
        self.plan()
        other = VisualMock(self.root, lambda: self.policy, lambda: self.source)
        try:
            self.assertFalse(other.status()['execution_ready'])
            with self.assertRaises(ValueError):
                other.dispatch('start', {})
        finally:
            other.close()
        self.assertTrue(self.lab.status()['enabled'])

    def test_ledger_write_failure_latches_error_and_prevents_new_clicks(self):
        self.plan()
        payload = self.payload()
        with patch.object(self.lab.engine.ledger, 'reserve', side_effect=OSError('ledger failed')):
            with self.assertRaisesRegex(ValueError, 'visual_storage_write_failed'):
                self.lab.dispatch('place', payload)
        self.assertFalse(self.lab.status()['enabled'])
        self.assertEqual(self.lab.status()['error'], 'visual_storage_write_failed')
        with self.assertRaises(ValueError):
            self.lab.dispatch('place', payload)

    def test_settlement_is_not_repeated_by_status_or_second_settle(self):
        self.plan()
        self.lab.dispatch('place', self.payload())
        state = self.lab.dispatch('settle', {})
        balance = state['ledger']['balance']
        with self.assertRaisesRegex(ValueError, 'visual_no_open_position'):
            self.lab.dispatch('settle', {})
        self.assertEqual(self.lab.status()['ledger']['balance'], balance)
        self.assertEqual(self.lab.status()['ledger']['settlement_count'], 1)

    def test_nonphysical_payout_above_100_percent_is_rejected(self):
        self.plan()
        payload = self.payload()
        self.source.bps = 10001
        with self.assertRaisesRegex(ValueError, 'payout_unknown_or_below_minimum'):
            self.lab.dispatch('place', payload)
        self.assertEqual(self.lab.engine.session['entries'], 0)

    def test_corrupt_engine_context_is_reported_without_guessing_a_balance(self):
        self.plan()
        self.lab.dispatch('place', self.payload())
        self.lab.close()
        path = self.root / 'engine' / 'state.json'
        value = json.loads(path.read_text())
        value['session'].pop('state')
        path.write_text(json.dumps(value))
        before = path.read_bytes()
        self.restart()
        state = self.lab.status()
        self.assertEqual(state['error'], 'visual_storage_invalid')
        self.assertFalse(state['execution_ready'])
        self.assertIsNone(state['ledger'])
        self.assertEqual(path.read_bytes(), before)

    def test_stop_during_slow_place_prevents_later_reservation(self):
        self.plan()
        payload = self.payload()
        entered, release = Event(), Event()
        view = self.source.view
        def slow(*args, **kwargs):
            entered.set()
            release.wait(3)
            return view(*args, **kwargs)
        self.source.view = slow
        failures = []
        def click():
            try:
                self.lab.dispatch('place', payload)
            except ValueError as exc:
                failures.append(str(exc))
        worker = Thread(target=click)
        worker.start()
        self.assertTrue(entered.wait(2))
        stopper = Thread(target=lambda: self.lab.dispatch('stop', {}))
        stopper.start()
        deadline = time.monotonic() + 2
        while self.lab.engine.enabled and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertFalse(self.lab.engine.enabled)
        release.set()
        worker.join(3)
        stopper.join(3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertTrue(failures)
        self.assertEqual(self.lab.engine.session['entries'], 0)
        self.assertIsNone(self.lab.engine.active)

    def test_closed_backend_rejects_reactivation_and_releases_owner(self):
        self.plan()
        self.lab.close()
        with self.assertRaisesRegex(ValueError, 'visual_closed'):
            self.lab.dispatch('start', {})
        self.assertFalse(self.lab.status()['execution_ready'])
        self.restart()
        self.assertTrue(self.lab.status()['execution_ready'])
        self.assertFalse(self.lab.status()['enabled'])

    def test_eligible_payout_change_before_click_requires_new_observation(self):
        self.source.bps = 8500
        state = self.plan()
        payload = self.payload(state)
        self.source.bps = 8000
        with self.assertRaisesRegex(ValueError, 'visual_plan_mismatch'):
            self.lab.dispatch('place', payload)
        self.assertEqual(self.lab.engine.session['entries'], 0)
        self.assertEqual(self.lab.status()['ledger']['reserved'], '0')

    def test_eligible_payout_change_after_plancheck_is_blocked_by_entry_gate(self):
        self.source.bps = 8500
        state = self.plan()
        payload = self.payload(state)
        original_view = self.source.view
        def changed_quote(*args, **kwargs):
            self.source.bps = 8000
            return original_view(*args, **kwargs)
        self.source.view = changed_quote
        with self.assertRaisesRegex(ValueError, 'visual_entry_rejected'):
            self.lab.dispatch('place', payload)
        self.assertEqual(self.lab.engine.session['entries'], 0)
        self.assertEqual(self.lab.status()['ledger']['reserved'], '0')
        self.assertIsNone(self.lab.authorized)
