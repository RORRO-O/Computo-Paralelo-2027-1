"""Cliente de Claude (API de Anthropic) con salida estructurada, y un doble de pruebas.

- Una sola llamada por mensaje, sin historial de turnos del asistente: el historial va como texto dentro del mensaje
  del usuario y el estado vive en SQLite. Así el sistema controla qué contexto ve el modelo.
- El prompt del sistema (reglas + base de conocimiento) es estable: se marca con cache_control para abaratar.
- Salida estructurada: se pide JSON con el esquema del modelo Pydantic (output_config.format) y la respuesta se valida
  aquí, DESPUÉS de revisar stop_reason. Así un rechazo o una respuesta truncada se registran como lo que son.
- Respaldo del servidor (fallbacks="default", beta server-side-fallback-2026-07-01): si el modelo rechaza la solicitud
  por políticas (stop_reason == "refusal"), la API la reintenta en otro modelo dentro de la misma llamada. NO cubre
  errores 5xx, 529 (sobrecarga) ni timeouts. Se desactiva con ANTHROPIC_SERVER_FALLBACK=false.
- Tiempos acotados por ruta: el chat usa un timeout corto (ANTHROPIC_TIMEOUT_S) y no reintenta; el guionista usa
  streaming, un reintento y un plazo TOTAL (`deadline`, ANTHROPIC_SCRIPT_TIMEOUT_S): un vigilante con su propio
  temporizador corta el stream al vencer, aunque no llegue ningún evento (pausa del servidor o solo pings), y se
  lanza LLMDeadlineExceeded; una respuesta que ya llegó completa (message_stop) no se descarta. El timeout de
  lectura del cliente se conserva, acotado a lo que quede del plazo. El SDK nunca duerme por su cuenta
  (max_retries=0 en el cliente): los reintentos son de este módulo y no esperan más de MAX_RETRY_WAIT_S.
- Tras un 429, un 529/503, un error de capacidad dentro del stream (evento SSE "error" con overloaded_error o
  rate_limit_error, que llega con HTTP 200) o una falla de red o de tiempo, la API se deja de llamar durante
  ANTHROPIC_COOLDOWN_S (cortacircuitos): el agente responde con la base de conocimiento local en lugar de hacer
  esperar al prospecto. Un api_error dentro del stream se trata como un 5xx.
- El request_id se conserva también en streaming (lo da el stream, no el mensaje final) para los registros y errores.
- Cualquier falla (de la API, de red, de formato o inesperada) se convierte en LLMError; el agente responde entonces
  con la base de conocimiento local, nunca con texto sin verificar.
"""
from __future__ import annotations

import logging
import math
import socket
import threading
import time
from typing import Any, Callable, Literal, Optional, Protocol, TypeVar

import anthropic
from pydantic import BaseModel, Field, ValidationError

from app.config import Settings, normalize_effort

log = logging.getLogger(__name__)
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_RETRY_WAIT_S = 20.0  # nunca se espera más que esto entre intentos, diga lo que diga retry-after
MAX_COOLDOWN_S = 300.0
# Tipos de error de la API (error.type del cuerpo). Dentro de un stream llegan como evento SSE "error" con HTTP 200, así
# que el código de estado no basta para clasificarlos.
CAPACITY_ERROR_TYPES = frozenset({"overloaded_error", "rate_limit_error"})
SERVER_ERROR_TYPES = frozenset({"api_error", "timeout_error"})  # como un 5xx: reintentable, sin cortacircuitos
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


class LLMUnavailable(LLMError):
    """La API no se llamó porque el cortacircuitos está abierto tras un error de capacidad o de red."""


class LLMDeadlineExceeded(LLMError):
    """Se agotó el plazo total (`deadline`) de la llamada: el stream se cerró o ni siquiera se hizo la petición."""


