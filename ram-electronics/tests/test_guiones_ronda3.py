"""Guionista, cliente de HeyGen y plazo del LLM, ronda 3 de correcciones.

Cubre: la pista de reintento de HeyGen reproduce exactamente el subconjunto que falló, con sus opciones (HU3-39); el
plazo total del stream es duro, con un vigilante independiente de los eventos, y no tira una respuesta completa
(NF34/H30, HU3-44); plantillas, prompt y validador coherentes con la KB: equipo sin servicios, campañas quitadas o
renombradas y reacondicionamiento por equipo (HU3-41, HU3-42, HU3-43); --salida inválida antes de generar y respaldo si
la escritura falla después (HU3-46); consultas de HeyGen ante un 200 con otra forma (NV3-14, HU3-45); y frases de
anuncio: promesas, superlativos, clientes, primera persona y falsos positivos, con la frase citada en el error
(NF35, NF36, NF37, HU3-47, NV3-12). Ninguna prueba llama a una API real: HeyGen va sobre httpx.MockTransport y
Anthropic sobre httpx2.MockTransport o un servidor SSE local en 127.0.0.1.
"""
from __future__ import annotations

import copy
import json
import re
import shlex
import tempfile
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator

import anthropic
import httpx
import httpx2
import pytest
from pydantic import BaseModel

import app.llm as llm_module
from app.agents import script_generator as sg
from app.agents.script_generator import (SYSTEM, TEMPLATES, WORDS_BLOCK, ScriptBatch, ScriptDraft, ad_content_errors,
                                         generate, kb_claim_errors, services_for_prompt, template_scripts,
                                         template_skips, validate_script)
from app.guardrails import OutputGuardrail
from app.integrations import heygen_client
from app.integrations.heygen_client import HeyGenClient, retry_hints
from app.knowledge import KnowledgeBase
from app.llm import AnthropicLLM, FakeLLM, LLMDeadlineExceeded
from tests.conftest import make_settings

_CONTEO = re.compile(r"^(?:hook|solution|cta|total): \d+ palabras|^dura ")
_FROM_SETTINGS = HeyGenClient.from_settings.__func__  # type: ignore[attr-defined]  # el original, sin parches
_HINT = re.compile(r"^  (python -m app\.integrations\.heygen_client .+)$", re.M)


@pytest.fixture
def guardrail(kb: KnowledgeBase) -> OutputGuardrail:
    return OutputGuardrail(kb, max_chars=10_000)


def _kb(kb_raw: dict[str, Any], tmp_path: Path, change: Callable[[dict[str, Any]], None]) -> KnowledgeBase:
    data = copy.deepcopy(kb_raw)
    change(data)
    path = tmp_path / "kb.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return KnowledgeBase(data, path)


def _contenido(errores: list[str]) -> list[str]:
    """Errores que no son de conteo de palabras ni de duración."""
    return [e for e in errores if not _CONTEO.match(e)]


def _plantilla(kb: KnowledgeBase, code: str) -> dict[str, Any]:
    return dict(next(s for s in template_scripts(kb) if s["campaign_code"] == code))


# ================================================================== HU3-39: pista de reintento de HeyGen
class _HeyGen:
    """HeyGen simulado: registra cada POST (callback_id e Idempotency-Key) y falla los códigos de `fallan`."""

    def __init__(self, fallan: set[str] | None = None):
        self.fallan = fallan or set()
        self.enviados: list[str] = []
        self.keys: dict[str, str] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        code = json.loads(request.content)["callback_id"]
        self.enviados.append(code)
        self.keys[code] = request.headers["Idempotency-Key"]
        if code in self.fallan:
            return httpx.Response(400, json={"error": {"code": "invalid_parameter", "message": "x"}})
        return httpx.Response(200, json={"data": {"video_id": f"v_{code}", "status": "pending"}})


def _heygen_simulado(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kb: KnowledgeBase,
                     handler: Callable[[httpx.Request], httpx.Response]) -> None:
    settings = make_settings(tmp_path, kb_path=kb.path, heygen_api_key="k", heygen_avatar_id="look_1")
    monkeypatch.setattr(sg, "load_settings", lambda: settings)
    monkeypatch.setattr(heygen_client, "load_settings", lambda: settings)
    monkeypatch.setattr(heygen_client, "_sleep", lambda s: None)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(HeyGenClient, "from_settings",
                        classmethod(lambda cls, s, dry_run=True, http_=None: _FROM_SETTINGS(cls, s, dry_run, http)))


