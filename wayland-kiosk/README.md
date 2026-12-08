# HA-Kiosk

Home Assistant Kiosk - Wayland and Chromium

![image](logo.png)

See [DOCS.md](DOCS.md) for configuration and user-facing behavior, and
[../docs/README.md](../docs/README.md) for the architecture, operations,
security, and decisions documentation.

## Credits

The `display-kiosk` theme in `display-kiosk.yaml` is based on the
`minimalist-desktop` theme from
[UI-Lovelace-Minimalist](https://github.com/UI-Lovelace-Minimalist/UI)
(MIT). The app builds [Cage](https://github.com/cage-kiosk/cage) 0.3.1
(MIT) with this repository's patch, `cage-map-unassigned-input.patch`. The
control API was inspired by the REST server in
[HAOS-kiosk](https://github.com/puterboy/HAOS-kiosk) by Jeff Kosowsky; it
began as a Wayland port of that server and has since been rewritten, and
its command names and several option names still follow HAOS-kiosk. See
[NOTICE.md](NOTICE.md) for the full notices.

## License

Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
