"""Conexión para agentes de IA (MCP): initialize, tools/list, tools/call por HTTP real, clave obligatoria, rechazo de
páginas web y el puente stdio (catcinema_mcp.py) que reenvía al servidor."""
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from editor import agent_server as srv  # noqa: E402
from editor.command_api import CommandAPI  # noqa: E402
from editor.controller import Controller  # noqa: E402


class AgentServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.events = []
        self.server = srv.AgentServer(CommandAPI(Controller()), self.tmp.name, on_event=self.events.append)
        self.server.cfg = {}
        srv.save_config(self.tmp.name, {"token": "k" * 32, "port": 0})       # puerto libre cualquiera
        self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def post(self, body, token=None, headers=None):
        h = {"Content-Type": "application/json", "Authorization": f"Bearer {token or self.server.token}"}
        h.update(headers or {})
        req = urllib.request.Request(self.server.url, data=json.dumps(body).encode(), headers=h, method="POST")
        with urllib.request.urlopen(req, timeout=20) as res:
            raw = res.read()
            return res.status, (json.loads(raw) if raw else None)

    def test_handshake_list_and_call(self):
        code, ans = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                               "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "test", "version": "1"}}})
        self.assertEqual(code, 200)
        self.assertEqual(ans["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", ans["result"]["capabilities"])
        code, ans = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((code, ans), (202, None))
        code, ans = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in ans["result"]["tools"]}
        self.assertIn("insert_clip", names)
        self.assertTrue(all(t["inputSchema"]["type"] == "object" for t in ans["result"]["tools"]))
        code, ans = self.post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                               "params": {"name": "add_marker", "arguments": {"time": 2, "name": "IA"}}})
        self.assertFalse(ans["result"]["isError"])
        code, ans = self.post({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                               "params": {"name": "get_project", "arguments": {}}})
        info = json.loads(ans["result"]["content"][0]["text"])
        self.assertEqual(info["markers"][0]["name"], "IA")
        self.assertTrue(any("add_marker" in e for e in self.events))

    def test_errors_go_back_to_the_agent(self):
        _, ans = self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": "insert_clip", "arguments": {}}})
        self.assertTrue(ans["result"]["isError"])
        _, ans = self.post({"jsonrpc": "2.0", "id": 2, "method": "no/existe"})
        self.assertEqual(ans["error"]["code"], -32601)

    def test_key_and_origin_are_required(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, token="mala")
        self.assertEqual(cm.exception.code, 401)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Origin": "https://example.com"})
        self.assertEqual(cm.exception.code, 403)

    def test_a_rejected_request_always_gets_its_answer(self):
        """El servidor lee el cuerpo antes de rechazar: si no, Windows corta la conexión y la respuesta se pierde."""
        big = {"jsonrpc": "2.0", "id": 1, "method": "ping", "pad": "x" * 400_000}
        for _ in range(8):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.post(big, token="mala")
            self.assertEqual(cm.exception.code, 401)

    def test_only_this_computer(self):
        self.assertEqual(self.server.httpd.server_address[0], "127.0.0.1")

    def test_stop_forgets_the_port(self):
        self.server.stop()
        self.assertNotIn("port_in_use", srv.load_config(self.tmp.name))
        self.server.start()

    def test_stdio_bridge(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                  "params": {"name": "add_marker", "arguments": {"time": 1}}}]
        text = "".join(json.dumps(m) + "\n" for m in lines) + "not json\n"
        out = subprocess.run([sys.executable, str(ROOT / "catcinema_mcp.py"), "--data", self.tmp.name],
                             input=text.encode(), capture_output=True, timeout=60).stdout.decode().splitlines()
        answers = [json.loads(x) for x in out]
        self.assertEqual([a.get("id") for a in answers], [1, 2, None])
        self.assertEqual(answers[0]["result"]["protocolVersion"], "2024-11-05")
        self.assertFalse(answers[1]["result"]["isError"])
        self.assertEqual(answers[2]["error"]["code"], -32700)

    def test_bridge_without_editor(self):
        self.server.stop()
        out = subprocess.run([sys.executable, str(ROOT / "catcinema_mcp.py"), "--data", self.tmp.name],
                             input=b'\xef\xbb\xbf{"jsonrpc":"2.0","id":7,"method":"ping"}\n',   # con BOM (PowerShell 5)
                             capture_output=True,
                             timeout=60).stdout.decode()
        ans = json.loads(out)
        self.assertEqual(ans["id"], 7)
        self.assertIn("not reachable", ans["error"]["message"])
        self.server.start()


if __name__ == "__main__":
    unittest.main()
