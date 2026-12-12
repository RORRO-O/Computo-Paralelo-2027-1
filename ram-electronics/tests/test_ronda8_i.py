"""Ronda 8, grupo I: intenciones del prospecto y respuestas de la KB local. Cada prueba cita el hallazgo que la originó
(`_origen`):

- r7v-int-02: las bajas de tú tomaban como baja una preferencia de horario o frecuencia ('No me llames tan temprano'),
  un cambio de número ('…, mejor a este'), una redirección a otra persona ('llámale a Juan de compras') y 'yo te llamo'.
- r7v-int-03: a media captura, 'No sigan con la cotización', 'Ya lo resolvimos', 'Déjenlo así' se guardaban como síntoma.
- r7v-int-04: 'Ya no quiero continuar con la cotización', 'No sigas…', 'Ya no la sigan' no preguntaban si cancela.
- r7v-int-05: 'Ya lo resolvimos, gracias de todos modos' y otras despedidas no preguntaban si cancela.
- r7v-int-06: 'Ya no me interesa, no me llamen al celular, ¿sí?' era preferencia y no baja.
- r7v-int-07: 'No quiero hablar con un bot ni con nadie más que un asesor' rechazaba al asesor.
- r7v-int-08: con el modelo, 'ella me atiende', 'él me ayuda', '¿me ayudan a saber el horario?' y '¿Alguien me puede
  decir cuánto tardan?' levantaban el veto de un contacto pasado y avisaban a un asesor.
- r7v-int-09: tras baja y *asesor*, 'No necesito un asesor, solo quiero saber el precio' restablecía la baja.
- r7v-int-10: '¿Puedo pagar la reparación con tarjeta?' no recibía las formas de pago.
- r7v-int-11: 'Ya no estés marcando', 'No me manden correos ni mensajes por WhatsApp' no eran baja.
- r7v-int-12: 'Ya no quiero nada con ustedes' tras la oferta de otro lote no preguntaba si cancela.
- r7v-int-13: con la solicitud registrada, 'Quisiera saber si les puedo mandar 30 más' recibía solo la FAQ de envíos.
- r7v-int-14: '¿Atienden en sábado?' no recibía la FAQ de ubicación y horario.
- r7v-readme-03: 'Ya paren la cotización', 'Oigan, paren…', 'Favor de detener…' no cancelaban.
- r7v-readme-06: 'Quisiera saber su horario' y otras indirectas sin 'si' recibían la ayuda general.
- r7v-readme-07: 'Cancela mi solicitud' sin nada que cancelar no decía que todavía no se avisó a un asesor cuando el
  modelo prometía contacto y el aviso no había llegado.

Los teléfonos son ficticios (555) y los correos, de dominios de ejemplo."""
from __future__ import annotations

import copy
import itertools
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import messages as msg
from app.agents import whatsapp_qualifier as Q
from app.agents.whatsapp_qualifier import contact_preference, limit_pass
from app.knowledge import KnowledgeBase
from app.leads import (
    asks_hours,
    asks_to_wait,
    confirms_cancel,
    declines_offer,
    human_request_vetoed,
    is_cancel,
    is_explicit_cancel,
    is_opt_out,
    is_question,
    keeps_capture,
    maybe_cancel,
    prefers_contact_channel,
    withdraws_human_request,
    withdraws_human_request_only,
)
from app.llm import FakeLLM
from app.textnorm import norm
from tests.conftest import KB_PATH, Recorder, agent_turn, filled_kb_data
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos

WHO = "5215550000801"
LOT = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, en Puebla, Puebla"
CAP = "Quiero cotizar 20 ONT Huawei HG8245H"
FULL = "Quiero cotizar 40 ONT Huawei HG8245H que no encienden, estamos en Puebla, Puebla"
F1 = "RAM-000001"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase.load(KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(copy.deepcopy(_RAW)))
KBS = {"fabrica": (None, KB), "llena": (filled_kb_data(copy.deepcopy(_RAW)), KB_FILLED)}
HUMAN_TURN = agent_turn("Claro, un asesor te contactará.", intent="hablar_con_humano", wants_human=True)
LOT_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                      brand_model="Huawei HG8245H", quantity=20, symptoms="no encienden", location="Puebla, Puebla")
OTHER_TURN = agent_turn("Entendido, quedo atento.", intent="otro")


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite el último."""
    it = itertools.chain(turns, itertools.repeat(turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base y su carpeta de avisos; `kb` es un dict de KB que se escribe a disco."""
    counter = itertools.count()

    def _make(llm: Any = None, kb: dict[str, Any] | None = None, **extra: Any) -> Any:
        d = tmp_path / f"c{next(counter)}"
        d.mkdir(parents=True)
        kb_path = None
        if kb is not None:
            kb_path = d / "kb.json"
            kb_path.write_text(json.dumps(kb, ensure_ascii=False), encoding="utf-8")
        extra.setdefault("notifications_dir", d / "avisos")
        return make_container(llm=llm, kb_path=kb_path, db_path=d / "leads.db", **extra)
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


def faq(kb: KnowledgeBase, faq_id: str) -> str:
    return kb.faq_answer(next(f for f in kb.faqs() if f["id"] == faq_id))


