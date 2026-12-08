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


class InputValidationTests(unittest.TestCase):
    def setUp(self):
        self.server = load_server()

    def test_blank_timeout(self):
        for value in (None, 0, 1, 600, 86400):
            self.assertTrue(self.server.valid_blank_timeout(value), value)
        for value in (True, False, -1, 86401, 1.5, '60', [], {}):
            self.assertFalse(self.server.valid_blank_timeout(value), value)

    def test_wlr_randr_accepts_display_configuration(self):
        parse = self.server.wlr_randr_arguments
        self.assertEqual(parse('--output HDMI-A-1 --mode 1920x1080@60Hz --pos 0,0 --scale 1.5'),
                         ['--output', 'HDMI-A-1', '--mode', '1920x1080@60Hz', '--pos', '0,0', '--scale', '1.5'])
        self.assertEqual(parse('--output DP-1 --transform 270'), ['--output', 'DP-1', '--transform', '270'])
        self.assertEqual(parse('--json'), ['--json'])

    def test_wlr_randr_refuses_everything_else(self):
        parse = self.server.wlr_randr_arguments
        for value in (None, 42, ['--on'], '--output "unterminated', '--help', '--output DP-1 --bogus',
                      '--output $(reboot)', '--output a;b', '--output /etc/passwd', 'x' * 257):
            self.assertIsNone(parse(value), value)


class HealthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer
        spec = importlib.util.spec_from_file_location('health_server', APP / 'rest_server.py')
        self.server = importlib.util.module_from_spec(spec)
        with patch('security_config.load_options', return_value={'control_api_enabled': True, 'api_token': 'a' * 32}):
            spec.loader.exec_module(self.server)
        self.server.RUNTIME_STATE['last_crash'] = {'url': 'http://homeassistant:8123/lovelace/secret'}
        app = web.Application()
        app.router.add_get('/api/health', self.server.health_handler)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_last_crash_needs_the_token(self):
        body = await (await self.client.get('/api/health')).json()
        self.assertNotIn('last_crash', body)
        self.assertIn('renderer_crashes', body)
        wrong = await (await self.client.get('/api/health', headers={'Authorization': 'Bearer ' + 'b' * 32})).json()
        self.assertNotIn('last_crash', wrong)
        right = await (await self.client.get('/api/health', headers={'Authorization': 'Bearer ' + 'a' * 32})).json()
        self.assertEqual(right['last_crash']['url'], 'http://homeassistant:8123/lovelace/secret')


class CgroupTests(unittest.TestCase):
    def test_memory_events_follow_the_service_cgroup(self):
        import crash_monitor
        from unittest.mock import mock_open
        with patch('builtins.open', mock_open(read_data='0::/system.slice/ha-kiosk.service\n')):
            self.assertEqual(crash_monitor.cgroup_dir(), '/sys/fs/cgroup/system.slice/ha-kiosk.service')
        with patch('builtins.open', mock_open(read_data='0::/\n')):
            self.assertEqual(crash_monitor.cgroup_dir(), '/sys/fs/cgroup')


