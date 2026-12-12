"""Ronda 5, correcciones del integrador fuera de las áreas de los grupos.

- La baja por WhatsApp cancela también la solicitud que el mismo número dejó en el formulario. WhatsApp manda el wa_id
  de muchos celulares de México como 521 + 10 dígitos, y el formulario lo guarda como 52 + 10 dígitos
  (normalize_phone). Antes, la solicitud del formulario quedaba 'nuevo' y el aviso de baja no la nombraba."""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db import contact_keys
from app.main import create_app
from app.routers import landing
from tests.conftest import Recorder


@pytest.fixture(autouse=True)
def _limpia_limite() -> None:
    landing._form_hits.clear()


def _formulario(cli: TestClient, phone: str = "55 1234 5678") -> str:
    r = cli.post("/api/leads", json={"contact_name": "Ana Pérez", "phone": phone, "equipment_type": "ONT",
                                     "brand_model": "Huawei HG8245H", "quantity": 40, "symptoms": "no encienden",
                                     "location": "Puebla, Puebla", "privacy_consent": True})
    assert r.status_code == 200
    return str(r.json()["folio"])


@pytest.mark.parametrize("wa_id", ["5215512345678", "525512345678"])
def test_la_baja_por_whatsapp_cancela_la_solicitud_del_formulario(make_container: Any, wa_id: str) -> None:
    avisos = Recorder()
    c = make_container(notify=avisos, notify_webhook_url="https://hooks.example.com/ram")
    cli = TestClient(create_app(c), client=("198.51.100.9", 1))
    folio_form = _formulario(cli)
    c.agent.handle_message(wa_id, "Hola, ya les dejé mis datos en su página", profile_name="Ana")
    rep = c.agent.handle_message(wa_id, "Ya no me contacten por favor", profile_name="Ana")
    assert [ld["status"] for ld in c.db.list_leads()] == ["cancelado_por_cliente"]
    assert folio_form in rep.text
    baja = [b for b in avisos.json_bodies() if b.get("event") == "opt_out"]
    assert baja and folio_form in baja[0]["text"]


def test_el_formulario_cuenta_entre_los_folios_conocidos_del_contacto(make_container: Any) -> None:
    c = make_container()
    cli = TestClient(create_app(c), client=("198.51.100.10", 1))
    folio_form = _formulario(cli)
    assert c.db.contact_folios("5215512345678") == [folio_form]
    assert c.db.contact_folios("525512345678") == [folio_form]


@pytest.mark.parametrize("contact_id,esperado", [
    ("5215512345678", ("5215512345678", "525512345678")),
    ("525512345678", ("525512345678", "5215512345678")),
    ("15551234567", ("15551234567",)),       # otro país: sin equivalencia
    ("52155123456789", ("52155123456789",)),  # un dígito de más
    ("US.1234567890", ("US.1234567890",)),    # BSUID
    ("", ("",)),
])
def test_formas_equivalentes_del_numero(contact_id: str, esperado: tuple[str, ...]) -> None:
    assert contact_keys(contact_id) == esperado