# ======================================================================== r7v-int-02: preferencias de tú (alta)
TU_PREFERENCES = [
    "No me llames al número del formulario, mejor a este", "No me llames a mí, llámale a Juan de compras",
    "No me llames, háblale a mi encargado de compras", "No me llames, mi jefe es el que decide, háblale a él",
    "No me llames tan temprano", "No me llames tan tarde", "No me escribas tan tarde porfa",
    "No me mandes mensajes tan noche", "No me escribas tan seguido", "No me llames tan seguido",
    "No me llames, háblale a Pedro", "No me marques, márcale a compras", "No me escribas tan noche",
]
TU_CALLBACKS = ["No me llames, yo te llamo", "No me marques, mejor te marco yo",
                "No me llames, yo te escribo cuando tenga el lote", "No me escribas, yo te aviso"]
USTED_PREFERENCES = [
    "No me llamen tan temprano", "No me llamen al número del formulario, mejor a este",
    "No me llamen a mí, llámenle a Juan de compras", "No me llamen, hablen con mi jefe",
    "No me contacten, contacten a mi socio", "No me llamen tan seguido",
]
STILL_OPT_OUTS = [
    "Ya no me escribas", "No me vuelvas a contactar", "Ni me llames ni me escribas", "Ya no me llames",
    "Si la quiero les aviso, no me llamen", "Ya no me interesa, no me llames", "No me contacten a mí ni contacten a mi socio",
    "Ya no me interesa, no me llames, yo te llamo", "No me llames, si quiero algo yo te llamo",
    "No me llames, si me interesa yo te aviso", "No me llamen ni me escriban por aquí, si quiero algo yo les escribo",
    "No me llames, ¿sí?", "No me llamen ni le hablen a mi jefe", "No me llamen, y no le llamen a mi jefe",
    "No me llames ni me escribas, yo te busco", "Ni me llamen ni me escriban, yo les llamo",
]


@pytest.mark.parametrize("text", TU_PREFERENCES + USTED_PREFERENCES)
def test_horario_numero_o_redireccion_no_es_baja(text: str) -> None:  # _origen: r7v-int-02
    assert not is_opt_out(text) and contact_preference(text), text
    assert limit_pass(text) != Q.LIMIT_PASS_OPT_OUT, text


@pytest.mark.parametrize("text", TU_CALLBACKS)
def test_yo_te_llamo_es_una_espera(text: str) -> None:  # _origen: r7v-int-02 (variante documentada como espera)
    assert not is_opt_out(text) and asks_to_wait(text) and contact_preference(text), text


@pytest.mark.parametrize("text", STILL_OPT_OUTS)
def test_la_baja_explicita_sigue_siendo_baja(text: str) -> None:  # _origen: r7v-int-02 (controles)
    assert is_opt_out(text) and not contact_preference(text), text
    assert limit_pass(text) == Q.LIMIT_PASS_OPT_OUT, text


@pytest.mark.parametrize("text", ["No me hables así", "No me hables de precios"])
def test_no_me_hables_asi_no_es_baja(text: str) -> None:  # _origen: r7v-int-02 (variante)
    assert not is_opt_out(text), text


@pytest.mark.parametrize("text", TU_PREFERENCES[:6] + TU_CALLBACKS[:2] + USTED_PREFERENCES[:3])
def test_la_preferencia_conserva_la_solicitud(fresh, text: str) -> None:  # _origen: r7v-int-02
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text == msg.contact_preference_noted(F1, True), r.text
    assert statuses(c) == ["nuevo"] and notices(c, "preferencia_") and not notices(c, "baja_")


@pytest.mark.parametrize("text", ["No me llames a mí, llámale a Juan de compras", "No me llames tan temprano",
                                  "No me llames al número del formulario, mejor a este"])
def test_la_preferencia_con_el_modelo_conserva_la_solicitud(fresh, text: str) -> None:  # _origen: r7v-int-02
    c = fresh(llm=scripted(LOT_TURN, OTHER_TURN))
    talk(c, LOT, text)
    assert statuses(c) == ["nuevo"] and notices(c, "preferencia_") and not notices(c, "baja_")


