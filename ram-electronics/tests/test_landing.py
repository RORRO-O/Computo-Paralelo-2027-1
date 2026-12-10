"""Landing B2B: página sin marcadores, datos públicos, formulario que guarda leads, honeypot y límite por IP."""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.routers import landing


@pytest.fixture(autouse=True)
def _limpia_limite() -> None:
    landing._form_hits.clear()


@pytest.fixture
def client(make_container) -> TestClient:
    return TestClient(create_app(make_container(anthropic_api_key="sk-ant-secreto-que-no-debe-salir")))


def lead(**cambios: Any) -> dict[str, Any]:
    base = {"contact_name": "Ana Pérez", "company": "Fibra Norte", "phone": "55 1234 5678",
            "email": "ana@example.com", "equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 150,
            "symptoms": "No encienden", "location": "Toluca, Estado de México", "campaign_code": "ONT-02",
            "privacy_consent": True, "marketing_opt_in": False, "website": None}
    base.update(cambios)
    return base


def test_index_sin_marcadores(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "[COMPLETAR_" not in r.text
    assert "Solicita tu cotización" in r.text and "wa.me" in r.text and "tailwindcss" in r.text
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_public_info_sin_marcadores(client: TestClient) -> None:
    r = client.get("/api/public-info")
    data = r.json()
    assert "[COMPLETAR_" not in json.dumps(data, ensure_ascii=False)
    assert data["company"]["name"] == "RAM Electronics"
    assert {"OLT", "ONT", "STB"} == set(data["equipment_types"])
    assert len(data["faqs"]) == 10 and "OLT-01" in data["campaign_codes"]
    assert data["contact"]["whatsapp_number"] is None  # pendiente en la KB: la landing cae al formulario


def test_formulario_guarda_el_lead_y_notifica(client: TestClient) -> None:
    r = client.post("/api/leads", json=lead())
    assert r.status_code == 200
    folio = r.json()["folio"]
    assert folio == "RAM-000001"
    c = client.app.state.container
    guardado = c.db.list_leads(1)[0]
    assert guardado["channel"] == "landing" and guardado["campaign_code"] == "ONT-02"
    assert guardado["quantity"] == 150 and guardado["contact_id"] == "5512345678"
    consentimiento = json.loads(guardado["consent_json"])
    assert consentimiento["aviso_privacidad_aceptado"] is True and consentimiento["informacion_comercial"] is False
    assert (c.settings.notifications_dir / f"lead_{folio}.md").exists()


@pytest.mark.parametrize("cambio", [
    {"privacy_consent": False},
    {"phone": "123"},
    {"email": "no-es-correo"},
    {"equipment_type": "Router"},
    {"quantity": 0},
    {"brand_model": ""},
])
def test_formulario_valida(client: TestClient, cambio: dict[str, Any]) -> None:
    assert client.post("/api/leads", json=lead(**cambio)).status_code == 422
    assert client.app.state.container.db.list_leads() == []


def test_honeypot_no_guarda(client: TestClient) -> None:
    r = client.post("/api/leads", json=lead(website="http://spam.example"))
    assert r.status_code == 200 and r.json()["folio"] is None
    assert client.app.state.container.db.list_leads() == []


def test_limite_por_ip(client: TestClient) -> None:
    codigos = [client.post("/api/leads", json=lead()).status_code for _ in range(6)]
    assert codigos[:5] == [200] * 5 and codigos[5] == 429


def test_health_no_expone_secretos(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert "sk-ant" not in r.text
    assert r.json()["kb"]["modelos_confirmados"] == 0
