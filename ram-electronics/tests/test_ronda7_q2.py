"""Séptima ronda, grupo Q2: ubicación, síntomas, marca y modelo, y código de campaña. Acota reglas de la ronda 6 que
se pasaban de largo: la numeración de equipos del ISP tomada como código de campaña ('la OLT 01 de nuestro nodo'), la
cola con la falla recortada del síntoma ('Encienden pero ando sin servicio'), la marca anexada a 'varios modelos'
cuando el cliente la niega o la dice de una parte del lote, la adición de un modelo leída como corrección ('No es el
F660 solamente, también el F670L'), la ciudad afirmada junto a una pregunta indirecta ('Quisiera saber si tienen
garantía. Tengo 40 ONT … en Puebla, Puebla'), el síntoma condicional ('Si las conecto no responden al ping'), el cierre
antes de un municipio de dos palabras ('Gracias. Río Bravo, Tamaulipas') y el modelo de STB 'X96'. Además, dos
promesas del README: la respuesta a la marca y el modelo no guarda el código de campaña ni la jerga ('Huawei BRICK'),
y una capital mal escrita seguida de su estado se corrige ('Pueblaa Puebla'). Cada prueba cita el hallazgo
(`_origen`) que cubre y trae controles: lo legítimo parecido sigue funcionando con la KB de fábrica y con la llena."""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from app.knowledge import KnowledgeBase
from app.leads import (MIXED_MODELS, UNKNOWN_MODEL, corrects_brand_model, detect_campaign, deterministic_extract,
                       is_question, validate_llm_extraction, with_brand)
from app.llm import FakeLLM
from app.textnorm import extract_model_tokens, find_location, find_quantity
from tests.conftest import KB_PATH, agent_turn, filled_kb_data

WHO = "5215550000701"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
KBS = pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fab", "llena"])
KB_NAMES = pytest.mark.parametrize("kb_name", ["fab", "llena"])
LOT_NO_SYMPTOM = "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla, Puebla"
LOT_NO_LOCATION = "Quiero cotizar 30 ONTs Huawei HG8245H que no encienden"
LOT_NO_MODEL = "Quiero cotizar 40 ONT que no encienden, estamos en Puebla"


# ----------------------------------------------------------------------------------------------- utilidades
def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def conv(c: Any) -> Any:
    return c.db.get_conversation(WHO, "whatsapp")


def only_lead(c: Any) -> dict[str, Any]:
    leads = c.db.list_leads()
    assert len(leads) == 1
    return dict(leads[0])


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


# ========================== r6v-Q2-01: la numeración de equipos del ISP no es un código de campaña ni borra el tipo
ISP_NUMBERING = [
    ("Hola, la OLT 01 de nuestro nodo tiene 3 tarjetas Huawei GPBD que no encienden", "OLT"),
    ("Tenemos la OLT 04 caída desde ayer", "OLT"), ("Se nos cayó la OLT 01", "OLT"),
    ("Revisé la OLT 04 y la tarjeta GPON no levanta", "OLT"), ("Instalamos la OLT 01 en 2019", "OLT"),
    ("OLT 01/2020", "OLT"), ("ONT 05 días sin servicio", "ONT"), ("ONT 05 horas sin servicio", "ONT"),
    ("ONT 02 meses de garantía", "ONT"), ("la ONT 05:30 se reinicia", "ONT"), ("Tengo ONT 05 que no encienden", "ONT"),
    ("Les mando la ONT 05 del cliente", "ONT"), ("La STB 03 del cliente no da imagen", "STB"),
    ("STB 03 no prende", "STB"),
]


@KBS
@pytest.mark.parametrize("text, equipment", ISP_NUMBERING)
def test_numeracion_del_isp_no_es_codigo_de_campana(text: str, equipment: str,
                                                    kb: KnowledgeBase) -> None:  # _origen: r6v-Q2-01
    assert detect_campaign(text, kb) == (None, False)
    assert deterministic_extract(text, kb, None).get("equipment_type") == equipment


@KBS
@pytest.mark.parametrize("text, code", [
    ("Hola, vengo del video ont 05", "ONT-05"), ("vengo del video olt 04", "OLT-04"), ("Vi el video de la OLT 01", "OLT-01"),
    ("Hola, vi su anuncio ONT 05, quiero cotizar 30 ONT", "ONT-05"), ("El código es OLT 04", "OLT-04"),
    ("ONT 05.", "ONT-05"), ("Son ONT 05, ok", "ONT-05"), ("Hola buenas tardes, ONT 05", "ONT-05"),
    ("STB 03 por favor", "STB-03"), ("Huawei ont 05", "ONT-05"), ("la OLT-01 de nuestro nodo", "OLT-01"),
    ("vengo del video OLT04", "OLT-04"),
])
def test_codigo_con_senal_de_anuncio_o_solo_sigue_contando(text: str, code: str,
                                                          kb: KnowledgeBase) -> None:  # r6v-Q2-01 (control)
    assert detect_campaign(text, kb) == (code, True)