@pytest.mark.parametrize("text", ["Ya no me escribas", "No me vuelvas a contactar", "Ni me llames ni me escribas"])
def test_la_baja_explicita_cancela(fresh, text: str) -> None:  # _origen: r7v-int-02 (controles)
    c = fresh()
    talk(c, LOT, text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_") and not notices(c, "preferencia_")


# ================================================================ r7v-int-03: negativas a media captura
CAPTURE_NEGATIVES = ["No sigan con la cotización", "No continúen con la cotización, por favor",
                     "Ya no siga con la cotización", "Déjenlo así", "Ya no le sigan", "Déjelo así", "Ya lo resolvimos",
                     "Ya las mandamos a reparar con otro"]


@pytest.mark.parametrize("text", CAPTURE_NEGATIVES)
def test_la_negativa_a_media_captura_pregunta_si_cancela(fresh, text: str) -> None:  # _origen: r7v-int-03
    c = fresh()
    r = talk(c, CAP, text)[-1]
    assert r.text.startswith(msg.confirm_cancel(None)) and "falla principal o síntomas" in r.text, r.text
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.stage == "capturing" and not conv.slots.get("symptoms"), conv.slots


@pytest.mark.parametrize("answer", ["sí", "cancelar", "Sí, ya no"])
def test_si_cancela_la_captura(fresh, answer: str) -> None:  # _origen: r7v-int-03
    c = fresh()
    r = talk(c, CAP, "No sigan con la cotización", answer)[-1]
    assert r.text == msg.capture_cancelled() and not c.db.list_leads(), r.text


@pytest.mark.parametrize("answer", ["No", "No gracias", "No, seguimos", "Claro que no", "Sigue"])
def test_no_conserva_la_captura(fresh, answer: str) -> None:  # _origen: r7v-int-03
    c = fresh()
    r = talk(c, CAP, "Déjenlo así", answer)[-1]
    assert r.text.startswith(msg.capture_kept()) and "falla principal o síntomas" in r.text, r.text
    r = talk(c, "No encienden", "Puebla, Puebla")[-1]
    assert r.folio == F1 and c.db.list_leads()[0]["symptoms"] == "No encienden"


def test_una_pregunta_tras_la_pregunta_de_cancelar_se_contesta(fresh) -> None:  # _origen: r7v-int-03
    c = fresh()
    r = talk(c, CAP, "No sigan con la cotización", "¿Cuánto tardan?")[-1]
    assert r.text.startswith(faq(KB, "faq_tiempos")) and not c.db.list_leads(), r.text
    assert c.db.get_conversation(WHO, "whatsapp").stage == "capturing"


def test_un_dato_tras_la_pregunta_de_cancelar_sigue_la_captura(fresh) -> None:  # _origen: r7v-int-03
    c = fresh()
    r = talk(c, CAP, "Ya lo resolvimos", "No encienden", "Puebla, Puebla")[-1]
    assert r.folio == F1 and statuses(c) == ["nuevo"]


def test_la_pregunta_de_cancelar_no_se_arrastra_tras_registrar(fresh) -> None:  # _origen: r7v-int-03
    c = fresh()
    talk(c, CAP, "Déjenlo así", "No encienden", "Puebla, Puebla", "sí")
    assert statuses(c) == ["nuevo"]


def test_con_el_modelo_no_gracias_a_la_duda_conserva_la_captura(fresh) -> None:  # _origen: r7v-int-03
    cap_turn = agent_turn("Claro.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                          brand_model="Huawei HG8245H", quantity=20)
    c = fresh(llm=scripted(cap_turn, agent_turn("Entendido.", intent="cancelar"), OTHER_TURN))
    replies = talk(c, CAP, "Mmm ya veremos", "no gracias")
    assert replies[1].text.startswith(msg.confirm_cancel(None)), replies[1].text
    assert replies[2].text.startswith(msg.capture_kept()), replies[2].text
    assert c.db.get_conversation(WHO, "whatsapp").stage == "capturing"


@pytest.mark.parametrize(("text", "symptom"), [("No encienden", "No encienden"), ("Ya no encienden", "Ya no encienden")])
def test_el_sintoma_con_no_se_guarda(fresh, text: str, symptom: str) -> None:  # _origen: r7v-int-03 (controles)
    c = fresh()
    r = talk(c, CAP, text, "Puebla, Puebla")[-1]
    assert r.folio == F1 and c.db.list_leads()[0]["symptoms"] == symptom


@pytest.mark.parametrize("text", ["Detengan la cotización", "Mejor no"])
def test_la_cancelacion_clara_cancela_sin_preguntar(fresh, text: str) -> None:  # _origen: r7v-int-03 (controles)
    c = fresh()
    assert talk(c, CAP, text)[-1].text == msg.capture_cancelled()


def test_la_negativa_con_asesor_pasa_a_asesor(fresh) -> None:  # _origen: r7v-int-03 (control)
    c = fresh()
    talk(c, CAP, "No sigan con la cotización, mejor pásenme con un asesor")
    assert notices(c, "asesor_")


@pytest.mark.parametrize(("text", "keeps", "confirms"), [
    ("No", True, False), ("No gracias", True, False), ("No, seguimos", True, False), ("Para nada", True, False),
    ("No lo canceles", True, False), ("Adelante", True, False), ("Sí", False, True), ("No encienden", False, False),
    ("No sé", False, False), ("No, cancela", False, False)])
def test_respuestas_a_cancelar_la_captura(text: str, keeps: bool, confirms: bool) -> None:  # _origen: r7v-int-03
    assert (keeps_capture(text), confirms_cancel(text)) == (keeps, confirms), text


# ============================================================== r7v-int-04 y r7v-int-05: cancelación ambigua
CONTINUE_NEGATIVES = ["Ya no quiero continuar con la cotización", "Ya no queremos seguir con la cotización",
                      "Ya no deseo continuar con la cotización", "Ya no vamos a seguir con la cotización",
                      "No vamos a continuar con la cotización, gracias", "Ya no sigas con la cotización",
                      "No sigas con la cotización", "No queremos continuar con la solicitud", "Ya no la sigan",
                      "No sigan con eso por favor", "Ya no le vamos a seguir"]
SOLVED_CLOSINGS = ["Ya lo resolvimos, gracias de todos modos", "Ya lo solucionamos, gracias por su atención",
                   "Ya se arreglaron, gracias igual", "Ya lo arreglamos, disculpen las molestias",
                   "Ya lo resolvimos, muchas gracias por la ayuda", "Ya se solucionó, era la fuente",
                   "Ya las reparó otro proveedor, gracias por todo", "Ya lo resolvimos, saludos"]


@pytest.mark.parametrize("text", CONTINUE_NEGATIVES + SOLVED_CLOSINGS)
def test_seguir_o_resuelto_es_cancelacion_ambigua(text: str) -> None:  # _origen: r7v-int-04, r7v-int-05
    assert maybe_cancel(text) and not is_explicit_cancel(text), text


@pytest.mark.parametrize("text", CONTINUE_NEGATIVES[::2] + SOLVED_CLOSINGS[::2])
def test_la_cancelacion_ambigua_pregunta_y_si_cancela(fresh, text: str) -> None:  # _origen: r7v-int-04, r7v-int-05
    c = fresh()
    assert talk(c, LOT, text)[-1].text == msg.confirm_cancel(F1) and statuses(c) == ["nuevo"]
    talk(c, "sí")
    assert statuses(c) == ["cancelado_por_cliente"]


@pytest.mark.parametrize("text", ["Ya lo arreglamos con compras, adelante con la cotización", "Ya no encienden",
                                  "No sigan las instrucciones del manual"])
def test_seguir_con_la_cotizacion_no_es_cancelacion(text: str) -> None:  # _origen: r7v-int-04, r7v-int-05 (controles)
    assert not maybe_cancel(text) and not is_cancel(text), text


# ========================================================================= r7v-int-06: 'no me interesa' + '¿sí?'
NOT_INTERESTED_OPT_OUTS = ["Ya no me interesa, no me llamen al celular, sí?",
                           "Ya no me interesa, no me marquen al cel, sí? gracias",
                           "Ya no me interesa. No me llamen al celular, sí?",
                           "Ya no me interesa, no me llames al celular, sí?",
                           "No me interesa, no me llamen por teléfono, sí?", "Ya no me interesa, no me llamen, ok?"]


@pytest.mark.parametrize("text", NOT_INTERESTED_OPT_OUTS)
def test_no_me_interesa_con_si_es_baja(text: str) -> None:  # _origen: r7v-int-06
    assert is_opt_out(text) and not contact_preference(text), text


@pytest.mark.parametrize("text", NOT_INTERESTED_OPT_OUTS[:2])
def test_no_me_interesa_con_si_cancela(fresh, text: str) -> None:  # _origen: r7v-int-06
    c = fresh()
    talk(c, LOT, text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_")


@pytest.mark.parametrize("text", ["No me llamen al celular, por WhatsApp sí", "No me llamen al celular, sí por WhatsApp"])
def test_el_si_de_otro_canal_sigue_siendo_preferencia(text: str) -> None:  # _origen: r7v-int-06 (controles)
    assert not is_opt_out(text) and contact_preference(text), text


# ============================================================ r7v-int-07: 'ni con nadie más que un asesor'
ONLY_HUMAN = ["No quiero hablar con un bot ni con nadie más que un asesor",
              "No quiero hablar con un bot ni con nadie que no sea un asesor",
              "No quiero hablar con un bot, ni con nadie más, solo un asesor"]


@pytest.mark.parametrize("llm", [False, True])
@pytest.mark.parametrize("text", ONLY_HUMAN)
def test_nadie_mas_que_un_asesor_pide_asesor(fresh, text: str, llm: bool) -> None:  # _origen: r7v-int-07
    c = fresh(llm=scripted(HUMAN_TURN) if llm else None)
    talk(c, text)
    assert notices(c, "asesor_"), text


@pytest.mark.parametrize("text", ["Prefiero no hablar con un bot ni con un asesor, solo mándenme la info",
                                  "No quiero hablar con un bot ni con nadie más",
                                  "No quiero hablar con un bot ni con nadie"])
def test_ni_con_un_asesor_no_pide_asesor(fresh, text: str) -> None:  # _origen: r7v-int-07 (controles)
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, text)
    assert not notices(c, "asesor_"), text


# ====================================================== r7v-int-08: frases declarativas y preguntas de FAQ
DECLARATIVE_HELP = ["Ya me contactó su vendedora, ella me atiende, solo quería confirmar la dirección",
                    "Me recomendó un amigo, ya hablé con Pedro de ventas y él me atiende",
                    "Ya hablé con su asesor, ¿me ayudan a saber el horario?",
                    "Ya me atendieron, gracias. ¿Alguien me puede decir cuánto tardan?",
                    "Ya me atendió su asesor Juan por teléfono, él me ayuda con la cotización",
                    "Mi asesor de Huawei me recomendó con ustedes, él me ayuda con todo"]
HELP_REQUESTS = ["Me pasaron este número, ¿me atienden?", "Me pasaron este número, me ayudan por favor",
                 "Su vendedor me pasó este número, ¿alguien me ayuda?", "Me pasaron este número, ¿quién me puede ayudar?",
                 "Me recomendó un vendedor de ustedes, ¿alguien me puede atender?",
                 "Su vendedor me pasó este número, ¿quién me atiende?"]


@pytest.mark.parametrize("text", DECLARATIVE_HELP + ["Ya me contactó un asesor ayer"])
def test_la_frase_declarativa_o_de_faq_mantiene_el_veto(text: str) -> None:  # _origen: r7v-int-08
    assert human_request_vetoed(text), text


@pytest.mark.parametrize("text", HELP_REQUESTS)
def test_la_peticion_de_ayuda_levanta_el_veto(text: str) -> None:  # _origen: r7v-int-08 (controles)
    assert not human_request_vetoed(text), text


@pytest.mark.parametrize("text", DECLARATIVE_HELP)
def test_con_el_modelo_la_frase_declarativa_no_avisa(fresh, text: str) -> None:  # _origen: r7v-int-08
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, text)
    assert not notices(c, "asesor_"), text


@pytest.mark.parametrize(("text", "faq_id"), [("Ya hablé con su asesor, ¿me ayudan a saber el horario?", "faq_ubicacion"),
                                              ("Ya me atendieron, gracias. ¿Alguien me puede decir cuánto tardan?",
                                               "faq_tiempos")])
def test_sin_modelo_la_pregunta_de_faq_recibe_la_faq(fresh, text: str, faq_id: str) -> None:  # _origen: r7v-int-08
    c = fresh()
    assert ask(c, text).text == faq(KB, faq_id) and not notices(c, "asesor_")


@pytest.mark.parametrize("text", HELP_REQUESTS[:3])
def test_con_el_modelo_la_peticion_de_ayuda_avisa(fresh, text: str) -> None:  # _origen: r7v-int-08 (controles)
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, text)
    assert notices(c, "asesor_"), text


