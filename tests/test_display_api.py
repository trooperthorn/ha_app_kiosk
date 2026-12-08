"""Control API dispatch and the display power commands.

These tests pin what clients of the control API can observe: which fields
are required or validated before a handler runs, the keys of each response,
and the exact wlr-randr, killall and swayidle commands each request runs.
Error and log wording is deliberately not pinned, because no client parses
it; only the presence of an error string and the field it names are.
"""

import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

APP = Path(__file__).resolve().parents[1] / 'wayland-kiosk'
sys.path.insert(0, str(APP))

OUTPUT = 'HDMI-A-1'


def load_server():
    spec = importlib.util.spec_from_file_location('display_api_server', APP / 'rest_server.py')
    module = importlib.util.module_from_spec(spec)
    with patch('security_config.load_options', return_value={}):
        spec.loader.exec_module(module)
    return module


def ok(**extra):
    return {'success': True, 'stdout': '', 'stderr': '', **extra}


def failed():
    return {'success': False, 'stdout': '', 'stderr': 'boom'}


class DisplayApiTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server = load_server()
        self.server.KIOSK_OUTPUT = OUTPUT
        self.run = AsyncMock(return_value=ok())
        self.background = AsyncMock(return_value={'success': True, 'pid': 4242})
        self.server.execute_command = self.run
        self.server.start_background_command = self.background

    def commands(self):
        return [call.args[0] for call in self.run.await_args_list]

    def background_commands(self):
        return [call.args[0] for call in self.background.await_args_list]


class DispatchTests(DisplayApiTestCase):
    async def test_missing_required_field_is_refused_before_the_handler(self):
        result = await self.server.ROUTES['wlr_randr']({'command': 'wlr_randr'})
        self.assertFalse(result['success'])
        self.assertIn('args', result['error'])
        self.run.assert_not_awaited()

    async def test_invalid_value_is_refused_and_names_the_field(self):
        for value in ('60', True, -1, 86401, 1.5):
            with self.subTest(value=value):
                result = await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': value})
                self.assertFalse(result['success'])
                self.assertIn('timeout', result['error'])
        self.run.assert_not_awaited()
        self.background.assert_not_awaited()

    async def test_validator_is_skipped_when_the_optional_field_is_absent(self):
        result = await self.server.ROUTES['display_on']({'command': 'display_on'})
        self.assertTrue(result['success'])
        self.assertEqual(self.commands(), [['wlr-randr', '--output', OUTPUT, '--on']])

    async def test_valid_request_reaches_the_handler(self):
        result = await self.server.ROUTES['wlr_randr']({'command': 'wlr_randr', 'args': '--json'})
        self.assertTrue(result['success'])
        self.assertEqual(self.commands(), [['wlr-randr', '--json']])

    def test_every_command_name_is_routed(self):
        self.assertEqual(set(self.server.ROUTES), {
            'refresh_browser', 'is_display_on', 'screenshot', 'display_on',
            'display_off', 'wlr_randr', 'launch_url'})

    def test_decorated_handler_stays_directly_callable(self):
        self.assertTrue(callable(self.server.handle_display_on))
        self.assertIsNot(self.server.ROUTES['display_on'], self.server.handle_display_on)


class IsDisplayOnTests(DisplayApiTestCase):
    async def test_reports_on_and_off(self):
        for stdout, expected in (('HDMI-A-1 "Panel"\n  Enabled: yes\n', True),
                                 ('HDMI-A-1 "Panel"\n  Enabled: no\n', False)):
            with self.subTest(expected=expected):
                self.run.return_value = ok(stdout=stdout)
                result = await self.server.ROUTES['is_display_on']({'command': 'is_display_on'})
                self.assertEqual(result, {'success': True, 'display_on': expected})

    async def test_query_failure_is_an_error(self):
        self.run.return_value = failed()
        result = await self.server.ROUTES['is_display_on']({'command': 'is_display_on'})
        self.assertFalse(result['success'])
        self.assertIsInstance(result['error'], str)
        self.assertNotIn('display_on', result)