@pytest.mark.parametrize("text", ["Tengo 30 ONT 05 piezas", "ONT 50 piezas", "ONT 06", "ONT 005", "olt 04 tarjetas"])
def test_numero_que_no_es_codigo_sigue_sin_contar(text: str) -> None:  # r6v-Q2-01 (control)
    assert detect_campaign(text, KB) == (None, False)


@pytest.mark.parametrize("text, symptom", [("STB 03 no prende", "no prende"), ("ONT 05 no prenden", "no prenden"),
                                           ("La STB 03 del cliente no da imagen", "no da imagen")])
def test_numeracion_del_isp_no_entra_en_el_sintoma(text: str, symptom: str) -> None:  # r6v-Q2-01
    assert deterministic_extract(text, KB, None).get("symptoms") == symptom


@KB_NAMES
def test_olt_numerada_del_nodo_registra_el_lead_sin_campana(fresh: Any, kb_name: str) -> None:  # r6v-Q2-01
    c = fresh(kb=kb_name)
    r = talk(c, "Hola, la OLT 01 de nuestro nodo tiene 3 tarjetas Huawei GPBD que no encienden, estamos en Puebla, "
                "Puebla")[-1]
    lead = only_lead(c)
    assert r.folio and lead["equipment_type"] == "OLT" and lead["campaign_code"] is None
    assert lead["brand_model"] == "Huawei GPBD" and lead["quantity"] == 3


def test_olt_numerada_a_media_captura_no_atribuye_campana(fresh: Any) -> None:  # r6v-Q2-01
    c = fresh()
    talk(c, "Quiero cotizar la reparación de unas tarjetas", "La OLT 01 tiene tarjetas dañadas", "Huawei GPBD",
         "Son 3", "No encienden")
    r = talk(c, "Puebla, Puebla")[0]
    lead = only_lead(c)
    assert r.folio and lead["equipment_type"] == "OLT" and lead["campaign_code"] is None


def test_codigo_del_anuncio_se_atribuye_aunque_despues_hable_de_su_olt(fresh: Any) -> None:  # r6v-Q2-01 (control)
    c = fresh()
    r = talk(c, "Hola, vengo del video ont 05",
             "Quiero cotizar 30 ONT Huawei HG8245H que no encienden, estamos en Puebla, Puebla")[-1]
    assert r.folio and only_lead(c)["campaign_code"] == "ONT-05"


# ============================ r6v-Q2-02: la cola que describe la falla no se recorta como si fuera una evasiva
FAILURE_TAILS = ["Encienden pero ando sin servicio", "Encienden, ando sin servicio",
                 "Prenden pero sigo sin poder entrar a la configuración", "Se conectan pero sigo sin navegar",
                 "Las reinicio pero sigo igual", "Prenden pero no sale video", "Prenden pero no se ven las fotos",
                 "Se reinician y voy perdiendo la configuración", "No dan señal y tengo que reiniciarlas cada rato",
                 "Se trababan y tengo que desconectarlas", "Se reinician solas y estoy perdiendo clientes"]


@KBS
@pytest.mark.parametrize("text", FAILURE_TAILS)
def test_cola_con_la_falla_se_conserva(text: str, kb: KnowledgeBase) -> None:  # _origen: r6v-Q2-02
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == text


@KBS
@pytest.mark.parametrize("text, symptom", [
    ("No prenden y ahorita te mando fotos", "No prenden"), ("La luz PON parpadea y el técnico te explica mejor",
                                                           "La luz PON parpadea"),
    ("No prenden y estoy en junta", "No prenden"), ("Se apagan y lo tengo que checar", "Se apagan"),
    ("Se reinician y luego te paso fotos", "Se reinician"),
])
def test_cola_evasiva_se_sigue_recortando(text: str, symptom: str, kb: KnowledgeBase) -> None:  # r6v-Q2-02 (control)
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == symptom


@pytest.mark.parametrize("text", ["Ya te envié fotos, revisa", "Ya te mandé las fotos", "Revisa las fotos"])
def test_mandar_a_revisar_las_fotos_no_es_la_falla(text: str) -> None:  # r6v-Q2-02
    assert "symptoms" not in deterministic_extract(text, KB, "symptoms")


@KB_NAMES
@pytest.mark.parametrize("text", ["Encienden pero ando sin servicio", "Las reinicio pero sigo igual"])
def test_cola_con_la_falla_llega_completa_al_lead(fresh: Any, kb_name: str, text: str) -> None:  # r6v-Q2-02
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_SYMPTOM, text)[-1]
    assert r.folio and only_lead(c)["symptoms"] == text


