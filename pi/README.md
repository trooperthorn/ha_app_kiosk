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
Raspberry Pi, and nothing here is tested on a Pi by the repository's
automated checks.

Reported working by the repository owner on a Raspberry Pi 4 (a manual
observation, not an automated test, and the Raspberry Pi OS release was not
recorded):

- The installer completes, the service starts, and Cage and Chromium show
  the Home Assistant dashboard on the Pi's display.
- A dashboard card that embeds another site in an iframe (the WeatherWise
  radar map) is blank until its origin is added to `allowed_origins`, and
  renders once it is. See "Embedded cards and `allowed_origins`" below.

Verified on Linux (Ubuntu under WSL, not a Pi):

- The unit test suite passes, including the tests in
  `tests/test_standalone.py` for the standalone code paths.
- `run.sh` runs from start to the Cage launch command through the `bashio`
  stand-in with the Pi environment variables, with the hardware commands
  (`seatd`, `udevadm`, `wlr-randr`, `curl`) replaced by stubs.
- `install.sh --dry-run` prints the expected commands, and every package it
  names exists in that distribution's index.

Not verified, and the first things to check on real hardware:

- Touch following display rotation. See "Touch and rotation" below.
- Hardware video decoding for camera streams. The container relies on
  VA-API, which the Pi 4 does not provide. Whether Chromium decodes in
  hardware depends on the Chromium build Raspberry Pi OS ships. Expect CPU
  decoding until you have checked `chrome://gpu` or the CPU load.
- Audio output through ALSA.
- The package names against every Raspberry Pi OS release. They resolved on
  the one release the install was run on; the repository differs slightly
  between releases and from Debian's and Ubuntu's.
- The `ProtectSystem=full` sandboxing in the unit. If the log shows
  "Read-only file system", that setting is the cause; see "Service
  hardening".

## Setup at a glance

1. Write Raspberry Pi OS Lite (64-bit) to the SD card with SSH enabled
   ("Prepare the Pi").
2. Clone this repository on the Pi and run `pi/install.sh` ("Install").
3. Edit `/etc/ha-kiosk/options.json`; `ha_url` is the only value you must
   set ("Configure `options.json`").
4. Start the service and read the log ("Start and check").

## Prepare the Pi

Use the Lite image, not the desktop one. The kiosk brings its own
compositor (Cage) and takes the display directly, so a desktop session would
only compete with it for the screen and use memory the browser needs.

In Raspberry Pi Imager:

1. Choose the device (Raspberry Pi 4) and the operating system
   "Raspberry Pi OS Lite (64-bit)".
2. In the customization settings, set a hostname, a user name and password,
   the Wi-Fi network if the Pi is not wired, and the locale and time zone.
3. Enable SSH. The kiosk takes over the first console, so SSH is how you
   administer the Pi afterwards.
4. Write the card, boot the Pi with its display attached, and connect:
   `ssh <user>@<hostname>.local`

Then bring the system up to date:

```sh
sudo apt-get update && sudo apt-get full-upgrade -y
```

Two things worth doing before the install:

- Reserve the Pi's address in your DHCP server. `trusted_networks` login
  and the control API both depend on the address staying the same.
- Confirm the Pi can reach Home Assistant, replacing the address with your
  server's:

  ```sh
  curl -sI http://homeassistant.local:8123 | head -n 1
  ```

  Any HTTP status line means it is reachable. If the name does not resolve,
  use the server's IP address here and in `ha_url`.

## Install

On the Pi:

```sh
sudo apt-get install -y git
git clone https://github.com/trooperthorn/ha_app_kiosk.git
cd ha_app_kiosk
sudo bash pi/install.sh --dry-run   # prints every command, changes nothing
sudo bash pi/install.sh
```

The installer enables the service but does not start it, because it cannot
run until `ha_url` is set. It ends with "Installed. The service is enabled
but not started."

Running `install.sh` again after a `git pull` updates the program files and
the unit in place. It never overwrites an existing
`/etc/ha-kiosk/options.json`.

What the installer changes on the system:

| Change | Why |
|---|---|
| Installs Cage, Chromium, seatd, Xwayland, `wlr-randr`, `wtype`, `swayidle`, Python 3 with aiohttp, and supporting tools from apt | The same components the container image carries |
| Creates a system user `kiosk` with no login shell | Cage and Chromium run as this user, never as root |
| Copies the app to `/opt/ha-kiosk` | Program files, root-owned, with `LICENSE` and `NOTICE.md` at the top of that folder |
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

## Configure `options.json`

All configuration is one JSON file, `/etc/ha-kiosk/options.json`. It is
owned by root with mode 0600 because it may hold a password and an API
token, so edit it with `sudoedit`:

```sh
sudoedit /etc/ha-kiosk/options.json
```

The installer creates it as a copy of `pi/options.example.json`. The
smallest change that gives a working kiosk is the first line:

```json
"ha_url": "http://192.0.2.10:8123",
```

Use the address you would type into a browser on the same network as the
Pi, with the scheme and port. `http://homeassistant:8123`, the app's
default, does not work here: that name exists only inside Home Assistant
OS.

### JSON rules that cause most mistakes

The app's configuration tab is YAML; this file is JSON, which is stricter.

- Text values and option names take double quotes. Numbers and
  `true`/`false` take none: `"login_delay": 10`, `"dark_mode": true`.
- Every line but the last inside `{ }` ends with a comma, and the last one
  must not.
- A list is written in square brackets, and an empty list is `[]`:
  `"allowed_origins": ["https://web.weatherwise.app"]`.
- Comments are not allowed.

Check the syntax before restarting:

```sh
sudo python3 -m json.tool /etc/ha-kiosk/options.json > /dev/null && echo "syntax OK"
```

That checks syntax only. The values are checked when the service starts,
and a rejected value stops the service with the reason in the log.

### Options

`wayland-kiosk/DOCS.md` is the full reference for each option; they mean the
same thing here unless "Differences from the Home Assistant OS app" below
says otherwise. `tests/test_standalone.py` checks that the example file
passes the app's validation and uses only option names the app schema
declares.

| Option | Example value | What it does |
|---|---|---|
| `ha_url` | `"http://192.0.2.10:8123"` | Address of the Home Assistant server. Required. |
| `ha_dashboard` | `"lovelace"` | Dashboard path appended to `ha_url`. `lovelace` is the Overview dashboard. |
| `allow_http` | `true` | Permits `http://` addresses. Set `false` to require HTTPS for `ha_url` and every `allowed_origins` entry. |
| `allow_self_signed`, `self_signed_certificate` | `false`, `""` | To trust a self-signed Home Assistant certificate, set the first to `true` and paste the server's public PEM certificate into the second. |
| `auth_method` | `"none"` | `none` (log in once on the screen; the session is kept), `credentials` (uses `ha_username` and `ha_password`), or `trusted_networks` (needs matching settings in Home Assistant). |
| `ha_username`, `ha_password` | `""` | Used only with `auth_method` `credentials`, which requires both. |
| `login_delay` | `10` | Seconds to keep trying the automatic login in `credentials` mode. |
| `lock_navigation` | `true` | Blocks every address except `ha_url`'s origin and the `allowed_origins` entries. |
| `allowed_origins` | `[]` | Extra sites that dashboard cards may embed while `lock_navigation` is on. See the next section. |
| `return_to_dashboard` | `0` | Seconds between checks that the browser is still on the dashboard. `0` turns the check off. |
| `browser_refresh` | `12000` | Seconds between automatic page reloads. `0` turns them off. |
| `dark_mode` | `true` | Starts Chromium in dark mode. |
| `audio_enabled` | `true` | Allows browser audio. Audio output on the Pi is untested. |
| `rotate_display` | `"normal"` | `normal`, `left`, `right` or `inverted`. See "Touch and rotation" before rotating a touchscreen. |
| `screen_timeout` | `0` | Seconds of idle before the display powers off. `0` never blanks. |
| `time_zone` | `""` | A name such as `"America/Chicago"`. Empty follows the Pi's own time zone. |
| `gpu_devices` | see the example file | Display devices the `kiosk` user may open. Leave as shipped on a Pi 4. |
| `legacy_drm_commit` | `false` | Workaround for an Intel graphics fault. Leave `false` on a Pi. |
| `debug_logging` | `false` | More detail in the service log. |
| `control_api_enabled`, `api_token` | `false`, `""` | Turns on the control API on port 8034. Read "Control API on the LAN" first. The token must be at least 32 characters with no spaces. |

### Embedded cards and `allowed_origins`

With `lock_navigation` on, the block applies to every frame on the page,
not only the page itself. A card that embeds another site in an iframe
shows a blank or gray area until that site's origin is listed. The example
file ships with an empty list, so this is the first thing to check when one
card is blank on the kiosk and fine in a desktop browser.

For the WeatherWise card, whose radar map is an iframe from
`https://web.weatherwise.app`:

```json
"allowed_origins": ["https://web.weatherwise.app"],
```

Each entry is `scheme://host` or `scheme://host:port` and nothing more: no
path, no wildcard. An entry allows that host only, not its subdomains, so
list every host the card shows in a frame. Data that a card fetches by
script, such as the WeatherWise forecast, is not affected by the lock and
needs no entry.

