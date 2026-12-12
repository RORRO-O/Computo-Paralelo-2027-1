"""Correcciones de la revisión adversarial en el webhook: firma que falla cerrado, cargas malformadas, tipos de
mensaje, número de ventas, despachador con pool propio y producción sin /openapi.json ni detalle en /health."""
from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents.whatsapp_qualifier import InboundDispatcher, InboundMessage, parse_webhook, process_inbound
from app.llm import FakeLLM
from app.main import create_app
from tests.conftest import Recorder, agent_turn
from tests.test_webhook import PNID, SECRET, payload, post, signed, text_msg


@pytest.fixture
def wa() -> Recorder:
    return Recorder()


@pytest.fixture
def client(make_container, wa: Recorder) -> TestClient:
    c = make_container(whatsapp=wa, whatsapp_token="token-de-prueba", phone_number_id=PNID,
                       whatsapp_verify_token="verifica-123", whatsapp_app_secret=SECRET,
                       sales_whatsapp_to="+52 55 9999 0000")
    return TestClient(create_app(c))


# ----------------------------------------------------------------------------------------------- firma
@pytest.mark.parametrize("env", ["staging", "produccion-mx", "prod ", "qa"])
def test_sin_app_secret_solo_se_acepta_en_desarrollo(make_container, env: str) -> None:
    c = make_container(app_env=env)
    r = TestClient(create_app(c)).post("/webhook/whatsapp", json=payload([text_msg("Hola")]))
    assert r.status_code == 503


def test_en_desarrollo_sin_firma_se_acepta_con_advertencia(make_container, caplog) -> None:
    c = make_container(app_env="development")
    r = TestClient(create_app(c)).post("/webhook/whatsapp", json=payload([text_msg("Hola")]))
    assert r.status_code == 200 and "SIN verificar la firma" in caplog.text


@pytest.mark.parametrize("token", ["verificá", "ñ" * 20, "​"])
def test_verify_token_no_ascii_da_403_no_500(client: TestClient, token: str) -> None:
    r = client.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": token,
                                                "hub.challenge": "1"})
    assert r.status_code == 403


def test_firma_no_ascii_da_403_no_500(client: TestClient) -> None:
    raw = json.dumps(payload([text_msg("Hola")])).encode()
    r = client.post("/webhook/whatsapp", content=raw,
                    headers={"X-Hub-Signature-256": "sha256=ñññ".encode("utf-8"),
                             "Content-Type": "application/json"})
    assert r.status_code == 403


# ----------------------------------------------------------------------------------------------- cargas malformadas
@pytest.mark.parametrize("data", [
    {"object": "whatsapp_business_account", "entry": "no-es-lista"},
    {"object": "whatsapp_business_account", "entry": [{"changes": {"field": "messages"}}]},
    {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": []}]}]},
    {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "messages": [{"id": 5, "from": ["x"], "type": "text", "text": ["hola"]}], "contacts": "x",
        "statuses": [1, None]}}]}]},
    [1, 2, 3],
    "texto",
])
def test_carga_con_tipos_inesperados_no_da_500(client: TestClient, wa: Recorder, data: Any) -> None:
    raw = json.dumps(data).encode()
    r = client.post("/webhook/whatsapp", content=raw, headers=signed(raw))
    assert r.status_code == 200


@pytest.mark.parametrize("raw", [b"\xff\xfe\x00", b"[" * 100000])
def test_bytes_invalidos_o_anidacion_profunda_dan_400(client: TestClient, raw: bytes) -> None:
    assert client.post("/webhook/whatsapp", content=raw, headers=signed(raw)).status_code == 400


# ----------------------------------------------------------------------------------------------- tipos de mensaje
@pytest.mark.parametrize("mtype,extra", [
    ("reaction", {"reaction": {"message_id": "wamid.X", "emoji": "👍"}}),
    ("system", {"system": {"body": "cambió de número"}}),
    ("unsupported", {"errors": [{"code": 131051}]}),
    ("request_welcome", {}),
])
def test_tipos_que_no_se_responden(client: TestClient, wa: Recorder, mtype: str, extra: dict[str, Any]) -> None:
    m = {"from": "5215512345678", "id": f"wamid.{mtype}", "timestamp": "1", "type": mtype, **extra}
    post(client, payload([m]))
    assert wa.sent_texts() == []


def test_foto_con_pie_se_lee_como_texto(client: TestClient, wa: Recorder) -> None:
    img = {"from": "5215512345678", "id": "wamid.CAP", "timestamp": "1", "type": "image",
           "image": {"id": "999", "caption": "¿Dónde están ubicados?"}}
    post(client, payload([img]))
    assert "La Raza" in wa.sent_texts()[0]


def test_ubicacion_se_lee_como_texto() -> None:
    m = {"from": "5215512345678", "id": "wamid.LOC", "type": "location",
         "location": {"latitude": 25.6, "longitude": -100.3, "name": "Bodega Norte", "address": "Monterrey, N.L."}}
    ev = parse_webhook(payload([m]), PNID)[0]
    assert ev.text == "Bodega Norte, Monterrey, N.L."


