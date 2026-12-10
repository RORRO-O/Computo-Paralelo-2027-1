"""Cliente de Claude (API de Anthropic) con salida estructurada, y un doble de pruebas.

- Una sola llamada por mensaje, sin historial de turnos del asistente: el historial va como texto dentro del mensaje
  del usuario y el estado vive en SQLite. Así el sistema controla qué contexto ve el modelo.
- El prompt del sistema (reglas + base de conocimiento) es estable: se marca con cache_control para abaratar.
- Salida estructurada con Pydantic (client.messages.parse): el agente recibe campos validados, no texto libre.
- Respaldo del servidor (fallbacks="default", beta server-side-fallback-2026-07-01): si el modelo rechaza la solicitud
  por una categoría con respaldo, la API la reintenta en otro modelo dentro de la misma llamada. Se desactiva con
  ANTHROPIC_SERVER_FALLBACK=false.
- Un rechazo (stop_reason == "refusal") o cualquier error se convierte en LLMError; el agente responde entonces
  con la base de conocimiento local, nunca con texto sin verificar.
"""
from __future__ import annotations

import logging
from typing import Callable, Literal, Optional, Protocol, TypeVar

import anthropic
from pydantic import BaseModel, Field, ValidationError

from app.config import Settings

log = logging.getLogger(__name__)
FALLBACK_BETA = "server-side-fallback-2026-07-01"
T = TypeVar("T", bound=BaseModel)

Intent = Literal["saludo", "pregunta_servicio", "pregunta_precio", "pregunta_tiempo", "pregunta_garantia",
                 "pregunta_ubicacion", "pregunta_envio", "cotizar", "enviar_equipos", "dar_datos", "hablar_con_humano",
                 "cancelar", "fuera_de_alcance", "otro"]


class LeadData(BaseModel):
    equipment_type: Optional[Literal["OLT", "ONT", "STB"]] = Field(
        description="Tipo de equipo si el cliente lo dijo o es inequívoco (módem de fibra = ONT, decodificador = STB, "
                    "tarjeta PON o tarjeta de control = OLT); si no, null")
    brand_model: Optional[str] = Field(description="Marca y modelo tal como los escribió el cliente; si no, null")
    quantity: Optional[int] = Field(description="Número de unidades que dijo el cliente; si no, null")
    symptoms: Optional[str] = Field(description="Falla o síntomas con las palabras del cliente; si no, null")
    location: Optional[str] = Field(description="Ciudad y/o estado que dijo el cliente; si no, null")


class AgentTurn(BaseModel):
    reply: str = Field(description="Respuesta breve al mensaje del cliente, solo con datos de HECHOS. No pidas los "
                                   "datos de cotización: el sistema los pide.")
    intent: Intent
    wants_quote: bool = Field(description="true si el cliente quiere cotizar, enviar o llevar equipos, o pregunta precio")
    wants_human: bool = Field(description="true si pide hablar con una persona o asesor")
    extracted: LeadData
    kb_facts_used: list[str] = Field(description="Rutas de HECHOS en que se basa la respuesta, p. ej. warranty.offered")


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    name: str

    def structured(self, system: str, user: str, schema: type[T], effort: str | None = None,
                   max_tokens: int = 8000) -> T: ...


class AnthropicLLM:
    """Claude vía el SDK oficial. Requiere ANTHROPIC_API_KEY (o credenciales de `ant auth login`)."""

    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None):
        self.settings = settings
        self.model = settings.anthropic_model
        self.name = f"anthropic:{self.model}"
        self.client = client or anthropic.Anthropic(
            api_key=settings.anthropic_api_key or None, timeout=settings.anthropic_timeout_s, max_retries=2)

    def structured(self, system: str, user: str, schema: type[T], effort: str | None = None,
                   max_tokens: int = 8000) -> T:
        kwargs = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": effort or self.settings.anthropic_effort},
        )
        try:
            if self.settings.anthropic_server_fallback:
                resp = self.client.beta.messages.parse(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
            else:
                resp = self.client.messages.parse(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise LLMError(f"credencial de Anthropic inválida: {exc.message}") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("límite de uso de la API alcanzado (429) después de reintentos") from exc
        except anthropic.BadRequestError as exc:
            raise LLMError(f"solicitud rechazada por la API (400): {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"error de la API ({exc.status_code}): {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"sin conexión con la API: {exc}") from exc
        except ValidationError as exc:
            raise LLMError(f"salida estructurada inválida: {exc}") from exc

        request_id = getattr(resp, "_request_id", None)
        if resp.stop_reason == "refusal":
            category = getattr(getattr(resp, "stop_details", None), "category", None)
            raise LLMError(f"el modelo rechazó la solicitud (categoría={category}, request_id={request_id})")
        if resp.stop_reason == "max_tokens":
            raise LLMError(f"respuesta truncada por max_tokens (request_id={request_id})")
        parsed = getattr(resp, "parsed_output", None)
        if parsed is None:
            raise LLMError(f"la respuesta no trajo salida estructurada (request_id={request_id})")
        usage = getattr(resp, "usage", None)
        if usage is not None:
            log.debug("LLM %s in=%s out=%s cache_read=%s", self.model, usage.input_tokens, usage.output_tokens,
                      getattr(usage, "cache_read_input_tokens", None))
        return parsed


class FakeLLM:
    """Doble de pruebas: devuelve lo que diga `responder(system, user, schema)` y registra las llamadas."""

    def __init__(self, responder: Callable[[str, str, type[BaseModel]], BaseModel | Exception]):
        self.name = "fake"
        self.responder = responder
        self.calls: list[dict[str, str]] = []

    def structured(self, system: str, user: str, schema: type[T], effort: str | None = None,
                   max_tokens: int = 8000) -> T:
        self.calls.append({"system": system, "user": user, "schema": schema.__name__})
        out = self.responder(system, user, schema)
        if isinstance(out, Exception):
            raise out
        return out  # type: ignore[return-value]


def build_llm(settings: Settings) -> LLMClient | None:
    """Cliente real si hay ANTHROPIC_API_KEY; None activa el modo local (solo base de conocimiento)."""
    if not settings.llm_enabled:
        return None
    return AnthropicLLM(settings)
