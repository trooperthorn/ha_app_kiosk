# Operations

For the current security architecture and migration requirements, start with
[security.md](security.md) and the app's DOCS.md. The desktop now runs as kiosk,
CDP is private container loopback, and API callers use the internal app hostname.

## Device access mechanics

Supervisor grants an app hardware access by resolving every entry in
`config.yaml`'s `devices:` list against its udev hardware database and
writing a cgroup v2 device rule for each match (`docker/app.py
cgroups_rules` in the Supervisor source). Two consequences follow:

1. Entries must be individual device nodes (`/dev/dri/card0`,
   `/dev/input/event3`, ...). A directory (`/dev/dri`) or the legacy Docker
   triplet form (`/dev/dri:/dev/dri:rwm`) matches nothing in the hardware
   database and is silently skipped at debug-log level: the app installs
   and starts normally but holds zero device grants. The nodes stay visible
   in `/dev` inside the container, but every `open()` fails with `EPERM`,
   which surfaces as wlroots' `Failed to open device: '/dev/dri/card0'` ->
   `Found 0 GPUs` -> Cage exits. This bug shipped in every version before
   2026.08.20.3.
2. Nodes listed in `config.yaml` that do not exist on a given host are
   skipped harmlessly, so the config deliberately over-lists device nodes
   (`card0`/`card1`, `event0`-`event25`) to cover different hardware.

## The BusyBox `stat` / chromium-launcher.sh quirk

On this Alpine image, both `chromium` and `chromium-browser` on `PATH` are
symlinks to the same `chromium-launcher.sh` wrapper (confirmed in Alpine's
aports `APKBUILD`). That wrapper's root-user safety check
(`[ $(id -u) -eq 0 ] && [ $(stat -c %u -L "$HOME") -eq 0 ]`) calls `stat -L`,
a flag this image's BusyBox `stat` applet does not support (its own usage
text lists only `[-ltf] [-c FMT]`). The broken `stat` call dumps BusyBox's
full usage text into the log on every boot, immediately followed by a
"sh: 0: unknown operand" from the now-empty `$(...)` feeding the `-eq 0`
test. Both lines are harmless: the wrapper's own `exec "$PROGDIR/chromium"`
still runs Chromium regardless. `launch-browser.sh` avoids the noise
entirely by invoking the real binary at `/usr/lib/chromium/chromium`
directly (the exact path the wrapper itself resolves to and execs), with a
runtime fallback to the `chromium-browser` wrapper if that path is ever
missing after a package layout change.

`HOME` is exported as `/root` in `run.sh` for two reasons: Chromium itself
expects `HOME` for its NSS certificate store and dconf lookups when running
as root, and the wrapper's own check above reads `${XDG_CONFIG_HOME:-${HOME}}`
-- with `HOME` unset that check runs with no file argument at all, which is
what actually triggers the BusyBox usage-text dump described above, even on
the fallback path.

## bashio's `set -o pipefail` and short pipelines

bashio runs every script with `set -o errexit -o pipefail` plus
`shopt -s inherit_errexit`. Under that combination, a pipeline like
`grep ... | head -n 1` is a landmine: `head` reads its one line and exits,
and if the upstream `grep` is still writing when that happens, `grep` gets
`SIGPIPE`, which `pipefail` treats as the pipeline's exit status, which
`errexit` then treats as a fatal script error (this is exactly what
produces a container exit code of 141 = 128+SIGPIPE). Whether it triggers
depends on output size versus the pipe buffer, which is why it can pass
testing and then fail intermittently in the field. The touch-device
discovery pipeline in `run.sh` ends with `|| true` for this reason: it does
not change what gets captured, since the text is already on stdout
regardless, but it stops the harmless early pipe close from being treated
as fatal.

## Rotation

`rotate_display` maps to a wlroots output transform:

| `rotate_display` | Transform |
| --- | --- |
| `normal` | `normal` |
| `right` | `270` |
| `inverted` | `180` |
| `left` | `90` |

