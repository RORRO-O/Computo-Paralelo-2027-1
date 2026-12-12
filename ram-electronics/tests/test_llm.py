"""Cliente de Anthropic con el SDK real sobre un transporte HTTP simulado (httpx2.MockTransport, el que usa el SDK).

Cubre las fallas que no deben llegar al prospecto como traceback ni hacerlo esperar: respuestas 200 que no son JSON,
JSON sin contenido, 5xx, 529, 429 con retry-after enorme o inválido, timeout, rechazo, truncado, respaldo del servidor,
errores que llegan dentro del stream (evento SSE "error" con HTTP 200) y el plazo total del guionista. Ninguna prueba
llama a la API real.
"""
from __future__ import annotations

import json
import logging
import time
import types
from pathlib import Path
from typing import Any, Callable

import anthropic
import httpx2
import pytest

from app.config import load_settings
import app.llm as llm_module
from app.llm import FALLBACK_BETA, AgentTurn, AnthropicLLM, LLMDeadlineExceeded, LLMError, LLMUnavailable
from tests.conftest import make_settings

TURN = {"reply": "Hola, ¿en qué te ayudo?", "intent": "saludo", "wants_quote": False, "wants_human": False,
        "extracted": {"equipment_type": None, "brand_model": None, "quantity": None, "symptoms": None,
                      "location": None},
        "kb_facts_used": []}


def _message(content: list[dict[str, Any]], stop_reason: str = "end_turn", **extra: Any) -> dict[str, Any]:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "content": content,
            "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5},
            **extra}


def _ok(text: str = json.dumps(TURN)) -> httpx2.Response:
    return httpx2.Response(200, json=_message([{"type": "text", "text": text}]), headers={"request-id": "req_1"})


class Api:
    """Transporte simulado: cada petición recibe la respuesta de `handler` y queda registrada."""

    def __init__(self, handler: Callable[[httpx2.Request], httpx2.Response]):
        self.handler = handler
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.handler(request)


def _llm(tmp_path: Path, handler: Callable[[httpx2.Request], httpx2.Response], **overrides: Any) -> tuple[AnthropicLLM, Api]:
    api = Api(handler)
    client = anthropic.Anthropic(api_key="sk-prueba", base_url="https://api.prueba.invalid", max_retries=0,
                                 http_client=httpx2.Client(transport=httpx2.MockTransport(api)))
    settings = make_settings(tmp_path, anthropic_api_key="sk-prueba", **overrides)
    llm = AnthropicLLM(settings, client=client)
    sleeps: list[float] = []
    llm._sleep = sleeps.append  # nunca se duerme de verdad en pruebas
    llm.sleeps = sleeps  # type: ignore[attr-defined]
    return llm, api


def test_respuesta_valida_y_formato_de_la_peticion(tmp_path: Path) -> None:
    llm, api = _llm(tmp_path, lambda r: _ok(), anthropic_effort="Low")
    turn = llm.structured("sistema", "usuario", AgentTurn)
    assert isinstance(turn, AgentTurn) and turn.intent == "saludo"
    body = json.loads(api.requests[0].content)
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["effort"] == "low"  # normalizado: el SDK no valida el valor
    assert body["fallbacks"] == "default" and FALLBACK_BETA in api.requests[0].headers["anthropic-beta"]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_sin_respaldo_del_servidor_usa_la_api_estable(tmp_path: Path) -> None:
    llm, api = _llm(tmp_path, lambda r: _ok(), anthropic_server_fallback=False)
    llm.structured("sistema", "usuario", AgentTurn)
    body = json.loads(api.requests[0].content)
    assert "fallbacks" not in body and "anthropic-beta" not in api.requests[0].headers


@pytest.mark.parametrize("response", [
    httpx2.Response(200, text="<html><body>Portal cautivo</body></html>", headers={"content-type": "text/html"}),
    httpx2.Response(200, text="{no es json", headers={"content-type": "application/json"}),
    httpx2.Response(200, json={"id": "msg_1"}),
    httpx2.Response(200, json=None),
    httpx2.Response(200, json=_message([])),
    httpx2.Response(200, json=_message([{"type": "text", "text": "Hola, no es JSON"}])),
], ids=["html", "json_roto", "sin_content", "null", "content_vacio", "texto_libre"])
def test_respuesta_200_malformada_es_llmerror(tmp_path: Path, response: httpx2.Response) -> None:
    llm, _ = _llm(tmp_path, lambda r: response)
    with pytest.raises(LLMError):
        llm.structured("sistema", "usuario", AgentTurn)


