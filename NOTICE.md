# Notices

HAOS Wayland Kiosk (ha_app_kiosk)
Copyright 2026 trooperthorn

This project is licensed under the Apache License, Version 2.0. The full
text is in LICENSE.

Paths in this file are relative to the repository root. A copy of this file
and of LICENSE is kept in `wayland-kiosk/`, the app's own folder, so the
licence and these notices stay next to the app's files wherever that folder
is copied. The two copies must stay identical; `tests/test_licensing.py`
checks that they do.

This project contains material derived from the third-party sources listed
below. Each source keeps its own licence, and the derived files carry a
notice at the top that names the source and says they were modified in this
repository.

## UI-Lovelace-Minimalist

- Licence: MIT License.
- Copyright notice: Copyright (c) 2019 - 2025  Joakim Sørensen @ludeeus
- Source: https://github.com/UI-Lovelace-Minimalist/UI
- Version: the theme file
  `custom_components/ui_lovelace_minimalist/lovelace/themefiles/minimalist-desktop/minimalist-desktop.yaml`,
  which has been unchanged since commit b1033fd4 (28 October 2022) and is
  identical in release v1.5.7.
- Derived path: `display-kiosk.yaml`. The dark mode palette and the
  Minimalist color variables and their mappings come from that theme. This
  repository changed the backgrounds to black, added the dialog, Material 3
  and section spacing settings, and added a light mode.
- The full MIT notice is kept in `licenses/LICENSE.ui-lovelace-minimalist`.

## Cage

- Licence: MIT License.
- Copyright notice, as stated in Cage's LICENSE file:
  Copyright (c) 2018-2020 Jente Hidskes
  Copyright (c) 2019 The Sway authors
- Cage's `output.c`, which the patch changes, carries its own header:
  Copyright (C) 2018-2021 Jente Hidskes and Copyright (C) 2019 The Sway
  authors.
- Source: https://github.com/cage-kiosk/cage
- Version: v0.3.1, the release that `wayland-kiosk/Dockerfile` downloads,
  patches and builds.
- Derived path: `wayland-kiosk/cage-map-unassigned-input.patch`. The patch
  contains context lines from Cage's `output.c`, `seat.c` and `seat.h`, and
  it adds code that maps touch and pointer input with no assigned output to
  the kiosk's output. When it builds Cage, `wayland-kiosk/Dockerfile` also
  changes Cage's default log level in `cage.c`.
- The full MIT notice is kept in `wayland-kiosk/LICENSE.cage`.

## Acknowledgement: HAOS-kiosk

The control API in `wayland-kiosk/rest_server.py` was inspired by the REST
server in HAOS-kiosk by Jeff Kosowsky
(https://github.com/puterboy/HAOS-kiosk), which is licensed under the GNU
General Public License v2.0. It began in August 2026 as a Wayland port of
that server. The ported code has since been rewritten in this repository,
and no HAOS-kiosk code remains in this version. The control API command
names (`launch_url`, `refresh_browser`, `is_display_on`, `display_on`,
`display_off` and `screenshot`) and several option names (`ha_url`,
`ha_username`, `ha_password`, `ha_dashboard`, `browser_refresh`,
`ha_sidebar`, `ha_theme`, `dark_mode`, `screen_timeout`, `rotate_display`
and `login_delay`) still follow HAOS-kiosk; they are kept because existing
automations and app configurations use them. HAOS-kiosk is named here as a
courtesy, and no HAOS-kiosk material is offered under this project's
licence.

## Modifications

Each file derived from a source above has a notice at the top saying it was
modified in this repository. The changes themselves are recorded in the git
history and in `wayland-kiosk/CHANGELOG.MD`.
