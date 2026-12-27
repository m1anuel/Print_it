#!/usr/bin/env python3
"""Print_it WebUI: shows the active printer and lets the user pick a discovered IPP printer."""

import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PRINTER_NAME = os.environ.get("PRINTER_NAME", "PrintInbox").strip() or "PrintInbox"
INBOX = os.environ.get("INBOX", "/inbox").strip() or "/inbox"
STATE_FILE = os.environ.get(
    "PRINTER_STATE_FILE", os.path.join(INBOX, ".print_it", "printer")
)
WEBUI_PORT = int(os.environ.get("WEBUI_PORT", "8080") or 8080)
PRINTER_URI_ENV = os.environ.get("PRINTER_URI", "").strip()
PRINTER_MATCH = os.environ.get("PRINTER_MATCH", "").strip()
ICON_PATH = os.environ.get(
    "ICON_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.svg"),
)

# Ports that Chromium-based browsers (and partly Safari/Firefox) refuse to open
# with ERR_UNSAFE_PORT, e.g. 6000 (X11).
BROWSER_BLOCKED_PORTS = {
    1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69,
    77, 79, 87, 95, 101, 102, 103, 104, 109, 110, 111, 113, 115, 117,
    119, 123, 135, 137, 139, 143, 161, 179, 389, 427, 465, 512, 513,
    514, 515, 526, 530, 531, 532, 540, 548, 554, 556, 563, 587, 601,
    636, 989, 990, 993, 995, 1719, 1720, 1723, 2049, 3659, 4045,
    5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6697, 10080,
}


