from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
import subprocess
import unittest
from unittest.mock import patch

from localbot.runtime_watchdog import DesktopSupervisor, ELECTRON, TIMEOUT, assess, resume_policy
from localbot.server import LocalHTTPServer


class RuntimeWatchdogTests(unittest.TestCase):
    def sample(self, state, now, health=None, telegram=None, active=True):
        return assess(state, now, health, telegram if telegram is not None else {}, active)

    def test_no_signal_for_an_hour_is_healthy(self):
        state = {}
        for minute in range(61):
            state, reason = self.sample(state, minute * 60, {
                'chart': 'healthy', 'radar': 'healthy', 'bot': 'waiting',
            }, {'enabled': True, 'state': 'telegram_waiting_new_bar'})
            self.assertIsNone(reason)
        self.assertEqual(state['faults'], {})

    def test_confirmed_stalls_require_thirty_continuous_minutes(self):
        state, _ = self.sample({}, 0, {'chart': 'healthy'})
        for minute in range(1, 32):
            state, reason = self.sample(state, minute * 60, {'chart': 'limit'})
            self.assertEqual(reason, 'chart' if minute == 31 else None)
        state.update(last_restart=31 * 60, latched=['chart'])
        for minute in range(32, 75):
            state, reason = self.sample(state, minute * 60, {'chart': 'limit'})
            self.assertIsNone(reason)
        state, _ = self.sample(state, 75 * 60, {'chart': 'healthy'})
        self.assertNotIn('chart', state['latched'])

    def test_unstarted_or_protected_charts_do_not_count_as_stalls(self):
        for label in ('unavailable', 'login', 'blocked', 'manual', 'payout'):
            state = {}
            for minute in range(40):
                state, reason = self.sample(state, minute * 60, {'chart': label})
                self.assertIsNone(reason)

    def test_backend_clock_does_not_count_an_offline_gap(self):
        state, _ = self.sample({}, 0)
        state, reason = self.sample(state, TIMEOUT)
        self.assertIsNone(reason)
        self.assertEqual(state['faults'], {'backend': TIMEOUT})
        state, reason = self.sample(state, TIMEOUT + 60, active=False)
        self.assertIsNone(reason)
        self.assertEqual(state['faults'], {})

    def test_enabled_radar_load_failure_counts_without_a_previous_good_sample(self):
        state = {}
        for minute in range(31):
            state, reason = assess(state, minute * 60, {'radar': 'unavailable'}, {},
                                   radar={'enabled': True, 'state': 'load_failed'})
        self.assertEqual(reason, 'radar')
        state, reason = assess(state, TIMEOUT + 60, {'radar': 'unavailable'}, {},
                               radar={'enabled': False})
        self.assertIsNone(reason)
        self.assertEqual(state['faults'], {})

    def test_exact_local_worker_failure_counts_without_an_api_outage(self):
        state = {}
        for minute in range(31):
            state, reason = self.sample(state, minute * 60, {'chart': 'healthy'},
                                        {'state': 'telegram_local_error'})
        self.assertEqual(reason, 'telegram_worker')
        state, reason = self.sample(state, TIMEOUT + 60, {'chart': 'healthy'},
                                    {'state': 'telegram_rate_limited'})
        self.assertIsNone(reason)
        self.assertNotIn('telegram_worker', state['faults'])

    def test_recent_signal_and_open_result_delay_recovery(self):
        info = {'last_dispatch': {'kind': 'signal',
                                 'at': datetime.fromtimestamp(120, timezone.utc).isoformat(),
                                 'until': datetime.fromtimestamp(1900, timezone.utc).isoformat()}}
        state, _ = self.sample({}, 0, {'radar': 'healthy'})
        for minute in range(1, 34):
            state, reason = self.sample(state, minute * 60, {'radar': 'stale'}, info)
            self.assertEqual(reason, 'radar' if minute >= 32 else None)

    def test_resume_preserves_session_and_never_rearms_a_manual_pause(self):
        current = {'id': 'old', 'can_resume': True, 'policy': {'existing': True},
                   'config': {'existing': True}, 'state': 'RESTART_REQUIRED'}
        info = {'paired': True, 'delivery': {'bound_to_current_destination': True, 'session': current}}
        self.assertEqual(resume_policy(info, 'old'), {
            'policy': current['policy'], 'delivery': current['config'], 'new_session': False,
        })
        self.assertIsNone(resume_policy(info, 'different'))
        current['state'] = 'PAUSED'
        self.assertIsNone(resume_policy(info, 'old'))

    def test_windows_reopens_the_desktop_after_an_interrupted_backend_stop(self):
        desktop = DesktopSupervisor()
        desktop.windows = True
        identity = {'desktop': 1, 'desktop_started': 100, 'backend': 2, 'backend_started': 200}
        with (patch.object(desktop, 'active', return_value=identity),
              patch('localbot.runtime_watchdog.powershell',
                    side_effect=['', subprocess.CalledProcessError(1, 'powershell')]),
              patch('localbot.runtime_watchdog.subprocess.Popen') as launch):
            with self.assertRaises(subprocess.CalledProcessError):
                desktop.restart(identity, 'backend')
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0][0], str(ELECTRON))

    def test_local_port_stays_exclusive_while_the_application_is_running(self):
        with LocalHTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler) as primary:
            with self.assertRaises(OSError):
                LocalHTTPServer(primary.server_address, BaseHTTPRequestHandler)
