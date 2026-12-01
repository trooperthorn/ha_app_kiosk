# Running the kiosk on Raspberry Pi OS

This directory installs the same kiosk as a systemd service on a separate
machine, so the display no longer has to be attached to the Home Assistant
server. It was written for a Raspberry Pi 4 on Raspberry Pi OS Lite (64-bit),
and uses nothing Pi-specific, so plain Debian should behave the same way.

The Pi runs the *same* `run.sh`, `launch-browser.sh` and Python helpers as
the Home Assistant OS app in `wayland-kiosk/`. Nothing is forked. The
service supplies a handful of environment variables that move the file
locations out of the container layout, and a small stand-in for `bashio`
supplies the logging functions the scripts call.

## What has and has not been tested

Read this before relying on it. The port was written without access to a
Raspberry Pi.

Verified on Linux (Ubuntu under WSL, not a Pi):

- The unit test suite passes, including the tests in
  `tests/test_standalone.py` for the standalone code paths.
- `run.sh` runs from start to the Cage launch command through the `bashio`
  stand-in with the Pi environment variables, with the hardware commands
  (`seatd`, `udevadm`, `wlr-randr`, `curl`) replaced by stubs.
- `install.sh --dry-run` prints the expected commands, and every package it
  names exists in that distribution's index.

Not verified, and the first things to check on real hardware:

- That Cage starts on the Pi 4's display under the service at all. The
  process model (root starts `seatd`, Cage and Chromium run as `kiosk`) is
  the one proven on Home Assistant OS, but it has not been run on a Pi.
- Touch following display rotation. See "Touch and rotation" below.
- Hardware video decoding for camera streams. The container relies on
  VA-API, which the Pi 4 does not provide. Whether Chromium decodes in
  hardware depends on the Chromium build Raspberry Pi OS ships. Expect CPU
  decoding until you have checked `chrome://gpu` or the CPU load.
- Audio output through ALSA.
- The package names against Raspberry Pi OS's own repository, which differs
  slightly from Debian's and Ubuntu's.
- The `ProtectSystem=full` sandboxing in the unit. If the log shows
  "Read-only file system", that setting is the cause; see "Service
  hardening".

## Install

On the Pi, with Raspberry Pi OS Lite (64-bit) installed and on the network:

```sh
sudo apt-get install -y git
git clone https://github.com/trooperthorn/ha_app_kiosk.git
cd ha_app_kiosk
sudo bash pi/install.sh --dry-run   # prints every command, changes nothing
sudo bash pi/install.sh
sudoedit /etc/ha-kiosk/options.json # set ha_url at minimum
sudo systemctl start ha-kiosk.service
journalctl -u ha-kiosk.service -f
```

Running `install.sh` again after a `git pull` updates the program files and
the unit in place. It never overwrites an existing
`/etc/ha-kiosk/options.json`.

What the installer changes on the system:

| Change | Why |
|---|---|
| Installs Cage, Chromium, seatd, Xwayland, `wlr-randr`, `wtype`, `swayidle`, Python 3 with aiohttp, and supporting tools from apt | The same components the container image carries |
| Creates a system user `kiosk` with no login shell | Cage and Chromium run as this user, never as root |
| Copies the app to `/opt/ha-kiosk` | Program files, root-owned |
| Creates `/etc/ha-kiosk/options.json` (mode 0600, root) | Configuration; may hold a password and an API token |
| Creates `/var/lib/ha-kiosk` | Browser profile and login session |
| Installs and enables `ha-kiosk.service` | Starts the kiosk at boot and restarts it on failure |
| Disables the packaged `seatd.service` | `run.sh` starts its own `seatd` for the `kiosk` group, and the two would contend for `/run/seatd.sock` |

The service also stops the text login on the first console
(`getty@tty1.service`) while it runs, so a keyboard attached to the kiosk
does not type into a login prompt behind the browser. Use SSH to administer
the Pi.

If the Pi boots to a desktop, the installer prints a warning. The desktop
session and the kiosk cannot both drive the display; boot to the console
with `sudo systemctl set-default multi-user.target`.

## Uninstall

```sh
sudo bash pi/install.sh --uninstall
```

This stops and removes the service, `/opt/ha-kiosk`, and the Chromium policy
file. It deliberately keeps `/etc/ha-kiosk` (your options),
`/var/lib/ha-kiosk` (the browser profile), the `kiosk` user, and the apt
packages, and it leaves the packaged `seatd.service` disabled. Remove those
by hand if you want them gone.

## Configuration

`/etc/ha-kiosk/options.json` takes the same options, with the same meanings,
as the app's configuration tab; `wayland-kiosk/DOCS.md` describes each one.
`tests/test_standalone.py` checks that the example file uses only option
names the app schema declares. Restart the service after editing:

```sh
sudo systemctl restart ha-kiosk.service
```

Differences from the Home Assistant OS app:

- **`ha_url` is required.** The app defaults to `http://homeassistant:8123`,
  a name that only resolves on the Supervisor network. On the Pi there is no
  safe default, so startup fails with a clear message until you set it. A
  loopback URL is used as written, since on a standalone host it really is
  this machine.
- **No Supervisor validation.** Supervisor rejects a malformed option before
  the app starts. Here the file is checked by `security_config.py` at
  startup; a bad URL, a weak API token, or a bad `allowed_origins` entry
  stops the service with the reason in the log, and systemd retries every
  10 seconds. A JSON syntax error has the same effect.
