"""La demo sin servidor: la misma lógica corre en el navegador con Pyodide.

Cada pestaña es una visita y al recargar empieza de cero. No hay chat con IA,
porque la clave de la API no puede estar en el navegador.
"""

import json

from belo_sim import PriceBook
from candado import Rules

from .session import ACTIONS, CHAT, RESET, ROOT, DemoSession, respond


class BrowserDemo:
    def __init__(self):
        self._prices = PriceBook.from_snapshot()
        self._rules = Rules.load(ROOT / "rules.demo.json")
        self._session = DemoSession(self._prices, self._rules)

    def send(self, path: str, body: str = "") -> str:
        """Hace de servidor. Sin `body` es una lectura. Devuelve JSON con `status` y `data`."""
        status, data = self._answer(path, body)
        return json.dumps({"status": status, "data": data}, ensure_ascii=False)

    def _answer(self, path: str, body: str) -> tuple[int, dict]:
        if not body:
            if path != "/api/state":
                return 404, {"error": "No existe."}
            return 200, self._session.state()
        if path not in ACTIONS and path not in (RESET, CHAT):
            return 404, {"error": "No existe."}
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            return 400, {"error": "JSON no válido."}
        if path == RESET:
            self._session = DemoSession(self._prices, self._rules)
        return respond(self._session, path, data)
