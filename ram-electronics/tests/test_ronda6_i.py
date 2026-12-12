"""Ronda 6, grupo I: intenciones del prospecto y respuestas de la KB local. Cada prueba cita el hallazgo que la originó
(`_origen`):

- reverif-B2-04: 'Ya no quiero nada', 'Déjenlo así', 'Ya lo resolvimos', 'Ya las reparó otro', 'Ya no siga con la
  cotización' y 'Ya no hay que cotizar nada' recibían already_registered (un asesor te contactará) o 'sigue registrada'.
- reverif-B2-05: 'Me marcas?', 'Márcame porfa', 'Me regresan la llamada?', 'Me marcan al 55…', '¿Me marcan? Es
  urgente' no pedían asesor.
- reverif-B2-06: 'Área comercial por favor', 'Con el área de ventas', 'Prefiero no hablar con un bot' no pedían asesor.
- reverif-B2-07: la baja con el auxiliar 'estar' ('Ya no me estén llamando', 'No quiero que un asesor me esté
  marcando', 'Dejen de estar llamando') no era baja.
- reverif-B2-13: 'Necesito asesoría' no pedía asesor.
- reverif-B2-17: 'como las mando' con el modelo en intent cotizar y 'donde las dejo' en la KB local.
- reverif-B2-26 y reverif-new-B2#23: '¿aceptan transferencia?' recibía el dato de facturación ('Sí, emitimos factura').
- reverif-B2-30: con el modelo marcando wants_human, 'Mi asesor de Huawei me recomendó con ustedes' avisaba a ventas.
- reverif-B2-32: datos nuevos después del registro ('Algunas tienen la carcasa rota', 'Mi nombre es…') recibían
  already_registered en lugar de 'desde aquí no puedo modificarla'.
- reverif-new-B2#18: bajas explícitas tomadas como preferencia de canal ('No me contacten por ningún medio, ni por
  teléfono ni por correo', 'Ya no me escriban, solo quiero darme de baja').
- reverif-new-B2#19 (no se reproduce: lo corrigió la ronda 5 A2): reactivar tras una baja con varias solicitudes.
- reverif-new-B2#22: '¿Ustedes pagan el envío?' recibía "Sí, recibimos equipos…" y '¿hacen descuento por volumen?',
  "Sí, atendemos lotes…".
- r5-A2-integrador#1: 'Perdón, asesor por favor' no pedía asesor (en la pausa se descartaba).
- r5-G1-integrador#4: 'No me llamen, prefiero que el asesor me mande mensaje' se vetaba como petición de asesor.

Los teléfonos son ficticios (555) y los correos, de dominios de ejemplo."""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.agents import whatsapp_qualifier as Q
from app.agents.whatsapp_qualifier import asks_for_human, limit_pass
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import (declines_human, human_request_vetoed, is_opt_out, leaves_as_is, maybe_cancel,
                       prefers_contact_channel)
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_entrada_ronda4 import _relleno, _sent, _talk, hilos  # noqa: F401  (hilos es un fixture)
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos

WHO = "5215550000601"
LOT = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, en Puebla, Puebla"
F1 = "RAM-000001"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase.load(KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(copy.deepcopy(_RAW)))
QUOTE_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True)
OTHER_TURN = agent_turn("Claro, quedo atento.", intent="otro")
HUMAN_TURN = agent_turn("Claro, un asesor te contactará.", intent="hablar_con_humano", wants_human=True)


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite el último."""
    it = itertools.chain(turns, itertools.repeat(turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base y su carpeta de avisos; `kb` es un dict de KB que se escribe a disco."""
    counter = itertools.count()

    def _make(llm: Any = None, kb: dict[str, Any] | None = None) -> Any:
        d = tmp_path / f"c{next(counter)}"
        d.mkdir(parents=True)
        kb_path = None
        if kb is not None:
            kb_path = d / "kb.json"
            kb_path.write_text(json.dumps(kb, ensure_ascii=False), encoding="utf-8")
        return make_container(llm=llm, kb_path=kb_path, db_path=d / "leads.db", notifications_dir=d / "avisos")
    return _make


