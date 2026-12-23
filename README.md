# Print_it

<img src="icon.png" alt="Print_it Icon" width="128">

Überwacht den Share `Print` (`/mnt/user/Print` → `/inbox`), findet den IPP-Drucker
automatisch per mDNS (Avahi/ippfind), bietet eine WebUI zur Druckerauswahl und
verschiebt erledigte Dateien nach `printed/`.

## Wichtig: Host-Netzwerk

Der Container **muss** mit `network_mode: host` laufen, damit mDNS/DNS-SD
funktioniert und der Drucker im Netz gefunden wird. In Unraid ist das im Template
über `<Network>host</Network>` gesetzt.

## WebUI zur Druckerauswahl

Die WebUI läuft im Container auf Port `8080` (mit Host-Netzwerk also direkt unter
`http://<Server-IP>:8080/`, z. B. `http://192.168.1.13:8080/`).

- Zeigt den aktuell verwendeten Drucker, die Quelle (Override, WebUI-Auswahl oder
  automatische Erkennung) und den CUPS-Queue-Status.
- Listet alle per mDNS gefundenen IPP-Drucker auf und erlaubt die Auswahl per Klick.
- Die Auswahl wird sofort in der CUPS-Queue `PrintInbox` aktiv und im Share unter
  `.print_it/printer` gespeichert, sodass sie auch nach einem Neustart gilt.
- `PRINTER_URI` bleibt ein optionaler Override und hat beim Start Vorrang vor der
  gespeicherten Auswahl.
- Der Port ist über `WEBUI_PORT` frei wählbar (Standard `8080`). Wichtig: Einige
  Ports sind in Browsern grundsätzlich gesperrt (`ERR_UNSAFE_PORT`), z. B. `6000`
  (X11). Für eigene Ports daher z. B. `8080`, `8088`, `8090` oder `9000` nutzen.
  Im Unraid-Template müssen bei einer Portänderung die WebUI-URL und `WEBUI_PORT`
  auf denselben Port gesetzt werden.

## Druckererkennung

- Standard: automatische Erkennung per mDNS (`ippfind`, erster gefundener IPP-Drucker).
- `PRINTER_MATCH` (optional): bevorzugt Drucker, deren Name/URI diesen Teilstring
  enthält, z. B. `Brother`, falls mehrere Drucker im Netz sind.
- `PRINTER_URI` (optional): überschreibt die automatische Erkennung mit einer festen
  IPP-URI, z. B. `ipp://192.168.1.108/ipp/print`.

## Konfiguration

| Variable | Standard | Beschreibung |
|---|---|---|
| `PRINTER_URI` | `""` | Optionaler Override; leer = gespeicherte Auswahl oder mDNS-Erkennung |
| `PRINTER_MATCH` | `""` | Optionaler Namensfilter, z. B. `Brother` |
| `PRINTER_NAME` | `PrintInbox` | CUPS-Queue-Name |
| `INBOX` | `/inbox` | Eingangsordner im Container |
| `POLL_INTERVAL` | `5` | Sekunden zwischen Scans |
| `WEBUI_PORT` | `8080` | Port der WebUI |

## Volumes

`/mnt/user/Print:/inbox` (Unraid-Share `Print`).

## iPhone per SMB

Vom iPhone aus den Share per SMB unter `smb://192.168.1.13/Print` öffnen und
Dateien (z. B. PDFs) hineinkopieren. Print_it druckt sie und verschiebt sie in den
Unterordner `printed/`. Gedruckte Dateien erhalten dort für alle Les- und
Schreibrechte (`666`), der Ordner `printed/` selbst `777`.

## Build & Veröffentlichung

```bash
docker buildx build --platform linux/amd64 -t ghcr.io/m1anuel/print_it:latest --push .
docker buildx imagetools inspect ghcr.io/m1anuel/print_it:latest
```
