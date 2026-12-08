# Security boundaries and operating requirements

This app runs with Home Assistant Protection mode enabled. It requests no
host networking, host PID/IPC/D-Bus, full_access, Docker API, Supervisor API
role escalation, or extra Linux capabilities. Device access comes from the
selected GPU and input options. The udev database is read-only. There are no
shared filesystem mappings; only the app-private /data volume persists.

## Process separation and AppArmor

Root performs bounded setup and runs seatd. The control/watchdog service
starts as root only to read the root-only options file (and, on a standalone
host, an optional TLS key), then drops permanently to the kiosk user before
it opens a socket; the drop is verified, and a failed drop stops the
service. Cage, Chromium and swayidle run as uid 1000 (kiosk), so the service
can still stop and restart them. Browser launch strips Supervisor
service tokens and credentials from its environment. Options are root-only;
profile and certificate databases belong to kiosk. Profile rewrites and
certificate imports run as kiosk, never as root over browser-writable files.
Chromium's namespace and seccomp sandboxes stay enabled. The GPU shader disk
cache is disabled to avoid a reproduced pwritev2 sandbox failure in the Alpine
GPU cache path; GPU rendering and video decoding are not disabled in production.

The custom apparmor.txt confines root setup separately from Chromium. The
browser subprofile cannot read options.json or arbitrary root/shared HA files.
Its namespace capabilities apply within the unprivileged browser sandbox;
they are not host capabilities requested by config.yaml. CI must validate the
profile with an enforcing kernel. Syntax-only validation on WSL is insufficient.
The profile explicitly targets policy ABI 3.0 for HAOS AppArmor 3.x
compatibility. This ABI permits user namespaces implicitly; newer `userns`
syntax must not be added because 3.x parsers reject it before installation.
CI parses the Supervisor-renamed profile with 3.x and verifies sandboxing
under an enforcing 4.x host.
The Supervisor currently supplies seccomp=unconfined at the container layer;
Chromium's own seccomp layer is separate and verified in the browser test.

## Security rating

The rating is calculated by Supervisor, not a configurable number. Its current
rating_security implementation gives this manifest an expected 8/8 once the
custom AppArmor profile is installed: base 5 + custom profile 1 + private
network/no published ports 2. The former host-network/default-profile design
scored 4/8 under the same formula. No signed-image bonus is claimed. Without a
loaded custom profile the score may be lower. Keep Protection mode enabled and
verify the installed profile; a score is not proof against vulnerabilities.

Source: https://github.com/home-assistant/supervisor/blob/b44b4acbc21768765f70089c90d1a4d9daee5d48/supervisor/apps/utils.py
Guidance: https://github.com/home-assistant/developers.home-assistant/blob/master/docs/apps/security.md

## Supervisor 2026.12 reduced default capabilities

Supervisor 2026.12 stops granting `NET_RAW`, `MKNOD`, `AUDIT_WRITE` and
`SETFCAP` to app containers on new installations unless the app lists them
in `privileged`, and applies that to all installations no later than
2027.05 (developer blog, "Apps will lose four default Linux capabilities",
2026-11-06). This app requests none of them and config.yaml is unchanged:
the audit of 2026-12-03 found nothing that needs one. The rating stays at
the expected 8/8; `AUDIT_WRITE`, `MKNOD` and `SETFCAP` do not affect it,
and `NET_RAW` was never requested.