If you are moving from the Home Assistant OS app, copy its
`allowed_origins` list across. Nothing carries over automatically.

### Start and check

```sh
sudo systemctl start ha-kiosk.service
journalctl -u ha-kiosk.service -f
```

The dashboard should appear on the display within about a minute. Press
Ctrl+C to stop following the log; the service keeps running, and it starts
on its own at every boot.

After any later edit to the file, restart the service:

```sh
sudo systemctl restart ha-kiosk.service
```

To confirm which sites the lock allows, look for the lockdown line. It
should list the Home Assistant origin and every `allowed_origins` entry:

```sh
journalctl -u ha-kiosk.service -b | grep "allowed origins"
```

If the screen stays on the console or goes black, the log has the reason.
The service retries every 10 seconds, so a configuration mistake shows up
as the same error repeating:

```sh
journalctl -u ha-kiosk.service -b --no-pager | tail -n 40
```

### Differences from the Home Assistant OS app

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
listens on **loopback only** (`127.0.0.1`) by default, so Home Assistant on
another machine cannot reach it until you choose an address to expose.

To let Home Assistant reach it, add a drop-in
(`sudo systemctl edit ha-kiosk.service`) that binds the Pi's LAN address
and, preferably, turns on TLS:

```ini
[Service]
Environment=KIOSK_API_BIND=192.0.2.10
Environment=KIOSK_API_TLS_CERT=/etc/ha-kiosk/api.crt
Environment=KIOSK_API_TLS_KEY=/etc/ha-kiosk/api.key
```

`rest_command` entries then target `https://<pi-address>:8034/api` (or
`http://` without TLS). The certificate and key are read before the service
drops to the `kiosk` user, so keep the key `root:root 0600`. A self-signed
certificate works; point `rest_command`'s `verify_ssl` at it or turn it off
for that one host. Setting only one of the two TLS variables stops the API
from starting.

What protects it there, and what does not:

- Enforced: `POST /api` requires the bearer `api_token` (at least 32
  characters, or the service refuses to start), rejects browser-origin
  requests, and accepts only the fixed command list in `rest_server.py`.
- Enforced: the API and watchdog read the root-only options file, then run
  as the unprivileged `kiosk` user, the same account as Cage and Chromium.
- Not protected: `GET /api/health` is unauthenticated by design
  (`docs/security.md`), so anything that can reach the port can read
  uptime, crash and memory counters. The crashed page's path
  (`last_crash`) is returned only with the token.
- Not encrypted without TLS: plain HTTP sends the token across the LAN in
  the clear, and the service logs a warning when it is bound to a
  non-loopback address that way. Either set the TLS variables above or
  restrict port 8034 to the Home Assistant server's address in your
  firewall.

Leave `control_api_enabled` false if you do not use it; the browser
watchdog runs either way.

## Chromium DevTools port

The watchdog and control API drive Chromium through its DevTools port,
`127.0.0.1:9222`. Anything that connects there controls the logged-in
dashboard, including the Home Assistant tokens it holds. In the container
only the app shares that loopback; on the Pi every local account and
service does. On every start `run.sh` therefore loads an nftables table,
`inet ha_kiosk_cdp`, that resets connections to that port from any user
other than root and `kiosk`, and it refuses to start the browser if `nft` is
missing or the rule cannot be loaded. `install.sh` installs `nftables`, and
`--uninstall` removes the table. Check it with
`sudo nft list table inet ha_kiosk_cdp`.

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
service can write. It also sets `ProtectKernelModules`, `ProtectKernelLogs`,
`ProtectControlGroups`, `ProtectHostname`, `LockPersonality`,
`RestrictSUIDSGID`, `RestrictRealtime`, `SystemCallArchitectures=native` and
`RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK`. Settings that
would cut off the GPU and touch devices, make `/sys` read-only, or break
Chromium's sandbox or JIT are deliberately left out; the unit file lists
them. `systemd-analyze security ha-kiosk.service` shows the resulting
exposure score. They are not a substitute for the container and AppArmor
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
| `KIOSK_API_BIND` | unset | `127.0.0.1` on the Pi, `0.0.0.0` in the container | Control API listen address |
| `KIOSK_API_TLS_CERT`, `KIOSK_API_TLS_KEY` | unset | unset | Serve the control API over HTTPS; set both or neither |

## Retiring the Home Assistant OS app

Once the Pi is showing the dashboard, stop the "HAOS Wayland Kiosk" app on
the server and turn off its "Start on boot" setting, then update any
`trusted_networks` entries and `rest_command` URLs as described above. Keep
the app installed until the Pi has run for a few days; uninstalling it
deletes its saved browser profile.
