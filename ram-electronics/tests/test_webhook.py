"""Webhook de WhatsApp Business Cloud API: verificación GET, firma X-Hub-Signature-256, deduplicación, tipos de
mensaje, BSUID y forma exacta de los envíos a Graph API (con transporte HTTP simulado)."""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.integrations.whatsapp_client import split_message, verify_signature
from app.main import create_app
from tests.conftest import Recorder

SECRET = "secreto-de-prueba"
PNID = "106540352242922"


def payload(messages: list[dict[str, Any]] | None = None, statuses: list[dict[str, Any]] | None = None,
            pnid: str = PNID, contacts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {"messaging_product": "whatsapp",
                             "metadata": {"display_phone_number": "15550783881", "phone_number_id": pnid}}
    if messages is not None:
        value["contacts"] = contacts if contacts is not None else [
            {"profile": {"name": "Prueba"}, "wa_id": "5215512345678", "user_id": "MX.1349120865530"}]
        value["messages"] = messages
    if statuses is not None:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "102290129340398", "changes": [{"field": "messages", "value": value}]}]}


def text_msg(body: str, mid: str = "wamid.A1", sender: str | None = "5215512345678") -> dict[str, Any]:
    m: dict[str, Any] = {"from_user_id": "MX.1349120865530", "id": mid, "timestamp": "1765290000", "type": "text",
                         "text": {"body": body}}
    if sender:
        m["from"] = sender
    return m


def signed(body: bytes, secret: str = SECRET) -> dict[str, str]:
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}


@pytest.fixture
def wa() -> Recorder:
    return Recorder()


@pytest.fixture
def client(make_container, wa: Recorder) -> TestClient:
    c = make_container(whatsapp=wa, whatsapp_token="token-de-prueba", phone_number_id=PNID,
                       whatsapp_verify_token="verifica-123", whatsapp_app_secret=SECRET)
    return TestClient(create_app(c))


def post(client: TestClient, data: dict[str, Any], secret: str = SECRET):
    raw = json.dumps(data).encode()
    return client.post("/webhook/whatsapp", content=raw, headers=signed(raw, secret))


# ----------------------------------------------------------------------------------------------- verificación
def test_verificacion_get_devuelve_el_challenge_en_texto(client: TestClient) -> None:
    r = client.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "verifica-123",
                                                "hub.challenge": "1158201444"})
    assert r.status_code == 200 and r.text == "1158201444"
    assert r.headers["content-type"].startswith("text/plain")


@pytest.mark.parametrize("params", [
    {"hub.mode": "subscribe", "hub.verify_token": "otro", "hub.challenge": "1"},
    {"hub.mode": "unsubscribe", "hub.verify_token": "verifica-123", "hub.challenge": "1"},
    {},
])
def test_verificacion_get_rechaza(client: TestClient, params: dict[str, str]) -> None:
    assert client.get("/webhook/whatsapp", params=params).status_code == 403


# ----------------------------------------------------------------------------------------------- firma
def test_firma_invalida_se_rechaza_y_no_responde(client: TestClient, wa: Recorder) -> None:
    r = post(client, payload([text_msg("Hola")]), secret="otro-secreto")
    assert r.status_code == 403 and wa.requests == []
    raw = json.dumps(payload([text_msg("Hola")])).encode()
    assert client.post("/webhook/whatsapp", content=raw).status_code == 403  # sin header


def test_produccion_sin_app_secret_rechaza(make_container) -> None:
    c = make_container(app_env="production", whatsapp_verify_token="v")
    r = TestClient(create_app(c)).post("/webhook/whatsapp", json=payload([text_msg("Hola")]))
    assert r.status_code == 503


def test_json_invalido(client: TestClient) -> None:
    raw = b"esto no es json"
    assert client.post("/webhook/whatsapp", content=raw, headers=signed(raw)).status_code == 400


def test_verify_signature_unitario() -> None:
    body = b'{"a":1}'
    good = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert verify_signature("s", body, good)
    assert not verify_signature("s", body + b" ", good)
    assert not verify_signature("s", body, good.replace("sha256=", "sha1="))
    assert not verify_signature("", body, good)


