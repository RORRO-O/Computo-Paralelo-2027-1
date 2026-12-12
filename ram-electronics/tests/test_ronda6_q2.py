"""Sexta ronda, grupo Q2: ubicación, síntomas, marca y modelo, y código de campaña. Cubre siglas que en realidad son
palabras ('Huawei BRICK'), firmas con un apellido que es lugar ('Gracias de antemano, Laura León'), respuestas sobre
quien escribe que no son la falla ('Ya te mandé las fotos', 'Las está revisando el técnico'), la corrección del
modelo sin 'corrijo' ('No es el F660, es el F670L'), preguntas indirectas por el laboratorio ('Quisiera saber si están
en Puebla'), la marca con 'varios modelos', estados vecinos sin coma, títulos antes de un nombre, ciudades mal
escritas y el código de campaña con espacio ('ont 05'). Cada prueba cita el hallazgo (`_origen`) que cubre y trae
controles: lo legítimo parecido sigue funcionando con la KB de fábrica y con la KB llena."""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from app.knowledge import KnowledgeBase
from app.leads import (MIXED_MODELS, UNKNOWN_MODEL, asks_about_lab, corrects_brand_model, detect_campaign,
                       deterministic_extract, is_model_placeholder, is_question, validate_llm_extraction, with_brand)
from app.llm import FakeLLM
from app.textnorm import extract_model_tokens, find_location
from tests.conftest import KB_PATH, agent_turn, filled_kb_data

WHO = "5215550000601"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
KBS = pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fab", "llena"])
LOT_NO_SYMPTOM = "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla, Puebla"
LOT_NO_LOCATION = "Quiero cotizar 30 ONTs Huawei HG8245H que no encienden"
CONFIRMATION = "Listo, registré tu solicitud con folio"


# ----------------------------------------------------------------------------------------------- utilidades
def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def conv(c: Any) -> Any:
    return c.db.get_conversation(WHO, "whatsapp")