@unittest.skipUnless(sys.platform.startswith('linux'), 'O_NOFOLLOW/fwalk behavior is POSIX-only')
class OwnershipTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(__import__('shutil').rmtree, self.root)

    def test_symlinked_directory_is_refused(self):
        import prepare_runtime
        target = self.root / 'target'
        target.mkdir()
        link = self.root / 'link'
        link.symlink_to(target)
        with self.assertRaises(ValueError):
            prepare_runtime.own_directory(link, os.getuid(), os.getgid())

    def test_tree_walk_does_not_follow_links(self):
        import prepare_runtime
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'victim').write_text('x')
        tree = self.root / 'tree'
        (tree / 'sub').mkdir(parents=True)
        (tree / 'sub' / 'file').write_text('x')
        (tree / 'escape').symlink_to(outside)
        seen = []
        real_chown = os.chown

        def record(name, uid, gid, *, dir_fd=None, follow_symlinks=True):
            seen.append((name, follow_symlinks))
            return real_chown(name, uid, gid, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

        with patch.object(prepare_runtime.os, 'chown', side_effect=record):
            prepare_runtime.chown_tree(tree, os.getuid(), os.getgid())
        names = {name for name, _ in seen}
        self.assertEqual(names, {'sub', 'escape', 'file'})
        self.assertTrue(all(follow is False for _, follow in seen))
        self.assertNotIn('victim', names)


@unittest.skipUnless(sys.platform.startswith('linux'), 'runs bash')
class RunShOptionTests(unittest.TestCase):
    def read(self, options, *queries):
        import json
        import subprocess
        import tempfile
        run_sh = (APP / 'run.sh').read_text(encoding='utf-8')
        start = run_sh.index('eval "$(python3 - "$OPTIONS_FILE"')
        end = run_sh.index('\n}\n', run_sh.index('read_option() {')) + 3
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as handle:
            json.dump(options, handle)
        self.addCleanup(os.unlink, handle.name)
        script = 'set -euo pipefail\nOPTIONS_FILE="$1"\n' + run_sh[start:end] + ''.join(
            f'read_option {key} {fallback}\n' for key, fallback in queries)
        result = subprocess.run(['bash', '-c', script, 'bash', handle.name],
                                capture_output=True, text=True, check=True)
        return result.stdout.splitlines()

    def test_values_match_the_old_per_key_reader(self):
        options = {'dark_mode': False, 'browser_refresh': 12000, 'login_delay': 10.5,
                   'ha_dashboard': "it's $(touch /tmp/pwned) `x`", 'time_zone': None,
                   'gpu_devices': ['/dev/dri/card0'], 'empty': ''}
        self.assertEqual(
            self.read(options, ('dark_mode', 'true'), ('browser_refresh', '0'), ('login_delay', '1'),
                      ('ha_dashboard', 'lovelace'), ('time_zone', 'UTC'), ('gpu_devices', 'none'),
                      ('missing', 'fallback'), ('empty', 'fallback')),
            ['false', '12000', '10.5', "it's $(touch /tmp/pwned) `x`", 'UTC', 'none', 'fallback', ''])

    def test_unreadable_options_fall_back(self):
        import subprocess
        run_sh = (APP / 'run.sh').read_text(encoding='utf-8')
        start = run_sh.index('eval "$(python3 - "$OPTIONS_FILE"')
        end = run_sh.index('\n}\n', run_sh.index('read_option() {')) + 3
        script = 'set -euo pipefail\nOPTIONS_FILE=/nonexistent/options.json\n' + run_sh[start:end] + 'read_option dark_mode true\n'
        self.assertEqual(subprocess.run(['bash', '-c', script], capture_output=True, text=True,
                                        check=True).stdout, 'true\n')


class ServiceUnitTests(unittest.TestCase):
    def test_hardening_present_and_device_breaking_settings_absent(self):
        unit = (PI / 'ha-kiosk.service').read_text(encoding='utf-8')
        directives = {line.split('=', 1)[0] for line in unit.splitlines()
                      if '=' in line and not line.startswith('#')}
        for name in ('ProtectKernelModules', 'ProtectKernelLogs', 'ProtectControlGroups',
                     'LockPersonality', 'RestrictSUIDSGID', 'RestrictAddressFamilies'):
            self.assertIn(name, directives)
        for name in ('PrivateDevices', 'DeviceAllow', 'ProtectClock', 'ProtectKernelTunables',
                     'RestrictNamespaces', 'MemoryDenyWriteExecute', 'NoNewPrivileges'):
            self.assertNotIn(name, directives)


class FreezeWatcherIdleTests(unittest.IsolatedAsyncioTestCase):
    def load(self, screen_timeout):
        env = {'KIOSK_OUTPUT': 'HDMI-A-1'}
        if screen_timeout is not None:
            env['KIOSK_SCREEN_TIMEOUT'] = screen_timeout
        with patch.dict(os.environ, env):
            if screen_timeout is None:
                os.environ.pop('KIOSK_SCREEN_TIMEOUT', None)
            return load_server()

    def test_static_blanking_from_environment(self):
        self.assertFalse(self.load('0').BLANKING['possible'])
        self.assertTrue(self.load('300').BLANKING['possible'])
        # Unknown means keep polling, the old behavior.
        self.assertTrue(self.load(None).BLANKING['possible'])
        self.assertTrue(self.load('abc').BLANKING['possible'])

    async def test_idles_after_one_poll_and_wakes_on_a_display_command(self):
        from unittest.mock import AsyncMock
        server = self.load('0')
        polls = []

        async def query():
            polls.append(1)
            return True

        server.query_display_on = query
        server.cdp_page_command = AsyncMock(return_value={'success': True})
        server.DISPLAY_POLL_INTERVAL = 0
        watcher = asyncio.create_task(server.display_freeze_watcher())
        for _ in range(20):
            await asyncio.sleep(0)
        self.assertEqual(len(polls), 1, 'kept polling with nothing able to blank')
        server.note_blanking_possible()
        for _ in range(20):
            await asyncio.sleep(0)
        watcher.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await watcher
        self.assertGreater(len(polls), 2, 'did not resume polling after wake')

    async def test_keeps_polling_while_static_swayidle_can_blank(self):
        server = self.load('300')
        polls = []

        async def query():
            polls.append(1)
            return True

        server.query_display_on = query
        server.DISPLAY_POLL_INTERVAL = 0
        watcher = asyncio.create_task(server.display_freeze_watcher())
        for _ in range(20):
            await asyncio.sleep(0)
        watcher.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await watcher
        self.assertGreater(len(polls), 2)


class ChromiumRssTests(unittest.TestCase):
    def test_sums_only_chromium_processes_from_comm_and_statm(self):
        from unittest.mock import mock_open
        server = load_server()
        files = {
            '/proc/10/comm': b'chromium\n', '/proc/10/statm': b'5000 300 100 1 0 200 0\n',
            '/proc/11/comm': b'chrome\n', '/proc/11/statm': b'5000 200 100 1 0 200 0\n',
            '/proc/12/comm': b'python3\n', '/proc/12/statm': b'9999 9999 1 1 0 1 0\n',
            '/proc/13/comm': b'chromium\n',  # exited between the two reads
        }

        def fake_open(path, mode='r', *args, **kwargs):
            if path not in files:
                raise FileNotFoundError(path)
            return mock_open(read_data=files[path])()

        with patch.object(server.os, 'listdir', return_value=['10', '11', '12', '13', 'self']), \
                patch('builtins.open', side_effect=fake_open):
            self.assertEqual(server.chromium_rss(), (500 * server.PAGE_SIZE, 2))
        with patch.object(server.os, 'listdir', return_value=['12']), \
                patch('builtins.open', side_effect=fake_open):
            self.assertEqual(server.chromium_rss(), (None, 0))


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
