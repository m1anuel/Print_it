#!/bin/bash
set -euo pipefail

INBOX="${INBOX:-/inbox}"
PRINTER_NAME="${PRINTER_NAME:-PrintInbox}"
POLL_INTERVAL="${POLL_INTERVAL:-5}"
PRINTED_DIR="$INBOX/printed"

mkdir -p "$PRINTED_DIR"
chmod 777 "$PRINTED_DIR" 2>/dev/null || true
find "$PRINTED_DIR" -type f -exec chmod 666 {} + 2>/dev/null || true

log() {
    echo "Print_it: $*"
}

while true; do
    shopt -s nullglob
    for file in "$INBOX"/*; do
        [ -f "$file" ] || continue

        name="$(basename "$file")"
        case "$name" in
            .*|*.tmp|*.part|*.crdownload|*~) continue ;;
        esac

        log "drucke $name"
        if lp -d "$PRINTER_NAME" "$file"; then
            target="$PRINTED_DIR/$name"
            if [ -e "$target" ]; then
                target="$PRINTED_DIR/$(date +%Y%m%d-%H%M%S)-$name"
            fi
            if mv "$file" "$target"; then
                chmod 666 "$target" 2>/dev/null || true
                chmod 777 "$PRINTED_DIR" 2>/dev/null || true
                log "verschoben nach printed/$(basename "$target")"
            fi
        else
            log "Fehler beim Drucken von $name" >&2
        fi
    done
    shopt -u nullglob

    sleep "$POLL_INTERVAL"
done