def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def ask(c: Any, text: str) -> Any:
    """La pregunta después de un saludo (la primera respuesta lleva la presentación del asistente)."""
    return talk(c, "Hola", text)[-1]


def statuses(c: Any) -> list[str]:
    with c.db.connect() as con:
        return [r["status"] for r in con.execute("SELECT status FROM leads ORDER BY id").fetchall()]


def notices(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return sorted(p.name for p in d.glob(f"{prefix}*.md")) if d.exists() else []


def kb_with(**values: Any) -> dict[str, Any]:
    """KB llena (filled_kb_data) con los valores dados por ruta: kb_with(**{'commercial.invoicing': '…'})."""
    data = filled_kb_data(copy.deepcopy(_RAW))
    for dotted, value in values.items():
        node = data
        *parents, leaf = dotted.split(".")
        for key in parents:
            node = node[key]
        node[leaf] = value
    return data


# =========================================================================== reverif-B2-04: retirar la solicitud
WITHDRAWALS = ["Ya no quiero nada", "Déjenlo así", "Mejor déjenlo así", "Ya lo resolvimos", "Ya las reparó otro",
               "Ya no siga con la cotización", "Ya no hay que cotizar nada", "Ya no queremos nada, gracias",
               "Ya resolvimos el problema", "Ya los arreglamos nosotros"]
NOT_WITHDRAWALS = ["Ya no quiero nada más, gracias", "Ya las mandamos", "Ya no encienden", "Ya no marcan señal",
                   "Ya reparamos más de diez mil tarjetas para Telmex", "Déjenme ver y les aviso", "Ya lo resolvimos?",
                   "Ya no siguen prendiendo", "Ya quedó, gracias"]


@pytest.mark.parametrize("text", WITHDRAWALS)
def test_retirar_la_solicitud_es_cancelacion_probable(text: str) -> None:  # _origen: reverif-B2-04
    assert maybe_cancel(text), text


@pytest.mark.parametrize("text", NOT_WITHDRAWALS)
def test_datos_y_agradecimientos_no_retiran_la_solicitud(text: str) -> None:  # _origen: reverif-B2-04 (control)
    assert not maybe_cancel(text), text


@pytest.mark.parametrize("llm", [None, "otro"])
@pytest.mark.parametrize("text", ["Ya no quiero nada", "Déjenlo así", "Ya lo resolvimos", "Ya las reparó otro",
                                  "Ya no siga con la cotización", "Ya no hay que cotizar nada"])
def test_retirar_la_solicitud_pregunta_si_cancela(fresh, text: str, llm: str | None) -> None:  # reverif-B2-04
    """Nunca 'un asesor te contactará' ni 'sigue registrada': se pregunta y no se cancela sin confirmar."""
    c = fresh(llm=scripted(QUOTE_TURN, OTHER_TURN) if llm else None)
    talk(c, LOT)
    r = talk(c, text)[-1]
    assert r.text == msg.confirm_cancel(F1), r.text
    assert statuses(c) == ["nuevo"]


def test_dejenlo_asi_despues_de_no_puedo_modificarla_la_conserva(fresh) -> None:  # _origen: reverif-B2-04
    """El riesgo que señaló el verificador: tras 'desde aquí no puedo modificarla', 'Déjenlo así' la deja como está."""
    c = fresh()
    talk(c, LOT)
    assert talk(c, "Algunas tienen la carcasa rota")[-1].text == msg.registered_no_changes(F1)
    r = talk(c, "Déjenlo así")[-1]
    assert "cancelar" not in r.text.lower() and statuses(c) == ["nuevo"], r.text


def test_dejenlo_asi_como_respuesta_a_la_confirmacion_conserva(fresh) -> None:  # _origen: reverif-B2-04
    c = fresh()
    talk(c, LOT)
    assert talk(c, "Ya no va")[-1].text == msg.confirm_cancel(F1)
    r = talk(c, "Déjenlo así")[-1]
    assert r.text == msg.cancel_kept(F1) and statuses(c) == ["nuevo"], r.text


def test_dejenlo_asi_solo_con_la_frase_entera() -> None:  # _origen: reverif-B2-04 (control)
    assert leaves_as_is("Mejor déjenlo así") and leaves_as_is("Déjenlo para después")
    assert not leaves_as_is("Déjenme ver") and not leaves_as_is("Déjenlo así, pero llámenme")


# ======================================================================= reverif-B2-05/06/13: pedir un asesor
ASKS_HUMAN = ["Me marcas?", "Márcame porfa", "Me regresan la llamada?", "Me devuelven la llamada",
              "¿Me pueden regresar la llamada?", "Me marcan al 5550001234", "Me llaman por favor, es urgente",
              "¿Me marcan? Es urgente", "Me marcan porfa", "Márcanos por favor",
              "Con el área comercial", "Área comercial por favor", "Con el área de ventas por favor",
              "Con el departamento de ventas", "Prefiero no hablar con un bot", "No me gusta hablar con bots",
              "No quiero seguir hablando con una máquina", "Necesito asesoría", "Quiero asesoría",
              "Quisiera asesoría por favor"]
NOT_ASKS_HUMAN = ["Me marcan error las ONT", "Me llamo Ana", "Ya me regresaron la llamada", "Me devolvieron la llamada",
                  "El área comercial de mi empresa pidió cotizar", "Soy del área de ventas de un ISP",
                  "No me gusta que las ONT se reinicien", "Prefiero no hablar de precios todavía", "No necesito asesoría",
                  "Damos asesoría a nuestros clientes", "¿Ofrecen asesoría?", "Me marca error de LOS"]


@pytest.mark.parametrize("text", ASKS_HUMAN)
def test_peticiones_de_asesor_de_la_ronda_6(text: str) -> None:  # reverif-B2-05, reverif-B2-06, reverif-B2-13
    assert asks_for_human(text), text


@pytest.mark.parametrize("text", NOT_ASKS_HUMAN)
def test_no_son_peticiones_de_asesor(text: str) -> None:  # reverif-B2-05, -06, -13 (controles)
    assert not asks_for_human(text), text


@pytest.mark.parametrize("text", ["Me marcas?", "Área comercial por favor", "Necesito asesoría",
                                  "Prefiero no hablar con un bot"])
def test_la_peticion_avisa_a_ventas(fresh, text: str) -> None:  # reverif-B2-05, reverif-B2-06, reverif-B2-13
    c = fresh()
    r = talk(c, text)[-1]
    assert "Avisé a un asesor" in r.text and notices(c, "asesor_"), r.text


# ============================================================================ reverif-B2-07: baja con 'estar'
STAR_OPT_OUTS = ["No quiero que ningún asesor me esté llamando", "No quiero que me esté llamando un asesor",
                 "No quiero que un asesor me esté marcando", "No quiero que me estén llamando",
                 "Ya no me estén llamando por favor", "Ya no me estén marcando", "No me estén llamando",
                 "Dejen de estar llamando", "Dejen de estarme marcando", "Ya no me anden llamando",
                 "No me estén mandando mensajes", "Ya no me estés llamando"]
STAR_CONTROLS = ["Ya no me están marcando señal las ONT", "No me están llamando y ya pasaron 3 días",
                 "Que me estén llamando está bien", "Las ONT ya no están marcando", "No me estén hablando de precios"]


@pytest.mark.parametrize("text", STAR_OPT_OUTS)
def test_baja_con_perifrasis_de_estar(text: str) -> None:  # _origen: reverif-B2-07
    assert is_opt_out(text) and not prefers_contact_channel(text), text


@pytest.mark.parametrize("text", STAR_CONTROLS)
def test_el_indicativo_no_es_baja(text: str) -> None:  # _origen: reverif-B2-07 (controles)
    assert not is_opt_out(text), text


@pytest.mark.parametrize("text", ["Ya no me estén llamando por favor", "No quiero que un asesor me esté marcando"])
def test_baja_con_estar_cancela_la_solicitud(fresh, text: str) -> None:  # _origen: reverif-B2-07
    c = fresh()
    talk(c, LOT)
    talk(c, text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_")


# ======================================================================= reverif-B2-17: cómo y dónde entregar
@pytest.mark.parametrize("text", ["como las mando", "como los mando", "como te las envio"])
def test_como_las_mando_con_intent_cotizar(fresh, text: str) -> None:  # _origen: reverif-B2-17
    send = agent_turn("Puedes enviarlos por paquetería; un asesor te indica la dirección.", intent="cotizar",
                      wants_quote=True)
    c = fresh(llm=scripted(QUOTE_TURN, send))
    talk(c, LOT)
    r = talk(c, text)[-1]
    assert "paquetería" in r.text and "sigue registrada" not in r.text and statuses(c) == ["nuevo"], r.text


@pytest.mark.parametrize("text", ["donde las dejo", "¿Dónde las dejamos?", "¿A dónde se los entrego?"])
def test_donde_las_dejo_contesta_la_ubicacion(fresh, text: str) -> None:  # _origen: reverif-B2-17
    r = ask(fresh(), text)
    assert r.text.startswith("Estamos en"), r.text


# ========================================================= reverif-B2-26, reverif-new-B2#23: formas de pago
PAYMENT_QUESTIONS = ["¿aceptan transferencia?", "¿se puede pagar con tarjeta?", "¿Aceptan pago en efectivo?",
                     "¿Cuáles son las formas de pago?", "¿Cómo les pago?", "puedo pagar con tarjeta de crédito"]
RESTRICTIVE = "efectivo o tarjeta en mostrador (no aceptamos transferencias)"


@pytest.mark.parametrize("text", PAYMENT_QUESTIONS)
@pytest.mark.parametrize("payment", [None, "transferencia bancaria (SPEI) y depósito", RESTRICTIVE])
def test_forma_de_pago_no_recibe_la_facturacion(fresh, text: str, payment: str | None) -> None:
    """_origen: reverif-B2-26, reverif-new-B2#23. Con la facturación llena, la pregunta de pago no recibe 'Sí, emitimos
    factura'. El valor de la KB se cita si el guardarraíl lo deja pasar; si no (la negación 'no aceptamos
    transferencias' del valor restrictivo), la respuesta remite al asesor, nunca a una plantilla de precio."""
    values = {"commercial.invoicing": "Sí, emitimos factura CFDI 4.0."}
    if payment:
        values["commercial.payment_methods"] = payment
    r = ask(fresh(kb=kb_with(**values)), text)
    assert "factura" not in r.text.lower() and "formas de pago" in r.text.lower(), r.text
    assert r.guardrail_rules == [], r.guardrail_rules
    if payment and payment != RESTRICTIVE:
        assert payment in r.text, r.text


def test_factura_y_pago_juntos(fresh) -> None:  # _origen: reverif-B2-26
    c = fresh(kb=kb_with(**{"commercial.invoicing": "Sí, emitimos factura CFDI 4.0.",
                            "commercial.payment_methods": "transferencia bancaria (SPEI) y depósito"}))
    r = ask(c, "¿Facturan y aceptan transferencia?")
    assert "CFDI" in r.text and "SPEI" in r.text, r.text
    assert ask(fresh(), "¿Facturan y aceptan transferencia?").text == KB.faq_answer(
        next(f for f in KB.faqs() if f["id"] == "faq_factura"))


@pytest.mark.parametrize("text", ["¿Facturan?", "¿Reparan la tarjeta de control?", "¿Reparan OLT con tarjeta quemada?",
                                  "¿Reciben tarjetas PON?"])
def test_factura_y_tarjetas_de_olt_no_son_formas_de_pago(fresh, text: str) -> None:  # reverif-B2-26 (controles)
    r = ask(fresh(kb=kb_with(**{"commercial.invoicing": "Sí, emitimos factura CFDI 4.0."})), text)
    assert "formas de pago" not in r.text.lower(), r.text


# ==================================================================== reverif-new-B2#22: envío y descuentos
SHIPPING_PAYER = ["¿Ustedes pagan el envío?", "¿El envío lo pagan ustedes?", "¿El envío corre por su cuenta?",
                  "¿Ustedes pagan la paquetería?", "ustedes pagan el envio", "¿Quién paga el envío?",
                  "el flete lo pagan ustedes", "¿El envío es gratis?", "¿Cubren ustedes los gastos de envío?"]


@pytest.mark.parametrize("text", SHIPPING_PAYER)
def test_quien_paga_el_envio_no_recibe_un_si(fresh, text: str) -> None:  # _origen: reverif-new-B2#22
    r = ask(fresh(), text)
    assert not r.text.startswith("Sí") and "costo del envío" in r.text, r.text


def test_quien_paga_el_envio_cita_la_kb(fresh) -> None:  # _origen: reverif-new-B2#22
    value = "el cliente paga el envío de ida y de regreso"
    r = ask(fresh(kb=kb_with(**{"logistics.foreign_shipping.who_pays_shipping": value})), "¿Ustedes pagan el envío?")
    assert r.text == f"Sobre el costo del envío: {value}." and r.guardrail_rules == [], r.text


@pytest.mark.parametrize("text", ["hacen descuento por volumen", "¿Hay descuento por volumen?", "¿Tienen descuento?",
                                  "¿Hacen descuento si mando 200 ONT?"])
def test_descuento_no_recibe_el_si_de_los_lotes(fresh, text: str) -> None:  # _origen: reverif-new-B2#22
    r = ask(fresh(), text)
    assert not r.text.startswith("Sí") and "descuento" in r.text, r.text


def test_descuento_por_volumen_cita_la_kb_solo_si_pregunta_por_volumen(fresh) -> None:  # reverif-new-B2#22
    kb = kb_with(**{"pricing.volume_discounts": "10% de descuento a partir de 100 equipos"})
    assert ask(fresh(kb=kb), "¿Hay descuento por volumen?").text == (
        "Sobre los descuentos por volumen: 10% de descuento a partir de 100 equipos.")
    assert "10%" not in ask(fresh(kb=kb), "¿Tienen descuento por pronto pago?").text


@pytest.mark.parametrize(("text", "start"), [("¿Reciben equipos de otros estados?", "Sí, recibimos"),
                                             ("¿Atienden lotes grandes?", "Sí, atendemos lotes"),
                                             ("¿Cuánto cuesta?", "El precio")])
def test_las_demas_faq_conservan_su_respuesta(fresh, text: str, start: str) -> None:  # reverif-new-B2#22 (control)
    assert ask(fresh(), text).text.startswith(start)


def test_envio_y_precio_juntos_contestan_los_dos(fresh) -> None:  # _origen: reverif-new-B2#22
    r = ask(fresh(), "¿Quién paga el envío y cuánto cuesta la reparación?")
    assert r.text.startswith("El precio") and "costo del envío" in r.text, r.text


@pytest.mark.parametrize("kb", [KB, KB_FILLED, KnowledgeBase(kb_with(**{
    "commercial.payment_methods": "transferencia bancaria (SPEI) y depósito",
    "logistics.foreign_shipping.who_pays_shipping": "el cliente paga el envío de ida y de regreso",
    "pricing.volume_discounts": "10% de descuento a partir de 100 equipos"}))])
def test_textos_nuevos_pasan_el_guardarrail(kb: KnowledgeBase) -> None:  # reverif-B2-26, reverif-new-B2#22
    guard = OutputGuardrail(kb)
    texts = [msg.payment_methods_reply(kb), msg.payment_methods_reply(kb, quote=False), msg.shipping_cost_reply(kb),
             msg.shipping_cost_reply(kb, quote=False), msg.volume_discount_reply(kb),
             msg.volume_discount_reply(kb, quote=False), msg.volume_discount_reply(kb, volume=False)]
    for text in texts:
        assert guard.check(text).ok, (text, guard.check(text).violations)


# ======================================================================== reverif-B2-30: menciones de asesor
REFERRALS = ["Mi asesor de Huawei me recomendó con ustedes", "Un asesor de ustedes me pasó este número",
             "El asesor me dijo que les escribiera", "Mi proveedor me pasó este número",
             "Me recomendó un asesor de Huawei", "Nuestro ejecutivo nos dio su contacto"]


@pytest.mark.parametrize("text", REFERRALS)
def test_la_recomendacion_veta_el_wants_human_del_modelo(fresh, text: str) -> None:  # _origen: reverif-B2-30
    assert human_request_vetoed(text) and not asks_for_human(text), text
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, text)
    assert not notices(c, "asesor_")


@pytest.mark.parametrize("text", ["Me gustaría que alguien me orientara", "Quiero que alguien revise mi caso",
                                  "Un asesor de ustedes me pasó este número, quiero hablar con un asesor"])
def test_sin_recomendacion_decide_el_modelo(fresh, text: str) -> None:  # _origen: reverif-B2-30 (controles)
    assert not human_request_vetoed(text) or asks_for_human(text), text
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, text)
    assert notices(c, "asesor_"), text


