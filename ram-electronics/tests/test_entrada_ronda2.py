"""Ronda 2 de la entrada de mensajes: despachador con turno rotativo y apagado sin carreras, admisión fuera del event
loop, límite por contacto con memoria acotada y paso de "asesor", APP_ENV que falla cerrado, /health solo con detalle
desde loopback, validación de números de configuración y scripts de consola que no dejan datos personales sin ignorar.

Las pruebas del despachador usan hilos reales (workers > 0); las de la app, TestClient."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.whatsapp_qualifier import InboundDispatcher, InboundMessage, process_inbound, record_dropped
from app.config import DEFAULT_INBOUND_WORKERS, load_settings
from app.llm import FakeLLM
from app.main import create_app, is_loopback
from app.routers import landing
from tests.conftest import Recorder, agent_turn
from tests.test_webhook import PNID, SECRET, payload, post, text_msg

ROOT = Path(__file__).resolve().parent.parent


def _ev(sender: str, i: int, text: str | None = None) -> InboundMessage:
    return InboundMessage(f"wamid.{sender}.{i}", sender, None, "text", text if text is not None else f"m{i}", None)


def _inbound_rows(db_path: Path, contact: str) -> list[tuple[str, dict[str, Any] | None]]:
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute("SELECT text, meta_json FROM messages WHERE contact_id = ? AND direction = 'in' "
                           "ORDER BY id", (contact,)).fetchall()
    finally:
        con.close()
    return [(t, json.loads(m) if m else None) for t, m in rows]


# =============================================================================================== despachador
def test_turno_rotativo_un_contacto_con_rafaga_no_bloquea_a_otro() -> None:
    """Con 1 hilo: A tiene 20 mensajes en cola y B escribe después; B se atiende en el siguiente turno, no al final
    de la ráfaga de A (antes: después de los 20 de A)."""
    gate = threading.Event()
    hechos: list[str] = []

    def handler(ev: InboundMessage, _l: Any) -> None:
        if ev.message_id == "wamid.A.0":
            gate.wait(5)
        hechos.append(ev.message_id)

    d = InboundDispatcher(handler, workers=1, max_pending_per_contact=50)
    for i in range(20):
        assert d.submit(_ev("A", i))
    assert d.submit(_ev("B", 0))
    gate.set()
    assert d.wait_idle(10)
    d.shutdown()
    assert hechos.index("wamid.B.0") == 1
    assert [h for h in hechos if h.startswith("wamid.A.")] == [f"wamid.A.{i}" for i in range(20)]


@pytest.mark.parametrize("cuentas", [4, 8, 20])
def test_varias_cuentas_con_rafagas_no_retrasan_a_un_prospecto_nuevo(cuentas: int) -> None:
    """K cuentas con 20 mensajes cada una y 4 hilos: el prospecto nuevo espera a lo más un mensaje de cada cuenta
    activa (turno rotativo), no las ráfagas completas. Se mide en turnos, no en segundos (sin depender del reloj)."""
    orden: list[str] = []
    lock = threading.Lock()
    gate = threading.Event()

    def handler(ev: InboundMessage, _l: Any) -> None:
        gate.wait(5)
        time.sleep(0.002)
        with lock:
            orden.append(ev.sender)

    d = InboundDispatcher(handler, workers=4, max_pending_per_contact=50)
    for k in range(cuentas):
        for i in range(20):
            d.submit(_ev(f"atacante{k}", i))
    d.submit(_ev("prospecto", 0))
    gate.set()
    assert d.wait_idle(20)
    d.shutdown()
    posicion = orden.index("prospecto")
    assert posicion <= 2 * cuentas + 4, (posicion, cuentas)  # antes: después de casi todos los 20 x K mensajes
    assert len(orden) == 20 * cuentas + 1


def test_orden_por_contacto_y_nunca_dos_a_la_vez_con_turno_rotativo() -> None:
    activos: set[str] = set()
    hechos: dict[str, list[int]] = {}
    lock = threading.Lock()
    errores: list[str] = []

    def handler(ev: InboundMessage, _l: Any) -> None:
        with lock:
            if ev.sender in activos:
                errores.append(ev.sender)
            activos.add(ev.sender)
        time.sleep(0.001)
        with lock:
            activos.discard(ev.sender)
            hechos.setdefault(ev.sender, []).append(int(ev.text[1:]))

    d = InboundDispatcher(handler, workers=8, max_pending_per_contact=100)
    for i in range(30):
        for who in ("a", "b", "c", "d", "e"):
            d.submit(_ev(who, i))
    assert d.wait_idle(20)
    d.shutdown()
    assert errores == []
    assert all(v == list(range(30)) for v in hechos.values()) and len(hechos) == 5


def test_apagado_procesa_los_pendientes_y_rechaza_lo_nuevo() -> None:
    hechos: list[str] = []
    caidos: list[tuple[str, str]] = []

    def handler(ev: InboundMessage, _l: Any) -> None:
        time.sleep(0.01)
        hechos.append(ev.message_id)

    d = InboundDispatcher(handler, workers=1, max_pending_per_contact=50,
                          on_drop=lambda ev, reason: caidos.append((ev.message_id, reason)))
    for i in range(4):
        d.submit(_ev("A", i))
        d.submit(_ev("B", i))
    d.shutdown(wait=True)
    assert sorted(hechos) == sorted([f"wamid.{w}.{i}" for w in "AB" for i in range(4)])
    for w in "AB":
        assert [h for h in hechos if h.startswith(f"wamid.{w}.")] == [f"wamid.{w}.{i}" for i in range(4)]
    assert d.pending() == {} and d.wait_idle(0.1)
    assert d.submit(_ev("A", 99)) is False
    assert caidos == [("wamid.A.99", "apagado")]


def test_apagado_sin_esperar_no_deja_colas_huerfanas() -> None:
    """shutdown(wait=False) con pendientes: el hilo que ya no puede volver a formar al contacto (pool cerrado)
    termina su cola en el mismo hilo, sin RuntimeError."""
    hechos: list[str] = []
    d = InboundDispatcher(lambda ev, _l: (time.sleep(0.005), hechos.append(ev.message_id)), workers=2,
                          max_pending_per_contact=50)
    for i in range(10):
        d.submit(_ev("A", i))
        d.submit(_ev("B", i))
    d.shutdown(wait=False)
    assert d.wait_idle(10)
    assert len(hechos) == 20


def test_carrera_submit_shutdown_sin_excepciones_ni_colas_huerfanas() -> None:
    """Antes: RuntimeError('cannot schedule new futures after shutdown') en ~1 de cada 3 intentos y una cola que
    nunca se drenaba (wait_idle siempre False)."""
    for _ in range(60):
        caidos: list[str] = []
        d = InboundDispatcher(lambda ev, _l: None, workers=2, on_drop=lambda ev, reason: caidos.append(reason))
        errores: list[BaseException] = []
        start = threading.Event()

        def producer(base: int) -> None:
            start.wait()
            for i in range(base, base + 200):
                try:
                    d.submit(InboundMessage(f"w{i}", f"52155{i:08d}", None, "text", "x", None))
                except BaseException as exc:  # noqa: BLE001
                    errores.append(exc)
                    return

        hilos = [threading.Thread(target=producer, args=(k * 1000,)) for k in range(4)]
        for h in hilos:
            h.start()
        start.set()
        time.sleep(0.001)
        d.shutdown(wait=True)
        for h in hilos:
            h.join()
        assert errores == []
        assert d.pending() == {} and d.wait_idle(1)
        assert set(caidos) <= {"apagado"}


def test_cola_llena_se_guarda_en_el_historial(make_container) -> None:
    """H17: lo que el despachador no acepta queda en messages con meta {"descartado": "cola_llena"}."""
    c = make_container()
    gate = threading.Event()
    d = InboundDispatcher(lambda ev, _l: gate.wait(5), workers=1, max_pending_per_contact=1,
                          on_drop=lambda ev, reason: record_dropped(c, ev, reason))
    resultados = [d.submit(_ev("5215500000001", i, text=f"mensaje {i}")) for i in range(4)]
    gate.set()
    assert d.wait_idle(10)
    d.shutdown()
    assert resultados[0] is True and False in resultados
    filas = _inbound_rows(c.settings.db_path, "5215500000001")
    assert filas and all(m and m["descartado"] == "cola_llena" for _, m in filas)
    assert {t for t, _ in filas} <= {f"mensaje {i}" for i in range(4)}


def test_archivo_descartado_se_registra_con_su_tipo(make_container) -> None:
    c = make_container()
    ev = InboundMessage("wamid.IMG", "5215500000002", None, "image", "", None, media_id="MEDIA-1")
    record_dropped(c, ev, "apagado")
    (texto, meta), = _inbound_rows(c.settings.db_path, "5215500000002")
    assert texto == "[image]" and meta == {"descartado": "apagado", "message_id": "wamid.IMG", "media_id": "MEDIA-1"}


def test_tope_efectivo_de_la_cola_cubre_el_limite_por_contacto(make_container) -> None:
    """Con RATE_LIMIT_MESSAGES=50 y un tope de 5, antes se perdían 9 de 15 mensajes (200 a Meta, sin rastro)."""
    wa = Recorder()
    lento = FakeLLM(lambda s, u, schema: (time.sleep(0.02), agent_turn("Gracias."))[1])
    c = make_container(llm=lento, whatsapp=wa, whatsapp_token="t", phone_number_id=PNID, whatsapp_app_secret=SECRET,
                       inbound_workers=1, rate_limit_messages=50, inbound_max_pending_per_contact=5)
    assert c.settings.effective_max_pending == 56  # ronda 4: RATE_LIMIT_MESSAGES + 6 (antes + 4; baja y cancelar)
    client = TestClient(create_app(c))
    for i in range(15):
        assert post(client, payload([text_msg(f"mensaje {i}", mid=f"wamid.T{i}")])).status_code == 200
    assert c.dispatcher.wait_idle(20)
    c.dispatcher.shutdown()
    assert len(wa.sent_texts()) == 15
    assert len(_inbound_rows(c.settings.db_path, "5215512345678")) == 15


# =============================================================================================== event loop
def test_admision_corre_fuera_del_event_loop(make_container) -> None:
    """H18: mientras la admisión del lote espera a SQLite, /health responde (antes esperaba a todo el lote)."""
    c = make_container(whatsapp_app_secret=SECRET, inbound_workers=2)
    entro, gate = threading.Event(), threading.Event()
    original = c.db.mark_processed

    def lento(message_id: str) -> bool:
        entro.set()
        gate.wait(10)
        return original(message_id)

    c.db.mark_processed = lento  # type: ignore[method-assign]
    with TestClient(create_app(c)) as client:
        hilo = threading.Thread(target=post, args=(client, payload([text_msg("Hola", mid="wamid.EL1")])))
        hilo.start()
        try:
            assert entro.wait(5)
            t0 = time.monotonic()
            assert client.get("/health").status_code == 200
            assert client.get("/").status_code == 200
            assert time.monotonic() - t0 < 2
        finally:
            gate.set()
            hilo.join(10)


def test_sin_pool_el_proceso_tampoco_bloquea_el_event_loop(make_container) -> None:
    """NV14/H19: con workers=0 (desarrollo) el mensaje se procesa antes de responder, pero en un hilo: /health no
    espera a la llamada al LLM."""
    entro, gate = threading.Event(), threading.Event()

    def turno(system: str, user: str, schema: Any) -> Any:
        entro.set()
        gate.wait(10)
        return agent_turn("Gracias.")

    c = make_container(llm=FakeLLM(turno), whatsapp_app_secret=SECRET, inbound_workers=0)
    with TestClient(create_app(c)) as client:
        hilo = threading.Thread(target=post, args=(client, payload([text_msg("Hola", mid="wamid.EL2")])))
        hilo.start()
        try:
            assert entro.wait(5)
            t0 = time.monotonic()
            assert client.get("/health").status_code == 200
            assert time.monotonic() - t0 < 2
        finally:
            gate.set()
            hilo.join(10)


def test_health_responde_durante_una_rafaga_con_hilos(make_container) -> None:
    lento = FakeLLM(lambda s, u, schema: (time.sleep(0.2), agent_turn("Gracias."))[1])
    c = make_container(llm=lento, whatsapp_token="t", phone_number_id=PNID, whatsapp_app_secret=SECRET,
                       inbound_workers=4)
    with TestClient(create_app(c)) as client:
        mensajes = [text_msg(f"hola {i}", mid=f"wamid.R{i}", sender="5215511111111") for i in range(20)]
        mensajes += [text_msg(f"hola {i}", mid=f"wamid.S{i}", sender=f"52155000001{i:02d}") for i in range(30)]
        assert post(client, payload(mensajes)).json()["received"] == 50
        t0 = time.monotonic()
        for _ in range(5):
            assert client.get("/health").status_code == 200
        assert time.monotonic() - t0 < 2
        c.dispatcher.shutdown(wait=False)


# =============================================================================================== límite por contacto
def test_deque_del_limite_tiene_maxlen(make_container) -> None:
    """H22: un contacto silenciado ya no hace crecer su deque con cada mensaje (antes: 200 000 marcas)."""
    agent = make_container(rate_limit_messages=20).agent
    resultados = [agent.rate_check("5215500000003") for _ in range(5000)]
    assert resultados[:20] == [None] * 20 and resultados[20] == "first" and set(resultados[21:]) == {"silent"}
    assert len(agent._rate["5215500000003"]) <= 22


def test_locks_son_un_arreglo_fijo(make_container) -> None:
    agent = make_container().agent
    antes = len(agent._locks)
    locks = {id(agent._lock_for(f"52155{i:08d}")) for i in range(5000)}
    assert len(agent._locks) == antes and len(locks) <= antes
    assert agent._lock_for("5215500000004") is agent._lock_for("5215500000004")


def test_poda_del_limite_por_la_cabeza_y_tope_lru(make_container) -> None:
    agent = make_container(rate_limit_window_s=0.2).agent
    for i in range(300):
        agent.rate_check(f"viejo{i}")
    time.sleep(0.3)
    agent.rate_check("nuevo")
    assert list(agent._rate) == ["nuevo"]  # los inactivos se quitaron sin recorrer todo en cada llamada
    agent._max_tracked = 50
    for i in range(80):
        agent.rate_check(f"activo{i}")
    assert len(agent._rate) == 50 and "activo79" in agent._rate and "activo0" not in agent._rate


def test_costo_del_limite_no_crece_con_los_contactos_activos(make_container) -> None:
    """webhook-seguridad-15: con más de 5000 contactos activos, antes cada llamada recorría todo el diccionario
    (unos 0.6 ms con 10 000 contactos). Ahora el costo es amortizado O(1)."""
    agent = make_container().agent
    for i in range(10_000):
        agent.rate_check(f"52155{i:08d}")
    t0 = time.perf_counter()
    for i in range(2000):
        agent.rate_check(f"52166{i:08d}")
    assert time.perf_counter() - t0 < 0.5


def test_limitador_de_la_landing_poda_por_la_cabeza_y_con_tope(monkeypatch: pytest.MonkeyPatch) -> None:
    landing._form_hits.clear()
    for i in range(10_000):
        landing._rate_limited(f"10.1.{i // 250}.{i % 250}", 5, 600)
    t0 = time.perf_counter()
    for i in range(2000):
        landing._rate_limited(f"10.2.{i // 250}.{i % 250}", 5, 600)
    assert time.perf_counter() - t0 < 0.5
    monkeypatch.setattr(landing, "_MAX_TRACKED_IPS", 100)
    landing._rate_limited("10.3.0.1", 5, 600)
    assert len(landing._form_hits) == 100 and "10.3.0.1" in landing._form_hits
    landing._form_hits.clear()
    for i in range(30):
        landing._rate_limited(f"10.4.0.{i}", 5, 0.1)
    time.sleep(0.15)
    landing._rate_limited("10.5.0.1", 5, 0.1)
    assert list(landing._form_hits) == ["10.5.0.1"]
    landing._form_hits.clear()


# =============================================================================================== "asesor" con límite
def _por_webhook(c: Any, sender: str, textos: list[str], start: int = 0) -> None:
    for i, texto in enumerate(textos, start=start):
        process_inbound(c, InboundMessage(f"wamid.{sender}.{i}", sender, "Prueba", "text", texto, None))


@pytest.fixture
def con_avisos(make_container):
    def _make(**overrides: Any) -> tuple[Any, Recorder, Recorder]:
        wa, avisos = Recorder(), Recorder()
        c = make_container(whatsapp=wa, notify=avisos, whatsapp_token="t", phone_number_id=PNID,
                           notify_webhook_url="https://hooks.example.com/ram", **overrides)
        return c, wa, avisos
    return _make


def test_asesor_pasa_el_limite_y_avisa_a_ventas(con_avisos) -> None:
    """guardrail-16: tras el aviso del límite (que invita a escribir *asesor*), 'asesor' se atiende: paso a asesor
    y aviso a ventas. Antes: sin respuesta, 0 avisos y handoff=False durante toda la ventana."""
    c, wa, avisos = con_avisos()
    sender = "5215500000016"
    _por_webhook(c, sender, [f"Mensaje de prueba {i}" for i in range(21)])
    assert "pausar mis respuestas" in wa.sent_texts()[-1]
    _por_webhook(c, sender, ["asesor"], start=100)
    assert "Avisé a un asesor" in wa.sent_texts()[-1]
    assert c.db.get_conversation(sender, "whatsapp").handoff is True
    assert len(avisos.requests) == 1 and avisos.json_bodies()[0]["event"] == "handoff"


def test_asesor_pasa_una_sola_vez_por_ventana(con_avisos) -> None:
    c, wa, avisos = con_avisos()
    sender = "5215500000017"
    _por_webhook(c, sender, [f"m{i}" for i in range(21)])
    _por_webhook(c, sender, ["asesor", "quiero hablar con un asesor", "asesor por favor"], start=100)
    enviados = wa.sent_texts()
    assert sum("Avisé a un asesor" in t for t in enviados) == 1 and len(enviados) == 22
    assert len(avisos.requests) == 1


def test_asesor_como_primer_mensaje_que_excede(con_avisos) -> None:
    c, wa, _ = con_avisos()
    sender = "5215500000018"
    _por_webhook(c, sender, [f"m{i}" for i in range(20)] + ["Hablar con un asesor"])
    assert "Avisé a un asesor" in wa.sent_texts()[-1]


@pytest.mark.parametrize("texto", ["¿Cuánto cuesta?", "Hola otra vez", "precio por favor"])
def test_otros_mensajes_siguen_silenciados(con_avisos, texto: str) -> None:
    c, wa, avisos = con_avisos()
    sender = "5215500000019"
    _por_webhook(c, sender, [f"m{i}" for i in range(21)])
    antes = len(wa.sent_texts())
    _por_webhook(c, sender, [texto], start=100)
    assert len(wa.sent_texts()) == antes and avisos.requests == []


def test_paso_de_asesor_es_por_contacto_y_vuelve_tras_la_ventana(make_container) -> None:
    agent = make_container(rate_limit_messages=2, rate_limit_window_s=0.3).agent
    for _ in range(3):
        agent.rate_check("A")
    assert agent.rate_check("A", human=True) is None
    assert agent.rate_check("A", human=True) == "silent"
    for _ in range(3):
        agent.rate_check("B")
    assert agent.rate_check("B", human=True) is None  # el paso de A no consume el de B
    time.sleep(0.35)
    for _ in range(3):
        agent.rate_check("A")
    assert agent.rate_check("A", human=True) is None  # nueva ventana, nuevo paso


# =============================================================================================== configuración
_VARS = ("APP_ENV", "INBOUND_WORKERS", "INBOUND_MAX_PENDING_PER_CONTACT", "RATE_LIMIT_MESSAGES", "ANTHROPIC_TIMEOUT_S",
         "ANTHROPIC_SCRIPT_TIMEOUT_S", "ANTHROPIC_COOLDOWN_S", "ANTHROPIC_EFFORT", "ANTHROPIC_SCRIPT_EFFORT")


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for var in _VARS:
        monkeypatch.delenv(var, raising=False)

    def _load(**env: str):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return load_settings(tmp_path / "no_existe.env")
    return _load


@pytest.mark.parametrize("valor", [None, "", "   "])
def test_app_env_sin_definir_es_produccion(entorno, valor: str | None) -> None:
    s = entorno() if valor is None else entorno(APP_ENV=valor)
    assert s.app_env == "production" and not s.is_dev_env and s.is_production
    assert any("APP_ENV no está definido" in w for w in s.config_warnings)


@pytest.mark.parametrize("valor", ["staging", "prd", "live", "Production-MX", "develop"])
def test_app_env_no_reconocido_falla_cerrado_con_advertencia(entorno, valor: str) -> None:
    s = entorno(APP_ENV=valor)
    assert not s.is_dev_env and any("no se reconoce" in w for w in s.config_warnings)


@pytest.mark.parametrize("valor", ["development", "Dev", "test", "local", "production", "PROD", "producción"])
def test_app_env_reconocido_sin_advertencia(entorno, valor: str) -> None:
    s = entorno(APP_ENV=valor)
    assert not any("APP_ENV" in w for w in s.config_warnings)


def test_webhook_sin_firma_con_app_env_sin_definir_responde_503(entorno, tmp_path: Path, make_container) -> None:
    """webhook-seguridad-2: el caso original (.env sin APP_ENV) ya no acepta webhooks forjados."""
    s = entorno()
    c = make_container(app_env=s.app_env)
    r = TestClient(create_app(c)).post("/webhook/whatsapp", json=payload([text_msg("Hola")]))
    assert r.status_code == 503


@pytest.mark.parametrize("env,valor,esperado,advierte", [
    ("production", None, DEFAULT_INBOUND_WORKERS, False),
    ("production", "8", 8, False),
    ("production", "0", DEFAULT_INBOUND_WORKERS, True),
    ("production", "-1", DEFAULT_INBOUND_WORKERS, True),
    ("staging", "0", DEFAULT_INBOUND_WORKERS, True),
    ("production", "abc", DEFAULT_INBOUND_WORKERS, True),
    ("development", "0", 0, False),
    ("test", "-3", 0, False),
])
def test_inbound_workers(entorno, env: str, valor: str | None, esperado: int, advierte: bool) -> None:
    s = entorno(APP_ENV=env, **({"INBOUND_WORKERS": valor} if valor is not None else {}))
    assert s.inbound_workers == esperado
    assert any("INBOUND_WORKERS" in w for w in s.config_warnings) is advierte


def test_inbound_workers_por_omision_es_16(make_container) -> None:
    assert DEFAULT_INBOUND_WORKERS == 16
    from app.config import Settings
    assert Settings().inbound_workers == 16 and Settings().app_env == "production"


@pytest.mark.parametrize("limite,tope,esperado,advierte", [
    # Ronda 3 (HU3-35): el piso es RATE_LIMIT_MESSAGES + 4 (antes + 1, y con los hilos ocupados se descartaba la
    # petición de asesor que el aviso de pausa deja pasar). Ronda 4: + 6, porque la baja y la orden de cancelar
    # también pasan el límite una vez por ventana.
    ("20", "5", 26, True), ("20", "25", 26, True), ("50", "25", 56, True), ("20", "21", 26, True),
    ("20", "26", 26, False), ("20", "30", 30, False),
])
def test_tope_de_pendientes_al_menos_limite_mas_uno(entorno, limite: str, tope: str, esperado: int,
                                                    advierte: bool) -> None:
    s = entorno(APP_ENV="production", RATE_LIMIT_MESSAGES=limite, INBOUND_MAX_PENDING_PER_CONTACT=tope)
    assert s.inbound_max_pending_per_contact == esperado == s.effective_max_pending
    assert any("INBOUND_MAX_PENDING_PER_CONTACT" in w for w in s.config_warnings) is advierte


@pytest.mark.parametrize("var,defecto", [("ANTHROPIC_TIMEOUT_S", 20.0), ("ANTHROPIC_SCRIPT_TIMEOUT_S", 600.0)])
@pytest.mark.parametrize("valor", ["inf", "-inf", "nan", "1e308", "1e9", "3600.5", "0", "-1", "abc"])
def test_timeouts_no_finitos_o_enormes_usan_el_defecto(entorno, var: str, defecto: float, valor: str) -> None:
    """anthropic-sdk-8: 'inf' o '1e308' dejaban el agente en modo KB local para siempre (OverflowError en httpx)."""
    s = entorno(APP_ENV="production", **{var: valor})
    assert getattr(s, var.lower()) == defecto
    assert any(var in w for w in s.config_warnings)


@pytest.mark.parametrize("valor,esperado", [("60.5", 60.5), ("1e2", 100.0), ("3600", 3600.0), (" 45 ", 45.0)])
def test_timeouts_validos(entorno, valor: str, esperado: float) -> None:
    s = entorno(APP_ENV="production", ANTHROPIC_TIMEOUT_S=valor)
    assert s.anthropic_timeout_s == esperado and not any("TIMEOUT" in w for w in s.config_warnings)


@pytest.mark.parametrize("valor", ["0", "0.0", "0.00", "00", "-0", " 0 "])
def test_cooldown_cero_en_cualquier_escritura_lo_desactiva(entorno, valor: str) -> None:
    s = entorno(APP_ENV="production", ANTHROPIC_COOLDOWN_S=valor)
    assert s.anthropic_cooldown_s == 0.0 and not any("COOLDOWN" in w for w in s.config_warnings)


@pytest.mark.parametrize("valor,esperado,advierte", [
    ("15", 15.0, False), ("-1", 30.0, True), ("abc", 30.0, True), ("inf", 30.0, True), ("", 30.0, False),
])
def test_cooldown_otros_valores(entorno, valor: str, esperado: float, advierte: bool) -> None:
    s = entorno(APP_ENV="production", ANTHROPIC_COOLDOWN_S=valor)
    assert s.anthropic_cooldown_s == esperado
    assert any("COOLDOWN" in w for w in s.config_warnings) is advierte


def test_effort_vacio_usa_el_defecto_sin_advertencia(entorno) -> None:
    s = entorno(APP_ENV="production", ANTHROPIC_EFFORT="", ANTHROPIC_SCRIPT_EFFORT="")
    assert s.anthropic_effort == "low" and s.anthropic_script_effort == "medium"
    assert not any("EFFORT" in w for w in s.config_warnings)


def test_env_example_declara_desarrollo_explicito() -> None:
    lineas = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert "APP_ENV=development" in lineas


# =============================================================================================== /docs y /health
@pytest.mark.parametrize("env", ["staging", "prd", "live", "", "production"])
def test_docs_y_openapi_fallan_cerrado(make_container, env: str) -> None:
    """H21: cualquier APP_ENV que no sea de desarrollo oculta /docs y /openapi.json y reduce /health."""
    client = TestClient(create_app(make_container(app_env=env, whatsapp_app_secret=SECRET)))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("env", ["development", "test", "local"])
def test_docs_en_desarrollo(make_container, env: str) -> None:
    client = TestClient(create_app(make_container(app_env=env)))
    assert client.get("/docs").status_code == 200 and client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize("env", ["development", "production", "staging"])
@pytest.mark.parametrize("host,local", [("127.0.0.1", True), ("::1", True), ("::ffff:127.0.0.1", True),
                                        ("127.0.0.2", True), ("10.0.0.1", False), ("203.0.113.7", False),
                                        ("testclient", False)])
def test_config_de_health_solo_desde_loopback(make_container, env: str, host: str, local: bool) -> None:
    client = TestClient(create_app(make_container(app_env=env, whatsapp_app_secret=SECRET)), client=(host, 50000))
    body = client.get("/health").json()
    assert ("config" in body) is local
    assert is_loopback(host) is local


# =============================================================================================== scripts
def _git() -> str | None:
    return shutil.which("git")


@pytest.mark.skipif(_git() is None, reason="sin git")
def test_gitignore_cubre_bases_avisos_y_env_en_cualquier_ruta() -> None:
    """H35: antes, chat.db, chat.db-wal, notificaciones_cli/ fuera de data/ y .env.local quedaban sin ignorar."""
    repo = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if repo.returncode != 0:
        pytest.skip("el proyecto no está en un repositorio git")
    ignorados = ["chat.db", "leads.db", "chat.db-wal", "chat.db-shm", "chat.db-journal", "otra/carpeta/x.db",
                 "notificaciones_cli/lead_RAM-000001.md", "x/notificaciones/asesor_1.md", ".env", ".env.local",
                 ".env.production", "output/leads.csv", "data/leads.db", "data/notificaciones/lead_RAM-000001.md"]
    versionados = [".env.example", "data/knowledge_base.json", "app/notifications.py", "tests/test_notifications.py"]
    for rel in ignorados + versionados:
        r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "--no-index", str(ROOT / rel)])
        assert (r.returncode == 0) is (rel in ignorados), rel


@pytest.mark.skipif(_git() is None, reason="sin git")
def test_consola_advierte_si_la_base_queda_sin_ignorar(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from scripts import test_chat_cli

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    expuestos = test_chat_cli.warn_if_unignored(repo / "chat.db", repo / "notificaciones_cli")
    assert expuestos == [repo / "chat.db", repo / "notificaciones_cli" / "lead_RAM-000001.md"]
    assert "AVISO" in capsys.readouterr().err
    (repo / ".gitignore").write_text("*.db\n**/notificaciones*/\n", encoding="utf-8")
    assert test_chat_cli.warn_if_unignored(repo / "chat.db", repo / "notificaciones_cli") == []
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    assert test_chat_cli.warn_if_unignored(fuera / "chat.db", fuera / "notificaciones_cli") == []


def _cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    from scripts import test_chat_cli

    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("APP_ENV", "development")
    assert test_chat_cli.main(["--offline", "--db", str(tmp_path / "chat.db"), *args]) == 0


def test_consola_no_dice_lead_registrado_con_un_duplicado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    """H45: al repetir la demo en 24 h, el agente reconoce el duplicado; la consola ya no dice 'Lead registrado'."""
    _cli(tmp_path, monkeypatch, "--demo")
    primera = capsys.readouterr().out
    assert ">> Lead registrado RAM-000001" in primera and "duplicada" not in primera
    _cli(tmp_path, monkeypatch, "--demo")
    segunda = capsys.readouterr().out
    assert ">> Lead registrado" not in segunda
    assert ">> Solicitud ya registrada con folio RAM-000001 (duplicada)" in segunda
    assert [p.name for p in (tmp_path / "notificaciones_cli").iterdir()] == ["lead_RAM-000001.md"]


def test_consola_debug_muestra_los_datos_capturados(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    """H47: --debug muestra los datos capturados (antes solo origen y etapa)."""
    _cli(tmp_path, monkeypatch, "--debug", "--mensajes", "Quiero cotizar 40 ONT Huawei HG8245H")
    out = capsys.readouterr().out
    assert "[datos capturados:" in out and "Cantidad: 40" in out and "Huawei HG8245H" in out
    _cli(tmp_path, monkeypatch, "--mensajes", "Quiero cotizar 40 ONT Huawei HG8245H")
    assert "[datos capturados:" not in capsys.readouterr().out


def test_ver_leads_csv_relativo_va_a_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """H35: '--csv leads.csv' se escribía en el directorio actual (la raíz del repositorio del curso no ignora CSV)."""
    from app.db import Database
    from scripts import ver_leads

    monkeypatch.setattr(ver_leads, "ROOT", tmp_path / "proyecto")
    monkeypatch.setattr(ver_leads, "OUTPUT_DIR", tmp_path / "proyecto" / "output")
    salida = tmp_path / "proyecto" / "output"
    assert ver_leads.csv_destination(Path("leads.csv")) == salida / "leads.csv"
    assert ver_leads.csv_destination(Path("marzo/leads.csv")) == salida / "marzo" / "leads.csv"
    assert ver_leads.csv_destination(Path("output/leads.csv")) == salida / "leads.csv"
    assert ver_leads.csv_destination(tmp_path / "abs.csv") == tmp_path / "abs.csv"
    db = Database(tmp_path / "leads.db")
    db.insert_lead({"channel": "landing", "contact_id": "525550000000", "phone": "525550000000", "contact_name": "Ana",
                    "equipment_type": "ONT", "brand_model": "Huawei HG8245H", "model_confirmed": False,
                    "quantity": 3, "symptoms": "No encienden", "location": "Toluca", "campaign_code": None,
                    "campaign_known": False})
    monkeypatch.chdir(tmp_path)
    assert ver_leads.main(["--db", str(tmp_path / "leads.db"), "--csv", "leads.csv"]) == 0
    assert (salida / "leads.csv").exists() and not (tmp_path / "leads.csv").exists()