def test_500_es_llmerror_sin_pausa(tmp_path: Path) -> None:
    llm, api = _llm(tmp_path, lambda r: httpx2.Response(500, json={"type": "error", "error": {
        "type": "api_error", "message": "falla interna"}}))
    with pytest.raises(LLMError):
        llm.structured("sistema", "usuario", AgentTurn)
    assert len(api.requests) == 1 and llm.paused_for() == 0  # el chat no reintenta; un 500 no abre el circuito


def test_529_abre_el_cortacircuitos(tmp_path: Path) -> None:
    llm, api = _llm(tmp_path, lambda r: httpx2.Response(529, json={"type": "error", "error": {
        "type": "overloaded_error", "message": "Overloaded"}}))
    with pytest.raises(LLMError):
        llm.structured("sistema", "usuario", AgentTurn)
    assert llm.paused_for() > 0
    with pytest.raises(LLMUnavailable):  # mientras dura la pausa ni siquiera se llama a la API
        llm.structured("sistema", "usuario", AgentTurn)
    assert len(api.requests) == 1


def test_429_con_retry_after_enorme_no_duerme(tmp_path: Path) -> None:
    llm, api = _llm(tmp_path, lambda r: httpx2.Response(429, headers={"retry-after": "3600"}, json={
        "type": "error", "error": {"type": "rate_limit_error", "message": "rate limited"}}))
    t0 = time.monotonic()
    with pytest.raises(LLMError):
        llm.structured("sistema", "usuario", AgentTurn, max_retries=1)  # ni con un reintento permitido
    assert time.monotonic() - t0 < 2 and llm.sleeps == [] and len(api.requests) == 1  # type: ignore[attr-defined]
    assert 0 < llm.paused_for() <= 300  # pausa acotada, no una hora


def test_reintento_acotado_en_el_guionista(tmp_path: Path) -> None:
    calls = iter([httpx2.Response(503, json={"type": "error", "error": {"type": "api_error", "message": "x"}}),
                  _ok()])
    llm, api = _llm(tmp_path, lambda r: next(calls))
    assert isinstance(llm.structured("sistema", "usuario", AgentTurn, max_retries=1), AgentTurn)
    assert len(api.requests) == 2 and llm.sleeps == [1.0]  # type: ignore[attr-defined]


def test_timeout_es_llmerror_y_pausa(tmp_path: Path) -> None:
    def lento(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("sin respuesta", request=request)
    llm, api = _llm(tmp_path, lento)
    with pytest.raises(LLMError, match="a tiempo"):
        llm.structured("sistema", "usuario", AgentTurn)
    assert len(api.requests) == 1 and llm.paused_for() > 0


def test_cortacircuitos_desactivable(tmp_path: Path) -> None:
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(529, json={"type": "error", "error": {
        "type": "overloaded_error", "message": "Overloaded"}}), anthropic_cooldown_s=0.0)
    with pytest.raises(LLMError):
        llm.structured("sistema", "usuario", AgentTurn)
    assert llm.paused_for() == 0


def test_rechazo_registra_categoria_y_request_id(tmp_path: Path) -> None:
    resp = _message([{"type": "text", "text": '{"reply": "Lo sien'}], stop_reason="refusal",
                    stop_details={"type": "refusal", "category": "cyber"})
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(200, json=resp, headers={"request-id": "req_9"}))
    with pytest.raises(LLMError, match=r"categoría=cyber.*req_9"):
        llm.structured("sistema", "usuario", AgentTurn)


@pytest.mark.parametrize("stop", ["max_tokens", "model_context_window_exceeded"])
def test_truncado_se_reporta_como_truncado(tmp_path: Path, stop: str) -> None:
    resp = _message([{"type": "text", "text": '{"reply": "Hola'}], stop_reason=stop)
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(200, json=resp))
    with pytest.raises(LLMError, match="truncada"):
        llm.structured("sistema", "usuario", AgentTurn)


def test_respaldo_usa_el_texto_posterior_al_bloque_fallback(tmp_path: Path) -> None:
    content = [{"type": "text", "text": '{"reply": "texto cortado del primer mod'},
               {"type": "fallback", "from": {"model": "claude-sonnet-5-5"}, "to": {"model": "claude-opus-5-5"},
                "trigger": {"type": "refusal", "category": None}},
               {"type": "text", "text": json.dumps(TURN)}]
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(200, json=_message(content)))
    assert llm.structured("sistema", "usuario", AgentTurn).intent == "saludo"