The multicast plugin deprecation (developer blog, "The multicast plugin is
being deprecated", 2026-11-17) does not apply. The app is on the internal
network (`host_network: false`) but neither discovers nor announces
anything over mDNS, SSDP or multicast. A `.local` name in `ha_url` is
resolved by the DNS plugin, which the post says is unaffected.

The main evidence is the AppArmor profile. Its top-level profile allows
only `chown`, `dac_override`, `fowner`, `fsetid`, `setuid`, `setgid` and
`kill` (apparmor.txt lines 16 to 22), so all four are already blocked for
the root setup, seatd and Cage, and dropping them from the bounding set
changes nothing for those processes.

| Capability | Result | Evidence |
| --- | --- | --- |
| `NET_RAW` | Not needed | Neither profile allows `net_raw` or an `inet raw` or `packet` socket. `network netlink raw` (lines 15 and 86) is a netlink socket for address and device notifications, not a raw IP socket. No `SOCK_RAW`, `AF_PACKET`, ICMP or ping in the app's scripts or Python. |
| `MKNOD` | Not needed | Device nodes for the selected `gpu_devices` and `input_devices` are created by the Supervisor, not in the container. No `mknod` anywhere in the app. `eudev` is installed but `udevd` is never started; `udevadm` runs only when `KIOSK_PLATFORM` is not `haos` (run.sh line 287), and it is not in the profile's exec rules. |
| `AUDIT_WRITE` | Not needed | No `sshd`, PAM, `su` or `login`. The drop to uid 1000 is a direct `setgroups`, `setgid`, `setuid` in prepare_runtime.py (lines 110 to 112). |
| `SETFCAP` | Not needed | No `setcap` in the Dockerfile and no `libcap-utils`; the packages added are Alpine's (Dockerfile lines 28 to 55, plus `intel-media-driver` on amd64) and a source-built Cage. |

The Chromium child profile allows `sys_admin`, `sys_chroot`, `sys_ptrace`,
`setuid` and `setgid` (lines 93 to 98). These apply inside Chromium's own
user namespace sandbox, are not requested in config.yaml, and none of the
four is among them, so the change does not affect the browser sandbox.

Not verified. The audit read the source; it did not inspect the built
image for file capabilities (a binary carrying `cap_net_raw+ep` fails to
execute once `NET_RAW` is outside the bounding set). None is expected, and
`getcap` is not in the image. The device test below settles it. It has not
been run.

Device test, from the 2026-11-06 post (Supervisor 2026.09.3 or newer, `ha`
CLI 5.1.0 or newer):

1. Turn on both flags, then confirm them with `ha supervisor info`:

   ```shell
   ha supervisor options \
     --feature-flag app_drop_net_raw=true \
     --feature-flag app_reduced_capabilities=true
   ```

2. Restart the app, so its container is recreated.
3. In the container, run `grep CapBnd /proc/1/status`. Bits 13
   (`NET_RAW`), 27 (`MKNOD`), 29 (`AUDIT_WRITE`) and 31 (`SETFCAP`) must be
   clear. The app requests nothing in `privileged`, so the value should be
   the post's `00000000000405fb`.
4. Confirm the dashboard loads, touch and rotation work, and camera video
   plays, and watch the app log for `Operation not permitted`.
5. To go back, set both flags to `false` and restart the app.

## Networking and control

Core is reached on the Supervisor bridge, normally http://homeassistant:8123.
The control API is disabled by default. When enabled, it requires a 32-character
or longer token, constant-time authentication, JSON object requests, and no
browser Origin header. It listens on the internal app interface with no host
port publication. Health is read-only and intentionally unauthenticated on
that internal interface. Chromium CDP binds only container loopback; other
apps cannot directly reach it. Other internal apps can reach the enabled API
but still require its token for commands. HTTP is appropriate to the local
app network when explicitly enabled; do not expose this API through a proxy
or publish its port without designing that additional authentication boundary.

On a standalone host (pi/) neither boundary comes for free. Loopback is the
host's, so run.sh loads an nftables rule (table inet ha_kiosk_cdp) that lets
only root and the kiosk user connect to the CDP port, and refuses to start
the browser without it. Every interface is the LAN, so the control API binds
127.0.0.1 unless KIOSK_API_BIND names an address, can serve HTTPS through
KIOSK_API_TLS_CERT/KIOSK_API_TLS_KEY, and logs a warning when it listens on a
non-loopback address over plain HTTP. See pi/README.md.

Background watchers (watchdog, freeze watcher, crash monitor and the rest)
are held by the service and restarted after an unexpected exception, which is
logged with its traceback, so one error cannot silently end self-healing.

Invalid/unreadable options fail startup. Command execution remains an explicit
binary allowlist using exec arguments, not a shell. Timed-out child commands
are killed and reaped. Browser navigation validates HTTP/HTTPS URLs and honors
allow_http and optional same-origin lockdown. Lockdown defaults on; failure
to write browser policy aborts startup. The lockdown allowlist is the Home
Assistant origin plus the exact origins in allowed_origins, which exist so
dashboard cards can embed those sites in iframes. Host names are written so
that they do not match their subdomains; docs/operations.md ("A card shows a
gray blocked frame") gives Chromium's rule and the one remaining port limit.
An origin listed there is allowed for the whole browser, not only for frames, so a link inside it can be
opened full-screen; return_to_dashboard is the recovery. The control API's
launch_url stays restricted to the Home Assistant origin and ignores the list. It is navigation control, not a network
firewall or Home Assistant entity permission system. Use a non-admin kiosk user.

## Local HTTP and self-signed HTTPS

allow_http defaults true, preserving normal local HTTP operation. Turning it
off requires HTTPS for configured/API navigation and blocks HTTP navigation
with browser policy. Subresource transport and external servers remain subject
to normal browser mixed-content rules; this option is not an egress firewall.

allow_self_signed is an explicit trust option, not a global certificate bypass.
It requires one public PEM certificate in self_signed_certificate. The trusted
server/CA is imported into this browser's NSS database; hostname and expiry
validation remain active. Trust is removed when disabled or replaced. The
readiness probe uses the same supplied certificate. The old
ignore_certificate_errors flag is retained only to accept old configurations;
it is ignored with a migration warning, and --ignore-certificate-errors is
never passed. Private keys are rejected and unnecessary.

## Audio and devices

audio_enabled defaults true. Disabled means browser mute, blocked sound policy,
and no usable PulseAudio connection in the desktop environment. Microphone and
camera capture are disabled by policy in either mode (camera dashboard playback
is unaffected). Supervisor's audio:true mount is static and retained to support
the toggle; a runtime option cannot remove a Supervisor mount.

Only selected gpu_devices and input_devices receive Supervisor device access.
The empty default input list must be configured for touch; do not grant all
input nodes to avoid identifying the actual screen. No device chmod/chown is
performed on the host. seatd brokers compositor access, and only the selected
GPU group IDs are added to the non-root desktop for render-node access.

## Login and stored secrets

Persistent manual login is the default. Optional credential mode retains
root-readable HA credentials in options but never passes them to argv or
keyboard focus. A single browser execution verifies the exact trusted origin,
login path, and same-origin form before filling/submitting; if the form does
not match, entry is skipped. Page compromise on the trusted HA origin remains
a risk; a non-admin account and maintained dashboard dependencies are required.

Existing loopback trusted-network rules do not identify the app after network
migration. Prefer manual login; if retaining trusted_networks, map only the
verified app address to a specific non-admin user, never the whole subnet.

## Build and release security

Test, Validate, and Security workflows all gate publication for the release
commit. Security scans all runtime Python files. The vulnerability inventory
retains unfixed findings; every fixable High/Critical finding blocks release,
with no vulnerability-ID exclusions. The unused base-image tempio executable
was removed to eliminate its embedded vulnerable Go dependencies. Startup does
not use it. The Alpine base image digest and aiohttp version are pinned.

OS packages still receive current apk security updates, so later source builds
can differ from the CI image. Retain scan inventories and verify the installed
image when an exact deployment assessment is needed. This repository distributes
source-built apps, not signed prebuilt registry images; image signing is a
separate distribution change and no signing assurance is claimed here.

## Required hardware acceptance

After installing this breaking release, verify actual AppArmor enforcement,
selected DRM/input nodes, non-root desktop, touch mapping, rotation, camera
decode, optional audio, blank/wake, login persistence, API automation routing,
and watchdog recovery on HAOS. Headless CI cannot prove physical hardware
operation. Never disable protection or add broad capabilities to hide a denial;
inspect the denial and adjust the narrow profile if required.

Runtime diagnostics release: browser netlink sockets support address/device
notifications but grant no NET_ADMIN capability. Audio configuration and font
cache additions are read-only. The desktop D-Bus session is private to the app.
No container SYS_PTRACE privilege, host D-Bus, host networking, extra device
passthrough, or sandbox disablement is introduced. The browser AppArmor profile
allows the sys_ptrace capability check within Chromium's own user namespace;
this rule does not grant a host capability to the non-root browser. The expected Supervisor security rating remains 8/8.