def test_stb_sin_video_llega_completo_al_lead(fresh: Any) -> None:  # r6v-Q2-02
    c = fresh()
    r = talk(c, "Quiero cotizar 200 STB ZTE B860H, estamos en Puebla, Puebla", "Prenden pero no sale video")[-1]
    assert r.folio and only_lead(c)["symptoms"] == "Prenden pero no sale video"


def test_fotos_revisa_no_registra_el_lead(fresh: Any) -> None:  # r6v-Q2-02
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM, "Ya te envié fotos, revisa")[-1]
    assert not r.folio and not c.db.list_leads() and "symptoms" not in conv(c).slots


# ====================== r6v-Q2-03: la marca solo acompaña a 'varios modelos' si el cliente la afirma de todo el lote
PARTIAL_BRANDS = ["Varios modelos, ninguno es Huawei", "Varios modelos, no todos son Huawei",
                  "Son varios modelos, algunos ZTE", "Son varios modelos, también hay ZTE",
                  "Varios modelos, la mayoría Huawei", "Varios modelos, ni idea si son Huawei",
                  "Varios modelos, compatibles con Huawei", "Varios modelos, para OLT Huawei",
                  "Varios modelos, algunos Huawei", "Son mixtos, la mayoría ZTE"]


@KBS
@pytest.mark.parametrize("text", PARTIAL_BRANDS)
def test_marca_parcial_o_negada_no_acompana_al_marcador(text: str, kb: KnowledgeBase) -> None:  # r6v-Q2-03
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == MIXED_MODELS


@KBS
@pytest.mark.parametrize("text", ["No sé el modelo, unas son ZTE", "No sé el modelo, no son Huawei"])
def test_marca_parcial_tampoco_con_no_se_el_modelo(text: str, kb: KnowledgeBase) -> None:  # r6v-Q2-03
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == UNKNOWN_MODEL


@pytest.mark.parametrize("text", ["Varios modelos, también hay ZTE", "Varios modelos, no son Huawei",
                                  "Varios modelos, no todos son Huawei", "Son varios modelos, algunos Huawei"])
def test_marca_recordada_no_se_antepone_si_el_mensaje_la_acota(text: str) -> None:  # r6v-Q2-03
    assert with_brand(MIXED_MODELS, "Huawei", KB, text) == MIXED_MODELS


@KBS
@pytest.mark.parametrize("text, value", [
    ("Huawei, varios modelos", f"Huawei, {MIXED_MODELS}"), ("Son de varios modelos, todos Huawei", f"Huawei, {MIXED_MODELS}"),
    ("Huawei varios modelos", f"Huawei, {MIXED_MODELS}"), ("Huawei, no sé el modelo", f"Huawei, {UNKNOWN_MODEL}"),
    ("Huawei no sé el modelo", f"Huawei, {UNKNOWN_MODEL}"), ("Son Huawei y no sé el modelo", f"Huawei, {UNKNOWN_MODEL}"),
    ("Huawei no tienen etiqueta", f"Huawei, {UNKNOWN_MODEL}"),
    ("No son Huawei, son ZTE de varios modelos", f"ZTE, {MIXED_MODELS}"),
])
def test_marca_afirmada_de_todo_el_lote_se_conserva(text: str, value: str,
                                                    kb: KnowledgeBase) -> None:  # r6v-Q2-03 (control)
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == value


def test_marca_recordada_sigue_con_el_marcador_sin_acotar() -> None:  # r6v-Q2-03 (control)
    assert with_brand(MIXED_MODELS, "Huawei", KB, "Varios modelos") == f"Huawei, {MIXED_MODELS}"
    assert with_brand(UNKNOWN_MODEL, "Huawei", KB, "No sé el modelo") == f"Huawei, {UNKNOWN_MODEL}"


@KB_NAMES
@pytest.mark.parametrize("first, answer", [
    (LOT_NO_MODEL, "Varios modelos, no todos son Huawei"), (LOT_NO_MODEL, "Varios modelos, ninguno es Huawei"),
    (LOT_NO_MODEL, "Son varios modelos, algunos ZTE"),
    ("Quiero cotizar 40 ONT Huawei que no encienden, estamos en Puebla", "Varios modelos, también hay ZTE"),
])
def test_marca_parcial_no_llega_a_ventas(fresh: Any, kb_name: str, first: str, answer: str) -> None:  # r6v-Q2-03
    c = fresh(kb=kb_name)
    r = talk(c, first, answer)[-1]
    assert r.folio and only_lead(c)["brand_model"] == MIXED_MODELS


