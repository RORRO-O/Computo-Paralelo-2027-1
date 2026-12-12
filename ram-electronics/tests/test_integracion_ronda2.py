"""Integración de la ronda 2 de correcciones: piezas que conectan módulos corregidos por separado (códigos de campaña
conocidos al extraer el lead, paso a asesor por encima del límite de mensajes en la consola y archivos con pie de
foto que llegan por el webhook)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.leads import deterministic_extract, detect_campaign, equipment_types_mentioned, looks_like_brand_model
from app.main import create_app
from tests.conftest import Recorder
from tests.test_webhook import PNID, SECRET, payload, post

WHO = "5215512340000"


def talk(c, *texts: str):
    return [c.agent.handle_message(WHO, t, channel="whatsapp") for t in texts]


# ------------------------------------------------------------------------- NV5: código de campaña con unidad
@pytest.mark.parametrize("text", [
    "Vengo del video OLT-04 tarjetas Huawei H901MPLA que no encienden",
    "Vengo del video OLT-04: tarjetas de control",
    "vengo del video olt_04 tarjetas",
])
def test_codigo_de_la_kb_seguido_de_unidad_se_atribuye(kb, text: str) -> None:
    code, known = detect_campaign(text, kb)
    assert (code, known) == ("OLT-04", True)
    data = deterministic_extract(text, kb, awaiting=None)
    assert "04" not in str(data.get("brand_model") or "")
    assert data.get("quantity") in (None,)


def test_codigo_de_la_kb_no_es_modelo_ni_tipo_duplicado(kb) -> None:
    assert not looks_like_brand_model("OLT-04 tarjetas", kb)
    assert equipment_types_mentioned("Vengo del video ONT-02 piezas", kb) == []


def test_codigo_desconocido_seguido_de_unidad_no_es_campana(kb) -> None:
    code, _ = detect_campaign("Tengo una OLT-16 puertos", kb)
    assert code is None


def test_conversacion_con_codigo_y_unidad_registra_campana_y_modelo(make_container) -> None:
    c = make_container()
    replies = talk(c, "Vengo del video OLT-04 tarjetas, quiero cotizar",
                   "Son 12 tarjetas de control Huawei H901MPLA que no encienden, estamos en Puebla, Puebla")
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.campaign_code == "OLT-04"
    assert "OLT-04" not in str(conv.slots.get("brand_model") or "")
    assert "H901MPLA" in str(conv.slots.get("brand_model") or "")
    assert replies[-1].text


# ------------------------------------------------------- guardrail-16: asesor por encima del límite (consola)
def test_asesor_pasa_el_limite_tambien_sin_webhook(make_container) -> None:
    c = make_container(rate_limit_messages=3)
    talk(c, "hola", "hola", "hola", "hola", "hola")
    r = talk(c, "Quiero hablar con un asesor")[-1]
    assert r.text and "asesor" in r.text.lower()
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.handoff


def test_mensaje_normal_sigue_silenciado_tras_el_limite(make_container) -> None:
    c = make_container(rate_limit_messages=3)
    replies = talk(c, "hola", "hola", "hola", "hola", "hola", "¿dónde están?")
    assert replies[-1].text == ""


# ------------------------------------------------- webhook-seguridad-5: archivo con pie de foto por el webhook
def test_foto_con_pie_por_el_webhook_guarda_el_archivo_en_el_historial(make_container) -> None:
    wa = Recorder()
    c = make_container(whatsapp=wa, whatsapp_token="token-de-prueba", phone_number_id=PNID,
                       whatsapp_verify_token="verifica-123", whatsapp_app_secret=SECRET)
    client = TestClient(create_app(c))
    img = {"from": WHO, "id": "wamid.FOTO1", "timestamp": "1", "type": "image",
           "image": {"id": "MEDIA555", "caption": "Así llegan las ONT"}}
    post(client, payload([img]))
    with c.db.connect() as con:
        rows = con.execute("SELECT text, meta_json FROM messages WHERE contact_id = ? AND direction = 'in'",
                           (WHO,)).fetchall()
    assert rows and rows[0]["text"] == "Así llegan las ONT"
    assert json.loads(rows[0]["meta_json"]) == {"type": "image", "media_id": "MEDIA555"}


# ------------------------------------------- guardrail-3: el modelo de turnos anteriores sigue en juego (agente)
from tests.conftest import agent_turn, fixed_llm  # noqa: E402


@pytest.mark.parametrize("previos, pregunta, respuesta", [
    (["Tengo varias OLT Huawei MA5800-X7 en bodega.", "Son como 20.", "Están en Puebla."], "¿Las reparan?",
     "Sí, las reparamos sin problema."),
    (["Tengo varias OLT Huawei MA5800-X7 en bodega."], "¿Y entonces qué onda, sí o no?", "Sí, sin problema."),
    (["Tengo varias OLT Huawei MA5800-X7 en bodega."], "¿Tienen chance?", "Claro que sí."),
    (["Tengo 30 ONTs Nokia."], "¿Y qué me dices?", "Claro que sí, sin problema."),
])
def test_modelo_de_turnos_anteriores_bloquea_la_afirmacion(make_container, previos, pregunta, respuesta) -> None:
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = talk(c, *previos, pregunta)[-1]
    assert respuesta not in r.text
    assert r.guardrail_rules and set(r.guardrail_rules) & {"modelo_no_confirmado", "marca_no_listada"}


@pytest.mark.parametrize("pregunta, respuesta", [
    ("¿Dónde están?", "Estamos en la zona de Metro La Raza, colonia Vallejo, en la Ciudad de México."),
    ("Gracias", "Claro, con gusto."),
])
def test_otro_tema_con_modelo_en_juego_no_se_reemplaza(make_container, pregunta, respuesta) -> None:
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = talk(c, "Tengo varias OLT Huawei MA5800-X7 en bodega.", pregunta)[-1]
    assert respuesta in r.text and not r.guardrail_rules
