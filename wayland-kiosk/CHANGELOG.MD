# Changelog

## Unreleased

- Licence: the project is now licensed under the Apache License 2.0
  (`LICENSE`), with third-party notices for the UI-Lovelace-Minimalist
  theme and the patched Cage in `NOTICE.md`. Both files are kept in the app
  folder, copied into the image under `/usr/share/doc/ha_app_kiosk/`, and
  installed to `/opt/ha-kiosk` by the Raspberry Pi installer. Before this,
  the repository had no licence.
- Change: the control API's request checks and the `is_display_on`,
  `display_on` and `display_off` commands were rewritten. The commands,
  their fields, the response keys and the `wlr-randr`, `killall` and
  `swayidle` commands they run are unchanged, and tests now pin them. The
  wording of error messages and log lines is new, so an automation that
  matched an old error string must match the new one (or check `success`
  instead).
- Security, behavior change: with `lock_navigation` on, the browser policy no
  longer allows subdomains of the Home Assistant host or of an
  `allowed_origins` entry. Chromium's URL filter format treats a bare host
  name as that host and every subdomain, so listing
  `https://web.weatherwise.app` also allowed
  `https://radar.web.weatherwise.app`. Host names are now written with a
  leading dot, Chromium's syntax for that host only; IP addresses already
  matched exactly. A card that loads a subdomain of a listed site now needs
  that host listed too. The option format is unchanged.
- Security: the control API and watchdog now drop from root to the `kiosk`
  user after reading the root-only options file, before opening a socket.
  A bug in the network-facing server can no longer act as root (in the
  container, or on the host with the Raspberry Pi service). The static
  screen-timeout `swayidle` also runs as `kiosk`, so `display_on`'s
  `timeout` can still replace it.
- Security (Raspberry Pi): Chromium's DevTools port is limited to root and
  the `kiosk` user with an nftables rule loaded on every start; the browser
  does not start without it. Before this, any local account or service on
  the Pi could take over the logged-in dashboard. `install.sh` now installs
  `nftables`; re-run it when updating.
- Security (Raspberry Pi), behavior change: the control API listens on
  `127.0.0.1` unless `KIOSK_API_BIND` names an address, and can serve HTTPS
  with `KIOSK_API_TLS_CERT` and `KIOSK_API_TLS_KEY`. A plain-HTTP API on a
  network address logs a warning. Pi installs that call the API from Home
  Assistant must set `KIOSK_API_BIND`; see pi/README.md. The Home Assistant
  OS app is unchanged.
- Fix: background watchers (watchdog, freeze watcher, crash monitor, memory
  reporter and others) are now held for the life of the service and
  restarted 30 seconds after an unexpected exception, which is logged with
  its traceback. Before, a task could be garbage-collected or die without a
  log line, leaving the kiosk without self-healing.
- Security: the control API validates its inputs before running anything.
  `display_on`'s `timeout` must be whole seconds from 0 to 86400 (a string
  used to return a 500, `true` started swayidle, a negative number was
  silently accepted). `wlr_randr` accepts only a fixed list of `wlr-randr`
  flags with plain-token values, in a string of at most 256 characters.
- Security: unauthenticated `GET /api/health` no longer returns
  `last_crash` (it names the page that died); send the API token to get it.
- Security: root's ownership setup of the browser home and profile now
  works through directory descriptors (`O_NOFOLLOW`, `fchown`, `os.fwalk`),
  so swapping a path for a symlink mid-setup cannot redirect it.
- Security (Raspberry Pi): `ha-kiosk.service` adds `ProtectKernelModules`,
  `ProtectKernelLogs`, `ProtectControlGroups`, `ProtectHostname`,
  `LockPersonality`, `RestrictSUIDSGID`, `RestrictRealtime`,
  `SystemCallArchitectures=native` and `RestrictAddressFamilies`.
- Fix (Raspberry Pi): `memory.events` in crash and watchdog diagnostics is
  read from the service's own cgroup instead of the host's root cgroup.
- Performance: DevTools calls share one HTTP client instead of a new
  session (and a thread for a blocking `urllib` call) each time; the process
  census keeps one session instead of opening one a minute; the crash-dump
  directory walk runs off the event loop; the freeze watcher polls
  `wlr-randr` every 5 seconds instead of 2; `run.sh` reads all options in
  one Python start instead of one per option.