The transform is applied by `launch-browser.sh` via `wlr-randr` before
Chromium creates its first surface, so Chromium starts at its final
portrait or landscape size instead of being resized after launch.

`wlr-randr` has no wildcard support: `--output *` fails with
"unknown output *". Both the screen-timeout `swayidle` command and the
REST API's `display_on`/`display_off`/`is_display_on` endpoints must target
the real connector name (`KIOSK_OUTPUT` / `ACTIVE_OUTPUT`, auto-discovered
from `/sys/class/drm/*/status` with a static fallback of `DP-1`).

## Background tasks wait for Cage's Wayland socket

Cage only creates its Wayland socket after the compositor starts, so
anything needing `WAYLAND_DISPLAY` -- the screen-timeout `swayidle` job and
the REST API server -- has to wait for it rather than assume it already
exists. `run.sh`'s `wait_for_wayland_socket` helper polls for up to 15
seconds (0.5s interval) instead of using a fixed sleep, since a fixed sleep
can miss a slow compositor start (more likely on aarch64/armv7 hardware),
and each caller logs its own failure context if the socket never appears.

## Startup diagnostics and open-page logging

`run.sh` logs a GPU/DRM device inventory, a VA-API decode probe
(`vainfo --device /dev/dri/renderD128`, non-fatal on failure -- it only
means camera video decodes on CPU instead of the GPU), and a scan of
`/sys/class/drm/*/status` connectors at every boot.

It also samples Chromium's DevTools target list (`http://127.0.0.1:9222/json`)
at roughly 30s and 90s after launch and logs each open page's URL. This
gives a way to diagnose stacked tabs, unexpected redirects, or a stuck
login page from the app log alone, without a photo of the screen. A healthy
boot reports exactly one page.

## Chromium launch flags

`launch-browser.sh` disables Chromium's Google Cloud Messaging phone-home
attempts (`--disable-background-networking`, `--disable-component-update`,
`--disable-features=GCM`), which are useless on a kiosk and otherwise spam
the log with "Registration response error message: DEPRECATED_ENDPOINT /
PHONE_REGISTRATION_ERROR" (see `chromiumembedded/cef#4078` for the same
fix). `--log-level=3` was deliberately not used to silence them instead,
because ERROR-level output has repeatedly been the diagnostic signal for
real bugs in this app. `--disable-dev-shm-usage` works around Docker's
default 64MB `/dev/shm`, which a large dashboard's rendering can exceed,
crashing tabs; this makes Chromium use `/tmp` instead. `--app=<url>` is
used in addition to `--kiosk` because Cage maximizes its single application
window, and `--app` removes tabs and the address bar even on Wayland builds
that ignore Chromium's early fullscreen request.

## Expected log noise

These lines appear on every start and do not indicate a fault:

- `Failed to connect to the bus: ... /run/dbus/system_bus_socket` and the
  UPower `GetAll` failure. The browser gets a private D-Bus session bus only
  and deliberately never reaches the host system bus.
- `Fontconfig error: Cannot load default config file: No such file: (null)`.
  Emitted by a sandboxed Chromium utility process (the audio service) that
  cannot see `/etc/fonts`; the browser itself is given `FONTCONFIG_FILE` by
  `prepare_runtime.py` and renders fonts normally.
- `vaInitialize failed` from Chromium, when the startup `vainfo` probe also
  failed. Fix the probe (driver or device selection) and this goes away.
- crashpad `sched_getscheduler: Function not implemented (38)` bursts, which
  accompany a crash report under the seccomp sandbox.

`Atomic commit failed: Resource busy` from Cage is harmless when occasional.
If it repeats every few minutes or the screen stops updating, enable the
`legacy_drm_commit` option.