# =========================================================================== reverif-B2-32: datos nuevos
@pytest.mark.parametrize("text", ["Algunas tienen la carcasa rota", "Varias vienen con la carcasa estrellada",
                                  "Mi nombre es Ana Ejemplo, de una cablera", "Me llamo Ana", "Unas traen el puerto roto"])
def test_dato_nuevo_tras_el_registro_no_promete_contacto(fresh, text: str) -> None:  # _origen: reverif-B2-32
    c = fresh()
    talk(c, LOT)
    r = talk(c, text)[-1]
    assert r.text == msg.registered_no_changes(F1) and statuses(c) == ["nuevo"], r.text


@pytest.mark.parametrize("text", ["Me llamo el lunes", "Gracias", "Ok"])
def test_sin_dato_nuevo_no_cambia(fresh, text: str) -> None:  # _origen: reverif-B2-32 (controles)
    c = fresh()
    talk(c, LOT)
    assert talk(c, text)[-1].text != msg.registered_no_changes(F1)


# ===================================================================== reverif-new-B2#18: baja total
TOTAL_OPT_OUTS = ["No me contacten por ningún medio, ni por teléfono ni por correo",
                  "No me llamen ni me escriban, ni por WhatsApp ni por correo",
                  "Ya no me contacten, solo quiero que me dejen de molestar", "Ya no me escriban por aquí ni me llamen",
                  "No me llamen por teléfono ni me escriban", "No me manden mensajes por WhatsApp, ya no me interesa",
                  "Ya no me escriban, solo quiero darme de baja", "No me molesten más, ni por teléfono ni por WhatsApp",
                  "Ya no me manden mensajes ni me llamen"]