class DisplayOnTests(DisplayApiTestCase):
    async def test_without_an_output_nothing_runs(self):
        self.server.KIOSK_OUTPUT = ''
        result = await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 60})
        self.assertFalse(result['success'])
        self.assertIn('KIOSK_OUTPUT', result['error'])
        self.run.assert_not_awaited()
        self.background.assert_not_awaited()

    async def test_no_timeout_only_powers_on(self):
        result = await self.server.ROUTES['display_on']({'command': 'display_on'})
        self.assertEqual(self.commands(), [['wlr-randr', '--output', OUTPUT, '--on']])
        self.background.assert_not_awaited()
        self.assertEqual(result, {'success': True, 'results': [ok()]})

    async def test_zero_timeout_stops_blanking(self):
        result = await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 0})
        self.assertEqual(self.commands(), [
            ['wlr-randr', '--output', OUTPUT, '--on'],
            ['killall', 'swayidle'],
        ])
        self.background.assert_not_awaited()
        self.assertEqual(result, {'success': True, 'results': [ok(), ok()]})

    async def test_positive_timeout_replaces_swayidle(self):
        result = await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 300})
        self.assertEqual(self.commands(), [
            ['wlr-randr', '--output', OUTPUT, '--on'],
            ['killall', 'swayidle'],
        ])
        self.assertEqual(self.background_commands(), [[
            'swayidle', '-w', 'timeout', '300',
            f'wlr-randr --output {OUTPUT} --off',
            'resume', f'wlr-randr --output {OUTPUT} --on',
        ]])
        self.assertEqual(result, {
            'success': True,
            'results': [ok(), ok(), {'success': True, 'pid': 4242}],
        })

    async def test_any_failed_step_fails_the_request_and_later_steps_still_run(self):
        self.run.side_effect = [failed(), ok()]
        result = await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 300})
        self.assertFalse(result['success'])
        self.assertEqual(result['results'], [failed(), ok(), {'success': True, 'pid': 4242}])
        self.background.assert_awaited_once()

    async def test_killall_with_no_running_swayidle_reports_failure(self):
        # killall exits non-zero when no swayidle is running; the response
        # reports that step as failed rather than hiding it.
        self.run.side_effect = [ok(), failed()]
        result = await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 0})
        self.assertFalse(result['success'])
        self.assertEqual(result['results'], [ok(), failed()])


class DisplayOffTests(DisplayApiTestCase):
    async def test_without_an_output_nothing_runs(self):
        self.server.KIOSK_OUTPUT = ''
        result = await self.server.ROUTES['display_off']({'command': 'display_off'})
        self.assertFalse(result['success'])
        self.assertIn('KIOSK_OUTPUT', result['error'])
        self.run.assert_not_awaited()

    async def test_powers_off_and_reports_only_success(self):
        for outcome in (ok(), failed()):
            with self.subTest(success=outcome['success']):
                self.run.reset_mock()
                self.run.return_value = outcome
                result = await self.server.ROUTES['display_off']({'command': 'display_off'})
                self.assertEqual(self.commands(), [['wlr-randr', '--output', OUTPUT, '--off']])
                self.assertEqual(result, {'success': outcome['success']})



class BlankingWakeTests(DisplayApiTestCase):
    """Commands that can blank the output wake an idle freeze watcher."""

    def setUp(self):
        super().setUp()
        self.server.BLANKING['possible'] = False
        self.server.BLANKING['wake'].clear()

    def assert_woken(self, woken):
        self.assertIs(self.server.BLANKING['possible'], woken)
        self.assertIs(self.server.BLANKING['wake'].is_set(), woken)

    async def test_positive_timeout_wakes_the_watcher(self):
        await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 300})
        self.assert_woken(True)

    async def test_display_on_without_a_positive_timeout_does_not(self):
        for request in ({'command': 'display_on'}, {'command': 'display_on', 'timeout': 0}):
            with self.subTest(request=request):
                await self.server.ROUTES['display_on'](request)
                self.assert_woken(False)

    async def test_display_off_wakes_the_watcher(self):
        await self.server.ROUTES['display_off']({'command': 'display_off'})
        self.assert_woken(True)

    async def test_nothing_wakes_without_an_output(self):
        self.server.KIOSK_OUTPUT = ''
        await self.server.ROUTES['display_on']({'command': 'display_on', 'timeout': 300})
        await self.server.ROUTES['display_off']({'command': 'display_off'})
        self.assert_woken(False)

    async def test_wlr_randr_wakes_the_watcher(self):
        await self.server.ROUTES['wlr_randr']({'command': 'wlr_randr', 'args': '--json'})
        self.assert_woken(True)

if __name__ == '__main__':
    unittest.main()