- Performance: the watchdog's display probe, which runs on the dashboard's
  own main thread every 30 seconds, stops at the first visible content
  instead of calling `getComputedStyle` and `getBoundingClientRect` on every
  element. On a 9,000-element dashboard with nested shadow roots the walk
  went from about 31 ms per check to under 0.1 ms, with identical answers on
  every test page.
- Performance: with `screen_timeout` at 0 the freeze watcher polls once and
  then idles until an API display command could blank the output, instead
  of starting `wlr-randr` every 5 seconds (about 17,000 processes a day).
- Performance: the memory reporter samples `/proc` in a thread, reading
  each process's `comm` and only Chromium's `statm` instead of every
  process's full `status` file.
- Image: `py3-pip` is a build-only dependency removed in the same layer, so
  pip and its vendored packages are no longer in the image.

- Fix: with `lock_navigation` on (the default), a dashboard card that embeds
  another site in an iframe, such as `https://web.weatherwise.app`, showed
  Chromium's blocked page in the frame, because the managed policy allowed
  only the Home Assistant origin. New option `allowed_origins` lists extra
  exact origins (`scheme://host[:port]`, no paths or wildcards) that frames
  may load. Invalid entries stop startup with a message naming each one,
  even while the lock is off. The startup log now reports "Navigation
  lockdown ON; allowed origins: ..." or "Navigation lockdown OFF", and warns
  when the list is set while `return_to_dashboard` is 0. The control API's
  `launch_url` stays limited to the Home Assistant origin, its refusal
  message now says so, and it falls back to the dashboard address instead of
  a hard-coded loopback URL.
- Startup validation now reports every invalid setting in one message
  instead of stopping at the first, and the credentials error names
  `auth_method`.
- Crash lines now say which page died and what it logged just before. The
  crash monitor records each DevTools target's URL (scheme, host and path
  only; queries and fragments carry auth codes) and attaches to page
  targets to keep their last 8 uncaught exceptions and `console.error`
  calls, redacted and capped at 200 characters each. Ten seconds after a
  crash it names the newest crashpad minidumps under
  `/data/chromium-profile/Crash Reports` so one can be pulled for
  symbolization. Chromium release builds print nothing for a failed
  `CHECK`, so the renderer SIGILL crashes (21 in three hours on a live
  install) could not be tied to a dashboard card before.
- Add Intel's iHD VA-API driver (`intel-media-driver`, amd64 only) next to
  Mesa's AMD backend, so camera video decodes on the GPU on Intel hosts too.
  A live move from an AMD Ryzen host to an Intel i5-8250U (UHD 620) showed
  the startup probe failing on both `iHD` and `i965` and every stream
  falling back to CPU. The AMD backend stays, so the image works on either.
- Pass `--disable-features=GCM`, which docs/operations.md already listed but
  the launcher never set; this ends the repeated `DEPRECATED_ENDPOINT` and
  `QUOTA_EXCEEDED` registration errors.
- New `legacy_drm_commit` option (default off) sets `WLR_DRM_NO_ATOMIC=1`
  for GPUs whose atomic commits keep failing with `Resource busy`.
- Document the expected startup log noise (system D-Bus, sandboxed
  Fontconfig, crashpad) and that renderer SIGILL crashes are Chromium
  assertions, not a CPU incompatibility.
- Log a Chromium process census: one line whenever a child process or
  DevTools target appears or disappears (`SystemInfo.getProcessInfo` and
  `Target.getTargets` over CDP, once a minute, read-only). The host journal
  records every Chromium child that dies (a live install showed a renderer
  ending with SIGILL every 10-30 minutes, 1,107 times in twelve days) but
  not which child it was; the census line says whether the dashboard's
  own page target survived, which is the difference between a crashing
  dashboard and a discarded spare or worker renderer.
- AppArmor: allow the root setup's directory reads on `/` and
  `/root/.cache`, and the browser's read of `/etc/machine-id` and `/data/`;
  quietly deny Chromium's startup probes of `/usr/lib/chromium/extensions/`
  and `/proc/*/clear_refs`. All were denials in a live install's audit log.