# ======================== r6v-Q2-04: 'No es el F660 solamente, también el F670L' agrega un modelo, no lo corrige
ADDITIONS = ["No es el F660 solamente, también el F670L", "No es el F660 solamente, también F670L",
             "No es el F660 solo, también el F670L", "No es el F660 nada más, también el F670L",
             "No son F660 nada más, hay F670L", "No es el F660, también el F670L", "No es el F660 únicamente, hay F670L",
             "F660 no, también F670L", "No son F660 nomás, hay F670L también", "No son F660 solamente, tenemos F670L",
             "No es F660, bueno, también hay F670L", "Las F660 no, pero las F670L tampoco encienden"]


@KBS
@pytest.mark.parametrize("text", ADDITIONS)
def test_adicion_de_modelo_no_es_correccion(text: str, kb: KnowledgeBase) -> None:  # _origen: r6v-Q2-04
    assert not corrects_brand_model(text, "ZTE F660", kb)


@KBS
@pytest.mark.parametrize("text", ["No es el F660, es el F670L", "El modelo es F670L, no F660", "No F660, F670L",
                                  "F660 no, son F670L", "Son ZTE F670L, no F660", "No es F660 sino F670L"])
def test_correccion_del_modelo_sigue_siendo_correccion(text: str, kb: KnowledgeBase) -> None:  # r6v-Q2-04 (control)
    assert corrects_brand_model(text, "ZTE F660", kb)


@KB_NAMES
@pytest.mark.parametrize("text", ["No es el F660 solamente, también F670L", "No es el F660 solo, también el F670L"])
def test_adicion_de_modelo_pide_confirmacion_y_no_pierde_el_f660(fresh: Any, kb_name: str,
                                                                text: str) -> None:  # r6v-Q2-04
    c = fresh(kb=kb_name)
    r = talk(c, "quiero cotizar 30 ONT ZTE F660 que no encienden", text)[-1]
    assert "Veo un dato distinto" in r.text and conv(c).slots["brand_model"] == "ZTE F660"


# ============ r6v-Q2-05: la ciudad que el cliente afirma en otra oración sobrevive a una pregunta por el laboratorio
WITH_OWN_LOCATION = [
    ("Hola, quisiera saber si tienen garantía. Tengo 40 ONT Huawei HG8245H que no encienden en Puebla, Puebla",
     "Puebla, Puebla"),
    ("Quiero saber si tienen garantía, tengo 40 ONT Huawei HG8245H que no encienden aquí en Monterrey",
     "Monterrey, Nuevo León"),
    ("Quisiera saber si tienen garantía, las ONT están en Querétaro", "Querétaro"),
    ("Quisiera saber si tienen garantía, tengo las ONT en Querétaro", "Querétaro"),
    ("Me gustaría saber si trabajan ZTE, tenemos 30 en Toluca", "Toluca, Estado de México"),
    ("Quisiera saber si tienen sucursal en Monterrey, estamos en Puebla", "Puebla"),
    ("Quisiera saber si están en Puebla. Estamos en Toluca", "Toluca, Estado de México"),
    ("Quisiera saber si tienen garantía. Desde Mérida", "Mérida, Yucatán"),
    ("Desde Monterrey, quisiera saber si tienen garantía", "Monterrey, Nuevo León"),
    ("Hola, aquí en Mérida, quisiera saber si tienen garantía", "Mérida, Yucatán"),
    ("Desde CDMX, quisiera saber si cubren Monterrey", "Ciudad de México"),
]


@KBS
@pytest.mark.parametrize("text, location", WITH_OWN_LOCATION)
def test_ubicacion_afirmada_junto_a_pregunta_indirecta(text: str, location: str,
                                                       kb: KnowledgeBase) -> None:  # _origen: r6v-Q2-05
    assert deterministic_extract(text, kb, None).get("location") == location
    assert deterministic_extract(text, kb, "location").get("location") == location


def test_la_falla_no_absorbe_la_ciudad() -> None:  # r6v-Q2-05
    out = deterministic_extract(WITH_OWN_LOCATION[0][0], KB, None)
    assert out["symptoms"] == "no encienden" and out["location"] == "Puebla, Puebla"


@KBS
@pytest.mark.parametrize("text, place", [("Quisiera saber si tienen garantía, las ONT están en Querétaro", "Querétaro"),
                                         ("Quisiera saber si tienen garantía, tengo las ONT en Querétaro", "Querétaro")])
def test_modelo_de_lenguaje_respaldado_por_la_otra_clausula(text: str, place: str,
                                                            kb: KnowledgeBase) -> None:  # r6v-Q2-05
    assert validate_llm_extraction({"location": place}, text, kb) == {"location": place}