# ============================================================ r7v-int-09: retirar el asesor tras una baja
WITHDRAW_ONLY = ["Perdón, me equivoqué, no quería un asesor", "Me equivoqué de botón, no necesito asesor",
                 "No necesito asesor, gracias", "No quería un asesor", "No, no quiero asesor",
                 "Lo del asesor fue un error, perdón"]
WITHDRAW_AND_ASK = ["No necesito un asesor, solo quiero saber el precio",
                    "No quiero un asesor, prefiero que me escriban por aquí", "No necesito asesor, ¿tienen garantía?",
                    "No quiero un asesor, con el bot está bien"]


@pytest.mark.parametrize("text", WITHDRAW_ONLY)
def test_el_retiro_solo(text: str) -> None:  # _origen: r7v-int-09 (controles)
    assert withdraws_human_request_only(text), text


@pytest.mark.parametrize("text", WITHDRAW_AND_ASK)
def test_el_retiro_con_otra_peticion_no_es_solo_retiro(text: str) -> None:  # _origen: r7v-int-09
    assert withdraws_human_request(text) and not withdraws_human_request_only(text), text


@pytest.mark.parametrize("text", WITHDRAW_AND_ASK)
def test_el_retiro_con_otra_peticion_no_reenvia_la_baja(fresh, text: str) -> None:  # _origen: r7v-int-09
    c = fresh()
    talk(c, FULL, "No me contacten", "asesor")
    r = talk(c, text)[-1]
    assert len(notices(c, "baja_")) == 1 and "no quieres que te contacten" not in r.text, r.text


