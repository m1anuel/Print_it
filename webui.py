#!/usr/bin/env python3
"""Print_it WebUI: shows the active printer and lets the user pick a discovered IPP printer."""

import datetime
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
STATE_DIR = os.path.dirname(STATE_FILE) or "."
QUEUE_FILE = os.path.join(STATE_DIR, "queue")
LABEL_FILE = os.path.join(STATE_DIR, "label")
VERSION = os.environ.get("APP_VERSION", "1.5.1")
PRINTED_DIR = os.path.join(INBOX, "printed")


def _retention_days():
    raw = os.environ.get("PRINTED_RETENTION_DAYS", "7").strip()
    try:
        value = int(raw)
    except ValueError:
        return 7
    return value if value >= 0 else 7


PRINTED_RETENTION_DAYS = _retention_days()
WEBUI_PORT = int(os.environ.get("WEBUI_PORT", "8080") or 8080)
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


def _read_state_line(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                value = line.strip()
                if value:
                    return value
    except OSError:
        pass
    return ""


def read_saved_uri():
    return _read_state_line(STATE_FILE)


def read_saved_queue():
    return _read_state_line(QUEUE_FILE)


def read_saved_label():
    return _read_state_line(LABEL_FILE)


def current_queue():
    return read_saved_queue() or PRINTER_NAME


def queue_name_for(name, host=""):
    """Derive a valid CUPS queue name from the discovered printer name or host."""
    for candidate in (name or "", host or ""):
        base = candidate.strip()
        if base.lower().endswith(".local"):
            base = base[:-6]
        base = re.sub(r"[^A-Za-z0-9._-]+", "_", base)
        base = re.sub(r"_+", "_", base).strip("._-")
        if base:
            return base[:64].rstrip("._-") or PRINTER_NAME or "PrintInbox"
    return PRINTER_NAME or "PrintInbox"


def current_uri(queue_name=None):
    queue_name = queue_name or current_queue()
    proc = run_cmd(["lpstat", "-v", queue_name], timeout=5)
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
    if saved and uri == saved:
        return "Auswahl gespeichert"
    if uri:
        return "automatisch erkannt"
    return "nicht konfiguriert"


def queue_status(queue_name=None):
    queue_name = queue_name or current_queue()
    parts = []
    for args in (["lpstat", "-p", queue_name], ["lpstat", "-a", queue_name]):
        proc = run_cmd(args, timeout=5)
        text = proc.stdout.strip()
        if text:
            parts.append(text)
    return "\n".join(parts) if parts else "CUPS-Queue nicht gefunden"


def status_dict():
    queue_name = current_queue()
    uri = current_uri(queue_name)
    return {
        "printer_name": queue_name,
        "queue_name": queue_name,
        "printer_label": read_saved_label(),
        "current_uri": uri,
        "current_source": source_label(uri),
        "queue_status": queue_status(queue_name),
        "version": VERSION,
    }


def printed_files():
    entries = []
    try:
        entries = list(os.scandir(PRINTED_DIR))
    except OSError:
        entries = []
    retention_seconds = PRINTED_RETENTION_DAYS * 86400
    files = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if not entry.is_file():
                continue
            stat = entry.stat()
        except OSError:
            continue
        printed_iso = (
            datetime.datetime.fromtimestamp(stat.st_mtime)
            .astimezone()
            .isoformat(timespec="seconds")
        )
        delete_iso = None
        if PRINTED_RETENTION_DAYS > 0:
            delete_iso = (
                datetime.datetime.fromtimestamp(stat.st_mtime + retention_seconds)
                .astimezone()
                .isoformat(timespec="seconds")
            )
        files.append(
            {
                "name": entry.name,
                "size": stat.st_size,
                "printed_at": printed_iso,
                "delete_at": delete_iso,
            }
        )
    files.sort(key=lambda item: (item["printed_at"], item["name"]), reverse=True)
    return {"files": files, "retention_days": PRINTED_RETENTION_DAYS}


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
                (p.get("name") or "").lower(),
                p.get("uri", ""),
            )
        )
        _DISCOVERY_CACHE["time"] = now
        _DISCOVERY_CACHE["data"] = printers
        return list(printers)


