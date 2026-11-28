"""Servidor de la demo, solo con la biblioteca estándar.

Es una demo: la "persona" es quien tiene la cookie de la visita. Un producto real
debe autenticarla antes de aceptar una aprobación.
"""

import json
import os
import secrets
import threading
import traceback
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from agente import load_model
from belo_sim import PriceBook
from candado import ApprovalError, Rules

from .session import ROOT, Budget, DemoError, DemoSession

STATIC = Path(__file__).parent / "static"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
ACTIONS = {
    "/api/step": DemoSession.run_step,
    "/api/approve": DemoSession.approve,
    "/api/reject": DemoSession.reject,
    "/api/pause": DemoSession.pause,
    "/api/try": DemoSession.try_proposal,
    "/api/chat/new": DemoSession.new_chat,
}
RESET = "/api/reset"
CHAT = "/api/chat"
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
MAX_BODY = 4096
MAX_CHAT_BODY = 16384
MAX_SESSIONS = 300
DEFAULT_AI_LIMIT = 200


class SessionStore:
    """Visitas en memoria; al pasar el tope se descarta la menos usada."""

    def __init__(self, factory, limit: int = MAX_SESSIONS):
        self._factory = factory
        self._limit = limit
        self._items: OrderedDict[str, DemoSession] = OrderedDict()
        self._lock = threading.Lock()

    def get_or_create(self, sid: str | None) -> tuple[str, DemoSession]:
        with self._lock:
            if sid in self._items:
                self._items.move_to_end(sid)
                return sid, self._items[sid]
            # El identificador lo elige siempre el servidor.
            sid = secrets.token_urlsafe(24)
            self._items[sid] = self._factory()
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
            return sid, self._items[sid]

    def replace(self, sid: str) -> DemoSession:
        with self._lock:
            self._items[sid] = self._factory()
            return self._items[sid]


class Handler(BaseHTTPRequestHandler):
    server_version = "candado"
    sys_version = ""
    timeout = 10

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/state":
            sid, session = self._visit()
            with session.lock:
                state = session.state()
            self._json(200, state, sid)
        elif path in FILES:
            name, kind = FILES[path]
            self._send(200, (STATIC / name).read_bytes(), kind)
        else:
            self._json(404, {"error": "No existe."})

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            return self._json(400, {"error": "Petición incompleta."})
        if length > (MAX_CHAT_BODY if path == CHAT else MAX_BODY):
            self.rfile.read(min(length, 65536))
            return self._json(413, {"error": "Petición demasiado grande."})
        raw = self.rfile.read(length)
        if path not in ACTIONS and path not in (RESET, CHAT):
            return self._json(404, {"error": "No existe."})
        # Otro sitio web no puede enviar JSON aquí sin permiso del navegador.
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "Se espera JSON."})
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):
            return self._json(403, {"error": "Origen no permitido."})
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            return self._json(400, {"error": "JSON no válido."})

        sid, session = self._visit()
        if path == RESET:
            session = self.server.sessions.replace(sid)
        status, message, error = 200, "Demo reiniciada.", None
        try:
            if path == CHAT:
                message = session.chat(body)  # sin el candado de sesión: el modelo tarda
            elif path != RESET:
                with session.lock:
                    message = ACTIONS[path](session, body)
        except ApprovalError as exc:
            status, error = 409, str(exc)
        except DemoError as exc:
            status, error = 400, str(exc)
        except Exception:
            traceback.print_exc()
            status, error = 500, "Algo falló en el servidor."
        with session.lock:
            state = session.state()
        if error:
            self._json(status, {"error": error, "state": state}, sid)
        else:
            self._json(200, {**state, "message": message}, sid)

    def log_message(self, format, *args):
        if not self.server.quiet:
            super().log_message(format, *args)

    def _visit(self) -> tuple[str, DemoSession]:
        sid = None
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                sid = value
        return self.server.sessions.get_or_create(sid)

    def _json(self, status: int, data: dict, sid: str | None = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", sid)

    def _send(self, status: int, body: bytes, kind: str, sid: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in HEADERS.items():
            self.send_header(name, value)
        if sid:
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            self.send_header(
                "Set-Cookie", f"{COOKIE}={sid}; HttpOnly; SameSite=Strict; Path=/{secure}"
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
    ):
        super().__init__(address, Handler)
        budget = Budget(ai_limit)
        self.sessions = SessionStore(lambda: DemoSession(prices, rules, model, budget))
        self.quiet = quiet


def create_server(
    host: str,
    port: int,
    prices: PriceBook | None = None,
    quiet: bool = False,
    model: Callable | None = None,
    ai_limit: int = DEFAULT_AI_LIMIT,
) -> DemoServer:
    """Sin `model` no hay chat: las pruebas nunca llaman a una API real."""
    rules = Rules.load(ROOT / "rules.demo.json")
    prices = prices or PriceBook.from_snapshot()
    return DemoServer((host, port), prices, rules, quiet, model, ai_limit)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    prices = PriceBook.live() if os.environ.get("LIVE_PRICES") == "1" else PriceBook.from_snapshot()
    model, status = load_model()
    limit = int(os.environ.get("CANDADO_IA_LIMITE", DEFAULT_AI_LIMIT))
    server = create_server(host, port, prices, model=model, ai_limit=limit)
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    print(f"IA {status}", flush=True)
    print(f"Candado en http://{shown}:{port}  (Ctrl+C para salir)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
