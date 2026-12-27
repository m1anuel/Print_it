#!/bin/bash
set -euo pipefail

INBOX="${INBOX:-/inbox}"
PRINTER_NAME="${PRINTER_NAME:-PrintInbox}"
WEBUI_PORT="${WEBUI_PORT:-8080}"
STATE_FILE="${PRINTER_STATE_FILE:-$INBOX/.print_it/printer}"

export INBOX PRINTER_NAME WEBUI_PORT

mkdir -p /run/cups /run/dbus /run/avahi-daemon /var/spool/cups /var/cache/cups /var/log/cups "$INBOX"

# Remove stale PID/socket files left behind by a container restart
rm -f /run/dbus/pid /run/dbus/system_bus_socket \
      /run/avahi-daemon/pid /run/avahi-daemon/socket \
      /run/cups/cupsd.pid /run/cups/cups.sock

# D-Bus + Avahi for mDNS/DNS-SD printer discovery
dbus-daemon --system --fork
avahi-daemon --daemonize --no-chroot

cupsd

for _ in $(seq 1 30); do
    [ -S /run/cups/cups.sock ] && break
    sleep 0.5
done

discover_printer() {
    local uri i
    for i in $(seq 1 30); do
        if [ -n "${PRINTER_MATCH:-}" ]; then
            uri="$(timeout 8 ippfind -T 5 2>/dev/null | grep -i "$PRINTER_MATCH" | head -n1 || true)"
        else
            uri="$(timeout 8 ippfind -T 5 2>/dev/null | head -n1 || true)"
        fi
        if [ -n "$uri" ]; then
            echo "$uri"
            return 0
        fi
        sleep 2
    done
    return 1
}

saved_uri=""
if [ -r "$STATE_FILE" ]; then
    saved_uri="$(head -n1 "$STATE_FILE" 2>/dev/null | tr -d '\r\n' || true)"
fi

if [ -n "${PRINTER_URI:-}" ]; then
    uri="$PRINTER_URI"
elif [ -n "$saved_uri" ]; then
    uri="$saved_uri"
else
    uri="$(discover_printer)" || {
        echo "Print_it: kein IPP-Drucker per mDNS gefunden" >&2
        exit 1
    }
fi

echo "Print_it: verwende Drucker $uri"
lpadmin -p "$PRINTER_NAME" -E -v "$uri" -m everywhere \
    || lpadmin -p "$PRINTER_NAME" -E -v "$uri" -m raw
lpadmin -d "$PRINTER_NAME"
cupsenable "$PRINTER_NAME" || true
cupsaccept "$PRINTER_NAME" || true

echo "Print_it: WebUI unter http://<Server-IP>:$WEBUI_PORT/"
python3 /usr/local/bin/webui.py &

exec /usr/local/bin/watcher.sh