class LLMClient(Protocol):
    name: str

    def structured(self, system: str, user: str, schema: type[T], effort: str | None = None,
                   max_tokens: int = 8000, *, timeout: float | None = None, max_retries: int = 0,
                   stream: bool = False, deadline: float | None = None) -> T: ...


def _retry_after_s(exc: BaseException) -> float | None:
    """Segundos que pide la API en retry-after-ms o retry-after (solo la forma numérica). Un valor negativo, NaN o
    infinito se ignora: no es una espera válida y time.sleep() lo rechazaría."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    for name, scale in (("retry-after-ms", 1000.0), ("retry-after", 1.0)):
        raw = headers.get(name)
        if not raw:
            continue
        try:
            value = float(raw) / scale
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            return value
    return None


def _error_type(exc: BaseException) -> str | None:
    """error.type del cuerpo del error (overloaded_error, api_error…), también para los errores que llegan dentro de
    un stream con HTTP 200. El SDK lo expone en APIStatusError.type; si no, se lee del cuerpo."""
    etype = getattr(exc, "type", None)
    if isinstance(etype, str) and etype:
        return etype
    body = getattr(exc, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    etype = err.get("type") if isinstance(err, dict) else None
    return etype if isinstance(etype, str) and etype else None


def _remaining(deadline: float | None) -> float | None:
    return None if deadline is None else deadline - time.monotonic()


def _abort_stream(stream: Any) -> None:
    """Corta, desde otro hilo, un stream que puede estar bloqueado esperando datos. shutdown() del socket despierta la
    lectura bloqueada (en Linux, close() no la despierta); sin socket (p. ej. un transporte simulado) se cierra la
    respuesta. Nunca lanza."""
    try:
        network_stream = stream.response.extensions.get("network_stream")
        sock = network_stream.get_extra_info("socket") if network_stream is not None else None
    except Exception:  # noqa: BLE001
        sock = None
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
            return
        except OSError:
            pass
    try:
        stream.close()
    except Exception:  # noqa: BLE001
        pass


class _StreamWatchdog:
    """Vigilante del plazo total de un stream, independiente de los eventos: un temporizador que corta el stream al
    vencer el plazo. Se cancela al terminar la lectura."""

    def __init__(self, stream: Any, deadline: float):
        self.fired = threading.Event()
        self._stream = stream
        self._timer = threading.Timer(max(0.0, deadline - time.monotonic()), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        self.fired.set()
        _abort_stream(self._stream)

    def cancel(self) -> None:
        self._timer.cancel()


def _validation_summary(exc: ValidationError) -> str:
    """Resumen de errores de Pydantic SIN el texto del modelo (input_value puede traer datos del cliente)."""
    try:
        errs = exc.errors(include_url=False, include_input=False, include_context=False)
    except TypeError:  # versiones de Pydantic sin include_input
        errs = [{"loc": e.get("loc"), "type": e.get("type")} for e in exc.errors()]
    parts = [f"{'.'.join(str(x) for x in e.get('loc', ()) or ('(raíz)',))}:{e.get('type')}" for e in errs[:5]]
    return f"{exc.error_count()} error(es): {', '.join(parts)}"


def _json_text(resp: Any) -> str:
    """Texto JSON de la respuesta. Con respaldo del servidor, solo cuenta lo que viene después del último bloque
    'fallback': lo anterior es la salida (posiblemente cortada) del modelo que rechazó."""
    blocks = list(getattr(resp, "content", None) or [])
    last_fallback = max((i for i, b in enumerate(blocks) if getattr(b, "type", None) == "fallback"), default=-1)
    texts = [getattr(b, "text", "") or "" for b in blocks[last_fallback + 1:] if getattr(b, "type", None) == "text"]
    return "".join(texts).strip()


class AnthropicLLM:
    """Claude vía el SDK oficial. El modo LLM se activa solo con ANTHROPIC_API_KEY (config.llm_enabled): un perfil
    de `ant auth login` no basta para que la app use el modelo; sin llave trabaja en modo KB local."""

    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None):
        self.settings = settings
        self.model = settings.anthropic_model
        self.name = f"anthropic:{self.model}"
        # max_retries=0: el SDK no reintenta ni duerme por su cuenta; los reintentos acotados son de structured().
        self.client = client or anthropic.Anthropic(
            api_key=settings.anthropic_api_key or None, timeout=settings.anthropic_timeout_s, max_retries=0)
        self._lock = threading.Lock()
        self._paused_until = 0.0
        self._sleep: Callable[[float], None] = time.sleep  # reemplazable en pruebas

    # ------------------------------------------------------------------------------------------ cortacircuitos
    def _trip(self, reason: str, retry_after: float | None) -> None:
        cooldown = float(getattr(self.settings, "anthropic_cooldown_s", 30.0) or 0.0)
        if cooldown <= 0:
            return
        wait = min(max(cooldown, retry_after or 0.0), MAX_COOLDOWN_S)
        with self._lock:
            self._paused_until = max(self._paused_until, time.monotonic() + wait)
        log.warning("API de Anthropic en pausa %.0f s (%s): se responde con la KB local", wait, reason)

    def paused_for(self) -> float:
        """Segundos que faltan para volver a llamar a la API (0 si está disponible)."""
        return max(0.0, self._paused_until - time.monotonic())

    # ------------------------------------------------------------------------------------------ llamada
    def structured(self, system: str, user: str, schema: type[T], effort: str | None = None,
                   max_tokens: int = 8000, *, timeout: float | None = None, max_retries: int = 0,
                   stream: bool = False, deadline: float | None = None) -> T:
        """`timeout` es el de cada operación HTTP (conexión, lectura entre datos). `deadline` es un instante de
        time.monotonic() que acota todo el proceso: los reintentos, la espera entre ellos y, en streaming, la lectura
        del stream (un vigilante la corta al vencer, lleguen o no eventos). Sin `deadline`, un stream puede durar más
        que `timeout` mientras sigan llegando datos."""
        if self.paused_for() > 0:
            raise LLMUnavailable(f"API en pausa {self.paused_for():.0f} s más tras un error de capacidad o de red")
        try:
            output_config = {
                "effort": normalize_effort(effort or self.settings.anthropic_effort, "low"),
                "format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)},
            }
            kwargs: dict[str, Any] = dict(
                model=self.model,
                max_tokens=max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config=output_config,
            )
            base_timeout = float(timeout or self.settings.anthropic_timeout_s)
        except Exception as exc:  # noqa: BLE001 - un esquema o una opción inválida no debe tumbar al agente
            raise LLMError(f"no se pudo preparar la solicitud ({type(exc).__name__})") from exc

        attempts = max(0, max_retries) + 1
        for attempt in range(attempts):
            remaining = _remaining(deadline)
            if remaining is not None and remaining <= 0:
                raise LLMDeadlineExceeded("plazo total agotado antes de llamar a la API")
            try:
                # El timeout de lectura se conserva, pero nunca más largo que lo que queda del plazo total.
                client = self.client.with_options(
                    timeout=base_timeout if remaining is None else min(base_timeout, remaining), max_retries=0)
            except Exception as exc:  # noqa: BLE001
                raise LLMError(f"no se pudo preparar la solicitud ({type(exc).__name__})") from exc
            try:
                resp, request_id = self._call(client, kwargs, stream, deadline)
                return self._parse(resp, schema, request_id)
            except LLMError:
                raise
            except (anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
                if (deadline is not None and isinstance(exc, anthropic.APITimeoutError)
                        and time.monotonic() >= deadline):
                    # El timeout de lectura se acortó al plazo total: es el plazo, no una falla de capacidad.
                    raise LLMDeadlineExceeded("plazo total agotado mientras se esperaba a la API") from exc
                status = getattr(exc, "status_code", None)
                etype = _error_type(exc)
                retry_after = _retry_after_s(exc)
                capacity = (isinstance(exc, (anthropic.RateLimitError, anthropic.APIConnectionError))
                            or status in (503, 529) or etype in CAPACITY_ERROR_TYPES)
                retryable = (capacity or (status is not None and status >= 500) or status in (408, 409)
                             or etype in SERVER_ERROR_TYPES)
                wait = retry_after if retry_after is not None else min(2.0 ** attempt, MAX_RETRY_WAIT_S)
                wait = max(0.0, wait)
                fits = deadline is None or time.monotonic() + wait < deadline
                if retryable and attempt + 1 < attempts and wait <= MAX_RETRY_WAIT_S and fits:
                    log.info("Reintento %d/%d en %.1f s tras %s%s", attempt + 1, attempts - 1, wait,
                             type(exc).__name__, f" ({etype})" if etype else "")
                    self._sleep(wait)
                    continue
                if capacity:
                    if status is None:
                        reason = type(exc).__name__
                    elif status < 400:
                        reason = f"{etype} dentro del stream"
                    else:
                        reason = f"HTTP {status}"
                    self._trip(reason, retry_after)
                raise self._as_llm_error(exc) from exc
            except anthropic.AnthropicError as exc:
                raise LLMError(f"error del cliente de Anthropic ({type(exc).__name__})") from exc
            except Exception as exc:  # noqa: BLE001 - p. ej. 200 con HTML de un proxy: JSONDecodeError, TypeError…
                raise LLMError(f"respuesta inesperada de la API ({type(exc).__name__})") from exc
        raise LLMError("sin respuesta de la API")  # no se alcanza: el bucle siempre regresa o lanza

    def _call(self, client: anthropic.Anthropic, kwargs: dict[str, Any], stream: bool,
              deadline: float | None = None) -> tuple[Any, str | None]:
        """Una petición. Devuelve (mensaje, request_id). En streaming el request_id sale del stream (el mensaje final
        que arma el SDK no lo trae) y el stream se consume aquí, evento por evento, con un vigilante del plazo total."""
        fallback = self.settings.anthropic_server_fallback
        api = client.beta.messages if fallback else client.messages
        extra: dict[str, Any] = dict(betas=[FALLBACK_BETA], fallbacks="default") if fallback else {}
        if not stream:
            resp = api.create(**kwargs, **extra)
            return resp, getattr(resp, "_request_id", None)
        with api.stream(**kwargs, **extra) as s:
            # El vigilante corta el stream al vencer el plazo aunque no llegue ningún evento (pausa del servidor o solo
            # pings, que el SDK descarta antes de entregarlos); entre eventos se revisa además el reloj.
            watchdog = _StreamWatchdog(s, deadline) if deadline is not None else None
            final = None
            try:
                for event in s:
                    if getattr(event, "type", None) == "message_stop":
                        # Respuesta completa: se usa aunque el plazo venza en este instante (no se tira lo que llegó).
                        final = s.current_message_snapshot
                        break
                    if deadline is not None and time.monotonic() >= deadline:
                        s.close()
                        raise LLMDeadlineExceeded(f"plazo total agotado: se cerró el stream "
                                                  f"(request_id={s.request_id})")
            except LLMDeadlineExceeded:
                raise
            except Exception as exc:
                # La lectura falló porque el vigilante cortó el stream, o por el timeout de lectura, que está acotado
                # al plazo: en los dos casos es el plazo total, no una falla de la API (no abre el cortacircuitos).
                if watchdog is not None and (watchdog.fired.is_set()
                                             or (deadline is not None and time.monotonic() >= deadline)):
                    raise LLMDeadlineExceeded(f"plazo total agotado: se cerró el stream "
                                              f"(request_id={s.request_id})") from exc
                raise
            finally:
                if watchdog is not None:
                    watchdog.cancel()
            if final is not None:
                return final, s.request_id
            if watchdog is not None and watchdog.fired.is_set():
                raise LLMDeadlineExceeded(f"plazo total agotado: se cerró el stream (request_id={s.request_id})")
            return s.get_final_message(), s.request_id

    def _parse(self, resp: Any, schema: type[T], request_id: str | None = None) -> T:
        request_id = request_id or getattr(resp, "_request_id", None)
        stop = getattr(resp, "stop_reason", None)
        if stop == "refusal":
            category = getattr(getattr(resp, "stop_details", None), "category", None)
            raise LLMError(f"el modelo rechazó la solicitud (categoría={category}, request_id={request_id})")
        if stop in ("max_tokens", "model_context_window_exceeded"):
            raise LLMError(f"respuesta truncada ({stop}, request_id={request_id}); sube max_tokens o acorta el "
                           "contexto")
        text = _json_text(resp)
        if not text:
            raise LLMError(f"la respuesta no trajo texto JSON (stop_reason={stop}, request_id={request_id})")
        try:
            parsed = schema.model_validate_json(text)
        except ValidationError as exc:
            raise LLMError(f"salida estructurada inválida ({_validation_summary(exc)}, request_id={request_id})") \
                from None
        usage = getattr(resp, "usage", None)
        if usage is not None:
            log.debug("LLM %s in=%s out=%s cache_read=%s request_id=%s", self.model,
                      getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None),
                      getattr(usage, "cache_read_input_tokens", None), request_id)
        return parsed

    @staticmethod
    def _as_llm_error(exc: Exception) -> LLMError:
        request_id = getattr(exc, "request_id", None)
        suffix = f", request_id={request_id}" if request_id else ""
        etype = _error_type(exc)
        kind = f", {etype}" if etype else ""
        if isinstance(exc, anthropic.AuthenticationError):
            return LLMError(f"credencial de Anthropic inválida (401{kind}{suffix})")
        if isinstance(exc, anthropic.RateLimitError):
            return LLMError(f"límite de uso de la API alcanzado (429{kind}{suffix})")
        if isinstance(exc, anthropic.BadRequestError):
            return LLMError(f"solicitud rechazada por la API (400{kind}{suffix}): {exc.message}")
        if isinstance(exc, anthropic.APIStatusError):
            if exc.status_code < 400:  # evento SSE "error" dentro de un stream que empezó con HTTP 200
                return LLMError(f"error de la API dentro del stream ({etype or 'tipo desconocido'}{suffix})")
            return LLMError(f"error de la API ({exc.status_code}{kind}{suffix})")
        if isinstance(exc, anthropic.APITimeoutError):
            return LLMError("la API no respondió a tiempo")
        return LLMError(f"sin conexión con la API ({type(exc).__name__})")


class FakeLLM:
    """Doble de pruebas: devuelve lo que diga `responder(system, user, schema)` y registra las llamadas."""

    def __init__(self, responder: Callable[[str, str, type[BaseModel]], BaseModel | Exception]):
        self.name = "fake"
        self.responder = responder
        self.calls: list[dict[str, Any]] = []

    def structured(self, system: str, user: str, schema: type[T], effort: str | None = None,
                   max_tokens: int = 8000, *, timeout: float | None = None, max_retries: int = 0,
                   stream: bool = False, deadline: float | None = None) -> T:
        self.calls.append({"system": system, "user": user, "schema": schema.__name__, "timeout": timeout,
                           "max_retries": max_retries, "stream": stream, "deadline": deadline})
        out = self.responder(system, user, schema)
        if isinstance(out, Exception):
            raise out
        return out  # type: ignore[return-value]


def build_llm(settings: Settings) -> LLMClient | None:
    """Cliente real si hay ANTHROPIC_API_KEY; None activa el modo local (solo base de conocimiento)."""
    if not settings.llm_enabled:
        return None
    return AnthropicLLM(settings)