def _archivo_guiones(kb: KnowledgeBase, tmp_path: Path, nombre: str = "guiones_lote.json") -> Path:
    batch = generate(kb, make_settings(tmp_path, kb_path=kb.path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    path = tmp_path / nombre
    path.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
    return path


def _pistas(err: str) -> list[list[str]]:
    """Cada pista impresa, como argv de heygen_client.main (sin 'python -m app.integrations.heygen_client')."""
    return [shlex.split(m.group(1))[3:] for m in _HINT.finditer(err)]


@pytest.mark.parametrize("subtitulos,si", [(False, True), (True, True), (True, False), (False, False)],
                         ids=["si", "subtitulos_si", "subtitulos_sin_si", "sin_opciones"])
def test_pista_tras_fallar_un_indice_reenvia_solo_ese_guion(kb: KnowledgeBase, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str],
                                                             subtitulos: bool, si: bool) -> None:
    jpath = _archivo_guiones(kb, tmp_path)
    monkeypatch.setattr(heygen_client, "_confirm", lambda prompt: True)
    primero = _HeyGen(fallan={"ONT-02"})
    _heygen_simulado(monkeypatch, tmp_path, kb, primero)
    opciones = (["--subtitulos"] if subtitulos else []) + (["--si"] if si else [])
    assert heygen_client.main(["--guiones", str(jpath), "--indice", "2", "--enviar", *opciones]) == 2
    assert primero.enviados == ["ONT-02"]
    pistas = _pistas(capsys.readouterr().err)
    assert len(pistas) == 1
    pista = pistas[0]
    assert pista[pista.index("--guiones") + 1] == str(jpath)
    assert pista[pista.index("--indice") + 1] == "2" and "--enviar" in pista
    assert ("--subtitulos" in pista) is subtitulos and ("--si" in pista) is si

    segundo = _HeyGen()
    _heygen_simulado(monkeypatch, tmp_path, kb, segundo)
    assert heygen_client.main(pista) == 0
    assert segundo.enviados == ["ONT-02"]  # seguir la pista no envía (ni cobra) los otros cuatro
    assert segundo.keys == primero.keys  # misma Idempotency-Key: HeyGen devuelve el video si ya existía


def test_pista_tras_fallar_dos_del_lote_da_un_comando_por_guion(kb: KnowledgeBase, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    jpath = _archivo_guiones(kb, tmp_path)
    primero = _HeyGen(fallan={"ONT-02", "OLT-04"})
    _heygen_simulado(monkeypatch, tmp_path, kb, primero)
    assert heygen_client.main(["--guiones", str(jpath), "--enviar", "--si"]) == 2
    err = capsys.readouterr().err
    assert "un comando por guion" in err
    pistas = _pistas(err)
    assert [p[p.index("--indice") + 1] for p in pistas] == ["2", "4"]
    reenviados: list[str] = []
    for pista in pistas:
        segundo = _HeyGen()
        _heygen_simulado(monkeypatch, tmp_path, kb, segundo)
        assert heygen_client.main(pista) == 0
        reenviados += segundo.enviados
        assert all(segundo.keys[c] == primero.keys[c] for c in segundo.enviados)
    assert reenviados == ["ONT-02", "OLT-04"]


def test_si_fallan_todos_basta_un_comando_sin_indice(kb: KnowledgeBase, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    jpath = _archivo_guiones(kb, tmp_path)
    _heygen_simulado(monkeypatch, tmp_path, kb, _HeyGen(fallan={t["campaign_code"] for t in TEMPLATES}))
    assert heygen_client.main(["--guiones", str(jpath), "--enviar", "--si", "--subtitulos"]) == 2
    pistas = _pistas(capsys.readouterr().err)
    assert len(pistas) == 1 and "--indice" not in pistas[0]
    assert "--subtitulos" in pistas[0] and "--si" in pistas[0]


def test_sin_errores_no_hay_pista(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    jpath = _archivo_guiones(kb, tmp_path)
    _heygen_simulado(monkeypatch, tmp_path, kb, _HeyGen())
    assert heygen_client.main(["--guiones", str(jpath), "--indice", "3", "--enviar", "--si"]) == 0
    assert "reintentar" not in capsys.readouterr().err


@pytest.mark.parametrize("si", [True, False], ids=["con_si", "sin_si"])
def test_pista_del_guionista_lleva_el_indice_del_guion_fallido(kb_raw: dict[str, Any], tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str], si: bool) -> None:
    kb2 = _kb(kb_raw, tmp_path, lambda d: None)
    monkeypatch.setattr(heygen_client, "_confirm", lambda prompt: True)
    primero = _HeyGen(fallan={"STB-03"})
    _heygen_simulado(monkeypatch, tmp_path, kb2, primero)
    flags = ["--si"] if si else []
    assert sg.main(["--modo", "plantilla", "--enviar-heygen", "--salida", str(tmp_path / "g"), *flags]) == 2
    pistas = _pistas(capsys.readouterr().err)
    assert len(pistas) == 1 and pistas[0][pistas[0].index("--indice") + 1] == "3"
    assert ("--si" in pistas[0]) is si
    segundo = _HeyGen()
    _heygen_simulado(monkeypatch, tmp_path, kb2, segundo)
    assert heygen_client.main(pistas[0]) == 0
    assert segundo.enviados == ["STB-03"] and segundo.keys["STB-03"] == primero.keys["STB-03"]


def test_retry_hints_casos_limite(tmp_path: Path) -> None:
    ruta = tmp_path / "con espacio" / "guiones lote.json"
    ok, mal = {"video_id": "v"}, {"error": "x"}
    # Subconjunto: solo el índice enviado, con la ruta entre comillas para la shell.
    [pista] = retry_hints(ruta, [mal], [4], 5, caption=False, assume_yes=False)
    assert shlex.split(pista)[3:] == ["--guiones", str(ruta), "--indice", "4", "--enviar"]
    # Si no se sabe cuál falló (resultados de otra longitud), se repite el mismo subconjunto, nunca el lote entero.
    pistas = retry_hints(ruta, [mal], [2, 5], 5, caption=True, assume_yes=True)
    assert [shlex.split(p)[5:] for p in pistas] == [["--indice", "2", "--enviar", "--subtitulos", "--si"],
                                                    ["--indice", "5", "--enviar", "--subtitulos", "--si"]]
    assert all("--indice" in p for p in retry_hints(ruta, [mal], [2, 5], 5, caption=False, assume_yes=False))
    assert retry_hints(ruta, [ok, ok], [1, 2], 2, caption=False, assume_yes=False) == []


# ================================================================== NF34/H30 y HU3-44: plazo duro del stream
class _Eco(BaseModel):
    texto: str


_ECO_JSON = json.dumps({"texto": "hola " * 30})


def _sse(evento: dict[str, Any]) -> bytes:
    return f"event: {evento['type']}\ndata: {json.dumps(evento)}\n\n".encode()


def _mensaje(stop: str | None = None) -> dict[str, Any]:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-prueba", "content": [],
            "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}


def _eventos(texto: str = _ECO_JSON) -> list[dict[str, Any]]:
    """Un mensaje completo: inicio, el texto en trozos de 20 caracteres, cierre y message_stop."""
    return ([{"type": "message_start", "message": _mensaje()},
             {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}]
            + [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": texto[i:i + 20]}}
               for i in range(0, len(texto), 20)]
            + [{"type": "content_block_stop", "index": 0},
               {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 9}},
               {"type": "message_stop"}])


class _ServidorSSE(BaseHTTPRequestHandler):
    """API de mensajes simulada en 127.0.0.1: gotea `goteo` s entre eventos y, tras `pausa_tras` eventos, se detiene
    `pausa_s` s sin mandar nada (o mandando solo pings, que el SDK descarta antes de entregarlos)."""

    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        cfg = self.server.cfg  # type: ignore[attr-defined]
        stop: threading.Event = self.server.stop  # type: ignore[attr-defined]
        self.rfile.read(int(self.headers["content-length"]))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("request-id", "req_local")
        self.end_headers()
        try:
            self.wfile.flush()
            for i, evento in enumerate(_eventos()):
                if i == cfg["pausa_tras"]:
                    fin = time.monotonic() + cfg["pausa_s"]
                    while time.monotonic() < fin and not stop.is_set():
                        if cfg["pings"]:
                            self.wfile.write(b'event: ping\ndata: {"type": "ping"}\n\n')
                            self.wfile.flush()
                        stop.wait(0.05)
                if stop.is_set():
                    return
                self.wfile.write(_sse(evento))
                self.wfile.flush()
                if cfg["goteo"]:
                    stop.wait(cfg["goteo"])
        except OSError:  # el cliente cortó la conexión (lo que se espera al vencer el plazo)
            pass


@pytest.fixture
def servidor_sse() -> Iterator[ThreadingHTTPServer]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _ServidorSSE)
    srv.daemon_threads = True
    srv.cfg = {"goteo": 0.0, "pausa_tras": -1, "pausa_s": 0.0, "pings": False}  # type: ignore[attr-defined]
    srv.stop = threading.Event()  # type: ignore[attr-defined]
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    yield srv
    srv.stop.set()  # type: ignore[attr-defined]
    srv.shutdown()
    srv.server_close()


def _llm_local(srv: ThreadingHTTPServer, tmp_path: Path) -> AnthropicLLM:
    client = anthropic.Anthropic(api_key="sk-prueba", base_url=f"http://127.0.0.1:{srv.server_address[1]}",
                                 max_retries=0, http_client=httpx2.Client(trust_env=False))
    return AnthropicLLM(make_settings(tmp_path, anthropic_api_key="sk-prueba"), client=client)


def _vence(llm: AnthropicLLM, plazo: float) -> float:
    """Segundos que tarda structured() en lanzar LLMDeadlineExceeded con ese plazo total."""
    t0 = time.monotonic()
    with pytest.raises(LLMDeadlineExceeded, match="plazo total agotado"):
        llm.structured("s", "u", _Eco, timeout=30, max_retries=1, stream=True, deadline=time.monotonic() + plazo)
    return time.monotonic() - t0


@pytest.mark.parametrize("cfg,plazo", [
    ({"goteo": 0.1, "pausa_tras": 8, "pausa_s": 15.0, "pings": False}, 1.5),  # NF34: gotea y luego se detiene
    ({"goteo": 0.0, "pausa_tras": 2, "pausa_s": 15.0, "pings": True}, 1.0),   # HU3-44: solo pings
    ({"goteo": 0.1, "pausa_tras": 6, "pausa_s": 15.0, "pings": True}, 1.5),   # gotea y luego solo pings
    ({"goteo": 0.0, "pausa_tras": 1, "pausa_s": 15.0, "pings": False}, 1.0),  # se detiene desde el inicio
    ({"goteo": 0.4, "pausa_tras": -1, "pausa_s": 0.0, "pings": False}, 1.0),  # goteo lento constante (ronda 2)
], ids=["goteo_y_pausa", "solo_pings", "goteo_y_pings", "pausa_desde_el_inicio", "goteo_lento"])
def test_el_plazo_del_stream_es_duro(servidor_sse: ThreadingHTTPServer, tmp_path: Path, cfg: dict[str, Any],
                                     plazo: float) -> None:
    servidor_sse.cfg.update(cfg)  # type: ignore[attr-defined]
    llm = _llm_local(servidor_sse, tmp_path)
    tardo = _vence(llm, plazo)
    # Antes de la ronda 3: goteo y pausa tardaban lo que ya llevaba el stream más el timeout de lectura (≈2.3 s con
    # plazo 1.5) y los pings no se cortaban hasta que el servidor dejaba de mandarlos (15 s).
    assert plazo - 0.05 <= tardo < plazo + 0.6
    assert llm.paused_for() == 0  # vencer el plazo no es una falla de capacidad: no abre el cortacircuitos


def test_respuesta_completa_a_tiempo_no_se_corta(servidor_sse: ThreadingHTTPServer, tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    servidor_sse.cfg.update(goteo=0.01)  # type: ignore[attr-defined]
    cortes: list[Any] = []
    monkeypatch.setattr(llm_module, "_abort_stream", cortes.append)
    llm = _llm_local(servidor_sse, tmp_path)
    out = llm.structured("s", "u", _Eco, timeout=30, max_retries=1, stream=True, deadline=time.monotonic() + 1.0)
    assert out.texto.startswith("hola")
    time.sleep(1.2)  # después del plazo: el vigilante se canceló al terminar la lectura y no corta nada
    assert cortes == []


class _Reloj:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def monotonic(self) -> float:
        return self.t


def _llm_simulado(tmp_path: Path, body: Callable[[], Iterator[bytes]]) -> AnthropicLLM:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=body(), headers={"content-type": "text/event-stream",
                                                             "request-id": "req_A"})
    client = anthropic.Anthropic(api_key="sk-prueba", base_url="https://api.prueba.invalid", max_retries=0,
                                 http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    return AnthropicLLM(make_settings(tmp_path, anthropic_api_key="sk-prueba"), client=client)


@pytest.mark.parametrize("salto", [0.0, 5.0, 100.0], ids=["justo_al_plazo", "pasado_el_plazo", "muy_tarde"])
def test_message_stop_tras_el_plazo_no_tira_la_respuesta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         salto: float) -> None:
    reloj = _Reloj()
    monkeypatch.setattr(llm_module, "time", types.SimpleNamespace(monotonic=reloj.monotonic, sleep=lambda s: None))
    plazo = reloj.t + 5

    def body() -> Iterator[bytes]:
        for evento in _eventos():
            if evento["type"] == "message_stop":
                reloj.t = plazo + salto  # el último evento llega cuando el plazo ya venció
            yield _sse(evento)

    llm = _llm_simulado(tmp_path, body)
    out = llm.structured("s", "u", _Eco, timeout=600, stream=True, deadline=plazo)
    assert out.texto.startswith("hola")


def test_evento_intermedio_tras_el_plazo_si_corta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Lo que no cambia: si el plazo vence a mitad del mensaje (falta texto), se corta con LLMDeadlineExceeded."""
    reloj = _Reloj()
    monkeypatch.setattr(llm_module, "time", types.SimpleNamespace(monotonic=reloj.monotonic, sleep=lambda s: None))
    plazo = reloj.t + 5

    def body() -> Iterator[bytes]:
        for i, evento in enumerate(_eventos()):
            if i == 4:
                reloj.t = plazo + 1
            yield _sse(evento)

    llm = _llm_simulado(tmp_path, body)
    with pytest.raises(LLMDeadlineExceeded):
        llm.structured("s", "u", _Eco, timeout=600, stream=True, deadline=plazo)
    assert llm.paused_for() == 0


# ================================================================== HU3-41, HU3-42, HU3-43: coherencia con la KB
def _sin_tipo(et: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        del data["equipment_types"][et]
    return change


def _tipo_sin_servicios(et: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        data["equipment_types"][et]["services"] = []
    return change


def _sin_campana(code: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        data["campaigns"] = [c for c in data["campaigns"] if c["code"] != code]
    return change


def _renombrar_campana(old: str, new: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        for c in data["campaigns"]:
            if c["code"] == old:
                c["code"] = new
    return change


def _sin_servicio(*ids: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        for et in data["equipment_types"].values():
            et["services"] = [s for s in et["services"] if s["id"] not in ids]
    return change


@pytest.mark.parametrize("change", [_tipo_sin_servicios("OLT"), _sin_tipo("OLT")], ids=["servicios_vacios", "sin_tipo"])
def test_sin_servicios_de_olt_no_se_anuncia_olt(kb_raw: dict[str, Any], tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                                change: Callable[[dict[str, Any]], None]) -> None:
    kb2 = _kb(kb_raw, tmp_path, change)
    skips = template_skips(kb2)
    assert [s["campaign_code"] for s in skips] == ["OLT-01", "OLT-04"]
    assert all("servicios de OLT" in s["reason"] for s in skips)
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 0  # aviso, no error
    err = capsys.readouterr().err
    assert "AVISO: el guion OLT-01 no se generó" in err and "AVISO: el guion OLT-04 no se generó" in err
    data = json.loads(next((tmp_path / "g").glob("guiones_*.json")).read_text(encoding="utf-8"))
    assert [s["campaign_code"] for s in data["scripts"]] == ["ONT-02", "STB-03", "ONT-05"]
    assert "olt" not in " ".join(s["full_text"] for s in data["scripts"]).lower()
    md = next((tmp_path / "g").glob("guiones_*.md")).read_text(encoding="utf-8")
    assert "Guion OLT-01 omitido (no aplica a la KB)" in md


def test_sin_servicios_de_ningun_equipo_no_escribe_nada(kb_raw: dict[str, Any], tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    def change(data: dict[str, Any]) -> None:
        for et in data["equipment_types"].values():
            et["services"] = []
    kb2 = _kb(kb_raw, tmp_path, change)
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 2
    err = capsys.readouterr().err
    assert err.count("AVISO: el guion") == 5 and "Traceback" not in err
    assert "ERROR: ningún guion es válido; no se escribió nada." in err
    assert not (tmp_path / "g").exists() or not list((tmp_path / "g").glob("guiones_*"))


@pytest.mark.parametrize("change,omitidos", [
    (_sin_campana("OLT-04"), ["OLT-04"]),
    (_sin_campana("ONT-02"), ["ONT-02"]),
    (_renombrar_campana("OLT-01", "OLT-11"), ["OLT-01", "OLT-11"]),
], ids=["sin_olt04", "sin_ont02", "olt01_renombrada"])
def test_quitar_o_renombrar_una_campana_omite_solo_esa(kb_raw: dict[str, Any], tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str],
                                                       change: Callable[[dict[str, Any]], None],
                                                       omitidos: list[str]) -> None:
    kb2 = _kb(kb_raw, tmp_path, change)
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="plantilla")
    esperados = [t["campaign_code"] for t in TEMPLATES if t["campaign_code"] not in omitidos]
    assert [s["campaign_code"] for s in batch["scripts"]] == esperados
    assert [s["campaign_code"] for s in batch["skipped"]] == omitidos and "omitted" not in batch
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 0
    assert f"AVISO: el guion {omitidos[0]} no se generó" in capsys.readouterr().err


def test_kb_de_fabrica_genera_los_cinco_sin_avisos(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                   tmp_path: Path) -> None:
    assert template_skips(kb) == []
    batch = generate(kb, make_settings(tmp_path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    assert "skipped" not in batch
    for s in template_scripts(kb):
        assert validate_script(s, kb, guardrail) == [], s["campaign_code"]


def _respondedor(kb: KnowledgeBase, cambio: Callable[[dict[str, Any]], None] = lambda s: None
                 ) -> Callable[[str, str, type[BaseModel]], BaseModel]:
    """FakeLLM: en la primera llamada devuelve las plantillas (con `cambio`) y en las correcciones las plantillas
    intactas."""
    def responder(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        drafts = []
        for s in template_scripts(kb):
            s = {k: s[k] for k in ("campaign_code", "angle", "hook", "solution", "cta")}
            if not user.startswith("Corrige"):
                cambio(s)
            drafts.append(ScriptDraft(**s))
        if user.startswith("Corrige"):
            code = re.search(r"campaña (\S+)\.", user).group(1)  # type: ignore[union-attr]
            drafts = [d for d in drafts if d.campaign_code == code]
        return ScriptBatch(scripts=drafts)
    return responder


@pytest.mark.parametrize("change,pedidos", [
    (_sin_campana("OLT-04"), ["OLT-01", "ONT-02", "STB-03", "ONT-05"]),
    (_tipo_sin_servicios("OLT"), ["ONT-02", "STB-03", "ONT-05"]),
], ids=["sin_campana_olt04", "olt_sin_servicios"])
def test_modo_llm_no_pide_guiones_que_no_aplican(kb_raw: dict[str, Any], tmp_path: Path,
                                                 change: Callable[[dict[str, Any]], None],
                                                 pedidos: list[str]) -> None:
    kb2 = _kb(kb_raw, tmp_path, change)
    llm = FakeLLM(_respondedor(kb2))
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="llm", llm=llm)
    assert re.findall(r"^- (\S+):", llm.calls[0]["user"], re.M) == pedidos
    assert [s["campaign_code"] for s in batch["scripts"]] == pedidos
    assert all(s["source"] == "llm" for s in batch["scripts"]) and len(llm.calls) == 1


def test_el_prompt_lleva_los_servicios_por_equipo(kb: KnowledgeBase, kb_raw: dict[str, Any], tmp_path: Path) -> None:
    texto = services_for_prompt(kb)
    lineas = {ln[2:5]: ln for ln in texto.splitlines() if ln.startswith("- ")}
    assert "Sin reacondicionamiento" in lineas["OLT"]
    assert "Sin reacondicionamiento" not in lineas["ONT"] and "Sin reacondicionamiento" not in lineas["STB"]
    assert "SERVICIOS POR EQUIPO" in SYSTEM and "solo si ese equipo tiene un servicio de reacondicionamiento" in SYSTEM
    llm = FakeLLM(_respondedor(kb))
    generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    assert texto in llm.calls[0]["system"]
    # Variante: sin reacondicionamiento de ONT, el prompt lo dice para ONT; sin OLT, dice que no se ofrezca OLT.
    kb2 = _kb(kb_raw, tmp_path, lambda d: (_sin_servicio("ont_refurbish")(d), _tipo_sin_servicios("OLT")(d)))
    lineas2 = {ln[2:5]: ln for ln in services_for_prompt(kb2).splitlines() if ln.startswith("- ")}
    assert "Sin reacondicionamiento" in lineas2["ONT"] and "sin servicios" in lineas2["OLT"]


@pytest.mark.parametrize("code,frase", [
    ("OLT-01", "En RAM Electronics reparamos y reacondicionamos a nivel componente tarjetas PON, tarjetas de control, "
               "fuentes de poder y chasis de OLT."),
    ("OLT-04", "En RAM Electronics diagnosticamos, reparamos y reacondicionamos a nivel componente fuentes de poder y "
               "tarjetas de control de OLT, para que recuperes esas piezas."),
], ids=["olt01", "olt04"])
def test_reacondicionamiento_en_olt_se_rechaza_citando_la_frase(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                                code: str, frase: str) -> None:
    s = _plantilla(kb, code)
    s["solution"] = frase + " " + s["solution"].split(". ", 1)[1]
    errores = _contenido(validate_script(s, kb, guardrail))
    assert any("«reacondicionamos»" in e and "OLT" in e and "solo de reparación" in e for e in errores), errores


def test_reacondicionamiento_de_ont_sigue_valido(kb: KnowledgeBase, kb_raw: dict[str, Any], tmp_path: Path,
                                                 guardrail: OutputGuardrail) -> None:
    for code in ("ONT-02", "STB-03", "ONT-05"):
        assert validate_script(_plantilla(kb, code), kb, guardrail) == [], code
    kb2 = _kb(kb_raw, tmp_path, _sin_servicio("ont_refurbish"))
    errores = kb_claim_errors(_plantilla(kb, "ONT-02")["solution"], kb2)
    assert any("reacondicion" in e and "ONT" in e for e in errores)


def test_correccion_de_reacondicionamiento_cita_la_frase(kb: KnowledgeBase, tmp_path: Path) -> None:
    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] == "OLT-01":
            s["solution"] = s["solution"].replace("reparamos a nivel componente", "reparamos y reacondicionamos")
    llm = FakeLLM(_respondedor(kb, cambio))
    batch = generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    fix = [c["user"] for c in llm.calls if c["user"].startswith("Corrige")]
    assert len(fix) == 1 and "«reacondicionamos»" in fix[0] and "Cambia o quita las frases citadas" in fix[0]
    assert batch["scripts"][0]["campaign_code"] == "OLT-01" and batch["scripts"][0]["source"] == "llm"


@pytest.mark.parametrize("area", ["Av. 16 de Septiembre, colonia Vallejo", "zona de Metro La Raza, a 2 cuadras"])
def test_zona_de_la_kb_con_cifras_no_invalida_la_plantilla(kb_raw: dict[str, Any], tmp_path: Path,
                                                           area: str) -> None:
    def change(data: dict[str, Any]) -> None:
        data["location"]["area"] = area
    kb2 = _kb(kb_raw, tmp_path, change)
    stb = _plantilla(kb2, "STB-03")
    texto = " ".join(stb[b] for b in WORDS_BLOCK)
    assert not re.search(r"\d", texto.replace("STB-03", ""))  # la frase con la zona se omite, el resto queda
    assert "Recibimos equipos en nuestro laboratorio" in texto
    assert not [e for e in ad_content_errors(texto, kb2.company_name or "") if "cifras" in e]


def test_zona_sin_cifras_se_sigue_mencionando(kb: KnowledgeBase) -> None:
    assert "Metro La Raza" in _plantilla(kb, "STB-03")["solution"]


@pytest.mark.parametrize("texto,errores_olt", [
    ("Reparamos tarjetas de OLT a nivel componente.", True),
    ("¿Tu OLT falló? La diagnosticamos y la recuperamos.", True),  # la afirmación se refiere a la oración anterior
    ("¿OLT fuera de servicio? En nuestro laboratorio la reparamos a nivel componente.", True),
    ("¿Tu OLT dejó de dar servicio? Reparamos tus ONTs a nivel componente.", False),
    ("Una OLT caída frena tu red. Mientras, reparamos tus decodificadores.", False),
    ("Reparamos tus ONTs y tus decodificadores a nivel componente.", False),
], ids=["reparamos_olt", "recuperamos_olt", "la_reparamos", "olt_en_otra_oracion", "otro_equipo_despues", "sin_olt"])
def test_afirmar_servicio_para_equipo_sin_servicios(kb_raw: dict[str, Any], tmp_path: Path, texto: str,
                                                    errores_olt: bool) -> None:
    kb2 = _kb(kb_raw, tmp_path, _tipo_sin_servicios("OLT"))
    errores = [e for e in kb_claim_errors(texto, kb2) if "afirma un servicio para OLT" in e]
    assert bool(errores) is errores_olt
    if errores:
        assert errores[0].count("«") == 2  # cita el verbo y el equipo


# ================================================================== HU3-46: --salida inválida
def _no_generar(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise AssertionError("no debe generar (ni llamar al modelo) si la salida no sirve")


@pytest.mark.parametrize("salida", ["archivo", "archivo/sub", "archivo/sub/otra"])
def test_salida_invalida_se_rechaza_antes_de_generar(kb: KnowledgeBase, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str], salida: str) -> None:
    (tmp_path / "archivo").write_text("no soy carpeta", encoding="utf-8")
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    monkeypatch.setattr(sg, "generate", _no_generar)
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / salida)]) == 2
    err = capsys.readouterr().err
    assert "ERROR: no se puede escribir en la carpeta de salida" in err and "no se generó nada" in err
    assert "Traceback" not in err


def test_salida_invalida_en_modo_llm_no_llama_al_modelo(kb: KnowledgeBase, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "archivo").write_text("x", encoding="utf-8")
    llm = FakeLLM(_respondedor(kb))
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, anthropic_api_key="sk-prueba"))
    monkeypatch.setattr(sg, "build_llm", lambda settings: llm)
    assert sg.main(["--modo", "llm", "--salida", str(tmp_path / "archivo")]) == 2
    assert llm.calls == []


def test_salida_nueva_anidada_se_crea(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "a" / "b" / "c")]) == 0
    assert list((tmp_path / "a" / "b" / "c").glob("guiones_*.json"))


def _escritura_falla(*args: Any, **kwargs: Any) -> Any:
    raise PermissionError(13, "Permiso denegado", "guiones.json")


@pytest.mark.parametrize("heygen", [False, True], ids=["solo_guiones", "con_heygen"])
def test_si_la_escritura_falla_despues_queda_un_respaldo(kb: KnowledgeBase, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str], heygen: bool) -> None:
    respaldo_dir = tmp_path / "tmp"
    respaldo_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(respaldo_dir))
    monkeypatch.setattr(sg, "write_outputs", _escritura_falla)
    llm = FakeLLM(_respondedor(kb))
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, anthropic_api_key="sk-prueba"))
    monkeypatch.setattr(sg, "build_llm", lambda settings: llm)
    enviados = _HeyGen()
    if heygen:
        _heygen_simulado(monkeypatch, tmp_path, kb, enviados)
        monkeypatch.setattr(sg, "load_settings", lambda: make_settings(
            tmp_path, anthropic_api_key="sk-prueba", heygen_api_key="k", heygen_avatar_id="look_1"))
    flags = ["--enviar-heygen", "--si"] if heygen else []
    assert sg.main(["--modo", "llm", "--salida", str(tmp_path / "g"), *flags]) == 2
    err = capsys.readouterr().err
    assert "ERROR: no se pudieron guardar los guiones" in err and "Traceback" not in err
    [respaldo] = list(respaldo_dir.glob("guiones_respaldo_*.json"))
    assert str(respaldo) in err
    data = json.loads(respaldo.read_text(encoding="utf-8"))
    assert [s["campaign_code"] for s in data["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    assert len(llm.calls) == 1
    if heygen:
        assert "No se envió nada a HeyGen" in err and enviados.enviados == []


def test_sin_respaldo_posible_el_lote_va_a_la_salida_estandar(kb: KnowledgeBase, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    def mkstemp_falla(*args: Any, **kwargs: Any) -> Any:
        raise OSError(28, "No queda espacio en el dispositivo")
    monkeypatch.setattr(sg, "write_outputs", _escritura_falla)
    monkeypatch.setattr(tempfile, "mkstemp", mkstemp_falla)
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 2
    out, err = capsys.readouterr()
    assert "Tampoco se pudo guardar un respaldo" in err
    assert len(json.loads(out)["scripts"]) == 5  # la salida estándar es exactamente el lote JSON


# ================================================================== NV3-14 y HU3-45: consultas de HeyGen
_CONSULTAS = {
    "estado": (["--estado", "vid_1"], {"data": {"status": "completed", "video_url": "https://example.com/v.mp4"}}),
    "avatares": (["--avatares"], {"data": [{"id": "look_1", "name": "Avatar"}]}),
    "voces": (["--voces", "es"], {"data": [{"voice_id": "voz_1", "language": "es"}]}),
    "capacidades": (["--capacidades"], {"data": {"capabilities": [{"engine": "motor_1"}]}}),
    "cuenta": (["--cuenta"], {"data": {"remaining_quota": 10}}),
}
_FORMAS_MALAS = {
    "html_200": lambda r: httpx.Response(200, text="<html><body>Mantenimiento</body></html>",
                                         headers={"content-type": "text/html"}),
    "lista_raiz": lambda r: httpx.Response(200, json=[{"id": "x"}]),
    "sin_data": lambda r: httpx.Response(200, json={"video": {"status": "completed"}}),
    "data_null": lambda r: httpx.Response(200, json={"data": None}),
    "texto_json": lambda r: httpx.Response(200, json="ok"),
}


@pytest.mark.parametrize("forma", list(_FORMAS_MALAS))
@pytest.mark.parametrize("consulta", list(_CONSULTAS))
def test_consulta_con_200_de_otra_forma_es_error(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str], consulta: str,
                                                 forma: str) -> None:
    _heygen_simulado(monkeypatch, tmp_path, kb, _FORMAS_MALAS[forma])
    assert heygen_client.main(_CONSULTAS[consulta][0]) == 2
    out, err = capsys.readouterr()
    assert "ERROR: " in err and "forma inesperada" in err and "Traceback" not in err
    assert out == ""  # nada que parezca un resultado exitoso ('{}' o '[]')


@pytest.mark.parametrize("consulta", list(_CONSULTAS))
def test_consulta_valida_sigue_funcionando(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str], consulta: str) -> None:
    argv, body = _CONSULTAS[consulta]
    _heygen_simulado(monkeypatch, tmp_path, kb, lambda r: httpx.Response(200, json=body))
    assert heygen_client.main(argv) == 0
    out = capsys.readouterr().out
    assert out.strip() and "{}" != out.strip()


@pytest.mark.parametrize("vacio", [[], {}], ids=["lista", "objeto"])
@pytest.mark.parametrize("consulta", list(_CONSULTAS))
def test_data_vacio_es_un_resultado_vacio_valido(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 consulta: str, vacio: Any) -> None:
    _heygen_simulado(monkeypatch, tmp_path, kb, lambda r: httpx.Response(200, json={"data": vacio}))
    assert heygen_client.main(_CONSULTAS[consulta][0]) == 0


# ================================================================== NF35, NF36, NF37, HU3-47: frases de anuncio
# (frase, fragmento que debe citar el error). Se prueban en el gancho de OLT-01 (bloque 1) o, las largas, en lugar de
# una oración del bloque 2; el conteo de palabras se ignora: interesa el contenido.
RECHAZAR_GANCHO = [
    # NF35 (guardrail-14): casos originales y variantes
    ("¿Tarjetas de OLT dañadas? Las reparamos sin importar la marca ni la falla.", "sin importar"),
    ("¿OLT fuera de servicio? Y si vuelve a fallar, la reparamos otra vez.", "si vuelve a fallar"),
    ("¿OLT fuera de servicio? Te la entregamos reparada en tiempo y forma.", "en tiempo y forma"),
    ("¿Tu OLT dejó de funcionar? La dejamos con calidad de fábrica otra vez.", "calidad de fabrica"),
    ("¿OLT fuera de servicio? Reparamos todas las marcas y todos los modelos.", "todas las marcas"),
    ("¿OLT fuera de servicio? La reparamos lo antes posible.", "lo antes posible"),
    ("¿OLT fuera de servicio? Reparación a nivel componente, sin demoras ni pretextos.", "sin demoras"),
    ("¿OLT fuera de servicio? Reparamos todo tipo de tarjetas de cualquier modelo.", "todo tipo de"),
    # NF36 (heygen-guionista-docs-3): casos originales y variantes
    ("Trabajamos con los principales operadores del país.", "principales operadores"),
    ("Reparamos para los operadores más importantes de México.", "mas importantes"),
    ("Somos el laboratorio de referencia en reparación de OLT en México.", "de referencia"),
    ("Recibimos equipos de cualquier parte del mundo por paquetería.", "mundo"),
    ("¿OLT dañada? El laboratorio más confiable de México la repara a nivel componente.", "mas confiable"),
    ("Cada vez más ISPs confían en RAM Electronics para recuperar sus ONTs.", "cada vez mas isps"),
    ("¿OLT dañada? Somos la opción más confiable para repararla.", "mas confiable"),
    ("¿OLT dañada? Nuestros técnicos con amplia experiencia la reparan.", "amplia experiencia"),
    ("¿OLT dañada? Muchísimos operadores ya reparan sus tarjetas con nosotros.", "muchisimos"),
    ("¿OLT dañada? Grandes operadores ya reparan sus tarjetas con nosotros.", "grandes operadores"),
    ("¿OLT dañada? Atendemos operadores de todo el continente americano.", "continente"),
]
RECHAZAR_SOLUCION = [
    # HU3-47: casos originales y variantes
    ("Reparamos tarjetas de todas las marcas y te entregamos una cotización formal por escrito.", "todas las marcas"),
    ("Trabajamos con todas las marcas de OLT y te entregamos una cotización formal por escrito.", "todas las marcas"),
    ("El diagnóstico va incluido y te entregamos una cotización formal antes de cualquier reparación.", "incluido"),
    ("Te devolvemos cada tarjeta funcionando y lista para regresar a tu red con tu autorización.",
     "devolvemos cada tarjeta funcionando"),
    ("La revisión está incluida en cada lote y te entregamos una cotización formal.", "incluida"),
    ("Te la regresamos operando y te entregamos una cotización formal antes de reparar.", "regresamos operando"),
    ("Atendemos todas las fallas de cada tarjeta y te entregamos una cotización formal.", "todas las fallas"),
    ("Si una tarjeta reparada vuelve a fallar, la revisamos de nuevo y te entregamos una cotización.",
     "vuelve a fallar"),
    ("Si no queda, te regresamos lo que pagaste y te entregamos una cotización formal.", "lo que pagaste"),
]
_ORACION_OLT01 = "Recibes una cotización formal antes de cualquier reparación y solo trabajamos con tu autorización."


@pytest.mark.parametrize("frase,cita", RECHAZAR_GANCHO, ids=[c for _, c in RECHAZAR_GANCHO])
def test_promesas_superlativos_y_clientes_en_el_gancho_se_rechazan(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                                   frase: str, cita: str) -> None:
    errores = _contenido(validate_script(_plantilla(kb, "OLT-01") | {"hook": frase}, kb, guardrail))
    assert any(cita in e for e in errores), errores


@pytest.mark.parametrize("frase,cita", RECHAZAR_SOLUCION, ids=[c for _, c in RECHAZAR_SOLUCION])
def test_promesas_en_la_solucion_se_rechazan(kb: KnowledgeBase, guardrail: OutputGuardrail, frase: str,
                                             cita: str) -> None:
    s = _plantilla(kb, "OLT-01")
    assert _ORACION_OLT01 in s["solution"]
    s["solution"] = s["solution"].replace(_ORACION_OLT01, frase)
    errores = _contenido(validate_script(s, kb, guardrail))
    assert any(cita in e and "«" in e for e in errores), errores


RECHAZAR_CTA = [
    # NF37 (heygen-guionista-docs-10): casos originales y variantes
    ("Como ingeniera de RAM Electronics te recomiendo mandarnos un WhatsApp con el código ONT-02, la marca, el modelo "
     "y cuántos equipos tienes. Este video usa un Avatar IA.", "recomiendo"),
    ("Escríbeme por WhatsApp con el código ONT-02, dime la marca, el modelo y cuántos equipos tienes, y yo reviso tu "
     "caso. Este video usa un Avatar IA.", "escribeme"),
    ("Mándame un WhatsApp con el código ONT-02 y cuéntame cuántos equipos tienes; te espero del otro lado. Este video "
     "usa un Avatar IA.", "mandame"),
    ("Les recomiendo escribirnos por WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienen. Este "
     "video usa un Avatar IA.", "recomiendo"),
    ("Contáctame por WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienes. Este video usa un "
     "Avatar IA.", "contactame"),
    ("Como técnico de nuestro laboratorio, mándanos un WhatsApp con el código ONT-02 y cuántos equipos tienes. Este "
     "video usa un Avatar IA.", "como tecnico de nuestro"),
    ("Te invito a mandarnos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienes. Este video "
     "usa un Avatar IA.", "invito"),
]


@pytest.mark.parametrize("cta,cita", RECHAZAR_CTA, ids=[c for _, c in RECHAZAR_CTA])
def test_avatar_en_primera_persona_o_como_empleado_se_rechaza(kb: KnowledgeBase, guardrail: OutputGuardrail, cta: str,
                                                              cita: str) -> None:
    errores = _contenido(validate_script(_plantilla(kb, "ONT-02") | {"cta": cta}, kb, guardrail))
    assert any(f"«{cita}»" in e and "primera persona del plural" in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    "Como ingeniera de RAM Electronics, mándanos tu lista de equipos.",
    "Como asesora de la empresa, revisamos tu caso.",
    "Te lo digo claro: esas tarjetas se pueden reparar.",
    "Les ofrezco un diagnóstico de cada tarjeta.",
])
def test_rol_de_empleado_y_primera_persona_variantes(frase: str) -> None:
    errores = ad_content_errors(frase, company="RAM Electronics")
    assert any("primera persona del plural" in e and "«" in e for e in errores), errores


# ================================================================== NV3-12: frases veraces que deben pasar
NO_CAMBIAN = [
    # casos originales de NV3-12
    "Una OLT caída deja sin cobertura a tus suscriptores.",
    "Cubrimos OLT, ONT y STB en un solo laboratorio.",
    "Te damos un diagnóstico puntual de cada tarjeta.",
    "Seguro tienes ONTs dañadas acumuladas en tu bodega.",
    "Equipos que ya pagaste hoy están detenidos en tu bodega.",
    "Lo más importante: recibes una cotización formal antes de reparar.",
    "Haz rentable el inventario que hoy está detenido.",
    "¿Montones de decodificadores sin uso en tu bodega?",
    "Recibimos tus equipos en nuestro centro de servicio en Vallejo.",
    "Un asesor revisa personalmente tu caso.",
    "Te saluda el equipo de RAM Electronics.",
    # variantes que no son primera persona del singular, ni empleado, ni promesa
    "¿Te pasó que tu OLT se apagó en plena operación?",
    "Como técnico de redes, sabes lo que significa una OLT caída.",
    "¿Te dio problemas tu OLT?",
    "Un asesor te responde por WhatsApp.",
    "¿Tienes decenas de ONTs en tu bodega?",
    "Seguro te suena: tarjetas apiladas en la bodega.",
]


@pytest.mark.parametrize("frase", NO_CAMBIAN)
def test_frases_veraces_no_se_rechazan(frase: str) -> None:
    assert ad_content_errors(frase, company="RAM Electronics") == []


@pytest.mark.parametrize("frase,cita", [
    ("Cobertura total contra fallas en cada reparación.", "cobertura total"),
    ("Cubrimos cualquier falla que vuelva a aparecer.", "cubrimos cualquier falla"),
    ("Entrega puntual de cada lote.", "entrega puntual"),
    ("Seguro que queda funcionando.", "seguro que queda"),
    ("Si no queda, te regresamos lo que pagaste.", "regresamos lo que pagaste"),
    ("Somos el laboratorio más confiable.", "mas confiable"),
    ("Reparar es más rentable que comprar nuevo.", "mas rentable"),
    ("Miles de decodificadores reparados.", "miles"),
    ("Somos centro de servicio autorizado de Huawei.", "somos centro de servicio"),
    ("Yo reviso personalmente tu caso.", "yo"),
    ("Te saluda Laura, de RAM Electronics.", "te saluda"),
])
def test_las_reglas_afinadas_siguen_rechazando_su_caso(frase: str, cita: str) -> None:
    """Cada patrón que la ronda 3 acotó para quitar un falso positivo sigue rechazando la afirmación que buscaba."""
    errores = ad_content_errors(frase, company="RAM Electronics")
    assert any(f"«{cita}»" in e for e in errores), errores


def test_la_correccion_nombra_la_frase_exacta(kb: KnowledgeBase, tmp_path: Path) -> None:
    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] == "OLT-01":
            s["hook"] = "¿Tarjetas de OLT dañadas? Las reparamos sin importar la marca."
    llm = FakeLLM(_respondedor(kb, cambio))
    generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    [fix] = [c["user"] for c in llm.calls if c["user"].startswith("Corrige")]
    errores = fix.split("Guion actual")[0]
    assert "promesa o certeza «sin importar»" in errores and "Cambia o quita las frases citadas" in errores


def test_gancho_veraz_del_modelo_se_acepta_sin_correccion(kb: KnowledgeBase, tmp_path: Path) -> None:
    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] == "OLT-01":
            s["hook"] = "Una OLT caída deja sin cobertura a todos tus suscriptores en plena operación."
    llm = FakeLLM(_respondedor(kb, cambio))
    batch = generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    olt01 = batch["scripts"][0]
    assert olt01["campaign_code"] == "OLT-01" and olt01["source"] == "llm"
    assert "sin cobertura" in olt01["full_text"] and len(llm.calls) == 1


def test_errores_sin_frase_no_agregan_la_instruccion_de_citas(kb: KnowledgeBase, tmp_path: Path) -> None:
    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] == "ONT-02":
            s["cta"] = s["cta"].replace("Este video usa un Avatar IA.", "Gracias.")
    llm = FakeLLM(_respondedor(kb, cambio))
    generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    [fix] = [c["user"] for c in llm.calls if c["user"].startswith("Corrige")]
    assert "divulgación exacta" in fix and "Cambia o quita las frases citadas" not in fix


def test_las_plantillas_de_fabrica_siguen_pasando_todas_las_reglas(kb: KnowledgeBase,
                                                                   guardrail: OutputGuardrail) -> None:
    for s in template_scripts(kb):
        texto = " ".join(s[b] for b in WORDS_BLOCK)
        assert ad_content_errors(texto, company=kb.company_name or "") == [], s["campaign_code"]
        assert validate_script(s, kb, guardrail) == [], s["campaign_code"]


def test_zona_y_ciudad_de_la_kb_pasan_el_guardarrail(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    """HU3-40 con el guardarraíl integrado: otra ciudad y otra colonia en la KB no tumban ninguna plantilla."""
    def change(data: dict[str, Any]) -> None:
        data["location"]["city"] = "Monterrey"
        data["location"]["area"] = "colonia Obrera, cerca de Fundidora"
    kb2 = _kb(kb_raw, tmp_path, change)
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