- Add a Time zone setting defaulting to America/Chicago for Central Time
  with automatic daylight saving changes, even if inherited TZ is UTC.
- Resolve regular localtime files and skip invalid inherited zone names;
  avoid replacing host-mounted timezone files during startup.
- Log Chromium's actual timezone and local time after browser startup.
- Fix: the browser could show UTC even when the container's own clock was
  correct. `/etc/localtime` (which Supervisor typically bind-mounts,
  independent of any `TZ` variable) is enough for `date` but not reliably
  for Chromium's bundled ICU. The app now resolves a zone name from `TZ`,
  `/etc/timezone`, or the `/etc/localtime` symlink target, and exports it as
  `TZ`, the one signal Chromium does honor, for every child process.
- Fix: the kiosk could sit on a Chromium error page indefinitely after Home
  Assistant restarted. The watchdog only tested whether the renderer was
  responsive, and an error page is a healthy renderer, so nothing recovered
  it until a manual reload or the next `browser_refresh` (default: over
  three hours). It now reads the document URI each cycle and reloads a
  `chrome-error://` page within ~30s, retrying while Core is still down.
- Fix: a crashed renderer waited for the second failed probe before being
  reloaded, leaving a dead screen for a minute or more. The reload now
  happens on the first failed probe, once per episode so a slow dashboard is
  not put into a reload loop. Escalation to a container restart is unchanged.
- Add a memory line to the log every 30 minutes (container usage against the
  limit, Chromium RSS, peak) and the same counters to `/api/health`, so
  "is this a resource problem" is answerable from the add-on log.
- `dark_mode` is now applied: it starts Chromium with `--force-dark-mode` so
  the browser reports `prefers-color-scheme: dark`. Home Assistant follows
  that only when the kiosk user's theme mode is Auto; see DOCS.md.
- Add `lock_navigation`: a Chromium managed policy that blocks every URL
  except the origin of `ha_url`, plus `--block-new-web-contents` and
  policy-level blocks on popups, downloads, printing, incognito, sign-in,
  sync, autofill and the password manager. Off by default. The control
  API's `launch_url` refuses off-origin URLs while it is on.
- Add `return_to_dashboard`: seconds between checks that the browser is
  still on the dashboard path, navigating it home when it is not. Covers
  in-frontend wandering (Settings, Developer tools), which no browser URL
  policy can see. `0` (default) disables it. See DOCS.md for why a
  non-admin Home Assistant user is the real fix.
- Fix: the dashboard clock could show UTC. The app now applies the time zone
  the Supervisor passes from Home Assistant to /etc/localtime and
  /etc/timezone at startup and logs it; DOCS.md explains the per-user
  profile setting that decides which zone the clock follows.

## KNOWN ISSUES
- Install slower to add chrome, 1-5 minutes. I can't fix that.

## 2026.09.12.2 - Restart after browser crashes and blank pages

- Restart the kiosk after a recorded Chromium target crash, even if JavaScript responds again.
- Check visible content in open shadow roots and animation progress; reload once and restart after repeated failures using the same final rendering check.
- Preserve intentional display-off behavior and require Home Assistant Watchdog for app restart recovery.
- Read the debug logging option locally without requesting Supervisor API access.
- Add regression coverage for blank pages, hidden content, shadow DOM, and the real watchdog stopping Cage under AppArmor.
- Software rendering checks cannot verify physical monitor output; extended device validation remains necessary.

## 2026.09.12.1 - Runtime recovery and diagnostics

- Permit the browser crash handler capability check inside its AppArmor profile without granting the container SYS_PTRACE privilege; retain CDP exit diagnostics and browser sandboxing.
- Restore scoped ALSA/PulseAudio configuration access and install the PulseAudio ALSA plugin.
- Permit browser netlink device/network monitoring without host network or NET_ADMIN.
- Configure font discovery explicitly and permit read-only system font caches.
- Start a private desktop D-Bus session; disable browser notifications/push background mode.
- Add browser crash status/code and OOM-counter diagnostics, including memory at watchdog failures.
- Apply Central Time before app logs, clarify memory/API/authentication messages, and make detailed compositor logging optional.
- Exercise sustained canvas/font/audio rendering and intentional crash/reload recovery in CI.
- Physical kiosk crash resolution requires an extended device run; crash diagnostics no longer depend on ptrace.

