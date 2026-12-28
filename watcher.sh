#!/bin/bash
set -euo pipefail

INBOX="${INBOX:-/inbox}"
PRINTER_NAME="${PRINTER_NAME:-PrintInbox}"
POLL_INTERVAL="${POLL_INTERVAL:-5}"
PRINT_TIMEOUT="${PRINT_TIMEOUT:-600}"
PRINTED_RETENTION_DAYS="${PRINTED_RETENTION_DAYS:-7}"
case "$PRINTED_RETENTION_DAYS" in
    ''|*[!0-9]*) PRINTED_RETENTION_DAYS=7 ;;
esac
PRINTED_DIR="$INBOX/printed"
QUEUE_FILE="${PRINTER_QUEUE_FILE:-$INBOX/.print_it/queue}"
ACTIVE_QUEUE="$PRINTER_NAME"

MQTT_HOST="${MQTT_HOST:-}"
MQTT_PORT="${MQTT_PORT:-1883}"
MQTT_USERNAME="${MQTT_USERNAME:-}"
MQTT_PASSWORD="${MQTT_PASSWORD:-}"
MQTT_TOPIC="${MQTT_TOPIC:-print_it/status}"
MQTT_PREVIEW_TOPIC="${MQTT_PREVIEW_TOPIC:-print_it/preview}"
MQTT_DISCOVERY_PREFIX="${MQTT_DISCOVERY_PREFIX-homeassistant}"
APP_VERSION="${APP_VERSION:-1.5.1}"
PREVIEW_FILE="$INBOX/.print_it/preview.jpg"

mkdir -p "$PRINTED_DIR"
chmod 777 "$PRINTED_DIR" 2>/dev/null || true
find "$PRINTED_DIR" -type f -exec chmod 666 {} + 2>/dev/null || true

declare -A LAST_FAILED=()

IPP_JOB_TEST="/tmp/print_it_get_job.test"
cat > "$IPP_JOB_TEST" <<'EOF'
{
  NAME "Get Job State"
  OPERATION Get-Job-Attributes
  GROUP operation-attributes-tag
  ATTR charset attributes-charset utf-8
  ATTR naturalLanguage attributes-natural-language en
  ATTR uri printer-uri $uri
  ATTR integer job-id $job-id
  ATTR keyword requested-attributes job-state,job-state-reasons
  STATUS successful-ok
  DISPLAY job-state
  DISPLAY job-state-reasons
}
EOF

log() {
    echo "Print_it: $*"
}

load_active_queue() {
    # The WebUI saves the queue name derived from the selected printer; PRINTER_NAME is the fallback.
    ACTIVE_QUEUE="$PRINTER_NAME"
    if [ -r "$QUEUE_FILE" ]; then
        local q
        q="$(head -n1 "$QUEUE_FILE" 2>/dev/null | tr -d '\r\n' || true)"
        if [ -n "$q" ]; then
            ACTIVE_QUEUE="$q"
        fi
    fi
    return 0
}

purge_printed() {
    # Delete files in printed/ that are older than PRINTED_RETENTION_DAYS (0 disables deletion).
    [ "$PRINTED_RETENTION_DAYS" -gt 0 ] 2>/dev/null || return 0
    local age_min=$(( PRINTED_RETENTION_DAYS * 1440 ))
    local f
    while IFS= read -r -d '' f; do
        if rm -f "$f"; then
            log "gelöscht nach ${PRINTED_RETENTION_DAYS} Tagen: printed/$(basename "$f")"
        fi
    done < <(find "$PRINTED_DIR" -maxdepth 1 -type f -mmin +"$age_min" -print0 2>/dev/null)
    return 0
}

publish_preview() {
    # Render a small JPEG preview of the first page and publish it retained to MQTT.
    local src="$1"
    [ -n "$MQTT_HOST" ] || return 0
    [ -f "$src" ] || return 0
    local work
    work="$(mktemp -d /tmp/print_it_preview.XXXXXX 2>/dev/null || true)"
    [ -n "$work" ] || return 0
    local pdf="$work/doc.pdf"
    local img="$work/preview.jpg"
    case "$(head -c 5 "$src" 2>/dev/null || true)" in
        %PDF-*) pdf="$src" ;;
        *) cupsfilter -m application/pdf "$src" > "$pdf" 2>/dev/null || true ;;
    esac
    if [ -s "$pdf" ]; then
        pdftoppm -jpeg -f 1 -l 1 -singlefile -scale-to 800 -jpegopt quality=80 "$pdf" "$work/preview" >/dev/null 2>&1 || true
    fi
    if [ ! -s "$img" ]; then
        # Fallback for image files that CUPS cannot convert to PDF here.
        python3 - "$src" "$img" <<'PY' 2>/dev/null || true
