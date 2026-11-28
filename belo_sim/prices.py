"""Precios de referencia de Belo: foto guardada o API pública en vivo."""

import json
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

URL = "https://api.belo.app/public/price"
SNAPSHOT = Path(__file__).parent / "data" / "price_snapshot.json"


class PriceBook:
    def __init__(self, pairs: dict[str, tuple[Decimal, Decimal]], source: str):
        self._pairs = dict(pairs)
        self.source = source

    @staticmethod
    def _parse(rows: list[dict]) -> dict[str, tuple[Decimal, Decimal]]:
        pairs = {}
        for row in rows:
            try:
                code = row["pairCode"]
                bid, ask = Decimal(row["bid"]), Decimal(row["ask"])
            except (KeyError, TypeError, InvalidOperation):
                continue
            if bid.is_finite() and ask.is_finite() and 0 < bid <= ask:
                pairs[code] = (bid, ask)
        if not pairs:
            raise ValueError("La respuesta de precios no trae ningún par válido")
        return pairs

    @classmethod
    def from_snapshot(cls, path: Path = SNAPSHOT) -> "PriceBook":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(cls._parse(data["pairs"]), f"foto del {data['fetched_at']}")

    @classmethod
    def live(cls, timeout: float = 10) -> "PriceBook":
        """Si la API falla usa la foto guardada y lo dice en `source`."""
        request = urllib.request.Request(URL, headers={"User-Agent": "candado-demo/0.1"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                rows = json.loads(response.read().decode("utf-8"))
            return cls(cls._parse(rows), "API pública de Belo en vivo")
        except Exception as exc:  # cualquier fallo cae a la foto, nunca en silencio
            fallback = cls.from_snapshot()
            fallback.source += f" (la API en vivo falló: {type(exc).__name__})"
            return fallback

    def rate(self, source: str, target: str) -> Decimal | None:
        if source == target:
            return Decimal(1)
        if f"{source}/{target}" in self._pairs:
            return self._pairs[f"{source}/{target}"][0]
        if f"{target}/{source}" in self._pairs:
            return Decimal(1) / self._pairs[f"{target}/{source}"][1]
        return None

    def reference_rate(self, source: str, target: str) -> Decimal | None:
        if source == target:
            return Decimal(1)
        if f"{source}/{target}" in self._pairs:
            bid, ask = self._pairs[f"{source}/{target}"]
            return (bid + ask) / 2
        if f"{target}/{source}" in self._pairs:
            bid, ask = self._pairs[f"{target}/{source}"]
            return Decimal(2) / (bid + ask)
        return None

    def with_pair(self, code: str, bid: str, ask: str) -> "PriceBook":
        """Copia con un precio cambiado, para simular movimientos del mercado."""
        pairs = dict(self._pairs)
        pairs[code] = (Decimal(bid), Decimal(ask))
        return PriceBook(pairs, f"{self.source} (modificado)")
