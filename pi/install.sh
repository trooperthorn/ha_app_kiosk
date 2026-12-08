#!/usr/bin/env bash
# Install, update, or remove the kiosk as a systemd service on Raspberry Pi
# OS or Debian. Run it from a checkout of this repository:
#
#   sudo pi/install.sh              install or update in place
#   sudo pi/install.sh --dry-run    print every command, change nothing
#   sudo pi/install.sh --uninstall  remove the service and program files
#
# See pi/README.md for what each step is for.

set -euo pipefail

PREFIX=/opt/ha-kiosk
CONF_DIR=/etc/ha-kiosk
STATE_DIR=/var/lib/ha-kiosk
UNIT=/etc/systemd/system/ha-kiosk.service
POLICY_DIRS=(/etc/chromium/policies/managed /etc/chromium-browser/policies/managed /etc/opt/chrome/policies/managed)

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
APP_SRC="$HERE/../wayland-kiosk"

MODE=install
DRY_RUN=false
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=true ;;
        --uninstall) MODE=uninstall ;;
        -h|--help) sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown argument: $arg" >&2; exit 2 ;;
    esac
done

run() {
    if $DRY_RUN; then
        printf 'would run:'; printf ' %q' "$@"; printf '\n'
    else
        "$@"
    fi
}

if ! $DRY_RUN && [ "$(id -u)" -ne 0 ]; then
    echo "Run this script as root (sudo)." >&2
    exit 1
fi

if [ "$MODE" = uninstall ]; then
    echo "Removing the service and ${PREFIX}."
    echo "Kept: ${CONF_DIR} (your options, which may hold a password and API token),"
    echo "      ${STATE_DIR} (the browser profile and login session), the kiosk user,"
    echo "      and every apt package. Remove those by hand if you want them gone."
    run systemctl disable --now ha-kiosk.service || true
    run rm -f "$UNIT"
    run rm -rf "$PREFIX"
    run rm -f "${POLICY_DIRS[@]/%//kiosk-security.json}"
    if command -v nft >/dev/null 2>&1; then
        run nft delete table inet ha_kiosk_cdp 2>/dev/null || true
    fi
    run systemctl daemon-reload
    echo "The distribution's seatd.service was disabled at install time and is left disabled."
    exit 0
fi

if [ ! -f "$APP_SRC/run.sh" ]; then
    echo "Cannot find ${APP_SRC}/run.sh; run this script from a full checkout." >&2
    exit 1
fi

# Raspberry Pi OS 12 names the browser package chromium-browser; Debian and
# Raspberry Pi OS 13 name it chromium.
CHROMIUM_PKG=chromium
if ! apt-cache show chromium >/dev/null 2>&1 && apt-cache show chromium-browser >/dev/null 2>&1; then
    CHROMIUM_PKG=chromium-browser
fi

# psmisc supplies killall, which the watchdog uses to stop Cage.
# libnss3-tools supplies certutil for the self-signed certificate option.
# dbus-daemon supplies dbus-run-session.
# nftables supplies nft, which run.sh uses to limit Chromium's DevTools port
# to the kiosk user; run.sh refuses to start the browser without it.
PACKAGES=(
    cage "$CHROMIUM_PKG" seatd xwayland wlr-randr wtype swayidle
    python3 python3-aiohttp curl openssl libnss3-tools dbus-daemon psmisc
    nftables tzdata fontconfig fonts-noto-core fonts-noto-color-emoji
)
run apt-get update
run apt-get install -y --no-install-recommends "${PACKAGES[@]}"

if id kiosk >/dev/null 2>&1; then
    echo "User 'kiosk' already exists; the browser will run as that account."
else
    run useradd --system --user-group --home-dir "$STATE_DIR/browser-home" --no-create-home \
        --shell /usr/sbin/nologin kiosk
fi

run install -d -m 0755 "$PREFIX" "$PREFIX/app" "$PREFIX/bin" "$STATE_DIR" "${POLICY_DIRS[@]}"
run install -d -m 0700 "$CONF_DIR"
run install -m 0755 "$APP_SRC/run.sh" "$APP_SRC/launch-browser.sh" "$PREFIX/app/"
run install -m 0644 "$APP_SRC"/*.py "$PREFIX/app/"
# The licence and notices go with the installed program files.
run install -m 0644 "$APP_SRC/LICENSE" "$APP_SRC/NOTICE.md" "$PREFIX/"
run install -m 0755 "$HERE/bashio" "$PREFIX/bin/bashio"
run install -m 0644 "$HERE/ha-kiosk.service" "$UNIT"

if [ -e "$CONF_DIR/options.json" ]; then
    echo "Keeping the existing ${CONF_DIR}/options.json."
else
    run install -m 0600 "$HERE/options.example.json" "$CONF_DIR/options.json"
fi

# run.sh starts its own seatd with the kiosk group, exactly as it does in the
# container; the packaged seatd.service would hold the same socket.
if systemctl list-unit-files seatd.service >/dev/null 2>&1; then
    run systemctl disable --now seatd.service
fi

run systemctl daemon-reload
run systemctl enable ha-kiosk.service

if [ "$(systemctl get-default 2>/dev/null)" = graphical.target ]; then
    echo
    echo "WARNING: this system boots to a desktop (graphical.target). The desktop"
    echo "session and the kiosk cannot both drive the display. Boot to the console"
    echo "instead with: sudo systemctl set-default multi-user.target"
fi

cat <<EOF

Installed. The service is enabled but not started.

  1. Edit ${CONF_DIR}/options.json and set ha_url to your Home Assistant server.
  2. Start it:       sudo systemctl start ha-kiosk.service
  3. Watch the log:  journalctl -u ha-kiosk.service -f
EOF
