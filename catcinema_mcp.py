"""
catcinema_mcp - MCP bridge (stdio) for Cat Cinema Studio Pro. Standard library only.

AI apps that start a program to talk to it (MCP over stdio) run this; it forwards every message to the open
Cat Cinema (Herramientas → Conexión para agentes de IA must be on). It reads the address and the key from the
editor's data folder (agent.json), so nothing has to be copied by hand.

    python catcinema_mcp.py            (from the source code)
    catcinema-mcp.exe                  (next to "Cat Cinema Studio Pro.exe")

Options: --data <folder> to use another data folder (portable version).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

APP_VENDOR, APP_NAME = "KimeraStudios", "CatCinemaStudioPro"


def data_dir(argv) -> str:
    if "--data" in argv:
        return argv[argv.index("--data") + 1]
    exe_dir = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    if os.path.isfile(os.path.join(exe_dir, "portable.txt")):
        return os.path.join(exe_dir, "datos")
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, APP_VENDOR, APP_NAME)         # la misma regla que editor.studio_state.app_data_dir


def config(folder: str) -> dict:
    try:
        with open(os.path.join(folder, "agent.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


NOT_RUNNING = ("Cat Cinema Studio Pro is not reachable. Open it and turn on Herramientas → "
               "Conexión para agentes de IA, then try again.")


def forward(message: dict, folder: str):
    cfg = config(folder)
    port = cfg.get("port_in_use")
    token = cfg.get("token")
    if not port or not token:
        raise ConnectionError(NOT_RUNNING)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=json.dumps(message).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "Authorization": f"Bearer {token}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3600) as res:           # un render largo puede tardar
            body = res.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise ConnectionError("The key changed: restart this connection in your AI app.") from exc
        raise ConnectionError(f"Cat Cinema answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ConnectionError(NOT_RUNNING) from exc
    return json.loads(body.decode("utf-8")) if body else None


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    folder = data_dir(argv)
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    for raw in stdin:
        line = raw.strip().removeprefix(b"\xef\xbb\xbf").strip()   # algunas consolas anteponen la marca BOM de UTF-8
        if not line:
            continue
        try:
            message = json.loads(line.decode("utf-8"))
        except ValueError:
            answer = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            try:
                answer = forward(message, folder)
            except ConnectionError as exc:
                mid = message.get("id") if isinstance(message, dict) else None
                answer = None if mid is None else {"jsonrpc": "2.0", "id": mid,
                                                   "error": {"code": -32000, "message": str(exc)}}
        if answer is not None:
            stdout.write(json.dumps(answer, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
