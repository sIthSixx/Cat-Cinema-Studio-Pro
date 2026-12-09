"""
editor.agent_server - connection for AI agents (no Qt): the Model Context Protocol (MCP) over the editor's
command API (editor.command_api), so an agent (Claude, ChatGPT or any MCP client) can drive Cat Cinema.

* OFF by default. Turned on in Herramientas → Conexión para agentes de IA.
* Only this computer: it listens on 127.0.0.1, never on the network.
* Needs the key (a random token kept in the user's data folder, `agent.json`): `Authorization: Bearer <key>`.
* Requests from web pages are refused (they carry an Origin header), so a website can't reach it.
* One command at a time; each command is one undo step, so the person can undo whatever the agent did.

Transports:
  - HTTP (MCP «Streamable HTTP», plain JSON answers): POST http://127.0.0.1:<port>/mcp
  - stdio, for clients that start a program: `catcinema_mcp.py` (or catcinema-mcp.exe) forwards to the HTTP one.

Standard library only.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from .command_api import CommandAPI, CommandError

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PORT = 47760
CONFIG = "agent.json"
SERVER_NAME = "cat-cinema-studio-pro"
INSTRUCTIONS = (
    "You are editing video in Cat Cinema Studio Pro, a desktop video editor the person is looking at. "
    "Start with get_project (clips, tracks and ids). Times are in seconds. Every command is one undo step and the "
    "person sees the changes live. Use get_frame to look at the result. Do not save over the person's project or "
    "render files unless they asked for it.")


# ------------------------------------------------------------------------------------------------------
# Config (port + key)
# ------------------------------------------------------------------------------------------------------

def load_config(data_dir: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(data_dir, CONFIG), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("token"):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_config(data_dir: str, data: Dict[str, Any]) -> None:
    path = os.path.join(data_dir, CONFIG)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def ensure_config(data_dir: str, new_token: bool = False) -> Dict[str, Any]:
    cfg = load_config(data_dir)
    if new_token or not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(24)
    cfg.setdefault("port", DEFAULT_PORT)
    save_config(data_dir, cfg)
    return cfg


# ------------------------------------------------------------------------------------------------------
# MCP (JSON-RPC 2.0)
# ------------------------------------------------------------------------------------------------------

def _result(mid, result) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def tool_content(name: str, value: Any) -> list:
    """MCP content of a command's result: JSON text, plus the picture for get_frame (so the agent can see it)."""
    content = [{"type": "text", "text": json.dumps(value, ensure_ascii=False, indent=1)}]
    if name == "get_frame" and isinstance(value, dict) and value.get("path"):
        try:
            with open(value["path"], "rb") as fh:
                content.append({"type": "image", "mimeType": "image/png",
                                "data": base64.b64encode(fh.read()).decode("ascii")})
        except OSError:
            pass
    return content


