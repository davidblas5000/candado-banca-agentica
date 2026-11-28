"""Las dos llaves de una visita: la de la persona y la del agente.

La persona tiene una cookie; su agente, una dirección MCP. De la cookie se puede
calcular la llave del agente, pero no al revés: quien conecta el agente no puede
aprobar. Ambas van firmadas, así que sobreviven a un reinicio si el secreto no
cambia (variable `CANDADO_SECRETO`).
"""

import hashlib
import hmac
import secrets


class Keys:
    def __init__(self, secret: str | None = None):
        self._secret = secret.encode("utf-8") if secret else secrets.token_bytes(32)

    def _sign(self, purpose: str, value: str) -> str:
        message = f"{purpose}:{value}".encode("utf-8")
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()[:32]

    def _open(self, purpose: str, key: str | None) -> str | None:
        value, _, signature = (key or "").partition(".")
        if not value or not signature.isascii() or not value.isascii():
            return None
        return value if hmac.compare_digest(signature, self._sign(purpose, value)) else None

    def new_visit(self) -> str:
        """La cookie de una persona nueva."""
        visit = secrets.token_urlsafe(18)
        return f"{visit}.{self._sign('persona', visit)}"

    def agent_of(self, cookie: str | None) -> str | None:
        """Identificador de la visita, solo si la cookie es auténtica."""
        visit = self._open("persona", cookie)
        return None if visit is None else self._sign("visita", visit)[:24]

    def agent_key(self, agent_id: str) -> str:
        """Va en la dirección que se pega en el agente."""
        return f"{agent_id}.{self._sign('agente', agent_id)}"

    def open_agent_key(self, key: str) -> str | None:
        return self._open("agente", key)