def switchable_llm(first: Any) -> tuple[FakeLLM, dict[str, Any]]:
    """Modelo simulado cuyo turno se cambia entre mensajes (state['turn'])."""
    state = {"turn": first}
    return FakeLLM(lambda system, user, schema: state["turn"]), state


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base; `kb` elige la KB: 'fab' (la entregada) o 'llena' (filled_kb_data)."""
    counter = itertools.count()

    def _make(llm: Any = None, kb: str = "fab") -> Any:
        d = tmp_path / f"c{next(counter)}"
        d.mkdir(parents=True)
        kb_path = KB_PATH
        if kb == "llena":
            kb_path = d / "kb.json"
            kb_path.write_text(json.dumps(filled_kb_data(_RAW), ensure_ascii=False), encoding="utf-8")
        return make_container(llm=llm, kb_path=kb_path, db_path=d / "leads.db", notifications_dir=d / "notificaciones")
    return _make


# ================================================== reverif-B1-02: palabras en inglés o jerga después de la marca
@pytest.mark.parametrize("word", ["BRICK", "BRICKED", "STOCKS", "BULK", "TEST", "MODEMS", "ROUTERS", "GRAX",
                                  "BROTHER", "SCRAP", "JUNK", "DEAD", "LOST"])
def test_palabra_tras_la_marca_no_es_modelo(word: str) -> None:  # reverif-B1-02
    assert extract_model_tokens(f"Necesito cotizar 30 ONTs Huawei {word}, no encienden") == []


@pytest.mark.parametrize("acronym", ["GTGOG", "GTGHG", "PRWGS", "ETGOD", "GTGHK", "PRAM", "SCUN", "SPUA", "GPBD",
                                     "MPLA", "TOPB", "GPFD"])
def test_siglas_reales_tras_la_marca_siguen_siendo_modelo(acronym: str) -> None:  # reverif-B1-02 (control)
    assert extract_model_tokens(f"Necesito cotizar 30 tarjetas Huawei {acronym}, no encienden") == [acronym]


def test_brick_tras_la_marca_no_registra_el_lead(fresh: Any) -> None:  # reverif-B1-02
    c = fresh()
    r = talk(c, "Necesito cotizar 30 ONTs Huawei BRICK, no encienden, estamos en Puebla")[0]
    assert not r.folio and not c.db.list_leads()
    assert conv(c).slots.get("brand_model") in (None, "", "Huawei")


# ======================================== reverif-B1-03: firma con un apellido que es lugar al final del mensaje
SIGNATURES = ["Gracias de antemano, Laura León", "Gracias de antemano, Jorge Juárez", "Espero su respuesta, Laura León",
              "Quedo atento a su respuesta, Laura León", "Gracias por su atención, Pedro Guerrero",
              "Excelente día, Pedro Guerrero", "Que tenga buen día, Juan Hidalgo", "Quedo a la espera. Juan Hidalgo",
              "Bendiciones, Juan Hidalgo", "Gracias, saludos. Laura León", "Gracias de antemano\nLaura León",
              "Que tenga excelente día. Atte. Laura León"]


@pytest.mark.parametrize("signature", SIGNATURES)
def test_firma_con_apellido_de_lugar_no_es_la_ubicacion(signature: str) -> None:  # reverif-B1-03
    assert find_location(f"{LOT_NO_LOCATION}. {signature}") is None
    assert find_location(signature) is None


@pytest.mark.parametrize("signature", ["Excelente día, Pedro Guerrero", "Espero su respuesta, Laura León",
                                       "Gracias de antemano, Juan Pérez", "Saludos, Juan Hidalgo"])
def test_firma_como_respuesta_a_la_ciudad_no_se_guarda(signature: str) -> None:  # reverif-B1-03
    assert "location" not in deterministic_extract(signature, KB, "location")


@pytest.mark.parametrize("text, location", [
    ("Gracias, Puebla", "Puebla"), ("Saludos desde Monterrey", "Monterrey, Nuevo León"),
    ("Buen día, San Juan del Río", "San Juan del Río, Querétaro"), ("Buen día. En Tehuacán", "Tehuacán, Puebla"),
    ("Juárez Nº 120, Puebla", "Puebla"), ("Juárez N° 120, Puebla", "Puebla"), ("Juárez No. 120, Puebla", "Puebla"),
    ("Estamos en Morelos 45 Toluca", "Toluca, Estado de México"),
])
def test_ubicacion_legitima_con_saludo_o_numero_sigue(text: str, location: str) -> None:  # reverif-B1-03 (control)
    assert find_location(text) == location


@pytest.mark.parametrize("signature", ["Gracias de antemano, Laura León", "Excelente día, Pedro Guerrero"])
def test_firma_al_final_no_registra_el_lead(fresh: Any, signature: str) -> None:  # reverif-B1-03
    c = fresh()
    r = talk(c, f"{LOT_NO_LOCATION}. {signature}")[0]
    assert not r.folio and not c.db.list_leads() and "ciudad" in r.text.lower()


# =========================================== reverif-B1-06: lo que dice quien escribe no es la falla
NOT_SYMPTOMS_B1_06 = ["Ya te mandé las fotos", "Te mandé fotos", "Perdón, apenas vi el mensaje",
                      "Pues no sé, no las he revisado", "Es que no las he visto", "Las tiene el técnico",
                      "Están en bodega", "Están en el almacén", "Te comunico con el ingeniero",
                      "Ya te envié el video", "Recién vi el mensaje"]


@KBS
@pytest.mark.parametrize("text", NOT_SYMPTOMS_B1_06)
def test_respuesta_sobre_quien_escribe_no_es_la_falla(text: str, kb: KnowledgeBase) -> None:  # reverif-B1-06
    assert "symptoms" not in deterministic_extract(text, kb, "symptoms")


@KBS
@pytest.mark.parametrize("text, symptom", [
    ("Se reinician, ya te mandé las fotos", "Se reinician"), ("Están en bodega, no encienden", "no encienden"),
    ("No encienden, están en bodega", "No encienden"), ("No las he podido encender", "No las he podido encender"),
    ("No las he visto encender", "No las he visto encender"), ("Ya no encienden", "Ya no encienden"),
])
def test_falla_junto_a_lo_que_dice_quien_escribe_se_conserva(text: str, symptom: str,
                                                             kb: KnowledgeBase) -> None:  # reverif-B1-06 (control)
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == symptom


def test_las_tengo_en_puebla_sigue_siendo_ubicacion() -> None:  # reverif-B1-06 (control)
    assert deterministic_extract("Las tengo en Puebla", KB, "symptoms") == {"location": "Puebla"}


@pytest.mark.parametrize("text", ["Ya te mandé las fotos", "Perdón, apenas vi el mensaje", "Están en bodega"])
def test_respuesta_sobre_quien_escribe_no_registra_el_lead(fresh: Any, text: str) -> None:  # reverif-B1-06
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM, text)[-1]
    assert not r.folio and not c.db.list_leads()


# ================================== reverif-B1-15: la falla seguida de 'y' + evasiva o fotos conserva la falla
@KBS
@pytest.mark.parametrize("text, symptom", [
    ("La luz PON parpadea y el técnico te explica mejor", "La luz PON parpadea"),
    ("No prenden y ahorita te mando fotos", "No prenden"), ("Se reinician y luego te paso fotos", "Se reinician"),
    ("Se quedan en el logo pero el técnico te explica", "Se quedan en el logo"),
])
def test_falla_con_cola_evasiva_tras_y(text: str, symptom: str, kb: KnowledgeBase) -> None:  # reverif-B1-15
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == symptom


@pytest.mark.parametrize("text", ["No prenden y se calientan", "Se calientan y se apagan solas"])
def test_dos_fallas_con_y_se_conservan(text: str) -> None:  # reverif-B1-15 (control)
    assert deterministic_extract(text, KB, "symptoms").get("symptoms") == text


def test_falla_con_cola_evasiva_registra_el_lead(fresh: Any) -> None:  # reverif-B1-15
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM, "La luz PON parpadea y el técnico te explica mejor")[-1]
    assert r.folio and c.db.list_leads()[0]["symptoms"] == "La luz PON parpadea"


# ========================================= reverif-B1-17: corrección del modelo sin 'corrijo' ni 'perdón'
CORRECTIONS = ["No es el F660, es el F670L", "El modelo es F670L, no F660", "No F660, F670L", "F670L, no F660",
               "Son ZTE F670L, no F660", "Son F670L y no F660", "F660 no, son F670L", "Las F660 no, son F670L",
               "Perdón, es F670L. No F660", "Perdón, son F670L en lugar de F660"]


@KBS
@pytest.mark.parametrize("text", CORRECTIONS)
def test_niega_el_modelo_guardado_y_da_otro(text: str, kb: KnowledgeBase) -> None:  # reverif-B1-17
    assert corrects_brand_model(text, "ZTE F660", kb)


@KBS
@pytest.mark.parametrize("text, old", [
    ("Las F660 no encienden", "ZTE F660"), ("¿No es el F660?", "ZTE F660"), ("Son F660 no", "ZTE F660"),
    ("No F660", "ZTE F660"), ("No es el F660, es el F670L", "Huawei HG8245H"),
    ("Las F660 no prenden, las F670L sí", "ZTE F660"), ("No encienden", "ZTE F660"),
])
def test_no_es_correccion_del_modelo(text: str, old: str, kb: KnowledgeBase) -> None:  # reverif-B1-17 (control)
    assert not corrects_brand_model(text, old, kb)


@pytest.mark.parametrize("text", ["F660 no, son F670L", "Las F660 no, son F670L"])
def test_negacion_pospuesta_no_respalda_el_modelo_negado(text: str) -> None:  # reverif-B1-17
    assert deterministic_extract(text, KB_FILLED, None).get("brand_model") == "ZTE F670L"


def test_falla_con_el_modelo_no_es_negacion() -> None:  # reverif-B1-17 (control)
    assert deterministic_extract("Las F660 no encienden", KB_FILLED, None).get("brand_model") == "ZTE F660"


@pytest.mark.parametrize("kb", ["fab", "llena"])
@pytest.mark.parametrize("text", ["No es el F660, es el F670L", "El modelo es F670L, no F660", "F670L, no F660",
                                  "F660 no, son F670L", "Son ZTE F670L, no F660"])
def test_correccion_del_modelo_reemplaza_sin_conflicto(fresh: Any, text: str, kb: str) -> None:  # reverif-B1-17
    c = fresh(kb=kb)
    r = talk(c, "quiero cotizar 30 ONT ZTE F660 que no encienden", text)[-1]
    assert "Veo un dato distinto" not in r.text and "ya lo tengo registrado" not in r.text
    assert conv(c).slots["brand_model"] == "ZTE F670L"
    r = talk(c, "Saltillo, Coahuila")[0]
    assert r.folio and c.db.list_leads()[0]["brand_model"] == "ZTE F670L"


def test_correccion_del_modelo_con_el_modelo_de_lenguaje(fresh: Any) -> None:  # reverif-B1-17
    llm, state = switchable_llm(agent_turn("Con gusto.", intent="cotizar", wants_quote=True))
    c = fresh(llm=llm, kb="llena")
    talk(c, "quiero cotizar 30 ONT ZTE F660 que no encienden")
    state["turn"] = agent_turn("Gracias.", intent="dar_datos", brand_model="ZTE F670L")
    r = talk(c, "El modelo es F670L, no F660")[0]
    assert "Veo un dato distinto" not in r.text and conv(c).slots["brand_model"] == "ZTE F670L"


def test_otro_modelo_sin_negar_el_guardado_sigue_siendo_conflicto(fresh: Any) -> None:  # reverif-B1-17 (control)
    c = fresh(kb="llena")
    r = talk(c, "quiero cotizar 30 ONT ZTE F660 que no encienden", "Son F670L")[-1]
    assert "Veo un dato distinto" in r.text and conv(c).slots["brand_model"] == "ZTE F660"


# ===================================== reverif-B1-20 y reverif-B2-02: preguntas por el laboratorio, sin signos
LAB_QUESTIONS = [("Quisiera saber si están en Puebla", "Puebla"),
                 ("Quería saber si tienen sucursal en Monterrey", "Monterrey"),
                 ("Me gustaría saber si cubren Monterrey", "Monterrey"),
                 ("Me pregunto si tienen sucursal en Monterrey", "Monterrey"),
                 ("Están en la CDMX verdad", "Ciudad de México"), ("Cubren Monterrey", "Monterrey"),
                 ("Atienden Mérida", "Mérida"), ("Tienen algo en Guadalajara", "Guadalajara")]


@KBS
@pytest.mark.parametrize("text, place", LAB_QUESTIONS)
def test_pregunta_indirecta_por_el_laboratorio_no_es_la_ubicacion(text: str, place: str,
                                                                  kb: KnowledgeBase) -> None:  # B1-20, B2-02
    assert asks_about_lab(text)
    assert "location" not in deterministic_extract(text, kb, "location")
    assert validate_llm_extraction({"location": place}, text, kb) == {}


@pytest.mark.parametrize("text, location", [
    ("Estamos en Puebla", "Puebla"), ("Estan en CDMX", "Ciudad de México"),
    ("Estamos en Puebla, quisiera saber si recogen", "Puebla"), ("Están en bodega en Puebla", "Puebla"),
])
def test_ubicacion_afirmada_sigue_siendo_del_cliente(text: str, location: str) -> None:  # B1-20, B2-02 (control)
    assert deterministic_extract(text, KB, "location").get("location") == location


@pytest.mark.parametrize("text", ["Cubren la garantía", "Atienden Huawei", "Quisiera saber si pueden reparar 30 ONT"])
def test_cubren_o_atienden_sin_lugar_no_es_pregunta_por_el_laboratorio(text: str) -> None:  # B2-02 (control)
    assert not asks_about_lab(text)


@pytest.mark.parametrize("text, place", LAB_QUESTIONS[:3])
def test_pregunta_indirecta_no_registra_el_lead(fresh: Any, text: str, place: str) -> None:  # reverif-B1-20
    llm, state = switchable_llm(agent_turn("Con gusto.", intent="cotizar", wants_quote=True))
    c = fresh(llm=llm)
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden")
    state["turn"] = agent_turn("Gracias.", intent="dar_datos", location=place)
    r = talk(c, text)[0]
    assert not r.folio and not c.db.list_leads()


@pytest.mark.parametrize("text", LAB_QUESTIONS[:3] + LAB_QUESTIONS[4:6])
def test_pregunta_indirecta_no_registra_el_lead_en_modo_local(fresh: Any, text: tuple[str, str]) -> None:  # B1-20
    c = fresh()
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", text[0])[-1]
    assert not r.folio and not c.db.list_leads()


# ===================================== reverif-B2-01: delegar la respuesta al técnico no es la falla
DELEGATIONS = ["Las está revisando el técnico", "El técnico las está revisando", "Ahorita las está viendo el técnico",
               "Las está checando el ingeniero", "El técnico es el que sabe", "El que sabe es el técnico",
               "Eso lo ve el técnico", "Las tiene el técnico", "Todavía no las revisa el técnico",
               "Eso te lo dice el técnico", "Le paso con el técnico"]


@KBS
@pytest.mark.parametrize("text", DELEGATIONS)
def test_delegar_al_tecnico_no_es_la_falla(text: str, kb: KnowledgeBase) -> None:  # reverif-B2-01
    assert "symptoms" not in deterministic_extract(text, kb, "symptoms")


@pytest.mark.parametrize("text, symptom", [("El técnico dice que no encienden", "no encienden"),
                                           ("El técnico revisó y no encienden", "no encienden"),
                                           ("El técnico las revisó: no prenden", "no prenden")])
def test_lo_que_dice_el_tecnico_de_la_falla_se_conserva(text: str, symptom: str) -> None:  # reverif-B2-01 (control)
    assert deterministic_extract(text, KB, "symptoms").get("symptoms") == symptom


@pytest.mark.parametrize("text", ["Las está revisando el técnico", "El que sabe es el técnico"])
def test_delegar_al_tecnico_no_registra_el_lead(fresh: Any, text: str) -> None:  # reverif-B2-01
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM, text)[-1]
    assert not r.folio and not c.db.list_leads()


# ===================================== reverif-B2-02: quién responde si vuelven a fallar es una pregunta
@pytest.mark.parametrize("text", ["si fallan de nuevo ustedes responden", "Si se vuelven a dañar se hacen responsables",
                                  "si no prenden ustedes responden"])
def test_quien_responde_si_fallan_es_pregunta(text: str) -> None:  # reverif-B2-02
    assert is_question(text)
    assert "symptoms" not in deterministic_extract(text, KB, "symptoms")


@pytest.mark.parametrize("text, symptom", [("Sí responden al ping pero no navegan", "no navegan"),
                                           ("No responden al ping", "No responden al ping")])
def test_responden_como_falla_sigue_siendo_falla(text: str, symptom: str) -> None:  # reverif-B2-02 (control)
    assert not is_question(text)
    assert deterministic_extract(text, KB, "symptoms").get("symptoms") == symptom


def test_quien_responde_no_registra_el_lead(fresh: Any) -> None:  # reverif-B2-02
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM, "si fallan de nuevo ustedes responden")[-1]
    assert not r.folio and not c.db.list_leads()


# ================================================ reverif-B2-12: la marca con 'varios modelos' no se pierde
@KBS
@pytest.mark.parametrize("text, value", [
    ("Huawei, varios modelos", f"Huawei, {MIXED_MODELS}"), ("Huawei de varios modelos", f"Huawei, {MIXED_MODELS}"),
    ("Son de varios modelos, todos Huawei", f"Huawei, {MIXED_MODELS}"),
    ("Huawei, no sé el modelo", f"Huawei, {UNKNOWN_MODEL}"),
])
def test_marca_con_marcador_de_modelo(text: str, value: str, kb: KnowledgeBase) -> None:  # reverif-B2-12
    assert deterministic_extract(text, kb, "brand_model")["brand_model"] == value


@pytest.mark.parametrize("text, value", [
    ("Huawei y ZTE, varios modelos", MIXED_MODELS), ("son de varias marcas", MIXED_MODELS),
    ("No son Huawei, son de varios modelos", MIXED_MODELS), ("son mixtos", MIXED_MODELS),
    ("no sé el modelo", UNKNOWN_MODEL),
])
def test_marcador_sin_una_sola_marca_no_lleva_marca(text: str, value: str) -> None:  # reverif-B2-12 (control)
    assert deterministic_extract(text, KB, "brand_model")["brand_model"] == value


def test_marca_recordada_con_marcador() -> None:  # reverif-B2-12
    assert with_brand(MIXED_MODELS, "Huawei", KB) == f"Huawei, {MIXED_MODELS}"
    assert with_brand(MIXED_MODELS, "Huawei", KB, "son de varias marcas") == MIXED_MODELS
    assert is_model_placeholder(f"Huawei, {MIXED_MODELS}") and is_model_placeholder(UNKNOWN_MODEL)
    assert not is_model_placeholder("Huawei HG8245H")


@pytest.mark.parametrize("first, answer", [
    ("Quiero cotizar 40 ONT Huawei que no encienden, estamos en Puebla", "Varios modelos"),
    ("Quiero cotizar 40 ONT Huawei que no encienden, estamos en Puebla", "Son mixtos"),
    ("Quiero cotizar 40 ONT que no encienden, estamos en Puebla", "Huawei, varios modelos"),
    ("Quiero cotizar 40 ONT que no encienden, estamos en Puebla", "Son de varios modelos, todos Huawei"),
])
def test_marca_con_varios_modelos_llega_al_lead(fresh: Any, first: str, answer: str) -> None:  # reverif-B2-12
    c = fresh()
    r = talk(c, first, answer)[-1]
    assert r.folio and c.db.list_leads()[0]["brand_model"] == f"Huawei, {MIXED_MODELS}"


def test_modelo_real_reemplaza_el_marcador_con_marca(fresh: Any) -> None:  # reverif-B2-12
    c = fresh()
    talk(c, "Quiero cotizar 40 ONT que no encienden", "Huawei, varios modelos")
    r = talk(c, "Son HG8245H")[0]
    assert "Veo un dato distinto" not in r.text and conv(c).slots["brand_model"] == "Huawei HG8245H"


def test_marcador_no_reemplaza_un_modelo_real(fresh: Any) -> None:  # reverif-B2-12 (control)
    c = fresh()
    talk(c, "Quiero cotizar 40 ONT Huawei HG8245H que no encienden", "Huawei, varios modelos")
    assert conv(c).slots["brand_model"] == "Huawei HG8245H"


# ========================================= reverif-B2-18 (d): ciudad con una letra de más, de menos o cambiada
@pytest.mark.parametrize("text, location", [
    ("monterey nl", "Monterrey, Nuevo León"), ("Monterey, Nuevo León", "Monterrey, Nuevo León"),
    ("guadalajra jal", "Guadalajara, Jalisco"), ("Selaya Gto", "Celaya, Guanajuato"),
    ("saltilo coahuila", "Saltillo, Coahuila"),
])
def test_ciudad_mal_escrita_con_su_estado(text: str, location: str) -> None:  # reverif-B2-18
    assert find_location(text) == location


@pytest.mark.parametrize("text, location", [
    ("Tonala, Jalisco", "Tonalá, Jalisco"), ("Atlixco, Puebla", "Atlixco, Puebla"),
    ("Celaya, Guanajuato", "Celaya, Guanajuato"), ("Monterrey, Nuevo León", "Monterrey, Nuevo León"),
])
def test_ciudad_bien_escrita_o_no_listada_no_cambia(text: str, location: str) -> None:  # reverif-B2-18 (control)
    assert find_location(text) == location


def test_tipo_y_modelo_de_la_pregunta_se_conservan(fresh: Any) -> None:  # reverif-B2-18 (a)
    c = fresh()
    talk(c, "¿Reparan ONT Huawei HG8245H?", "Va, quiero cotizar")
    assert conv(c).slots.get("equipment_type") == "ONT" and conv(c).slots.get("brand_model") == "Huawei HG8245H"


# ======================================= reverif-B2-21: 'no se' + verbo en modo local es la falla
@KBS
@pytest.mark.parametrize("text", ["No se autentican", "No se les prende ningún led", "no se ve la señal",
                                  "No se pueden configurar", "No se dejan configurar", "No se le prende el LOS",
                                  "no se pueden usar", "No se ven los canales"])
def test_no_se_mas_verbo_es_la_falla(text: str, kb: KnowledgeBase) -> None:  # reverif-B2-21
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == text
    assert deterministic_extract(text, kb, None).get("symptoms") == text


@pytest.mark.parametrize("text", ["No sé", "No se si prenden", "No se puede saber", "no se cual es"])
def test_no_se_sin_falla_no_es_la_falla(text: str) -> None:  # reverif-B2-21 (control)
    assert "symptoms" not in deterministic_extract(text, KB, "symptoms")


@pytest.mark.parametrize("text", ["No se autentican", "No se pueden configurar"])
def test_no_se_mas_verbo_registra_el_lead(fresh: Any, text: str) -> None:  # reverif-B2-21
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM, text)[-1]
    assert r.folio and c.db.list_leads()[0]["symptoms"] == text


# ===================================== reverif-B2-25: alarma LOS antes de la coma y código con espacio
@pytest.mark.parametrize("text, symptom", [
    ("tienen luz los, sin señal", "tienen luz los, sin señal"),
    ("Tienen la luz LOS, sin señal", "Tienen la luz LOS, sin señal"),
    ("Parpadea la luz LOS, te mando fotos", "Parpadea la luz LOS"), ("no encienden, sin señal", "no encienden"),
])
def test_alarma_los_antes_de_la_coma(text: str, symptom: str) -> None:  # reverif-B2-25 (4)
    assert deterministic_extract(text, KB, "symptoms").get("symptoms") == symptom


@pytest.mark.parametrize("text", ["Hola, vengo del video ont 05", "ONT 05.", "Son ONT 05, ok", "vengo del video olt 04"])
def test_codigo_de_campana_con_espacio(text: str) -> None:  # reverif-B2-25 (5)
    code, _ = detect_campaign(text, KB)
    assert code in ("ONT-05", "OLT-04")


@pytest.mark.parametrize("text", ["Tengo 30 ONT 05 piezas", "ONT 50 piezas", "ONT 06", "ONT 005"])
def test_numero_tras_el_tipo_no_es_codigo(text: str) -> None:  # reverif-B2-25 (5, control)
    assert detect_campaign(text, KB)[0] is None


def test_codigo_con_espacio_llega_al_lead(fresh: Any) -> None:  # reverif-B2-25 (5)
    c = fresh()
    talk(c, "Hola, vengo del video ont 05")
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, en Puebla, Puebla")[0]
    assert r.folio and c.db.list_leads()[0]["campaign_code"] == "ONT-05"


# ================================== reverif-new-B1#16: dos estados vecinos sin coma no forman un municipio
@pytest.mark.parametrize("text, location", [
    ("Estamos en Morelos Guerrero", "Morelos"), ("Estamos en Hidalgo Puebla", "Hidalgo"),
    ("Estamos en Guerrero Oaxaca", "Guerrero"), ("Somos de Hidalgo Veracruz", "Hidalgo"),
    ("Atendemos Hidalgo", "Hidalgo"), ("Tenemos red en Morelos Guerrero", "Morelos"),
])
def test_estados_vecinos_sin_coma(text: str, location: str) -> None:  # reverif-new-B1#16
    assert find_location(text) == location


@pytest.mark.parametrize("text, location", [
    ("Estamos en Hidalgo Pachuca", "Pachuca, Hidalgo"), ("Hidalgo, Michoacán", "Hidalgo, Michoacán"),
    ("Morelos, Coahuila", "Morelos, Coahuila"), ("Guerrero, Tamaulipas", "Guerrero, Tamaulipas"),
])
def test_municipio_con_nombre_de_estado_sigue(text: str, location: str) -> None:  # reverif-new-B1#16 (control)
    assert find_location(text) == location


# =================================== reverif-new-B1#17: un nombre después de un título no es la ciudad
@pytest.mark.parametrize("text, location", [
    ("Lic. Ana Gómez, Puebla", "Puebla"), ("Ing. Pedro Ruiz, Querétaro", "Querétaro"),
    ("Atte. Ing. Pedro Ruiz, Querétaro", "Querétaro"), ("Saludos, Ing. Pedro Ruiz, Jalisco", "Jalisco"),
    ("Saludos, Pedro Ruiz, Jalisco", "Jalisco"),
])
def test_nombre_tras_un_titulo_no_es_la_ciudad(text: str, location: str) -> None:  # reverif-new-B1#17
    assert find_location(text) == location


@pytest.mark.parametrize("text, location", [("San Martín Texmelucan, Puebla", "San Martín Texmelucan, Puebla"),
                                            ("Santa Ana Chiautempan, Tlaxcala", "Santa Ana Chiautempan, Tlaxcala"),
                                            ("Tlaxcoapan, Hidalgo", "Tlaxcoapan, Hidalgo")])
def test_ciudad_no_listada_con_su_estado_sigue(text: str, location: str) -> None:  # reverif-new-B1#17 (control)
    assert find_location(text) == location


def test_nombre_tras_un_titulo_llega_al_lead_solo_con_el_estado(fresh: Any) -> None:  # reverif-new-B1#17
    c = fresh()
    r = talk(c, LOT_NO_LOCATION, "Lic. Ana Gómez, Puebla")[-1]
    assert r.folio and c.db.list_leads()[0]["location"] == "Puebla"
