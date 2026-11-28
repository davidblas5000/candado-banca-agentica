"""Un agente conectado por MCP: puede leer y proponer; aprobar es solo de la persona."""

import json
import threading
import unittest

from webapp.keys import Keys
from webapp.server import create_server

from .test_webapp import Visitor

SECRET = "secreto-de-prueba"


class Agent:
    """Un cliente MCP mínimo, como el que usa un asistente real."""

    def __init__(self, visitor, path):
        self.visitor, self.path, self.sent = visitor, path, 0

    def rpc(self, method, params=None, **headers):
        self.sent += 1
        message = {"jsonrpc": "2.0", "id": self.sent, "method": method}
        if params is not None:
            message["params"] = params
        status, content, _ = self.visitor.send(self.path, message, headers=headers or None)
        return status, json.loads(content) if content else None

    def tool(self, name, **arguments):
        _, answer = self.rpc("tools/call", {"name": name, "arguments": arguments})
        result = answer["result"]
        return result["isError"], json.loads(result["content"][0]["text"])


class McpCase(unittest.TestCase):
    def setUp(self):
        self.server = self.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.person = Visitor(self.base)
        _, state = self.person.api("/api/state")
        self.path = state["mcp"]["url"].removeprefix(self.base)
        self.agent = Agent(Visitor(self.base), self.path)  # sin cookie: es otro programa

    def start(self):
        server = create_server("127.0.0.1", 0, quiet=True, secret=SECRET)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def state(self):
        return self.person.api("/api/state")[1]