# ----------------------------------------------------------------------------------------------- mensajes
def test_texto_se_responde_por_graph_api(client: TestClient, wa: Recorder) -> None:
    r = post(client, payload([text_msg("¿Dónde están ubicados?")]))
    assert r.status_code == 200 and r.json() == {"status": "ok", "received": 1}
    bodies = wa.json_bodies()
    assert bodies[0] == {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.A1",
                         "typing_indicator": {"type": "text"}}
    envio = bodies[1]
    assert envio["to"] == "5215512345678" and envio["type"] == "text" and envio["recipient_type"] == "individual"
    assert "La Raza" in envio["text"]["body"]
    req = wa.requests[1]
    assert req.url.path == f"/v27.0/{PNID}/messages"
    assert req.headers["Authorization"] == "Bearer token-de-prueba"


def test_mensaje_duplicado_se_procesa_una_vez(client: TestClient, wa: Recorder) -> None:
    data = payload([text_msg("Hola", mid="wamid.DUP")])
    post(client, data)
    post(client, data)  # Meta reintenta
    assert len(wa.sent_texts()) == 1


def test_estados_se_ignoran(client: TestClient, wa: Recorder) -> None:
    statuses = [{"id": "wamid.S", "status": "delivered", "timestamp": "1", "recipient_id": "5215512345678"},
                {"id": "wamid.F", "status": "failed", "timestamp": "2", "recipient_id": "5215512345678",
                 "errors": [{"code": 131047, "title": "Re-engagement message"}]}]
    r = post(client, payload(statuses=statuses))
    assert r.json()["received"] == 0 and wa.requests == []


def test_otro_numero_de_negocio_se_ignora(client: TestClient, wa: Recorder) -> None:
    r = post(client, payload([text_msg("Hola")], pnid="999"))
    assert r.json()["received"] == 0 and wa.requests == []


def test_imagen_recibe_respuesta_de_cortesia(client: TestClient, wa: Recorder) -> None:
    img = {"from": "5215512345678", "id": "wamid.IMG", "timestamp": "1", "type": "image",
           "image": {"id": "123", "mime_type": "image/jpeg"}}
    post(client, payload([img]))
    assert "solo puedo leer mensajes de texto" in wa.sent_texts()[0]


def test_respuesta_de_boton_se_lee_como_texto(client: TestClient, wa: Recorder) -> None:
    btn = {"from": "5215512345678", "id": "wamid.BTN", "timestamp": "1", "type": "interactive",
           "interactive": {"type": "button_reply", "button_reply": {"id": "asesor", "title": "Hablar con un asesor"}}}
    post(client, payload([btn]))
    assert "Avisé a un asesor" in wa.sent_texts()[0]


def test_usuario_sin_telefono_se_responde_por_bsuid(client: TestClient, wa: Recorder) -> None:
    contacts = [{"profile": {"name": "Prueba", "username": "prueba"}, "user_id": "MX.1349120865530"}]
    post(client, payload([text_msg("Hola", mid="wamid.B1", sender=None)], contacts=contacts))
    envio = [b for b in wa.json_bodies() if b.get("type") == "text"][0]
    assert envio["recipient"] == "MX.1349120865530" and "to" not in envio


def test_campana_desde_el_primer_mensaje(client: TestClient) -> None:
    post(client, payload([text_msg("Hola, vengo del video OLT-01", mid="wamid.C1")]))
    conv = client.app.state.container.db.get_conversation("5215512345678", "whatsapp")
    assert conv.campaign_code == "OLT-01"


def test_error_de_graph_api_no_rompe_el_webhook(make_container) -> None:
    falla = Recorder(lambda req: __import__("httpx").Response(400, json={"error": {"message": "bad", "code": 100}}))
    c = make_container(whatsapp=falla, whatsapp_token="t", phone_number_id=PNID, whatsapp_app_secret=SECRET)
    r = post(TestClient(create_app(c)), payload([text_msg("Hola", mid="wamid.E1")]))
    assert r.status_code == 200


def test_split_message_respeta_el_limite() -> None:
    partes = split_message("línea\n" * 2000, limit=4096)
    assert all(len(p) <= 4096 for p in partes) and len(partes) >= 3
