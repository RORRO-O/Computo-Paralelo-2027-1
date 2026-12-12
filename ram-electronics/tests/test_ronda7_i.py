"""Ronda 7, grupo I: intenciones del prospecto y respuestas de la KB local. Cada prueba cita el hallazgo que la originó
(`_origen`):

- r6v-I-01: una preferencia de canal con 'ni', 'ya no me interesa que…' o 'no me molesten' que acepta otro canal ('No me
  llamen ni me manden correos, por WhatsApp está bien') se tomaba como baja y cancelaba la solicitud.
- r6v-I-06: las bajas de tú ('Ya no me llames', 'No me marques', 'No me contactes') no eran baja.
- r6v-I-05: la baja con 'estar/andar' sin pronombre ('Ya no estén llamando', 'Dejen de estar mandándome mensajes').
- r6v-I-02: ante '¿Quieres cancelar…?', 'Déjenlo, ya no la necesito' se tomaba como 'conservar'.
- r6v-I-04: 'No sigan con la cotización', 'Ya no le sigan…', 'Detengan la cotización' se ignoraban.
- r6v-I-10: 'Ya lo arreglamos con compras, adelante con la cotización' y parecidas preguntaban si cancela.
- r6v-I-11: 'Ya no quiero nada, gracias' o 'Déjenlo así' ante la oferta de otro lote preguntaban si cancela.
- r6v-I-14: 'Déjelo así', 'Ya déjenlo así', 'Ya las mandamos a reparar con otro' no preguntaban si cancela.
- r6v-I-03: con el modelo, la recomendación ('Su vendedor me pasó este número') vetaba '¿quién me atiende?'.
- r6v-I-12: 'Prefiero no hablar con un bot ni con un asesor' avisaba a ventas como petición de asesor.
- r6v-I-13: 'El área comercial por favor', 'Regrésenme la llamada', 'Me gustaría una asesoría' no pedían asesor.
- r6v-I-07 y r6v-Q2-06: una pregunta indirecta ('Quisiera saber si tienen garantía') recibía la FAQ de ubicación.
- r6v-I-08: '¿Aceptan tarjetas de OLT para reparar?' recibía las formas de pago.
- r6v-I-09: 'Vi su promoción en Facebook, ¿reparan ONT ZTE?' recibía la respuesta de descuentos.
- r6v-README-02: el chat no veía la solicitud del formulario del mismo número ('Cancela mi solicitud', '¿Cuál es mi
  folio?').
- r6v-README-03: baja -> *asesor* -> 'Perdón, me equivoqué, no quería un asesor' reactivaba la solicitud sin confirmar.

Los teléfonos son ficticios (555) y los correos, de dominios de ejemplo."""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import messages as msg
from app.agents import whatsapp_qualifier as Q
from app.agents.whatsapp_qualifier import asks_for_human, contact_preference, limit_pass
from app.knowledge import KnowledgeBase
from app.leads import (asks_about_lab, declines_offer, human_request_vetoed, is_explicit_cancel, is_opt_out,
                       is_question, leave_answer, maybe_cancel, prefers_contact_channel, retracts_cancel,
                       withdraws_human_request)
from app.llm import FakeLLM
from app.main import create_app
from app.textnorm import norm
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos

WHO = "5215550000701"
LOT = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, en Puebla, Puebla"
PARTIAL = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden"
F1 = "RAM-000001"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase.load(KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(copy.deepcopy(_RAW)))
KBS = {"fabrica": (None, KB), "llena": (filled_kb_data(copy.deepcopy(_RAW)), KB_FILLED)}
HUMAN_TURN = agent_turn("Claro, un asesor te contactará.", intent="hablar_con_humano", wants_human=True)


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite el último."""
    it = itertools.chain(turns, itertools.repeat(turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base y su carpeta de avisos; `kb` es un dict de KB que se escribe a disco y `rate`,
    el límite de mensajes por contacto (la pausa)."""
    counter = itertools.count()

    def _make(llm: Any = None, kb: dict[str, Any] | None = None, rate: int | None = None) -> Any:
        d = tmp_path / f"c{next(counter)}"
        d.mkdir(parents=True)
        kb_path = None
        if kb is not None:
            kb_path = d / "kb.json"
            kb_path.write_text(json.dumps(kb, ensure_ascii=False), encoding="utf-8")
        extra = {"rate_limit_messages": rate} if rate else {}
        return make_container(llm=llm, kb_path=kb_path, db_path=d / "leads.db", notifications_dir=d / "avisos",
                              **extra)
    return _make


def talk(c: Any, *msgs: str, who: str = WHO) -> list[Any]:
    return [c.agent.handle_message(who, m) for m in msgs]


def ask(c: Any, text: str) -> Any:
    """La pregunta después de un saludo (la primera respuesta lleva la presentación del asistente)."""
    return talk(c, "Hola", text)[-1]


def statuses(c: Any) -> list[str]:
    with c.db.connect() as con:
        return [r["status"] for r in con.execute("SELECT status FROM leads ORDER BY id").fetchall()]


