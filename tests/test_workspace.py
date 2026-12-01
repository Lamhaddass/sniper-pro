"""Workspace launcher contract; no real account login or Quotex UI operations."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from localbot.workspace import WorkspaceManager


class WorkspaceLauncher(unittest.TestCase):
    def test_missing_runtime_is_reported_without_network_or_launch(self):
        with tempfile.TemporaryDirectory() as root,patch('localbot.workspace.subprocess.Popen') as launch:
            manager=WorkspaceManager(Path(root)/'data',root)
            self.assertFalse(manager.status()['available'])
            self.assertEqual(manager.open(8765)['status'],'desktop_runtime_missing')
            launch.assert_not_called()

    def test_launcher_uses_only_fixed_local_executable_and_no_password_arguments(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);binary=root/'desktop/runtime/electron.exe';binary.parent.mkdir(parents=True);binary.write_bytes(b'fixture')
            process=Mock();process.poll.return_value=None
            with (patch('localbot.workspace.sys.platform','win32'),
                  patch('localbot.workspace.subprocess.Popen',return_value=process) as launch):
                manager=WorkspaceManager(root/'data',root)
                result=manager.open(8765)
                self.assertEqual(result['status'],'launched')
                args=launch.call_args.args[0]
                self.assertEqual(args[0],str(binary))
                self.assertIn('--bot-origin=http://127.0.0.1:8765',args)
                self.assertNotIn('shell',launch.call_args.kwargs)
                self.assertFalse(result['execution_enabled'])
                self.assertFalse(result['automatic_vision_analysis'])
                self.assertEqual(manager.open(8765)['status'],'already_running')
                self.assertEqual(launch.call_count,1)

    def test_linux_launches_the_local_executable_and_ignores_windows_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            windows=root/'desktop/runtime/electron.exe'
            linux=root/'desktop/node_modules/electron/dist/electron'
            for path in (windows,linux):
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'fixture')
            with (patch('localbot.workspace.sys.platform','linux'),
                  patch('localbot.workspace.os.access',return_value=True) as access,
                  patch('localbot.workspace.subprocess.Popen') as launch):
                manager=WorkspaceManager(root/'data',root)
                self.assertEqual(manager.open(8765)['status'],'launched')
                self.assertEqual(launch.call_args.args[0][0],str(linux))
                self.assertEqual(access.call_args.args[0],linux)
                access.return_value=False
                self.assertIsNone(manager.executable())

    def test_port_is_validated_before_launch(self):
        with tempfile.TemporaryDirectory() as root:
            manager=WorkspaceManager(root,root)
            for port in (True,0,65536,'8765'):
                with self.subTest(port=port),self.assertRaises(ValueError):
                    manager.open(port)


if __name__=='__main__':
    unittest.main()