@KBS
@pytest.mark.parametrize("text, place", [
    ("Quisiera saber si están en Puebla", "Puebla"), ("Quisiera saber si están en Puebla, tengo que llevarles 30 ONT",
                                                     "Puebla"),
    ("Me gustaría saber si cubren Monterrey, Nuevo León", "Monterrey"),
    ("Quería saber si tienen sucursal en Monterrey", "Monterrey"),
    ("Desde hace un mes, quisiera saber si están en Puebla", "Puebla"),
])
def test_lugar_por_el_que_se_pregunta_sigue_sin_ser_del_cliente(text: str, place: str,
                                                                kb: KnowledgeBase) -> None:  # r6v-Q2-05 (control)
    assert "location" not in deterministic_extract(text, kb, "location")
    assert validate_llm_extraction({"location": place}, text, kb) == {}


@KBS
def test_estan_en_tras_una_pregunta_que_no_es_del_laboratorio(kb: KnowledgeBase) -> None:  # r6v-Q2-05 + r7-I
    """Ronda 7 (integrador): con la rama indirecta de asks_about_lab acotada por el grupo I, "tienen garantía" ya no
    es una pregunta por el laboratorio, así que "están en Querétaro" se lee como la ubicación del cliente (Q2 lo
    había dejado como limitación). El modelo no la respalda: la oración entera sigue siendo una pregunta indirecta."""
    text = "Quisiera saber si tienen garantía, están en Querétaro"
    assert deterministic_extract(text, kb, "location").get("location") == "Querétaro"
    assert validate_llm_extraction({"location": "Querétaro"}, text, kb) == {}


@KB_NAMES
def test_pregunta_por_la_garantia_con_todos_los_datos_registra_el_lead(fresh: Any, kb_name: str) -> None:  # Q2-05
    c = fresh(kb=kb_name)
    r = talk(c, WITH_OWN_LOCATION[0][0])[-1]
    lead = only_lead(c)
    assert r.folio and lead["location"] == "Puebla, Puebla" and lead["symptoms"] == "no encienden"


def test_pregunta_por_la_garantia_a_media_captura_guarda_la_ciudad(fresh: Any) -> None:  # r6v-Q2-05
    c = fresh()
    r = talk(c, LOT_NO_LOCATION, "Quisiera saber si tienen garantía, las ONT están en Querétaro")[-1]
    assert r.folio and only_lead(c)["location"] == "Querétaro"


def test_pregunta_por_la_garantia_con_el_modelo_de_lenguaje(fresh: Any) -> None:  # r6v-Q2-05
    state = {"turn": agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                                brand_model="Huawei HG8245H", quantity=30, symptoms="no encienden")}
    c = fresh(llm=FakeLLM(lambda system, user, schema: state["turn"]))
    talk(c, LOT_NO_LOCATION)
    state["turn"] = agent_turn("Las reparaciones tienen garantía; los detalles te los confirma un asesor.",
                               intent="dar_datos", location="Querétaro")
    r = talk(c, "Quisiera saber si tienen garantía, tengo las ONT en Querétaro")[0]
    assert r.folio and only_lead(c)["location"] == "Querétaro"


# ========================== r6v-Q2-07: 'Si las conecto no responden al ping' describe la falla, no pregunta nada
CONDITIONAL_SYMPTOMS = ["Si las conecto no responden al ping", "Si las prendo no responden", "Si las enciendo no responden",
                        "Si se conectan no responden", "Si las reinicio no responden y se quedan en rojo"]


@KBS
@pytest.mark.parametrize("text", CONDITIONAL_SYMPTOMS)
def test_sintoma_condicional_no_es_pregunta(text: str, kb: KnowledgeBase) -> None:  # _origen: r6v-Q2-07
    assert not is_question(text)
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == text


@KBS
@pytest.mark.parametrize("text", ["si les das reset no responden", "Si las conectamos a la OLT no responden",
                                  "si les pongo la fibra no responden"])
def test_sintoma_condicional_largo_guarda_la_falla(text: str, kb: KnowledgeBase) -> None:  # r6v-Q2-07
    # Con 4 palabras o más (o el tipo) antes de la falla, se guarda desde la falla, como en cualquier otro síntoma.
    assert not is_question(text)
    assert deterministic_extract(text, kb, "symptoms").get("symptoms") == "no responden"


@pytest.mark.parametrize("text", ["si fallan de nuevo ustedes responden", "Si se vuelven a dañar se hacen responsables",
                                  "si no prenden ustedes responden", "Si fallan responden ustedes",
                                  "Si se descomponen otra vez responden por ellas", "Si fallan ustedes responden?",
                                  "Si fallan de nuevo, ¿responden?", "Si vuelven a fallar responden"])
def test_quien_responde_si_fallan_sigue_siendo_pregunta(text: str) -> None:  # r6v-Q2-07 (control)
    assert is_question(text)


