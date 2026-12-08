"""Generate browser restrictions independently of navigation lockdown."""

import ipaddress
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from security_config import load_options, normalize_allowed_origins, validate_url


def allowlist_entry(url):
    """Return the URLAllowlist pattern that matches only this URL's host.

    In Chromium's URL filter format a bare host name matches the host and
    every subdomain of it, so `https://example.com` would also allow
    `https://anything.example.com`, which the owner of example.com may not
    control. A leading dot (`https://.example.com`) is the format's way of
    saying "this host only", so every DNS host name gets one. Chromium
    already matches an IP address exactly, so IP literals are written as
    they are rather than relying on a dotted form the format does not
    document. The scheme and any explicit port are kept as given.
    """
    parts = urlsplit(url)
    host = parts.hostname
    if ':' in host:
        # urlsplit removes the brackets around an IPv6 literal.
        host = f'[{host}]'
    else:
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            host = '.' + host
    port = '' if parts.port is None else f':{parts.port}'
    return f'{parts.scheme}://{host}{port}'


def policy_for(options, url):
    validate_url(url, options.get('allow_http', True))
    policy = {
        'DefaultPopupsSetting': 2, 'IncognitoModeAvailability': 1,
        'BrowserSignin': 0, 'SyncDisabled': True,
        'PasswordManagerEnabled': False, 'AutofillAddressEnabled': False,
        'AutofillCreditCardEnabled': False, 'PrintingEnabled': False,
        'DownloadRestrictions': 3, 'AllowFileSelectionDialogs': False,
        'BackgroundModeEnabled': False, 'DefaultNotificationsSetting': 2,
        'AudioCaptureAllowed': False, 'VideoCaptureAllowed': False,
        'DefaultSoundContentSetting': 1 if options.get('audio_enabled', True) else 2,
    }
    if options.get('lock_navigation', True):
        extra = normalize_allowed_origins(options.get('allowed_origins'), options.get('allow_http', True), url)
        policy.update(URLBlocklist=['*'], URLAllowlist=[allowlist_entry(origin) for origin in [url] + extra])
    elif not options.get('allow_http', True):
        policy['URLBlocklist'] = ['http://*']
    return policy


if __name__ == '__main__':
    payload = json.dumps(policy_for(load_options(), sys.argv[1]), indent=2)
    for directory in ('/etc/chromium/policies/managed', '/etc/chromium-browser/policies/managed', '/etc/opt/chrome/policies/managed'):
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        (root / 'kiosk-lockdown.json').unlink(missing_ok=True)
        (root / 'kiosk-security.json').write_text(payload, encoding='utf-8')