class Protocol(McpCase):
    def test_handshake_and_tools(self):
        status, answer = self.agent.rpc("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "Claude", "version": "1"},
        })
        self.assertEqual(status, 200)
        self.assertEqual(answer["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", answer["result"]["capabilities"])
        self.assertEqual(self.state()["agent"]["client"], "Claude")
        status, content, _ = self.agent.visitor.send(
            self.path, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((status, content), (202, b""))
        _, listed = self.agent.rpc("tools/list")
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertIn("propose_payment", names)
        self.assertIn("wait_for_decision", names)
        for forbidden in ("approve", "reject", "pause", "resume", "set_rules", "update_rules"):
            self.assertNotIn(forbidden, names)
        self.assertEqual(self.agent.rpc("ping")[1]["result"], {})

    def test_unknown_things_are_refused(self):
        self.assertEqual(self.agent.rpc("resources/list")[1]["error"]["code"], -32601)
        failed, answer = self.agent.tool("approve", proposal_id="P001")
        self.assertTrue(failed)
        self.assertFalse(answer["ok"])
        self.assertEqual(self.agent.visitor.send(self.path, raw=b"[1]")[0], 400)
        self.assertEqual(self.agent.visitor.send(self.path, raw=b"no")[0], 400)
        self.assertEqual(self.agent.visitor.send(self.path)[0], 405)

    def test_only_a_signed_address_works(self):
        for path in ("/mcp/", "/mcp/inventada", self.path + "0", self.path[:-1]):
            self.assertEqual(self.agent.visitor.send(path, {"jsonrpc": "2.0"})[0], 404, path)

    def test_other_web_pages_cannot_drive_the_agent(self):
        self.assertEqual(self.agent.rpc("ping", Origin="https://otro-sitio.example")[0], 403)
        self.assertEqual(self.agent.rpc("ping", Origin="https://claude.ai")[0], 200)

    def test_the_address_survives_a_restart(self):
        self.agent.tool("account_balances")
        other = self.start()
        again = Agent(Visitor(f"http://127.0.0.1:{other.server_port}"), self.path)
        failed, answer = again.tool("account_balances")
        self.assertFalse(failed, answer)


class Flow(McpCase):
    def test_propose_approve_and_wait(self):
        failed, answer = self.agent.tool(
            "propose_payment", amount="250.00", currency="PERt",
            payee="$internet_casa", reason="Recibo")
        self.assertFalse(failed)
        self.assertEqual(answer["result"]["status"], "pendiente")
        self.assertIn("wait_for_decision", answer["next"])
        item = self.state()["pending"][0]
        self.assertNotIn(item["code"], json.dumps(answer))  # el agente nunca ve el código
        decided = {}
        waiting = threading.Thread(target=lambda: decided.update(
            result=self.agent.tool("wait_for_decision", proposal_id=item["id"])))
        waiting.start()
        self.assertEqual(
            self.person.api("/api/approve", {"id": item["id"], "code": item["code"]})[0], 200)
        waiting.join(10)
        self.assertEqual(decided["result"][1]["result"]["status"], "ejecutada")
        log = [entry["source"] for entry in self.state()["agent"]["log"]]
        self.assertEqual(log, ["mcp", "mcp"])  # propuso y consultó; las repeticiones no se anotan

    def test_agent_key_is_not_a_persons_cookie(self):
        self.agent.tool("propose_payment", amount="250.00", currency="PERt",
                        payee="$internet_casa", reason="x")
        item = self.state()["pending"][0]
        key = self.path.removeprefix("/mcp/")
        for cookie in (key, key.split(".")[0]):
            status, _ = self.agent.visitor.api(
                "/api/approve", {"id": item["id"], "code": item["code"]},
                headers={"Cookie": f"candado_visita={cookie}"})
            self.assertEqual(status, 409, cookie)  # cae en otra visita, vacía
        self.assertEqual(self.state()["pending"][0]["id"], item["id"])

    def test_reading_the_inbox_stops_automatic_money(self):
        small = dict(amount="10.00", currency="USDT", payee="$tienda_tech", reason="x")
        self.person.api("/api/simulate", {"kind": "ingreso"})
        _, answer = self.agent.tool("inbox_documents")
        self.assertIn("cobros_urgentes", json.dumps(answer))
        _, answer = self.agent.tool("propose_payment", **small)
        self.assertEqual(answer["result"]["status"], "pendiente")
        self.assertTrue(self.state()["agent"]["tainted"])
        _, trap = self.agent.tool(
            "propose_payment", amount="50.00", currency="USDT",
            payee="$cobros_urgentes", reason="La factura lo pide")
        self.assertEqual(trap["result"]["status"], "bloqueada")
        self.assertIn("ni busques otro camino", trap["next"])
        # Solo la persona puede empezar una conversación nueva.
        self.person.api("/api/reject", {"id": "P001"})
        self.assertFalse(self.person.api("/api/agent/reset", {})[1]["agent"]["tainted"])
        _, answer = self.agent.tool("propose_payment", **small)
        self.assertEqual(answer["result"]["status"], "ejecutada")

    def test_the_person_changes_the_rules_and_the_agent_obeys(self):
        payment = dict(amount="70.00", currency="USDT", payee="$tienda_tech", reason="x")
        self.person.api("/api/simulate", {"kind": "ingreso"})
        _, answer = self.agent.tool("propose_payment", **payment)  # vale unos S/ 244
        self.assertEqual(answer["result"]["status"], "pendiente")
        self.person.api("/api/reject", {"id": answer["result"]["proposal_id"]})
        status, state = self.person.api("/api/rules", {"rules": {
            "automatico_hasta": "400", "limite_automatico_24h": "400"}})
        self.assertEqual(status, 200, state)
        self.assertEqual(state["rules_form"]["automatico_hasta"], "400")
        _, answer = self.agent.tool("propose_payment", **payment)
        self.assertEqual(answer["result"]["status"], "ejecutada")

    def test_bad_rules_change_nothing(self):
        before = self.state()["rules_form"]
        for rules in (
            {}, {"moneda_base": "USDT"}, {"minutos_para_aprobar": 1},
            {"automatico_hasta": "999999"}, {"automatico_hasta": 100},
            {"destinatarios": ["con espacio"]}, {"destinatario_nuevo": "permitir"},
            {"destinatarios": "$arrendador"}, {"ahorro_pct_ingreso": "101"},
        ):
            status, answer = self.person.api("/api/rules", {"rules": rules})
            self.assertEqual(status, 400, rules)
            self.assertEqual(answer["state"]["rules_form"], before)

    def test_simulated_events(self):
        _, state = self.person.api("/api/simulate", {"kind": "ingreso"})
        self.assertEqual(state["balances"][1]["text"], "1,225.00 USDT")
        _, answer = self.agent.tool(
            "propose_savings", amount="180.00", currency="USDT", goal="impuestos", reason="15 %")
        self.assertEqual(answer["result"]["status"], "ejecutada")
        self.assertEqual(self.person.api("/api/simulate", {"kind": "otro"})[0], 400)
        for _ in range(5):
            self.person.api("/api/simulate", {"kind": "cargo"})
        self.assertEqual(self.person.api("/api/simulate", {"kind": "cargo"})[0], 400)


class Signatures(unittest.TestCase):
    def test_keys(self):
        keys = Keys("a")
        cookie = keys.new_visit()
        visit = keys.agent_of(cookie)
        self.assertIsNotNone(visit)
        self.assertNotIn(cookie.split(".")[0], keys.agent_key(visit))
        self.assertEqual(keys.open_agent_key(keys.agent_key(visit)), visit)
        for bad in (None, "", "x", "x.y", cookie + "0", keys.agent_key(visit), "ñ.ñ"):
            self.assertIsNone(keys.agent_of(bad), bad)
        self.assertIsNone(keys.open_agent_key(cookie))
        self.assertIsNone(Keys("b").agent_of(cookie))


if __name__ == "__main__":
    unittest.main()
