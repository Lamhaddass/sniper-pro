"""Test one candidate in a disposable installation and application data directory."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.request import ProxyHandler, Request, build_opener
import winreg


KEY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\SniperProDesktop'


def registered_path():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return Path(winreg.QueryValueEx(key, 'InstallLocation')[0]).resolve()
    except FileNotFoundError:
        return None


def verify_payload(location):
    records = json.loads((location/'payload-sha256.json').read_text(encoding='utf-8'))
    for name, expected in records.items():
        assert not name.endswith('.dpapi') and not name.startswith(('runtime/','.env')), name
        with (location / name).open('rb') as stream:
            assert file_digest(stream, 'sha256').hexdigest() == expected, name
    return len(records)


def until(test, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(.2)
    raise RuntimeError('Condition did not become true before the deadline')


@contextmanager
def started(location, local_app_data):
    # Use only system executables on PATH. The launcher uses the packaged runtimes.
    windows = Path(os.environ['SystemRoot'])
    env = dict(os.environ, PATH=str(windows/'System32'), LOCALAPPDATA=str(local_app_data))
    env.pop('ELECTRON_RUN_AS_NODE', None)
    with subprocess.Popen([str(windows/'System32/cmd.exe'), '/d', '/c', 'call', str(location/'Launch.cmd')],
                          cwd=location, env=env, stdout=subprocess.PIPE, text=True, encoding='utf-8',
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        def stop_tree():
            if process.poll() is None:
                subprocess.run([str(windows/'System32/taskkill.exe'),'/PID',str(process.pid),'/T','/F'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW)

        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(process.stdout.readline)
                try:
                    line = first.result(timeout=30)
                except TimeoutError:
                    stop_tree()
                    raise
            match = re.fullmatch(r'LOCAL CSV BOT READY: (http://127\.0\.0\.1:\d+)/\s*', line)
            assert match, 'No packaged service receipt'
            origin = match[1]
            opener = build_opener(ProxyHandler({}))
            def request(path, body=None, token=None):
                headers = {} if body is None else {'Origin':origin,'Content-Type':'application/json','X-Local-Token':token}
                data = None if body is None else json.dumps(body).encode()
                with opener.open(Request(origin+path,data=data,headers=headers),timeout=10) as response:
                    return response.read()
            def service_ready():
                try:return json.loads(request('/api/status'))['workspace']['running']
                except OSError:return False
            until(service_ready, 45)
            status = json.loads(request('/api/status'))
            assert status['version']=='0.12.0' and not status['execution_enabled'] and not status['network_feed']
            page = request('/')
            assert b'SNIPER PRO' in page and b'Lamhaddass' in page
            token = re.search(rb'name="local-token" content="([a-f0-9]{64})"',page)[1].decode()
            try:
                yield request, token
            finally:
                request('/api/shutdown', {}, token)
                assert process.wait(timeout=15)==0
        finally:
            stop_tree()


def smoke(installer):
    if registered_path() is not None:
        raise RuntimeError('An existing Integration install is registered')
    with TemporaryDirectory(prefix='sniper-install-test-') as directory:
        root = Path(directory).resolve()
        app, local_data = root/'Program Files Test', root/'Local Data Test'
        def install():
            command = subprocess.list2cmdline([str(installer), '/S'])+' /D='+str(app)
            subprocess.run(command,executable=str(installer),check=True,timeout=150,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            assert registered_path()==app
            return verify_payload(app)
        try:
            count = install()
            prefs = {'language':'en','theme':'light'}
            python = subprocess.check_output([str(app/'python/python.exe'), '-B', '-c',
                "from localbot.signal_presentation import pillow_image_status; print(pillow_image_status())"],cwd=app,text=True)
            assert python.strip()=='available'
            with started(app,local_data) as (request, token):
                assert json.loads(request('/api/ui/preferences',prefs,token))==prefs
            (app/'localbot/assets/style.css').unlink()
            assert install()==count
            with started(app,local_data) as (request, _):
                assert json.loads(request('/api/ui/preferences'))==prefs
        finally:
            if registered_path()==app:
                subprocess.run([str(app/'Uninstall.exe'),'/S'],check=True,timeout=150,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                until(lambda: registered_path() is None and not (app/'Launch.cmd').exists(), 20)
        assert not (app/'Uninstall.exe').exists()
        assert not (app/'desktop/runtime/electron.exe').exists()
        stored=local_data/'SNIPER PRO Desktop/data/ui-preferences.json'
        assert json.loads(stored.read_text(encoding='utf-8'))==prefs
    return {'payload_files_verified':count,'clean_app_directories':True,'startup':True,
            'repair_and_restart':True,'uninstall':True,'user_data_preserved':True}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('installer',type=Path)
    print(json.dumps(smoke(parser.parse_args().installer.resolve()),indent=2))