def notices(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return sorted(p.name for p in d.glob(f"{prefix}*.md")) if d.exists() else []


def notice_texts(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return [(d / n).read_text(encoding="utf-8") for n in notices(c, prefix)]


def faq(kb: KnowledgeBase, faq_id: str) -> str:
    return kb.faq_answer(next(f for f in kb.faqs() if f["id"] == faq_id))


# ======================================================================= r6v-I-01: preferencia de canal, no baja
CHANNEL_PREFERENCES = [
    "No me llamen ni me manden correos, por WhatsApp está bien",
    "No me llamen ni me escriban por WhatsApp, la cotización me la mandan por correo",
    "No me llamen ni por la mañana ni por la tarde, en la noche sí",
    "No me llamen ni por teléfono, el asesor que me escriba por aquí",
    "Ya no me interesa que me llamen, por WhatsApp sí",
    "No me molesten con llamadas, por WhatsApp está bien",
    "No me llamen ni me manden correos, solo por WhatsApp",
    "No me llamen, por WhatsApp está bien",
    "No me llamen ni me manden correo, mejor por aquí",
    "No me llamen ni me escriban por WhatsApp, mándenmela por correo",
    "No me llamen ni me escriban por aquí, por correo sí por favor",
    "No me llamen ni me escriban en la mañana, en la tarde está bien",
    "Ni me llamen ni me escriban al celular, a la oficina sí",
    "No me llamen ni me manden mensajes, por correo estaría bien",
    "No me llamen ni me escriban, el vendedor que me mande la cotización por correo",
]
STILL_OPT_OUTS = [
    "No me llamen ni me manden correos", "No me molesten con llamadas", "No me llamen ni por la mañana ni por la tarde",
    "No me contacten por ningún medio, ni por teléfono ni por correo",
    "No me llamen ni me escriban, ni por WhatsApp ni por correo", "No me molesten más, ni por teléfono ni por WhatsApp",
    "Ya no me interesa, no me escriban por WhatsApp",
    "No me llamen ni me escriban por WhatsApp si no es para la cotización",
    "No me llamen ni me escriban, por WhatsApp sí no", "Ya no me escriban por aquí ni me llamen",
    "Ya no me manden mensajes ni me llamen", "No me llamen ni por WhatsApp está bien que me escriban",
    "No me llamen ni me escriban por aquí, si quiero algo yo les escribo",
]


@pytest.mark.parametrize("text", CHANNEL_PREFERENCES)
def test_rechazar_un_canal_y_aceptar_otro_no_es_baja(text: str) -> None:  # _origen: r6v-I-01
    assert not is_opt_out(text) and contact_preference(text), text
    assert limit_pass(text) != Q.LIMIT_PASS_OPT_OUT, text


@pytest.mark.parametrize("text", STILL_OPT_OUTS)
def test_las_bajas_sin_otro_canal_siguen_siendo_bajas(text: str) -> None:  # _origen: r6v-I-01 (controles)
    assert is_opt_out(text) and not prefers_contact_channel(text), text


@pytest.mark.parametrize("text", CHANNEL_PREFERENCES[:6])
def test_la_preferencia_conserva_la_solicitud_y_avisa_a_ventas(fresh, text: str) -> None:  # _origen: r6v-I-01
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text == msg.contact_preference_noted(F1, True), r.text
    assert statuses(c) == ["nuevo"] and notices(c, "preferencia_") and not notices(c, "baja_")


def test_la_preferencia_a_media_captura_no_es_baja(fresh) -> None:  # _origen: r6v-I-01
    c = fresh()
    r = talk(c, PARTIAL, CHANNEL_PREFERENCES[0])[-1]
    assert "preferencia de contacto" in r.text and "no quieres que te contacten" not in r.text, r.text
    assert not notices(c, "baja_") and not c.db.list_leads()


def test_la_preferencia_con_dos_solicitudes_conserva_las_dos(fresh) -> None:  # _origen: r6v-I-01
    c = fresh()
    talk(c, LOT, "cotizar", "STB", "Zte ZXV10 B860H", "30", "no dan imagen", "Toluca, Estado de México")
    assert statuses(c) == ["nuevo", "nuevo"]
    talk(c, CHANNEL_PREFERENCES[0])
    assert statuses(c) == ["nuevo", "nuevo"] and notices(c, "preferencia_") and not notices(c, "baja_")


def test_la_preferencia_despues_de_pedir_asesor_no_es_baja(fresh) -> None:  # _origen: r6v-I-01
    c = fresh()
    talk(c, "asesor", CHANNEL_PREFERENCES[0])
    assert notices(c, "asesor_") and notices(c, "preferencia_") and not notices(c, "baja_")


def test_la_preferencia_en_la_pausa_no_cancela(fresh) -> None:  # _origen: r6v-I-01
    c = fresh(rate=2)
    talk(c, LOT, "Gracias", "ok", CHANNEL_PREFERENCES[0])
    assert statuses(c) == ["nuevo"] and notices(c, "preferencia_") and not notices(c, "baja_")


@pytest.mark.parametrize("text", ["No me llamen ni me manden correos", "No me molesten con llamadas"])
def test_la_baja_sin_otro_canal_cancela(fresh, text: str) -> None:  # _origen: r6v-I-01 (controles)
    c = fresh()
    talk(c, LOT, text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_") and not notices(c, "preferencia_")


# ================================================================= r6v-I-06 y r6v-I-05: bajas de tú y con 'estar'
TU_OPT_OUTS = ["Ya no me llames", "No me marques", "Ya no me escribas", "No me contactes", "Ya no me busques",
               "No me vuelvas a llamar", "No me molestes", "Ya no me hables", "No me mandes más mensajes",
               "Ya no me envíes promociones", "Nunca me llames", "Ni me llames"]
STAR_OPT_OUTS = ["Ya no estén llamando, por favor", "Ya no anden llamando", "Dejen de estar mandándome mensajes",
                 "Dejen de estarme mandando mensajes", "Dejen de estarme mandando", "Deja de estar llamando",
                 "Ya no estén mandando mensajes", "No anden marcando", "Por favor ya no estén marcando",
                 "Dejen de estar enviando promociones"]
NOT_OPT_OUTS = ["No me llamas nunca", "¿Por qué no me llamas?", "Ya no me hables de precios", "No me hables de eso",
                "Las ONT ya no están marcando", "Revisen las que no estén marcando señal",
                "No me estén hablando de precios", "Ya no me están marcando señal las ONT", "Que me llames mañana",
                "Quiero que me llames", "No es necesario que me llames", "Si no me llamas tú, te llamo yo",
                "Las que ya no estén encendiendo", "Ya no están llamando", "Ya no andan llamando",
                "Las que no estén mandando señal", "Dejen de estar mandando las ONT a otro lado"]


@pytest.mark.parametrize("text", TU_OPT_OUTS)
def test_la_baja_de_tu_es_baja(text: str) -> None:  # _origen: r6v-I-06
    assert is_opt_out(text) and limit_pass(text) == Q.LIMIT_PASS_OPT_OUT, text


@pytest.mark.parametrize("text", STAR_OPT_OUTS)
def test_la_baja_con_estar_sin_pronombre_es_baja(text: str) -> None:  # _origen: r6v-I-05
    assert is_opt_out(text) and limit_pass(text) == Q.LIMIT_PASS_OPT_OUT, text


@pytest.mark.parametrize("text", NOT_OPT_OUTS)
def test_el_indicativo_y_los_temas_no_son_baja(text: str) -> None:  # _origen: r6v-I-06, r6v-I-05 (controles)
    assert not is_opt_out(text), text


@pytest.mark.parametrize("text", ["Ya no me llames", "No me marques", "Ya no me escribas", "No me contactes",
                                  "Ya no estén llamando, por favor", "Ya no anden llamando",
                                  "Dejen de estar mandándome mensajes", "Dejen de estarme mandando mensajes"])
def test_la_baja_cancela_y_avisa_no_contactar(fresh, text: str) -> None:  # _origen: r6v-I-06, r6v-I-05
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_"), r.text
    assert "te contactará" not in r.text, r.text


@pytest.mark.parametrize("text", ["Ya no me llames", "Ya no anden llamando"])
def test_la_baja_de_tu_pasa_la_pausa(fresh, text: str) -> None:  # _origen: r6v-I-06, r6v-I-05
    c = fresh(rate=2)
    talk(c, LOT, "Gracias", "ok", text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_")


# ====================================================== r6v-I-02: 'Déjenlo, …' como respuesta a '¿Quieres cancelar?'
@pytest.mark.parametrize(("text", "answer"), [
    ("Déjenlo, ya no la necesito", "cancelar"), ("Déjenla, ya no la vamos a mandar", "cancelar"),
    ("Déjenlo, cancélenla", "cancelar"), ("Déjala, ya no la vamos a mandar", "cancelar"),
    ("Déjenlo, mejor cancélenla", "cancelar"), ("Déjenla así, ya no la necesito", "cancelar"),
    ("Déjenlo, ya no", "preguntar"), ("Déjenla, sí", "preguntar"),
    ("Déjenlo así", "conservar"), ("Déjenla, sí la quiero", "conservar"), ("Déjenla", "conservar"),
    ("Déjenlo, gracias", "conservar"), ("Déjenlo así, que siga", "conservar"), ("Déjenla activa", "conservar"),
    ("No, déjenla", None), ("Déjenme ver", None), ("Déjenla, mejor llámenme", None),
    ("Déjenlo, ¿cuánto tardan?", None),
])
def test_respuesta_que_empieza_con_dejenlo(text: str, answer: str | None) -> None:  # _origen: r6v-I-02
    assert leave_answer(text) == answer, text


@pytest.mark.parametrize("text", ["Déjenlo, ya no la necesito", "Déjenla, ya no la vamos a mandar",
                                  "Déjenlo, cancélenla", "Déjala, ya no la vamos a mandar"])
def test_dejenlo_con_una_negativa_cancela(fresh, text: str) -> None:  # _origen: r6v-I-02
    c = fresh()
    assert talk(c, LOT, "Ya no la vamos a necesitar")[-1].text == msg.confirm_cancel(F1)
    r = talk(c, text)[-1]
    assert r.text.startswith(f"Listo, cancelé tu solicitud con folio *{F1}*"), r.text
    assert statuses(c) == ["cancelado_por_cliente"]


def test_dejenlo_ya_no_vuelve_a_preguntar(fresh) -> None:  # _origen: r6v-I-02
    c = fresh()
    talk(c, LOT, "Ya no la vamos a necesitar")
    assert talk(c, "Déjenlo, ya no")[-1].text == msg.confirm_cancel(F1) and statuses(c) == ["nuevo"]
    assert talk(c, "cancelar")[-1].text.startswith("Listo, cancelé") and statuses(c) == ["cancelado_por_cliente"]


@pytest.mark.parametrize("text", ["Déjenlo así", "Déjenla, sí la quiero", "Déjenla", "No, déjenla", "Déjenlo, gracias"])
def test_dejenlo_sin_negativa_conserva(fresh, text: str) -> None:  # _origen: r6v-I-02 (controles)
    c = fresh()
    talk(c, LOT, "Ya no la vamos a necesitar")
    assert talk(c, text)[-1].text == msg.cancel_kept(F1) and statuses(c) == ["nuevo"]


# =================================================================== r6v-I-04: 'No sigan con la cotización'
STOP_MAYBE = ["No sigan con la cotización", "No continúen con la cotización, por favor",
              "Ya no le sigan con la cotización", "Ya no le muevan a la cotización", "No le sigan", "Ya no le sigan"]
STOP_EXPLICIT = ["Detengan la cotización", "Paren la cotización", "Suspendan la solicitud", "Frenen el pedido"]
STOP_CONTROLS = ["Sigan con la cotización por favor", "¿Ya siguen con la cotización?", "Las ONT no siguen con la falla",
                 "No sé si sigan con la cotización", "No le muevan a la configuración", "No sigan enviando las ONT"]


@pytest.mark.parametrize("text", STOP_MAYBE)
def test_no_sigan_con_la_cotizacion_es_cancelacion_probable(text: str) -> None:  # _origen: r6v-I-04
    assert maybe_cancel(text), text


@pytest.mark.parametrize("text", STOP_EXPLICIT)
def test_detengan_la_cotizacion_es_cancelacion_explicita(text: str) -> None:  # _origen: r6v-I-04
    assert is_explicit_cancel(text) and limit_pass(text) == Q.LIMIT_PASS_CANCEL, text


@pytest.mark.parametrize("text", STOP_CONTROLS + ["Detengan el envío de las ONT", "Paren de llamarme",
                                                  "No paren la cotización"])
def test_seguir_o_detener_otra_cosa_no_cancela(text: str) -> None:  # _origen: r6v-I-04 (controles)
    assert not maybe_cancel(text) and not is_explicit_cancel(text), text


@pytest.mark.parametrize("text", STOP_MAYBE[:3])
def test_no_sigan_pregunta_si_cancela(fresh, text: str) -> None:  # _origen: r6v-I-04
    c = fresh()
    assert talk(c, LOT, text)[-1].text == msg.confirm_cancel(F1) and statuses(c) == ["nuevo"]


@pytest.mark.parametrize("text", STOP_EXPLICIT[:2])
def test_detengan_la_cotizacion_cancela(fresh, text: str) -> None:  # _origen: r6v-I-04
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text.startswith(f"Listo, cancelé tu solicitud con folio *{F1}*") and statuses(c) == ["cancelado_por_cliente"]


# ========================================================================= r6v-I-10: 'Ya lo arreglamos, adelante'
NOT_SOLVED = ["Ya lo arreglamos con el área de compras, adelante con la cotización",
              "Ya se solucionó lo de la paquetería, mañana las mando",
              "Ya se reparó una, las otras 19 siguen sin encender", "Ya lo resolví, ya encontré la dirección en Maps",
              "Ya no hay que revisar las que encienden, solo las 20 que no", "Ya lo arreglamos con compras, adelante",
              "Ya se solucionó lo del pago, ¿cuándo las mando?"]
SOLVED = ["Ya lo resolvimos", "Ya lo resolvimos con otro proveedor", "Ya lo arreglamos, gracias",
          "Ya lo resolvimos nosotros", "Ya se solucionó", "Ya no hay que cotizar nada", "Ya no hay que cotizar las ONT",
          "Ya no hay que revisar nada", "Ya no hay que mandar las ONT, gracias"]


@pytest.mark.parametrize("text", NOT_SOLVED)
def test_resolver_otra_cosa_no_retira_la_solicitud(text: str) -> None:  # _origen: r6v-I-10
    assert not maybe_cancel(text), text


@pytest.mark.parametrize("text", SOLVED)
def test_resolverlo_sin_mas_sigue_preguntando(text: str) -> None:  # _origen: r6v-I-10 (controles)
    assert maybe_cancel(text), text


@pytest.mark.parametrize("text", NOT_SOLVED[:3] + NOT_SOLVED[4:5])
def test_resolver_otra_cosa_y_si_no_cancela(fresh, text: str) -> None:  # _origen: r6v-I-10
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text != msg.confirm_cancel(F1), r.text
    talk(c, "sí")
    assert statuses(c) == ["nuevo"] and not notices(c, "cancelado_")


def test_ya_encontre_la_direccion_y_si_gracias_no_cancela(fresh) -> None:  # _origen: r6v-I-10
    c = fresh()
    r = talk(c, LOT, "¿Dónde están?", NOT_SOLVED[3])[-1]
    assert r.text != msg.confirm_cancel(F1), r.text
    talk(c, "sí, gracias")
    assert statuses(c) == ["nuevo"]


@pytest.mark.parametrize("text", NOT_SOLVED[:2])
def test_resolver_otra_cosa_en_la_pausa_no_avisa_cancelacion(fresh, text: str) -> None:  # _origen: r6v-I-10
    c = fresh(rate=2)
    talk(c, LOT, "Gracias", "ok", text)
    assert not any("POSIBLE CANCELACIÓN" in n for n in notice_texts(c)) and statuses(c) == ["nuevo"]


def test_ya_lo_resolvimos_en_la_pausa_sigue_avisando(fresh) -> None:  # _origen: r6v-I-10 (control)
    c = fresh(rate=2)
    talk(c, LOT, "Gracias", "ok", "Ya lo resolvimos")
    assert any("POSIBLE CANCELACIÓN" in n for n in notice_texts(c, "sin_atender_")) and statuses(c) == ["nuevo"]


# ================================================================ r6v-I-11: rechazar la oferta de otro lote
DECLINES = ["Ya no quiero nada, gracias", "Déjenlo así, gracias", "No, ya no quiero nada",
            "Ya no necesito nada, gracias", "Ya no ocupo nada", "Ya no ocupo nada más", "Ya no queremos nada"]


@pytest.mark.parametrize("text", DECLINES)
def test_nada_mas_rechaza_la_oferta(text: str) -> None:  # _origen: r6v-I-11
    assert declines_offer(text), text


@pytest.mark.parametrize("text", ["Ya no la necesito", "Cancelen la cotización", "¿Ya no quieren nada?",
                                  "Ya no quiero la cotización", "Ya no quiero"])
def test_retomar_la_solicitud_no_es_rechazar_la_oferta(text: str) -> None:  # _origen: r6v-I-11 (controles)
    assert not declines_offer(text), text


@pytest.mark.parametrize("text", DECLINES)
def test_nada_mas_ante_la_oferta_no_pregunta_ni_cancela(fresh, text: str) -> None:  # _origen: r6v-I-11
    c = fresh()
    assert talk(c, LOT, "Gracias")[-1].text == msg.already_registered(F1)
    assert talk(c, text)[-1].text == msg.offer_declined(F1)
    talk(c, "sí, gracias")
    assert statuses(c) == ["nuevo"] and not notices(c, "cancelado_")


@pytest.mark.parametrize("text", ["No gracias", "Ya no, gracias", "Por ahora no"])
def test_no_gracias_ante_la_oferta_sigue_igual(fresh, text: str) -> None:  # _origen: r6v-I-11 (controles)
    c = fresh()
    talk(c, LOT, "Gracias")
    assert talk(c, text)[-1].text == msg.offer_declined(F1) and statuses(c) == ["nuevo"]


def test_ya_no_la_necesito_ante_la_oferta_cancela(fresh) -> None:  # _origen: r6v-I-11 (control)
    """Con el pronombre retoma la solicitud: es la cancelación explícita de siempre, no un rechazo de la oferta."""
    c = fresh()
    talk(c, LOT, "Gracias")
    r = talk(c, "Ya no la necesito")[-1]
    assert r.text.startswith(f"Listo, cancelé tu solicitud con folio *{F1}*") and statuses(c) == ["cancelado_por_cliente"]


def test_sin_la_oferta_ya_no_quiero_nada_pregunta(fresh) -> None:  # _origen: r6v-I-11 (control de la ronda 6)
    c = fresh()
    assert talk(c, LOT, "Ya no quiero nada")[-1].text == msg.confirm_cancel(F1)


# ======================================================= r6v-I-14: variantes de 'Déjenlo así' y 'ya las reparó otro'
LEAVE_VARIANTS = ["Déjelo así", "Ya déjenlo así", "Déjenlo así por ahora", "Déjenlo así de momento",
                  "Ya las mandamos a reparar con otro", "Ya las mandamos a reparar a otro lado",
                  "Ya las llevamos a otro taller", "Ya las mandamos con otro proveedor", "Ya las dimos a otro técnico"]


@pytest.mark.parametrize("text", LEAVE_VARIANTS)
def test_variantes_de_retirar_la_solicitud(text: str) -> None:  # _origen: r6v-I-14
    assert maybe_cancel(text), text


@pytest.mark.parametrize("text", ["Ya las mandamos por paquetería", "Ya las llevamos a su laboratorio",
                                  "Ya las mandamos con otro número de guía", "Déjenlo así, pero llámenme"])
def test_mandarlas_a_ustedes_no_retira_la_solicitud(text: str) -> None:  # _origen: r6v-I-14 (controles)
    assert not maybe_cancel(text), text


@pytest.mark.parametrize("text", LEAVE_VARIANTS[:5])
def test_variantes_de_retirar_preguntan_si_cancela(fresh, text: str) -> None:  # _origen: r6v-I-14
    c = fresh()
    assert talk(c, LOT, text)[-1].text == msg.confirm_cancel(F1) and statuses(c) == ["nuevo"]


# ============================================================ r6v-I-03: recomendación y petición de persona
REFERRAL_AND_REQUEST = ["Su vendedor me pasó este número, ¿quién me atiende?",
                        "Un contacto me pasó este número, necesito que alguien me ayude con unas ONT",
                        "Mi asesor de Huawei me recomendó con ustedes, ¿hay alguien con quien pueda ver lo de unas OLT?",
                        "Un proveedor me pasó su número, ¿con quién puedo hablar?",
                        "Me recomendó un vendedor de ustedes, quisiera que alguien me contacte",
                        "Me pasaron este número, ¿quién me atiende?"]


@pytest.mark.parametrize("text", REFERRAL_AND_REQUEST)
def test_la_recomendacion_no_veta_si_pide_a_alguien(text: str) -> None:  # _origen: r6v-I-03
    assert not human_request_vetoed(text), text


@pytest.mark.parametrize("text", ["Mi asesor de Huawei me recomendó con ustedes", "Un contacto me pasó este número"])
def test_la_recomendacion_sola_sigue_vetando(text: str) -> None:  # _origen: r6v-I-03 (controles)
    assert human_request_vetoed(text), text


@pytest.mark.parametrize("text", REFERRAL_AND_REQUEST[:3])
def test_la_recomendacion_con_peticion_avisa_a_ventas(fresh, text: str) -> None:  # _origen: r6v-I-03
    c = fresh(llm=scripted(HUMAN_TURN))
    r = talk(c, text)[-1]
    assert "Avisé a un asesor" in r.text and notices(c, "asesor_"), r.text


def test_la_recomendacion_sola_no_avisa(fresh) -> None:  # _origen: r6v-I-03 (control)
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, "Mi asesor de Huawei me recomendó con ustedes")
    assert not notices(c, "asesor_")


# ======================================================================= r6v-I-12: ni bot ni asesor
NEITHER = ["Prefiero no hablar con un bot ni con un asesor, solo mándenme la info",
           "No me gusta hablar con bots ni con vendedores, solo díganme el precio",
           "No quiero hablar con un bot ni con un asesor"]
NOT_A_BOT = ["Prefiero no hablar con un bot", "No me gusta hablar con bots",
             "No me gusta hablar con bots, ¿cuánto cuesta reparar una ONT?",
             "Prefiero no hablar con un bot, ni modo, pásame con un asesor", "No quiero bot ni nada, quiero un asesor",
             "Prefiero no hablar con un bot, tampoco con una grabación, quiero una persona"]


@pytest.mark.parametrize("text", NEITHER)
def test_rechazar_al_bot_y_al_asesor_no_pide_asesor(text: str) -> None:  # _origen: r6v-I-12
    assert not asks_for_human(text), text


@pytest.mark.parametrize("text", NOT_A_BOT)
def test_rechazar_solo_al_bot_pide_asesor(text: str) -> None:  # _origen: r6v-I-12 (controles)
    assert asks_for_human(text), text


@pytest.mark.parametrize("text", NEITHER[:2])
def test_rechazar_al_bot_y_al_asesor_no_avisa(fresh, text: str) -> None:  # _origen: r6v-I-12
    c = fresh()
    talk(c, text)
    assert not notices(c, "asesor_")


# ======================================================== r6v-I-13: variantes de pedir asesor
ASKS_HUMAN = ["El área comercial por favor", "Regrésenme la llamada por favor", "Devuélvanme la llamada por favor",
              "Me gustaría una asesoría", "Regrésame la llamada", "El departamento de ventas por favor",
              "Me gustaría recibir asesoría", "Nos gustaría tener una asesoría"]
NOT_ASKS_HUMAN = ["Nos gustaría dar asesoría", "El área de producción ya las revisó", "El área comercial ya me contactó",
                  "Ya me regresaron la llamada", "Me devolvieron la llamada", "¿Les gustaría una asesoría?",
                  "Necesito regresarle la llamada a mi jefe", "Quisiera devolverles la llamada"]


@pytest.mark.parametrize("text", ASKS_HUMAN)
def test_variantes_de_pedir_asesor(text: str) -> None:  # _origen: r6v-I-13
    assert asks_for_human(text), text


@pytest.mark.parametrize("text", NOT_ASKS_HUMAN)
def test_variantes_que_no_piden_asesor(text: str) -> None:  # _origen: r6v-I-13 (controles)
    assert not asks_for_human(text), text


@pytest.mark.parametrize("text", ASKS_HUMAN[:4])
def test_variantes_de_pedir_asesor_avisan(fresh, text: str) -> None:  # _origen: r6v-I-13
    c = fresh()
    r = talk(c, text)[-1]
    assert "Avisé a un asesor" in r.text and notices(c, "asesor_"), r.text


def test_regresenme_la_llamada_pasa_la_pausa(fresh) -> None:  # _origen: r6v-I-13
    c = fresh(rate=2)
    talk(c, LOT, "Gracias", "ok", "Regrésenme la llamada por favor")
    assert notices(c, "asesor_")


# ================================================== r6v-I-07 y r6v-Q2-06: preguntas indirectas en la KB local
INDIRECT_FAQ = [("Quisiera saber si tienen garantía", "faq_garantia"),
                ("Quisiera saber si hacen envíos a Monterrey", "faq_envios"),
                ("Me gustaría saber si atienden lotes de 500 equipos", "faq_lotes"),
                ("Quisiera saber si trabajan con ZTE", "faq_marcas"), ("Mi duda es si tienen factura", "faq_factura"),
                ("Les pregunto si tienen tiempos de entrega rápidos", "faq_tiempos"),
                ("Me gustaría saber si trabajan ZTE", "faq_marcas"),
                ("Quisiera saber si tienen factura", "faq_factura"),
                ("Hola, quisiera saber si hay garantía en las reparaciones", "faq_garantia"),
                ("Quería saber si están abiertos el sábado", "faq_ubicacion"),
                ("¿A qué hora cierran?", "faq_ubicacion"), ("¿Atienden los sábados?", "faq_ubicacion")]
LAB_QUESTIONS = ["Quisiera saber si están en Puebla", "Quisiera saber si tienen sucursal en Monterrey",
                 "Quisiera saber si tienen oficina", "Quería saber si tienen sucursal en Monterrey",
                 "Me gustaría saber si cubren Monterrey", "Me pregunto si tienen sucursal en Monterrey",
                 "Están en la CDMX verdad", "Cubren Monterrey", "Atienden Mérida", "Tienen algo en Guadalajara",
                 "Quisiera saber si recogen en Puebla", "Quisiera saber si quedan cerca de Toluca",
                 "Mi duda es si están en Puebla", "Quisiera saber si van a Querétaro", "¿Dónde están?"]


@pytest.mark.parametrize("text", [t for t, _ in INDIRECT_FAQ[:9]] + [
    "Quisiera saber si quedan bien después de repararlas", "¿Atienden ONT de Megacable en Monterrey?",
    "Quisiera saber si reparan OLT", "Quiero saber si dan factura", "Quisiera saber si tienen precio por volumen",
    "Cubren la garantía", "Atienden Huawei", "Quisiera saber si pueden reparar 30 ONT",
    "Estamos en Puebla, quisiera saber si recogen"])
def test_saber_si_sin_lugar_no_pregunta_por_el_laboratorio(text: str) -> None:  # _origen: r6v-I-07, r6v-Q2-06
    assert not asks_about_lab(text), text


@pytest.mark.parametrize("text", LAB_QUESTIONS)
def test_saber_si_con_lugar_o_sede_si_pregunta_por_el_laboratorio(text: str) -> None:  # r6v-I-07, -Q2-06 (controles)
    assert asks_about_lab(text), text


@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize(("text", "faq_id"), INDIRECT_FAQ)
def test_pregunta_indirecta_recibe_la_faq_del_tema(fresh, text: str, faq_id: str, kb_name: str) -> None:
    """_origen: r6v-I-07, r6v-Q2-06. Con la KB de fábrica y con la llena: la FAQ del tema, no la de ubicación (salvo el
    horario, que va en la de ubicación)."""
    data, kb = KBS[kb_name]
    assert ask(fresh(kb=data), text).text == faq(kb, faq_id)


@pytest.mark.parametrize("text", ["Los equipos están abiertos, ¿los reparan?", "Las ONT llegan abiertas"])
def test_equipos_abiertos_no_es_el_horario(fresh, text: str) -> None:  # _origen: r6v-Q2-06 (controles)
    assert ask(fresh(), text).text != faq(KB, "faq_ubicacion")


@pytest.mark.parametrize("text", ["Quisiera saber si están en Puebla", "Quisiera saber si tienen sucursal en Monterrey"])
def test_saber_si_estan_en_un_lugar_sigue_con_la_ubicacion(fresh, text: str) -> None:  # r6v-I-07 (controles)
    assert ask(fresh(), text).text == faq(KB, "faq_ubicacion")


@pytest.mark.parametrize(("text", "faq_id"), [("Quisiera saber si hacen envíos a Monterrey", "faq_envios"),
                                              ("Quisiera saber si tienen garantía", "faq_garantia")])
def test_pregunta_indirecta_con_la_solicitud_registrada(fresh, text: str, faq_id: str) -> None:  # _origen: r6v-I-07
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text.startswith(faq(KB, faq_id)), r.text
    assert [ld["location"] for ld in c.db.list_leads()] == ["Puebla, Puebla"]


def test_pregunta_indirecta_a_media_captura(fresh) -> None:  # _origen: r6v-Q2-06
    c = fresh()
    r = talk(c, PARTIAL, "Quisiera saber si tienen garantía")[-1]
    assert r.text.startswith(faq(KB, "faq_garantia")) and not c.db.list_leads(), r.text


@pytest.mark.parametrize("text", ["Quisiera saber si tienen garantía", "Mi duda es si tienen factura",
                                  "Les pregunto si tienen tiempos de entrega rápidos",
                                  "Quisiera saber si tienen garantía, tengo 40 ONT"])
def test_la_pregunta_indirecta_de_una_oracion_es_pregunta(text: str) -> None:  # _origen: r6v-I-07
    assert is_question(text), text


@pytest.mark.parametrize("text", ["Hola, quisiera saber si tienen garantía. Tengo 40 ONT Huawei HG8245H que no "
                                  "encienden en Puebla, Puebla", "Tengo 20 ONT. Quisiera saber si tienen garantía",
                                  "Quisiera cotizar 20 ONT", "Quiero saber el precio"])
def test_varias_oraciones_o_sin_si_no_es_pregunta_indirecta(text: str) -> None:  # _origen: r6v-I-07 (controles)
    assert not is_question(text), text


def test_pregunta_y_datos_completos_registran(fresh) -> None:  # _origen: r6v-I-07 (control)
    r = talk(fresh(), "Hola, quisiera saber si tienen garantía. Tengo 40 ONT Huawei HG8245H que no encienden en "
                      "Puebla, Puebla")[-1]
    assert r.folio == F1, r.text


# =============================================================== r6v-I-08: tarjetas de OLT no son pago
OLT_CARDS = ["¿Aceptan tarjetas de OLT para reparar?", "¿Aceptan tarjetas Huawei?",
             "¿Pagan por las tarjetas que no tienen reparación?", "¿Reciben tarjetas de OLT?",
             "¿Aceptan tarjetas PON?", "¿Aceptan tarjetas dañadas?", "¿Cuánto cobran por reparar tarjetas de OLT?",
             "¿Cobran por revisar tarjetas GPON?", "¿Cuánto cobran por reparar tarjetas?", "¿Aceptan tarjetas de OLT también?"]
PAYMENT_CARDS = ["¿Aceptan tarjeta de crédito?", "¿Aceptan tarjetas?", "¿Aceptan tarjetas de débito?",
                 "¿Aceptan tarjetas o solo efectivo?", "¿Aceptan pago con tarjeta?", "¿Se puede pagar con tarjeta?",
                 "¿Les puedo pagar con tarjetas?", "¿Cobran con tarjeta?"]


def _local(text: str) -> str:
    """El texto como lo ven las regex de _local_turn."""
    return " " + " ".join(norm(text).translate({ord(ch): " " for ch in "¿?¡!.,;:"}).split()) + " "


@pytest.mark.parametrize("text", OLT_CARDS)
def test_tarjetas_de_equipo_no_son_forma_de_pago(text: str) -> None:  # _origen: r6v-I-08
    assert not Q._PAYMENT_RE.search(_local(text)), text


@pytest.mark.parametrize("text", PAYMENT_CARDS)
def test_pagar_con_tarjeta_sigue_siendo_forma_de_pago(text: str) -> None:  # _origen: r6v-I-08 (controles)
    assert Q._PAYMENT_RE.search(_local(text)), text


@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize("text", OLT_CARDS[:4])
def test_tarjetas_de_olt_reciben_la_faq_de_equipos(fresh, text: str, kb_name: str) -> None:  # _origen: r6v-I-08
    data, kb = KBS[kb_name]
    assert ask(fresh(kb=data), text).text == faq(kb, "faq_equipos")


def test_cuanto_cobran_por_tarjetas_de_olt_sin_formas_de_pago(fresh) -> None:  # _origen: r6v-I-08
    r = ask(fresh(), "¿Cuánto cobran por reparar tarjetas de OLT?")  # contesta el precio y empieza la captura
    assert r.text.startswith(faq(KB, "faq_precio")) and "formas de pago" not in r.text.lower(), r.text


def test_tarjetas_de_olt_con_la_solicitud_registrada(fresh) -> None:  # _origen: r6v-I-08
    r = talk(fresh(), LOT, "¿Aceptan tarjetas de OLT también?")[-1]
    assert "formas de pago" not in r.text.lower(), r.text


@pytest.mark.parametrize("text", PAYMENT_CARDS[:4])
def test_aceptan_tarjeta_recibe_las_formas_de_pago(fresh, text: str) -> None:  # _origen: r6v-I-08 (controles)
    assert ask(fresh(), text).text == msg.payment_methods_reply(KB)


# =========================================================== r6v-I-09: la promoción del anuncio no es un descuento
@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize("text", ["Vi su promoción en Facebook, ¿reparan ONT ZTE?",
                                  "Hola, vi la promoción, ¿qué equipos reparan?", "Vi su promo en Facebook, ¿reparan OLT?"])
def test_la_promocion_del_anuncio_no_es_pregunta_por_descuentos(fresh, text: str, kb_name: str) -> None:
    """_origen: r6v-I-09. Se contesta la pregunta (FAQ de equipos), con la KB de fábrica y con la llena."""
    data, kb = KBS[kb_name]
    assert ask(fresh(kb=data), text).text == faq(kb, "faq_equipos")


@pytest.mark.parametrize("text", ["¿Tienen alguna promoción?", "¿Hay promociones por volumen?",
                                  "Vi su promoción, ¿sigue vigente?", "Vi la promoción, ¿en qué consiste?",
                                  "Vi su promoción, ¿tienen descuento por volumen?"])
def test_preguntar_por_la_promocion_sigue_siendo_descuento(fresh, text: str) -> None:  # _origen: r6v-I-09 (controles)
    r = ask(fresh(), text)
    assert "descuento" in r.text and not r.text.startswith("Sí"), r.text


def test_la_promocion_y_donde_estan(fresh) -> None:  # _origen: r6v-I-09 (control)
    assert ask(fresh(), "Hola, vi la promoción de reparación de ONT, ¿dónde están?").text == faq(KB, "faq_ubicacion")


# =================================================== r6v-README-02: la solicitud del formulario desde el chat
FORM_WA = ["5215555550123", "525555550123"]


def form_lead(c: Any, phone: str = "555 555 0123") -> None:
    """Solicitud por el formulario de la landing (se guarda como 52 + 10 dígitos)."""
    from app.routers import landing
    landing._form_hits.clear()
    body = {"contact_name": "Prueba Ficticia", "company": "ISP de Ejemplo", "phone": phone,
            "email": "prueba@example.com", "equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 150,
            "symptoms": "No encienden", "location": "Toluca, Estado de México", "privacy_consent": True}
    r = TestClient(create_app(c)).post("/api/leads", json=body)
    assert r.status_code < 300, r.text
    assert statuses(c) == ["nuevo"]


@pytest.mark.parametrize("who", FORM_WA)
@pytest.mark.parametrize("text", ["Cancela mi solicitud", "Ya no la necesito"])
def test_cancelar_desde_el_chat_la_solicitud_del_formulario(fresh, who: str, text: str) -> None:  # r6v-README-02
    c = fresh()
    form_lead(c)
    r = talk(c, text, who=who)[-1]
    assert f"cancelé tu solicitud con folio *{F1}*" in r.text and statuses(c) == ["cancelado_por_cliente"], r.text


@pytest.mark.parametrize("who", FORM_WA)
def test_no_gracias_pregunta_por_la_solicitud_del_formulario(fresh, who: str) -> None:  # _origen: r6v-README-02
    c = fresh()
    form_lead(c)
    assert msg.confirm_cancel(F1) in talk(c, "no gracias", who=who)[-1].text and statuses(c) == ["nuevo"]
    talk(c, "sí", who=who)
    assert statuses(c) == ["cancelado_por_cliente"]


@pytest.mark.parametrize("who", FORM_WA)
def test_cual_es_mi_folio_nombra_la_solicitud_del_formulario(fresh, who: str) -> None:  # _origen: r6v-README-02
    c = fresh()
    form_lead(c)
    assert msg.folio_reminder(F1) in talk(c, "¿Cuál es mi folio?", who=who)[-1].text


@pytest.mark.parametrize("who", FORM_WA)
def test_baja_y_reactivar_la_solicitud_del_formulario(fresh, who: str) -> None:  # _origen: r6v-README-02
    c = fresh()
    form_lead(c)
    talk(c, "No me contacten", who=who)
    assert statuses(c) == ["cancelado_por_cliente"]
    talk(c, "reactivar", who=who)
    assert statuses(c) == ["nuevo"]


def test_sin_solicitud_del_formulario_no_hay_nada_que_cancelar(fresh) -> None:  # r6v-README-02 (control)
    c = fresh()
    form_lead(c, phone="555 555 0199")  # otro número
    assert msg.nothing_to_cancel() in talk(c, "Cancela mi solicitud", who=FORM_WA[0])[-1].text
    assert statuses(c) == ["nuevo"]


# ======================================================= r6v-README-03: baja -> asesor -> 'me equivoqué'
FULL = "Quiero cotizar 40 ONT Huawei HG8245H que no encienden, estamos en Puebla, Puebla"
WITHDRAW_HUMAN = ["Perdón, me equivoqué, no quería un asesor", "No quería un asesor", "Me equivoqué de botón",
                  "No, no quiero asesor", "No necesito un asesor", "No pedí un asesor", "Me equivoqué de opción",
                  "No quería hablar con un asesor", "No buscaba un asesor"]


@pytest.mark.parametrize("text", WITHDRAW_HUMAN)
def test_retirar_la_peticion_de_asesor(text: str) -> None:  # _origen: r6v-README-03
    assert withdraws_human_request(text) and not retracts_cancel(text), text


@pytest.mark.parametrize("text", ["Me equivoqué", "fue un error", "reactivar", "No quería cancelar, reactívenla",
                                  "Quiero un asesor", "No quería un asesor, quiero reactivar mi solicitud",
                                  "El asesor no me ha contactado"])
def test_no_retiran_la_peticion_de_asesor(text: str) -> None:  # _origen: r6v-README-03 (controles)
    assert not withdraws_human_request(text), text


@pytest.mark.parametrize("asesor", ["pásame con un asesor", "asesor"])
@pytest.mark.parametrize("text", ["Perdón, me equivoqué, no quería un asesor", "No, no quiero asesor"])
def test_no_queria_un_asesor_restablece_la_baja(fresh, asesor: str, text: str) -> None:  # _origen: r6v-README-03
    c = fresh()
    talk(c, FULL, "No me contacten", asesor)
    assert notices(c, "asesor_") and len(notices(c, "baja_")) == 1
    r = talk(c, text)[-1]
    assert r.text == msg.opt_out_ack(None, notified=True), r.text
    assert statuses(c) == ["cancelado_por_cliente"] and len(notices(c, "baja_")) == 2


@pytest.mark.parametrize("asesor", ["pásame con un asesor", "asesor"])
@pytest.mark.parametrize("text", ["Me equivoqué", "fue un error"])
def test_me_equivoque_tras_baja_y_asesor_confirma(fresh, asesor: str, text: str) -> None:  # _origen: r6v-README-03
    c = fresh()
    talk(c, FULL, "No me contacten", asesor)
    assert talk(c, text)[-1].text == msg.confirm_reactivation(F1) and statuses(c) == ["cancelado_por_cliente"]
    talk(c, "reactivar")
    assert statuses(c) == ["nuevo"]


def test_reactivar_tras_baja_y_asesor_reactiva(fresh) -> None:  # _origen: r6v-README-03 (control)
    c = fresh()
    talk(c, FULL, "No me contacten", "asesor", "reactivar")
    assert statuses(c) == ["nuevo"]


def test_cancelar_y_me_equivoque_reactiva_directo(fresh) -> None:  # _origen: r6v-README-03 (control del diseño)
    c = fresh()
    talk(c, FULL, "Cancela mi solicitud", "Me equivoqué")
    assert statuses(c) == ["nuevo"]


def test_tras_un_lote_nuevo_no_queria_un_asesor_no_da_de_baja(fresh) -> None:  # _origen: r6v-README-03 (control)
    c = fresh()
    talk(c, FULL, "No me contacten", "asesor", "cotizar", LOT)
    assert statuses(c) == ["cancelado_por_cliente", "nuevo"]
    talk(c, "No quería un asesor")
    assert statuses(c) == ["cancelado_por_cliente", "nuevo"] and len(notices(c, "baja_")) == 1


# ============================================= r7-integrador-Q1: el mismo otro lote repetido a media captura
@pytest.mark.parametrize("extra", ["Tengo 30 más", "También tengo 30 STB"])
def test_el_mismo_otro_lote_repetido_cuenta_como_intento(fresh, extra: str) -> None:  # _origen: r7-integrador-Q1
    """El primero recibe el aviso del otro lote sin contar; repetirlo igual cuenta, y al segundo intento se ofrece
    *asesor* en lugar de repetir el aviso sin fin."""
    c = fresh()
    replies = talk(c, PARTIAL, extra, extra, extra)
    offer = msg.offer_human_for_field("location")
    assert "otro lote" in replies[1].text and offer not in replies[1].text, replies[1].text
    assert offer not in replies[2].text and offer in replies[3].text, replies[3].text
    assert not c.db.list_leads()


@pytest.mark.parametrize("lots", [["Tengo 30 más", "Tengo 40 más", "Tengo 50 más"],
                                  ["También tengo 30 STB", "También tengo 50 OLT", "También tengo 10 STB"]])
def test_otro_lote_distinto_sigue_sin_contar(fresh, lots: list[str]) -> None:  # _origen: r7-integrador-Q1 (control)
    c = fresh()
    replies = talk(c, PARTIAL, *lots)
    assert all("otro lote" in r.text for r in replies[1:]), [r.text for r in replies]
    assert not any(msg.offer_human_for_field("location") in r.text for r in replies)
    assert talk(c, "Puebla, Puebla")[-1].folio == F1


# ================================================================================================ rendimiento
def _patologico(unidad: str) -> str:
    return (unidad * (TOPE // len(unidad) + 1))[:TOPE - 2] + " x"


_FUNCIONES = {"is_opt_out": is_opt_out, "prefers_contact_channel": prefers_contact_channel,
              "contact_preference": contact_preference, "maybe_cancel": maybe_cancel,
              "is_explicit_cancel": is_explicit_cancel, "leave_answer": leave_answer, "declines_offer": declines_offer,
              "withdraws_human_request": withdraws_human_request, "asks_for_human": asks_for_human,
              "human_request_vetoed": human_request_vetoed, "asks_about_lab": asks_about_lab,
              "is_question": is_question, "_PAYMENT_RE": Q._PAYMENT_RE.search,
              "_PROMO_SOURCE_RE": Q._PROMO_SOURCE_RE.search, "_PROMO_ASK_RE": Q._PROMO_ASK_RE.search,
              "_HOURS_Q_RE": Q._HOURS_Q_RE.search}
_UNIDADES = ["no me llamen ni ", "por whatsapp ", "por la ", "me la mandan por ", "dejen de estar ", "ya no esten ",
             "no me ", "dejenlo ", "dejenlo, ya no ", "ya lo arreglamos ", "ya no hay que ", "las ",
             "ya las mandamos a reparar con otro ", "no le sigan con la ", "detengan la ", "quien me atiende ",
             "ni con un ", "regresenme la llamada ", "me gustaria una ", "me equivoque, no queria ",
             "quisiera saber si ", "les pregunto si ", "tienen sucursal en ", "aceptan tarjetas de ", "pagan por las ",
             "vi su promocion ", "estan abiertos ", "a", " ", "mmm", ", ", "si "]


@pytest.mark.parametrize("nombre", sorted(_FUNCIONES))
@pytest.mark.parametrize("unidad", _UNIDADES)
def test_regex_de_la_ronda_7_sin_retroceso(nombre: str, unidad: str) -> None:
    """_origen: todos los de este archivo (regla de la ronda: ninguna regex nueva con retroceso catastrófico). 4096
    caracteres patológicos en menos de 0.5 s por llamada; las regex de _local_turn, sobre el texto ya normalizado."""
    fn = _FUNCIONES[nombre]
    for texto in (_patologico(unidad), unidad * (TOPE // len(unidad))):
        texto = f" {texto} " if nombre.startswith("_") else texto
        assert _segundos(fn, texto) < LIMITE, (nombre, unidad)


def test_turno_con_texto_largo(fresh) -> None:  # _origen: r6v-I-02, r6v-I-07, r6v-I-08, r6v-I-09, r6v-README-03
    c = fresh()
    talk(c, LOT, "Ya no la vamos a necesitar")
    agent = c.agent
    assert _segundos(agent.handle_message, WHO, _patologico("dejenlo, ya no ")) < 5 * LIMITE
    for i, unidad in enumerate(("quisiera saber si ", "aceptan tarjetas de ", "vi su promocion ", "estan abiertos ",
                                "me equivoque, no queria ", "no me llamen ni ")):
        assert _segundos(agent.handle_message, f"{WHO}{i}", _patologico(unidad)) < 5 * LIMITE
