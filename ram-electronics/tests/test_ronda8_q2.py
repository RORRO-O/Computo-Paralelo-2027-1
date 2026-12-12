"""Octava ronda, grupo Q2: ubicación, síntomas, marca y modelo, y código de campaña. Acota reglas de la ronda 7 que se
pasaban de largo y cierra variantes cercanas: la pregunta indirecta de una sola oración con todos los datos ('Quería
saber si reparan 40 ONT … en Puebla, Puebla'), la pregunta por la presencia del laboratorio en una ciudad ('si tienen
técnicos en Monterrey') o por un envío ('si pueden enviar a Monterrey', 'si envían a Mérida'), la ciudad afirmada con
un deíctico ('…, ahí estamos'), la corrección del modelo con 'también' o 'además' en otro dato, la marca junto a 'no
sé de qué modelo' o 'para fibra', el costo cuadrático de los códigos con espacio, las señales de anuncio que no lo son
('No hay video en la STB 03'), los códigos tras una frase de interés ('me interesa ONT 05'), la firma con un nombre
fuera de la lista ('Gracias, Gustavo Pérez, Jalisco') y la frase sobre quien escribe dentro de la falla ('pero estoy
sin técnico esta semana'). Cada prueba cita el hallazgo (`_origen`) que cubre y trae controles: lo legítimo parecido
sigue funcionando con la KB de fábrica y con la llena."""
from __future__ import annotations

import copy
import itertools
import json
import time
from pathlib import Path
from typing import Any

import pytest

from app.knowledge import KnowledgeBase
from app.leads import (
    MIXED_MODELS,
    UNKNOWN_MODEL,
    asks_about_lab,
    corrects_brand_model,
    detect_campaign,
    deterministic_extract,
    is_question,
    validate_llm_extraction,
    with_brand,
)
from app.llm import FakeLLM
from app.textnorm import find_location
from tests.conftest import KB_PATH, agent_turn, filled_kb_data

WHO = "5215550000801"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
KBS = pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fab", "llena"])
KB_NAMES = pytest.mark.parametrize("kb_name", ["fab", "llena"])
FULL = {"equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 40, "symptoms": "no encienden",
        "location": "Puebla, Puebla"}
LOT_NO_LOCATION = "Quiero cotizar 30 ONTs Huawei HG8245H que no encienden"
LOT_FULL = "Quiero cotizar 30 ONT Huawei HG8245H que no encienden, estamos en Puebla, Puebla"
LOT_NO_MODEL = "Quiero cotizar 40 ONT que no encienden, estamos en Puebla, Puebla"


# ----------------------------------------------------------------------------------------------- utilidades
def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def conv(c: Any) -> Any:
    return c.db.get_conversation(WHO, "whatsapp")


def only_lead(c: Any) -> dict[str, Any]:
    leads = c.db.list_leads()
    assert len(leads) == 1
    return dict(leads[0])