def test_el_retiro_con_el_precio_responde_el_precio(fresh) -> None:  # _origen: r7v-int-09
    c = fresh()
    r = talk(c, FULL, "No me contacten", "asesor", "No necesito un asesor, solo quiero saber el precio")[-1]
    assert r.text.startswith(faq(KB, "faq_precio")), r.text


def test_no_queria_un_asesor_a_media_captura_no_la_aborta(fresh) -> None:  # _origen: r7v-int-09
    c = fresh()
    talk(c, FULL, "No me contacten", "asesor", "Quiero cotizar 10 STB Kaon que no encienden en Toluca")
    r = talk(c, "No quería un asesor")[-1]
    assert c.db.get_conversation(WHO, "whatsapp").stage == "capturing", r.text
    assert len(notices(c, "baja_")) == 1 and "no quieres que te contacten" not in r.text, r.text


def test_me_equivoque_no_queria_un_asesor_restablece_la_baja(fresh) -> None:  # _origen: r7v-int-09 (control)
    c = fresh()
    talk(c, FULL, "No me contacten", "asesor")
    r = talk(c, "Me equivoqué, no quería un asesor")[-1]
    assert r.text == msg.opt_out_ack(None, notified=True) and len(notices(c, "baja_")) == 2, r.text


# ============================================================================ r7v-int-10: pagar con tarjeta
PAY_WITH_CARD = ["¿Puedo pagar la reparación con tarjeta?", "¿Puedo pagar el diagnóstico con tarjeta?",
                 "¿Aceptan tarjeta que no sea de crédito?", "¿El pago de la reparación puede ser con tarjeta?",
                 "¿Aceptan pago con tarjeta para la reparación?"]


@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize("text", PAY_WITH_CARD)
def test_pagar_con_tarjeta_recibe_las_formas_de_pago(fresh, text: str, kb_name: str) -> None:  # _origen: r7v-int-10
    data, kb = KBS[kb_name]
    assert ask(fresh(kb=data), text).text == msg.payment_methods_reply(kb), text


@pytest.mark.parametrize("text", ["¿Aceptan tarjetas de OLT para reparar?", "¿Aceptan tarjetas Huawei?",
                                  "¿Pagan por las tarjetas que no tienen reparación?",
                                  "¿Aceptan tarjetas que no encienden?"])
def test_las_tarjetas_de_olt_no_son_pago(text: str) -> None:  # _origen: r7v-int-10 (controles)
    assert not Q._PAYMENT_RE.search(f" {re.sub(r'[^a-z0-9 ]', ' ', norm(text))} "), text


# ================================================================== r7v-int-11: 'estés/andes' y dos canales
TU_STAR_AND_CHANNELS = ["Ya no estés marcando", "Ya no andes llamando", "Ya no estés mandando mensajes",
                        "No me manden correos ni mensajes por WhatsApp, por favor",
                        "No me mandes correos ni mensajes por WhatsApp", "No me manden llamadas ni mensajes",
                        "No me manden correos"]