## 2026.09.11.5 - Internal app address logging

- Log the app internal IP addresses and route-selected source address toward
  Home Assistant, with exact-host CIDR entries for trusted-user authentication.
- Network diagnostics are bounded and nonfatal; no new permissions or API token
  are needed. Document direct-route versus proxy/NAT address differences.

## 2026.09.11.4 - Device discovery startup fix

- Permit reading DRM/input directory listings under AppArmor, including DRM
  enumeration by Chromium. Selected device-node access stays unchanged.
- Make diagnostic DRM/input listings nonfatal when access is unavailable.
- Exercise startup with device-directory fixtures under enforced AppArmor;
  headless CI previously skipped these branches because the directories were absent.

## 2026.09.11.3 - HAOS AppArmor installation compatibility

- Target AppArmor policy ABI 3.0 and remove the unsupported 4.x userns rule
  that prevents HAOS from installing the app. Keep AppArmor enforcement and
  Chromium namespace/seccomp sandboxing enabled.
- Test profile parsing on AppArmor 3.x as well as enforced startup on 4.x,
  including Supervisor-style repository-prefixed profile names.

## 2026.09.11.2 - Security isolation (breaking setup change)

- Move to the private app network; select GPU/input devices and update control
  automations before starting. The old loopback trusted-login rule no longer applies.
- Run Cage/Chromium as a non-root desktop user with sandboxing and a custom
  AppArmor profile; remove unused writable shared mounts and service tokens.
- Add Allow HTTP (default on), explicit self-signed certificate trust (default
  off), and Enable audio (default on). Global TLS bypass is retired.
- Require authentication for the optional control API, reject browser-origin
  and malformed requests, and verify the HA origin before credential entry.
- Gate release on security checks, remove vulnerability exclusions and unused
  vulnerable tempio, pin the base digest and aiohttp, retain full scan reports.
- Expected Supervisor rating 8/8 when the custom profile is active; Protection
  mode stays enabled. Physical HAOS display/AppArmor acceptance remains required.

## 2026.09.06.1
- Fix: touchscreen pinch could zoom the whole dashboard. Chromium now starts
  with `--disable-pinch`, and any zoom level persisted in the profile is
  reset at startup. See docs/operations.md, Chromium launch flags.

## 2026.09.03.1
- Migrate build.yaml to the Dockerfile (build.yaml is retired since the
  2026-04-02 builder migration); BUILD_FROM stays on the generic
  `base:latest` tag, which tracks Alpine edge -- the Cage build needs
  wlroots0.20-dev, which does not exist on a pinned stable Alpine branch.
- Fix: aiohttp installed via pip instead of the apk py3-aiohttp package,
  which was pinned to a version with a published High-severity fix.
  Dropped py3-requests, which was never imported.
- Add apk upgrade before installing packages so the image picks up current
  Alpine security patches.
- Add CI: Test, Validate, and Security workflows (syntax/lint, Dockerfile
  lint, CodeQL, bandit, ShellCheck, and a Grype image scan scoped to
  findings with an available fix), plus a Release workflow that tags and
  publishes a GitHub Release on merge to main.
- Move long code comments into docs/ (design, operations, security,
  decisions); see docs/README.md.

## 2026.09.01.4
- Fix: prevent Chromium watchdog false-positive restarts. CDP commands are
  serialized, renderer checks have a 15-second deadline, a page reload is
  attempted before restart, and a final 30-second probe must also fail before
  Cage is terminated. Expected CDP timeouts no longer dump tracebacks.

## 2026.09.01.3
- Add the Mesa Gallium VA-API driver so AMD systems can hardware-decode
  Home Assistant camera streams through Chromium instead of falling back to
  CPU decoding. Startup now probes the render node with `vainfo` and logs
  the detected driver or an explicit CPU-fallback warning.
- Rename and document `api_token` in the UI as the kiosk control API token.
  It is an app-local shared secret, not a Home Assistant long-lived access
  token, and is now rendered as a password field.
