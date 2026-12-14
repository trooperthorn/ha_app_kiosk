"""Root-only setup, then launch the desktop with a restricted environment."""

import grp
import os
import json
import shutil
from pathlib import Path
import pwd
import ssl
import subprocess
import sys

from security_config import DATA_DIR, OPTIONS_FILE, load_options, validate_options

HOME = DATA_DIR / 'browser-home'
PROFILE = DATA_DIR / 'chromium-profile'


def kiosk_environment():
    """KIOSK_* variables carry the path overrides every helper must share."""
    return {k: v for k, v in os.environ.items() if k.startswith('KIOSK_')}


def own_directory(path, uid, gid, mode=0o700):
    """chown and chmod one directory through a descriptor, never a symlink.

    O_NOFOLLOW makes the open fail on a symlink, and the change is applied to
    the directory that was opened, so swapping the path for a link between a
    check and the chown cannot redirect root's write.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError(f'Refusing {path}: not a plain directory ({error.strerror})') from error
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def chown_tree(base, uid, gid):
    """Give everything under base to uid:gid without following any link.

    os.fwalk keeps a descriptor for each directory and lchown-style calls are
    made relative to it, so a directory replaced by a symlink mid-walk is not
    traversed.
    """
    for _, dirs, files, dir_fd in os.fwalk(base, follow_symlinks=False):
        for name in dirs + files:
            os.chown(name, uid, gid, dir_fd=dir_fd, follow_symlinks=False)


def prepare():
    options = validate_options(load_options())
    OPTIONS_FILE.chmod(0o600)
    user = pwd.getpwnam('kiosk')
    for path in (HOME, PROFILE, Path('/tmp/xdg')):  # nosec B108  # /tmp is private (container, or PrivateTmp on the Pi); own_directory opens it with O_NOFOLLOW
        path.mkdir(parents=True, exist_ok=True)
        own_directory(path, user.pw_uid, user.pw_gid)
    for base in (HOME, PROFILE):
        chown_tree(base, user.pw_uid, user.pw_gid)

    # Configure trust as the browser user, not as root over writable paths.
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), 'trust'],
        user=user.pw_uid, group=user.pw_gid, extra_groups=[],
        input=options.get('self_signed_certificate', '') if options.get('allow_self_signed', False) else '',
        text=True, check=True, env={**kiosk_environment(), 'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': str(HOME), 'PYTHONDONTWRITEBYTECODE': '1'},
    )
    return result.returncode


def trust():
    pem = sys.stdin.read()
    prefs = PROFILE / 'Default/Preferences'
    if prefs.exists():
        data = json.loads(prefs.read_text(encoding='utf-8'))
        data.setdefault('profile', {}).update(exit_type='Normal', exited_cleanly=True)
        data.setdefault('session', {})['restore_on_startup'] = 5
        data.setdefault('partition', {})['per_host_zoom_levels'] = {}
        prefs.write_text(json.dumps(data), encoding='utf-8')
    sessions = PROFILE / 'Default/Sessions'
    if sessions.is_symlink():
        sessions.unlink()
    elif sessions.exists():
        shutil.rmtree(sessions)

    db = HOME / '.pki/nssdb'
    db.mkdir(parents=True, exist_ok=True)
    cert = HOME / 'local-trust.pem'
    if not (db / 'cert9.db').exists():
        subprocess.run(['certutil', '-N', '--empty-password', '-d', f'sql:{db}'], check=True)
    # Remove the previous explicitly trusted cert when disabled or replaced.
    existing = subprocess.run(['certutil', '-L', '-d', f'sql:{db}', '-n', 'kiosk-local'], capture_output=True)
    if existing.returncode == 0:
        subprocess.run(['certutil', '-D', '-d', f'sql:{db}', '-n', 'kiosk-local'], check=True)
    cert.unlink(missing_ok=True)
    if pem:
        if pem.count('-----BEGIN CERTIFICATE-----') != 1 or 'PRIVATE KEY' in pem:
            raise ValueError('Supply one public PEM certificate, never a private key')
        ssl.PEM_cert_to_DER_cert(pem.strip())
        cert.write_text(pem, encoding='ascii')
        subprocess.run(['openssl', 'x509', '-in', str(cert), '-checkend', '0', '-noout'], check=True)
        subprocess.run(['certutil', '-A', '-d', f'sql:{db}', '-n', 'kiosk-local', '-t', 'C,,', '-i', str(cert)], check=True)


def drop_privileges(groups=()):
    """Become the kiosk user permanently, keeping only the given extra groups.

    Must be called as root. Verifies afterwards that no root uid or gid is
    left in the real, effective or saved set, so a failed drop never runs on.
    """
    user = pwd.getpwnam('kiosk')
    os.setgroups(sorted({user.pw_gid, *groups}))
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    if 0 in os.getresuid() or 0 in os.getresgid():
        raise RuntimeError('Privilege drop to kiosk did not take effect')
    return user


def launch(command):
    user = pwd.getpwnam('kiosk')
    options = load_options()
    # Add only selected render-node groups; seatd brokers compositor devices.
    groups = {user.pw_gid}
    for path in options.get('gpu_devices', ['/dev/dri/card0', '/dev/dri/renderD128']):
        if path.startswith('/dev/dri/') and Path(path).exists():
            groups.add(Path(path).stat().st_gid)
    # A standalone host has no Supervisor audio socket; Chromium opens ALSA
    # directly and needs the device group named here (pi/ha-kiosk.service).
    for name in filter(None, os.environ.get('KIOSK_EXTRA_GROUPS', '').split(',')):
        try:
            groups.add(grp.getgrnam(name.strip()).gr_gid)
        except KeyError:
            print(f'KIOSK_EXTRA_GROUPS names unknown group {name!r}; ignored.', file=sys.stderr)
    env = {k: v for k, v in os.environ.items() if k.startswith('KIOSK_') or k in {
        'PATH', 'TZ', 'XDG_RUNTIME_DIR', 'LIBSEAT_BACKEND', 'SEATD_SOCK',
        'SEATD_VTBOUND', 'WLR_BACKENDS', 'WLR_DRM_NO_ATOMIC', 'CAGE_TOUCH_OUTPUT', 'CHROME_DESKTOP',
        # Set only for helpers started after the compositor (swayidle), which
        # must reach Cage's socket; Cage sets its own for the browser.
        'WAYLAND_DISPLAY',
    }}
    env.update(HOME=str(HOME), USER='kiosk', LOGNAME='kiosk',
               PYTHONDONTWRITEBYTECODE='1', FONTCONFIG_PATH='/etc/fonts', FONTCONFIG_FILE='/etc/fonts/fonts.conf',
               XDG_CACHE_HOME=str(HOME / '.cache'))
    if options.get('audio_enabled', True):
        env.update({k: v for k, v in os.environ.items() if k.startswith('PULSE_')})
    else:
        env['PULSE_SERVER'] = 'unix:/tmp/kiosk-audio-disabled'
    drop_privileges(groups)
    os.execvpe(command[0], command, env)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'trust':
        trust()
    elif len(sys.argv) > 1 and sys.argv[1] == 'launch':
        launch(sys.argv[2:])
    else:
        prepare()