STILL_PREFERENCES = ["No me llamen al celular ni a la oficina", "Ya no me llamen a este número",
                     "No me llamen ni me escriban por WhatsApp, solo por correo",
                     "No me llamen ni por teléfono ni por WhatsApp, mejor por correo",
                     "No me contacten ni por la mañana ni por la tarde, solo en la noche",
                     "No me llamen, ya no me interesa la llamada, mejor escríbanme",
                     "No me llamen, solo quiero que me manden la cotización por correo",
                     "No me llamen, solo mándenme la cotización", "No me llamen, mejor por WhatsApp"]


@pytest.mark.parametrize("text", TOTAL_OPT_OUTS)
def test_la_baja_total_no_es_preferencia(text: str) -> None:  # _origen: reverif-new-B2#18
    assert is_opt_out(text) and not prefers_contact_channel(text), text


@pytest.mark.parametrize("text", STILL_PREFERENCES)
def test_la_preferencia_con_otro_canal_sigue_siendo_preferencia(text: str) -> None:  # reverif-new-B2#18 (controles)
    assert prefers_contact_channel(text) and not is_opt_out(text), text


@pytest.mark.parametrize("text", ["No me contacten por ningún medio, ni por teléfono ni por correo",
                                  "Ya no me escriban, solo quiero darme de baja"])