def test_error_de_validacion_no_registra_el_texto_del_modelo(tmp_path: Path,
                                                            caplog: pytest.LogCaptureFixture) -> None:
    malo = dict(TURN, intent="DATO-PRIVADO-DEL-CLIENTE")
    llm, _ = _llm(tmp_path, lambda r: _ok(json.dumps(malo)))
    with caplog.at_level(logging.DEBUG), pytest.raises(LLMError) as err:
        llm.structured("sistema", "usuario", AgentTurn)
    assert "DATO-PRIVADO" not in str(err.value) and "DATO-PRIVADO" not in caplog.text
    assert "intent" in str(err.value)


def _sse(events: list[dict[str, Any]]) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def test_streaming_del_guionista(tmp_path: Path) -> None:
    text = json.dumps(TURN)
    start = _message([], stop_reason=None)
    start["stop_reason"] = None
    events = [
        {"type": "message_start", "message": start},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text[:20]}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text[20:]}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
         "usage": {"output_tokens": 30}},
        {"type": "message_stop"},
    ]
    llm, api = _llm(tmp_path, lambda r: httpx2.Response(200, content=_sse(events),
                                                         headers={"content-type": "text/event-stream"}))
    turn = llm.structured("sistema", "usuario", AgentTurn, timeout=600, max_retries=1, stream=True)
    assert turn.intent == "saludo" and json.loads(api.requests[0].content)["stream"] is True


def test_configuracion_valida_timeout_y_effort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_TIMEOUT_S", "60.5")
    monkeypatch.setenv("ANTHROPIC_EFFORT", "Low")
    monkeypatch.setenv("ANTHROPIC_SCRIPT_EFFORT", "turbo")
    s = load_settings(tmp_path / "no_existe.env")
    assert s.anthropic_timeout_s == 60.5 and s.anthropic_effort == "low" and s.anthropic_script_effort == "medium"
    assert "ANTHROPIC_SCRIPT_EFFORT" in s.describe()["advertencias_config"]
    monkeypatch.setenv("ANTHROPIC_TIMEOUT_S", "-3")
    s = load_settings(tmp_path / "no_existe.env")
    assert s.anthropic_timeout_s == 20.0 and "ANTHROPIC_TIMEOUT_S" in " ".join(s.config_warnings)


