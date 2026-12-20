#!/usr/bin/env python3
"""Camera Channels Home Assistant App — dynamic M3U generator, MJPEG relay, and Ingress UI."""

import base64
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

APP_VERSION = "0.3.0"
HTTP_PORT = int(os.environ.get("PORT", "8096"))
OPTIONS_PATH = "/data/options.json"
CONFIG_PATH = "/data/config.json"
INDEX_PATH = "/app/index.html"
SUPERVISOR_HOST = "supervisor"
SUPERVISOR_PORT = 80
LOCAL_CACHE_TTL = 300

_config_lock = threading.Lock()
_local_cache = {"app_host": "", "internal_url": "", "expires": 0.0}
_local_cache_lock = threading.Lock()


def get_token():
    return os.environ.get("SUPERVISOR_TOKEN", "").strip()


def host_only(value):
    """Hostname from a bare host, host:port, or URL; any port is dropped. IPv6 is bracketed."""
    value = (value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        if value.count(":") > 1 and not value.startswith("["):
            return f"[{value.split('/')[0]}]"
        value = "//" + value
    try:
        host = urlparse(value).hostname or ""
    except ValueError:
        return ""
    return f"[{host}]" if ":" in host else host


def normalize_base_url(value):
    value = (value or "").strip().rstrip("/")
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    return value.rstrip("/")


def slugify(value):
    s = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return s or "camera"


def escape_m3u_attr(value):
    return (value or "").replace('"', "'").replace("\r", "").replace("\n", " ").strip()


def supervisor_get(path, token, timeout=6):
    req = urllib.request.Request(
        f"http://{SUPERVISOR_HOST}/{path.lstrip('/')}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    return data


def discover_local_info(token):
    """Resolve HA internal_url and port-free local host with PTR/IPv4/hostname fallbacks."""
    internal_url = ""
    app_host = ""

    if token:
        try:
            cfg = supervisor_get("core/api/config", token)
            if isinstance(cfg, dict):
                raw_internal = (cfg.get("internal_url") or "").strip().rstrip("/")
                if raw_internal:
                    internal_url = raw_internal
                    app_host = host_only(raw_internal)
        except Exception:
            pass

        if not app_host:
            ipv4 = ""
            try:
                net = supervisor_get("network/info", token)
                interfaces = (net.get("interfaces") or []) if isinstance(net, dict) else []
                chosen = next((i for i in interfaces if i.get("primary")), None) or next(
                    (i for i in interfaces if i.get("connected")), None
                )
                addresses = ((chosen or {}).get("ipv4") or {}).get("address") or []
                if addresses:
                    ipv4 = addresses[0].split("/")[0]
            except Exception:
                pass

            if ipv4:
                try:
                    name = socket.gethostbyaddr(ipv4)[0].rstrip(".")
                    if name and name != ipv4:
                        app_host = host_only(name)
                except Exception:
                    pass
                if not app_host:
                    app_host = ipv4

        if not app_host:
            try:
                hinfo = supervisor_get("host/info", token)
                if isinstance(hinfo, dict):
                    hostname = (hinfo.get("hostname") or "").strip()
                    if hostname:
                        app_host = host_only(hostname)
            except Exception:
                pass

    return app_host, internal_url


def cached_local_info(token):
    now = time.time()
    with _local_cache_lock:
        if _local_cache["app_host"] and now < _local_cache["expires"]:
            return _local_cache["app_host"], _local_cache["internal_url"]
    app_host, internal_url = discover_local_info(token)
    if app_host or internal_url:
        with _local_cache_lock:
            _local_cache.update(
                app_host=app_host,
                internal_url=internal_url,
                expires=now + LOCAL_CACHE_TTL,
            )
    return app_host, internal_url


def load_options():
    try:
        with open(OPTIONS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def normalize_channel(ch, default_group="Cameras", idx=0):
    if not isinstance(ch, dict):
        return None
    mode = str(ch.get("mode") or "hls").strip().lower()
    if mode not in ("hls", "mjpeg", "custom"):
        mode = "hls"
    name = str(ch.get("name") or "").strip() or f"Camera {idx + 1}"
    cid = slugify(str(ch.get("id") or "") or name)
    entity_id = str(ch.get("entity_id") or "").strip()
    url = str(ch.get("url") or "").strip()
    logo_entity = str(ch.get("logo_entity") or "").strip()
    logo_url = str(ch.get("logo_url") or "").strip()
    group = str(ch.get("group") or "").strip() or default_group
    enabled = bool(ch.get("enabled", True))
    return {
        "id": cid,
        "name": name,
        "mode": mode,
        "entity_id": entity_id,
        "url": url,
        "logo_entity": logo_entity,
        "logo_url": logo_url,
        "group": group,
        "enabled": enabled,
    }


def load_config():
    opts = load_options()
    default_group = str(opts.get("default_group") or "Cameras").strip() or "Cameras"
    cfg = {
        "public_host": str(opts.get("public_host") or "").strip(),
        "ha_base_url": str(opts.get("ha_base_url") or "").strip(),
        "default_group": default_group,
        "channels": [],
    }
    with _config_lock:
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                if "public_host" in saved:
                    cfg["public_host"] = str(saved.get("public_host") or "").strip()
                if "ha_base_url" in saved:
                    cfg["ha_base_url"] = str(saved.get("ha_base_url") or "").strip()
                if "default_group" in saved and str(saved.get("default_group") or "").strip():
                    cfg["default_group"] = str(saved.get("default_group")).strip()
                raw_channels = saved.get("channels")
                if isinstance(raw_channels, list):
                    seen = {}
                    cleaned = []
                    for i, item in enumerate(raw_channels):
                        norm = normalize_channel(item, cfg["default_group"], i)
                        if not norm:
                            continue
                        base_id = norm["id"]
                        count = seen.get(base_id, 0) + 1
                        seen[base_id] = count
                        if count > 1:
                            norm["id"] = f"{base_id}-{count}"
                        cleaned.append(norm)
                    cfg["channels"] = cleaned
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[camera_channels] config load error: {e}", file=sys.stderr, flush=True)
    return cfg


def save_config(new_cfg):
    default_group = str(new_cfg.get("default_group") or "Cameras").strip() or "Cameras"
    raw_channels = new_cfg.get("channels") if isinstance(new_cfg.get("channels"), list) else []
    seen = {}
    cleaned = []
    for i, item in enumerate(raw_channels):
        norm = normalize_channel(item, default_group, i)
        if not norm:
            continue
        base_id = norm["id"]
        count = seen.get(base_id, 0) + 1
        seen[base_id] = count
        if count > 1:
            norm["id"] = f"{base_id}-{count}"
        cleaned.append(norm)

    data = {
        "public_host": str(new_cfg.get("public_host") or "").strip(),
        "ha_base_url": str(new_cfg.get("ha_base_url") or "").strip(),
        "default_group": default_group,
        "channels": cleaned,
    }
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    tmp_path = CONFIG_PATH + ".tmp"
    with _config_lock:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_path, CONFIG_PATH)
    return data


class HAWebSocket:
    """Minimal RFC 6455 client for Home Assistant's Supervisor WebSocket endpoint."""

    def __init__(self, token, timeout=15):
        self.s = socket.create_connection((SUPERVISOR_HOST, SUPERVISOR_PORT), timeout=timeout)
        self.buf = b""
        self.i = 0
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            "GET /core/websocket HTTP/1.1\r\n"
            f"Host: {SUPERVISOR_HOST}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.s.sendall(req.encode("ascii"))
        while b"\r\n\r\n" not in self.buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed early")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        status_line = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status_line:
            raise RuntimeError(f"WebSocket upgrade failed: {status_line.decode('utf-8', 'replace')}")
        hello = self.recv()
        if hello.get("type") == "auth_required":
            self.send({"type": "auth", "access_token": token})
            auth = self.recv()
            if auth.get("type") != "auth_ok":
                raise RuntimeError(f"WebSocket auth failed: {auth}")

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass

    def _send_frame(self, opcode, data):
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = bytes([0x80 | opcode, 0x80 | n])
        elif n < 65536:
            hdr = bytes([0x80 | opcode, 0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr = bytes([0x80 | opcode, 0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.s.sendall(hdr + mask + masked)

    def send(self, obj):
        self._send_frame(0x1, json.dumps(obj).encode("utf-8"))

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket closed")
            self.buf += chunk

    def recv(self):
        msg = b""
        while True:
            self._need(2)
            b1, b2 = self.buf[0], self.buf[1]
            ln = b2 & 0x7F
            off = 2
            if ln == 126:
                self._need(4)
                ln = struct.unpack(">H", self.buf[2:4])[0]
                off = 4
            elif ln == 127:
                self._need(10)
                ln = struct.unpack(">Q", self.buf[2:10])[0]
                off = 10
            self._need(off + ln)
            payload = self.buf[off : off + ln]
            self.buf = self.buf[off + ln :]
            op = b1 & 0x0F
            if op == 0x9:  # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if op == 0xA:  # pong
                continue
            if op in (0x0, 0x1):
                msg += payload
                if b1 & 0x80:
                    return json.loads(msg.decode("utf-8"))
            elif op == 0x8:
                raise RuntimeError("WebSocket closed by server")

    def call(self, **params):
        self.i += 1
        params["id"] = self.i
        self.send(params)
        while True:
            reply = self.recv()
            if reply.get("id") == self.i:
                return reply


def list_ha_cameras(token):
    if not token:
        return []
    states = supervisor_get("core/api/states", token, timeout=8)
    if not isinstance(states, list):
        return []
    cams = []
    for st in states:
        eid = st.get("entity_id", "")
        if not eid.startswith("camera."):
            continue
        attrs = st.get("attributes") or {}
        cams.append({
            "entity_id": eid,
            "name": attrs.get("friendly_name") or eid.replace("camera.", "").replace("_", " ").title(),
            "state": st.get("state") or "unknown",
        })
    cams.sort(key=lambda c: (c["name"].lower(), c["entity_id"]))
    return cams


def resolve_urls(cfg, token, req_host_header=""):
    """Resolve app_base_url (port-free host + :HTTP_PORT) and ha_base_url (for HA HLS/logos)."""
    discovered_host, discovered_internal = cached_local_info(token)
    req_host = host_only((req_host_header or "").split(",")[0])

    app_host = host_only(cfg.get("public_host")) or discovered_host or req_host or "127.0.0.1"
    app_base_url = f"http://{app_host}:{HTTP_PORT}"

    ha_base = normalize_base_url(cfg.get("ha_base_url"))
    if not ha_base:
        if discovered_internal:
            ha_base = discovered_internal.rstrip("/")
        elif host_only(cfg.get("public_host")):
            ha_base = f"http://{host_only(cfg.get('public_host'))}:8123"
        else:
            ha_base = f"http://{app_host}:8123"

    return {
        "app_host": app_host,
        "app_base_url": app_base_url,
        "m3u_url": f"{app_base_url}/cameras.m3u",
        "ts_m3u_url": f"{app_base_url}/cameras-ts.m3u",
        "ha_base_url": ha_base,
        "discovered_internal_url": discovered_internal,
    }


def build_m3u(cfg, token, req_host_header="", fmt="hls"):
    """Build fresh #EXTM3U playlist (fmt="hls" or "ts") and return (m3u_text, channel_count, warnings)."""
    urls = resolve_urls(cfg, token, req_host_header)
    app_base = urls["app_base_url"]
    ha_base = urls["ha_base_url"]
    default_group = cfg.get("default_group") or "Cameras"

    enabled_channels = [ch for ch in cfg.get("channels", []) if ch.get("enabled", True)]
    lines = ["#EXTM3U"]
    warnings = []
    emitted = 0

    needs_ws = any(
        ch["mode"] == "hls"
        or bool(ch.get("logo_entity"))
        or (ch["mode"] in ("hls", "mjpeg") and bool(ch.get("entity_id")))
        for ch in enabled_channels
    )

    ws = None
    if needs_ws and token:
        try:
            ws = HAWebSocket(token)
        except Exception as e:
            warnings.append(f"Home Assistant WebSocket unavailable: {e}")

    try:
        for ch in enabled_channels:
            cid = escape_m3u_attr(ch["id"])
            name = escape_m3u_attr(ch["name"])
            group = escape_m3u_attr(ch.get("group") or default_group)
            mode = ch["mode"]
            entity_id = ch.get("entity_id") or ""

            stream_url = ""
            if mode == "hls":
                if not entity_id:
                    warnings.append(f"{name}: missing camera entity")
                    continue
                ext = "ts" if fmt == "ts" else "m3u8"
                stream_url = f"{app_base}/stream/{urllib.parse.quote(ch['id'])}.{ext}"
            elif mode == "mjpeg":
                if not entity_id:
                    warnings.append(f"{name}: missing camera entity")
                    continue
                stream_url = f"{app_base}/mjpeg/{urllib.parse.quote(ch['id'])}.mjpeg"
            elif mode == "custom":
                stream_url = (ch.get("url") or "").strip()
                if not stream_url:
                    warnings.append(f"{name}: missing custom stream URL")
                    continue
                if fmt == "ts" and "/api/stream.m3u8" in stream_url:
                    stream_url = stream_url.replace("/api/stream.m3u8", "/api/stream.ts", 1)

            logo_url = (ch.get("logo_url") or "").strip()
            logo_entity = (ch.get("logo_entity") or "").strip()
            if not logo_entity and mode in ("hls", "mjpeg"):
                logo_entity = entity_id
            if not logo_url and logo_entity and ws:
                try:
                    sig = ws.call(
                        type="auth/sign_path",
                        path=f"/api/camera_proxy/{logo_entity}",
                        expires=86400,
                    )
                    if sig.get("success") and sig.get("result", {}).get("path"):
                        logo_url = f"{ha_base}{sig['result']['path']}"
                except Exception:
                    pass

            attrs = [f'tvg-id="{cid}"', f'tvg-name="{name}"']
            if logo_url:
                attrs.append(f'tvg-logo="{escape_m3u_attr(logo_url)}"')
            if group:
                attrs.append(f'group-title="{group}"')

            lines.append(f"#EXTINF:-1 {' '.join(attrs)},{name}")
            lines.append(stream_url)
            emitted += 1
    finally:
        if ws:
            ws.close()

    return "\n".join(lines) + "\n", emitted, warnings


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"[http] {self.address_string()} - {fmt % args}", flush=True)

    def _req_host(self):
        return self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or ""

    def send_bytes(self, code, content_type, data, head_only=False):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not head_only and data:
            self.wfile.write(data)

    def send_json(self, code, obj, head_only=False):
        body = json.dumps(obj).encode("utf-8")
        self.send_bytes(code, "application/json; charset=utf-8", body, head_only=head_only)

    def do_HEAD(self):
        self._handle_read(head_only=True)

    def do_GET(self):
        self._handle_read(head_only=False)

    def _handle_read(self, head_only=False):
        parsed = urlparse(self.path)
        path = parsed.path
        token = get_token()

        if path in ("/", "/index.html"):
            try:
                with open(INDEX_PATH, "rb") as f:
                    data = f.read()
                self.send_bytes(200, "text/html; charset=utf-8", data, head_only=head_only)
            except Exception as e:
                self.send_bytes(500, "text/plain; charset=utf-8", f"UI error: {e}".encode("utf-8"), head_only=head_only)
            return

        if path in ("/cameras.m3u", "/playlist.m3u", "/cameras-ts.m3u", "/playlist-ts.m3u"):
            cfg = load_config()
            if head_only:
                self.send_bytes(200, "audio/x-mpegurl; charset=utf-8", b"", head_only=True)
                return
            qs = urllib.parse.parse_qs(parsed.query)
            fmt = "ts" if (path.endswith("-ts.m3u") or (qs.get("format", [""])[0].lower() == "ts")) else "hls"
            try:
                m3u_text, _, _ = build_m3u(cfg, token, self._req_host(), fmt=fmt)
                self.send_bytes(200, "audio/x-mpegurl; charset=utf-8", m3u_text.encode("utf-8"))
            except Exception as e:
                self.send_bytes(502, "text/plain; charset=utf-8", f"M3U generation failed: {e}\n".encode("utf-8"))
            return

        if path == "/api/status":
            cfg = load_config()
            urls = resolve_urls(cfg, token, self._req_host())
            enabled_count = sum(1 for c in cfg["channels"] if c.get("enabled", True))
            self.send_json(
                200,
                {
                    "version": APP_VERSION,
                    "port": HTTP_PORT,
                    "total_channels": len(cfg["channels"]),
                    "enabled_channels": enabled_count,
                    "supervisor_connected": bool(token),
                    **urls,
                },
                head_only=head_only,
            )
            return

        if path == "/api/config":
            self.send_json(200, load_config(), head_only=head_only)
            return

        if path == "/api/cameras":
            try:
                cams = list_ha_cameras(token)
                self.send_json(200, {"cameras": cams}, head_only=head_only)
            except Exception as e:
                self.send_json(502, {"cameras": [], "error": str(e)}, head_only=head_only)
            return

        if path == "/api/preview.m3u":
            cfg = load_config()
            t0 = time.monotonic()
            m3u_text, count, warnings = build_m3u(cfg, token, self._req_host())
            elapsed_ms = int(round((time.monotonic() - t0) * 1000))
            self.send_json(
                200,
                {
                    "m3u": m3u_text,
                    "channel_count": count,
                    "elapsed_ms": elapsed_ms,
                    "warnings": warnings,
                },
                head_only=head_only,
            )
            return

        if path.startswith("/api/thumb/"):
            entity_id = urllib.parse.unquote(path[len("/api/thumb/"):]).strip()
            if not re.match(r"^camera\.[a-zA-Z0-9_]+$", entity_id) or not token:
                self.send_bytes(404, "text/plain; charset=utf-8", b"not found", head_only=head_only)
                return
            try:
                req = urllib.request.Request(
                    f"http://{SUPERVISOR_HOST}/core/api/camera_proxy/{entity_id}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(req, timeout=8) as r:
                    ctype = r.headers.get("Content-Type", "image/jpeg")
                    data = r.read()
                self.send_bytes(200, ctype, data, head_only=head_only)
            except Exception:
                self.send_bytes(404, "text/plain; charset=utf-8", b"unavailable", head_only=head_only)
            return

        if path.startswith("/stream/") and path.endswith(".m3u8"):
            cid = urllib.parse.unquote(path[len("/stream/") : -len(".m3u8")]).strip()
            cfg = load_config()
            ch = next((c for c in cfg["channels"] if c["id"] == cid), None)
            if not ch or not ch.get("entity_id") or not token:
                self.send_bytes(404, "text/plain; charset=utf-8", b"channel not found", head_only=head_only)
                return
            urls = resolve_urls(cfg, token, self._req_host())
            ha_base = urls["ha_base_url"]
            ws = None
            try:
                ws = HAWebSocket(token)
                resp = ws.call(type="camera/stream", entity_id=ch["entity_id"], format="hls")
                if not (resp.get("success") and resp.get("result", {}).get("url")):
                    err_msg = (resp.get("error") or {}).get("message") or "stream unavailable"
                    self.send_bytes(502, "text/plain; charset=utf-8", f"{err_msg}\n".encode("utf-8"), head_only=head_only)
                    return
                rel = resp["result"]["url"]
                target = rel if "://" in rel else f"{ha_base}{rel}"
                self.send_response(302)
                self.send_header("Location", target)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", "0")
                self.end_headers()
            except Exception as e:
                self.send_bytes(502, "text/plain; charset=utf-8", f"HLS stream failed: {e}\n".encode("utf-8"), head_only=head_only)
            finally:
                if ws:
                    ws.close()
            return


        if path.startswith("/stream/") and path.endswith(".ts"):
            cid = urllib.parse.unquote(path[len("/stream/") : -len(".ts")]).strip()
            cfg = load_config()
            ch = next((c for c in cfg["channels"] if c["id"] == cid), None)
            if not ch or not ch.get("entity_id") or not token:
                self.send_bytes(404, "text/plain; charset=utf-8", b"channel not found", head_only=head_only)
                return
            if head_only:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                return
            ws = None
            proc = None
            try:
                ws = HAWebSocket(token)
                resp = ws.call(type="camera/stream", entity_id=ch["entity_id"], format="hls")
                if not (resp.get("success") and resp.get("result", {}).get("url")):
                    err_msg = (resp.get("error") or {}).get("message") or "stream unavailable"
                    self.send_bytes(502, "text/plain; charset=utf-8", f"{err_msg}\n".encode("utf-8"))
                    return
                rel = resp["result"]["url"]
                ws.close()
                ws = None
                internal_url = rel if "://" in rel else f"http://{SUPERVISOR_HOST}/core{rel}"
                cmd = [
                    "ffmpeg",
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel", "error",
                    "-fflags", "+genpts+nobuffer",
                    "-live_start_index", "-1",
                    "-headers", f"Authorization: Bearer {token}\r\n",
                    "-i", internal_url,
                    "-map", "0:v:0",
                    "-map", "0:a?",
                    "-c", "copy",
                    "-f", "mpegts",
                    "-mpegts_flags", "+resend_headers",
                    "pipe:1",
                ]
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
                first = proc.stdout.read(188 * 16)
                if not first:
                    err_out = (proc.stderr.read() or b"").decode("utf-8", errors="replace").strip()
                    self.send_bytes(502, "text/plain; charset=utf-8", f"MPEG-TS remux failed: {err_out or 'no output'}\n".encode("utf-8"))
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(first)
                self.wfile.flush()
                while True:
                    chunk = proc.stdout.read(188 * 64)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                print(f"[ts] {cid} stream error: {e}", file=sys.stderr, flush=True)
            finally:
                if ws:
                    ws.close()
                if proc is not None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=2)
                    except Exception:
                        try:
                            proc.kill()
                            proc.wait(timeout=1)
                        except Exception:
                            pass
            return

        if path.startswith("/mjpeg/") and path.endswith(".mjpeg"):
            cid = urllib.parse.unquote(path[len("/mjpeg/") : -len(".mjpeg")]).strip()
            cfg = load_config()
            ch = next((c for c in cfg["channels"] if c["id"] == cid), None)
            if not ch or not ch.get("entity_id") or not token:
                self.send_bytes(404, "text/plain; charset=utf-8", b"channel not found", head_only=head_only)
                return
            if head_only:
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            try:
                req = urllib.request.Request(
                    f"http://{SUPERVISOR_HOST}/core/api/camera_proxy_stream/{ch['entity_id']}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(req, timeout=15) as upstream:
                    ctype = upstream.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    while True:
                        chunk = upstream.read(16384)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                print(f"[mjpeg] {cid} stream error: {e}", file=sys.stderr, flush=True)
            return

        self.send_bytes(404, "text/plain; charset=utf-8", b"Not Found", head_only=head_only)

    def do_PUT(self):
        path = urlparse(self.path).path
        if path != "/api/config":
            self.send_bytes(404, "text/plain; charset=utf-8", b"Not Found")
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length > 2 * 1024 * 1024:
                self.send_json(413, {"error": "Payload too large"})
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                self.send_json(400, {"error": "Invalid JSON object"})
                return
            saved = save_config(payload)
            urls = resolve_urls(saved, get_token(), self._req_host())
            self.send_json(200, {"ok": True, "config": saved, "urls": urls})
        except Exception as e:
            self.send_json(400, {"error": str(e)})


def main():
    server = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), Handler)
    print(f"[camera_channels] v{APP_VERSION} listening on :{HTTP_PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