@pytest.mark.parametrize("text", TU_STAR_AND_CHANNELS)
def test_estar_de_tu_y_dos_canales_son_baja(text: str) -> None:  # _origen: r7v-int-11
    assert is_opt_out(text) and limit_pass(text) == Q.LIMIT_PASS_OPT_OUT, text


@pytest.mark.parametrize("text", TU_STAR_AND_CHANNELS[:4])
def test_estar_de_tu_y_dos_canales_cancelan(fresh, text: str) -> None:  # _origen: r7v-int-11
    c = fresh()
    talk(c, LOT, text)
    assert statuses(c) == ["cancelado_por_cliente"] and notices(c, "baja_")


@pytest.mark.parametrize("text", ["No me manden correos, mejor por WhatsApp", "No me manden correos ni mensajes, llámenme",
                                  "Las ONT ya no están marcando", "Revisen las que no estén marcando señal"])
def test_otro_canal_o_el_equipo_no_son_baja(text: str) -> None:  # _origen: r7v-int-11 (controles)
    assert not is_opt_out(text), text


# ==================================================================== r7v-int-12: 'ya no quiero nada con ustedes'
REJECTS_ALL = ["Ya no quiero nada con ustedes", "Ya no necesito nada, ya las reparó otro", "Ya no quiero nada, olvídenlo",
               "Ya no quiero nada, ya lo resolvimos"]


@pytest.mark.parametrize("text", REJECTS_ALL)
def test_rechazar_todo_no_es_rechazar_la_oferta(text: str) -> None:  # _origen: r7v-int-12
    assert not declines_offer(text), text


@pytest.mark.parametrize("offer", [True, False])
@pytest.mark.parametrize("text", REJECTS_ALL)
def test_rechazar_todo_pregunta_si_cancela(fresh, text: str, offer: bool) -> None:  # _origen: r7v-int-12
    c = fresh()
    talk(c, LOT, *(["Gracias"] if offer else []))
    assert talk(c, text)[-1].text == msg.confirm_cancel(F1) and statuses(c) == ["nuevo"]
    talk(c, "sí")
    assert statuses(c) == ["cancelado_por_cliente"]


def test_ya_no_quiero_nada_gracias_rechaza_la_oferta(fresh) -> None:  # _origen: r7v-int-12 (control)
    c = fresh()
    assert talk(c, LOT, "Gracias", "Ya no quiero nada, gracias")[-1].text == msg.offer_declined(F1)
    assert statuses(c) == ["nuevo"]


# ========================================================= r7v-int-13: otro lote en una pregunta, ya registrada
MORE_LOT_QUESTIONS = ["Quisiera saber si les puedo mandar 30 más", "¿Les puedo mandar 30 más?",
                      "Me gustaría saber si les puedo enviar otras 30", "¿Cuánto tardan si les mando 30 más?"]


@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize("text", MORE_LOT_QUESTIONS)
def test_la_pregunta_por_otro_lote_dice_como_registrarlo(fresh, text: str, kb_name: str) -> None:  # r7v-int-13
    """_origen: r7v-int-13. La FAQ (si la hubo) y, después, que la solicitud no cambia y el otro lote va con *cotizar*."""
    data, _ = KBS[kb_name]
    c = fresh(kb=data)
    r = talk(c, LOT, text)[-1]
    assert r.text.endswith(msg.registered_no_changes(F1)), r.text
    assert [(ld["quantity"], ld["status"]) for ld in c.db.list_leads()] == [(20, "nuevo")]


def test_la_pregunta_por_otro_lote_conserva_la_faq(fresh) -> None:  # _origen: r7v-int-13
    c = fresh()
    r = talk(c, LOT, "Quisiera saber si les puedo mandar 30 más")[-1]
    assert r.text == f"{faq(KB, 'faq_envios')}\n\n{msg.registered_no_changes(F1)}", r.text


def test_la_pregunta_por_otro_lote_con_el_modelo(fresh) -> None:  # _origen: r7v-int-13
    c = fresh(llm=scripted(LOT_TURN, agent_turn("Sí, recibimos equipos por paquetería.", intent="pregunta_servicio")))
    r = talk(c, LOT, "Quisiera saber si les puedo mandar 30 más")[-1]
    assert r.text.endswith(msg.registered_no_changes(F1)), r.text


@pytest.mark.parametrize("text", ["¿Hacen envíos a Monterrey?", "¿Les mando 30 más o menos?",
                                  "Quisiera saber si hacen envíos a Monterrey"])
def test_la_pregunta_sin_otro_lote_recibe_solo_la_faq(fresh, text: str) -> None:  # _origen: r7v-int-13 (controles)
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert msg.registered_no_changes(F1) not in r.text, r.text


def test_la_afirmacion_de_otro_lote_sigue_igual(fresh) -> None:  # _origen: r7v-int-13 (control)
    c = fresh()
    assert talk(c, LOT, "Les voy a mandar 30 más")[-1].text == msg.registered_no_changes(F1)


# ================================================================ r7v-int-14 y r7v-readme-06: el horario
HOURS_QUESTIONS = ["¿Atienden en sábado?", "¿Trabajan en sábado?", "¿Reciben equipos en sábado?",
                   "¿Atienden en domingo?", "Reciben ONT en sábado?", "¿Atienden los sábados?"]
