"""Supervise the running desktop without restarting when a strategy abstains."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

ORIGIN = 'http://127.0.0.1:8765'
TELEGRAM = '/api/telegram/'
TIMEOUT = 30 * 60
MAX_SAMPLE_GAP = 4 * 60
LIVE = {'healthy', 'following'}
STALLED = {'retrying', 'stale', 'limit', 'unavailable'}
DISPLAY_FAULTS = {'chart', 'radar'}
PROJECT = Path(__file__).resolve().parents[1]
RUNTIME = PROJECT / 'runtime' / 'localbot'
ELECTRON = PROJECT / 'desktop' / 'node_modules' / 'electron' / 'dist' / 'electron.exe'
WINDOWS_PROCESSES = r"""
$desktop = Get-CimInstance Win32_Process -Filter "Name='electron.exe'" |
    Where-Object {
        $_.ExecutablePath -ieq $env:SNIPER_WATCHDOG_ELECTRON -and
        $_.CommandLine -and
        $_.CommandLine.IndexOf($env:SNIPER_WATCHDOG_WORKSPACE,
            [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and
        $_.CommandLine -match '--bot-origin=http://127\.0\.0\.1:8765' -and
        $_.CommandLine -notmatch '\s--type='
    }
if (@($desktop).Count -ne 1) { return }
$owner = Get-NetTCPConnection -State Listen -LocalPort 8765 -LocalAddress 127.0.0.1 -ErrorAction SilentlyContinue |
    Select-Object -First 1 -ExpandProperty OwningProcess
$backend = if ($owner) {
    Get-CimInstance Win32_Process -Filter "ProcessId=$owner" |
        Where-Object {
            $_.ExecutablePath -ieq $env:SNIPER_WATCHDOG_PYTHON -and
            $_.CommandLine -match '\s-m\s+localbot\s+--no-browser(?:\s+--port\s+8765)?\s*$'
        }
}
@{desktop=$desktop.ProcessId; desktop_started=$desktop.CreationDate.ToUniversalTime().Ticks;
  backend=$backend.ProcessId; backend_started=$(if ($backend) {$backend.CreationDate.ToUniversalTime().Ticks})} |
  ConvertTo-Json -Compress
"""
WINDOWS_STOP = r"""
$process = Get-Process -Id $env:SNIPER_WATCHDOG_PID -ErrorAction Stop
if ($process.Path -ine $env:SNIPER_WATCHDOG_IMAGE -or
    [Math]::Abs($process.StartTime.ToUniversalTime().Ticks - [long]$env:SNIPER_WATCHDOG_STARTED) -ge 10000000) {
    throw 'SNIPER PRO process identity changed'
}
Stop-Process -InputObject $process -ErrorAction Stop
if (-not $process.WaitForExit(8000)) { throw 'SNIPER PRO process did not close' }
"""


class LocalAPI:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.token = None

    def radar(self):
        with self.opener.open(ORIGIN + '/api/market/overview', timeout=8) as response:
            return (json.load(response).get('market_opportunities') or {}).get('monitor') or {}

    def post(self, path, data=None):
        if self.token is None:
            with self.opener.open(ORIGIN + '/', timeout=8) as response:
                match = re.search(rb'<meta name="local-token" content="([a-f0-9]{64})">',
                                  response.read(256_000))
            if not match:
                raise ValueError('local_session_missing')
            self.token = match[1].decode()
        request = urllib.request.Request(
            ORIGIN + path, json.dumps({} if data is None else data).encode(),
            {'Origin': ORIGIN, 'Content-Type': 'application/json', 'X-Local-Token': self.token},
        )
        with self.opener.open(request, timeout=8) as response:
            return json.load(response)


def session(info):
    return (info or {}).get('delivery', {}).get('session') or {}


def recovery_session(info):
    current = session(info)
    if info and info.get('paired') and current.get('state') == 'RUNNING':
        if info.get('enabled') or info.get('state') == 'telegram_local_error':
            return current.get('id')
    return None


def resume_policy(info, armed_session):
    current = session(info)
    if (armed_session and current.get('id') == armed_session
            and current.get('state') == 'RESTART_REQUIRED' and current.get('can_resume')
            and info.get('paired') and info['delivery'].get('bound_to_current_destination')):
        return {'policy': current['policy'], 'delivery': current['config'], 'new_session': False}
    return None


def active_delivery(info, now):
    if not info:
        return False
    if session(info).get('counts', {}).get('pending'):
        return True
    dispatch = info.get('last_dispatch') or {}
    for field, margin in (('at', TIMEOUT), ('until', 0)):
        try:
            event_at = datetime.fromisoformat(dispatch.get(field, '')).timestamp()
        except (TypeError, ValueError):
            continue
        if dispatch.get('kind') == 'signal' and event_at + margin > now:
            return True
    return False


def assess(state, now, health, telegram, active=True, radar=None):
    """Return a restart reason after a continuous fault, with one attempt per incident."""
    if not active:
        return {'last_sample': now, 'faults': {}, 'seen': [], 'latched': [],
                'armed_session': None, 'last_restart': state.get('last_restart')}, None
    since = dict(state.get('faults', {}))
    if not 0 <= now - state.get('last_sample', now) <= MAX_SAMPLE_GAP:
        since.clear()
    latched = set(state.get('latched', []))
    seen = set(state.get('seen', []))
    found = set()
    healthy = set()
    if health is None:
        found.add('backend')
    else:
        healthy.add('backend')
        for name in DISPLAY_FAULTS:
            status = health.get(name)
            if name == 'radar' and radar:
                if radar.get('enabled') is False or radar.get('state') in {
                    'site_access_blocked', 'login_required', 'account_mismatch',
                }:
                    continue
                if radar.get('enabled') and radar.get('state') == 'load_failed':
                    seen.add(name)
            if status in LIVE:
                seen.add(name)
                healthy.add(name)
            elif name in seen and status in STALLED:
                found.add(name)
        if telegram is None or telegram.get('state') == 'telegram_local_error':
            found.add('telegram_worker')
        else:
            healthy.add('telegram_worker')

    faults = {name: since.get(name, now) for name in sorted(found)}
    latched.difference_update(healthy)
    last_restart = state.get('last_restart')
    armed = state.get('armed_session')
    if telegram and not resume_policy(telegram, armed):
        armed = recovery_session(telegram)
    allowed = (last_restart is None or now - last_restart >= TIMEOUT) and not active_delivery(telegram, now)
    ready = [name for name, first in faults.items() if name not in latched and now - first >= TIMEOUT]
    reason = min(ready, key=lambda name: (faults[name], name)) if ready and allowed else None
    return {'last_sample': now, 'faults': faults, 'seen': sorted(seen), 'latched': sorted(latched),
            'armed_session': armed, 'last_restart': last_restart}, reason


def write_state(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value), encoding='utf-8')
    temp.replace(path)


def powershell(source, extra):
    env = os.environ | extra
    return subprocess.run(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', source],
        check=True, capture_output=True, text=True, timeout=25, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout


class DesktopSupervisor:
    def __init__(self):
        self.windows = sys.platform == 'win32'
        self.python = Path(sys.executable).with_name('python.exe') if self.windows else Path(sys.executable)
        self.windows_env = {
            'SNIPER_WATCHDOG_ELECTRON': str(ELECTRON),
            'SNIPER_WATCHDOG_WORKSPACE': str(RUNTIME / 'workspace'),
            'SNIPER_WATCHDOG_PYTHON': str(self.python),
        }

    def active(self):
        if self.windows:
            return json.loads(powershell(WINDOWS_PROCESSES, self.windows_env) or 'null')
        check = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', 'sniper-pro.service'],
                               timeout=8, check=False)
        return {'service': 'sniper-pro.service'} if check.returncode == 0 else None

    def restart(self, identity, reason):
        if not self.windows:
            subprocess.run(['systemctl', '--user', 'restart', 'sniper-pro.service'],
                           timeout=45, check=True)
            return
        if identity != self.active():
            raise RuntimeError('windows_workspace_changed')
        backend_needed = reason not in DISPLAY_FAULTS
        if backend_needed and not identity.get('backend'):
            raise RuntimeError('windows_backend_identity_unavailable')
        targets = [('desktop', ELECTRON)]
        if backend_needed:
            targets.append(('backend', self.python))
        stopped = set()
        try:
            for name, executable in targets:
                powershell(WINDOWS_STOP, {
                    'SNIPER_WATCHDOG_PID': str(identity[name]),
                    'SNIPER_WATCHDOG_IMAGE': str(executable),
                    'SNIPER_WATCHDOG_STARTED': str(identity[name + '_started']),
                })
                stopped.add(name)
        finally:
            try:
                if 'backend' in stopped:
                    subprocess.Popen([str(self.python), '-m', 'localbot', '--no-browser', '--port', '8765'],
                                     cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            finally:
                if 'desktop' in stopped:
                    subprocess.Popen([str(ELECTRON), str(PROJECT / 'desktop'),
                                      '--bot-origin=' + ORIGIN,
                                      '--workspace-data=' + str(RUNTIME / 'workspace')],
                                     cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inspect', action='store_true', help='Read health without taking recovery actions.')
    args = parser.parse_args()
    state_path = RUNTIME / 'runtime-watchdog.json'
    try:
        old = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        old = {}
    supervisor = DesktopSupervisor()
    identity = supervisor.active()
    api = LocalAPI()
    health = telegram = radar = None
    if identity:
        try:
            health = api.post('/api/workspace/health')['states']
        except (OSError, ValueError, KeyError):
            pass
        if health is not None:
            try:
                telegram = api.post(TELEGRAM + 'status')
            except (OSError, ValueError):
                pass
            if health.get('radar') in STALLED:
                try:
                    radar = api.radar()
                except (OSError, ValueError):
                    pass
    now = time.time()
    state, reason = assess(old, now, health, telegram, active=bool(identity), radar=radar)
    summary = {'active': bool(identity), 'health': health,
               'sender': session(telegram).get('state'), 'reason': reason,
               'faults': list(state['faults']), 'last_restart': state['last_restart']}
    if args.inspect:
        print(json.dumps(summary))
        return
    state['events'] = (old.get('events') or [])[-24:]
    resume = resume_policy(telegram, state['armed_session'])
    if resume and not reason:
        try:
            response = api.post(TELEGRAM + 'confirm-session', resume)
            event = 'sender_resumed' if response.get('enabled') else 'sender_resume_unconfirmed'
            state['events'].append({'at': now, 'event': event})
        except (OSError, ValueError):
            print(json.dumps(summary | {'event': 'sender_resume_deferred'}))
    if reason:
        state['last_restart'] = now
        state['latched'] = sorted(set(state['latched']) | set(state['faults']))
        state['events'].append({'at': now, 'event': 'restart_requested', 'reason': reason})
        write_state(state_path, state)
        try:
            supervisor.restart(identity, reason)
            event = 'restart_completed'
        except (OSError, RuntimeError, subprocess.SubprocessError):
            event = 'restart_failed'
        state['events'].append({'at': time.time(), 'event': event, 'reason': reason})
        summary.update(event=event, last_restart=now)
    write_state(state_path, state)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