- Harden the Chromium watchdog against false-positive restarts. CDP commands
  are serialized, renderer checks have a 15-second deadline, a page reload
  is attempted before restart, and a final 30-second probe must also fail
  before Cage is terminated. Expected CDP timeouts no longer dump tracebacks.

## 2026.09.01.2
- Fix: remove accidental zero destination blob IDs from the bundled Cage
  patch. GNU `patch` interpreted those Git metadata lines as file deletions,
  applied the hunks, then exited with status 1 before Meson could run.

## 2026.09.01.1
- Fix: load validated add-on options directly from `/data/options.json`.
  Startup no longer calls the Supervisor options API, receives repeated
  403 responses, loses non-default settings, or waits five minutes before
  applying rotation.
- Fix: apply the output transform from Cage's launcher before Chromium
  creates its Wayland surface. This avoids the delayed landscape-to-portrait
  resize which coincided with a renderer SIGTRAP in field testing.
- Fix: Chromium now launches with `--app=<url>`, `--kiosk`, and
  `--start-fullscreen`. App mode removes the tab strip and address bar even
  when Chromium's early Wayland fullscreen request remains maximized.
- Fix: build a pinned Cage 0.3.1 with a small compositor patch which maps
  input devices lacking a `WL_OUTPUT` property to the auto-discovered DRM
  connector. This fixes ILITEK touch panels logging `cannot be mapped to an
  output device` and allows output rotation to transform touch coordinates.
- Fix: the REST server now starts with the compositor's `WAYLAND_DISPLAY`,
  `launch_url` actually navigates through CDP, and `display_on` no longer
  waits on a long-running swayidle process until timeout.
- Implemented the previously inert `browser_refresh` option.
- Added per-architecture build bases and documented the trusted-proxy versus
  trusted-networks loopback conflict discovered during authentication tests.

## 2026.08.30.1
- Fix (second attempt, the sed-based one did not hold in the field): tab
  stacking from crash-session restore. The profile's exit state is now
  patched with a real JSON edit via python3 (immune to formatting
  differences that sed missed), `session.restore_on_startup` is pinned to
  the New Tab page, and the saved tab-session snapshots
  (`Default/Sessions`) are deleted before every launch -- a kiosk never
  wants tab restore, and those files are what stacked tabs are rebuilt
  from. Login cookies and Local Storage (Browser Mod ID) are untouched.
- New: the add-on now logs the browser's actual open pages (the "address
  bar" contents) at ~30s and ~90s after launch, via the DevTools target
  list -- so stacked tabs, redirects, and login pages can be diagnosed
  from the add-on log without photographing the screen. A healthy boot
  reports exactly one page.
- DOCS: added the working `auth_providers` example for trusted_networks
  auto-login. Provider ORDER matters: `trusted_networks` must be listed
  before `homeassistant`, or the login screen serves the password form by
  default and never bypasses. Requires a full Core restart after editing.

## 2026.08.24.2
- Boot ordering: run.sh now waits (up to 5 minutes) for `ha_url` to serve
  an HTTP response before launching the browser. At a cold boot, Core is
  launched before this add-on but often is not serving yet, and Chromium
  never retries a failed connection on its own, so a host reboot used to
  park the kiosk on a dead "connection refused" page.
- Fix: the script-level `screen_timeout` fallback was 600 while the
  documented default (config.yaml) is 0, so any boot with the Supervisor
  API down started blanking the screen after 10 minutes. Fallback now
  mirrors the default (0, disabled), same principle as the rotate_display
  fallback fix in 2026.08.24.1.
- Wired the `ha_dashboard` option into the loaded URL (it was accepted by
  the schema but read nowhere). Default `lovelace` lands the kiosk on
  Home Assistant's Overview dashboard.
- Exported HOME=/root: Chromium expects HOME for its NSS certificate
  store, and the chromium-browser wrapper retained as the launch fallback
  checks `stat -c %u -L ${XDG_CONFIG_HOME:-${HOME}}`; with HOME unset that
  ran with no file argument (the actual trigger for the BusyBox usage-text
  dump) and its `[ $(...) -eq 0 ]` test collapsed to the
  "sh: 0: unknown operand" error. The fallback path is now clean too.
