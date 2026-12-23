#!/bin/bash
set -euo pipefail

mkdir -p /run/cups /run/dbus /var/spool/cups /var/cache/cups /var/log/cups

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

if [ -n "${PRINTER_URI:-}" ]; then
    uri="$PRINTER_URI"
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

exec /usr/local/bin/watcher.sh
