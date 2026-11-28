"""Bitácora de solo agregar: cada entrada va encadenada a la anterior por su hash.

Detecta ediciones y borrados intermedios. No detecta que alguien recorte el
final o reescriba toda la cadena, salvo que guardes `head` en otro lugar.
"""

import json
from datetime import datetime

from .models import digest

GENESIS = "0" * 64


class AuditLog:
    def __init__(self):
        self._entries: list[dict] = []

    @property
    def head(self) -> str:
        return self._entries[-1]["hash"] if self._entries else GENESIS

    def append(self, at: datetime, event: str, data: dict) -> None:
        entry = {
            "seq": len(self._entries) + 1,
            "at": at.isoformat(),
            "event": event,
            "data": json.loads(json.dumps(data, default=str, ensure_ascii=False)),
            "prev": self.head,
        }
        entry["hash"] = digest(entry)
        self._entries.append(entry)

    def entries(self) -> list[dict]:
        """Copia: modificarla no altera la bitácora."""
        return json.loads(json.dumps(self._entries))

    @staticmethod
    def verify(entries: list[dict]) -> bool:
        previous = GENESIS
        for position, entry in enumerate(entries, start=1):
            body = {k: v for k, v in entry.items() if k != "hash"}
            if (
                body.get("seq") != position
                or body.get("prev") != previous
                or digest(body) != entry.get("hash")
            ):
                return False
            previous = entry["hash"]
        return True
