"""Privilege drop, API exposure on standalone hosts, DevTools port guard and
background task supervision."""

import asyncio
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'wayland-kiosk'
PI = ROOT / 'pi'
sys.path.insert(0, str(APP))


def load_server():
    spec = importlib.util.spec_from_file_location('hardening_server', APP / 'rest_server.py')
    module = importlib.util.module_from_spec(spec)
    with patch('security_config.load_options', return_value={}):
        spec.loader.exec_module(module)
    return module


class ApiExposureTests(unittest.TestCase):
    def setUp(self):
        self.server = load_server()

    def bind(self, platform, configured=None):
        env = {'KIOSK_PLATFORM': platform}
        if configured:
            env['KIOSK_API_BIND'] = configured
        with patch.dict(os.environ, env):
            if not configured:
                os.environ.pop('KIOSK_API_BIND', None)
            return self.server.api_bind_address()

    def test_container_keeps_listening_on_the_bridge(self):
        self.assertEqual(self.bind('haos'), '0.0.0.0')

    def test_standalone_defaults_to_loopback(self):
        self.assertEqual(self.bind('pi'), '127.0.0.1')

    def test_explicit_bind_wins(self):
        self.assertEqual(self.bind('pi', '192.0.2.10'), '192.0.2.10')

    def test_tls_needs_both_files_or_neither(self):
        with patch.dict(os.environ):
            os.environ.pop('KIOSK_API_TLS_CERT', None)
            os.environ.pop('KIOSK_API_TLS_KEY', None)
            self.assertIsNone(self.server.api_ssl_context())
        for name in ('KIOSK_API_TLS_CERT', 'KIOSK_API_TLS_KEY'):
            with self.subTest(only=name), patch.dict(os.environ, {name: '/nonexistent'}):
                other = 'KIOSK_API_TLS_KEY' if name == 'KIOSK_API_TLS_CERT' else 'KIOSK_API_TLS_CERT'
                os.environ.pop(other, None)
                with self.assertRaises(ValueError):
                    self.server.api_ssl_context()

    def test_loopback_detection(self):
        for address in ('127.0.0.1', '127.0.1.1', '::1', 'localhost'):
            self.assertTrue(self.server.is_loopback(address))
        for address in ('0.0.0.0', '192.0.2.10', '::'):
            self.assertFalse(self.server.is_loopback(address))


class SupervisionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = load_server()

    async def test_failing_task_is_logged_and_restarted(self):
        runs = []

        async def flaky():
            runs.append(1)
            if len(runs) < 3:
                raise RuntimeError('boom')

        with self.assertLogs(level='ERROR') as logs:
            task = self.server.start_supervised('flaky', flaky, restart_delay=0)
            self.assertIn(task, self.server.BACKGROUND_TASKS)
            await asyncio.wait_for(task, timeout=5)
        self.assertEqual(len(runs), 3)
        self.assertEqual(sum('flaky failed' in line for line in logs.output), 2)
        await asyncio.sleep(0)
        self.assertNotIn(task, self.server.BACKGROUND_TASKS)

    async def test_normal_return_is_not_restarted(self):
        runs = []

        async def once():
            runs.append(1)

        await asyncio.wait_for(self.server.start_supervised('once', once, restart_delay=0), timeout=5)
        self.assertEqual(runs, [1])

    async def test_cancellation_is_not_swallowed(self):
        task = self.server.start_supervised('forever', lambda: asyncio.sleep(3600), restart_delay=0)
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task


@unittest.skipUnless(sys.platform.startswith('linux'), 'pwd/grp and setresuid are POSIX-only')
class PrivilegeDropTests(unittest.TestCase):
    def test_drop_sets_groups_then_gid_then_uid_and_verifies(self):
        import prepare_runtime
        user = type('User', (), {'pw_uid': 1000, 'pw_gid': 1000})()
        calls = []
        with patch.object(prepare_runtime.pwd, 'getpwnam', return_value=user), \
                patch.object(prepare_runtime.os, 'setgroups', side_effect=lambda g: calls.append(('groups', g))), \
                patch.object(prepare_runtime.os, 'setgid', side_effect=lambda g: calls.append(('gid', g))), \
                patch.object(prepare_runtime.os, 'setuid', side_effect=lambda u: calls.append(('uid', u))), \
                patch.object(prepare_runtime.os, 'getresuid', return_value=(1000, 1000, 1000)), \
                patch.object(prepare_runtime.os, 'getresgid', return_value=(1000, 1000, 1000)):
            prepare_runtime.drop_privileges({44})
        self.assertEqual(calls, [('groups', [44, 1000]), ('gid', 1000), ('uid', 1000)])

    def test_drop_that_leaves_root_raises(self):
        import prepare_runtime
        user = type('User', (), {'pw_uid': 1000, 'pw_gid': 1000})()
        with patch.object(prepare_runtime.pwd, 'getpwnam', return_value=user), \
                patch.object(prepare_runtime.os, 'setgroups'), \
                patch.object(prepare_runtime.os, 'setgid'), \
                patch.object(prepare_runtime.os, 'setuid'), \
                patch.object(prepare_runtime.os, 'getresuid', return_value=(1000, 1000, 0)), \
                patch.object(prepare_runtime.os, 'getresgid', return_value=(1000, 1000, 1000)):
            with self.assertRaises(RuntimeError):
                prepare_runtime.drop_privileges()


class ScriptGuardTests(unittest.TestCase):
    def test_server_drops_privileges_before_serving(self):
        source = (APP / 'rest_server.py').read_text(encoding='utf-8')
        run = source.split('def run():', 1)[1]
        self.assertLess(run.index('drop_privileges()'), run.index('asyncio.run(main('))

    def test_standalone_devtools_guard_precedes_api_and_browser(self):
        run_sh = (APP / 'run.sh').read_text(encoding='utf-8')
        guard = run_sh.index('table inet ha_kiosk_cdp {')
        self.assertIn('tcp dport 9222 meta skuid != { 0, ${kiosk_uid} } reject', run_sh)
        self.assertLess(guard, run_sh.index('exec python3 "$APP_DIR/rest_server.py"'))
        self.assertLess(guard, run_sh.index('launch-browser.sh"'))
        self.assertIn('bashio::log.fatal "Could not install the nftables rule', run_sh)

    def test_static_swayidle_runs_as_kiosk(self):
        run_sh = (APP / 'run.sh').read_text(encoding='utf-8')
        self.assertIn('prepare_runtime.py" launch swayidle', run_sh)
        self.assertNotIn('exec swayidle', run_sh)

    def test_installer_provides_and_removes_the_guard(self):
        install = (PI / 'install.sh').read_text(encoding='utf-8')
        self.assertIn(' nftables ', install)
        self.assertIn('nft delete table inet ha_kiosk_cdp', install)


if __name__ == '__main__':
    unittest.main()