def _write_state_file(path, value):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(value + "\n")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, path)


def save_state(uri, queue_name, label=""):
    _write_state_file(STATE_FILE, uri)
    _write_state_file(QUEUE_FILE, queue_name)
    _write_state_file(LABEL_FILE, label or queue_name)


def apply_printer(uri, name=""):
    name = (name or "").strip()
    if not name:
        try:
            for printer in discover_printers():
                if uri_key(printer.get("uri", "")) == uri_key(uri):
                    name = str(printer.get("name") or "").strip()
                    break
        except Exception:  # noqa: BLE001
            pass
    host = ""
    try:
        host = urllib.parse.urlsplit(uri).hostname or ""
    except ValueError:
        pass
    queue_name = queue_name_for(name, host)
    proc = run_cmd(
        ["lpadmin", "-p", queue_name, "-E", "-v", uri, "-m", "everywhere"],
        timeout=25,
    )
    if proc.returncode != 0:
        fallback = run_cmd(
            ["lpadmin", "-p", queue_name, "-E", "-v", uri, "-m", "raw"],
            timeout=25,
        )
        if fallback.returncode != 0:
            error = (fallback.stderr or proc.stderr or "lpadmin fehlgeschlagen").strip()
            return False, error
    for args in (
        ["lpadmin", "-d", queue_name],
        ["cupsenable", queue_name],
        ["cupsaccept", queue_name],
    ):
        run_cmd(args, timeout=10)
    save_state(uri, queue_name, name or queue_name)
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
  header { display: flex; align-items: center; gap: 16px; color: #fff; margin-bottom: 22px; flex-wrap: wrap; }
  header img { width: 64px; height: 64px; border-radius: 16px; box-shadow: 0 8px 24px rgba(0,0,0,.25); }
  header h1 { margin: 0; font-size: 28px; letter-spacing: -.02em; }
  header p { margin: 3px 0 0; opacity: .85; font-size: 14px; }
  .version {
    margin-left: auto; align-self: flex-start;
    padding: 4px 11px; border-radius: 999px;
    font-size: 12px; font-weight: 700; letter-spacing: .03em; color: #fff;
    background: rgba(255, 255, 255, .18); border: 1px solid rgba(255, 255, 255, .3);
    white-space: nowrap;
  }
  .card {
    background: #fff; border-radius: 20px; padding: 24px;
    box-shadow: 0 18px 50px rgba(2, 20, 40, .22); margin-bottom: 18px;
  }
  .card h2 { margin: 0 0 14px; font-size: 16px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: .06em; }
  .current-uri { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 15px; word-break: break-all; font-weight: 600; margin-bottom: 10px; }
  .current-uri.unset { font-family: inherit; color: var(--muted); font-size: 17px; }
  .badges { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
  .badge { display: inline-flex; align-items: center; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; background: #eff6ff; color: #1d4ed8; }
  .badge.green { background: #ecfdf5; color: #047857; }
  .badge.gray { background: #f1f5f9; color: #475569; }
  .queue { white-space: pre-line; font-size: 13px; color: var(--muted); background: var(--bg); border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; margin: 0; }
  .note { font-size: 13px; color: #92400e; background: #fffbeb; border: 1px solid #fde68a; border-radius: 10px; padding: 10px 12px; margin-top: 12px; }
  .toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
  .toolbar h2 { margin: 0; }
  .toolbar-title { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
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
    display: flex; align-items: center; gap: 14px;
    border: 1px solid var(--line); border-radius: 14px; padding: 14px 16px; background: #fff;
  }
  .printer.active { border-color: #6ee7b7; background: #f0fdfa; box-shadow: inset 0 0 0 1px #a7f3d0; }
  .printer-icon {
    flex-shrink: 0; width: 42px; height: 42px; border-radius: 12px;
    display: flex; align-items: center; justify-content: center;
    background: #f1f5f9; color: var(--muted);
  }
  .printer.active .printer-icon { background: #d1fae5; color: #047857; }
  .printer-main { flex: 1; min-width: 0; }
  .printer-name { font-weight: 700; font-size: 15px; margin-bottom: 3px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .printer-meta { font-size: 12.5px; color: var(--muted); margin-bottom: 3px; }
  .printer-uri { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; color: var(--muted); word-break: break-all; }
  .printer-actions { flex-shrink: 0; }
  .printer-actions button.done, .printer-actions button.done:disabled { opacity: 1; background: #d1fae5; color: #047857; }
  .file-list { display: flex; flex-direction: column; gap: 8px; }
  .file-row {
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    border: 1px solid var(--line); border-radius: 12px; padding: 11px 14px; background: #fff;
  }
  .file-main { flex: 1; min-width: 0; }
  .file-name { font-weight: 600; font-size: 14px; word-break: break-all; }
  .file-size { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .file-dates { flex-shrink: 0; text-align: right; font-size: 13px; line-height: 1.55; }
  .file-date-label { color: var(--muted); font-size: 12px; margin-right: 4px; }
  .file-delete { display: flex; align-items: center; justify-content: flex-end; gap: 6px; flex-wrap: wrap; }
  .retention-note { font-size: 12.5px; color: var(--muted); margin: -4px 0 12px; line-height: 1.45; }
  .empty { text-align: center; color: var(--muted); padding: 22px 8px; font-size: 14px; }
  .spinner { display: inline-block; width: 14px; height: 14px; border: 2px solid #cbd5e1; border-top-color: var(--blue); border-radius: 50%; animation: spin .8s linear infinite; vertical-align: -2px; margin-right: 6px; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .toast { position: fixed; left: 50%; bottom: 26px; transform: translateX(-50%) translateY(20px); opacity: 0; pointer-events: none; background: #0f172a; color: #fff; padding: 12px 18px; border-radius: 12px; font-size: 14px; box-shadow: 0 10px 30px rgba(0,0,0,.3); transition: .25s ease; max-width: 90vw; }
  .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }
  .toast.error { background: #b91c1c; }
  @media (max-width: 560px) {
    .printer { align-items: flex-start; flex-wrap: wrap; }
    .printer-main { flex: 1 1 170px; }
    .printer-actions { width: 100%; }
    .printer-actions button { width: 100%; }
    .file-row { flex-direction: column; align-items: flex-start; }
    .file-dates { text-align: left; }
    .file-delete { justify-content: flex-start; }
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
    <span class="version">v__VERSION__</span>
  </header>

  <section class="card">
    <h2>Aktuell verwendeter Drucker</h2>
    <div id="currentUri" class="current-uri">Lade …</div>
    <div class="badges">
      <span id="nameBadge" class="badge" hidden></span>
      <span id="sourceBadge" class="badge gray">–</span>
      <span id="queueBadge" class="badge gray">CUPS-Queue</span>
    </div>
    <pre id="queueStatus" class="queue">Lade Status …</pre>
  </section>

  <section class="card">
    <div class="toolbar">
      <div class="toolbar-title">
        <h2>Drucker auswählen</h2>
        <span id="printerCount" class="badge gray" hidden></span>
      </div>
      <button id="refreshBtn" type="button" class="secondary">Neu suchen</button>
    </div>
    <div id="pickNote" class="note" hidden></div>
    <div id="printers" class="printer-list">
      <div class="empty"><span class="spinner"></span>Suche Drucker im Netz …</div>
    </div>
  </section>

  <section class="card">
    <div class="toolbar">
      <div class="toolbar-title">
        <h2>Gedruckte Dateien</h2>
        <span id="printedCount" class="badge gray" hidden></span>
      </div>
      <button id="printedRefreshBtn" type="button" class="secondary">Aktualisieren</button>
    </div>
    <p id="printedNote" class="retention-note" hidden></p>
    <div id="printedList" class="file-list">
      <div class="empty"><span class="spinner"></span>Lade gedruckte Dateien …</div>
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

let printerState = { printers: [], currentUri: "" };
let printersLoaded = false;

function uriKey(uri) {
  try {
    const u = new URL(uri);
    const host = (u.hostname || "").toLowerCase();
    const port = u.port || "631";
    const path = (u.pathname || "/ipp/print").replace(/\/+$/, "") || "/ipp/print";
    return (u.protocol + "//" + host + ":" + port + path).toLowerCase();
  } catch (_) {
    return String(uri || "").trim().toLowerCase().replace(/\/+$/, "");
  }
}

function applyStatus(s) {
  printerState.currentUri = s.current_uri || "";
  const current = $("#currentUri");
  current.textContent = s.current_uri || "Noch kein Drucker ausgewählt";
  current.classList.toggle("unset", !s.current_uri);
  const labelBadge = $("#nameBadge");
  if (s.printer_label) {
    labelBadge.hidden = false;
    labelBadge.textContent = s.printer_label;
  } else {
    labelBadge.hidden = true;
    labelBadge.textContent = "";
  }
  const source = $("#sourceBadge");
  source.textContent = s.current_source || "unbekannt";
  source.className = "badge " + (s.current_uri ? "green" : "gray");
  const queueBadge = $("#queueBadge");
  queueBadge.textContent = s.current_uri
    ? "Queue: " + (s.queue_name || s.printer_name || "")
    : "CUPS-Queue";
  queueBadge.className = "badge " + (s.current_uri ? "green" : "gray");
  $("#queueStatus").textContent = s.queue_status || "";
  if (printersLoaded) {
    const activeKey = s.current_uri ? uriKey(s.current_uri) : "";
    printerState.printers = printerState.printers.map((p) => ({
      ...p, current: !!activeKey && uriKey(p.uri) === activeKey
    }));
    renderPrinters(printerState.printers, printerState.currentUri);
  }
}

async function loadStatus() {
  try {
    applyStatus(await api("/api/status"));
  } catch (err) {
    showToast("Status konnte nicht geladen werden: " + err.message, true);
  }
}

function renderPrinters(printers, currentUri) {
  const container = $("#printers");
  const count = $("#printerCount");
  const note = $("#pickNote");
  printers = printers || [];
  count.hidden = false;
  count.textContent = printers.length === 1 ? "1 gefunden" : printers.length + " gefunden";
  count.className = "badge " + (printers.length ? "green" : "gray");

  const activeFound = printers.some((p) => p.current);
  if (!printers.length) {
    note.hidden = false;
    note.textContent = currentUri
      ? "Der aktuell verwendete Drucker wurde bei der Suche nicht gefunden. Läuft Avahi und ist der Drucker im selben Netz?"
      : "Noch kein Drucker ausgewählt. Es wurden keine IPP-Drucker per mDNS gefunden – läuft Avahi und ist der Drucker im selben Netz?";
    container.innerHTML = "";
    return;
  }
  if (printers.length > 1) {
    note.hidden = false;
    note.textContent = activeFound
      ? "Mehrere Drucker gefunden – du kannst den aktiven Drucker unten wechseln."
      : "Mehrere Drucker gefunden – bitte den gewünschten Drucker unten auswählen.";
  } else if (!activeFound) {
    note.hidden = false;
    note.textContent = currentUri
      ? "Der aktuell verwendete Drucker wurde bei der Suche nicht gefunden. Du kannst den gefundenen Drucker unten auswählen."
      : "Ein Drucker gefunden – bitte unten auswählen.";
  } else {
    note.hidden = true;
    note.textContent = "";
  }

  const icon = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9V3h12v6"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8" rx="1"/></svg>';
  container.innerHTML = printers.map((p) => {
    const active = !!p.current;
    const label = p.name || p.host || "Drucker";
    const metaParts = [];
    if (p.address) metaParts.push(p.address);
    if (p.host && p.host !== p.address) metaParts.push(p.host);
    const meta = metaParts.map(esc).join(" · ");
    const button = active
      ? '<button class="secondary done" type="button" disabled>✓ Ausgewählt</button>'
      : '<button class="primary select-btn" type="button" data-uri="' + esc(p.uri) + '" data-name="' + esc(label) + '">Auswählen</button>';
    return '<div class="printer' + (active ? " active" : "") + '">' +
      '<div class="printer-icon" aria-hidden="true">' + icon + '</div>' +
      '<div class="printer-main">' +
        '<div class="printer-name">' + esc(label) +
          (active ? '<span class="badge green">Aktiv</span>' : '') +
        '</div>' +
        (meta ? '<div class="printer-meta">' + meta + '</div>' : '') +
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
    $("#pickNote").hidden = true;
    container.innerHTML = '<div class="empty"><span class="spinner"></span>Suche Drucker im Netz …</div>';
    refreshBtn.disabled = true;
  }
  try {
    const data = await api("/api/printers" + (refresh ? "?refresh=1" : ""));
    printerState.currentUri = data.current_uri || printerState.currentUri || "";
    const activeKey = printerState.currentUri ? uriKey(printerState.currentUri) : "";
    printerState.printers = (data.printers || []).map((p) => ({
      ...p, current: !!activeKey && uriKey(p.uri) === activeKey
    }));
    printersLoaded = true;
    renderPrinters(printerState.printers, printerState.currentUri);
  } catch (err) {
    $("#pickNote").hidden = true;
    container.innerHTML = '<div class="empty">Suche fehlgeschlagen: ' + esc(err.message) + '</div>';
    showToast("Suche fehlgeschlagen: " + err.message, true);
  } finally {
    loadingPrinters = false;
    refreshBtn.disabled = false;
  }
}

async function selectPrinter(uri, button) {
  const name = button.dataset.name || "";
  button.disabled = true;
  const oldText = button.textContent;
  button.textContent = "Wird gesetzt …";
  try {
    const s = await api("/api/select", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ uri, name })
    });
    applyStatus(s);
    showToast(name ? "Drucker ausgewählt: " + name : "Drucker ausgewählt");
  } catch (err) {
    showToast("Auswahl fehlgeschlagen: " + err.message, true);
    button.disabled = false;
    button.textContent = oldText;
  }
}

function formatBytes(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "";
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1).replace(".", ",") + " KB";
  return (n / 1024 / 1024).toFixed(2).replace(".", ",") + " MB";
}

function formatDateTime(iso) {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso || "";
  return d.toLocaleString("de-DE", {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit"
  });
}

function timeUntil(iso) {
  const ms = new Date(iso).getTime() - Date.now();
  if (isNaN(ms)) return "";
  if (ms <= 0) return "wird gleich gelöscht";
  const days = Math.floor(ms / 86400000);
  const hours = Math.floor((ms % 86400000) / 3600000);
  const minutes = Math.max(1, Math.round((ms % 3600000) / 60000));
  if (days >= 1) return "in " + days + (days === 1 ? " Tag" : " Tagen");
  if (hours >= 1) return "in " + hours + " Std.";
  return "in " + minutes + " Min.";
}

async function loadPrinted() {
  const container = $("#printedList");
  const refreshBtn = $("#printedRefreshBtn");
  refreshBtn.disabled = true;
  try {
    const data = await api("/api/printed");
    const files = data.files || [];
    const count = $("#printedCount");
    count.hidden = false;
    count.textContent = files.length === 1 ? "1 Datei" : files.length + " Dateien";
    count.className = "badge " + (files.length ? "green" : "gray");
    const note = $("#printedNote");
    note.hidden = false;
    note.textContent = data.retention_days > 0
      ? "Dateien in printed/ werden " + data.retention_days +
        (data.retention_days === 1 ? " Tag" : " Tage") +
        " nach dem Drucken automatisch gelöscht."
      : "Automatische Löschung ist deaktiviert (PRINTED_RETENTION_DAYS=0).";
    if (!files.length) {
      container.innerHTML = '<div class="empty">Noch keine gedruckten Dateien.</div>';
      return;
    }
    container.innerHTML = files.map((f) => {
      const del = f.delete_at
        ? '<div class="file-delete"><span class="file-date-label">Wird gelöscht</span> ' +
            esc(formatDateTime(f.delete_at)) +
            ' <span class="badge gray">' + esc(timeUntil(f.delete_at)) + '</span></div>'
        : '<div class="file-delete"><span class="file-date-label">Löschung</span> <span class="badge gray">aus</span></div>';
      return '<div class="file-row">' +
        '<div class="file-main">' +
          '<div class="file-name">' + esc(f.name) + '</div>' +
          '<div class="file-size">' + esc(formatBytes(f.size)) + '</div>' +
        '</div>' +
        '<div class="file-dates">' +
          '<div><span class="file-date-label">Gedruckt</span> ' + esc(formatDateTime(f.printed_at)) + '</div>' +
          del +
        '</div>' +
      '</div>';
    }).join("");
  } catch (err) {
    container.innerHTML = '<div class="empty">Liste konnte nicht geladen werden: ' + esc(err.message) + '</div>';
    showToast("Gedruckte Dateien konnten nicht geladen werden: " + err.message, true);
  } finally {
    refreshBtn.disabled = false;
  }
}

$("#refreshBtn").addEventListener("click", () => loadPrinters(true));
$("#printers").addEventListener("click", (event) => {
  const button = event.target.closest(".select-btn");
  if (!button) return;
  selectPrinter(button.dataset.uri, button);
});
$("#printedRefreshBtn").addEventListener("click", () => loadPrinted());

loadStatus();
loadPrinters();
loadPrinted();
setInterval(() => { if (!document.hidden) loadPrinted(); }, 30000);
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
            html = INDEX_HTML.replace("__VERSION__", VERSION)
            self.send_bytes(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/icon.svg":
            try:
                with open(ICON_PATH, "rb") as fh:
                    self.send_bytes(200, fh.read(), "image/svg+xml")
            except OSError:
                self.send_json(404, {"error": "Icon nicht gefunden"})
        elif path == "/preview.jpg":
            preview_path = os.path.join(STATE_DIR, "preview.jpg")
            try:
                with open(preview_path, "rb") as fh:
                    self.send_bytes(200, fh.read(), "image/jpeg")
            except OSError:
                self.send_json(404, {"error": "Kein Vorschaubild vorhanden"})
        elif path == "/api/status":
            self.send_json(200, status_dict())
        elif path == "/api/printed":
            self.send_json(200, printed_files())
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
        name = str(payload.get("name", "") or "").strip()
        if len(name) > 256 or re.search(r"[\x00-\x1f\x7f]", name):
            name = ""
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
        ok, error = apply_printer(uri, name)
        if not ok:
            self.send_json(500, {"error": error or "Drucker konnte nicht gesetzt werden"})
            return
        queue_name = read_saved_queue()
        print(f"webui: Drucker gewechselt auf {queue_name} ({uri})", flush=True)
        self.send_json(200, {"ok": True, **status_dict()})


def main():
    print(
        f"Print_it WebUI: http://0.0.0.0:{WEBUI_PORT}/ (Queue {current_queue()})",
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