def scripted(*turns: Any) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite el último."""
    it = itertools.chain(turns, itertools.repeat(turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def lab_faq(kb: KnowledgeBase) -> str:
    return kb.faq_answer(next(f for f in kb.faqs() if f.get("id") == "faq_ubicacion"))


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


# ================= r7v-q2-ubic-02: la pregunta indirecta de una sola oración con todos los datos conserva los datos
_DATA = "reparan 40 ONT Huawei HG8245H que no encienden, en Puebla, Puebla"
ONE_SENTENCE_ASKS = [f"Quería saber si {_DATA}", f"Queríamos saber si {_DATA}", f"Les pregunto si {_DATA}",
                     f"Me gustaría saber si {_DATA}", f"Nos gustaría saber si {_DATA}",
                     f"Les quería preguntar si {_DATA}", f"Quisiera saber si {_DATA}", f"Mi duda es si {_DATA}",
                     f"Buen día, quería saber si {_DATA}", f"Hola, me gustaría saber si {_DATA}",
                     "Me gustaría saber si pueden cotizar la reparación de 40 ONT Huawei HG8245H que no encienden, en "
                     "Puebla, Puebla"]


@KBS
@pytest.mark.parametrize("text", ONE_SENTENCE_ASKS)
def test_pregunta_indirecta_con_los_datos_los_conserva(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-q2-ubic-02
    assert deterministic_extract(text, kb, None) == FULL
    assert is_question(text)  # control: sigue siendo pregunta (grupo I), con la FAQ que le toca


@KBS
@pytest.mark.parametrize("text, expected", [
    ("Me gustaría saber si reparan 40 ONT Huawei HG8245H que no encienden en Querétaro, Querétaro",
     {**FULL, "location": "Querétaro, Querétaro"}),
    ("Buen día, quería saber si me pueden reparar 40 ONTs Huawei HG8245H que no encienden",
     {k: v for k, v in FULL.items() if k != "location"}),
])
def test_pregunta_indirecta_variantes(text: str, expected: dict[str, Any], kb: KnowledgeBase) -> None:  # r7v-q2-ubic-02
    assert deterministic_extract(text, kb, None) == expected


@KBS
def test_pregunta_indirecta_con_clausula_propia_de_la_ciudad(kb: KnowledgeBase) -> None:  # r7v-q2-ubic-02
    """'…, son 40 y están en Querétaro': la ciudad, la falla, el tipo y el modelo se toman (la cantidad de esa cláusula
    es del grupo Q1 y BASE tampoco la tomaba)."""
    out = deterministic_extract("Me gustaría saber si reparan ONT Huawei HG8245H que no encienden, son 40 y están en "
                                "Querétaro", kb, None)
    assert {k: out.get(k) for k in ("equipment_type", "brand_model", "symptoms", "location")} == {
        "equipment_type": "ONT", "brand_model": "Huawei HG8245H", "symptoms": "no encienden", "location": "Querétaro"}


@KB_NAMES
@pytest.mark.parametrize("text", ONE_SENTENCE_ASKS[:6])
def test_pregunta_indirecta_a_media_captura_registra_el_lead(fresh: Any, kb_name: str,
                                                            text: str) -> None:  # r7v-q2-ubic-02
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar", text)[-1]
    lead = only_lead(c)
    assert r.folio and {k: lead[k] for k in FULL} == FULL


@KB_NAMES
def test_pregunta_indirecta_como_primer_mensaje_registra_el_lead(fresh: Any, kb_name: str) -> None:  # r7v-q2-ubic-02
    c = fresh(kb=kb_name)
    r = talk(c, ONE_SENTENCE_ASKS[0])[-1]
    assert r.folio and {k: only_lead(c)[k] for k in FULL} == FULL


@KB_NAMES
def test_pregunta_indirecta_sin_ciudad_pide_solo_la_ciudad(fresh: Any, kb_name: str) -> None:  # r7v-q2-ubic-02
    c = fresh(kb=kb_name)
    r = talk(c, "Buen día, quería saber si me pueden reparar 40 ONTs Huawei HG8245H que no encienden",
             "Sí, quiero cotizar")[-1]
    assert not r.folio and "Solo me falta un dato" in r.text and "ciudad" in r.text
    assert conv(c).slots["quantity"] == 40 and conv(c).slots["symptoms"] == "no encienden"


@KB_NAMES
@pytest.mark.parametrize("text", [f"Quería saber si {_DATA}", f"Nos gustaría saber si {_DATA}"])
def test_pregunta_indirecta_con_el_modelo_de_lenguaje(fresh: Any, kb_name: str, text: str) -> None:  # r7v-q2-ubic-02
    llm = scripted(agent_turn("Con gusto te ayudo.", intent="cotizar", wants_quote=True),
                   agent_turn("Con gusto te ayudo.", intent="cotizar", wants_quote=True, **FULL))
    c = fresh(llm=llm, kb=kb_name)
    r = talk(c, "Quiero cotizar", text)[-1]
    assert r.folio and {k: only_lead(c)[k] for k in FULL} == FULL


@KBS
@pytest.mark.parametrize("text", [f"Quería saber si {_DATA}", f"Les pregunto si {_DATA}"])
def test_el_modelo_se_respalda_en_la_pregunta_indirecta_propia(text: str, kb: KnowledgeBase) -> None:  # r7v-q2-ubic-02
    """El modelo de lenguaje puede extraer la marca, el modelo y la falla de la pregunta indirecta del cliente; la
    ciudad la toman las reglas (la del modelo solo se respalda con una cláusula que la afirma)."""
    out = validate_llm_extraction(FULL, text, kb)
    assert {k: out.get(k) for k in ("equipment_type", "brand_model", "quantity", "symptoms")} == {
        k: FULL[k] for k in ("equipment_type", "brand_model", "quantity", "symptoms")}


@KBS
@pytest.mark.parametrize("text, extracted, expected", [
    ("Quisiera saber si tienen garantía, están en Querétaro", {"location": "Querétaro"}, {}),
    ("Quisiera saber si tienen garantía, las ONT están en Querétaro", {"symptoms": "garantía"}, {}),
    ("Me gustaría saber si tienen garantía", {"symptoms": "garantía"}, {}),
    ("¿Me pueden reparar 40 ONT Huawei HG8245H que no encienden?", {"symptoms": "no encienden"}, {}),
])
def test_el_modelo_sigue_sin_respaldarse_en_preguntas_ajenas(text: str, extracted: dict[str, Any], expected: Any,
                                                             kb: KnowledgeBase) -> None:  # r7v-q2-ubic-02 (control)
    assert validate_llm_extraction(extracted, text, kb) == expected


@KBS
@pytest.mark.parametrize("text", ["Quería saber si están en Puebla", "Me gustaría saber si cubren Monterrey",
                                  "Les pregunto si tienen sucursal en Monterrey", "Nos gustaría saber si hacen envíos a "
                                  "Mérida", "Queríamos saber si atienden en Monterrey",
                                  "Les quería preguntar si llegan a Mérida"])
def test_el_lugar_preguntado_sigue_sin_ser_del_cliente(text: str, kb: KnowledgeBase) -> None:  # r7v-q2-ubic-02 (control)
    assert "location" not in deterministic_extract(text, kb, None)
    assert "location" not in deterministic_extract(text, kb, "location")


# ============= r7v-q2-ubic-01: la presencia del laboratorio en una ciudad por la que se pregunta no es la ubicación
LAB_PRESENCE = ["Quisiera saber si tienen técnicos en Monterrey", "Quisiera saber si tienen sede en Monterrey",
                "Quisiera saber si hay alguien en Monterrey", "Quisiera saber si tienen presencia en Monterrey",
                "Quisiera saber si trabajan con ISPs de Monterrey",
                "Quisiera saber si tienen un punto de recepción en Monterrey",
                "Me gustaría saber si tienen distribuidor en Monterrey", "Quisiera saber si cuentan con personal en "
                "Monterrey", "Quería saber si tienen gente en Monterrey"]


@KBS
@pytest.mark.parametrize("text", LAB_PRESENCE)
def test_presencia_del_laboratorio_no_es_la_ubicacion(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-q2-ubic-01
    assert asks_about_lab(text)
    assert "location" not in deterministic_extract(text, kb, "location")
    assert "location" not in deterministic_extract(f"{LOT_NO_LOCATION}. {text}", kb, None)
    assert validate_llm_extraction({"location": "Monterrey"}, text, kb) == {}


@KB_NAMES
@pytest.mark.parametrize("text", LAB_PRESENCE[:7])
def test_presencia_a_media_captura_da_la_faq_y_pide_la_ciudad(fresh: Any, kb_name: str,
                                                             text: str) -> None:  # r7v-q2-ubic-01
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_LOCATION, text)[-1]
    assert not r.folio and not c.db.list_leads() and not conv(c).slots.get("location")
    assert lab_faq(KB) in r.text and "ciudad" in r.text


@KB_NAMES
def test_presencia_con_el_modelo_de_lenguaje(fresh: Any, kb_name: str) -> None:  # r7v-q2-ubic-01
    llm = scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                              brand_model="Huawei HG8245H", quantity=30, symptoms="no encienden"),
                   agent_turn("Con gusto.", intent="pregunta_ubicacion", location="Monterrey"))
    c = fresh(llm=llm, kb=kb_name)
    r = talk(c, LOT_NO_LOCATION, LAB_PRESENCE[0])[-1]
    assert not r.folio and not c.db.list_leads()


@KBS
@pytest.mark.parametrize("text, location", [
    ("Quisiera saber si tienen garantía, tengo las ONT en Querétaro", "Querétaro"),
    ("Quisiera saber si tienen refacciones para las ONT que tenemos en Puebla", "Puebla"),
    ("Quisiera saber si tienen sucursal en Monterrey, estamos en Puebla", "Puebla"),
    ("Quisiera saber si tienen garantía, estamos en Monterrey", "Monterrey, Nuevo León"),
    ("Tenemos técnicos en Monterrey", "Monterrey, Nuevo León"),
])
def test_ubicacion_propia_junto_a_la_pregunta_sigue(text: str, location: str,
                                                    kb: KnowledgeBase) -> None:  # r7v-q2-ubic-01 (control)
    assert deterministic_extract(text, kb, None).get("location") == location


@pytest.mark.parametrize("text", ["Quisiera saber si tienen garantía", "Quisiera saber si trabajan con ZTE",
                                  "Quisiera saber si hay descuento por volumen", "Quisiera saber si tienen refacciones "
                                  "para ZTE", "Quisiera saber si atienden lotes de 500"])
def test_pregunta_indirecta_sin_lugar_no_es_del_laboratorio(text: str) -> None:  # r7v-q2-ubic-01 (control)
    assert not asks_about_lab(text)


# ================ r7v-int-envio-01 y r7v-readme-02: el destino de un envío por el que se pregunta no es la ubicación
SHIP_ASKS = ["Quisiera saber si pueden enviar a Monterrey", "Quisiera saber si pueden hacer envíos a Monterrey",
             "Quisiera saber si hacen el envío hasta Monterrey", "Quisiera saber cuánto cuesta el envío a Monterrey",
             "Quisiera saber si tienen paquetería a Monterrey", "Quisiera saber si pueden recoger en Monterrey",
             "Quisiera saber si me las pueden regresar a Monterrey", "Quisiera saber si nos las pueden mandar a "
             "Monterrey", "Me gustaría saber el costo del envío a Monterrey"]
BARE_SHIP_ASKS = ["si envían a Mérida", "si mandan a Guadalajara", "Pregunta: si envían a Mérida", "Si envían a Mérida",
                  "Una pregunta, si envían a Mérida", "Oiga, si envían a Mérida", "Y si envían a Mérida",
                  "Para saber si envían a Mérida"]


@KBS
@pytest.mark.parametrize("text", SHIP_ASKS)
def test_envio_preguntado_no_es_la_ubicacion(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-int-envio-01
    assert "location" not in deterministic_extract(text, kb, "location")
    assert "location" not in deterministic_extract(f"{LOT_NO_LOCATION}. {text}", kb, None)
    assert validate_llm_extraction({"location": "Monterrey"}, text, kb) == {}


@KB_NAMES
@pytest.mark.parametrize("text", SHIP_ASKS[:4])
def test_envio_preguntado_a_media_captura_no_registra(fresh: Any, kb_name: str,
                                                      text: str) -> None:  # r7v-int-envio-01
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_LOCATION, text)[-1]
    assert not r.folio and not c.db.list_leads() and "ciudad" in r.text


@KBS
@pytest.mark.parametrize("text", BARE_SHIP_ASKS)
def test_envio_preguntado_sin_verbo_introductorio(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-readme-02
    assert "location" not in deterministic_extract(text, kb, "location")
    assert "location" not in deterministic_extract(f"{LOT_NO_LOCATION}. {text}", kb, None)


@KB_NAMES
@pytest.mark.parametrize("text", BARE_SHIP_ASKS[:3])
def test_envio_sin_verbo_introductorio_a_media_captura(fresh: Any, kb_name: str, text: str) -> None:  # r7v-readme-02
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", text)[-1]
    assert not r.folio and not c.db.list_leads() and "ciudad" in r.text


@KB_NAMES
def test_envio_sin_verbo_introductorio_con_el_modelo_de_lenguaje(fresh: Any, kb_name: str) -> None:  # r7v-readme-02
    llm = scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                              brand_model="Huawei HG8245H", quantity=20, symptoms="no encienden"),
                   agent_turn("Sí, recibimos envíos de todo el país.", intent="pregunta_servicio",
                              location="Mérida, Yucatán"))
    c = fresh(llm=llm, kb=kb_name)
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", "si envían a Mérida")[-1]
    assert not r.folio and not c.db.list_leads()


@KBS
@pytest.mark.parametrize("text, location", [
    ("Mérida, Yucatán", "Mérida, Yucatán"), ("Estamos en Mérida", "Mérida, Yucatán"), ("Sí, en Mérida", "Mérida, Yucatán"),
    ("Si, en Mérida", "Mérida, Yucatán"), ("Sí, Mérida", "Mérida, Yucatán"),
    ("Estamos en Mérida, si envían a Monterrey mejor", "Mérida, Yucatán"),
    ("Quisiera saber si hacen envíos, estamos en Mérida", "Mérida, Yucatán"),
])
def test_ciudad_afirmada_sigue_contando(text: str, location: str, kb: KnowledgeBase) -> None:  # r7v-readme-02 (control)
    assert deterministic_extract(text, kb, "location").get("location") == location


# ========================= r7v-int-envio-02: la ciudad del envío preguntado cuenta si el cliente dice que está ahí
DEICTIC = [("Quisiera saber si mandan a Guadalajara, ahí estamos", "Guadalajara, Jalisco"),
           ("Quisiera saber si envían a Mérida porque somos de allá", "Mérida, Yucatán"),
           ("Quisiera saber si envían a Mérida, porque ahí estamos", "Mérida, Yucatán"),
           ("Quisiera saber si mandan a Guadalajara, allá tenemos los equipos", "Guadalajara, Jalisco"),
           ("Quisiera saber si tienen sucursal en Monterrey, ahí estamos", "Monterrey, Nuevo León")]


@KBS
@pytest.mark.parametrize("text, location", DEICTIC)
def test_ciudad_del_envio_con_deictico(text: str, location: str, kb: KnowledgeBase) -> None:  # _origen: r7v-int-envio-02
    assert deterministic_extract(text, kb, None).get("location") == location
    assert deterministic_extract(text, kb, "location").get("location") == location


@KB_NAMES
@pytest.mark.parametrize("text, location", DEICTIC[:2])
def test_ciudad_del_envio_con_deictico_registra(fresh: Any, kb_name: str, text: str,
                                                location: str) -> None:  # r7v-int-envio-02
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_LOCATION, text)[-1]
    assert r.folio and only_lead(c)["location"] == location


@KBS
@pytest.mark.parametrize("text", ["Quisiera saber si envían a Mérida, ahí estamos cerca",
                                  "Quisiera saber si hacen envíos a Monterrey", "Ahí estamos, quisiera saber si "
                                  "tienen garantía"])
def test_deictico_sin_afirmar_el_lugar(text: str, kb: KnowledgeBase) -> None:  # r7v-int-envio-02 (control)
    assert "location" not in deterministic_extract(text, kb, "location")


# ======================== r7v-q2-marca-01: 'también' o 'además' sobre otro dato no anulan la corrección del modelo
MODEL_FIXES = ["No es el F660, es el F670L, también ZTE", "No es el F660, es el F670L. Además estamos en Saltillo, Coahuila",
               "No es F660, es F670L, también ZTE. Saltillo, Coahuila", "No es el F660, es el F670L. Además son 30, no 20",
               "No es F660, es F670L, también me equivoqué en la cantidad",
               "Me equivoqué, no es F660 sino F670L, y tampoco son 20, son 30",
               "No son F660, son F670L, y también tengo 10 STB", "F660 no, son F670L, también ZTE",
               "No es F660 es F670L ademas son ZTE", "No es el F660, es el F670L, también son ZTE"]
MODEL_ADDITIONS = ["No es el F660 solamente, también el F670L", "No es el F660, también el F670L",
                   "F660 no, también F670L", "No es F660, bueno, también hay F670L",
                   "Las F660 no, pero las F670L tampoco encienden", "No son F660 nomás, hay F670L también",
                   "No es F660, F670L también", "No es el F660, además tengo F670L", "No es F660, tampoco F670L",
                   "No es F660, aparte el F670L"]


@KBS
@pytest.mark.parametrize("text", MODEL_FIXES)
def test_correccion_del_modelo_con_otro_dato(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-q2-marca-01
    assert corrects_brand_model(text, "ZTE F660", kb)


@KBS
@pytest.mark.parametrize("text", MODEL_ADDITIONS)
def test_modelo_agregado_sigue_sin_ser_correccion(text: str, kb: KnowledgeBase) -> None:  # r7v-q2-marca-01 (control)
    assert not corrects_brand_model(text, "ZTE F660", kb)


@KB_NAMES
def test_correccion_con_tambien_registra_el_modelo_nuevo(fresh: Any, kb_name: str) -> None:  # r7v-q2-marca-01
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 20 ONT ZTE F660 que no encienden", "No es el F660, es el F670L, también ZTE",
             "Saltillo, Coahuila")
    assert "No lo cambié" not in r[1].text
    assert r[-1].folio and only_lead(c)["brand_model"] == "ZTE F670L"


@KB_NAMES
@pytest.mark.parametrize("text", ["No es el F660, es el F670L. Además estamos en Saltillo, Coahuila",
                                  "No es F660, es F670L, también ZTE. Saltillo, Coahuila"])
def test_correccion_con_la_ciudad_registra_directo(fresh: Any, kb_name: str, text: str) -> None:  # r7v-q2-marca-01
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 20 ONT ZTE F660 que no encienden", text)[-1]
    lead = only_lead(c)
    assert r.folio and lead["brand_model"] == "ZTE F670L" and lead["location"] == "Saltillo, Coahuila"


# ============================ r7v-q2-marca-02: la marca afirmada se conserva con 'no sé de qué modelo' o 'para fibra'
@KBS
@pytest.mark.parametrize("text, value", [
    ("Son Huawei no sé de qué modelo", f"Huawei, {UNKNOWN_MODEL}"), ("Huawei no sé qué modelo son", f"Huawei, {UNKNOWN_MODEL}"),
    ("Huawei para fibra, no sé el modelo", f"Huawei, {UNKNOWN_MODEL}"),
    ("Son Huawei tipo router, varios modelos", f"Huawei, {MIXED_MODELS}"),
    ("Son ZTE no sé cuál modelo", f"ZTE, {UNKNOWN_MODEL}"), ("ZTE tipo módem, varios modelos", f"ZTE, {MIXED_MODELS}"),
])
def test_marca_afirmada_con_el_marcador(text: str, value: str, kb: KnowledgeBase) -> None:  # _origen: r7v-q2-marca-02
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == value


@pytest.mark.parametrize("text, value", [("No sé el modelo, también son Huawei", f"Huawei, {UNKNOWN_MODEL}"),
                                         ("Varios modelos, también Huawei", f"Huawei, {MIXED_MODELS}"),
                                         ("Varios modelos, también son Huawei", f"Huawei, {MIXED_MODELS}")])
def test_marca_recordada_confirmada_con_tambien(text: str, value: str) -> None:  # r7v-q2-marca-02
    placeholder = deterministic_extract(text, KB, "brand_model")["brand_model"]
    assert with_brand(placeholder, "Huawei", KB, text) == value


@KBS
@pytest.mark.parametrize("text", ["Varios modelos, para OLT Huawei", "Varios modelos, compatibles con Huawei",
                                  "Varios modelos, tipo Huawei", "Son varios modelos, también hay ZTE",
                                  "Varios modelos, ni idea si son Huawei", "Varios modelos, también son Huawei"])
def test_marca_acotada_sigue_sin_acompanar(text: str, kb: KnowledgeBase) -> None:  # r7v-q2-marca-02 (control)
    """Sin una marca recordada, 'también son Huawei' sigue siendo de una parte del lote."""
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == MIXED_MODELS


@pytest.mark.parametrize("text", ["Varios modelos, también hay ZTE", "Varios modelos, también son ZTE",
                                  "Varios modelos, también hay Huawei y ZTE"])
def test_otra_marca_con_tambien_sigue_sin_la_recordada(text: str) -> None:  # r7v-q2-marca-02 (control)
    placeholder = deterministic_extract(text, KB, "brand_model")["brand_model"]
    assert with_brand(placeholder, "Huawei", KB, text) == MIXED_MODELS


@KB_NAMES
@pytest.mark.parametrize("first, answer, value", [
    (LOT_NO_MODEL, "Son Huawei no sé de qué modelo", f"Huawei, {UNKNOWN_MODEL}"),
    (LOT_NO_MODEL, "Huawei para fibra, no sé el modelo", f"Huawei, {UNKNOWN_MODEL}"),
    (LOT_NO_MODEL, "Son Huawei tipo router, varios modelos", f"Huawei, {MIXED_MODELS}"),
    ("Quiero cotizar 40 ONT Huawei que no encienden, estamos en Puebla, Puebla", "No sé el modelo, también son Huawei",
     f"Huawei, {UNKNOWN_MODEL}"),
    ("Quiero cotizar 40 ONT Huawei que no encienden, estamos en Puebla, Puebla", "Varios modelos, también Huawei",
     f"Huawei, {MIXED_MODELS}"),
])
def test_marca_con_el_marcador_llega_a_ventas(fresh: Any, kb_name: str, first: str, answer: str,
                                              value: str) -> None:  # r7v-q2-marca-02
    c = fresh(kb=kb_name)
    r = talk(c, first, answer)[-1]
    assert r.folio and only_lead(c)["brand_model"] == value


# ====================== r7v-q2-camp-01: un código con espacio repetido ya no cuesta el cuadrado del largo del texto
LIMIT_S = 0.5
REPEATED_CODES = [("OLT 01;" * 600)[:4096], ("ONT 05, " * 600)[:4096], ("ont 05 ok " * 600)[:4096],
                  ("Hola, ONT 05. " * 400)[:4096], ("ONT 05 quiero cotizar " * 300)[:4096]]


def _best_of_3(fn: Any) -> float:
    best = float("inf")
    for _ in range(3):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


@pytest.mark.parametrize("text", REPEATED_CODES, ids=["olt01", "ont05coma", "ont05ok", "hola", "quiero"])
def test_codigo_con_espacio_repetido_es_rapido(text: str, make_container: Any) -> None:  # _origen: r7v-q2-camp-01
    assert _best_of_3(lambda: detect_campaign(text, KB)) < LIMIT_S
    assert _best_of_3(lambda: deterministic_extract(text, KB, None)) < LIMIT_S
    c = make_container()
    best = float("inf")
    for who in ("5215550000811", "5215550000812", "5215550000813"):  # un turno completo, a media captura
        c.agent.handle_message(who, "Quiero cotizar 30 ONT Huawei HG8245H, estamos en Puebla, Puebla")
        t0 = time.perf_counter()
        c.agent.handle_message(who, text)
        best = min(best, time.perf_counter() - t0)
    assert best < LIMIT_S


@pytest.mark.parametrize("text, code", [(REPEATED_CODES[0], None), (REPEATED_CODES[1], None), (REPEATED_CODES[2], None),
                                        (REPEATED_CODES[3], "ONT-05"), (REPEATED_CODES[4], "ONT-05")])
def test_veredicto_con_codigos_repetidos(text: str, code: str | None) -> None:  # r7v-q2-camp-01 y r7v-q2-camp-03
    """Con dos códigos con espacio, ninguno es 'el mensaje es solo el código'; uno con saludo o con la intención en su
    propia oración sí cuenta."""
    assert detect_campaign(text, KB)[0] == code


# ======================== r7v-q2-camp-02: 'video', 'clave' o 'comercial' sin anuncio no vuelven código a la numeración
NOT_AD_CUES = ["Se congela el video en la STB 03 del cliente", "No hay video en la STB 03 ni en las demás",
               "Olvidé la clave de la OLT 01", "Soy del área comercial, la OLT 01 de nuestro nodo no enciende",
               "No sale video en la STB 03", "Se traba el video, por ejemplo la STB 03", "El video en la STB 03 se congela",
               "Pierde el video la STB 03", "Gerente comercial, la OLT 01 no enciende"]
AD_CUES = [("Hola, vengo del video ont 05", "ONT-05"), ("Vi el video de la OLT 01", "OLT-01"),
           ("Hola, vi su video, ONT 05.", "ONT-05"), ("La clave es OLT 04", "OLT-04"), ("Clave: OLT 04", "OLT-04"),
           ("Vi el comercial de la ONT 05", "ONT-05"), ("El código es OLT 04", "OLT-04"),
           ("Hola, vi su anuncio ONT 05, quiero cotizar 30 ONT", "ONT-05")]


@KBS
@pytest.mark.parametrize("text", NOT_AD_CUES)
def test_senal_ambigua_no_es_anuncio(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-q2-camp-02
    assert detect_campaign(text, kb) == (None, False)


@KBS
@pytest.mark.parametrize("text, code", AD_CUES)
def test_senal_de_anuncio_sigue_contando(text: str, code: str, kb: KnowledgeBase) -> None:  # r7v-q2-camp-02 (control)
    assert detect_campaign(text, kb) == (code, True)


@KBS
def test_falla_con_video_queda_completa(kb: KnowledgeBase) -> None:  # r7v-q2-camp-02
    out = deterministic_extract("Se congela el video en la STB 03 del cliente, tenemos 20 STB ZTE B860H así, estamos "
                                "en Puebla, Puebla, quiero cotizar", kb, None)
    assert out["symptoms"] == "Se congela el video en la STB 03 del cliente"


@KB_NAMES
def test_falla_con_video_registra_sin_campana(fresh: Any, kb_name: str) -> None:  # r7v-q2-camp-02
    c = fresh(kb=kb_name)
    r = talk(c, "Se congela el video en la STB 03 del cliente, tenemos 20 STB ZTE B860H así, estamos en Puebla, Puebla, "
                "quiero cotizar")[-1]
    lead = only_lead(c)
    assert r.folio and lead["campaign_code"] is None
    assert lead["symptoms"] == "Se congela el video en la STB 03 del cliente"
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 20 STB ZTE B860H, estamos en Puebla, Puebla", "No hay video en la STB 03 ni en las demás")[-1]
    lead = only_lead(c)
    assert r.folio and lead["campaign_code"] is None and "STB 03" in lead["symptoms"]


# ======================== r7v-q2-camp-03: el código con espacio tras una frase de interés o en su propia oración
INTEREST_CODES = ["Hola, me interesa ONT 05. " + LOT_FULL, "Hola, ONT 05. " + LOT_FULL, "ONT 05 " + LOT_FULL,
                  "Info ONT 05. " + LOT_FULL, "Hola, vengo por ONT 05. " + LOT_FULL, "Información ONT 05. " + LOT_FULL,
                  "Hola, me interesa ONT 05", "Me interesa la ONT 05", "Quiero información de ONT 05",
                  "Hola, vengo de Facebook, ONT 05", "ONT 05, me interesa", "Buenas tardes. ONT 05. " + LOT_FULL]


@KBS
@pytest.mark.parametrize("text", INTEREST_CODES)
def test_codigo_tras_interes_cuenta(text: str, kb: KnowledgeBase) -> None:  # _origen: r7v-q2-camp-03
    assert detect_campaign(text, kb) == ("ONT-05", True)


@KB_NAMES
@pytest.mark.parametrize("msgs", [(INTEREST_CODES[0],), (INTEREST_CODES[1],), (INTEREST_CODES[2],),
                                  ("Hola, me interesa ONT 05", LOT_FULL)])
def test_codigo_tras_interes_llega_al_lead(fresh: Any, kb_name: str, msgs: tuple[str, ...]) -> None:  # r7v-q2-camp-03
    c = fresh(kb=kb_name)
    r = talk(c, *msgs)[-1]
    lead = only_lead(c)
    assert r.folio and lead["campaign_code"] == "ONT-05" and lead["quantity"] == 30


@KBS
@pytest.mark.parametrize("text", ["OLT 01. No enciende desde ayer", "La OLT 01. No enciende", "Tengo ONT 05 que no encienden",
                                  "Les mando la ONT 05 del cliente", "STB 03 no prende", "la ONT 05:30 se reinicia",
                                  "Tengo la ONT 05 del video", "Hola, la OLT 01 de nuestro nodo no enciende"])
def test_numeracion_del_isp_sigue_sin_ser_codigo(text: str, kb: KnowledgeBase) -> None:  # r7v-q2-camp-03 (control)
    assert detect_campaign(text, kb) == (None, False)


# ======================= r7v-q2-ubic-03: la firma con un nombre fuera de la lista no se guarda como parte del lugar
SIGNATURES = [("Gracias, Gustavo Pérez, Jalisco", "Jalisco"), ("Gracias de antemano, Gustavo Pérez, Jalisco", "Jalisco"),
              ("Quedo atento, Leonardo Díaz, Nuevo León", "Nuevo León"), ("Gracias, Karina Ruiz, Puebla", "Puebla"),
              ("Gracias, Ángel Martínez, Jalisco", "Jalisco"), ("Gracias, Brenda López, Jalisco", "Jalisco"),
              ("Gracias, Pepe Martínez, Jalisco", "Jalisco"), ("Gracias, Lupita Hernández, Puebla", "Puebla"),
              ("Gracias. Gustavo Pérez, Jalisco", "Jalisco")]


@KBS
@pytest.mark.parametrize("text, location", SIGNATURES)
def test_firma_fuera_de_la_lista_no_es_lugar(text: str, location: str, kb: KnowledgeBase) -> None:  # r7v-q2-ubic-03
    assert find_location(text) == location
    assert deterministic_extract(text, kb, "location").get("location") == location


@KB_NAMES
@pytest.mark.parametrize("text, location", SIGNATURES[:4])
def test_firma_fuera_de_la_lista_registra_el_estado(fresh: Any, kb_name: str, text: str,
                                                    location: str) -> None:  # _origen: r7v-q2-ubic-03
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 40 ONT Huawei HG8245H que no encienden", text)[-1]
    assert r.folio and only_lead(c)["location"] == location


@pytest.mark.parametrize("text, location", [
    ("Gracias, Lázaro Cárdenas, Michoacán", "Lázaro Cárdenas, Michoacán"), ("Gracias, Río Bravo, Tamaulipas",
                                                                            "Río Bravo, Tamaulipas"),
    ("Gracias, Tierra Blanca, Veracruz", "Tierra Blanca, Veracruz"), ("Gracias, Agua Prieta, Sonora", "Agua Prieta, Sonora"),
    ("Gracias, Gómez Palacio, Durango", "Gómez Palacio, Durango"), ("Gracias, Gómez Farías, Jalisco", "Gómez Farías, Jalisco"),
    ("Gracias, Nicolás Romero, Estado de México", "Nicolás Romero, Estado de México"),
    ("Gracias, Emiliano Zapata, Morelos", "Emiliano Zapata, Morelos"),
    ("Gracias, Benito Juárez, Quintana Roo", "Benito Juárez, Quintana Roo"), ("Tlaquepaque, Jalisco", "Tlaquepaque, Jalisco"),
])
def test_municipio_tras_un_cierre_sigue_siendo_lugar(text: str, location: str) -> None:  # r7v-q2-ubic-03 (control)
    assert find_location(text) == location


# ========================= r7v-q2-sint-02: lo que dice quien escribe tras 'pero … sin …' o 'ando igual' no es la falla
SPEAKER_TAILS = [("No encienden pero estoy sin técnico esta semana", "No encienden"),
                 ("No encienden pero ando sin el técnico, él tiene los detalles", "No encienden"),
                 ("No encienden pero estoy sin la info completa", "No encienden"),
                 ("No encienden pero estoy sin acceso a ellas ahorita", "No encienden"),
                 ("No encienden y ando igual de ocupado", "No encienden"),
                 ("No encienden pero ahorita estoy sin el técnico", "No encienden")]
FAILURE_TAILS = ["Encienden pero ando sin servicio", "Las reinicio pero sigo igual", "Prenden pero no sale video",
                 "Encienden pero sigo sin poder entrar", "Encienden pero estoy sin acceso a la configuración",
                 "Las reinicio pero sigo igual de mal", "Encienden pero ando sin internet",
                 "Prenden pero seguimos sin señal", "Las reinicio y voy perdiendo la configuración",
                 "Encienden pero estamos sin conexión", "Las reseteo pero seguimos con el mismo problema"]


@KBS
@pytest.mark.parametrize("text, symptom", SPEAKER_TAILS)
def test_frase_de_quien_escribe_no_entra_en_la_falla(text: str, symptom: str,
                                                     kb: KnowledgeBase) -> None:  # _origen: r7v-q2-sint-02
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == symptom


@KBS
@pytest.mark.parametrize("text", FAILURE_TAILS)
def test_cola_con_la_falla_se_conserva(text: str, kb: KnowledgeBase) -> None:  # r7v-q2-sint-02 (control)
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == text


@KB_NAMES
def test_frase_de_quien_escribe_no_llega_al_lead(fresh: Any, kb_name: str) -> None:  # r7v-q2-sint-02
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla, Puebla",
             "No encienden pero estoy sin técnico esta semana")[-1]
    assert r.folio and only_lead(c)["symptoms"] == "No encienden"