import sys

try:
    from PIL import Image

    image = Image.open(sys.argv[1])
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    image.thumbnail((800, 800))
    image.save(sys.argv[2], "JPEG", quality=80)
except Exception:
    pass
PY
    fi
    if [ ! -s "$img" ]; then
        rm -rf "$work"
        log "kein Vorschaubild erzeugbar: $(basename "$src")"
        return 0
    fi
    # Keep a copy for the WebUI endpoint /preview.jpg (token-free URL for iOS attachments).
    mkdir -p "$(dirname "$PREVIEW_FILE")" 2>/dev/null || true
    if cp "$img" "$PREVIEW_FILE.tmp" 2>/dev/null; then
        chmod 644 "$PREVIEW_FILE.tmp" 2>/dev/null || true
        mv "$PREVIEW_FILE.tmp" "$PREVIEW_FILE" 2>/dev/null || true
    fi
    local args=(-h "$MQTT_HOST" -p "$MQTT_PORT" -t "$MQTT_PREVIEW_TOPIC" -q 1 -r -f "$img")
    if [ -n "$MQTT_USERNAME" ]; then
        args+=(-u "$MQTT_USERNAME")
    fi
    if [ -n "$MQTT_PASSWORD" ]; then
        args+=(-P "$MQTT_PASSWORD")
    fi
    if ! mosquitto_pub "${args[@]}" 2>/dev/null; then
        log "Vorschaubild konnte nicht veröffentlicht werden" >&2
    fi
    rm -rf "$work"
    return 0
}

mqtt_publish_topic() {
    local topic="$1" payload="$2" retain="${3:-0}"
    [ -n "$MQTT_HOST" ] || return 0
    local args=(-h "$MQTT_HOST" -p "$MQTT_PORT" -t "$topic" -q 1 -m "$payload")
    if [ "$retain" = "1" ]; then
        args+=(-r)
    fi
    if [ -n "$MQTT_USERNAME" ]; then
        args+=(-u "$MQTT_USERNAME")
    fi
    if [ -n "$MQTT_PASSWORD" ]; then
        args+=(-P "$MQTT_PASSWORD")
    fi
    if ! mosquitto_pub "${args[@]}" 2>/dev/null; then
        log "MQTT-Veröffentlichung an $MQTT_HOST:$MQTT_PORT ($topic) fehlgeschlagen" >&2
    fi
}

mqtt_publish() {
    mqtt_publish_topic "$MQTT_TOPIC" "$1" 0
}

publish_discovery() {
    # Home Assistant MQTT Discovery: registers Print_it as a device with two sensors.
    # Retained config messages; skip when MQTT is disabled or the prefix is empty.
    [ -n "$MQTT_HOST" ] || return 0
    [ -n "$MQTT_DISCOVERY_PREFIX" ] || return 0
    local prefix="${MQTT_DISCOVERY_PREFIX%/}"
    local topic payload
    while IFS=$'\t' read -r topic payload; do
        [ -n "$topic" ] || continue
        mqtt_publish_topic "$topic" "$payload" 1
    done < <(python3 - "$prefix" "$MQTT_TOPIC" "$MQTT_PREVIEW_TOPIC" "$APP_VERSION" <<'PY'
import json
import sys

prefix, state_topic, preview_topic, version = sys.argv[1:5]
device = {
    "identifiers": ["print_it"],
    "name": "Print_it",
    "manufacturer": "m1anuel",
    "model": "Print_it Inbox Print Service",
    "sw_version": version,
}
entities = [
    ("sensor", "print_it_druckstatus", {
        "name": "Druckstatus",
        "object_id": "print_it_druckstatus",
        "unique_id": "print_it_druckstatus",
        "state_topic": state_topic,
        "value_template": "{{ value_json.event or 'unbekannt' }}",
        "json_attributes_topic": state_topic,
        "icon": "mdi:printer",
        "device": device,
    }),
    ("sensor", "print_it_letzter_druck", {
        "name": "Letzter Druck",
        "object_id": "print_it_letzter_druck",
        "unique_id": "print_it_letzter_druck",
        "state_topic": state_topic,
        "value_template": "{{ value_json.filename or '–' }}",
        "json_attributes_topic": state_topic,
        "icon": "mdi:file-document-outline",
        "device": device,
    }),
    ("image", "print_it_vorschau", {
        "name": "Vorschau",
        "object_id": "print_it_vorschau",
        "unique_id": "print_it_vorschau",
        "image_topic": preview_topic,
        "content_type": "image/jpeg",
        "icon": "mdi:file-image-outline",
        "device": device,
    }),
]
for component, object_id, config in entities:
    topic = f"{prefix}/{component}/{object_id}/config"
    print(topic + "\t" + json.dumps(config, ensure_ascii=False, separators=(",", ":")))
PY
)
}