def handle(message: Any, api: CommandAPI, lock: Optional[threading.Lock] = None) -> Optional[dict]:
    """Answers one JSON-RPC message (None for notifications)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
    mid, method, params = message.get("id"), message["method"], message.get("params") or {}
    if mid is None:                                    # notification (e.g. notifications/initialized)
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        from . import branding
        return _result(mid, {"protocolVersion": version,
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": SERVER_NAME, "title": "Cat Cinema Studio Pro",
                                            "version": getattr(branding, "VERSION", "2.0")},
                             "instructions": INSTRUCTIONS})
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        tools = [{"name": d["name"], "description": d["description"], "inputSchema": d["input_schema"],
                  "annotations": {"readOnlyHint": d["read_only"]}} for d in api.describe()]
        return _result(mid, {"tools": tools})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return _error(mid, -32602, "tools/call needs name and arguments")
        try:
            if lock is not None:
                with lock:
                    value = api.call(name, args)
            else:
                value = api.call(name, args)
            return _result(mid, {"content": tool_content(name, value), "isError": False})
        except CommandError as exc:
            return _result(mid, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        except Exception as exc:                                    # noqa: BLE001 - el agente debe recibir el error
            logging.exception("Comando de agente falló: %s", name)
            return _result(mid, {"content": [{"type": "text", "text": f"{name} failed: {exc}"}], "isError": True})
    return _error(mid, -32601, f"Method not found: {method}")


# ------------------------------------------------------------------------------------------------------
# HTTP server
# ------------------------------------------------------------------------------------------------------

class AgentServer:
    def __init__(self, api: CommandAPI, data_dir: str, on_event=None) -> None:
        self.api = api
        self.data_dir = data_dir
        self.on_event = on_event or (lambda text: None)      # «Un agente usó insert_clip» (registro de eventos)
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.lock = threading.Lock()
        self.cfg: Dict[str, Any] = {}

    @property
    def running(self) -> bool:
        return self.httpd is not None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp" if self.running else ""

    @property
    def port(self) -> int:
        return self.httpd.server_address[1] if self.httpd else int(self.cfg.get("port", DEFAULT_PORT))

    @property
    def token(self) -> str:
        return self.cfg.get("token", "")

    def start(self) -> str:
        if self.running:
            return self.url
        self.cfg = ensure_config(self.data_dir)
        server = self
        handler = type("Handler", (_Handler,), {"server_ref": server})
        try:
            self.httpd = ThreadingHTTPServer(("127.0.0.1", int(self.cfg["port"])), handler)
        except OSError:                                             # puerto ocupado: otro libre
            self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.cfg["port_in_use"] = self.httpd.server_address[1]
        save_config(self.data_dir, self.cfg)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="cat-agentes")
        self.thread.start()
        logging.info("Conexión para agentes activa en %s", self.url)
        return self.url

    def stop(self) -> None:
        if self.httpd is None:
            return
        self.httpd.shutdown()
        self.httpd.server_close()
        self.httpd = None
        self.cfg.pop("port_in_use", None)
        save_config(self.data_dir, self.cfg)
        logging.info("Conexión para agentes apagada")

    def new_token(self) -> str:
        self.cfg = ensure_config(self.data_dir, new_token=True)
        return self.token


class _Handler(BaseHTTPRequestHandler):
    server_ref: AgentServer = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args) -> None:                     # sin ruido en la consola
        logging.debug("agentes: " + fmt, *args)

    def _send(self, code: int, body: Optional[dict] = None) -> None:
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _drain(self) -> None:
        """Lee y tira el cuerpo de una petición que se rechaza. Si el socket se cierra con datos sin leer, Windows
        corta la conexión de golpe (RST) y el cliente puede perder la respuesta (401, 403…)."""
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        n = min(max(0, n), 1_000_000)
        while n > 0:
            chunk = self.rfile.read(min(n, 65536))
            if not chunk:
                break
            n -= len(chunk)

    def _allowed(self) -> bool:
        if self.headers.get("Origin"):                       # una página web: nunca
            self._drain()
            self._send(403, {"error": "Browser requests are not allowed"})
            return False
        auth = self.headers.get("Authorization", "")
        token = self.server_ref.token
        if not token or not secrets.compare_digest(auth, f"Bearer {token}"):
            self._drain()
            self._send(401, {"error": "Missing or wrong key (Authorization: Bearer <key>)"})
            return False
        return True

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"app": "Cat Cinema Studio Pro", "mcp": "/mcp"})
            return
        if self.path.startswith("/mcp"):
            self._send(405)                                   # sin flujo SSE: solo respuestas JSON
            return
        self._send(404, {"error": "Not found"})

    def do_DELETE(self) -> None:
        self._send(405)

    def do_POST(self) -> None:
        if not self.path.startswith("/mcp"):
            self._drain()
            self._send(404, {"error": "Not found"})
            return
        if not self._allowed():
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 10_000_000:
                raise ValueError("bad length")
            message = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, _error(None, -32700, "Parse error"))
            return
        server = self.server_ref
        if isinstance(message, list):                                 # lote
            answers = [a for a in (handle(m, server.api, server.lock) for m in message) if a is not None]
            self._send(200 if answers else 202, answers or None)
            return
        if isinstance(message, dict) and message.get("method") == "tools/call":
            server.on_event(f"Un agente de IA usó «{(message.get('params') or {}).get('name')}»")
        answer = handle(message, server.api, server.lock)
        if answer is None:
            self._send(202)
        else:
            self._send(200, answer)