INDIRECT_HOURS = ["Quisiera saber su horario", "Me gustaría saber su horario de atención", "Quería saber el horario",
                  "Quisiera saber hasta qué hora reciben", "Me podrían decir su horario", "Quisiera conocer su horario",
                  "Quisiera saber los horarios", "Buenas tardes, quisiera saber su horario"]


@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize("text", HOURS_QUESTIONS + INDIRECT_HOURS)
def test_el_horario_recibe_la_faq_de_ubicacion(fresh, text: str, kb_name: str) -> None:  # r7v-int-14, r7v-readme-06
    """_origen: r7v-int-14, r7v-readme-06. Con la KB de fábrica y con la llena."""
    data, kb = KBS[kb_name]
    assert ask(fresh(kb=data), text).text == faq(kb, "faq_ubicacion"), text


@pytest.mark.parametrize("text", INDIRECT_HOURS[:3] + ["Hola, me podrían decir su horario por favor?"])
def test_el_horario_indirecto_es_pregunta(text: str) -> None:  # _origen: r7v-readme-06
    assert is_question(text) and (asks_hours(text) or "hasta" in text), text


@pytest.mark.parametrize("text", ["Mi horario es de 9 a 6", "Quisiera saber su horario, tengo 40 ONT",
                                  "El horario de mi empresa es de 9 a 6", "Quisiera saber el precio"])
def test_otras_frases_con_horario_no_son_la_pregunta(text: str) -> None:  # _origen: r7v-readme-06 (controles)
    assert not asks_hours(text), text


def test_el_horario_indirecto_a_media_captura_no_es_sintoma(fresh) -> None:  # _origen: r7v-readme-06
    c = fresh()
    r = talk(c, CAP, "Quisiera saber su horario")[-1]
    assert r.text.startswith(faq(KB, "faq_ubicacion")), r.text
    assert not c.db.get_conversation(WHO, "whatsapp").slots.get("symptoms")


def test_un_dato_de_horario_no_recibe_la_faq(fresh) -> None:  # _origen: r7v-readme-06 (control)
    assert ask(fresh(), "El horario de mi empresa es de 9 a 6").text != faq(KB, "faq_ubicacion")


INDIRECT_TOPICS = [("Quisiera saber la garantía", "faq_garantia"), ("Quisiera saber los tiempos de entrega", "faq_tiempos"),
                   ("Quisiera saber el tiempo de reparación", "faq_tiempos"),
                   ("Me gustaría conocer el proceso", "faq_proceso")]


@pytest.mark.parametrize("kb_name", sorted(KBS))
@pytest.mark.parametrize(("text", "faq_id"), INDIRECT_TOPICS)
def test_la_indirecta_sin_si_recibe_la_faq_del_tema(fresh, text: str, faq_id: str, kb_name: str) -> None:
    """_origen: r7v-readme-06 (variante: la misma causa con otros temas de la FAQ). Con la KB de fábrica y la llena."""
    data, kb = KBS[kb_name]
    assert is_question(text) and ask(fresh(kb=data), text).text == faq(kb, faq_id), text


@pytest.mark.parametrize(("text", "faq_id"), INDIRECT_TOPICS[:2] + [("Quisiera saber su horario", "faq_ubicacion")])
def test_la_indirecta_sin_si_a_media_captura_no_es_sintoma(fresh, text: str, faq_id: str) -> None:
    """_origen: r7v-readme-06 (variante). Se contesta y se vuelve a pedir el dato; no se guarda como falla."""
    c = fresh()
    r = talk(c, CAP, text)[-1]
    assert r.text.startswith(faq(KB, faq_id)) and "falla principal o síntomas" in r.text, r.text
    assert not c.db.get_conversation(WHO, "whatsapp").slots.get("symptoms")


def test_las_formas_de_pago_indirectas(fresh) -> None:  # _origen: r7v-readme-06 (variante)
    assert ask(fresh(), "Quisiera saber las formas de pago").text == msg.payment_methods_reply(KB)


@pytest.mark.parametrize("text", ["Quisiera saber la falla", "Quisiera saber la garantía de 20 ONT que no encienden",
                                  "Quiero el proceso completo"])
def test_otras_frases_con_tema_no_son_la_indirecta(text: str) -> None:  # _origen: r7v-readme-06 (controles)
    assert not is_question(text), text


# ============================================================ r7v-readme-03: 'Ya paren', 'Oigan, paren…'
STOP_CANCELS = ["Ya paren la cotización", "Ya detengan la cotización", "Ya suspendan la cotización",
                "Oigan, paren la cotización", "Oigan, detengan la cotización", "Favor de detener la cotización",
                "Ya cancelen la cotización", "Oigan, cancelen la cotización", "Ya paren la cotización por favor",
                "Ya pueden parar la cotización"]


@pytest.mark.parametrize("text", STOP_CANCELS)
def test_ya_u_oigan_antes_de_parar_cancela(text: str) -> None:  # _origen: r7v-readme-03
    assert is_explicit_cancel(text) and is_cancel(text), text


@pytest.mark.parametrize("text", STOP_CANCELS[::3])
def test_ya_paren_la_cotizacion_cancela_la_solicitud(fresh, text: str) -> None:  # _origen: r7v-readme-03
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text.startswith(f"Listo, cancelé tu solicitud con folio *{F1}*"), r.text
    assert statuses(c) == ["cancelado_por_cliente"]


