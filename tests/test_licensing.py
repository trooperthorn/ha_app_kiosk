"""The licence and notices ship with the app.

Supervisor builds the app from `wayland-kiosk/`, and the built image holds a
patched Cage binary, so LICENSE, NOTICE.md and Cage's MIT notice must be in
that folder and in the image, not only at the repository root. The Raspberry
Pi installer copies the program files to /opt/ha-kiosk, so it copies LICENSE
and NOTICE.md there too. These checks catch a copy that drifts from the root
file or a notice that stops being installed.
"""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'wayland-kiosk'


class LicenceFileTests(unittest.TestCase):
    def test_root_licence_is_apache_2(self):
        text = (ROOT / 'LICENSE').read_text(encoding='utf-8')
        self.assertTrue(text.lstrip().startswith('Apache License'))
        self.assertIn('Version 2.0, January 2004', text)

    def test_app_folder_copies_match_the_root(self):
        for name in ('LICENSE', 'NOTICE.md'):
            with self.subTest(name=name):
                self.assertEqual((APP / name).read_bytes(), (ROOT / name).read_bytes(),
                                 f'wayland-kiosk/{name} differs from the root {name}')

    def test_notice_names_the_holder_and_every_third_party_notice_exists(self):
        notice = (ROOT / 'NOTICE.md').read_text(encoding='utf-8')
        self.assertIn('Copyright 2026 trooperthorn', notice)
        for relative in ('licenses/LICENSE.ui-lovelace-minimalist', 'wayland-kiosk/LICENSE.cage'):
            with self.subTest(path=relative):
                self.assertIn(f'`{relative}`', notice)
                self.assertTrue((ROOT / relative).read_text(encoding='utf-8').strip())

    def test_derived_files_point_at_their_notices(self):
        theme = (ROOT / 'display-kiosk.yaml').read_text(encoding='utf-8')
        self.assertIn('licenses/LICENSE.ui-lovelace-minimalist', theme.split('---', 1)[0])
        patch = (APP / 'cage-map-unassigned-input.patch').read_text(encoding='utf-8')
        self.assertIn('LICENSE.cage', patch.split('diff --git', 1)[0])


class ImageNoticeTests(unittest.TestCase):
    def test_image_copies_the_licence_and_notices(self):
        dockerfile = (APP / 'Dockerfile').read_text(encoding='utf-8')
        match = re.search(r'^COPY (.+) /usr/share/doc/ha_app_kiosk/$', dockerfile, re.MULTILINE)
        self.assertIsNotNone(match, 'Dockerfile no longer copies the notices into the image')
        copied = match.group(1).split()
        self.assertEqual(set(copied), {'LICENSE', 'NOTICE.md', 'LICENSE.cage'})
        for name in copied:
            self.assertTrue((APP / name).is_file(), f'{name} is not in the build context')

    def test_pi_installer_copies_the_licence_and_notice(self):
        installer = (ROOT / 'pi' / 'install.sh').read_text(encoding='utf-8')
        self.assertIn('install -m 0644 "$APP_SRC/LICENSE" "$APP_SRC/NOTICE.md" "$PREFIX/"', installer)

    def test_image_declares_its_licence(self):
        dockerfile = (APP / 'Dockerfile').read_text(encoding='utf-8')
        self.assertIn('org.opencontainers.image.licenses="Apache-2.0"', dockerfile)


if __name__ == '__main__':
    unittest.main()
