#!/bin/bash
set -euo pipefail

INBOX="${INBOX:-/inbox}"
PRINTER_NAME="${PRINTER_NAME:-PrintInbox}"
WEBUI_PORT="${WEBUI_PORT:-8080}"
STATE_FILE="${PRINTER_STATE_FILE:-$INBOX/.print_it/printer}"
QUEUE_FILE="${PRINTER_QUEUE_FILE:-$(dirname "$STATE_FILE")/queue}"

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

configure_printer() {
    local queue="$1" uri="$2"
    echo "Print_it: verwende Drucker $queue ($uri)"
    lpadmin -p "$queue" -E -v "$uri" -m everywhere \
        || lpadmin -p "$queue" -E -v "$uri" -m raw
    lpadmin -d "$queue"
    cupsenable "$queue" || true
    cupsaccept "$queue" || true
}

saved_uri=""
if [ -r "$STATE_FILE" ]; then
    saved_uri="$(head -n1 "$STATE_FILE" 2>/dev/null | tr -d '\r\n' || true)"
fi
saved_queue=""
if [ -r "$QUEUE_FILE" ]; then
    saved_queue="$(head -n1 "$QUEUE_FILE" 2>/dev/null | tr -d '\r\n' || true)"
fi

if [ -n "$saved_uri" ]; then
    # Queue name is derived automatically from the selected printer; PRINTER_NAME is only
    # the fallback for state saved by older versions without a queue file.
    configure_printer "${saved_queue:-$PRINTER_NAME}" "$saved_uri"
else
    # No saved choice yet: select automatically only when exactly one IPP printer is found.
    # With zero or multiple printers the choice is made in the WebUI.
    auto_result="$(python3 - <<'PY'
import sys

sys.path.insert(0, "/usr/local/bin")
try:
    import webui

    printers = webui.discover_printers(refresh=True)
    if len(printers) == 1:
        uri = printers[0]["uri"]
        name = printers[0].get("name") or ""
        ok, error = webui.apply_printer(uri, name)
        if ok:
            print(f"selected:{webui.read_saved_queue()}:{uri}")
        else:
            print(f"error:{error}")
    elif not printers:
        print("none")
    else:
        print(f"multiple:{len(printers)}")
except Exception as exc:  # noqa: BLE001
    print(f"error:{exc}")
PY
)"
    case "$auto_result" in
        selected:*)
            rest="${auto_result#selected:}"
            echo "Print_it: genau ein Drucker gefunden – automatisch ausgewählt: ${rest%%:*} (${rest#*:})"
            ;;
        none)
            echo "Print_it: kein IPP-Drucker gefunden – bitte in der WebUI auswählen"
            ;;
        multiple:*)
            echo "Print_it: ${auto_result#multiple:} Drucker gefunden – bitte in der WebUI auswählen"
            ;;
        error:*)
            echo "Print_it: automatische Druckerauswahl fehlgeschlagen: ${auto_result#error:}" >&2
            ;;
    esac
fi

echo "Print_it: WebUI unter http://<Server-IP>:$WEBUI_PORT/"
python3 /usr/local/bin/webui.py &

exec /usr/local/bin/watcher.sh
