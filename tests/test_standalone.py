"""The Raspberry Pi OS (standalone) code paths, and that Home Assistant OS behavior is unchanged."""

import json
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'wayland-kiosk'
PI = ROOT / 'pi'
sys.path.insert(0, str(APP))
from security_config import effective_ha_url, validate_options


def platform(name):
    return patch.dict(os.environ, {'KIOSK_PLATFORM': name})


class StandaloneUrlTests(unittest.TestCase):
    def test_haos_default_is_unchanged_without_the_variable(self):
        with patch.dict(os.environ):
            os.environ.pop('KIOSK_PLATFORM', None)
            self.assertEqual(effective_ha_url({}), 'http://homeassistant:8123')
            self.assertEqual(effective_ha_url({'ha_url': 'http://127.0.0.1:8123'}), 'http://homeassistant:8123')

    def test_standalone_has_no_default_url(self):
        with platform('pi'):
            for options in ({}, {'ha_url': ''}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    effective_ha_url(options)

    def test_standalone_loopback_is_this_host_not_the_supervisor_name(self):
        with platform('pi'):
            self.assertEqual(effective_ha_url({'ha_url': 'http://127.0.0.1:8123'}), 'http://127.0.0.1:8123')
            self.assertEqual(effective_ha_url({'ha_url': 'https://localhost:8123'}), 'https://localhost:8123')

    def test_standalone_still_enforces_url_rules(self):
        with platform('pi'):
            with self.assertRaises(ValueError):
                effective_ha_url({'ha_url': 'http://ha.example:8123', 'allow_http': False})
            with self.assertRaises(ValueError):
                effective_ha_url({'ha_url': 'file:///etc/passwd'})


class PiPackagingTests(unittest.TestCase):
    def test_example_options_pass_validation(self):
        options = json.loads((PI / 'options.example.json').read_text(encoding='utf-8'))
        with platform('pi'):
            self.assertIs(validate_options(options), options)

    def test_example_options_only_use_keys_the_app_schema_knows(self):
        schema = (APP / 'config.yaml').read_text(encoding='utf-8').split('\nschema:\n', 1)[1]
        known = set(re.findall(r'^  (\w+):', schema, re.MULTILINE))
        options = json.loads((PI / 'options.example.json').read_text(encoding='utf-8'))
        self.assertEqual(set(options) - known, set())

    def test_unit_environment_is_read_by_the_app(self):
        unit = (PI / 'ha-kiosk.service').read_text(encoding='utf-8')
        names = set(re.findall(r'^Environment=(KIOSK_\w+)=', unit, re.MULTILINE))
        self.assertTrue(names)
        sources = ''.join(path.read_text(encoding='utf-8') for path in APP.iterdir() if path.suffix in ('.py', '.sh'))
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(name, sources)

    def test_installer_copies_every_helper_the_scripts_call(self):
        # install.sh copies run.sh, launch-browser.sh and *.py; anything else
        # run.sh reaches under APP_DIR would be missing on the Pi.
        run_sh = (APP / 'run.sh').read_text(encoding='utf-8')
        for name in set(re.findall(r'\$APP_DIR/([\w.-]+)', run_sh)):
            with self.subTest(name=name):
                self.assertTrue((APP / name).is_file())
                self.assertTrue(name.endswith('.py') or name in ('run.sh', 'launch-browser.sh'))


if __name__ == '__main__':
    unittest.main()