def test_rafaga_de_fotos_por_webhook_responde_una_vez(client: TestClient, wa: Recorder) -> None:
    fotos = [{"from": "5215512345678", "id": f"wamid.F{i}", "timestamp": "1", "type": "image",
              "image": {"id": str(i)}} for i in range(5)]
    post(client, payload(fotos))
    assert len(wa.sent_texts()) == 1


@pytest.mark.parametrize("numero", ["5215599990000", "525599990000"])
def test_el_numero_de_ventas_no_es_prospecto(client: TestClient, wa: Recorder, numero: str) -> None:
    post(client, payload([text_msg("Ok, lo atiendo", mid=f"wamid.V{numero}", sender=numero)]))
    assert wa.sent_texts() == []
    assert client.app.state.container.db.get_conversation(numero, "whatsapp").is_new


def test_error_al_marcar_como_leido_no_impide_responder(make_container, monkeypatch) -> None:
    wa = Recorder()
    c = make_container(whatsapp=wa, whatsapp_token="t", phone_number_id=PNID)

    def revienta(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("falla de red")

    monkeypatch.setattr(c.whatsapp, "mark_as_read", revienta)
    ev = InboundMessage("wamid.R1", "5215512345678", None, "text", "¿Dónde están ubicados?", None)
    process_inbound(c, ev)
    assert wa.sent_texts()  # se respondió algo (la respuesta o el aviso de error), nunca silencio


def test_error_interno_envia_aviso_sin_prometer_revision(make_container, monkeypatch) -> None:
    wa = Recorder()
    c = make_container(whatsapp=wa, whatsapp_token="t", phone_number_id=PNID)

    def revienta(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(c.agent, "handle_message", revienta)
    process_inbound(c, InboundMessage("wamid.R2", "5215512345678", None, "text", "Hola", None))
    texto = wa.sent_texts()[-1]
    assert "problema técnico" in texto and "revisará" not in texto


# ----------------------------------------------------------------------------------------------- despachador
def _ev(sender: str, i: int) -> InboundMessage:
    return InboundMessage(f"wamid.{sender}.{i}", sender, None, "text", f"m{i}", None)


def test_despachador_respeta_el_orden_por_contacto_y_paraleliza_entre_contactos() -> None:
    hechos: list[tuple[str, int, str]] = []
    activos: set[str] = set()
    max_simultaneos = 0
    lock = threading.Lock()

    def handler(ev: InboundMessage, _limited: Any) -> None:
        nonlocal max_simultaneos
        with lock:
            assert ev.sender not in activos  # nunca dos mensajes del mismo contacto a la vez
            activos.add(ev.sender)
            max_simultaneos = max(max_simultaneos, len(activos))
        time.sleep(0.02)
        with lock:
            activos.discard(ev.sender)
            hechos.append((ev.sender, int(ev.text[1:]), threading.current_thread().name))

    d = InboundDispatcher(handler, workers=3, max_pending_per_contact=50)
    for i in range(10):
        for who in ("a", "b", "c"):
            d.submit(_ev(who, i))
    assert d.wait_idle(10)
    d.shutdown()
    for who in ("a", "b", "c"):
        assert [i for w, i, _ in hechos if w == who] == list(range(10))
    assert max_simultaneos >= 2


def test_despachador_descarta_lo_que_excede_la_cola_del_contacto() -> None:
    gate = threading.Event()
    d = InboundDispatcher(lambda ev, _l: gate.wait(5), workers=1, max_pending_per_contact=3)
    aceptados = [d.submit(_ev("a", i)) for i in range(10)]
    gate.set()
    assert d.wait_idle(10)
    d.shutdown()
    assert aceptados.count(True) <= 4 and aceptados.count(False) >= 6


def test_una_rafaga_no_congela_health_ni_la_landing(make_container) -> None:
    lento = FakeLLM(lambda s, u, schema: (time.sleep(0.5), agent_turn("Gracias.", intent="otro"))[1])
    c = make_container(llm=lento, whatsapp_token="t", phone_number_id=PNID, whatsapp_app_secret=SECRET,
                       inbound_workers=2)
    client = TestClient(create_app(c))
    with client:
        post(client, payload([text_msg(f"hola {i}", mid=f"wamid.Q{i}", sender=f"52155000000{i:02d}")
                              for i in range(40)]))
        t0 = time.monotonic()
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200
        assert time.monotonic() - t0 < 2
        c.dispatcher.shutdown(wait=False)


# ----------------------------------------------------------------------------------------------- producción
def test_produccion_sin_openapi_ni_detalle_en_health(make_container) -> None:
    c = make_container(app_env="production", whatsapp_app_secret=SECRET)
    client = TestClient(create_app(c))
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404
    assert client.get("/health").json() == {"status": "ok"}


def test_desarrollo_conserva_el_detalle_en_health(make_container) -> None:
    """En desarrollo, el estado de la KB se ve desde fuera; la configuración (firma, canales, advertencias) solo
    desde el propio servidor, en cualquier entorno."""
    app = create_app(make_container())
    local = TestClient(app, client=("127.0.0.1", 50000)).get("/health").json()
    assert "config" in local and "kb" in local
    remoto = TestClient(app).get("/health").json()
    assert "kb" in remoto and "config" not in remoto