@KB_NAMES
def test_sintoma_condicional_registra_el_lead(fresh: Any, kb_name: str) -> None:  # r6v-Q2-07
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_SYMPTOM, "Si las conecto no responden al ping")[-1]
    assert r.folio and only_lead(c)["symptoms"] == "Si las conecto no responden al ping"
    assert "No tengo ese dato confirmado" not in r.text


# ======================== r6v-Q2-08: un cierre antes de un municipio de dos palabras no lo convierte en firma
CLOSING_THEN_PLACE = [("Gracias, Tierra Blanca, Veracruz", "Tierra Blanca, Veracruz"),
                      ("Gracias. Río Bravo, Tamaulipas", "Río Bravo, Tamaulipas"),
                      ("Gracias, Río Bravo, Tamaulipas", "Río Bravo, Tamaulipas"),
                      ("Saludos. Tierra Blanca, Veracruz", "Tierra Blanca, Veracruz"),
                      ("Gracias! Valle Hermoso, Tamaulipas", "Valle Hermoso, Tamaulipas"),
                      ("Gracias, Lázaro Cárdenas, Michoacán", "Lázaro Cárdenas, Michoacán"),
                      ("Quedo atento. Tierra Blanca, Veracruz", "Tierra Blanca, Veracruz"),
                      ("Gracias de antemano. Tierra Blanca, Veracruz", "Tierra Blanca, Veracruz"),
                      ("Gracias, Agua Prieta, Sonora", "Agua Prieta, Sonora")]


@KBS
@pytest.mark.parametrize("text, location", CLOSING_THEN_PLACE)
def test_cierre_antes_de_municipio_de_dos_palabras(text: str, location: str,
                                                   kb: KnowledgeBase) -> None:  # _origen: r6v-Q2-08
    assert find_location(text) == location
    assert deterministic_extract(text, kb, "location").get("location") == location


@pytest.mark.parametrize("text, location", [("Saludos, Pedro Ruiz, Jalisco", "Jalisco"),
                                            ("Gracias, Juan Pérez, Jalisco", "Jalisco"),
                                            ("Gracias. Juan Pérez, Jalisco", "Jalisco"),
                                            ("Gracias, Ana Gómez, Puebla", "Puebla"),
                                            ("Quedo atento, Laura León, Guanajuato", "Guanajuato"),
                                            ("Gracias de antemano, Laura León", None), ("Saludos, Juan Hidalgo", None),
                                            ("Gracias, Juan Pérez", None)])
def test_firma_con_nombre_sigue_sin_ser_lugar(text: str, location: str | None) -> None:  # r6v-Q2-08 (control)
    assert find_location(text) == location


@KB_NAMES
@pytest.mark.parametrize("text, location", CLOSING_THEN_PLACE[1:2] + CLOSING_THEN_PLACE[5:6])
def test_cierre_antes_de_municipio_registra_el_lead(fresh: Any, kb_name: str, text: str,
                                                    location: str) -> None:  # r6v-Q2-08
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_LOCATION, text)[-1]
    assert r.folio and only_lead(c)["location"] == location


# ================================== r6v-Q2-09: 'X96' después de STB es el modelo, no un multiplicador
@pytest.mark.parametrize("text, qty", [("STB X96", None), ("Tengo 20 STB X96 que se reinician", 20),
                                       ("Son decodificadores X96 mini", None), ("STB X96 Mini 30 piezas", 30),
                                       ("stb x96 mini", None), ("20 STB X96", 20)])
def test_x96_tras_el_tipo_es_modelo(text: str, qty: int | None) -> None:  # _origen: r6v-Q2-09
    assert [t.upper() for t in extract_model_tokens(text)] == ["X96"]
    assert find_quantity(text) == qty


@pytest.mark.parametrize("text", ["ONT x20 y STB x30", "ONT X20 y STB X30", "ONT x20", "Tengo 30 ONT x10"])
def test_x_con_numero_como_cantidad_sigue_sin_ser_modelo(text: str) -> None:  # r6v-Q2-09 (control)
    assert extract_model_tokens(text) == []


@KB_NAMES
def test_stb_x96_registra_el_lead_con_el_modelo(fresh: Any, kb_name: str) -> None:  # r6v-Q2-09
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar 20 STB X96 que se reinician, estamos en Puebla, Puebla")[-1]
    lead = only_lead(c)
    assert r.folio and lead["brand_model"] == "X96" and lead["quantity"] == 20


# ============= r6v-README-07: la respuesta a la marca y el modelo no guarda el código de campaña ni la jerga
@KBS
@pytest.mark.parametrize("text, value", [
    ("Huawei ONT-05", "Huawei"), ("Huawei ONT05", "Huawei"), ("Huawei ont 05", "Huawei"),
    ("Huawei, vengo del video ont 05", "Huawei"), ("Huawei, del anuncio OLT-01", "Huawei"), ("ZTE olt 04", "ZTE"),
    ("Huawei BRICK", "Huawei"), ("Son Huawei BRICK", "Huawei"), ("Huawei ROUTERS", "Huawei"), ("huawei brick", "Huawei"),
    ("Huawei STOCKS", "Huawei"),
])
def test_respuesta_de_modelo_sin_codigo_ni_jerga(text: str, value: str,
                                                 kb: KnowledgeBase) -> None:  # _origen: r6v-README-07
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == value