notify_event() {
    # Usage: notify_event <event> <filename> <success:true|false> <detail> [job_id] [printer]
    local event="$1" filename="$2" success="$3" detail="${4:-}" job_id="${5:-}" printer="${6:-$ACTIVE_QUEUE}"
    [ -n "$MQTT_HOST" ] || return 0
    local payload
    payload="$(python3 - "$event" "$filename" "$success" "$detail" "$job_id" "$printer" <<'PY'
import datetime
import json
import sys

event, filename, success, detail, job_id, printer = sys.argv[1:7]
messages = {
    "printed": f"{filename} wurde erfolgreich gedruckt.",
    "failed": f"{filename} konnte nicht gedruckt werden" + (f": {detail}" if detail else "."),
    "timeout": f"{filename} ist noch nicht fertig gedruckt (Zeitüberschreitung).",
    "unknown": f"Druckstatus von {filename} konnte nicht ermittelt werden.",
}
payload = {
    "event": event,
    "success": success == "true",
    "filename": filename,
    "message": messages.get(event, f"{filename}: {detail}"),
    "detail": detail,
    "job_id": int(job_id) if job_id.isdigit() else None,
    "printer": printer,
    "timestamp": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
}
print(json.dumps(payload, ensure_ascii=False))
PY
)"
    mqtt_publish "$payload"
}

wait_for_job() {
    # Usage: wait_for_job <cups-job-name> <filename> [job_id] [queue]
    local job_name="$1" filename="$2" job_id="${3:-}" queue="${4:-$ACTIVE_QUEUE}"
    local job_re="^${job_name}[[:space:]]"
    local deadline=$(( $(date +%s) + PRINT_TIMEOUT ))
    local active=""
    while :; do
        active="$(lpstat -W not-completed -o "$queue" 2>/dev/null || true)"
        if ! printf '%s\n' "$active" | grep -Eq "$job_re"; then
            break
        fi
        if [ "$(date +%s)" -ge "$deadline" ]; then
            log "Zeitüberschreitung: $job_name ($filename) ist nach ${PRINT_TIMEOUT}s noch nicht fertig"
            notify_event "timeout" "$filename" "false" "Druckauftrag nach ${PRINT_TIMEOUT}s noch nicht abgeschlossen" "$job_id" "$queue"
            return 0
        fi
        sleep 2
    done

    # Ask CUPS directly for the final IPP job state. The lpstat "Alerts" text is not reliable:
    # a completed job can still carry a stale reason such as "processing-to-stop-point".
    local job_id_num="${job_id:-${job_name##*-}}"
    local ipp_uri="ipp://localhost:631/printers/${queue}"
    local state="" reasons="" ipp_out="" attempt
    for attempt in 1 2 3 4 5; do
        ipp_out="$(ipptool -tv -d "job-id=${job_id_num}" "$ipp_uri" "$IPP_JOB_TEST" 2>/dev/null || true)"
        state="$(printf '%s\n' "$ipp_out" | sed -n 's/.*job-state (enum) = \([a-z-]*\).*/\1/p')"
        reasons="$(printf '%s\n' "$ipp_out" | awk '/job-state-reasons \(keyword\) =/{ sub(/.*= /, ""); r = $0 } END { print r }')"
        case "$state" in
            completed|canceled|aborted) break ;;
        esac
        sleep 1
    done

    case "$state" in
        completed)
            log "erfolgreich gedruckt: $filename ($job_name)"
            notify_event "printed" "$filename" "true" "${reasons:-job-completed-successfully}" "$job_id_num" "$queue"
            return 0
            ;;
        canceled|aborted)
            log "Druck fehlgeschlagen: $filename ($job_name): Zustand $state${reasons:+ ($reasons)}" >&2
            notify_event "failed" "$filename" "false" "Druckauftrag ${state}${reasons:+: $reasons}" "$job_id_num" "$queue"
            return 0
            ;;
    esac

    # Fallback when the IPP query did not yield a final state (e.g. job already purged).
    local completed="" detail=""
    for attempt in 1 2 3; do
        completed="$(lpstat -l -W completed -o "$queue" 2>/dev/null || true)"
        if printf '%s\n' "$completed" | awk -v job="$job_name" '$1 == job { found = 1 } END { exit !found }'; then
            break
        fi
        completed=""
        if [ "$attempt" -lt 3 ]; then
            sleep 1
        fi
    done

    if [ -n "$completed" ]; then
        detail="$(printf '%s\n' "$completed" | awk -v job="$job_name" '
            $1 == job { found = 1; next }
            found && /^[[:space:]]/ { sub(/^[[:space:]]+/, ""); print; next }
            found { exit }
        ')"
    fi

    if printf '%s\n' "$detail" | grep -q "job-completed-successfully"; then
        log "erfolgreich gedruckt: $filename ($job_name)"
        notify_event "printed" "$filename" "true" "job-completed-successfully" "$job_id_num" "$queue"
    elif printf '%s\n' "$completed" | awk -v job="$job_name" '$1 == job { found = 1 } END { exit !found }'; then
        local reason
        reason="$(printf '%s\n' "$detail" | tr '\n' ' ' | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//')"
        log "Druck fehlgeschlagen: $filename ($job_name): ${reason:-unbekannter Grund}" >&2
        notify_event "failed" "$filename" "false" "${reason:-Druckauftrag abgebrochen oder fehlgeschlagen}" "$job_id_num" "$queue"
    else
        log "Druckstatus unklar: $filename ($job_name) nicht in der CUPS-Historie gefunden" >&2
        notify_event "unknown" "$filename" "false" "Auftrag nicht in der CUPS-Historie gefunden" "$job_id_num" "$queue"
    fi
}

