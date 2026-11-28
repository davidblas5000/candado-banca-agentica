"""La versión sin servidor: el puente del navegador y el sitio que se publica."""

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from build_site import PYODIDE, ROOT, build
from scenario import STEPS
from webapp.browser import BrowserDemo


def ask(demo, path, body=None, raw=None):
    text = raw if raw is not None else ("" if body is None else json.dumps(body))
    answer = json.loads(demo.send(path, text))
    return answer["status"], answer["data"]


class Bridge(unittest.TestCase):
    def setUp(self):
        self.demo = BrowserDemo()

    def test_whole_guided_tour(self):
        for number in range(1, len(STEPS) + 1):
            status, state = ask(self.demo, "/api/step", {})
            self.assertEqual(status, 200, state)
            for item in state["pending"]:
                path = "/api/approve" if STEPS[number - 1].scripted else "/api/reject"
                status, state = ask(self.demo, path, {"id": item["id"], "code": item["code"]})
                self.assertEqual(status, 200, state)
        self.assertEqual([b["text"] for b in state["balances"]], ["S/ 9.00", "655.01 USDT"])
        self.assertTrue(state["audit"]["intact"])
        self.assertFalse(state["ai"]["enabled"])

    def test_reading_and_reset(self):
        status, state = ask(self.demo, "/api/state")
        self.assertEqual((status, state["guide"]["done"]), (200, 0))
        ask(self.demo, "/api/step", {})
        self.assertEqual(ask(self.demo, "/api/state")[1]["guide"]["done"], 1)
        status, state = ask(self.demo, "/api/reset", {})
        self.assertEqual((status, state["guide"]["done"], state["message"]),
                         (200, 0, "Demo reiniciada."))

    def test_same_errors_as_the_server(self):
        ask(self.demo, "/api/step", {})  # el primer paso ahorra solo
        _, state = ask(self.demo, "/api/step", {})
        item = state["pending"][0]
        status, data = ask(self.demo, "/api/approve", {"id": item["id"], "code": "incorrecto"})
        self.assertEqual(status, 409)
        self.assertEqual(len(data["state"]["pending"]), 1)
        self.assertEqual(ask(self.demo, "/api/try", {})[0], 400)
        status, data = ask(self.demo, "/api/chat", {"message": "Hola"})
        self.assertEqual((status, data["error"]), (400, "La IA no está activada en esta demo."))
        self.assertNotIn("mcp", data["state"])  # sin servidor no hay conexión para agentes
        self.assertEqual(ask(self.demo, "/api/nada", {})[0], 404)
        self.assertEqual(ask(self.demo, "/api/step")[0], 404)
        for raw in ("no es json", "[1]"):
            self.assertEqual(ask(self.demo, "/api/step", raw=raw)[0], 400, raw)


class Site(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.out = build(Path(cls.folder.name) / "public")

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_only_the_expected_files(self):
        self.assertEqual(
            sorted(path.name for path in self.out.iterdir()),
            ["app.js", "app.zip", "browser.js", "favicon.svg", "index.html", "styles.css"],
        )
        with zipfile.ZipFile(self.out / "app.zip") as bundle:
            names = bundle.namelist()
        for name in names:
            self.assertFalse(name.startswith(("tests/", ".")), name)
        for left_out in ("webapp/server.py", "webapp/mcp.py", "webapp/keys.py", "agente/claude.py"):
            self.assertNotIn(left_out, names)

    def test_page_loads_the_engine_before_the_screen(self):
        html = (self.out / "index.html").read_text(encoding="utf-8")
        order = [html.index(part) for part in (PYODIDE, "/browser.js", "/app.js")]
        self.assertEqual(order, sorted(order))
        self.assertIn('integrity="sha384-', html)
        self.assertEqual(html.count("<script"), html.count("<script src="))

    def test_bridge_never_injects_html(self):
        script = (self.out / "browser.js").read_text(encoding="utf-8")
        for risky in ("innerHTML", "insertAdjacentHTML", "outerHTML", "eval("):
            self.assertNotIn(risky, script)

    def test_bundle_works_on_its_own(self):
        """Como en el navegador: solo lo que va en el zip y la biblioteca estándar."""
        app = Path(self.folder.name) / "app"
        with zipfile.ZipFile(self.out / "app.zip") as bundle:
            bundle.extractall(app)
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "from webapp.browser import BrowserDemo;"
            "print(BrowserDemo().send('/api/step', '{}'))"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-S", "-X", "utf8", "-c", code, str(app)],
            capture_output=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["status"], 200)

    def test_vercel_settings(self):
        settings = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["outputDirectory"], "public")
        headers = {h["key"]: h["value"] for h in settings["headers"][0]["headers"]}
        policy = headers["Content-Security-Policy"]
        for part in ("default-src 'self'", "'wasm-unsafe-eval'", "frame-ancestors 'none'"):
            self.assertIn(part, policy)
        for weak in ("'unsafe-inline'", "'unsafe-eval'", "*"):
            self.assertNotIn(weak, policy)


if __name__ == "__main__":
    unittest.main()