@KBS
@pytest.mark.parametrize("text, value", [
    ("Huawei TOPA", "Huawei TOPA"), ("Huawei GPBD", "Huawei GPBD"), ("Huawei HG8245H", "Huawei HG8245H"),
    ("Sagemcom FAST 5366", "Sagemcom FAST 5366"), ("Huawei OPTIX", "Huawei OPTIX"), ("Huawei", "Huawei"),
    ("ZTE C320", "ZTE C320"),
])
def test_respuesta_de_modelo_legitima_se_guarda_igual(text: str, value: str,
                                                      kb: KnowledgeBase) -> None:  # r6v-README-07 (control)
    assert deterministic_extract(text, kb, "brand_model").get("brand_model") == value


@pytest.mark.parametrize("text", ["ONT-05", "vengo del video ont 05", "BRICK"])
def test_respuesta_solo_con_codigo_o_jerga_no_es_modelo(text: str) -> None:  # r6v-README-07
    assert "brand_model" not in deterministic_extract(text, KB, "brand_model")


@KBS
def test_modelo_de_lenguaje_sin_codigo_de_campana(kb: KnowledgeBase) -> None:  # r6v-README-07
    assert validate_llm_extraction({"brand_model": "Huawei ONT-05"}, "Huawei ONT-05", kb) == {"brand_model": "Huawei"}
    assert validate_llm_extraction({"brand_model": "Huawei BRICK"}, "Son Huawei BRICK", kb) == {"brand_model": "Huawei"}
    assert validate_llm_extraction({"brand_model": "Huawei HG8245H"}, "Huawei HG8245H", kb) == {
        "brand_model": "Huawei HG8245H"}


@KB_NAMES
@pytest.mark.parametrize("answer, code", [("Huawei, vengo del video ont 05", "ONT-05"), ("Huawei ONT-05", "ONT-05"),
                                          ("Huawei BRICK", None)])
def test_codigo_o_jerga_como_respuesta_no_llega_como_modelo(fresh: Any, kb_name: str, answer: str,
                                                            code: str | None) -> None:  # r6v-README-07
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar", "ONT", answer, "40", "no encienden", "Puebla, Puebla")[-1]
    lead = only_lead(c)
    assert r.folio and lead["brand_model"] == "Huawei" and lead["campaign_code"] == code


# ========================= r6v-README-08: una capital mal escrita seguida de su estado se corrige
@pytest.mark.parametrize("text, location", [
    ("Pueblaa Puebla", "Puebla, Puebla"), ("Pueblaa, Puebla", "Puebla, Puebla"), ("Puebal Puebla", "Puebla, Puebla"),
    ("Qeretaro Qro", "Querétaro, Querétaro"), ("Oaxacaa Oaxaca", "Oaxaca, Oaxaca"),
    ("Tlaxcalla Tlaxcala", "Tlaxcala, Tlaxcala"), ("Durangoo Durango", "Durango, Durango"),
    ("Chihuahuaa Chihuahua", "Chihuahua, Chihuahua"), ("Campechee Campeche", "Campeche, Campeche"),
    ("Zacatecass Zacatecas", "Zacatecas, Zacatecas"), ("Colimaa Colima", "Colima, Colima"),
])
def test_capital_homonima_mal_escrita_se_corrige(text: str, location: str) -> None:  # _origen: r6v-README-08
    assert find_location(text) == location
    assert deterministic_extract(text, KB, "location").get("location") == location


@pytest.mark.parametrize("text, location", [
    ("Puebla", "Puebla"), ("Puebla, Puebla", "Puebla, Puebla"), ("Pueblo Puebla", "Puebla"),
    ("Colina, Colima", "Colina, Colima"), ("Durazno, Durango", "Durazno, Durango"),
    ("monterey nl", "Monterrey, Nuevo León"), ("Selaya Gto", "Celaya, Guanajuato"), ("Querétaro", "Querétaro"),
])
def test_palabras_parecidas_a_la_capital_no_se_corrigen(text: str, location: str) -> None:  # README-08 (control)
    assert find_location(text) == location


@KB_NAMES
def test_capital_mal_escrita_llega_corregida_al_lead(fresh: Any, kb_name: str) -> None:  # r6v-README-08
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_LOCATION, "Pueblaa Puebla")[-1]
    assert r.folio and only_lead(c)["location"] == "Puebla, Puebla"