publish_discovery

waiting_for_printer=0
while true; do
    purge_printed
    load_active_queue
    if ! lpstat -p "$ACTIVE_QUEUE" >/dev/null 2>&1; then
        if [ "$waiting_for_printer" -eq 0 ]; then
            log "kein Drucker ausgewählt – warte auf Auswahl in der WebUI"
            waiting_for_printer=1
        fi
        sleep "$POLL_INTERVAL"
        continue
    fi
    if [ "$waiting_for_printer" -eq 1 ]; then
        log "Drucker $ACTIVE_QUEUE ist konfiguriert"
        waiting_for_printer=0
    fi

    shopt -s nullglob
    for file in "$INBOX"/*; do
        [ -f "$file" ] || continue

        name="$(basename "$file")"
        case "$name" in
            .*|*.tmp|*.part|*.crdownload|*~) continue ;;
        esac

        queue="$ACTIVE_QUEUE"
        log "drucke $name ($queue)"
        lp_out=""
        if lp_out="$(lp -d "$queue" "$file" 2>&1)"; then
            printf '%s\n' "$lp_out"
            publish_preview "$file"
            unset 'LAST_FAILED[$name]' 2>/dev/null || true
            job_name="$(printf '%s\n' "$lp_out" | awk '/request id is /{ for (i = 1; i <= NF; i++) if ($i == "is") { print $(i + 1); exit } }')"
            target="$PRINTED_DIR/$name"
            if [ -e "$target" ]; then
                target="$PRINTED_DIR/$(date +%Y%m%d-%H%M%S)-$name"
            fi
            if mv "$file" "$target"; then
                # Print time = now, so the retention period starts when the file is printed, not
                # when it was originally created.
                touch "$target" 2>/dev/null || true
                chmod 666 "$target" 2>/dev/null || true
                chmod 777 "$PRINTED_DIR" 2>/dev/null || true
                log "verschoben nach printed/$(basename "$target")"
            fi
            if [ -n "$job_name" ]; then
                wait_for_job "$job_name" "$name" "${job_name##*-}" "$queue" &
            else
                log "Job-ID von lp nicht erkannt, Statusverfolgung übersprungen" >&2
            fi
        else
            log "Fehler beim Drucken von $name: $lp_out" >&2
            # The file stays in the inbox and is retried every scan; notify only once per version.
            fail_fp="$(stat -c '%s|%Y' "$file" 2>/dev/null || echo unknown)"
            if [ "${LAST_FAILED[$name]:-}" != "$fail_fp" ]; then
                LAST_FAILED[$name]="$fail_fp"
                notify_event "failed" "$name" "false" "${lp_out:-lp fehlgeschlagen}" "" "$queue"
            fi
        fi
    done
    shopt -u nullglob

    sleep "$POLL_INTERVAL"
done
