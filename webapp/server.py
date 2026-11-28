"""Servidor de la demo, solo con la biblioteca estándar.

Es una demo: la "persona" es quien tiene la cookie de la visita. Un producto real
debe autenticarla antes de aceptar una aprobación. El agente entra por otra
puerta (`/mcp/<llave>`), donde aprobar no existe.
"""

import json
import os
import re
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from agente import load_model
from belo_sim import PriceBook
from candado import Rules

from . import mcp
from .keys import Keys
from .session import ACTIONS, CHAT, RESET, ROOT, Budget, DemoSession, respond

STATIC = Path(__file__).parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; object-src 'none'; "
        "frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
COOKIE = "candado_visita"
MCP_PATH = "/mcp/"
# Aplicaciones web que pueden llamar al MCP desde un navegador.
MCP_ORIGINS = ("https://claude.ai", "https://claude.com")
_HOST = re.compile(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?")
_LOCAL = ("localhost", "127.0.0.1", "[::1]")
MAX_BODY = 4096
MAX_LARGE_BODY = 16384
MAX_SESSIONS = 300
DEFAULT_AI_LIMIT = 200


class SessionStore:
    """Visitas en memoria; al pasar el tope se descarta la menos usada."""

    def __init__(self, factory, limit: int = MAX_SESSIONS):
        self._factory = factory
        self._limit = limit
        self._items: OrderedDict[str, DemoSession] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, visit: str) -> DemoSession:
        """La crea si no existe: quien llama ya comprobó que la llave es auténtica."""
        with self._lock:
            if visit not in self._items:
                self._items[visit] = self._factory()
            self._items.move_to_end(visit)
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
            return self._items[visit]

    def replace(self, visit: str) -> DemoSession:
        with self._lock:
            self._items[visit] = self._factory()
            return self._items[visit]


class Handler(BaseHTTPRequestHandler):
    server_version = "candado"
    sys_version = ""
    timeout = 10

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/state":
            cookie, visit = self._visit()
            session = self.server.sessions.get(visit)
            with session.lock:
                state = session.state()
            self._json(200, self._with_connection(state, visit), cookie)
        elif path in FILES:
            name, kind = FILES[path]
            self._send(200, (STATIC / name).read_bytes(), kind)
        elif path.startswith(MCP_PATH):
            self._send(405, b"", "text/plain", extra={"Allow": "POST"})
        else:
            self._json(404, {"error": "No existe."})

    def do_DELETE(self):
        if urlsplit(self.path).path.startswith(MCP_PATH):
            self._send(405, b"", "text/plain", extra={"Allow": "POST"})
        else:
            self._json(404, {"error": "No existe."})

    def do_POST(self):
        path = urlsplit(self.path).path
        agent = path.startswith(MCP_PATH)
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            return self._json(400, {"error": "Petición incompleta."})
        if length > (MAX_LARGE_BODY if agent or path == CHAT else MAX_BODY):
            self.rfile.read(min(length, 65536))
            return self._json(413, {"error": "Petición demasiado grande."})
        raw = self.rfile.read(length)
        if not agent and path not in ACTIONS and path not in (RESET, CHAT):
            return self._json(404, {"error": "No existe."})
        # Otro sitio web no puede enviar JSON aquí sin permiso del navegador.
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "Se espera JSON."})
        if not self._origin_allowed(agent):
            return self._json(403, {"error": "Origen no permitido."})
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            body = None
        if agent:
            return self._agent(path.removeprefix(MCP_PATH), body)
        if not isinstance(body, dict):
            return self._json(400, {"error": "JSON no válido."})

        cookie, visit = self._visit()
        sessions = self.server.sessions
        session = sessions.replace(visit) if path == RESET else sessions.get(visit)
        status, data = respond(session, path, body)
        if "state" in data:
            data["state"] = self._with_connection(data["state"], visit)
        else:
            data = self._with_connection(data, visit)
        self._json(status, data, cookie)

    def _agent(self, key: str, body: object) -> None:
        visit = self.server.keys.open_agent_key(key)
        if visit is None:
            return self._json(404, {"error": "Esa conexión no existe. Cópiala otra vez desde Candado."})
        if body is None:
            return self._json(400, {"error": "JSON no válido."})
        status, answer = mcp.handle(self.server.sessions.get(visit), body)
        if answer is None:
            return self._send(status, b"", "application/json")
        self._json(status, answer)

    def _origin_allowed(self, agent: bool) -> bool:
        origin = self.headers.get("Origin")
        if not origin or urlsplit(origin).netloc == self.headers.get("Host"):
            return True
        return agent and (origin in MCP_ORIGINS or urlsplit(origin).hostname in _LOCAL)

    def _with_connection(self, state: dict, visit: str) -> dict:
        host = self.headers.get("Host", "")
        if not _HOST.fullmatch(host):
            return state
        scheme = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"
        key = self.server.keys.agent_key(visit)
        return {**state, "mcp": {"url": f"{scheme}://{host}{MCP_PATH}{key}"}}

    def log_message(self, format, *args):
        if not self.server.quiet:
            # La llave del agente no debe quedar en los registros.
            hidden = [re.sub(r"/mcp/\S+", "/mcp/…", str(arg)) for arg in args]
            super().log_message(format, *hidden)

    def _visit(self) -> tuple[str, str]:
        """La cookie de la persona (nueva si hace falta) y el identificador de su visita."""
        cookie = None
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                cookie = value
        visit = self.server.keys.agent_of(cookie)
        if visit is None:  # la llave la elige siempre el servidor
            cookie = self.server.keys.new_visit()
            visit = self.server.keys.agent_of(cookie)
        return cookie, visit

    def _json(self, status: int, data: dict, cookie: str | None = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", cookie)

    def _send(
        self, status: int, body: bytes, kind: str, cookie: str | None = None, extra=None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in {**HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        if cookie:
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            self.send_header(
                "Set-Cookie",
                f"{COOKIE}={cookie}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800{secure}",
            )
        self.end_headers()
        self.wfile.write(body)


class DemoServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address,
        prices: PriceBook,
        rules: Rules,
        quiet: bool = False,
        model: Callable | None = None,
        ai_limit: int = DEFAULT_AI_LIMIT,
        secret: str | None = None,
    ):
        super().__init__(address, Handler)
        budget = Budget(ai_limit)
        self.keys = Keys(secret)
        self.sessions = SessionStore(lambda: DemoSession(prices, rules, model, budget))
        self.quiet = quiet


def create_server(
    host: str,
    port: int,
    prices: PriceBook | None = None,
    quiet: bool = False,
    model: Callable | None = None,
    ai_limit: int = DEFAULT_AI_LIMIT,
    secret: str | None = None,
) -> DemoServer:
    """Sin `model` no hay chat: las pruebas nunca llaman a una API real."""
    rules = Rules.load(ROOT / "rules.demo.json")
    prices = prices or PriceBook.from_snapshot()
    return DemoServer((host, port), prices, rules, quiet, model, ai_limit, secret)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    prices = PriceBook.live() if os.environ.get("LIVE_PRICES") == "1" else PriceBook.from_snapshot()
    model, status = load_model()
    limit = int(os.environ.get("CANDADO_IA_LIMITE", DEFAULT_AI_LIMIT))
    server = create_server(
        host, port, prices, model=model, ai_limit=limit,
        secret=os.environ.get("CANDADO_SECRETO"),
    )
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    print(f"IA del chat {status}", flush=True)
    print(f"Candado en http://{shown}:{port}  (Ctrl+C para salir)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
