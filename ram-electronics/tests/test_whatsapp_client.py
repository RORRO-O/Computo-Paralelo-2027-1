"""Cliente de la Cloud API: firma en bytes (sin 500 con caracteres no ASCII), toda respuesta no 2xx es error,
cuerpos que no son JSON no escapan como JSONDecodeError, marcar como leído nunca lanza y el modo simulado no
escribe el contenido de los mensajes en el log."""
from __future__ import annotations

import hashlib
import hmac
import logging
from pathlib import Path

import httpx
import pytest

from app.integrations.whatsapp_client import (WhatsAppAPIError, WhatsAppClient, is_bsuid, mask, tokens_equal,
                                              verify_signature)
from tests.conftest import Recorder, make_settings

BODY = b'{"object":"whatsapp_business_account","entry":[]}'
GOOD = "sha256=" + hmac.new(b"secreto", BODY, hashlib.sha256).hexdigest()


def client(tmp_path: Path, handler=None, enabled: bool = True) -> tuple[WhatsAppClient, Recorder]:
    rec = Recorder(handler)
    settings = make_settings(tmp_path, whatsapp_token="tok" if enabled else "", phone_number_id="123")
    return WhatsAppClient(settings, http=rec.client()), rec


# ----------------------------------------------------------------------------------------------- firma
@pytest.mark.parametrize("header, esperado", [
    (GOOD, True),
    (f"  {GOOD} ", True),
    (GOOD.replace("sha256=", "SHA256="), False),
    ("sha256=" + GOOD.split("=", 1)[1].upper(), False),
    ("sha256=\xe9\xe9", False),       # no ASCII (Starlette decodifica cabeceras como latin-1): antes, TypeError → 500
    ("sha256=ñ" + "0" * 63, False),
    ("sha256=", False),
    ("", False),
    (None, False),
])
def test_verify_signature(header: str | None, esperado: bool) -> None:
    assert verify_signature("secreto", BODY, header) is esperado
    assert verify_signature("", BODY, header) is False


def test_tokens_equal_acepta_cualquier_caracter() -> None:
    assert tokens_equal("é-token", "é-token") and not tokens_equal("é", "e") and not tokens_equal("", "")
    assert not tokens_equal(None, "x") and not tokens_equal("x\udcff", "x")


def test_webhook_con_firma_no_ascii_es_403(make_container) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    c = make_container(whatsapp_app_secret="secreto", whatsapp_verify_token="token")
    api = TestClient(create_app(c))
    r = api.post("/webhook/whatsapp", content=BODY, headers={"X-Hub-Signature-256": "sha256=\xe9".encode("latin-1"),
                                                             "Content-Type": "application/json"})
    assert r.status_code == 403


# ----------------------------------------------------------------------------------------------- envíos
@pytest.mark.parametrize("handler", [
    lambda req: httpx.Response(301, headers={"Location": "http://graph.example"}),
    lambda req: httpx.Response(302),
    lambda req: httpx.Response(400, json={"error": {"code": 131047, "message": "fuera de la ventana"}}),
    lambda req: httpx.Response(500, text="error"),
    lambda req: httpx.Response(200, text="<html>portal cautivo</html>"),
    lambda req: httpx.Response(200, json=["no", "es", "objeto"]),
])
def test_respuestas_no_utilizables_son_error(tmp_path: Path, handler) -> None:
    wa, _ = client(tmp_path, handler)
    with pytest.raises(WhatsAppAPIError):
        wa.send_text("5215512345678", "hola")
    assert issubclass(WhatsAppAPIError, httpx.HTTPError)  # quien ya atrapaba httpx.HTTPError lo sigue atrapando


def test_envio_correcto(tmp_path: Path) -> None:
    wa, rec = client(tmp_path)
    out = wa.send_text("5215512345678", "hola")
    assert out["results"][0]["messages"][0]["id"] == "wamid.salida"
    assert rec.json_bodies()[0]["to"] == "5215512345678"


def test_bsuid_va_en_recipient(tmp_path: Path) -> None:
    wa, rec = client(tmp_path)
    wa.send_text("MX.1349120865530", "hola")
    body = rec.json_bodies()[0]
    assert body["recipient"] == "MX.1349120865530" and "to" not in body
    assert is_bsuid("MX.1349120865530") and not is_bsuid("5215512345678") and not is_bsuid("")


@pytest.mark.parametrize("handler", [
    lambda req: httpx.Response(301),
    lambda req: httpx.Response(500),
    lambda req: httpx.Response(200, text="no json"),
    lambda req: (_ for _ in ()).throw(httpx.ConnectError("sin red")),
    lambda req: (_ for _ in ()).throw(RuntimeError("cualquier otra cosa")),
])
def test_mark_as_read_nunca_lanza(tmp_path: Path, handler) -> None:
    wa, rec = client(tmp_path, handler)
    wa.mark_as_read("wamid.X")  # no debe lanzar
    assert len(rec.requests) == 1


def test_modo_simulado_no_registra_el_contenido(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.integrations.whatsapp_client")
    wa, rec = client(tmp_path, enabled=False)
    out = wa.send_text("5215512345678", "Tu folio es RAM-000001, Ana Pérez, Monterrey")
    assert out["results"][0]["simulated"] is True and rec.requests == []
    assert "*********5678" in caplog.text and "Ana" not in caplog.text and "5215512345678" not in caplog.text
    assert mask("5215512345678") == "*********5678"
