"""Adaptador de Claude con el SDK oficial (`pip install -r requirements.txt`).

La credencial la toma el SDK del entorno; aquí nunca se escribe ni se imprime.
"""

import sys

import anthropic

from .loop import ModelError

MODEL = "claude-opus-5-5"
# Si un filtro de seguridad rechaza una petición, la API la reintenta en otro modelo.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeModel:
    def __init__(self, client: "anthropic.Anthropic | None" = None):
        self._client = client or anthropic.Anthropic(timeout=90.0, max_retries=1)

    def __call__(self, system: str, tools: list[dict], messages: list[dict]):
        try:
            return self._client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=system,
                tools=[{**tool, "strict": True} for tool in tools],
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": "medium"},
                cache_control={"type": "ephemeral"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            raise _failure("La credencial de la API no es válida.", exc) from exc
        except anthropic.PermissionDeniedError as exc:
            raise _failure("La credencial no tiene permiso para usar el modelo.", exc) from exc
        except anthropic.NotFoundError as exc:
            raise _failure("El modelo no está disponible para esta cuenta.", exc) from exc
        except anthropic.RateLimitError as exc:
            raise _failure("Hay demasiadas peticiones. Espera un momento.", exc) from exc
        except anthropic.APIStatusError as exc:
            raise _failure(f"La API respondió con un error ({exc.status_code}).", exc) from exc
        except anthropic.APIConnectionError as exc:
            raise _failure("No hay conexión con la API del modelo.", exc) from exc


def _failure(public: str, exc: Exception) -> ModelError:
    # El detalle queda en el registro del servidor; la persona ve un mensaje simple.
    print(f"[ia] {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return ModelError(public)
