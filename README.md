# Inbox Print Service

Watches an inbox directory, discovers network printers via mDNS, lets you choose a printer in a
small web UI, and prints incoming files. Completed files are moved to a completed subfolder
inside the inbox directory.

## Behavior

- Monitors the mounted inbox directory at a configurable poll interval.
- Discovers IPP printers on the local network via mDNS (Avahi and ippfind).
- On first start, a saved printer choice is restored. Without one, a single discovered printer is
  selected automatically. If several printers are found, pick the desired one in the web UI; with
  no printer found the container still starts and waits for a selection. Incoming files stay in the
  inbox until a printer is configured.
- The web UI shows the active printer, the source of the selection, print queue status, and the
  list of discovered printers. Selecting a printer takes effect immediately and is saved inside the
  inbox directory so it survives restarts.
- The CUPS queue name is derived automatically from the selected printer name (for example
  `Brother HL-L2400DWE` becomes `Brother_HL-L2400DWE`); there is no manual printer name setting.
  `PRINTER_NAME` (`PrintInbox`) is only the fallback queue name when no queue name has been saved yet.
- Files moved to `printed/` get their modification time set to the print time and are deleted
  automatically after `PRINTED_RETENTION_DAYS` days (default 7). The web UI lists the files in
  `printed/` with print time, scheduled deletion time, and remaining time.
- Host networking is required so local service discovery works.

## Configuration

| Option | Default | Purpose |
|---|---|---|
| `PRINTER_NAME` | `PrintInbox` | Fallback CUPS queue name when no printer has been selected yet |
| `INBOX` | inbox mount | Directory watched for incoming files |
| `POLL_INTERVAL` | 5 | Seconds between scans |
| `WEBUI_PORT` | 8080 | Web UI port |
| `PRINT_TIMEOUT` | 600 | Seconds to wait for a CUPS job to finish before reporting a timeout |
| `PRINTED_RETENTION_DAYS` | 7 | Days after which files in `printed/` are deleted automatically (0 disables deletion) |
| `MQTT_HOST` | empty | MQTT broker for print notifications (empty disables MQTT) |
| `MQTT_PORT` | 1883 | MQTT broker port |
| `MQTT_USERNAME` | empty | MQTT username |
| `MQTT_PASSWORD` | empty | MQTT password |
| `MQTT_TOPIC` | `print_it/status` | Topic for JSON status events |
| `MQTT_PREVIEW_TOPIC` | `print_it/preview` | Topic for the retained JPEG preview of the first printed page |
| `MQTT_DISCOVERY_PREFIX` | `homeassistant` | Home Assistant MQTT discovery prefix (empty disables discovery) |

## MQTT / Home Assistant notifications

When `MQTT_HOST` is set, Print_it reports each job over MQTT (QoS 1). `lp` returning success only means CUPS
accepted the job, so Print_it watches the CUPS queue and asks the CUPS scheduler for the final IPP job state
before publishing:

- `printed`: the job state is `completed`
- `failed`: CUPS rejected the job, or its final state is `canceled`/`aborted`
- `timeout`: the job was still pending after `PRINT_TIMEOUT` seconds
- `unknown`: the job vanished from the CUPS history without a recognizable final state

`detail` contains the CUPS job state reasons (for example `job-completed-successfully` or `job-canceled-by-user`).
Failed submissions that stay in the inbox are retried every scan but only reported once per file version.

Payload example:

```json
{
  "event": "printed",
  "success": true,
  "filename": "document.pdf",
  "message": "document.pdf wurde erfolgreich gedruckt.",
  "detail": "job-completed-successfully",
  "job_id": 12,
  "printer": "PrintInbox",
  "timestamp": "2026-12-28T09:15:00+01:00"
}
```

On startup Print_it also publishes retained Home Assistant MQTT Discovery configs under
`<MQTT_DISCOVERY_PREFIX>/sensor/print_it_druckstatus/config`,
`<MQTT_DISCOVERY_PREFIX>/sensor/print_it_letzter_druck/config` and
`<MQTT_DISCOVERY_PREFIX>/image/print_it_vorschau/config`. When Home Assistant's MQTT integration
uses the default discovery prefix (`homeassistant`), the device **Print_it** appears automatically under
MQTT devices with the sensors `Druckstatus` and `Letzter Druck` and the image entity `Vorschau`
(state, attributes and preview updated by each print).

For every accepted print job Print_it renders a JPEG preview of the first page (via CUPS filters +
`pdftoppm`, with Pillow as fallback for image files) and publishes it retained to `MQTT_PREVIEW_TOPIC`
(default `print_it/preview`). Home Assistant's `image.print_it_vorschau` entity receives the bytes
directly over MQTT. A copy is also kept at `.print_it/preview.jpg` and served by the web UI at
`http://<host>:<web-port>/preview.jpg` (no token, no query string); the bundled notification
automation attaches that URL to the "🖨️ Druck fertig" push notification. The iOS companion app fails
to load relative attachment URLs with a query string (such as HA image-proxy tokens), so a plain
URL is used for the push attachment.

A ready-to-use Home Assistant package (MQTT trigger + iPhone push via the Home Assistant companion app) is in
[`homeassistant/print_it.yaml`](homeassistant/print_it.yaml). Replace the notify target
(`mobile_app_manuels_iphone`) and topic if you changed `MQTT_TOPIC`, then add the file under `packages:` in
`configuration.yaml` or paste the automation into the HA UI.

## Volumes and ports

- Mount an inbox directory at the configured inbox path.
- Publish the web UI port; with host networking, open `http://<host>:<web-port>/`.
- Avoid browser-blocked web ports and use a free port for the web UI.

## Deployment notes

- Run with host networking enabled.
- Completed files are moved into a completed subfolder and permissions are opened so files can be
  managed by other services on the host.
- The selected printer is stored inside `.print_it/` in the inbox directory (`printer` = URI,
  `queue` = derived CUPS queue name, `label` = display name); delete these files to trigger a fresh
  automatic selection on the next start.
- Deployment templates and a helper script are included in this repository. The helper script
  pulls the image, installs the deployment template when a supported template directory is
  present, and starts the container with host networking; replace image names, hosts, ports, and
  volume paths with values for your environment.