class CmdResult:
    def __init__(self, returncode=127, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def run_cmd(args, timeout=15):
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=False
        )
        return CmdResult(proc.returncode, proc.stdout or "", proc.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return CmdResult(127, "", str(exc))


def read_saved_uri():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                value = line.strip()
                if value:
                    return value
    except OSError:
        pass
    return ""


def current_uri():
    proc = run_cmd(["lpstat", "-v", PRINTER_NAME], timeout=5)
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            match = re.match(r"device for .*?:\s*(\S+)\s*$", line)
            if match:
                return match.group(1)
    return read_saved_uri()


def uri_key(uri):
    try:
        parsed = urllib.parse.urlsplit(uri)
    except ValueError:
        return uri.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port or 631
    path = parsed.path or "/ipp/print"
    return f"{parsed.scheme.lower()}://{host}:{port}{path}"


def source_label(uri):
    saved = read_saved_uri()
    if PRINTER_URI_ENV and uri == PRINTER_URI_ENV:
        return "PRINTER_URI (Override)"
    if saved and uri == saved:
        return "WebUI-Auswahl (gespeichert)"
    if uri:
        return "automatisch erkannt"
    return "nicht konfiguriert"


def queue_status():
    parts = []
    for args in (["lpstat", "-p", PRINTER_NAME], ["lpstat", "-a", PRINTER_NAME]):
        proc = run_cmd(args, timeout=5)
        text = proc.stdout.strip()
        if text:
            parts.append(text)
    return "\n".join(parts) if parts else "CUPS-Queue nicht gefunden"


def status_dict():
    uri = current_uri()
    return {
        "printer_name": PRINTER_NAME,
        "current_uri": uri,
        "current_source": source_label(uri),
        "queue_status": queue_status(),
        "printer_uri_env": PRINTER_URI_ENV,
        "printer_match": PRINTER_MATCH,
    }


def split_escaped(line):
    parts, current, escaped = [], [], False
    for char in line:
        if escaped:
            current.append("\\")
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ";":
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if escaped:
        current.append("\\")
    parts.append("".join(current))
    return parts


def unescape_avahi(value):
    def decode(match):
        token = match.group(1)
        if token.isdigit():
            try:
                return chr(int(token))
            except ValueError:
                return token
        return token

    return re.sub(r"\\(\d{1,3}|.)", decode, value)


def parse_avahi(raw):
    printers = {}
    for line in raw.splitlines():
        if not line.startswith("="):
            continue
        parts = split_escaped(line)
        if len(parts) < 9:
            continue
        name = unescape_avahi(parts[3]).strip()
        host = unescape_avahi(parts[6]).strip().rstrip(".").lower()
        if not host:
            continue
        address = parts[7].strip()
        port = parts[8].strip() or "631"
        txt = unescape_avahi(parts[9]) if len(parts) > 9 else ""
        match = re.search(r'(?:^|\s)rp=([^\s"]+)', txt)
        rp = match.group(1).strip("/") if match else "ipp/print"
        uri = f"ipp://{host}:{port}/{rp}" if rp else f"ipp://{host}:{port}"
        key = uri_key(uri)
        existing = printers.get(key)
        if existing is None or (address and "." in address):
            printers[key] = {
                "uri": uri,
                "name": name or host.removesuffix(".local"),
                "host": host,
                "address": address,
            }
    return printers


def parse_ippfind(raw):
    printers = {}
    for line in raw.splitlines():
        uri = line.strip()
        if not re.match(r"^ipps?://", uri, re.IGNORECASE):
            continue
        try:
            parsed = urllib.parse.urlsplit(uri)
        except ValueError:
            continue
        host = (parsed.hostname or "").lower()
        key = uri_key(uri)
        printers[key] = {
            "uri": uri,
            "name": host.removesuffix(".local") if host else uri,
            "host": host,
            "address": "",
        }
    return printers


def matches_filter(printer):
    if not PRINTER_MATCH:
        return False
    haystack = f"{printer.get('name', '')} {printer.get('uri', '')}".lower()
    return PRINTER_MATCH.lower() in haystack


_DISCOVERY_LOCK = threading.Lock()
_DISCOVERY_CACHE = {"time": 0.0, "data": None}
_DISCOVERY_TTL = 4.0


def discover_printers(refresh=False):
    with _DISCOVERY_LOCK:
        now = time.time()
        if (
            not refresh
            and _DISCOVERY_CACHE["data"] is not None
            and now - _DISCOVERY_CACHE["time"] < _DISCOVERY_TTL
        ):
            return list(_DISCOVERY_CACHE["data"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            avahi_future = pool.submit(
                run_cmd,
                ["timeout", "6", "avahi-browse", "-rt", "-p", "_ipp._tcp"],
                8,
            )
            ippfind_future = pool.submit(
                run_cmd, ["timeout", "6", "ippfind", "-T", "3"], 8
            )
            avahi_result = avahi_future.result()
            ippfind_result = ippfind_future.result()

        found = parse_avahi(avahi_result.stdout)
        for key, printer in parse_ippfind(ippfind_result.stdout).items():
            if key not in found:
                found[key] = printer

        printers = list(found.values())
        printers.sort(
            key=lambda p: (
                not matches_filter(p),
                (p.get("name") or "").lower(),
                p.get("uri", ""),
            )
        )
        _DISCOVERY_CACHE["time"] = now
        _DISCOVERY_CACHE["data"] = printers
        return list(printers)


def save_uri(uri):
    directory = os.path.dirname(STATE_FILE) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    tmp_path = STATE_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(uri + "\n")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, STATE_FILE)


def apply_printer(uri):
    proc = run_cmd(
        ["lpadmin", "-p", PRINTER_NAME, "-E", "-v", uri, "-m", "everywhere"],
        timeout=25,
    )
    if proc.returncode != 0:
        fallback = run_cmd(
            ["lpadmin", "-p", PRINTER_NAME, "-E", "-v", uri, "-m", "raw"],
            timeout=25,
        )
        if fallback.returncode != 0:
            error = (fallback.stderr or proc.stderr or "lpadmin fehlgeschlagen").strip()
            return False, error
    for args in (
        ["lpadmin", "-d", PRINTER_NAME],
        ["cupsenable", PRINTER_NAME],
        ["cupsaccept", PRINTER_NAME],
    ):
        run_cmd(args, timeout=10)
    save_uri(uri)
    _DISCOVERY_CACHE["data"] = None
    return True, ""


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Print_it – Druckerauswahl</title>
<style>
  :root {
    --blue: #2563eb;
    --teal: #0d9488;
    --green: #059669;
    --ink: #0f172a;
    --muted: #64748b;
    --line: #e2e8f0;
    --bg: #f8fafc;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    color: var(--ink);
    background: linear-gradient(135deg, #2563eb 0%, #0d9488 100%);
    padding: 28px 16px 48px;
  }
  .wrap { max-width: 860px; margin: 0 auto; }
  header { display: flex; align-items: center; gap: 16px; color: #fff; margin-bottom: 22px; }
  header img { width: 64px; height: 64px; border-radius: 16px; box-shadow: 0 8px 24px rgba(0,0,0,.25); }
  header h1 { margin: 0; font-size: 28px; letter-spacing: -.02em; }
  header p { margin: 3px 0 0; opacity: .85; font-size: 14px; }
  .card {
    background: #fff; border-radius: 20px; padding: 24px;
    box-shadow: 0 18px 50px rgba(2, 20, 40, .22); margin-bottom: 18px;
  }
  .card h2 { margin: 0 0 14px; font-size: 16px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: .06em; }
  .current-uri { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 15px; word-break: break-all; font-weight: 600; margin-bottom: 10px; }
  .badges { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
  .badge { display: inline-flex; align-items: center; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; background: #eff6ff; color: #1d4ed8; }
  .badge.green { background: #ecfdf5; color: #047857; }
  .badge.gray { background: #f1f5f9; color: #475569; }
  .queue { white-space: pre-line; font-size: 13px; color: var(--muted); background: var(--bg); border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; margin: 0; }
  .note { font-size: 13px; color: #92400e; background: #fffbeb; border: 1px solid #fde68a; border-radius: 10px; padding: 10px 12px; margin-top: 12px; }
  .toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
  .toolbar h2 { margin: 0; }
  button {
    font: inherit; cursor: pointer; border: 0; border-radius: 10px; padding: 10px 16px;
    font-weight: 600; font-size: 14px; transition: .15s ease;
  }
  button.primary { background: linear-gradient(135deg, var(--blue), var(--teal)); color: #fff; }
  button.primary:hover { filter: brightness(1.06); }
  button.secondary { background: #eef2f7; color: #334155; }
  button.secondary:hover { background: #e2e8f0; }
  button:disabled { opacity: .55; cursor: default; filter: none; }
  .printer-list { display: flex; flex-direction: column; gap: 10px; }
  .printer {
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    border: 1px solid var(--line); border-radius: 14px; padding: 14px 16px; background: #fff;
  }
  .printer.active { border-color: #a7f3d0; background: #f0fdfa; }
  .printer-main { min-width: 0; }
  .printer-name { font-weight: 700; font-size: 15px; margin-bottom: 3px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .printer-uri { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; color: var(--muted); word-break: break-all; }
  .printer-actions { flex-shrink: 0; }
  .empty { text-align: center; color: var(--muted); padding: 22px 8px; font-size: 14px; }
  .spinner { display: inline-block; width: 14px; height: 14px; border: 2px solid #cbd5e1; border-top-color: var(--blue); border-radius: 50%; animation: spin .8s linear infinite; vertical-align: -2px; margin-right: 6px; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .toast { position: fixed; left: 50%; bottom: 26px; transform: translateX(-50%) translateY(20px); opacity: 0; pointer-events: none; background: #0f172a; color: #fff; padding: 12px 18px; border-radius: 12px; font-size: 14px; box-shadow: 0 10px 30px rgba(0,0,0,.3); transition: .25s ease; max-width: 90vw; }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
  .toast.error { background: #b91c1c; }
  @media (max-width: 560px) {
    .printer { align-items: flex-start; flex-direction: column; }
    .printer-actions { width: 100%; }
    .printer-actions button { width: 100%; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <img src="/icon.svg" alt="">
    <div>
      <h1>Print_it</h1>
      <p>Gefundene Drucker auswählen</p>
    </div>
  </header>

  <section class="card">
    <h2>Aktuell verwendeter Drucker</h2>
    <div id="currentUri" class="current-uri">Lade …</div>
    <div class="badges">
      <span id="sourceBadge" class="badge gray">–</span>
      <span id="queueBadge" class="badge green">CUPS-Queue</span>
    </div>
    <pre id="queueStatus" class="queue">Lade Status …</pre>
    <div id="envNote" class="note" hidden></div>
  </section>

  <section class="card">
    <div class="toolbar">
      <h2>Gefundene Drucker (mDNS)</h2>
      <button id="refreshBtn" class="secondary">Neu suchen</button>
    </div>
    <div id="matchNote" class="note" hidden></div>
    <div id="printers" class="printer-list">
      <div class="empty"><span class="spinner"></span>Suche Drucker im Netz …</div>
    </div>
  </section>
</div>
<div id="toast" class="toast"></div>

<script>
const $ = (sel) => document.querySelector(sel);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

let toastTimer = null;
function showToast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 3500);
}

async function api(url, options = {}) {
  const res = await fetch(url, options);
  let data = {};
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

async function loadStatus() {
  try {
    const s = await api("/api/status");
    $("#currentUri").textContent = s.current_uri || "Kein Drucker konfiguriert";
    $("#sourceBadge").textContent = s.current_source || "unbekannt";
    $("#sourceBadge").className = "badge " + (s.current_uri ? "green" : "gray");
    $("#queueStatus").textContent = s.queue_status || "";
    const note = $("#envNote");
    if (s.printer_uri_env) {
      note.hidden = false;
      note.textContent = "PRINTER_URI ist als Override gesetzt (" + s.printer_uri_env +
        "). Eine Auswahl hier gilt sofort, wird beim Neustart aber vom Override überschrieben.";
    } else {
      note.hidden = true;
    }
  } catch (err) {
    showToast("Status konnte nicht geladen werden: " + err.message, true);
  }
}

function renderPrinters(printers, match) {
  const container = $("#printers");
  const matchNote = $("#matchNote");
  if (match) {
    matchNote.hidden = false;
    matchNote.textContent = "PRINTER_MATCH ist gesetzt: Treffer für „" + match + "“ werden zuerst angezeigt.";
  } else {
    matchNote.hidden = true;
  }
  if (!printers || !printers.length) {
    container.innerHTML = '<div class="empty">Keine IPP-Drucker per mDNS gefunden.<br>Läuft Avahi und ist der Drucker im selben Netz?</div>';
    return;
  }
  container.innerHTML = printers.map((p) => {
    const active = !!p.current;
    const button = active
      ? '<button class="secondary" disabled>Verwendet</button>'
      : '<button class="primary select-btn" data-uri="' + esc(p.uri) + '">Auswählen</button>';
    return '<div class="printer' + (active ? " active" : "") + '">' +
      '<div class="printer-main">' +
        '<div class="printer-name">' + esc(p.name || p.host || "Drucker") +
          (active ? ' <span class="badge green">Aktiv</span>' : '') +
        '</div>' +
        '<div class="printer-uri">' + esc(p.uri) + '</div>' +
      '</div>' +
      '<div class="printer-actions">' + button + '</div>' +
    '</div>';
  }).join("");
}

let loadingPrinters = false;
async function loadPrinters(refresh = false) {
  if (loadingPrinters) return;
  loadingPrinters = true;
  const container = $("#printers");
  const refreshBtn = $("#refreshBtn");
  if (refresh) {
    container.innerHTML = '<div class="empty"><span class="spinner"></span>Suche Drucker im Netz …</div>';
    refreshBtn.disabled = true;
  }
  try {
    const data = await api("/api/printers" + (refresh ? "?refresh=1" : ""));
    renderPrinters(data.printers, data.match);
  } catch (err) {
    container.innerHTML = '<div class="empty">Suche fehlgeschlagen: ' + esc(err.message) + '</div>';
    showToast("Suche fehlgeschlagen: " + err.message, true);
  } finally {
    loadingPrinters = false;
    refreshBtn.disabled = false;
  }
}

async function selectPrinter(uri, button) {
  button.disabled = true;
  const oldText = button.textContent;
  button.textContent = "Speichere …";
  try {
    await api("/api/select", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ uri })
    });
    showToast("Drucker ausgewählt");
    await loadStatus();
    await loadPrinters(true);
  } catch (err) {
    showToast("Auswahl fehlgeschlagen: " + err.message, true);
    button.disabled = false;
    button.textContent = oldText;
  }
}

$("#refreshBtn").addEventListener("click", () => loadPrinters(true));
$("#printers").addEventListener("click", (event) => {
  const button = event.target.closest(".select-btn");
  if (!button) return;
  selectPrinter(button.dataset.uri, button);
});

loadStatus();
loadPrinters();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "PrintItWebUI/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        print("webui: " + (fmt % args), flush=True)

    def send_bytes(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_bytes(code, body, "application/json; charset=utf-8")

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self.send_bytes(
                200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8"
            )
        elif path == "/icon.svg":
            try:
                with open(ICON_PATH, "rb") as fh:
                    self.send_bytes(200, fh.read(), "image/svg+xml")
            except OSError:
                self.send_json(404, {"error": "Icon nicht gefunden"})
        elif path == "/api/status":
            self.send_json(200, status_dict())
        elif path == "/api/printers":
            query = urllib.parse.parse_qs(parsed.query)
            refresh = query.get("refresh", ["0"])[0].lower() in (
                "1",
                "true",
                "yes",
            )
            try:
                printers = discover_printers(refresh=refresh)
                active = current_uri()
                active_key = uri_key(active) if active else ""
                for printer in printers:
                    printer["current"] = bool(
                        active_key and uri_key(printer["uri"]) == active_key
                    )
                self.send_json(
                    200,
                    {
                        "printers": printers,
                        "match": PRINTER_MATCH,
                        "current_uri": active,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                self.send_json(500, {"error": f"Druckersuche fehlgeschlagen: {exc}"})
        else:
            self.send_json(404, {"error": "Nicht gefunden"})

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/select":
            self.send_json(404, {"error": "Nicht gefunden"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 4096:
            self.send_json(400, {"error": "Ungültige Anfrage"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:  # noqa: BLE001
            self.send_json(400, {"error": "Ungültiges JSON"})
            return
        uri = str(payload.get("uri", "")).strip()
        try:
            parts = urllib.parse.urlsplit(uri)
            valid = (
                0 < len(uri) <= 512
                and parts.scheme.lower() in ("ipp", "ipps")
                and bool(parts.hostname)
                and not re.search(r"[\r\n\t ]", uri)
            )
        except ValueError:
            valid = False
        if not valid:
            self.send_json(400, {"error": "Ungültige Drucker-URI"})
            return
        ok, error = apply_printer(uri)
        if not ok:
            self.send_json(500, {"error": error or "Drucker konnte nicht gesetzt werden"})
            return
        print(f"webui: Drucker gewechselt auf {uri}", flush=True)
        self.send_json(200, {"ok": True, **status_dict()})


def main():
    print(
        f"Print_it WebUI: http://0.0.0.0:{WEBUI_PORT}/ (Queue {PRINTER_NAME})",
        flush=True,
    )
    if WEBUI_PORT in BROWSER_BLOCKED_PORTS:
        print(
            f"Print_it WebUI: WARNUNG: Port {WEBUI_PORT} ist in Browsern gesperrt "
            "(ERR_UNSAFE_PORT). Bitte z. B. 8080, 8088, 8090 oder 9000 verwenden.",
            flush=True,
        )
    server = ThreadingHTTPServer(("0.0.0.0", WEBUI_PORT), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
