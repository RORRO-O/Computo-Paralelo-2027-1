"""Tercera ronda de la revisión del agente calificador: el flujo de la conversación y la captura del lead. Cubre la
cancelación con una solicitud registrada (una negativa ambigua no cancela), la baja ("No me contacten"), la regla
general para pedir asesor (con negación), la reactivación de una solicitud cancelada, la etapa completada (preguntas,
peticiones de cambio y otro lote), el modo KB local, los lotes mixtos, las correcciones, las confirmaciones y los datos
que ya se habían dado. Conversaciones de varios turnos con el modelo simulado (FakeLLM) y sin modelo (KB local); cada
bloque cita el hallazgo que cubre (HU3-0, NV3-8, NF32, ...)."""
from __future__ import annotations

import copy
import itertools
import json
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import (HUMAN_RE, MIXED_MODELS, adds_another_lot, brand_models_mentioned, claims_active_request,
                       confirms_cancel, correction_quantity, declines_human, describes_lot, deterministic_extract,
                       is_cancel, is_change_request, is_correction, is_evasive, is_explicit_cancel, is_opt_out,
                       is_question, keeps_request, quantities_by_type, retracts_cancel, same_place,
                       split_numbered_answers)
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data, fixed_llm

WHO = "5215550000301"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
FULL_LOT = "Quiero cotizar 40 decodificadores ZTE ZXV10 B860H que no encienden, estamos en Guadalajara, Jalisco"
ONT_LOT = "Quiero cotizar 200 ONT Huawei HG8245H que no encienden"
QUOTE_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True)
DATA_TURN = agent_turn("Gracias.", intent="dar_datos")


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any, default: Any = None) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite `default` (o el último)."""
    it = itertools.chain(turns, itertools.repeat(default if default is not None else turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def talk(c: Any, *msgs: str, who: str = WHO) -> list[Any]:
    return [c.agent.handle_message(who, m) for m in msgs]


def conv(c: Any, who: str = WHO) -> Any:
    return c.db.get_conversation(who, "whatsapp")


def notif_files(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return sorted(p.name for p in d.glob(f"{prefix}*.md")) if d.exists() else []


@pytest.fixture
def fresh(make_container: Any, tmp_path: Any) -> Any:
    """Contenedor con su propia base y su propia carpeta de avisos (varios por prueba sin mezclar folios)."""
    counter = itertools.count()

    def _make(llm: Any = None) -> Any:
        d = tmp_path / f"c{next(counter)}"
        return make_container(llm=llm, db_path=d / "leads.db", notifications_dir=d / "notificaciones")
    return _make


def both_modes(fresh: Any, *llm_turns: Any) -> list[Any]:
    """Un contenedor sin modelo (KB local) y otro con el modelo simulado (por defecto: cotizar y después datos)."""
    return [fresh(), fresh(llm=scripted(*llm_turns) if llm_turns else scripted(QUOTE_TURN, DATA_TURN))]


# =============================================================================================== reglas sueltas
# --------------------------------------------------------------------------------- NF27, NF28, HU3-9, NV3-15
HUMAN_POSITIVE_R3 = [
    "Ponme con un asesor", "Pónganme con un asesor", "¿Me pone con un asesor?", "Me puedes poner con un asesor?",
    "Quisiera que me atendiera una persona", "Quiero hablar con ventas", "Pásame con ventas",
    "pasame con ventas por favor", "me comunicas con el area comercial?", "Comunícame con el área de ventas",
    "¿Con quién puedo hablar?", "con quien puedo hablar para cotizar?", "A quién le puedo llamar?",
    "Asesor, tengo 40 ONT Huawei HG8245H que no encienden", "Asesor por favor. Tengo 40 ONT que no encienden",
    "asesor!", "Quiero que me contacte alguien de ventas", "Me puede atender un ejecutivo?",
    "Ya hablé con un asesor, quiero hablar con otro asesor", "Aún no me contactan", "Nadie me ha llamado",
    "¿Cuándo me contactan?", "Todavía no me llaman",
]
HUMAN_NEGATIVE_R3 = [
    # negación: no es una petición (NV3-8)
    "No quiero hablar con un asesor", "No necesito hablar con nadie de ventas", "No me contacten", "No me hablen",
    "Ya no me llamen por favor", "Nadie me llame", "Por favor no me hablen",
    # pasado o contexto: no pide a nadie
    "Hablé con un asesor la semana pasada", "Ya contacté a ventas y nada", "El encargado de la bodega las tiene",
    "Le paso los datos al encargado", "Necesito alguien que las repare", "Asesor de compras de Telcel aquí",
]


@pytest.mark.parametrize("text", HUMAN_POSITIVE_R3)
def test_regla_general_de_asesor(text: str) -> None:  # NF27, NF28, HU3-9, NV3-15
    assert HUMAN_RE.search(text), text


@pytest.mark.parametrize("text", HUMAN_NEGATIVE_R3)
def test_negacion_y_pasado_no_piden_asesor(text: str) -> None:  # NV3-8
    assert not HUMAN_RE.search(text), text


@pytest.mark.parametrize("text", ["No me contacten", "No me hablen", "No me llamen", "No me marquen",
                                  "No quiero que me llamen", "No necesito que me contacten", "Ya no me llamen por favor",
                                  "Por favor no me hablen", "Ya no me interesa, no me contacten",
                                  "Cancela todo y no me llamen", "Dejen de escribirme", "No me vuelvan a llamar",
                                  "Ya no me escriban", "Bórrame de su lista", "Sáquenme de su lista",
                                  "Borren mis datos", "No me contacten hasta nuevo aviso",
                                  "No me contacten, ya no me interesa"])
def test_baja(text: str) -> None:  # NV3-8
    assert is_opt_out(text) and declines_human(text), text


@pytest.mark.parametrize("text", ["No me llamen, mejor escríbanme por aquí", "Aún no me contactan",
                                  "No me han contactado", "No me hablen de precios todavía", "No sé el modelo",
                                  "no me llamo Juan", "Quiero hablar con un asesor",
                                  # pedir que esperen no es darse de baja
                                  "No me llamen todavía", "No me contacten hasta que tenga los modelos",
                                  "Ya no me llamen por ahora", "Por el momento no me contacten",
                                  "No me hablen hoy, mañana sí"])
def test_no_es_baja(text: str) -> None:  # NV3-8: preferencia de canal, reclamo, petición o "todavía no"
    assert not is_opt_out(text), text


# --------------------------------------------------------------------------------- HU3-0, NF26: cancelar
@pytest.mark.parametrize("text", ["no gracias", "no, gracias", "No, gracias.", "ok no gracias", "mejor no", "ya no",
                                  "Ya no, gracias", "siempre no", "Siempre no, gracias", "por ahora no, gracias",
                                  "Mejor lo dejamos así", "Ya no va", "Ya no se necesita", "Ya no me interesa, gracias",
                                  "Ya no vamos a mandar nada"])
def test_negativa_ambigua_no_es_cancelacion_explicita(text: str) -> None:  # HU3-0
    assert is_cancel(text) and not is_explicit_cancel(text), text


@pytest.mark.parametrize("text", ["Quiero cancelar mi solicitud", "cancelar", "Ya no la ocupo",
                                  "Ya no me interesa la cotización", "Anula mi solicitud", "Descarten la solicitud",
                                  "No gracias, ya lo resolvimos", "Ya no, ya las mandamos a otro lado",
                                  "Ya no las vamos a mandar", "Por favor den de baja mi solicitud",
                                  "Cancelar solicitud RAM-000001"])
def test_cancelacion_explicita(text: str) -> None:  # HU3-0, NF26
    assert is_cancel(text) and is_explicit_cancel(text), text


def test_no_coma_gracias_es_igual_que_no_gracias() -> None:  # HU3-0
    for a, b in (("no gracias", "no, gracias"), ("no gracias", "No. Gracias"), ("ok no gracias", "ok, no, gracias")):
        assert (is_cancel(a), is_explicit_cancel(a)) == (is_cancel(b), is_explicit_cancel(b)), (a, b)


@pytest.mark.parametrize("text", ["no espera, no queria cancelar", "No la canceles", "Sí la quiero", "Siempre sí",
                                  "reactivar", "Reactívala por favor", "sí, que siga", "Me equivoqué",
                                  "fue un error"])
def test_retractarse_de_la_cancelacion(text: str) -> None:  # HU3-1
    assert retracts_cancel(text), text


@pytest.mark.parametrize("text", ["ok", "gracias", "¿Cuánto cuesta?", "Quiero cotizar otro lote", "no"])
def test_no_es_retractarse(text: str) -> None:  # HU3-1
    assert not retracts_cancel(text), text


def test_respuestas_a_la_confirmacion_de_cancelar() -> None:  # HU3-0
    assert all(confirms_cancel(t) for t in ("sí", "Sí, por favor", "si cancelala", "confirmo"))
    assert all(keeps_request(t) for t in ("no", "No, déjala", "mejor no", "no gracias", "que siga"))
    assert not confirms_cancel("no") and not keeps_request("sí")


# --------------------------------------------------------------------------------- NF20, NF25, NF29: correcciones
@pytest.mark.parametrize("text", ["Ay perdón, son 30", "Uy no, son 30", "Rectifico, son 30", "Son treinta, perdón",
                                  "No, son 30", "Ah no, son 30", "Ups, son 30", "Nel, son 30", "Son 30 en realidad",
                                  "Error mío, son 30", "Oye, son 30 no 20", "serían 30", "no tengo 20, tengo 30",
                                  "en vez de 20 son 30"])
def test_correcciones_naturales_de_cantidad(text: str) -> None:  # NF20, NF25
    assert is_correction(text) and correction_quantity(text) == 30, text


@pytest.mark.parametrize("text", ["Perdón, es que estaba en junta. También tenemos 50 STB",
                                  "Disculpa, es que también hay unas OLT dañadas", "Perdón, es que también traigo 30 decos",
                                  "Ok, son 30", "Perdón por la demora, estamos en Monterrey"])
def test_disculpas_y_otro_lote_no_son_correcciones(text: str) -> None:  # NF29
    assert not is_correction(text), text


def test_otro_lote() -> None:  # NF29, NF30
    assert adds_another_lot("También tenemos 50 STB") and adds_another_lot("Y 30 ONT ZTE F660 que no encienden")
    assert adds_another_lot("además hay unas OLT") and not adds_another_lot("Son 30 ONT")


# --------------------------------------------------------------------------------- NF24, NF31: preguntas sin signos
@pytest.mark.parametrize("text", ["y si vuelven a fallar", "Y si se vuelven a quemar", "Y si fallan otra vez",
                                  "si se vuelven a dañar que pasa", "En caso de que vuelvan a fallar",
                                  "tiene garantia", "las reparan", "y el tiempo de entrega", "y si no tienen arreglo",
                                  "tardan en entregar", "incluye garantia", "piden anticipo", "tardan mucho",
                                  "necesitan anticipo", "las pueden reparar", "sale caro"])
def test_preguntas_sin_signos_no_son_falla(text: str) -> None:  # NF24, NF31
    assert is_question(text), text
    assert "symptoms" not in deterministic_extract(text, KB, "symptoms"), text


@pytest.mark.parametrize("text", ["no encienden", "se reinician solas", "sale humo", "tardan mucho en prender",
                                  "no dan imagen", "se quemaron con una descarga"])
def test_fallas_siguen_siendo_falla(text: str) -> None:  # NF24, NF31: lo que no debe cambiar
    assert not is_question(text) and "symptoms" in deterministic_extract(text, KB, "symptoms"), text


# --------------------------------------------------------------------------------- NF23: evasivas y lugares
@pytest.mark.parametrize("text", ["Ahorita le pregunto al ingeniero", "Le pregunto al técnico",
                                  "Voy a preguntarle al técnico", "Tengo que preguntarle al ingeniero",
                                  "El técnico te explica", "Ahorita le hablo al técnico", "Ahorita te las describo"])
def test_evasivas_que_aplazan_el_dato(text: str) -> None:  # NF23
    assert is_evasive(text), text
    assert "symptoms" not in deterministic_extract(text, KB, "symptoms"), text


@pytest.mark.parametrize("text", ["Te explico, hacen un ruido raro y se apagan", "no encienden, ya les pregunté"])
def test_falla_con_introduccion_no_es_evasiva(text: str) -> None:  # NF23: lo que no debe cambiar
    assert "symptoms" in deterministic_extract(text, KB, "symptoms"), text


@pytest.mark.parametrize("text", ["En nuestras oficinas", "En el nodo", "En el corporativo", "En la central",
                                  "En el site", "En la matriz", "Están en el sitio", "En varios lados",
                                  "En diferentes ciudades", "Nacional", "En el NOC"])
def test_lugares_genericos_no_son_ubicacion(text: str) -> None:  # NF23
    assert "location" not in deterministic_extract(text, KB, "location"), text


@pytest.mark.parametrize("text,city", [("En Tehuacán", "Tehuacán"), ("Tlaxcoapan, Hgo", "Tlaxcoapan"),
                                       ("En La Paz", "La Paz"), ("Monterrey", "Monterrey"),
                                       ("En Lagos de Moreno", "Lagos de Moreno")])
def test_ciudades_siguen_siendo_ubicacion(text: str, city: str) -> None:  # NF23: lo que no debe cambiar
    assert city in deterministic_extract(text, KB, "location").get("location", ""), text


# --------------------------------------------------------------------------------- NV3-17, NV3-9, NV3-10
@pytest.mark.parametrize("text", ["1. ONT, 2. Huawei HG8245H, 3. 40, 4. no encienden, 5. Puebla, Puebla",
                                  "1) ONT 2) Huawei HG8245H 3) 40 4) no encienden 5) Puebla, Puebla",
                                  "1.- ONT; 2.- Huawei HG8245H; 3.- 40; 4.- no encienden; 5.- Puebla, Puebla"])
def test_lista_numerada_en_una_linea(text: str) -> None:  # NV3-17
    parts = split_numbered_answers(text)
    assert parts == {1: "ONT", 2: "Huawei HG8245H", 3: "40", 4: "no encienden", 5: "Puebla, Puebla"}, parts


@pytest.mark.parametrize("text", ["Tengo 2 tipos: OLT y ONT", "Son 3. ONT que no encienden", "No encienden 2 de 3"])
def test_numeros_sueltos_no_son_lista(text: str) -> None:  # NV3-17: lo que no debe cambiar
    assert split_numbered_answers(text) == {}, text


def test_cantidad_por_tipo() -> None:  # NV3-9
    assert quantities_by_type("Quiero cotizar 20 ONT y 30 STB Huawei", KB) == {"ONT": 20, "STB": 30}
    assert quantities_by_type("30 ONTs y 10 decodificadores", KB) == {"ONT": 30, "STB": 10}
    assert quantities_by_type("40 equipos ONT y STB", KB) == {}
    assert quantities_by_type("20 ONT Huawei HG8245H", KB) == {"ONT": 20}


def test_varios_modelos_y_lote_descrito() -> None:  # NV3-9, HU3-8
    assert brand_models_mentioned("Huawei HG8245H y Huawei EC6108V9", KB) == ["Huawei HG8245H", "Huawei EC6108V9"]
    assert brand_models_mentioned("Huawei HG8245H", KB) == ["Huawei HG8245H"]
    assert describes_lot("Hola, tengo unos módems de fibra dañados", KB)
    assert describes_lot("45 ONT ZTE F660", KB) and describes_lot("son 20 ONT y 30 STB", KB)
    assert not describes_lot("¿Reparan ONT Huawei?", KB) and not describes_lot("Hola", KB)


def test_son_mixtos_con_dos_tipos_no_es_marcador_de_modelos() -> None:  # NV3-10
    assert deterministic_extract("ONT y STB, son mixtos", KB, "brand_model").get("brand_model") != MIXED_MODELS
    assert deterministic_extract("son mixtos", KB, "brand_model").get("brand_model") == MIXED_MODELS


# --------------------------------------------------------------------------------- NV3-16, HU3-13, HU3-1
@pytest.mark.parametrize("text", ["Quiero cambiar la cantidad a 50", "¿Me puedes cambiar la ciudad?",
                                  "Al final son 50 equipos", "Ahora son 50", "Cambia la ciudad a Zapopan, Jalisco",
                                  "¿Me puedes cambiar la cantidad a 50?", "Agrégale 10 más", "Ya no son 40, son 50"])
def test_peticiones_de_cambio(text: str) -> None:  # NV3-16
    assert is_change_request(text), text


@pytest.mark.parametrize("text", ["¿Cómo les mando los equipos?", "¿Cuánto cuesta?", "¿Tienen garantía?", "Gracias",
                                  "cotizar"])
def test_no_son_peticiones_de_cambio(text: str) -> None:  # NV3-16: lo que no debe cambiar
    assert not is_change_request(text), text


def test_mismo_lugar_y_afirmacion_de_solicitud_activa() -> None:  # HU3-13, HU3-1
    assert all(same_place(t) for t in ("mismo lugar", "Es el mismo lugar", "la misma ciudad", "igual que antes"))
    assert not same_place("Monterrey") and not same_place("en el mismo estado de siempre, Puebla")
    assert claims_active_request("Entendido, tu solicitud RAM-000001 sigue activa y un asesor te contactará.")
    assert claims_active_request("No la cancelé, sigue en proceso.")
    assert not claims_active_request("Con gusto te ayudo con la cotización.")


# --------------------------------------------------------------------------------- mensajes fijos nuevos
def _new_fixed_messages() -> dict[str, str]:
    f = "RAM-000123"
    return {
        "lead_cancelled": msg.lead_cancelled(f), "confirm_cancel": msg.confirm_cancel(f),
        "offer_declined": msg.offer_declined(f), "cancel_kept": msg.cancel_kept(f),
        "lead_reactivated": msg.lead_reactivated(f), "lead_is_cancelled": msg.lead_is_cancelled(f),
        "opt_out_folio": msg.opt_out_ack(f), "opt_out_avisado": msg.opt_out_ack(None, notified=True),
        "opt_out_simple": msg.opt_out_ack(None), "extra_lot": msg.extra_lot_later(["STB"]),
        "extra_lot_sin_tipo": msg.extra_lot_later(None), "extra_lot_registrado": msg.extra_lot_later(["OLT"], True),
    }


@pytest.mark.parametrize("kb_name", ["real", "llena"])
@pytest.mark.parametrize("context", ["", "No gracias", "No me contacten", "¿Me puedes cambiar la cantidad?"])
def test_mensajes_fijos_nuevos_pasan_el_guardarrail(kb_name: str, context: str) -> None:
    kb = KB if kb_name == "real" else KB_FILLED
    guard = OutputGuardrail(kb, max_chars=4000)
    failures = {n: sorted(r.rules) for n, t in _new_fixed_messages().items()
                if not (r := guard.check(t, context_text=context)).ok}
    assert not failures, failures


def test_la_baja_no_promete_contacto() -> None:  # NV3-8
    for text in (msg.opt_out_ack("RAM-000001"), msg.opt_out_ack(None, True), msg.opt_out_ack(None)):
        assert "te contactará" not in text and "Avisé a un asesor" not in text
    # ronda 4: la baja siempre avisa a ventas; sin aviso entregado no se dice "avisé" (antes: "no avisé a ningún
    # asesor")
    assert "no pude avisar" in msg.opt_out_ack(None) and "avisé al equipo comercial" in msg.opt_out_ack(None, True)


# =============================================================================================== conversaciones
# --------------------------------------------------------------------------------- HU3-0: "no gracias" no cancela
@pytest.mark.parametrize("negativa", ["no gracias", "no, gracias", "ok no gracias", "No, gracias."])
def test_no_gracias_tras_la_oferta_de_otro_lote_no_cancela(fresh, negativa: str) -> None:  # HU3-0
    for c in both_modes(fresh, QUOTE_TURN, agent_turn("Con gusto, quedo al pendiente.", intent="otro")):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        r = talk(c, "gracias")[-1]
        assert "escribe *cotizar*" in r.text
        r = talk(c, negativa)[-1]
        assert "sigue activa" in r.text and "RAM-000001" in r.text and "cancelé" not in r.text, r.text
        assert c.db.get_lead(lead_id)["status"] == "nuevo"
        assert notif_files(c, "cancelado_") == [] and conv(c).stage == "completed"


@pytest.mark.parametrize("negativa", ["mejor no", "Siempre no", "ya no", "Ya no va", "Por ahora no, gracias",
                                      "Mejor lo dejamos así"])
def test_negativa_ambigua_pide_confirmacion(fresh, negativa: str) -> None:  # HU3-0, NF26
    for c in both_modes(fresh):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        r = talk(c, negativa)[-1]
        assert r.text == msg.confirm_cancel("RAM-000001"), r.text
        assert c.db.get_lead(lead_id)["status"] == "nuevo" and notif_files(c, "cancelado_") == []


@pytest.mark.parametrize("respuesta,cancela", [("sí", True), ("Sí, por favor", True), ("cancelar", True),
                                               ("no", False), ("No, déjala", False), ("mejor no", False)])
def test_confirmar_o_no_la_cancelacion(fresh, respuesta: str, cancela: bool) -> None:  # HU3-0
    for c in both_modes(fresh):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        talk(c, "Siempre no")
        r = talk(c, respuesta)[-1]
        status = c.db.get_lead(lead_id)["status"]
        if cancela:
            assert "cancelé tu solicitud" in r.text and status == "cancelado_por_cliente"
            assert notif_files(c, "cancelado_") == ["cancelado_RAM-000001.md"]
        else:
            assert "no cancelé nada" in r.text and status == "nuevo" and notif_files(c, "cancelado_") == []


@pytest.mark.parametrize("frase", ["Quiero cancelar mi solicitud", "Ya no la ocupo", "Ya no me interesa la cotización",
                                   "No gracias, ya lo resolvimos", "Anula mi solicitud", "Ya no las vamos a mandar"])
def test_cancelacion_explicita_cancela_sin_preguntar(fresh, frase: str) -> None:  # HU3-0, NF26
    for c in both_modes(fresh):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        r = talk(c, frase)[-1]
        assert "cancelé tu solicitud" in r.text and "*reactivar*" in r.text, r.text
        assert c.db.get_lead(lead_id)["status"] == "cancelado_por_cliente"


# --------------------------------------------------------------------------------- HU3-1: retractarse
@pytest.mark.parametrize("retracta", ["no espera, no queria cancelar", "reactivar", "Me equivoqué", "Sí la quiero"])
def test_retractarse_reactiva_y_avisa_a_ventas(fresh, retracta: str) -> None:  # HU3-1
    bad = agent_turn("Entendido, tu solicitud RAM-000001 sigue activa y un asesor te contactará.", intent="otro")
    for c in both_modes(fresh, QUOTE_TURN, bad):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        talk(c, "Ya no la ocupo")
        r = talk(c, retracta)[-1]
        assert "reactivé tu solicitud" in r.text and r.stage == "completed", r.text
        assert c.db.get_lead(lead_id)["status"] == "nuevo"
        assert notif_files(c, "lead_") == ["lead_RAM-000001.md", "lead_RAM-000001_2.md"]
        aviso = (c.settings.notifications_dir / "lead_RAM-000001_2.md").read_text(encoding="utf-8")
        assert "REACTIVADA" in aviso


def test_el_modelo_no_dice_que_una_solicitud_cancelada_sigue_activa(fresh) -> None:  # HU3-1
    bad = agent_turn("Entendido, tu solicitud RAM-000001 sigue activa y un asesor te contactará.", intent="otro")
    c = fresh(llm=scripted(QUOTE_TURN, bad))
    lead_id = talk(c, FULL_LOT)[-1].lead_id
    talk(c, "Ya no la ocupo")
    r = talk(c, "ok")[-1]
    assert "sigue activa" not in r.text and r.text == msg.lead_is_cancelled("RAM-000001"), r.text
    assert c.db.get_lead(lead_id)["status"] == "cancelado_por_cliente"
    # sin ninguna solicitud tampoco puede decirlo
    c2 = fresh(llm=fixed_llm(bad))
    r = talk(c2, "hola", who="5215550000302")[-1]
    assert "sigue activa" not in r.text and "No tienes una solicitud" in r.text


def test_solicitud_activa_si_puede_decirse_activa(fresh) -> None:  # HU3-1: lo que no debe cambiar
    # Conversación de vuelta en "chat" con su solicitud activa (estado guardado así): decir que sigue activa es cierto
    # y no se reemplaza por "No tienes una solicitud".
    ok = agent_turn("Tu solicitud RAM-000001 sigue activa.", intent="otro")
    c = fresh(llm=scripted(QUOTE_TURN, ok))
    lead_id = talk(c, FULL_LOT)[-1].lead_id
    cv = conv(c)
    cv.stage, cv.slots = "chat", {}
    c.db.save_conversation(cv)
    r = talk(c, "¿y mi solicitud?")[-1]
    assert r.text == "Tu solicitud RAM-000001 sigue activa.", r.text
    assert c.db.get_lead(lead_id)["status"] == "nuevo"


def test_cotizar_despues_de_cancelar_sigue_funcionando(fresh) -> None:  # HU3-1: lo que no debe cambiar
    c = fresh()
    talk(c, FULL_LOT, "Ya no la ocupo")
    r = talk(c, "cotizar")[-1]
    assert r.stage == "capturing" and conv(c).slots == {}


# --------------------------------------------------------------------------------- NV3-8: baja
@pytest.mark.parametrize("baja", ["No me contacten", "No me hablen", "Ya no me llamen por favor",
                                  "Cancela todo y no me llamen"])
def test_baja_con_solicitud_cancela_y_avisa_sin_paso_a_asesor(fresh, baja: str) -> None:  # NV3-8
    llm_turn = agent_turn("Claro, un asesor te contactará.", intent="hablar_con_humano", wants_human=True)
    for c in both_modes(fresh, QUOTE_TURN, llm_turn):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        r = talk(c, baja)[-1]
        assert "Cancelé tu solicitud" in r.text and "te contactará" not in r.text, r.text
        assert c.db.get_lead(lead_id)["status"] == "cancelado_por_cliente"
        assert notif_files(c, "cancelado_") == ["cancelado_RAM-000001.md"] and notif_files(c, "asesor_") == []
        cv = conv(c)
        assert not cv.handoff and any(n.startswith("baja:") for n in cv.notes)


def test_baja_tras_pedir_asesor_avisa_a_ventas(fresh) -> None:  # NV3-8
    c = fresh()
    talk(c, "Quiero hablar con un asesor")
    assert len(notif_files(c, "asesor_")) == 1 and conv(c).handoff
    r = talk(c, "Mejor no me contacten")[-1]
    assert "avisé al equipo comercial" in r.text and "te contactará" not in r.text, r.text
    assert notif_files(c, "cancelado_") == [] and len(notif_files(c, "asesor_")) == 1
    bajas = notif_files(c, "baja_")
    assert len(bajas) == 1, bajas
    aviso = (c.settings.notifications_dir / bajas[0]).read_text(encoding="utf-8")
    assert aviso.startswith("# Baja") and "NO CONTACTAR" in aviso
    assert not conv(c).handoff


def test_baja_sin_nada_pendiente_avisa_no_contactar(fresh) -> None:  # NV3-8
    # Ronda 4 (B2-24): la baja SIEMPRE avisa a ventas "NO CONTACTAR" (antes, sin nada pendiente, no avisaba a nadie).
    for c in both_modes(fresh, agent_turn("Un asesor te llamará.", intent="hablar_con_humano", wants_human=True)):
        r = talk(c, "No me llamen")[-1]
        assert "avisé al equipo comercial" in r.text and "te llamará" not in r.text, r.text
        assert len(notif_files(c, "baja_")) == 1 and notif_files(c, "asesor_") == [], notif_files(c)
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT")
    r = talk(c, "No me contacten")[-1]
    assert conv(c).stage == "chat" and len(notif_files(c, "baja_")) == 1 and "avisé al equipo comercial" in r.text


def test_reclamo_de_contacto_y_preferencia_de_canal_no_son_baja(fresh) -> None:  # NV3-8
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, "Aún no me contactan")[-1]
    assert conv(c).handoff and len(notif_files(c, "asesor_")) == 1 and "Avisé a un asesor" in r.text
    c2 = fresh()
    lead_id = talk(c2, FULL_LOT, who="5215550000303")[-1].lead_id
    talk(c2, "No me llamen, mejor escríbanme por aquí", who="5215550000303")
    assert c2.db.get_lead(lead_id)["status"] == "nuevo" and notif_files(c2, "cancelado_") == []


def test_esperar_no_cancela_la_solicitud(fresh) -> None:  # NV3-8: "todavía no" no es baja
    c = fresh()
    lead_id = talk(c, FULL_LOT)[-1].lead_id
    talk(c, "No me llamen todavía")
    assert c.db.get_lead(lead_id)["status"] == "nuevo" and notif_files(c, "cancelado_") == []
    assert not any(n.startswith("baja:") for n in conv(c).notes)


def test_pedir_asesor_despues_de_la_baja_la_deja_sin_efecto(fresh) -> None:  # NV3-8
    c = fresh()
    talk(c, "No me contacten")
    talk(c, "Bueno, siempre sí, pásame con un asesor")
    cv = conv(c)
    assert cv.handoff and not any(n.startswith("baja:") for n in cv.notes)
    assert len(notif_files(c, "asesor_")) == 1


# --------------------------------------------------------------------------------- HU3-9, NF27, NF28: asesor en KB local
@pytest.mark.parametrize("frase", ["quiero hablar con ventas", "pasame con ventas por favor",
                                   "me comunicas con el area comercial?", "Ponme con un asesor",
                                   "¿Me pone con un asesor?", "Quisiera que me atendiera una persona",
                                   "con quien puedo hablar para cotizar?"])
def test_pedir_ventas_en_kb_local_avisa(fresh, frase: str) -> None:  # HU3-9, NF27, NF28
    c = fresh()
    r = talk(c, frase)[-1]
    assert conv(c).handoff and len(notif_files(c, "asesor_")) == 1, r.text
    assert "Gracias, lo anoto" not in r.text


def test_negar_al_asesor_no_pasa_a_asesor_aunque_el_modelo_lo_marque(fresh) -> None:  # NV3-8
    turn = agent_turn("Te comunico con un asesor.", intent="hablar_con_humano", wants_human=True)
    c = fresh(llm=fixed_llm(turn))
    talk(c, "No quiero hablar con un asesor, solo dime si reparan OLT")
    assert not conv(c).handoff and notif_files(c, "asesor_") == []


# --------------------------------------------------------------------------------- HU3-6, NF30, NV3-16: etapa completada
def test_pregunta_tras_registrar_recibe_su_respuesta(fresh) -> None:  # HU3-6
    envio = agent_turn("Recibimos equipos de otros estados por paquetería; un asesor te indica cómo enviarlos.",
                       intent="pregunta_envio", wants_quote=True)
    c = fresh(llm=scripted(QUOTE_TURN, envio))
    talk(c, FULL_LOT)
    r = talk(c, "¿Cómo les mando los equipos?")[-1]
    assert "paquetería" in r.text and "sigue registrada" not in r.text, r.text
    local = fresh()
    talk(local, FULL_LOT, who="5215550000304")
    for q in ("¿Cómo les mando los equipos?", "¿A dónde llevo los equipos?"):
        r = talk(local, q, who="5215550000304")[-1]
        assert r.text != msg.folio_reminder("RAM-000001") and "RAM Electronics se dedica" not in r.text, r.text
    r = talk(local, "¿Cuánto costaría?", who="5215550000304")[-1]
    assert "diagnóstico" in r.text and "RAM-000001" in r.text, r.text


@pytest.mark.parametrize("cambio", ["¿Me puedes cambiar la cantidad a 50?", "Quiero cambiar la cantidad a 50",
                                    "Al final son 50 equipos", "Ahora son 50", "Cambia la ciudad a Zapopan, Jalisco",
                                    "el modelo es ZXV10 B760H"])
def test_peticion_de_cambio_tras_registrar_no_recibe_un_si(fresh, cambio: str) -> None:  # NV3-16, NF30
    si = agent_turn("Sí, claro, ya lo cambié.", intent="otro")
    for c in both_modes(fresh, QUOTE_TURN, si):
        lead_id = talk(c, FULL_LOT)[-1].lead_id
        r = talk(c, cambio)[-1]
        assert r.text == msg.registered_no_changes("RAM-000001"), r.text
        lead = c.db.get_lead(lead_id)
        assert lead["quantity"] == 40 and lead["location"] == "Guadalajara, Jalisco"


def test_otro_lote_tras_registrar_inicia_la_captura(fresh) -> None:  # NF30
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, FULL_LOT)
        r = talk(c, "Y 30 ONT ZTE F660 que no encienden")[-1]
        assert r.stage == "capturing", r.text
        assert conv(c).slots == {"equipment_type": "ONT", "brand_model": "ZTE F660", "quantity": 30,
                                 "symptoms": "no encienden"}
        r = talk(c, "mismo lugar")[-1]  # HU3-13(e)
        assert r.folio == "RAM-000002" and c.db.get_lead(2)["location"] == "Guadalajara, Jalisco"


def test_mismo_lote_repetido_tras_registrar_no_abre_otra_captura(fresh) -> None:  # NF30: no debe cambiar
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, "Son 40 decodificadores ZTE ZXV10 B860H")[-1]
    assert r.stage == "completed" and "RAM-000002" not in r.text


# --------------------------------------------------------------------------------- HU3-8: KB local sin "cotizar"
@pytest.mark.parametrize("primero", ["Hola, tengo unos módems de fibra dañados", "buenas, ocupo que me revisen unas ONT",
                                     "kiero cotisar unas onts", "Tengo 45 ONT ZTE F660"])
def test_kb_local_inicia_la_captura_con_datos_del_lote(fresh, primero: str) -> None:  # HU3-8
    c = fresh()
    r = talk(c, primero)[-1]
    assert r.stage == "capturing" and "RAM Electronics se dedica" not in r.text, r.text


def test_kb_local_conversacion_por_mensajes_sueltos_registra_el_lead(fresh) -> None:  # HU3-8, HU3-13(c)
    c = fresh()
    rs = talk(c, "Hola, tengo unos módems de fibra dañados", "zte f660", "tengo 45", "Ecatepec, Estado de México")
    assert rs[-1].folio == "RAM-000001", rs[-1].text
    lead = c.db.get_lead(1)
    assert (lead["equipment_type"], lead["brand_model"], lead["quantity"]) == ("ONT", "ZTE F660", 45)
    assert len({r.text for r in rs}) == len(rs)  # sin la misma respuesta repetida


@pytest.mark.parametrize("texto", ["Hola", "¿Qué equipos reparan?", "¿Reparan ONT Huawei?", "¿Dónde están?"])
def test_kb_local_preguntas_y_saludos_no_inician_captura(fresh, texto: str) -> None:  # HU3-8: no cambia
    c = fresh()
    assert talk(c, texto)[-1].stage == "chat"


# --------------------------------------------------------------------------------- HU3-13(a): modelo en una pregunta
def test_modelo_de_una_pregunta_se_prellena(fresh) -> None:  # HU3-13
    for c in both_modes(fresh, agent_turn("Un técnico evalúa ese modelo con diagnóstico.",
                                                    intent="pregunta_servicio"), QUOTE_TURN, DATA_TURN):
        talk(c, "¿Reparan ONT Huawei EG8145V5?")
        r = talk(c, "ok, quiero cotizar 70, se reinician solas")[-1]
        assert conv(c).slots.get("brand_model") == "Huawei EG8145V5", conv(c).slots
        assert "Marca y modelo" not in r.text and "marca y modelo" not in r.text


def test_dos_modelos_en_preguntas_no_se_prellenan(fresh) -> None:  # HU3-13: lo que no debe cambiar
    c = fresh()
    talk(c, "¿Reparan HG8245H?", "¿Y EG8145V5?")
    talk(c, "quiero cotizar 70")
    assert "brand_model" not in conv(c).slots


# --------------------------------------------------------------------------------- NV3-9, NV3-10: lotes mixtos
@pytest.mark.parametrize("mensaje,eleccion,tipo,cantidad", [
    ("Quiero cotizar 20 ONT y 20 STB Huawei que no encienden, estamos en Puebla", "Las dos", "ONT y STB", 40),
    ("Quiero cotizar 30 ONT y 10 STB Huawei que no encienden, estamos en Puebla", "Las dos", "ONT y STB", 40),
    ("Quiero cotizar 20 ONT y 30 STB Huawei que no encienden, estamos en Puebla", "STB", "STB", 30),
    ("Quiero cotizar 30 ONT y 10 STB Huawei que no encienden, estamos en Puebla", "ONT", "ONT", 30),
])
def test_cantidad_de_cada_tipo_en_un_lote_con_dos_tipos(fresh, mensaje: str, eleccion: str, tipo: str,
                                                        cantidad: int) -> None:  # NV3-9
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, mensaje)
        assert "quantity" not in conv(c).slots  # la de un sublote no es la del lote
        talk(c, eleccion)
        slots = conv(c).slots
        assert (slots["equipment_type"], slots["quantity"]) == (tipo, cantidad), slots


def test_sin_cantidad_por_tipo_se_pregunta(fresh) -> None:  # NV3-9
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT y unas STB Huawei que no encienden, estamos en Puebla", "Las dos")
    assert "quantity" not in conv(c).slots
    r = talk(c, "Huawei HG8245H y Huawei EC6108V9")[-1]
    assert "cantidad" in r.text.lower()


def test_total_del_lote_se_respeta(fresh) -> None:  # NV3-9: lo que no debe cambiar
    c = fresh()
    talk(c, "Quiero cotizar 40 equipos ONT y STB Huawei que no encienden, estamos en Puebla", "Las dos")
    assert conv(c).slots["quantity"] == 40


def test_lote_mixto_guarda_todos_los_modelos_y_son_mixtos_no_borra_nada(fresh) -> None:  # NV3-9, NV3-10
    c = fresh()
    talk(c, "Quiero cotizar 40 equipos Huawei que no encienden, estamos en Puebla", "Son ONTs y decos",
         "Las dos: ONT y STB")
    r = talk(c, "ONT y STB, son mixtos")[-1]
    assert conv(c).slots.get("brand_model") != MIXED_MODELS and r.stage == "capturing"
    r = talk(c, "Huawei HG8245H y Huawei EC6108V9")[-1]
    assert r.folio == "RAM-000001" and c.db.get_lead(1)["brand_model"] == "Huawei HG8245H y Huawei EC6108V9"


# --------------------------------------------------------------------------------- NV3-17: lista en una línea
@pytest.mark.parametrize("respuesta", ["1. ONT, 2. Huawei HG8245H, 3. 40, 4. no encienden, 5. Puebla, Puebla",
                                       "1) ONT 2) Huawei HG8245H 3) 40 4) no encienden 5) Puebla, Puebla"])
def test_lista_numerada_en_una_linea_registra_el_lead(fresh, respuesta: str) -> None:  # NV3-17
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, "Quiero cotizar")
        r = talk(c, respuesta)[-1]
        assert r.folio == "RAM-000001", r.text
        lead = c.db.get_lead(1)
        assert (lead["quantity"], lead["symptoms"], lead["location"]) == (40, "no encienden", "Puebla, Puebla")


# --------------------------------------------------------------------------------- NF20, NF25: corrección a media captura
@pytest.mark.parametrize("correccion", ["Ay perdón, son 30", "Uy no, son 30", "Rectifico, son 30", "No, son 30",
                                        "Son treinta, perdón", "Ups, son 30", "en vez de 20 son 30"])
def test_correccion_natural_de_cantidad_en_la_captura(fresh, correccion: str) -> None:  # NF20, NF25
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, "Quiero cotizar ONTs Huawei HG8245H", "20")
        talk(c, correccion)
        slots = conv(c).slots
        assert slots["quantity"] == 30 and "symptoms" not in slots, slots
        r = talk(c, "no encienden", "Estamos en Puebla")[-1]
        assert r.folio == "RAM-000001" and c.db.get_lead(1)["quantity"] == 30


# --------------------------------------------------------------------------------- NF32: confirmar el dato en disputa
@pytest.mark.parametrize("respuesta", ["El correcto es 300", "La cantidad correcta es 300", "Ponle 300",
                                       "Déjalo en 300", "Cámbialo a 300", "Que sean 300", "Son 300, el 200 fue error",
                                       "300 es el bueno", "Va el nuevo", "El nuevo", "300 no 200"])
def test_confirmacion_del_dato_en_disputa(fresh, respuesta: str) -> None:  # NF32
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, ONT_LOT)
        r = talk(c, "Son 300 ONT, estamos en Monterrey")[-1]
        assert r.folio is None and "200" in r.text and "300" in r.text
        r = talk(c, respuesta)[-1]
        assert r.folio == "RAM-000001", r.text
        assert c.db.get_lead(1)["quantity"] == 300


@pytest.mark.parametrize("respuesta,valor", [("ok", 200), ("El anterior", 200), ("Sí, 300", 300), ("300", 300)])
def test_confirmacion_que_conserva_o_reemplaza(fresh, respuesta: str, valor: int) -> None:  # NF32: no cambia
    c = fresh()
    talk(c, ONT_LOT, "Son 300 ONT, estamos en Monterrey")
    assert talk(c, respuesta)[-1].folio == "RAM-000001"
    assert c.db.get_lead(1)["quantity"] == valor


def test_confirmacion_ambigua_vuelve_a_preguntar(fresh) -> None:  # NF32
    c = fresh()
    talk(c, ONT_LOT, "Son 300 ONT, estamos en Monterrey")
    r = talk(c, "No sé si 200 o 300")[-1]
    assert r.folio is None and c.db.get_lead(1) is None and msg.confirm_before_saving() in r.text
    assert talk(c, "300")[-1].folio == "RAM-000001" and c.db.get_lead(1)["quantity"] == 300


def test_va_el_nuevo_con_el_modelo_que_extrae_el_valor_viejo(fresh) -> None:  # NF32
    viejo = agent_turn("Gracias.", intent="dar_datos", quantity=200)
    c = fresh(llm=scripted(QUOTE_TURN, DATA_TURN, viejo))
    talk(c, ONT_LOT, "Son 300 ONT, estamos en Monterrey")
    assert talk(c, "Va el nuevo")[-1].folio == "RAM-000001" and c.db.get_lead(1)["quantity"] == 300


# --------------------------------------------------------------------------------- NF29: otro lote a media captura
@pytest.mark.parametrize("extra", ["Perdón, es que estaba en junta. También tenemos 50 STB",
                                   "Disculpa, es que también hay unas OLT dañadas",
                                   "Perdón, es que también traigo 30 decos"])
def test_otro_lote_a_media_captura_no_reemplaza_el_lote(fresh, extra: str) -> None:  # NF29
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, "Quiero cotizar 200 ONT Huawei HG8245H que no encienden")
        r = talk(c, extra)[-1]
        assert "*cotizar*" in r.text and "Veo un dato distinto" not in r.text, r.text
        r = talk(c, "Monterrey")[-1]
        lead = c.db.get_lead(1)
        assert r.folio == "RAM-000001"
        assert (lead["equipment_type"], lead["brand_model"], lead["quantity"], lead["symptoms"]) == (
            "ONT", "Huawei HG8245H", 200, "no encienden")


def test_otro_lote_en_el_mensaje_que_completa(fresh) -> None:  # NF29
    c = fresh()
    talk(c, "Quiero cotizar 200 ONT Huawei HG8245H que no encienden")
    r = talk(c, "Estamos en Monterrey, también tenemos 50 STB")[-1]
    assert r.folio == "RAM-000001" and "otro lote" in r.text and "*cotizar*" in r.text
    assert c.db.get_lead(1)["equipment_type"] == "ONT"


# --------------------------------------------------------------------------------- NF24, NF31: preguntas en la captura
@pytest.mark.parametrize("pregunta", ["y si vuelven a fallar", "Y si se vuelven a quemar", "tiene garantia",
                                      "piden anticipo", "tardan en entregar"])
def test_pregunta_sin_signos_con_la_falla_pendiente(fresh, pregunta: str) -> None:  # NF24, NF31
    garantia = agent_turn("Las condiciones de garantía te las confirma un asesor por escrito en la cotización.",
                          intent="pregunta_garantia", symptoms=pregunta)
    for c in both_modes(fresh, QUOTE_TURN, garantia):
        talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla")
        r = talk(c, pregunta)[-1]
        assert r.folio is None and "symptoms" not in conv(c).slots, (pregunta, conv(c).slots)
        assert "No identifiqué" not in r.text and "Gracias, lo anoto" not in r.text, r.text


def test_si_se_vuelven_a_quemar_con_intencion_de_pregunta_del_modelo(fresh) -> None:  # NF24
    garantia = agent_turn("La garantía la confirma un asesor por escrito.", intent="pregunta_garantia")
    c = fresh(llm=scripted(QUOTE_TURN, garantia))
    talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla")
    talk(c, "si se queman de nuevo")
    assert "symptoms" not in conv(c).slots


@pytest.mark.parametrize("lugar", ["Llegan a Monterrey", "Recogen en Toluca", "Tienen cobertura en Mérida"])
def test_pregunta_de_cobertura_no_es_la_ciudad(fresh, lugar: str) -> None:  # NF24
    c = fresh()
    talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden")
    r = talk(c, lugar)[-1]
    assert r.folio is None and "location" not in conv(c).slots and "No identifiqué" not in r.text, r.text


# --------------------------------------------------------------------------------- NF23: evasivas en la captura
@pytest.mark.parametrize("evasiva,campo", [("Ahorita le pregunto al ingeniero", "symptoms"),
                                           ("El técnico te explica", "symptoms"),
                                           ("En nuestras oficinas", "location"), ("En el nodo", "location")])
def test_evasiva_como_ultimo_dato_no_registra(fresh, evasiva: str, campo: str) -> None:  # NF23
    first = ("Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla" if campo == "symptoms"
             else "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden")
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        talk(c, first)
        r = talk(c, evasiva)[-1]
        assert r.folio is None and campo not in conv(c).slots and notif_files(c, "lead_") == [], r.text
