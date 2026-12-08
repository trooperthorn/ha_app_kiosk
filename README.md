# HAOS Wayland Kiosk for Home Assistant

A Home Assistant app repository (apps were formerly called add-ons) that
turns a display attached to a Home Assistant OS machine into a full-screen
dashboard panel. The app runs the Cage Wayland compositor with Chromium and
shows one Home Assistant dashboard with no desktop, address bar or window
controls around it, which suits a wall-mounted touchscreen.

The image is built from the Home Assistant base image (see
`wayland-kiosk/Dockerfile`) with a pinned, patched Cage so touch input
follows the display and its rotation. No prebuilt image is published: the
Supervisor builds it on the Home Assistant machine at install time, and
because that includes compiling Cage, the first install is slow. The app
supports amd64 and aarch64.

A watchdog reloads the page when the renderer crashes or shows a browser
error page. When the page stays blank or stops responding, it stops the
compositor so that Home Assistant restarts the app, which is why the app's
Watchdog switch should stay on. A Chromium managed policy keeps the browser
on the Home Assistant origin plus any sites listed for embedded cards, and
an optional token-protected control API lets automations turn the screen on
and off, reload the page, or open another dashboard.

## Adding this repository

In Home Assistant, go to Settings, then Apps, then App store, then the
three-dot menu, then Repositories, and add:

```
https://github.com/trooperthorn/ha_app_kiosk
```

Then install "HAOS Wayland Kiosk" from the "Local Kiosk Display" section of
the store. Before the first start, open the app's Configuration tab, select
the display's touch and pointer devices in `input_devices`, and check
`ha_url`. The "Security update: required setup before installing" section of
[wayland-kiosk/DOCS.md](wayland-kiosk/DOCS.md) lists what to review.

## Home Assistant OS app or Raspberry Pi service

The same scripts run in two places, so choose by where the display is.

| | Home Assistant OS app | Raspberry Pi systemd service |
|---|---|---|
| Display attached to | The machine running Home Assistant OS | A separate Raspberry Pi OS or Debian machine |
| Installed from | The app store, after adding this repository | A clone of this repository, with `pi/install.sh` |
| Options live in | The app's Configuration tab | `/etc/ha-kiosk/options.json` |
| `ha_url` | Defaults to `http://homeassistant:8123` on the private app network | Required; set it to the Home Assistant address |
| Code | `wayland-kiosk/` | The same `wayland-kiosk/` scripts, plus `pi/` for the service and installer |

The Raspberry Pi service is for a panel that is not cabled to the Home
Assistant server. The short version, on a Pi with Raspberry Pi OS Lite
(64-bit) and SSH enabled:

```sh
sudo apt-get install -y git
git clone https://github.com/trooperthorn/ha_app_kiosk.git
cd ha_app_kiosk
sudo bash pi/install.sh
sudoedit /etc/ha-kiosk/options.json   # set ha_url to the Home Assistant address
sudo systemctl start ha-kiosk.service
```

The Pi port has had less testing than the app: the repository's automated
checks do not run on a Pi. Read "What has and has not been tested" in
[pi/README.md](pi/README.md) before relying on it.

## Documentation

- [wayland-kiosk/DOCS.md](wayland-kiosk/DOCS.md): every app option, the
  navigation lock and `allowed_origins`, login, time zone, touch and
  rotation, the control API, and diagnostics. The app store shows this file
  on the app's Documentation tab.
- [pi/README.md](pi/README.md): the full Raspberry Pi guide, from preparing
  the SD card to every key in `options.json`.
- [docs/README.md](docs/README.md): index of the maintainer documentation.
- [docs/design.md](docs/design.md): why options are read from
  `/data/options.json`, how touch is mapped to the display, and the watchdog
  and profile-recovery design.
- [docs/operations.md](docs/operations.md): what each runtime mechanism does,
  for someone debugging a panel.
- [docs/security.md](docs/security.md): trust boundaries, AppArmor
  confinement, the security rating, and the hardware checks still required.
- [docs/decisions.md](docs/decisions.md): fixes that were tried, rejected or
  reverted, and why.
- [wayland-kiosk/CHANGELOG.MD](wayland-kiosk/CHANGELOG.MD): release history.
- [SECURITY.md](SECURITY.md): how to report a vulnerability.

`display-kiosk.yaml` is a Home Assistant theme for the kiosk user's profile.
It keeps popups opaque and readable in both dark and light mode; see
"Always-dark browser" in [wayland-kiosk/DOCS.md](wayland-kiosk/DOCS.md).
[wayland-kiosk/README.md](wayland-kiosk/README.md) is the short introduction
the app store shows for the app.

## Credits

The `display-kiosk` theme in `display-kiosk.yaml` is based on the
`minimalist-desktop` theme from
[UI-Lovelace-Minimalist](https://github.com/UI-Lovelace-Minimalist/UI)
(MIT). The app builds [Cage](https://github.com/cage-kiosk/cage) 0.3.1
(MIT) with this repository's patch,
`wayland-kiosk/cage-map-unassigned-input.patch`. The control API was
inspired by the REST server in
[HAOS-kiosk](https://github.com/puterboy/HAOS-kiosk) by Jeff Kosowsky; it
began as a Wayland port of that server and has since been rewritten, and
its command names and several option names still follow HAOS-kiosk. See
[NOTICE.md](NOTICE.md) for the full notices.

## License

This project is licensed under the Apache License 2.0. See
[LICENSE](LICENSE) and [NOTICE.md](NOTICE.md). Copies of both are kept in
`wayland-kiosk/`, the folder Supervisor builds the app from, and the built
image carries them, with Cage's MIT notice, under
`/usr/share/doc/ha_app_kiosk/`. Third-party material keeps its own
licence, as NOTICE.md describes.
