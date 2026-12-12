"""Landing B2B: página sin marcadores, datos públicos, formulario que guarda leads, honeypot y límite por IP;
validación estricta (cantidad entera, teléfono normalizado a E.164 por cantidad de dígitos, sin controles de dirección
ni de control; los caracteres de formato invisibles inofensivos se quitan en silencio)."""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.routers import landing
from tests.conftest import KB_PATH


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
    # El teléfono nacional de 10 dígitos se guarda en E.164 (sin '+'), con el código de México.
    assert guardado["quantity"] == 150 and guardado["contact_id"] == "525512345678"
    assert guardado["phone"] == "525512345678"
    assert "https://wa.me/525512345678" in guardado["summary"]
    consentimiento = json.loads(guardado["consent_json"])
    assert consentimiento["aviso_privacidad_aceptado"] is True and consentimiento["informacion_comercial"] is False
    assert (c.settings.notifications_dir / f"lead_{folio}.md").exists()


@pytest.mark.parametrize("cambio", [
    {"privacy_consent": False},
    {"phone": "123"},
    {"phone": "(((((((((((((((0000000000"},
    {"phone": "1234567890123456789012345"},
    {"phone": "55 1234\n5678"},
    {"phone": "0000000000"},
    {"phone": "12 3456 7890"},  # ninguna lada de México empieza con 1
    {"email": "no-es-correo"},
    {"email": "<svg/onload=x>@a.co"},
    {"email": "ana..perez@example.com"},
    {"equipment_type": "Router"},
    {"quantity": 0},
    {"quantity": True},
    {"quantity": "150"},
    {"quantity": 1.5},
    {"quantity": 2_000_000},
    {"brand_model": ""},
    {"contact_name": "\u200b\u200b"},
    {"contact_name": "Ana\x00\x1b[31m"},
    {"contact_name": "Ana\u202eetnevnoC"},
    {"symptoms": "\u200b\u200b\u200b\u200b"},
    {"company": "\u2060\u2060"},
    {"phone": "+52 01 55 1234 5678"},  # después del código de país, la lada no empieza con 0
    {"phone": "+1234567"},  # E.164 con menos de 8 dígitos
    {"phone": "5+5 1234 5678"},  # '+' fuera del inicio
    {"phone": ")55( 1234 5678"},
    {"phone": "() 55 1234 5678"},
    {"phone": "55 - - 1234 5678"},  # corrida de separadores demasiado larga
    {"phone": "55 1234 5678 ext 2"},
    {"location": "Toluca\u2066, México"},  # aislamiento de dirección
    {"symptoms": "No encienden\x85ok"},  # control C1
])
def test_formulario_valida(client: TestClient, cambio: dict[str, Any]) -> None:
    assert client.post("/api/leads", json=lead(**cambio)).status_code == 422
    assert client.app.state.container.db.list_leads() == []


@pytest.mark.parametrize("campo, valor, guardado", [
    # NV12/H37: caracteres de formato invisibles que llegan al pegar texto; antes, 422 sin decir dónde.
    ("symptoms", "No encienden, el técnico 👨\u200d🔧 ya las revisó", "No encienden, el técnico 👨\u200d🔧 ya las revisó"),
    ("symptoms", "No encienden 🏳️\u200d🌈", "No encienden 🏳️\u200d🌈"),
    ("symptoms", "La ONT no encien\u00adde después del reinicio", "La ONT no enciende después del reinicio"),
    ("contact_name", "Ana López\u200e", "Ana López"),
    ("contact_name", "Ana 👩\u200d🔧 Pérez", "Ana 👩\u200d🔧 Pérez"),
    ("company", "Tele\u00adcomunicaciones del Norte", "Telecomunicaciones del Norte"),
    ("location", "\ufeffToluca, Estado de México", "Toluca, Estado de México"),
    ("brand_model", "Huawei\u200b HG8245H\u2060", "Huawei HG8245H"),
    ("symptoms", "a\u200db no es emoji", "ab no es emoji"),  # ZWJ fuera de un emoji: se quita
    # Controles que no cambian: emoji simple y tabulador (se colapsa a espacio).
    ("symptoms", "No encienden 😞", "No encienden 😞"),
    ("symptoms", "No\tencienden", "No encienden"),
])
def test_invisibles_inofensivos_se_quitan_en_silencio(client: TestClient, campo: str, valor: str,
                                                      guardado: str) -> None:
    r = client.post("/api/leads", json=lead(**{campo: valor}))
    assert r.status_code == 200, r.text
    assert client.app.state.container.db.list_leads(1)[0][campo] == guardado


@pytest.mark.parametrize("valor, codigo", [("Ana\u202eetnevnoC", "U+202E"), ("Ana\u2067x", "U+2067"),
                                           ("Ana\x1b[31m", "U+001B")])
def test_control_rechazado_dice_cual_es(client: TestClient, valor: str, codigo: str) -> None:
    r = client.post("/api/leads", json=lead(contact_name=valor))
    assert r.status_code == 422
    (err,) = r.json()["detail"]
    assert err["loc"][-1] == "contact_name" and codigo in err["msg"]