A renderer ending with `error_code=132` (SIGILL, logged by the kernel as
`trap invalid opcode ... in chromium`) is a Chromium internal assertion, not
a CPU mismatch: Alpine builds Chromium for baseline x86-64, and the same
crash was recorded on both AMD Ryzen and Intel Kaby Lake hosts. The
watchdog restarts the kiosk; the process census line shows which child died.
Release builds print nothing for a failed check, so the crash monitor adds
context: the crash line carries the page URL (path only), the next line lists
the page's last uncaught exceptions and `console.error` calls (redacted), and
a line ten seconds later names the newest crashpad minidumps under
`/data/chromium-profile/Crash Reports`. To find the card that triggers a
crash, point `ha_dashboard` at a page with no cards (for example `profile`)
and see whether the crashes stop.

`--disable-pinch` turns off Chromium's compositor-level touchscreen pinch
gesture. Home Assistant's own page already declares `user-scalable=no` in
its viewport meta tag, which stops page-level pinch and double-tap zoom,
but desktop Chromium implements touchscreen pinch in the compositor and
that path ignores the viewport meta entirely, so a visitor could still zoom
the whole dashboard. The switch is defined in Chromium's
`components/input/switches.cc` and Chromium's own kiosk browser test
(`kiosk_pinch_to_zoom_browsertest.cc`) asserts that no pinch gesture
reaches the page while it is set. Keyboard and mouse-wheel zoom are not
affected, which does not matter on a touch-only kiosk. The startup
Preferences rewrite in `run.sh` also clears `partition.per_host_zoom_levels`
so a zoom level persisted by an earlier session does not survive a restart.

## A card shows a gray blocked frame

With `lock_navigation` on, the managed policy `kiosk-security.json` blocks
every origin except the Home Assistant origin and the entries of
`allowed_origins`. A dashboard card that embeds a site in an iframe then
shows Chromium's gray "blocked" page inside the frame, while the rest of the
dashboard looks normal. This was confirmed on a live panel on 2026-09-30 with
a card embedding `https://web.weatherwise.app`: turning `lock_navigation` off
fixed it. Scripted requests (`fetch` and XHR) are not filtered by this
policy, so a card that only loads data does not need an entry.

To diagnose it:

1. Read the startup log line `Navigation lockdown ON; allowed origins: ...`.
   The origin of the blocked frame must appear in that list exactly:
   scheme, host and port. `https://example.com` and `https://www.example.com`
   are different entries.
2. Add the missing origin to `allowed_origins`, save, and restart the app.
3. If the frame stays gray, the site redirects to or embeds content from a
   second origin, and that origin must be listed too: every origin in the
   frame's redirect chain is checked. Open the same card in a desktop
   browser with the developer tools Network tab open, and list the origins
   of the document requests for the frame. This app does not log which
   origin Chromium blocked.
4. A startup failure that names `allowed_origins` means an entry is not an
   exact origin; the message names each rejected entry and the reason.