@pytest.mark.parametrize("text", ["Ya no encienden", "Ya no dan señal", "Ya cancelé con mi proveedor anterior",
                                  "Oigan, no encienden", "Ya les mandé la cotización", "Ya paré las ONT", "Ya paren"])
def test_ya_con_otra_cosa_no_cancela(text: str) -> None:  # _origen: r7v-readme-03 (controles)
    assert not is_explicit_cancel(text), text


# ================================================== r7v-readme-07: nada que cancelar con un aviso que no llegó
def _failing_container(make_container: Any, tmp_path: Path, llm: Any) -> Any:
    """Aviso que no llega a ningún canal: el webhook responde 500 y NOTIFICATIONS_DIR queda bajo un archivo."""
    blocker = tmp_path / "archivo"
    blocker.write_text("x", encoding="utf-8")
    return make_container(llm=llm, notify=Recorder(lambda req: httpx.Response(500, json={"error": "falla"})),
                          notify_webhook_url="https://hooks.example.com/ventas", notifications_dir=blocker / "sub",
                          db_path=tmp_path / "leads.db")


@pytest.mark.parametrize(("text", "reply"), [("Cancela mi solicitud", "Listo, cancelé tu solicitud y un asesor te "
                                                                      "contactará."),
                                             ("Ya no la necesito", "Entendido, un asesor te contactará para confirmar.")])
def test_sin_aviso_entregado_aclara_que_no_se_aviso(make_container, tmp_path: Path, text: str,
                                                    reply: str) -> None:  # _origen: r7v-readme-07
    c = _failing_container(make_container, tmp_path, scripted(HUMAN_TURN, agent_turn(reply, intent="cancelar")))
    r = talk(c, "asesor", text)[-1]
    assert r.text == msg.nothing_to_cancel(advisor=True), r.text


def test_con_aviso_entregado_no_aclara_nada(fresh) -> None:  # _origen: r7v-readme-07 (control)
    c = fresh(llm=scripted(HUMAN_TURN, agent_turn("Listo, cancelé tu solicitud y un asesor te contactará.",
                                                  intent="cancelar")))
    assert talk(c, "asesor", "Cancela mi solicitud")[-1].text == msg.nothing_to_cancel()


def test_sin_promesa_de_contacto_no_aclara_nada(fresh) -> None:  # _origen: r7v-readme-07 (control)
    assert talk(fresh(), "Cancela mi solicitud")[-1].text.endswith(msg.nothing_to_cancel())


# ================================================================================================ rendimiento
def _patologico(unidad: str) -> str:
    return (unidad * (TOPE // len(unidad) + 1))[:TOPE - 2] + " x"


_FUNCIONES = {"is_opt_out": is_opt_out, "prefers_contact_channel": prefers_contact_channel,
              "contact_preference": contact_preference, "asks_to_wait": asks_to_wait, "maybe_cancel": maybe_cancel,
              "is_cancel": is_cancel, "is_explicit_cancel": is_explicit_cancel, "keeps_capture": keeps_capture,
              "declines_offer": declines_offer, "human_request_vetoed": human_request_vetoed,
              "withdraws_human_request_only": withdraws_human_request_only, "asks_hours": asks_hours,
              "is_question": is_question, "_PAYMENT_RE": Q._PAYMENT_RE.search, "_HOURS_Q_RE": Q._HOURS_Q_RE.search}
_UNIDADES = ["no me llames tan ", "llamale a ", "no me llamen, hablen con mi ", "yo te llamo ", "si quiero ",
             "mejor a este ", "no sigas con la ", "ya lo resolvimos, gracias de ", "ni con nadie mas que ",
             "no me manden correos ni ", "ya no estes ", "ya paren la ", "oigan, ", "favor de detener ", "no, ",
             "no gracias ", "seguimos ", "puedo pagar la reparacion con ", "atienden en ", "quisiera saber su ",
             "ella me atiende ", "alguien me puede decir ", "me ayudan a ", "no necesito un asesor, ", "perdon, ",
             "ya no quiero nada ", "con ustedes ", "que no sea ", "quisiera saber la ", "buenas, ", "a", " ", ", "]


@pytest.mark.parametrize("nombre", sorted(_FUNCIONES))
@pytest.mark.parametrize("unidad", _UNIDADES)
def test_regex_de_la_ronda_8_sin_retroceso(nombre: str, unidad: str) -> None:
    """_origen: todos los de este archivo (regla de la ronda: ninguna regex nueva con retroceso catastrófico). 4096
    caracteres patológicos en menos de 0.5 s por llamada; las regex de _local_turn, sobre el texto ya normalizado."""
    fn = _FUNCIONES[nombre]
    for texto in (_patologico(unidad), unidad * (TOPE // len(unidad))):
        texto = f" {texto} " if nombre.startswith("_") else texto
        assert _segundos(fn, texto) < LIMITE, (nombre, unidad)


def test_turno_con_texto_largo(fresh) -> None:  # _origen: r7v-int-03, r7v-int-08, r7v-int-13, r7v-readme-06
    c = fresh()
    talk(c, CAP)
    agent = c.agent
    assert _segundos(agent.handle_message, WHO, _patologico("no sigan con la ")) < 5 * LIMITE
    for i, unidad in enumerate(("quisiera saber si les puedo mandar 30 mas ", "quisiera saber su ", "no gracias ",
                                "ella me atiende ", "no me llames tan ")):
        assert _segundos(agent.handle_message, f"{WHO}{i}", _patologico(unidad)) < 5 * LIMITE