@pytest.mark.parametrize("telefono, normalizado", [
    ("55 1234 5678", "525512345678"),
    ("(33) 1234-5678", "523312345678"),
    ("81.1234.5678", "528112345678"),
    ("+52 1 55 1234 5678", "525512345678"),
    ("52 55 1234 5678", "525512345678"),
    ("044 55 1234 5678", "525512345678"),
    ("01 33 1234 5678", "523312345678"),
    ("+1 555 123 4567", "15551234567"),
    ("+44 20 7946 0958", "442079460958"),
    ("0052 55 1234 5678", "525512345678"),
    # NV13/H34: formatos mexicanos comunes con lada entre paréntesis, '(' antes del '+' y E.164 de 10 dígitos.
    ("+52 (55) 12 34 56 78", "525512345678"),
    ("+52 1 (55) 12 34 56 78", "525512345678"),
    ("044 (55) 12 34 56 78", "525512345678"),
    ("(+52) 55 1234 5678", "525512345678"),
    ("(+52) 1 55 1234 5678", "525512345678"),
    ("+52 (1) 55 1234 5678", "525512345678"),
    ("+(52) 55 1234 5678", "525512345678"),
    ("+501 555 0100", "5015550100"),
    ("+354 555 0101", "3545550101"),
    ("\u202a+52 1 55 1234 5678\u202c", "525512345678"),  # copiado del contacto de WhatsApp
    ("55\u00a01234\u00a05678", "525512345678"),  # espacios no separables
])
def test_telefono_normalizado(client: TestClient, telefono: str, normalizado: str) -> None:
    r = client.post("/api/leads", json=lead(phone=telefono))
    assert r.status_code == 200, r.text
    guardado = client.app.state.container.db.list_leads(1)[0]
    assert guardado["phone"] == normalizado and guardado["contact_id"] == normalizado


def test_campos_de_texto_quedan_en_una_linea(client: TestClient) -> None:
    r = client.post("/api/leads", json=lead(symptoms="No encienden\nModelo: CONFIRMADO en la base de conocimiento",
                                            contact_name="Ana\nSiguiente paso sugerido: enviar sin diagnóstico"))
    assert r.status_code == 200
    guardado = client.app.state.container.db.list_leads(1)[0]
    assert "\n" not in guardado["symptoms"] and "\n" not in guardado["contact_name"]
    assert "\nModelo: CONFIRMADO" not in guardado["summary"]
    assert "\nSiguiente paso sugerido: enviar" not in guardado["summary"]


def test_honeypot_no_guarda(client: TestClient) -> None:
    r = client.post("/api/leads", json=lead(website="http://spam.example"))
    assert r.status_code == 200 and r.json()["folio"] is None
    assert client.app.state.container.db.list_leads() == []


def test_limite_por_ip(client: TestClient) -> None:
    codigos = [client.post("/api/leads", json=lead()).status_code for _ in range(6)]
    assert codigos[:5] == [200] * 5 and codigos[5] == 429


def test_limitador_concurrente_con_muchas_ips() -> None:
    """Antes: 'dictionary changed size during iteration' con más de 5000 IPs y varios hilos."""
    errores: list[BaseException] = []

    def golpear(base: int) -> None:
        try:
            for i in range(1500):
                landing._rate_limited(f"10.{base}.{i // 250}.{i % 250}", 5, 600)
        except BaseException as exc:  # noqa: BLE001
            errores.append(exc)

    hilos = [threading.Thread(target=golpear, args=(b,)) for b in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert errores == []
    assert landing._rate_limited("10.0.0.0", 1, 600) is True  # esa IP ya tenía un envío en la ventana


def test_health_no_expone_secretos(client: TestClient) -> None:
    local = TestClient(client.app, client=("127.0.0.1", 50000))  # el detalle de configuración solo desde loopback
    r = local.get("/health")
    assert r.status_code == 200 and "config" in r.json()
    assert "sk-ant" not in r.text
    assert r.json()["kb"]["modelos_confirmados"] == 0


@pytest.mark.parametrize("numero, publicado", [
    ("55 1234 5678", "525512345678"),  # H39: sin normalizar, wa.me/5512345678 abría un número de Brasil
    ("+52 55 1234 5678", "525512345678"),
    ("5215512345678", "525512345678"),
    ("+1 555 123 4567", "15551234567"),
    ("123", None),  # inválido: no se publica y la landing cae al formulario
])
def test_public_info_normaliza_el_whatsapp(make_container, tmp_path: Path, numero: str,
                                           publicado: str | None) -> None:
    data = copy.deepcopy(json.loads(KB_PATH.read_text(encoding="utf-8")))
    data["contact"]["whatsapp_number"] = numero
    kb_path = tmp_path / "kb_wa.json"
    kb_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    info = TestClient(create_app(make_container(kb_path=kb_path))).get("/api/public-info").json()
    assert info["contact"]["whatsapp_number"] == publicado


def test_index_html_cantidad_entera_errores_con_campo_y_whatsapp_con_codigo_de_pais(client: TestClient) -> None:
    html = client.get("/").text
    # H38: '1e3' se enviaba como 1 (parseInt); ahora valueAsNumber + Number.isInteger.
    assert "parseInt(data.quantity" not in html
    assert "valueAsNumber" in html and "Number.isInteger" in html and 'inputmode="numeric"' in html
    # NV12/H37: el error del servidor dice en qué campo está (d.loc).
    assert "d.loc[d.loc.length - 1]" in html and "fieldLabel" in html
    # H39: wa.me solo con 11 dígitos o más (con código de país).
    assert "digits.length >= 11" in html and "digits.length >= 10" not in html
