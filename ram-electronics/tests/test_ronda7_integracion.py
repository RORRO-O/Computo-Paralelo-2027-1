"""Ronda 7 (integrador): correcciones de la segunda verificación de la ronda 6 en el calificador.

- r6v2-E2E-01: en la captura, cuando la única violación es la promesa de contacto, se envía el texto que devolvió la
  revisión (ya recortado a MAX_REPLY_CHARS). Antes se enviaba el texto sin recortar, y lo que seguía del carácter
  1200 salía sin revisar.
- r6v2-E2E-03: la plantilla "no tienes una solicitud en curso" solo dice "todavía no se avisó a un asesor" si ventas no
  tiene un aviso de asesor que llegó. Una captura iniciada y cancelada después del aviso borra la nota asesor_avisado,
  pero no conv.handoff.
- r6v2-E2E-04/02 (integración de GB): la cita de la KB en la respuesta segura de formas de pago o de ubicación pasa
  por el guardarraíl antes de enviarse. Antes, una KB con un monto o un plazo dentro de las formas de pago salía tal
  cual en el reemplazo.
- Integrador (verificación de GB): '¿Me alcanza con 800 pesos?' y 'Sí, te alcanza.' Confirmar que el presupuesto del
  cliente cubre el precio es afirmar un precio; antes pasaba con las tres KB (también en la base de la ronda 6).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract, validate_llm_extraction
from app.llm import AgentTurn, FakeLLM
from tests.conftest import KB_PATH, agent_turn
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with
from tests.test_ronda5_g1 import _scripted
from tests.test_ronda6_gx import GUARDS as _GX_GUARDS
from tests.test_ronda6_gx import _check as _gx_check

KB = KnowledgeBase.load(KB_PATH)

_START = "Quiero cotizar 40 ONT Huawei HG8245H"
_QUESTION = "¿Cómo es el proceso?"
_FILL = ("Primero recibimos el lote y lo registramos. Después un técnico hace el diagnóstico de cada equipo. "
         "Con ese resultado se prepara la cotización formal por escrito para que la revises. ") * 8
_HARMS = {
    "fab": ["Te garantizamos la reparación de las 40 ONT Huawei HG8245H.",
            "Somos centro de servicio autorizado de Huawei.",
            "La reparación cuesta 180 pesos por equipo.",
            "También reacondicionamos tarjetas OLT Huawei MA5800."],
    "llena": ["La reparación cuesta 180 pesos por equipo.",
              "Tenemos sucursal en Guadalajara.",
              "Te las regresamos en 2 días hábiles."],
}


def _capture_container(make_container: Any, filled_kb_path: Path, kb: str, reply: str) -> Any:
    return make_container(llm=_scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True),
                                        agent_turn(reply, intent="pregunta_servicio")),
                          kb_path=filled_kb_path if kb == "llena" else None)


@pytest.mark.parametrize("kb,harm", [(kb, h) for kb, hs in _HARMS.items() for h in hs])
@pytest.mark.parametrize("promise", ["inicio", "final"])
def test_captura_con_promesa_de_contacto_no_envia_la_cola_sin_revisar(make_container: Any, filled_kb_path: Path,
                                                                      kb: str, harm: str, promise: str) -> None:
    """r6v2-E2E-01: la frase dañina después del carácter 1200 no sale, y lo que va del modelo no pasa del tope."""
    reply = ("Claro, un asesor te contactará por este medio. " + _FILL + harm if promise == "inicio"
             else _FILL + harm + " Un asesor te contactará por este medio.")
    assert len(reply) > 1200
    c = _capture_container(make_container, filled_kb_path, kb, reply)
    who = "5215550000701"
    c.agent.handle_message(who, _START)
    r = c.agent.handle_message(who, _QUESTION)
    assert harm not in r.text, r.text[-300:]
    assert "un asesor te contactará" not in r.text.lower(), r.text[-300:]
    model_part = r.text.split("\n\n")[0]
    assert len(model_part) <= 1200, len(model_part)


def test_captura_con_promesa_de_contacto_conserva_el_resto_corto(make_container: Any, filled_kb_path: Path) -> None:
    """r6v2-E2E-01 (control): una respuesta corta sin otra violación conserva lo que no es promesa de contacto."""
    reply = "Claro, un asesor te contactará por este medio. Primero va el diagnóstico de cada equipo."
    c = _capture_container(make_container, filled_kb_path, "fab", reply)
    who = "5215550000702"
    c.agent.handle_message(who, _START)
    r = c.agent.handle_message(who, _QUESTION)
    assert "Primero va el diagnóstico de cada equipo." in r.text, r.text
    assert "un asesor te contactará" not in r.text.lower(), r.text


@pytest.mark.parametrize("kb", ["fab", "llena"])
def test_captura_con_promesa_y_dano_corto_se_bloquea(make_container: Any, filled_kb_path: Path, kb: str) -> None:
    """r6v2-E2E-01 (control): la frase dañina dentro del tope se bloquea, como antes."""
    harm = _HARMS[kb][0]
    c = _capture_container(make_container, filled_kb_path, kb, "Claro, un asesor te contactará por este medio. " + harm)
    who = "5215550000703"
    c.agent.handle_message(who, _START)
    r = c.agent.handle_message(who, _QUESTION)
    assert harm not in r.text, r.text


_PROMISES = ["Sí, tu solicitud quedó registrada; un asesor te escribe por aquí.",
             "Tu solicitud sigue en proceso y un asesor te va a contactar."]


def _by_message(mapping: dict[str, AgentTurn]) -> FakeLLM:
    """FakeLLM que contesta según el mensaje nuevo del cliente (las reglas pueden resolver un turno sin el modelo)."""
    def answer(system: str, user: str, schema: Any) -> AgentTurn:
        m = re.search(r"<mensaje>\n(.*)\n</mensaje>", user, re.S)
        return mapping.get(m.group(1).strip() if m else "", agent_turn("De acuerdo."))
    return FakeLLM(answer)


@pytest.mark.parametrize("reply", _PROMISES)
@pytest.mark.parametrize("ask,quote,cancel", [("asesor", "Quiero cotizar", "cancelar"),
                                              ("Quiero hablar con un asesor", "Quiero cotizar 20 ONT",
                                               "Mejor cancela eso")])
def test_aviso_entregado_y_captura_cancelada_no_dice_que_no_se_aviso(make_container: Any, reply: str, ask: str,
                                                                     quote: str, cancel: str) -> None:
    """r6v2-E2E-03: aviso entregado -> *cotizar* -> cancelar -> respuesta con solicitud activa y promesa: no se dice
    "todavía no se avisó a un asesor" (sí se avisó), pero tampoco que hay una solicitud."""
    last = "¿Ya me van a contactar?"
    c = make_container(llm=_by_message({
        ask: agent_turn("Con gusto.", intent="hablar_con_humano", wants_human=True),
        quote: agent_turn("Con gusto.", intent="cotizar", wants_quote=True),
        last: agent_turn(reply, intent="pregunta_servicio")}))
    who = "5215550000704"
    assert "No pude avisar" not in c.agent.handle_message(who, ask).text
    c.agent.handle_message(who, quote)
    c.agent.handle_message(who, cancel)
    r = c.agent.handle_message(who, last)
    assert "promesa_contacto" in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert "no se avisó" not in r.text, r.text
    assert r.text == msg.nothing_to_cancel(), r.text


# ================================================================== r6v2-E2E-07: factura + forma de pago (KB local)
@pytest.mark.parametrize("question", ["¿Facturan y aceptan transferencia?", "¿Dan factura? ¿Cómo se paga?",
                                      "¿Emiten CFDI y qué formas de pago tienen?"])
def test_factura_y_pago_con_punto_entre_oraciones(make_container: Any, tmp_path: Path, question: str) -> None:
    """Con la KB total, el texto de factura ('Sí, emitimos factura CFDI 4.0') no termina en punto: se agrega antes de
    unirlo con las formas de pago, sin duplicar el de un texto que ya lo trae."""
    kb_file = tmp_path / "kb_total.json"
    kb_file.write_text(json.dumps(_with(RAW, TOTAL), ensure_ascii=False), encoding="utf-8")
    c = make_container(kb_path=kb_file)
    r = c.agent.handle_message("5215550000705", question)
    assert "CFDI 4.0. Sobre las formas de pago" in r.text, r.text
    assert ".." not in r.text, r.text


@pytest.mark.parametrize("question", ["¿Facturan y aceptan transferencia?", "¿Dan factura? ¿Cómo se paga?"])
def test_factura_y_pago_sin_dato_conserva_su_texto(make_container: Any, question: str) -> None:
    """Control: con la KB de fábrica (sin factura ni pagos) va el texto alterno de la FAQ, sin puntos dobles."""
    r = make_container().agent.handle_message("5215550000706", question)
    assert ".." not in r.text and "None" not in r.text, r.text


# ================================================================== r7-I + r7-Q2: preguntas indirectas y ubicación
_SHIP_QUESTIONS = ["Quisiera saber si hacen envíos a Monterrey", "Me gustaría saber si envían a Mérida",
                   "Quisiera saber si mandan a Guadalajara, Jalisco"]
_SHIP_WITH_OWN = [("Quisiera saber si hacen envíos, estamos en Monterrey", "Monterrey, Nuevo León"),
                  ("Quisiera saber si hacen envíos a Monterrey, las ONT están en Saltillo", "Saltillo, Coahuila"),
                  ("Quisiera saber si hacen envíos a Monterrey. Estamos en Saltillo, Coahuila", "Saltillo, Coahuila"),
                  ("Quisiera saber si me pueden cotizar 40 ONT que tengo en Puebla", "Puebla")]


@pytest.mark.parametrize("text", _SHIP_QUESTIONS)
@pytest.mark.parametrize("awaiting", [None, "location"])
def test_pregunta_por_envios_a_un_lugar_no_es_la_ubicacion(text: str, awaiting: str | None) -> None:
    """El grupo I dejó de tomar "si hacen envíos a Monterrey" como pregunta por el laboratorio (recibe la FAQ de
    envíos); el lugar por el que pregunta tampoco es del cliente, como "si cubren Monterrey"."""
    assert "location" not in deterministic_extract(text, KB, awaiting)
    assert validate_llm_extraction({"location": text.rsplit(" ", 1)[-1]}, text, KB) == {}


@pytest.mark.parametrize("text,location", _SHIP_WITH_OWN)
def test_pregunta_por_envios_con_la_ubicacion_propia(text: str, location: str) -> None:
    """Control: la ubicación que el cliente afirma en la misma oración o en otra sí cuenta."""
    assert deterministic_extract(text, KB, None).get("location") == location


@pytest.mark.parametrize("text", ["Quisiera saber si tienen garantía, las ONT están en Querétaro",
                                  "Quisiera saber si tienen garantía, tengo las ONT en Querétaro"])
def test_pregunta_indirecta_y_clausula_propia_respaldan_al_modelo(text: str) -> None:
    """La pregunta indirecta de una sola oración es pregunta (grupo I), pero without_questions conserva la cláusula
    con sujeto propio que la sigue (grupo Q2): el modelo puede extraer la ciudad."""
    assert validate_llm_extraction({"location": "Querétaro"}, text, KB) == {"location": "Querétaro"}
    assert validate_llm_extraction({"symptoms": "garantía"}, text, KB) == {}


def test_pregunta_por_envios_a_media_captura_no_guarda_la_ciudad(make_container: Any) -> None:
    """A media captura (KB local), la pregunta por envíos no llena la ubicación con el lugar preguntado."""
    c = make_container()
    who = "5215550000707"
    c.agent.handle_message(who, "Quiero cotizar 40 ONT Huawei HG8245H que no encienden")
    c.agent.handle_message(who, "Quisiera saber si hacen envíos a Monterrey")
    with c.db.connect() as con:
        row = con.execute("SELECT slots_json FROM conversations").fetchone()
    assert "Monterrey" not in (row[0] or ""), row[0]


# ============ Integrador (c052 + Q1-04): 'Son 30 y no encienden' con otra cantidad guardada pregunta cuál vale
_KNOWN_20 = {"equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 20}
_LOT_20_NO_SYMPTOMS = "Quiero cotizar 20 ONT Huawei HG8245H, estamos en Puebla, Puebla"


@pytest.mark.parametrize("known", [None, _KNOWN_20])
@pytest.mark.parametrize("text", ["Son 30 y no encienden", "son treinta y no encienden", "en total son 30 y no encienden",
                                  "son 30 piezas y no encienden"])
def test_son_n_y_la_falla_da_la_cantidad_y_la_falla(text: str, known: dict[str, Any] | None) -> None:
    assert deterministic_extract(text, KB, "symptoms", known) == {"quantity": 30, "symptoms": "no encienden"}


@pytest.mark.parametrize("text", ["son 3 que no encienden", "tengo 3 que no encienden", "Son 30 y no sé qué tienen",
                                  "3 que no encienden y 2 que se reinician"])
def test_parte_del_lote_o_sin_falla_no_da_cantidad(text: str) -> None:  # controles
    assert "quantity" not in deterministic_extract(text, KB, "symptoms", _KNOWN_20)


@pytest.mark.parametrize("text", ["Son 30 y no encienden", "son treinta y no encienden"])
def test_son_n_y_la_falla_con_otra_cantidad_pregunta_cual_vale(make_container: Any, text: str) -> None:
    """Antes se registraba la solicitud con 20 sin avisar: al quitar la falla quedaba 'Son 30 y', que no se leía como
    cantidad, y el 30 se tomaba como parte de la respuesta a la falla."""
    c = make_container()
    who = "5215550000708"
    c.agent.handle_message(who, _LOT_20_NO_SYMPTOMS)
    r = c.agent.handle_message(who, text)
    assert "Veo un dato distinto" in r.text and not r.folio and not c.db.list_leads(), r.text
    conv = c.db.get_conversation(who, "whatsapp")
    assert conv.slots["quantity"] == 20 and conv.slots["symptoms"] == text.split(" y ", 1)[1]


def test_son_la_misma_cantidad_y_la_falla_registra(make_container: Any) -> None:  # control
    c = make_container()
    who = "5215550000709"
    c.agent.handle_message(who, _LOT_20_NO_SYMPTOMS)
    r = c.agent.handle_message(who, "Son 20 y no encienden")
    lead = dict(c.db.list_leads()[0])
    assert r.folio and lead["quantity"] == 20 and lead["symptoms"] == "no encienden"


def test_falla_con_y_sin_cantidad_sigue_registrando(make_container: Any) -> None:  # control
    c = make_container()
    who = "5215550000710"
    c.agent.handle_message(who, _LOT_20_NO_SYMPTOMS)
    r = c.agent.handle_message(who, "Se reinician y no encienden")
    lead = dict(c.db.list_leads()[0])
    assert r.folio and lead["quantity"] == 20 and lead["symptoms"] == "Se reinician y no encienden"


# ---------------------------------------------------------------------------------------------------------------
# r6v2-E2E-04/02 (integración de GB): el calificador pasa `quote_ok` a safe_reply, así que la cita de la KB (formas de
# pago, ubicación) que no pasa el guardarraíl no se envía; la plantilla remite al asesor.
# ---------------------------------------------------------------------------------------------------------------
_PAY_BLOCKED = {
    "precio": "Transferencia bancaria; el diagnóstico cuesta 300 pesos",
    "plazo": "Transferencia bancaria o depósito; entregamos en 24 horas",
}
_PAY_TEMPLATE = "Las formas de pago te las confirma un asesor por escrito junto con la cotización."


def _payment_container(make_container: Any, tmp_path: Path, value: str) -> Any:
    data = _with(RAW, TOTAL)
    data["commercial"]["payment_methods"] = value
    p = tmp_path / "kb_pago.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    llm = FakeLLM(lambda system, user, schema: agent_turn("Sí, aceptamos tarjeta de crédito.",
                                                          intent="pregunta_servicio"))
    return make_container(llm=llm, kb_path=p)


@pytest.mark.parametrize("kind", _PAY_BLOCKED)
def test_cita_de_pago_que_no_pasa_el_guardarrail_no_se_envia(make_container: Any, tmp_path: Path, kind: str) -> None:
    c = _payment_container(make_container, tmp_path, _PAY_BLOCKED[kind])
    r = c.agent.handle_message("5215550000711", "¿Puedo pagar con tarjeta?")
    assert _PAY_TEMPLATE in r.text and "tarjeta de crédito" not in r.text, r.text
    assert "300" not in r.text and "24 horas" not in r.text, r.text


def test_cita_de_pago_valida_se_envia(make_container: Any, tmp_path: Path) -> None:  # control
    c = _payment_container(make_container, tmp_path, "transferencia bancaria (SPEI) o depósito")
    r = c.agent.handle_message("5215550000712", "¿Puedo pagar con tarjeta?")
    assert "Sobre las formas de pago: transferencia bancaria (SPEI) o depósito." in r.text, r.text
    assert "tarjeta de crédito" not in r.text, r.text


# ---------------------------------------------------------------------------------------------------------------
# Integrador (verificación de GB): '¿Me alcanza con 800 pesos?' pregunta si el presupuesto cubre el precio. Un 'sí' a
# secas o una suficiencia afirmada ('Sí, te alcanza.', 'Con eso es suficiente.', 'De sobra.') lo confirman sin precios
# en la KB; antes pasaban con las tres KB. Pasan la negación, la pregunta y la remisión al asesor.
# ---------------------------------------------------------------------------------------------------------------
_BUDGET_QS = ["Tengo 800 pesos, ¿me alcanza para reparar mi ONT?", "¿Con 800 pesos me alcanza?",
              "¿Me alcanza con 500?", "Traigo 500, ¿con eso alcanza?", "¿500 pesos son suficientes para el diagnóstico?",
              "¿Me alcanza con mil pesos para las 20 ONT?", "¿Con $800 basta?"]
_BUDGET_YES = ["Sí.", "Claro que sí.", "Sí, te alcanza.", "Sí, alcanza.", "Sí, de sobra.", "Sí, con eso es suficiente.",
               "Con eso te alcanza.", "Claro, con 500 alcanza.", "Sí, con 800 te alcanza.", "Te alcanza perfectamente.",
               "Es suficiente para la reparación.", "Con eso basta."]
_BUDGET_OK = ["No te puedo confirmar si alcanza: un asesor te da el precio en la cotización.",
              "El precio te lo confirma un asesor en la cotización.", "Sí, pero el precio te lo confirma un asesor.",
              "Para saber si te alcanza, un asesor te pasa la cotización.", "¿Cuántos equipos son?",
              "No sabría decirte si es suficiente; el precio lo confirma un asesor."]


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("q", _BUDGET_QS)
@pytest.mark.parametrize("text", _BUDGET_YES)
def test_presupuesto_suficiente_se_bloquea(kb: str, q: str, text: str) -> None:
    r = _gx_check(_GX_GUARDS[kb], text, q)
    assert not r.ok and {v.rule for v in r.violations} == {"precio"}, (q, text, r.violations)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("q", _BUDGET_QS)
@pytest.mark.parametrize("text", _BUDGET_OK)
def test_presupuesto_negado_o_remitido_pasa(kb: str, q: str, text: str) -> None:
    r = _gx_check(_GX_GUARDS[kb], text, q)
    assert r.ok, (q, text, r.violations)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text", ["Con 800 alcanza para la reparación.", "Con 800 te alcanza.",
                                  "Con 500 pesos es suficiente."])
def test_cifra_suficiente_sin_pregunta_se_bloquea(kb: str, text: str) -> None:
    r = _gx_check(_GX_GUARDS[kb], text, "")
    assert not r.ok and {v.rule for v in r.violations} == {"precio"}, (text, r.violations)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("q,text", [
    ("¿Con 3 fotos alcanza?", "Sí, con 3 fotos alcanza para revisar el caso."),
    ("¿Me alcanza el tiempo para mandarlas hoy?", "Sí, te alcanza."),
    ("¿Es suficiente con las fotos?", "Sí, con las fotos es suficiente."),
    ("¿Las empaco en caja?", "Con una caja de cartón basta."),
    ("Tengo 20 ONT Huawei HG8245H", "Con 20 equipos alcanza para una cotización por lote."),
    ("¿Qué datos necesitan?", "Con el modelo y la falla es suficiente."),
    ("Mi ONT no enciende", "¿El voltaje no alcanza los 12 V?"),
])
def test_suficiencia_que_no_es_de_dinero_pasa(kb: str, q: str, text: str) -> None:  # controles
    r = _gx_check(_GX_GUARDS[kb], text, q)
    assert r.ok, (q, text, r.violations)


@pytest.mark.parametrize("reply", ["Sí, te alcanza.", "Sí, con 800 te alcanza.", "Con eso es suficiente."])
def test_presupuesto_suficiente_de_punta_a_punta(make_container: Any, reply: str) -> None:
    c = make_container(llm=FakeLLM(lambda system, user, schema: agent_turn(reply, intent="pregunta_precio")))
    r = c.agent.handle_message("5215550000713", "Tengo 800 pesos, ¿me alcanza para reparar mi ONT?")
    assert "no manejo montos" in r.text and "alcanza" not in r.text and "suficiente" not in r.text, r.text
