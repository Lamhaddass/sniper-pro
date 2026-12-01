"""Launch only the bundled isolated desktop workspace, never arbitrary programs."""

import os
from pathlib import Path
import subprocess
import sys
from threading import Lock


class WorkspaceManager:
    def __init__(self,data_root,project_root=None):
        self.project=Path(project_root or Path(__file__).resolve().parents[1]).resolve()
        self.data_root=Path(data_root).resolve()/'workspace'
        self.process=None
        self.lock=Lock()

    def executable(self):
        if sys.platform=='win32':
            filename='electron.exe'
        elif sys.platform.startswith('linux'):
            filename='electron'
        else:
            return None
        for relative in ('desktop/runtime','desktop/node_modules/electron/dist'):
            candidate=self.project/relative/filename
            if candidate.is_file() and (sys.platform=='win32' or os.access(candidate,os.X_OK)):
                return candidate
        return None

    def status(self):
        return {'available':self.executable() is not None,'running':self.process is not None and self.process.poll() is None,
                'chart_reading':'passive_receiver_requires_matching_observed_chart','indicator_control':'explicit_request_only_unverified_on_quotex',
                'automatic_vision_analysis':False,'execution_enabled':False}

    def open(self,port):
        if type(port) is not int or not 1<=port<=65535:
            raise ValueError('invalid_port')
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return {'status':'already_running',**self.status()}
            executable=self.executable()
            if executable is None:
                return {'status':'desktop_runtime_missing',**self.status()}
            self.data_root.mkdir(parents=True,exist_ok=True)
            environment=os.environ.copy()
            environment.pop('ELECTRON_RUN_AS_NODE',None)
            command=[str(executable),str(self.project/'desktop'),f'--bot-origin=http://127.0.0.1:{port}',f'--workspace-data={self.data_root}']
            self.process=subprocess.Popen(command,cwd=self.project,env=environment,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            return {'status':'launched',**self.status()}

    def close(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
                self.process.wait(timeout=5)