# ============ r6v-README-10 (encargo de Q1): en 'Me falló, son 30', 'falló' corrige la cuenta; no es la falla
KNOWN_LOT = {"equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 20}


@KBS
@pytest.mark.parametrize("awaiting", ["symptoms", None, "quantity"])
@pytest.mark.parametrize("text", ["Me falló, son 30", "Me falló la cuenta, son 30", "me fallo, eran como 30 piezas",
                                  "Me falló. Son 30"])
def test_me_fallo_la_cuenta_no_es_la_falla(text: str, awaiting: str | None,
                                           kb: KnowledgeBase) -> None:  # _origen: r6v-README-10
    assert "symptoms" not in deterministic_extract(text, kb, awaiting, KNOWN_LOT)


@KBS
@pytest.mark.parametrize("text", ["Me falló, son 30. No encienden", "Me falló, son 30 y no encienden"])
def test_me_fallo_la_cuenta_con_la_falla_guarda_solo_la_falla(text: str, kb: KnowledgeBase) -> None:  # README-10
    assert deterministic_extract(text, kb, "symptoms", KNOWN_LOT)["symptoms"].lower() == "no encienden"


@KBS
@pytest.mark.parametrize("text", ["Me falló la fuente", "Me falló el equipo"])
def test_me_fallo_sin_cantidad_sigue_siendo_falla(text: str, kb: KnowledgeBase) -> None:  # README-10 (control)
    assert deterministic_extract(text, kb, "symptoms", KNOWN_LOT)["symptoms"] == text


def test_me_fallo_la_cuenta_no_respalda_al_modelo_de_lenguaje() -> None:  # r6v-README-10
    assert validate_llm_extraction({"symptoms": "Me falló"}, "Me falló, son 30", KB) == {}
    assert validate_llm_extraction({"symptoms": "Me falló la fuente"}, "Me falló la fuente", KB) == {
        "symptoms": "Me falló la fuente"}


def test_me_fallo_la_cuenta_con_la_falla_pendiente_no_la_llena(fresh: Any) -> None:  # r6v-README-10
    c = fresh()
    r = talk(c, LOT_NO_SYMPTOM.replace("200", "20"), "Me falló, son 30")[-1]
    assert not r.folio and "symptoms" not in conv(c).slots


def test_me_fallo_la_cuenta_no_se_agrega_a_la_falla_guardada(fresh: Any) -> None:  # r6v-README-10
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", "Me falló, son 30")
    assert conv(c).slots["symptoms"] == "no encienden"
    r = talk(c, "Puebla, Puebla")[0]
    assert r.folio and only_lead(c)["symptoms"] == "no encienden"


@KB_NAMES
def test_me_fallo_la_cuenta_y_la_falla_registra_solo_la_falla(fresh: Any, kb_name: str) -> None:  # r6v-README-10
    c = fresh(kb=kb_name)
    r = talk(c, LOT_NO_SYMPTOM.replace("200", "20"), "Me falló, son 30. No encienden")[-1]
    assert r.folio and only_lead(c)["symptoms"] == "No encienden"


# ============== c052 (ronda 5): en 'son 30 y no encienden', 'son 30' es la cantidad del lote, no parte de la falla
@KBS
@pytest.mark.parametrize("awaiting, known", [(None, None), ("symptoms", None), ("symptoms", {"equipment_type": "ONT"}),
                                             ("symptoms", KNOWN_LOT)])
@pytest.mark.parametrize("text", ["son 30 y no encienden", "Son 30 y no encienden", "son treinta y no encienden",
                                  "en total son 30 y no encienden", "Serían 30, no encienden",
                                  "son 30 piezas y no encienden"])
def test_son_n_y_la_falla_guarda_solo_la_falla(text: str, awaiting: str | None, known: dict[str, Any] | None,
                                               kb: KnowledgeBase) -> None:  # _origen: c052
    assert deterministic_extract(text, kb, awaiting, known)["symptoms"] == "no encienden"


@pytest.mark.parametrize("text", ["3 que no encienden y 2 que se reinician", "tengo 3 que no encienden",
                                  "son 3 que no encienden"])
def test_parte_del_lote_sigue_en_la_falla(text: str) -> None:  # c052 (control)
    assert deterministic_extract(text, KB, "symptoms")["symptoms"] == text


@KB_NAMES
def test_son_n_y_la_falla_registra_el_lead(fresh: Any, kb_name: str) -> None:  # c052
    c = fresh(kb=kb_name)
    r = talk(c, "Quiero cotizar ONT Huawei HG8245H, estamos en Puebla, Puebla", "son 30 y no encienden")[-1]
    lead = only_lead(c)
    assert r.folio and lead["symptoms"] == "no encienden" and lead["quantity"] == 30
