# Inbox Print Service

Watches an inbox directory, discovers network printers via mDNS, lets you choose a printer in a
small web UI, and prints incoming files. Completed files are moved to a completed subfolder
inside the inbox directory.

## Behavior

- Monitors the mounted inbox directory at a configurable poll interval.
- Discovers IPP printers on the local network via mDNS. A printer can also be set explicitly or
  chosen by a name or address substring.
- The web UI shows the active printer, the source of the selection, and print queue status.
  Printer choices are saved inside the inbox directory so they survive restarts.
- Host networking is required so local service discovery works.

## Configuration

| Option | Default | Purpose |
|---|---|---|
| `PRINTER_URI` | empty | Optional fixed printer address; overrides discovery |
| `PRINTER_MATCH` | empty | Optional substring filter for choosing among discovered printers |
| `PRINTER_NAME` | queue name | Print queue identifier |
| `INBOX` | inbox mount | Directory watched for incoming files |
| `POLL_INTERVAL` | 5 | Seconds between scans |
| `WEBUI_PORT` | 8080 | Web UI port |

## Volumes and ports

- Mount an inbox directory at the configured inbox path.
- Publish the web UI port; with host networking, open `http://<host>:<web-port>/`.
- Avoid browser-blocked web ports and use a free port for the web UI.

## Deployment notes

- Run with host networking enabled.
- Completed files are moved into a completed subfolder and permissions are opened so files can be
  managed by other services on the host.
- Deployment templates and a helper script are included in this repository. The helper script
  pulls the image, installs the deployment template when a supported template directory is
  present, and starts the container with host networking; replace image names, hosts, ports, and
  volume paths with values for your environment.