def test_la_baja_total_cancela_sin_aviso_de_preferencia(fresh, text: str) -> None:  # _origen: reverif-new-B2#18
    c = fresh()
    talk(c, LOT)
    talk(c, text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_")
    assert not notices(c, "preferencia_") and not notices(c, "asesor_")


# ============================================================= reverif-new-B2#19 (no se reproduce)
def test_reactivar_tras_una_baja_con_dos_lotes_reactiva_las_dos(fresh) -> None:  # _origen: reverif-new-B2#19
    """Ya lo corrigió la ronda 5 A2 (conversaciones#4); se deja como regresión."""
    c = fresh()
    talk(c, LOT, "cotizar", "20 STB Huawei EC6108V9 que no dan video, en Puebla, Puebla", "no me contacten")
    assert statuses(c) == ["cancelado_por_cliente"] * 2
    talk(c, "no espera, me equivoqué", "reactivar")
    assert statuses(c) == ["nuevo", "nuevo"]


# ==================================================================== r5-A2-integrador#1: disculpa al inicio
APOLOGY_REQUESTS = ["Perdón, sí, asesor por favor", "Perdón, asesor por favor", "Disculpa, asesor por favor",
                    "Disculpe, un asesor por favor", "Perdón, con un asesor porfa"]
APOLOGY_CONTROLS = ["Perdón, asesor", "Perdón, el asesor me dijo que les escribiera", "Disculpa, ya hablé con un asesor",
                    "Perdón, no era para ustedes", "Disculpe, asesor"]


@pytest.mark.parametrize("text", APOLOGY_REQUESTS)
def test_disculpa_antes_de_pedir_asesor(text: str) -> None:  # _origen: r5-A2-integrador#1
    assert asks_for_human(text), text


@pytest.mark.parametrize("text", APOLOGY_CONTROLS)
def test_disculpa_sin_peticion(text: str) -> None:  # _origen: r5-A2-integrador#1 (controles)
    assert not asks_for_human(text), text


def test_disculpa_y_asesor_pasa_la_pausa(hilos) -> None:  # noqa: F811  _origen: r5-A2-integrador#1
    c, client, wa, _avisos = hilos()
    with client:
        _talk(c, client, _relleno(21))
        assert "pausar mis respuestas" in _sent(wa)[-1]
        _talk(c, client, ["Perdón, asesor por favor"], start=100)
    assert "Avisé a un asesor" in _sent(wa)[-1]


# =============================================================== r5-G1-integrador#4: un canal y que escriba
WRITE_TO_ME = ["No me llamen, mejor que un asesor me escriba", "No me marquen, que un asesor me escriba por aquí",
               "No me llamen, prefiero que el asesor me mande mensaje", "No me hablen, que me escriba alguien de ventas"]


@pytest.mark.parametrize("text", WRITE_TO_ME)
def test_vetar_un_canal_y_pedir_que_escriban_no_es_baja(text: str) -> None:  # _origen: r5-G1-integrador#4
    assert asks_for_human(text) and not human_request_vetoed(text) and not declines_human(text), text
    assert not is_opt_out(text) and prefers_contact_channel(text), text
    assert limit_pass(text) is None  # cruza la pausa como petición de asesor, no como baja


@pytest.mark.parametrize("text", ["No me llamen ni me escriban", "No quiero que ningún asesor me escriba",
                                  "Ya no me contacten"])
def test_las_bajas_siguen_siendo_bajas(text: str) -> None:  # _origen: r5-G1-integrador#4 (controles)
    assert is_opt_out(text) and not asks_for_human(text), text


@pytest.mark.parametrize("llm", [None, "humano"])
def test_vetar_un_canal_y_pedir_que_escriban_en_la_conversacion(fresh, llm: str | None) -> None:
    """_origen: r5-G1-integrador#4. Sin solicitud avisa a un asesor; con solicitud, ventas recibe la preferencia y la
    solicitud sigue activa (nunca baja)."""
    text = "No me llamen, prefiero que el asesor me mande mensaje"
    c = fresh(llm=scripted(HUMAN_TURN) if llm else None)
    talk(c, text)
    assert notices(c, "asesor_") and not notices(c, "baja_")
    c = fresh(llm=scripted(QUOTE_TURN, HUMAN_TURN) if llm else None)
    talk(c, LOT, text)
    assert statuses(c) == ["nuevo"] and notices(c, "preferencia_") and not notices(c, "baja_")


# ================================================================================================ rendimiento
def _patologico(unidad: str) -> str:
    return (unidad * (TOPE // len(unidad) + 1))[:TOPE - 2] + " x"


_FUNCIONES = {"asks_for_human": asks_for_human, "is_opt_out": is_opt_out,
              "prefers_contact_channel": prefers_contact_channel, "maybe_cancel": maybe_cancel,
              "human_request_vetoed": human_request_vetoed, "leaves_as_is": leaves_as_is,
              "_SHIP_PAYER_RE": Q._SHIP_PAYER_RE.search, "_PAYMENT_RE": Q._PAYMENT_RE.search,
              "_DISCOUNT_RE": Q._DISCOUNT_RE.search, "_DROP_OFF_RE": Q._DROP_OFF_RE.search,
              "_SHIP_COST_RE": Q._SHIP_COST_RE.search, "_EXTRA_DATA_RE": Q._EXTRA_DATA_RE.search}
_UNIDADES = ["me marcan ", "me ", "con el area ", "no me esten ", "dejen de estar ", "ni por ", "no me llamen ni ",
             "ya no quiero ", "ya lo ", "dejenlo ", "perdon ", "mi asesor ", "me lo ", "ustedes pagan ", "envio ",
             "pagar con ", "donde las ", "algunas ", "me llamo ", "solo en la ", "a", " ", "mmm"]


@pytest.mark.parametrize("nombre", sorted(_FUNCIONES))
@pytest.mark.parametrize("unidad", _UNIDADES)
def test_regex_de_la_ronda_6_sin_retroceso(nombre: str, unidad: str) -> None:
    """_origen: todos los de este archivo (regla de la ronda: ninguna regex nueva con retroceso catastrófico). 4096
    caracteres patológicos en menos de 0.5 s por llamada; las regex de _local_turn, sobre el texto ya normalizado."""
    fn = _FUNCIONES[nombre]
    for texto in (_patologico(unidad), unidad * (TOPE // len(unidad))):
        texto = f" {texto} " if nombre.startswith("_") else texto
        assert _segundos(fn, texto) < LIMITE, (nombre, unidad)


def test_turno_local_con_texto_largo(fresh) -> None:  # _origen: reverif-B2-26, reverif-new-B2#22
    agent = fresh().agent
    for i, unidad in enumerate(("ustedes pagan el ", "pagar con ", "donde las ", "descuento ")):
        assert _segundos(agent.handle_message, f"{WHO}{i}", _patologico(unidad)) < 5 * LIMITE