- **`time_zone`** may be left as an empty string to follow the Pi's own time
  zone (`sudo raspi-config` or `timedatectl set-timezone`).
- **`gpu_devices`** only decides which device groups the `kiosk` user
  receives. The example lists `card0`, `card1` and `renderD128` because the
  Pi 4 exposes its display controller and its 3D core as two separate cards
  whose numbering can swap between boots.
- **`input_devices`** has no effect and is omitted. Supervisor used it to
  pass device nodes into the container; on the Pi `seatd` hands input
  devices to Cage directly.
- **`auth_method: trusted_networks`** now sees the Pi's LAN address, which is
  stable if you reserve it in DHCP. In Home Assistant's `trusted_networks`
  and `trusted_users` configuration, replace the old app address
  (`172.30.33.x`) with the Pi's address as a `/32`. The startup log prints
  the address to use.

## Control API on the LAN

On Home Assistant OS the control API (port 8034) is reachable only from the
Supervisor's internal network. On the Pi, enabling `control_api_enabled`
exposes it on the LAN, and Home Assistant's `rest_command` entries must
target `http://<pi-address>:8034/api`.

What protects it there, and what does not:

- Enforced: `POST /api` requires the bearer `api_token` (at least 32
  characters, or the service refuses to start), rejects browser-origin
  requests, and accepts only the fixed command list in `rest_server.py`.
- Not protected: `GET /api/health` is unauthenticated by design
  (`docs/security.md`), so anything on the LAN can read uptime, crash and
  memory counters.
- Not encrypted: the API is plain HTTP, so the token crosses the LAN in the
  clear. On Home Assistant OS it never left the host.
- The API process runs as root, as it does in the container, but without
  the container around it.

To narrow exposure, bind the API to one address with a drop-in
(`sudo systemctl edit ha-kiosk.service`):

```ini
[Service]
Environment=KIOSK_API_BIND=192.0.2.10
```

and restrict port 8034 to the Home Assistant server's address in your
firewall. Leave `control_api_enabled` false if you do not use it; the
browser watchdog runs either way.

## Touch and rotation

The container carries a patched Cage because it cannot write to the host's
udev database (`docs/design.md`). The Pi installs the distribution's
unpatched Cage, and instead `run.sh` writes a udev rule on every start
(`/run/udev/rules.d/99-ha-kiosk-touch.rules`) that tags every touchscreen
with `WL_OUTPUT=<the connected display>`, which is the property the patch
existed to work around.

This is unverified on hardware. The patch also re-maps devices when the
output appears after the input device does, and the udev rule cannot do
that. If touch lands in the wrong place on a rotated display:

1. Confirm the property was applied:
   `udevadm info /dev/input/eventN | grep WL_OUTPUT`
2. If it was and touch is still unrotated, the remaining fix is to build
   Cage with `wayland-kiosk/cage-map-unassigned-input.patch` on the Pi,
   install it to `/usr/local/bin/cage`, and point the service at it with a
   drop-in setting `Environment=KIOSK_CAGE_BIN=/usr/local/bin/cage`. The
   patch targets Cage 0.3.1 and wlroots 0.20; check which wlroots
   development package your release provides first.

With `rotate_display` set to `normal`, none of this matters.

## Service hardening

`ha-kiosk.service` sets `PrivateTmp`, `ProtectHome`, and
`ProtectSystem=full` with write access only to `/etc/ha-kiosk` and the three
Chromium policy directories. These limit what the root-owned parts of the
service can write. They are not a substitute for the container and AppArmor
profile the Home Assistant OS app runs under, and no AppArmor profile is
installed on the Pi.

If the service fails with "Read-only file system", override the setting
while you investigate, and please record which path was involved:

```ini
[Service]
ProtectSystem=no
```

## Environment variables

Set by the unit; the defaults are the container layout, so the Home
Assistant OS app is unaffected when they are absent.

| Variable | Pi value | Default | Purpose |
|---|---|---|---|
| `KIOSK_PLATFORM` | `pi` | `haos` | Selects the standalone behavior described above |
| `KIOSK_APP_DIR` | `/opt/ha-kiosk/app` | `/app` | Scripts and Python helpers |
| `KIOSK_DATA_DIR` | `/var/lib/ha-kiosk` | `/data` | Browser home and profile |
| `KIOSK_OPTIONS_FILE` | `/etc/ha-kiosk/options.json` | `$KIOSK_DATA_DIR/options.json` | Configuration |
| `KIOSK_CAGE_BIN` | `/usr/bin/cage` | `/usr/local/bin/cage` | Compositor binary |
| `KIOSK_CHROMIUM_BIN` | `/usr/bin/chromium` | `/usr/lib/chromium/chromium` | Browser launcher; falls back to `chromium-browser` if missing |
| `KIOSK_EXTRA_GROUPS` | `audio` | empty | Extra groups for the `kiosk` user, comma-separated |
| `KIOSK_API_BIND` | unset | `0.0.0.0` | Control API listen address |

## Retiring the Home Assistant OS app

Once the Pi is showing the dashboard, stop the "HAOS Wayland Kiosk" app on
the server and turn off its "Start on boot" setting, then update any
`trusted_networks` entries and `rest_command` URLs as described above. Keep
the app installed until the Pi has run for a few days; uninstalling it
deletes its saved browser profile.