# ------------------------------------------------------------------ errores dentro del stream, request_id y retry-after
def _stream_events(stop: str = "end_turn", text: str = json.dumps(TURN)) -> list[dict[str, Any]]:
    start = _message([], stop_reason="end_turn")
    start["stop_reason"] = None
    chunks = [text[i:i + 12] for i in range(0, len(text), 12)]
    return ([{"type": "message_start", "message": start},
             {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}]
            + [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": c}} for c in chunks]
            + [{"type": "content_block_stop", "index": 0},
               {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": {"output_tokens": 30}},
               {"type": "message_stop"}])


def _sse_error(error_type: str) -> bytes:
    body = {"type": "error", "error": {"type": error_type, "message": "falla a mitad del stream"}}
    return f"event: error\ndata: {json.dumps(body)}\n\n".encode()


def _stream_ok() -> httpx2.Response:
    return httpx2.Response(200, content=_sse(_stream_events()),
                           headers={"content-type": "text/event-stream", "request-id": "req_ok"})


def _stream_que_falla(error_type: str) -> httpx2.Response:
    """HTTP 200 que empieza bien y termina con `event: error` (así llegan las sobrecargas a mitad de un stream)."""
    return httpx2.Response(200, content=_sse(_stream_events()[:3]) + _sse_error(error_type),
                           headers={"content-type": "text/event-stream", "request-id": "req_s"})


@pytest.mark.parametrize("error_type", ["overloaded_error", "rate_limit_error"])
def test_error_de_capacidad_dentro_del_stream_reintenta(tmp_path: Path, error_type: str) -> None:
    calls = iter([_stream_que_falla(error_type), _stream_ok()])
    llm, api = _llm(tmp_path, lambda r: next(calls))
    turn = llm.structured("sistema", "usuario", AgentTurn, timeout=600, max_retries=1, stream=True)
    assert turn.intent == "saludo" and len(api.requests) == 2 and llm.sleeps == [1.0]  # type: ignore[attr-defined]
    assert llm.paused_for() == 0  # se recuperó: no se abre el circuito


@pytest.mark.parametrize("error_type", ["overloaded_error", "rate_limit_error"])
def test_error_de_capacidad_dentro_del_stream_abre_el_cortacircuitos(tmp_path: Path, error_type: str) -> None:
    llm, api = _llm(tmp_path, lambda r: _stream_que_falla(error_type))
    with pytest.raises(LLMError) as err:
        llm.structured("sistema", "usuario", AgentTurn, timeout=600, stream=True)
    msg = str(err.value)
    assert "dentro del stream" in msg and error_type in msg and "req_s" in msg
    assert llm.paused_for() > 0 and len(api.requests) == 1
    with pytest.raises(LLMUnavailable):
        llm.structured("sistema", "usuario", AgentTurn, timeout=600, stream=True)


def test_api_error_dentro_del_stream_se_trata_como_5xx(tmp_path: Path) -> None:
    calls = iter([_stream_que_falla("api_error"), _stream_ok()])
    llm, api = _llm(tmp_path, lambda r: next(calls))
    assert llm.structured("sistema", "usuario", AgentTurn, max_retries=1, stream=True).intent == "saludo"
    assert len(api.requests) == 2 and llm.paused_for() == 0
    llm, api = _llm(tmp_path, lambda r: _stream_que_falla("api_error"))
    with pytest.raises(LLMError, match=r"dentro del stream \(api_error, request_id=req_s\)"):
        llm.structured("sistema", "usuario", AgentTurn, stream=True)
    assert len(api.requests) == 1 and llm.paused_for() == 0  # como un 500: sin pausa


def test_error_de_solicitud_dentro_del_stream_no_se_reintenta(tmp_path: Path) -> None:
    llm, api = _llm(tmp_path, lambda r: _stream_que_falla("invalid_request_error"))
    with pytest.raises(LLMError, match="invalid_request_error"):
        llm.structured("sistema", "usuario", AgentTurn, max_retries=1, stream=True)
    assert len(api.requests) == 1 and llm.sleeps == [] and llm.paused_for() == 0  # type: ignore[attr-defined]


def test_error_http_incluye_el_tipo(tmp_path: Path) -> None:
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(529, headers={"request-id": "req_h"}, json={
        "type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}))
    with pytest.raises(LLMError, match=r"529, overloaded_error, request_id=req_h"):
        llm.structured("sistema", "usuario", AgentTurn)


@pytest.mark.parametrize("stop,match", [("refusal", "rechazó"), ("max_tokens", "truncada")])
def test_rechazo_y_truncado_en_streaming_conservan_el_request_id(tmp_path: Path, stop: str, match: str) -> None:
    events = _stream_events(stop=stop, text='{"reply": "Hola')
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(200, content=_sse(events), headers={
        "content-type": "text/event-stream", "request-id": "req_stream_7"}))
    with pytest.raises(LLMError, match=rf"{match}.*request_id=req_stream_7"):
        llm.structured("sistema", "usuario", AgentTurn, stream=True)


def test_salida_invalida_en_streaming_conserva_el_request_id(tmp_path: Path) -> None:
    events = _stream_events(text=json.dumps(dict(TURN, intent="otra-cosa")))
    llm, _ = _llm(tmp_path, lambda r: httpx2.Response(200, content=_sse(events), headers={
        "content-type": "text/event-stream", "request-id": "req_stream_8"}))
    with pytest.raises(LLMError, match="request_id=req_stream_8"):
        llm.structured("sistema", "usuario", AgentTurn, stream=True)


@pytest.mark.parametrize("headers", [{"retry-after": "-1"}, {"retry-after": "nan"}, {"retry-after": "inf"},
                                     {"retry-after": "-inf"}, {"retry-after-ms": "-500"}, {"retry-after": "pronto"}],
                         ids=["negativo", "nan", "inf", "menos_inf", "ms_negativo", "texto"])
def test_retry_after_invalido_se_ignora(tmp_path: Path, headers: dict[str, str]) -> None:
    llm, api = _llm(tmp_path, lambda r: httpx2.Response(429, headers=headers, json={
        "type": "error", "error": {"type": "rate_limit_error", "message": "rate limited"}}))
    with pytest.raises(LLMError, match="429"):  # LLMError, nunca ValueError ni una espera negativa o infinita
        llm.structured("sistema", "usuario", AgentTurn, max_retries=1)
    assert llm.sleeps == [1.0] and len(api.requests) == 2  # type: ignore[attr-defined]  # espera por omisión
    assert 0 < llm.paused_for() <= 30.5  # el enfriamiento por omisión, no uno infinito


@pytest.mark.parametrize("headers,espera", [({"retry-after": "0"}, 0.0), ({"retry-after": "2"}, 2.0),
                                            ({"retry-after-ms": "1500"}, 1.5)])
def test_retry_after_valido_se_respeta(tmp_path: Path, headers: dict[str, str], espera: float) -> None:
    calls = iter([httpx2.Response(429, headers=headers, json={
        "type": "error", "error": {"type": "rate_limit_error", "message": "rate limited"}}), _ok()])
    llm, _ = _llm(tmp_path, lambda r: next(calls))
    assert llm.structured("sistema", "usuario", AgentTurn, max_retries=1).intent == "saludo"
    assert llm.sleeps == [espera]  # type: ignore[attr-defined]


# ------------------------------------------------------------------ plazo total (deadline)
class _Reloj:
    """Reloj simulado para app.llm: el plazo se prueba sin esperar de verdad."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def monotonic(self) -> float:
        return self.t


@pytest.fixture
def reloj(monkeypatch: pytest.MonkeyPatch) -> _Reloj:
    r = _Reloj()
    monkeypatch.setattr(llm_module, "time", types.SimpleNamespace(monotonic=r.monotonic, sleep=lambda s: None))
    return r


def test_plazo_vence_a_mitad_del_stream_y_se_cierra(tmp_path: Path, reloj: _Reloj) -> None:
    events = _stream_events()
    enviados: list[int] = []
    respuestas: list[httpx2.Response] = []

    def goteo():  # type: ignore[no-untyped-def]  # cada evento "tarda" 1 s en el reloj simulado
        for e in events:
            enviados.append(1)
            reloj.t += 1.0
            yield _sse([e])

    def handler(request: httpx2.Request) -> httpx2.Response:
        respuestas.append(httpx2.Response(200, content=goteo(), headers={
            "content-type": "text/event-stream", "request-id": "req_lento"}))
        return respuestas[-1]

    llm, api = _llm(tmp_path, handler)
    with pytest.raises(LLMDeadlineExceeded, match="se cerró el stream.*req_lento"):
        llm.structured("sistema", "usuario", AgentTurn, timeout=600, max_retries=1, stream=True,
                       deadline=reloj.t + 3.5)
    assert len(enviados) < len(events) and respuestas[0].is_closed  # no se leyó el resto: el stream se cerró
    assert len(api.requests) == 1 and llm.paused_for() == 0  # sin reintento y sin abrir el circuito
    assert isinstance(LLMDeadlineExceeded("x"), LLMError)  # el guionista lo maneja como cualquier LLMError


def test_stream_que_termina_antes_del_plazo_funciona(tmp_path: Path, reloj: _Reloj) -> None:
    llm, _ = _llm(tmp_path, lambda r: _stream_ok())
    turn = llm.structured("sistema", "usuario", AgentTurn, timeout=600, stream=True, deadline=reloj.t + 60)
    assert turn.intent == "saludo"


def test_plazo_vencido_no_llama_a_la_api(tmp_path: Path, reloj: _Reloj) -> None:
    llm, api = _llm(tmp_path, lambda r: _ok())
    with pytest.raises(LLMDeadlineExceeded):
        llm.structured("sistema", "usuario", AgentTurn, timeout=600, stream=True, deadline=reloj.t - 1)
    assert api.requests == []


def test_timeout_de_lectura_se_acota_al_plazo(tmp_path: Path, reloj: _Reloj) -> None:
    llm, api = _llm(tmp_path, lambda r: _ok())
    llm.structured("sistema", "usuario", AgentTurn, timeout=600, deadline=reloj.t + 5)
    llm.structured("sistema", "usuario", AgentTurn, timeout=600)
    assert api.requests[0].extensions["timeout"]["read"] == pytest.approx(5)
    assert api.requests[1].extensions["timeout"]["read"] == pytest.approx(600)  # sin plazo: igual que antes


def test_timeout_por_el_plazo_no_abre_el_cortacircuitos(tmp_path: Path, reloj: _Reloj) -> None:
    def lento(request: httpx2.Request) -> httpx2.Response:
        reloj.t += 10  # el timeout de lectura (acotado al plazo) se agotó
        raise httpx2.ReadTimeout("sin respuesta", request=request)
    llm, api = _llm(tmp_path, lento)
    with pytest.raises(LLMDeadlineExceeded):
        llm.structured("sistema", "usuario", AgentTurn, timeout=600, max_retries=1, deadline=reloj.t + 5)
    assert len(api.requests) == 1 and llm.paused_for() == 0


def test_no_reintenta_si_la_espera_no_cabe_en_el_plazo(tmp_path: Path, reloj: _Reloj) -> None:
    llm, api = _llm(tmp_path, lambda r: httpx2.Response(503, json={"type": "error", "error": {
        "type": "api_error", "message": "x"}}))
    with pytest.raises(LLMError, match="503"):
        llm.structured("sistema", "usuario", AgentTurn, max_retries=1, deadline=reloj.t + 0.5)
    assert len(api.requests) == 1 and llm.sleeps == []  # type: ignore[attr-defined]
