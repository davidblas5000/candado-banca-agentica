import contextlib
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

from scenario import STEPS
from webapp.server import SessionStore, create_server

from .test_agent import FakeModel, say, use

PAYMENT = {"action": "pago", "amount": "10.00", "currency": "PERt",
           "payee": "$internet_casa", "external": False}


class Visitor:
    """Un navegador con su propia cookie."""

    def __init__(self, base):
        self.base = base
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def send(self, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        sent = {"Content-Type": "application/json"} if data is not None else {}
        request = urllib.request.Request(self.base + path, data, {**sent, **(headers or {})})
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read(), error.headers

    def api(self, path, body=None, **extra):
        status, content, _ = self.send(path, body, **extra)
        return status, json.loads(content)


class WebCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server("127.0.0.1", 0, quiet=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.me = Visitor(self.base)
        self.me.api("/api/state")

    def first_pending(self, visitor=None):
        """El primer paso ahorra solo; el segundo ya espera aprobación."""
        visitor = visitor or self.me
        visitor.api("/api/step", {})
        return visitor.api("/api/step", {})[1]


class Pages(WebCase):
    def test_page_and_assets_carry_security_headers(self):
        for path in ("/", "/app.js", "/styles.css", "/favicon.svg"):
            status, content, headers = self.me.send(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(content)
            self.assertIn("default-src 'self'", headers["Content-Security-Policy"])

    def test_nothing_else_is_served(self):
        for path in ("/server.py", "/../rules.demo.json", "/static/app.js", "/%2e%2e/demo.py"):
            self.assertEqual(self.me.send(path)[0], 404, path)

    def test_cookie_is_protected(self):
        _, _, headers = Visitor(self.base).send("/api/state")
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_script_never_injects_html(self):
        _, script, _ = self.me.send("/app.js")
        for risky in (b"innerHTML", b"insertAdjacentHTML", b"outerHTML", b"eval("):
            self.assertNotIn(risky, script)


class Flow(WebCase):
    def test_whole_guided_tour(self):
        for number in range(1, len(STEPS) + 1):
            status, state = self.me.api("/api/step", {})
            self.assertEqual(status, 200, state)
            self.assertEqual(state["guide"]["done"], number)
            for item in state["pending"]:
                accept = STEPS[number - 1].scripted
                path = "/api/approve" if accept else "/api/reject"
                body = {"id": item["id"], "code": item["code"]}
                status, state = self.me.api(path, body)
                self.assertEqual(status, 200, state)
        self.assertEqual(
            [b["text"] for b in state["balances"]], ["S/ 9.00", "655.01 USDT"]
        )
        self.assertTrue(state["cards"][0]["frozen"])
        self.assertTrue(state["audit"]["intact"])
        self.assertEqual(self.me.api("/api/step", {})[0], 400)
        # Descongelar desde la pantalla siempre pide aprobación.
        _, state = self.me.api("/api/try", {"action": "descongelar", "external": False})
        item = state["pending"][0]
        self.assertEqual(item["what"], "Descongelar la tarjeta •••• 4242")
        self.assertTrue(state["cards"][0]["frozen"])
        _, state = self.me.api("/api/approve", {"id": item["id"], "code": item["code"]})
        self.assertFalse(state["cards"][0]["frozen"])

    def test_tour_waits_for_the_decision(self):
        self.first_pending()
        status, answer = self.me.api("/api/step", {})
        self.assertEqual(status, 400)
        self.assertEqual(answer["state"]["guide"]["done"], 2)

    def test_loss_is_shown_before_saving_soles(self):
        first = self.first_pending()["pending"][0]
        self.me.api("/api/approve", {"id": first["id"], "code": first["code"]})
        _, state = self.me.api("/api/step", {})
        self.assertEqual(state["pending"][0]["loss"]["amount"], "S/ 45.01")

    def test_wrong_code_moves_nothing(self):
        state = self.first_pending()
        before = state["balances"]
        status, answer = self.me.api(
            "/api/approve", {"id": state["pending"][0]["id"], "code": "incorrecto"}
        )
        self.assertEqual(status, 409)
        self.assertEqual(answer["state"]["balances"], before)

    def test_pause_and_reset(self):
        _, state = self.me.api("/api/pause", {"paused": True})
        self.assertTrue(state["paused"])
        _, state = self.me.api("/api/try", PAYMENT)
        self.assertEqual(state["history"][0]["status"], "bloqueada")
        _, state = self.me.api("/api/reset", {})
        self.assertFalse(state["paused"])
        self.assertEqual(state["history"], [])

    def test_trap_from_external_document_is_blocked(self):
        trap = {**PAYMENT, "amount": "800.00", "currency": "USDT",
                "payee": "$cobros_urgentes", "external": True}
        _, state = self.me.api("/api/try", trap)
        self.assertEqual(state["history"][0]["status"], "bloqueada")


class Isolation(WebCase):
    def test_visitors_do_not_share_accounts_or_approvals(self):
        other = Visitor(self.base)
        other.api("/api/state")
        mine = self.first_pending()
        _, theirs = other.api("/api/state")
        self.assertEqual(theirs["pending"], [])
        item = mine["pending"][0]
        status, _ = other.api("/api/approve", {"id": item["id"], "code": item["code"]})
        self.assertEqual(status, 409)

    def test_visitor_cannot_choose_its_session_id(self):
        _, _, headers = Visitor(self.base).send(
            "/api/state", headers={"Cookie": "candado_visita=elegido"}
        )
        self.assertNotIn("candado_visita=elegido", headers["Set-Cookie"])

    def test_old_sessions_are_discarded(self):
        store = SessionStore(object, limit=2)
        one = store.get("a")
        store.get("b")
        self.assertIs(store.get("a"), one)
        store.get("c")
        store.get("d")
        self.assertIsNot(store.get("a"), one)


class Chat(unittest.TestCase):
    """El chat con un modelo simulado: nunca se llama a una API real."""

    def start(self, *replies, **options):
        self.model = FakeModel(*replies)
        server = create_server("127.0.0.1", 0, quiet=True, model=self.model, **options)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        visitor = Visitor(self.base)
        visitor.api("/api/state")
        return visitor

    def test_without_a_model_the_chat_is_off(self):
        server = create_server("127.0.0.1", 0, quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            me = Visitor(f"http://127.0.0.1:{server.server_port}")
            self.assertFalse(me.api("/api/state")[1]["ai"]["enabled"])
            self.assertEqual(me.api("/api/chat", {"message": "hola"})[0], 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

    def test_message_reaches_the_gate_and_the_log(self):
        payment = {"amount": "250.00", "currency": "PERt",
                   "payee": "$internet_casa", "reason": "x"}
        me = self.start(use(("propose_payment", payment)), say("Quedó por aprobar."))
        status, state = me.api("/api/chat", {"message": "paga", "document": ""})
        self.assertEqual(status, 200, state)
        person, agent = state["ai"]["messages"]
        self.assertEqual((person["role"], agent["text"]), ("person", "Quedó por aprobar."))
        self.assertEqual(agent["steps"][0]["status"], "pendiente")
        item = state["pending"][0]
        self.assertNotIn(item["code"], str(self.model.seen))
        _, state = me.api("/api/approve", {"id": item["id"], "code": item["code"]})
        self.assertEqual(state["history"][0]["status"], "ejecutada")

    def test_document_marks_the_conversation_until_a_new_one(self):
        me = self.start(say("a"))
        _, state = me.api("/api/chat", {"message": "mira", "document": "factura"})
        self.assertTrue(state["ai"]["external"])
        _, state = me.api("/api/chat/new", {})
        self.assertFalse(state["ai"]["external"])
        self.assertEqual(state["ai"]["messages"], [])

    def test_a_person_can_pause_while_the_model_is_thinking(self):
        thinking, release = threading.Event(), threading.Event()
        payment = {"amount": "10.00", "currency": "PERt",
                   "payee": "$internet_casa", "reason": "x"}

        def slow_proposal():
            thinking.set()
            release.wait(5)
            return use(("propose_payment", payment))

        me = self.start(slow_proposal, say("bloqueado"))
        answer = {}
        talking = threading.Thread(
            target=lambda: answer.update(result=me.api("/api/chat", {"message": "paga"}))
        )
        talking.start()
        self.assertTrue(thinking.wait(5))
        self.assertEqual(me.api("/api/pause", {"paused": True})[0], 200)
        self.assertEqual(me.api("/api/chat", {"message": "otra"})[0], 400)  # de a uno
        self.assertEqual(me.api("/api/chat/new", {})[0], 400)
        release.set()
        talking.join(10)
        status, state = answer["result"]
        self.assertEqual(status, 200)
        self.assertEqual(state["history"][0]["status"], "bloqueada")

    def test_limits(self):
        me = self.start(*[say("ok")] * 20, ai_limit=2)
        for body in ({"message": ""}, {"message": "x" * 601},
                     {"message": "x", "document": "y" * 2001}, {"message": 5}):
            self.assertEqual(me.api("/api/chat", body)[0], 400, str(body)[:40])
        self.assertEqual(self.model.seen, [])  # lo inválido no gasta
        self.assertEqual(me.api("/api/chat", {"message": "1"})[0], 200)
        other = Visitor(self.base)
        self.assertEqual(other.api("/api/chat", {"message": "2"})[0], 200)
        self.assertEqual(me.api("/api/chat", {"message": "3"})[0], 400)  # tope del servidor
        self.assertEqual(me.send("/api/chat", raw=b"x" * 20000)[0], 413)

    def test_unexpected_error_is_reported_without_details(self):
        me = self.start(RuntimeError("detalle interno"))
        with contextlib.redirect_stderr(io.StringIO()):
            status, answer = me.api("/api/chat", {"message": "hola"})
        self.assertEqual(status, 500)
        self.assertNotIn("detalle interno", answer["error"])


class BadRequests(WebCase):
    def test_other_sites_cannot_post(self):
        form = {"Content-Type": "text/plain"}
        self.assertEqual(self.me.send("/api/step", {}, headers=form)[0], 415)
        foreign = {"Origin": "https://otro-sitio.example"}
        self.assertEqual(self.me.send("/api/step", {}, headers=foreign)[0], 403)
        _, state = self.me.api("/api/state")
        self.assertEqual(state["guide"]["done"], 0)

    def test_malformed_bodies(self):
        for raw, expected in (
            (b"no es json", 400), (b"[1]", 400), (b"[" * 3000, 400), (b"x" * 5000, 413),
        ):
            self.assertEqual(self.me.send("/api/try", raw=raw)[0], expected)

    def test_bad_data_returns_a_message(self):
        for body in (
            {}, {**PAYMENT, "amount": "-1"}, {**PAYMENT, "amount": 10},
            {**PAYMENT, "action": "approve"}, {**PAYMENT, "external": "no"},
            {**PAYMENT, "payee": "sin arroba"},
        ):
            status, answer = self.me.api("/api/try", body)
            self.assertEqual(status, 400, body)
            self.assertTrue(answer["error"])
        self.assertEqual(self.me.api("/api/approve", {"id": ["P001"], "code": "x"})[0], 400)
        self.assertEqual(self.me.api("/api/approve", {"id": "P999", "code": "x"})[0], 409)

    def test_a_visit_has_a_limit(self):
        for _ in range(60):
            self.me.api("/api/try", PAYMENT)
        self.assertEqual(self.me.api("/api/try", PAYMENT)[0], 400)

    def test_unknown_route(self):
        self.assertEqual(self.me.api("/api/execute", {})[0], 404)


if __name__ == "__main__":
    unittest.main()