How the policy entries are written, and why: in Chromium's URL filter format
(the Chrome Enterprise help article "URL filter format", and
`FilterToComponents` in Chromium's `components/url_matcher/url_util.cc`), a
host written without a leading dot matches that host and every subdomain of
it, a leading dot limits the entry to that host alone, and an IP address
never matches subdomains. Through release 2026.12.06.1 the entries were
written as `scheme://host[:port]`, so `https://web.weatherwise.app` also
allowed `https://radar.web.weatherwise.app`, and the Home Assistant entry
allowed every subdomain of the Home Assistant host; a real Chromium in the
app image loaded both. `browser_policy.py` now writes every DNS host name as
`scheme://.host[:port]`, the Home Assistant origin included, and writes IP
literals unchanged because Chromium already matches them exactly. The dot is
policy syntax only: the option, the validation and the startup log line all
keep the `scheme://host[:port]` form. To check what a running kiosk applies,
read `URLAllowlist` in `/etc/chromium/policies/managed/kiosk-security.json`
inside the app container. `tests/browser_security_smoke.py` checks in a real
Chromium in CI that the HA origin, a listed host name and a listed IP address
load, and that an unlisted host and a subdomain of the HA host or of a listed
host are blocked.

One difference from a strict origin remains, and it was confirmed in the same
real Chromium. Chromium reads an entry with no port as "any port on this
host". Normalization drops a scheme's default port from an `allowed_origins`
entry, and an `ha_url` written without a port has none, so
`https://web.weatherwise.app` (or `https://web.weatherwise.app:443`) also
allows `https://web.weatherwise.app:8443`. That widening stays on the listed
host and does not reach other hosts or subdomains. An entry or `ha_url` with
a non-default port is limited to that port.

## Time zone handling

The Supervisor injects Home Assistant's configured time zone into every
add-on container as `TZ` (`supervisor/docker/app.py` builds the environment
with `ENV_TIME: self.sys_timezone`), and Core pushes changes to the
Supervisor on `EVENT_CORE_CONFIG_UPDATE`. The base image ships `tzdata`;
the Dockerfile also lists it explicitly so the dependency is visible. The
dashboard clock is still decided by the Home Assistant frontend: a user's
profile Time zone setting defaults to `local` (the browser's `Intl` zone,
see the frontend's `resolve-time-zone.ts`), and only `server` uses Home
Assistant's zone directly. The user-facing guidance is in
`wayland-kiosk/DOCS.md`.

The app now accepts a `time_zone` override, defaulting to US Central:
`America/Chicago`. Missing keys in existing options also use this default. It wins over inherited `TZ`. Empty means automatic:
valid `TZ`, `/etc/timezone`, `/etc/localtime` symlink, then a byte-for-byte
match of a regular localtime file against installed zone.tab entries.
Matching timezone rules instead of the current offset preserves DST.

The previous implementation only handled symlinks, not regular bind mounts,
and attempted to replace `/etc/localtime` before exporting TZ. A failed `ln`
under Bashio's errexit could abort startup. The resolver now reads timezone
sources without modifying mounted files. An invalid explicit option fails
clearly; an unresolvable automatic zone emits a warning.

`report_browser_timezone` reads the renderer's actual Intl zone and Date
string over CDP after startup and logs them alongside the requested TZ. This
is observational: it does not override page settings or reload the dashboard.
A startup export message alone does not prove a dashboard card uses that zone.
The exact cause on a deployed kiosk still requires its browser diagnostic.

## Credential login delay

The optional verified-origin CDP login task retries for up to login_delay
seconds (bounded to 120 attempts), then leaves the login screen for manual use.
No password is passed to wtype or process arguments.

## REST control API

When enabled with a token, `rest_server.py` listens on the private app network
at port 8034 (no published host port) and accepts a single POST
`/api` endpoint with a `command` field selecting one of:

- `display_on` -- turns the output on via `wlr-randr`; an optional
  `timeout` argument, whole seconds from 0 (disable) to 86400, (re)configures
  or disables the `swayidle` blanking timer. Anything else is rejected.
- `display_off` -- turns the output off via `wlr-randr`.
- `refresh_browser` -- reloads the current page via CDP `Page.reload`.
- `launch_url` -- navigates to a URL (or the dashboard address if none is
  given) via CDP `Page.navigate`. While `lock_navigation` is on it accepts
  only the Home Assistant origin; `allowed_origins` does not widen it.
- `is_display_on` -- reports whether `wlr-randr` shows the output enabled.
- `wlr_randr` -- runs `wlr-randr` with caller-supplied arguments (a string
  of at most 256 characters) limited to the flags `--output --on --off
  --toggle --mode --custom-mode --preferred --pos --transform --scale
  --adaptive-sync --json`, each value a plain token such as `HDMI-A-1`,
  `1920x1080@60Hz`, `0,0` or `1.5`. Anything else is rejected before
  `wlr-randr` runs.
- `screenshot` -- captures the current Chromium frame via CDP
  `Page.captureScreenshot` and returns it as a base64-encoded PNG in the
  JSON response (`{"format": "png", "data": "..."}`), rather than as a
  separate binary route, to keep every command behind the same single
  POST endpoint and token check.

A separate unauthenticated `GET /api/health` route reports
`app_uptime_seconds`, `display_on`, `display_frozen`, and
`chromium_responsive` for external monitoring that cannot do a token
exchange; see `docs/security.md` for why this one route skips the check.
It reports counters only; `last_crash`, which names the page that died, is
added only when the request carries the API token.

See `docs/security.md` for the authentication and network-exposure model.

## Freezing Chromium while the output is blanked

`display_freeze_watcher` in `rest_server.py` polls `wlr-randr` every five
seconds and calls CDP `Page.setWebLifecycleState` to flip the page between
`active` and `frozen` as the output's power state changes. Polling was
chosen over hooking the transition points directly because the output can
go dark through three independent paths that don't share code: run.sh's
static `swayidle` process (driven by the `screen_timeout` option),
a second `swayidle` process started by `display_on`'s `timeout` argument,
and a direct `display_off` or `wlr_randr --off` call. None of those paths
know about `rest_server.py`; polling the one thing they all change
(the output's actual power state) catches all three without needing a
callback into every blanking mechanism.

When `screen_timeout` is 0 (run.sh exports it as `KIOSK_SCREEN_TIMEOUT`)
only the API can blank the output, so after its first poll the watcher
idles instead of starting `wlr-randr` every five seconds. `display_off`,
`display_on` with a positive `timeout`, and `wlr_randr` wake it, and it
polls from then on. If the variable is missing or unreadable it polls as
before. Running `wlr-randr` by hand inside the app is the one path it does
not see while idle.

A frozen page stops rendering and pauses its JS timers, which is what
turns idle-behind-a-blanked-output from full CPU/GPU load into near zero
-- the same effect Kiosk Satellite's screensaver-pause measures on
Android. It also means the page legitimately stops responding to
`chromium_watchdog`'s `Runtime.evaluate` liveness check by design, so the
watchdog checks `RUNTIME_STATE["display_frozen"]` first and skips its
check entirely while frozen, rather than treating an intentionally paused
page as a hang and restarting the container.

## Watchdog display recovery

The internal watchdog runs even when the control API is disabled. A recorded
Chromium target crash now stops Cage on the next watchdog cycle so the app
can restart. Keep Home Assistant's Watchdog switch enabled for restart recovery.

For an unresponsive or blank page, the watchdog checks animation progress and
visible content, including Home Assistant's open shadow roots. It reloads once,
then stops Cage after three failed checks and a final confirmation using the
same rendering check. Checks run every 30 seconds, with a 15-second probe timeout
and a 30-second final timeout. Startup has a 20-second grace period.
Intentional display-off remains exempt from rendering checks.

These checks detect empty pages and stalled animation, but cannot prove physical
monitor output or distinguish every broken dashboard from legitimate content.
The watchdog does not expose the debug port or require Supervisor API access.

## Memory reporting

`memory_reporter` logs one line every 30 minutes: container usage against
the cgroup limit (v2 `memory.current`/`memory.max`, falling back to v1), and
Chromium's summed RSS with a process count and a running peak. The same
values are on `/api/health`.

The Chromium figure over-reports: the browser is multi-process and RSS
counts shared pages once per process. It is deliberately a trend line -- the
question it exists to answer is "does this climb between restarts", which a
snapshot taken after a crash cannot answer. A cgroup limit reported as
"unlimited" by v1 is a sentinel near the word size, not a real number, and
is reported as no limit rather than as an absurd one.

## CI gate thresholds

ShellCheck in `security.yml` runs with `--severity=error`. The warning and
info findings it would otherwise report (an unused loop counter, an `ls |
grep` pipeline, a `WAYLAND_DISPLAY` export inside a subshell) are deliberate
or harmless and predate the gate; only a genuine error should block a merge.
`SC1091` is excluded because the scripts source bashio files that are not in
the repository.

hadolint in `validate.yml` runs with `failure-threshold: error`. Its style and
warning findings (an untagged `FROM` resolved from a build argument, apk
packages without pinned versions) are known and not being changed as part of
the release baseline; the base image decision in `decisions.md` explains the
tag choice. The Grype scope for the image scan is described in `security.md`.