- DOCS: added an honest option-status table (browser_refresh, ha_sidebar,
  ha_theme, and dark_mode are accepted by the schema but not applied yet),
  a boot/reboot behavior section (Start on boot + Watchdog toggles, the
  new HTTP wait), and a Browser Mod section with a worked camera-popup
  automation example.

## 2026.08.24.1
- Fix: `rotate_display` falling back to `normal` on a boot-time Supervisor
  API outage, even though this kiosk's actual default is `right`
  (config.yaml's `options.rotate_display`). The script-level fallback in
  run.sh hardcoded "normal" separately from that default -- changed it to
  "right" so an outage never silently un-rotates the display.
- Fix: the BusyBox `stat` usage/help text dumping into the log on every
  boot, immediately followed by `sh: 0: unknown operand`. Root cause
  (verified against Alpine's aports APKBUILD): `chromium` and
  `chromium-browser` on PATH are both symlinks to the same
  `chromium-launcher.sh` wrapper, whose root-user safety check
  (`stat -c %u -L "$HOME"`) uses a `-L` flag this image's BusyBox `stat`
  applet doesn't support. Chromium is now launched directly at
  `/usr/lib/chromium/chromium` (the exact path the wrapper itself resolves
  to and execs), skipping the wrapper and its broken check entirely --
  with a runtime fallback to `chromium-browser` if that path is ever
  missing, so a future package layout change degrades to log spam rather
  than failing to start.
- Fix (log-spam reduction): the rotation and screen-timeout recovery
  polling (added in 2026.08.20.4/.5) ran as two fully independent loops,
  each calling `bashio::config` on its own schedule -- roughly doubling
  the "Unable to access the API, forbidden" lines bashio itself logs on
  every failed call during a long Supervisor outage. Note: `2>/dev/null`
  on those calls never actually suppressed bashio's own log output --
  bashio's log functions (lib/log.sh) write straight to a file descriptor
  saved before any redirection happens, so there was never a way to
  silence them from here, only to make fewer calls. Replaced both loops
  with ONE shared poller with an initial 30s delay and backoff
  (15/15/30/30/60/60/60s, ~5 minutes total) instead of a flat 5s interval
  -- about 8 total calls across a bad outage instead of up to 120.
- Confirmed benign, left as-is: the dbus "Failed to connect to the bus"
  lines (no D-Bus daemon in this container; Chromium degrades gracefully)
  and the Vulkan/libvk_swiftshader warnings (no software Vulkan renderer
  installed; irrelevant since GPU rendering via amdgpu/EGL already works).

## 2026.08.23.2
- Fix: Chromium restored previous-session tabs on top of the kiosk URL
  (URL visible in multiple tabs, address bar showing -- i.e. kiosk
  presentation broken). Cause: the persistent profile added earlier means
  Chromium remembers its session, and a kiosk container never exits
  cleanly, so every boot looked like a crash recovery and stacked one
  more tab. run.sh now rewrites the profile's exit state to "clean"
  before every launch and adds `--disable-session-crashed-bubble` /
  `--hide-crash-restore-bubble`. If tabs already accumulated from before
  this fix, one more restart clears them.

## 2026.08.23.1
- Silenced Chromium's GCM phone-home log spam ("Registration response
  error message: DEPRECATED_ENDPOINT / PHONE_REGISTRATION_ERROR") at the
  source with `--disable-background-networking`,
  `--disable-component-update` and `--disable-features=GCM` (same fix as
  chromiumembedded/cef#4078). These services are useless on a kiosk.
  Deliberately did NOT add `--log-level=3` -- that only hides ERROR
  output, and ERROR lines have repeatedly been the diagnostic signal for
  real bugs in this add-on.
- Added `--disable-dev-shm-usage`: Docker's default 64MB /dev/shm can be
  exceeded by Chromium rendering a large dashboard, crashing tabs; this
  makes Chromium use /tmp instead.

## 2026.08.20.5
- Extended the Supervisor-API recovery polling for rotation and
  screen-timeout from ~60s to ~5 minutes: the startup window in which the
  Supervisor rejects the add-on's token (403) has been observed to exceed
  one minute in the field, and applying rotation late beats never.
- FAQ, verified: the API "forbidden" errors are NOT a wrong port (bashio
  talks to `http://supervisor/`, injected by Supervisor -- a 403 means the
  request arrived and was answered) and are NOT affected by Protection
  Mode (Supervisor validates the token before any privilege/role check,
  so disabling protection changes nothing about them).

## 2026.08.20.4
- Fix: rotation and screen-timeout now recover when the Supervisor API
  rejects the add-on token during the startup window (403 at boot, 200
  shortly after -- confirmed in the field with a direct curl test). The
  rotation and swayidle background tasks re-read their option after the
  compositor is up, polling up to ~60s for the API to recover, instead of
  being stuck with boot-time fallback values (`rotate_display` "normal",
  `screen_timeout` 600) for the whole run.
- Fix: `wlr-randr --output *` is not valid -- wlr-randr has no wildcard
  support and fails with "unknown output *" (seen in the field when the
  swayidle timeout fired). Screen blanking and the REST `display_on` /
  `display_off` endpoints therefore never worked. All of them now target
  the discovered connector name, passed to rest_server.py via the
  KIOSK_OUTPUT environment variable.
- Added the `xwayland` package so Cage stops logging "Cannot find Xwayland
  binary /usr/bin/Xwayland" at every start (Chromium runs native Wayland;
  this only silences the error and covers X11 fallback paths).

## 2026.08.20.3
- **Fix (root cause of "Found 0 GPUs" / EPERM on /dev/dri)**: the
  `devices:` list used the legacy Docker triplet syntax on directories
  (`/dev/dri:/dev/dri:rwm`). Modern Supervisor resolves each entry against
  its udev hardware database and SILENTLY skips anything that isn't an
  existing individual device node -- so the add-on ran with zero device
  grants and every open() of /dev/dri/card0 failed with "Operation not
  permitted" from the cgroup v2 device filter (verified in Supervisor
  source: docker/app.py cgroups_rules -> hardware get_by_path ->
  HardwareNotFound -> debug-level skip). Replaced with explicit per-node
  paths (/dev/dri/card0, card1, renderD128/129, /dev/input/event0-25),
  the same proven format the HAOS-kiosk X11 add-on uses; nonexistent
  nodes are skipped harmlessly.
- Removed the udev touch-calibration block from run.sh entirely. With
  `udev: true`, Supervisor bind-mounts the HOST's /run/udev read-only, so
  container-written udev rules are invisible to the host udevd and
  `udevadm control` can only hang (the "Terminated timeout 5 udevadm" log
  line). It is also unnecessary under Wayland: wlroots applies the output
  transform to touchscreen input automatically, so `wlr-randr --transform`
  rotates display and touch together.

## 2026.08.20.2
- **Revert**: removed `apparmor: false` (added in 2026.08.20.1). Confirmed
  by a field log that it broke `/dev/dri` device cgroup access (Supervisor
  ties cgroup device rules to the AppArmor profile), crashing Cage on every
  boot with `Failed to open device: '/dev/dri/card0': Operation not
  permitted`. The udev rule write it was meant to unblock actually works
  fine under the default confined profile.
- Fix: `swayidle` was started before Cage's Wayland socket existed, so it
  failed instantly every run ("Unable to connect to the compositor").
  It now waits for the socket the same way the rotation logic already did
  (both now share one `wait_for_wayland_socket` helper).
- Fix: `udevadm control --reload-rules` / `udevadm trigger` had no timeout
  and were observed hanging ~60s waiting for a reply that never came,
  adding a full minute to every boot. Both are now bounded with `timeout 5`.
- Improved the Supervisor-API-unreachable log message to call out the
  stale-registration-after-slug-change case (see Known Issues) alongside
  the existing transient-race case.

## 2026.08.20.1
- Fix (see revert above): add-on failed to start ("app fails to load")
  because the touch calibration udev rule write to /etc/udev/rules.d/ was
  believed to be denied by the Supervisor's default AppArmor confinement.
  Set `apparmor: false` in config.yaml and made the rule write non-fatal in
  run.sh.

## v1.999 - August 2026

- Initial private release
