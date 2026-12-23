# Print_it

<img src="icon.png" alt="Print_it Icon" width="128">

Überwacht den Share `Print` (`/mnt/user/Print` → `/inbox`), findet den IPP-Drucker
automatisch per mDNS (Avahi/ippfind) und verschiebt erledigte Dateien nach `printed/`.

## Wichtig: Host-Netzwerk

Der Container **muss** mit `network_mode: host` laufen, damit mDNS/DNS-SD
funktioniert und der Drucker im Netz gefunden wird. In Unraid ist das im Template
über `<Network>host</Network>` gesetzt.

## Druckererkennung

- Standard: automatische Erkennung per mDNS (`ippfind`, erster gefundener IPP-Drucker).
- `PRINTER_MATCH` (optional): nur Drucker verwenden, deren URI/Name diesen Teilstring
  enthält, z. B. `Brother`, falls mehrere Drucker im Netz sind.
- `PRINTER_URI` (optional): überschreibt die automatische Erkennung mit einer festen
  IPP-URI, z. B. `ipp://192.168.1.108/ipp/print`.

## Konfiguration

| Variable | Standard | Beschreibung |
|---|---|---|
| `PRINTER_URI` | `""` | Optionaler Override; leer = mDNS-Erkennung |
| `PRINTER_MATCH` | `""` | Optionaler Namensfilter, z. B. `Brother` |
| `PRINTER_NAME` | `PrintInbox` | CUPS-Queue-Name |
| `INBOX` | `/inbox` | Eingangsordner im Container |
| `POLL_INTERVAL` | `5` | Sekunden zwischen Scans |

## Volumes

`/mnt/user/Print:/inbox` (Unraid-Share `Print`).

## iPhone per SMB

Vom iPhone aus den Share per SMB unter `smb://192.168.1.13/Print` öffnen und
Dateien (z. B. PDFs) hineinkopieren. Print_it druckt sie und verschiebt sie in den
Unterordner `printed/`.

## Build & Veröffentlichung

```bash
docker buildx build --platform linux/amd64 -t ghcr.io/m1anuel/print_it:latest --push .
docker buildx imagetools inspect ghcr.io/m1anuel/print_it:latest
```
