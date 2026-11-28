"""El modelo de IA conversa y propone; el candado decide."""

import os
from typing import Callable, Mapping

from .loop import Conversation, ModelError, Reply, Step

__all__ = ["Conversation", "ModelError", "Reply", "Step", "load_model"]


def load_model(environ: Mapping[str, str] = os.environ) -> tuple[Callable | None, str]:
    """Devuelve (modelo, estado). Sin activación explícita no se gasta nada."""
    switch = environ.get("CANDADO_IA")
    has_credential = any(
        environ.get(name) for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
    )
    if switch == "0":
        return None, "apagada (CANDADO_IA=0)"
    if not has_credential and switch != "1":
        return None, "apagada: define ANTHROPIC_API_KEY (o CANDADO_IA=1 si usas `ant auth login`)"
    try:
        from .claude import MODEL, ClaudeModel
    except ImportError:
        return None, "apagada: falta el paquete `anthropic` (pip install -r requirements.txt)"
    try:
        return ClaudeModel(), f"activada con {MODEL}"
    except Exception as exc:  # p. ej. un perfil de credenciales mal configurado
        return None, f"apagada: no se pudo crear el cliente ({type(exc).__name__})"
