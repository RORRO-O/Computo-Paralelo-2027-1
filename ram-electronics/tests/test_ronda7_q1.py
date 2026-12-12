"""Séptima ronda, grupo Q1: la lectura de CANTIDADES.

Acota las reglas de la ronda 6 que tomaban de más: la respuesta partitiva ('De estas 40 ONT, 10 no encienden') se queda
con el total; 'la reparación de estas 40 ONT' y '50 de mis ONT' son el lote; 'suman 30' y 'Además son 30, no 20'
corrigen en lugar de sumar otro lote; 'N más' solo suma con la unidad, el fin de la cláusula o un lugar; '3 cajas de 50
repartidas en 2 tarimas' son 150; '4k pzs' son 4,000. También: las correcciones con la interjección al final o
alargada ('Son 30, ups. No encienden', 'Ay nooo, son 30', 'Me falló, son 30'), la cantidad propia en su propia
cláusula ('Son 30. Estamos en Puebla' pregunta cuál vale), 'Me pidieron 40' como respuesta a la cantidad y las
cantidades pegadas ('200aprox', '3mil500', '2-3mil', '3x50'). Cada bloque cita el hallazgo (`_origen`) y trae el caso
original, variantes cercanas y controles, con la KB de fábrica y con la KB llena. Las pruebas de punta a punta usan el
modo sin modelo (KB local) y un modelo simulado.
"""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import (correction_quantity, deterministic_extract, is_correction, looks_like_brand_model,
                       validate_llm_extraction)
from app.llm import FakeLLM
from app.textnorm import (additive_quantity, extract_model_tokens, find_quantity, quantity_candidates,
                          reported_quantity, restated_quantity)
from tests.conftest import KB_PATH, agent_turn, filled_kb_data

WHO = "5215550000701"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
BOTH_KB = pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["kb_fabrica", "kb_llena"])
LOT_NO_QTY = "Quiero cotizar ONTs Huawei HG8245H que no encienden"
LOT_20 = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden"
LOT_20_NO_SYMPTOMS = "Quiero cotizar 20 ONT Huawei HG8245H"
QUOTE_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                        brand_model="Huawei HG8245H", symptoms="no encienden")


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite el último."""
    it = itertools.chain(turns, itertools.repeat(turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def data_turn(**extracted: Any) -> Any:
    return agent_turn("Gracias, lo anoto.", intent="dar_datos", **extracted)


def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def leads(c: Any) -> list[dict[str, Any]]:
    return c.db.list_leads()


def slots(c: Any) -> dict[str, Any]:
    return c.db.get_conversation(WHO, "whatsapp").slots


def lead_notice(c: Any) -> str:
    files = sorted(c.settings.notifications_dir.glob("lead_*.md"))
    return files[-1].read_text(encoding="utf-8") if files else ""


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base y carpeta de avisos; `kb`: 'fab' (la entregada) o 'llena' (filled_kb_data)."""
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


# ------------------------------------- r6v-Q1-01: la respuesta partitiva se queda con el TOTAL, no con la parte
PARTITIVAS = [("De estas 40 ONT, 10 no encienden", 40), ("De estos 30 equipos, 5 no prenden", 30),
              ("De estas 40, 10 no encienden", 40), ("De estas 40 ONTs Huawei, 10 no encienden", 40),
              ("De estos 25 decos, 3 no dan imagen", 25)]  # _origen: r6v-Q1-01


@pytest.mark.parametrize("texto,total", PARTITIVAS)
def test_respuesta_partitiva_es_el_total(texto: str, total: int) -> None:
    assert find_quantity(texto, awaiting=True) == total
    assert total in quantity_candidates(texto)
    assert validate_llm_extraction({"quantity": total}, texto) == {"quantity": total}


@pytest.mark.parametrize("texto,parte", [("De estas 40 ONT, 10 no encienden", 10),
                                         ("De estos 30 equipos, 5 no prenden", 5)])
def test_respuesta_partitiva_la_parte_no_es_candidata(texto: str, parte: int) -> None:
    # _origen: r6v-Q1-01 (el modelo que extrae la parte no la registra)
    assert parte not in quantity_candidates(texto)
    assert validate_llm_extraction({"quantity": parte}, texto) == {}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r6v-Q1-01 (controles de la ronda 6: la parte sola no es candidata y el total sí)
    ("Son 40, de esas 4 tienen luz roja", [40]), ("Son 40, de esas 4 ONTs no encienden", [40]),
    ("5 de las 20 no encienden", [20]), ("4 de las 40 ONTs no encienden", [40]),
    ("de esas, 4 tienen luz roja", []), ("4 de las ONTs tienen luz roja", []),
    ("solo 4 de las ONTs tienen luz roja", []),
])
def test_respuesta_partitiva_controles(texto: str, esperado: list[int]) -> None:
    assert sorted(quantity_candidates(texto)) == esperado


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto,total", PARTITIVAS[:2])
def test_respuesta_partitiva_de_punta_a_punta(fresh: Any, modo: str, texto: str, total: int) -> None:
    # _origen: r6v-Q1-01. El modelo simulado extrae la parte (10 o 5): no se registra.
    parte = 10 if total == 40 else 5
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=parte),
                                                 data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, LOT_NO_QTY, texto, "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == total and f"Cantidad: {total}" in lead_notice(c)


def test_partitiva_con_el_total_en_su_clausula_de_punta_a_punta(fresh: Any) -> None:
    # _origen: r6v-Q1-01 (variante: 'Son 40. De esas, 10 no encienden' a la pregunta de cantidad)
    c = fresh()
    rs = talk(c, "Quiero cotizar", "ONT", "Huawei HG8245H", "Son 40. De esas, 10 no encienden", "Puebla, Puebla")
    assert rs[-1].folio and leads(c)[0]["quantity"] == 40


# ------------------- r6v-Q1-06: 'la reparación de estas 40 ONT' es el lote (el demostrativo no es partitivo)
DEMOSTRATIVOS = [
    ("Quiero cotizar la reparación de estas 40 ONT Huawei HG8245H que no encienden, estamos en Puebla, Puebla", 40),
    ("Buen día, necesito cotización para la reparación de estas 120 ONT ZTE F670L, no encienden. Estamos en "
     "Monterrey, Nuevo León", 120),
    ("Hola, necesito cotizar la reparación de estos 25 decodificadores ZTE B860H, no dan imagen. Estamos en Toluca, "
     "Estado de México", 25),
    ("Necesito el diagnóstico de estos 30 equipos", 30), ("Es la reparación de estas 40", 40),
]  # _origen: r6v-Q1-06


@pytest.mark.parametrize("texto,esperado", DEMOSTRATIVOS)
def test_demostrativo_es_el_lote(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado
    assert validate_llm_extraction({"quantity": esperado}, texto) == {"quantity": esperado}


@pytest.mark.parametrize("modo", ["local", "modelo"])
def test_demostrativo_de_punta_a_punta(fresh: Any, modo: str) -> None:
    # _origen: r6v-Q1-06 (con el modelo que también extrae el 40)
    llm = None if modo == "local" else scripted(agent_turn(
        "Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT", brand_model="Huawei HG8245H",
        quantity=40, symptoms="no encienden", location="Puebla, Puebla"))
    c = fresh(llm)
    r = talk(c, DEMOSTRATIVOS[0][0])[0]
    assert r.folio and leads(c)[0]["quantity"] == 40


# ------------------------------------------- r6v-Q1-07: 'N de mis/nuestras ONT no encienden' es el lote a reparar
FLOTA = [("Hola, 50 de mis ONT no encienden", 50), ("Buenas, 300 de nuestros decos ya no dan imagen", 300),
         ("Buen día, 200 de nuestras ONT Huawei no encienden", 200),
         ("Buenas tardes. 80 de nuestras ONT ZTE F670L se reinician solas, estamos en Toluca", 80),
         ("Tenemos un problema: 120 de los decos que instalamos no dan imagen", 120)]  # _origen: r6v-Q1-07


@pytest.mark.parametrize("texto,esperado", FLOTA)
def test_parte_de_la_flota_es_el_lote(texto: str, esperado: int) -> None:
    assert esperado in quantity_candidates(texto)
    assert validate_llm_extraction({"quantity": esperado}, texto) == {"quantity": esperado}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r6v-Q1-07 (controles: con el total de la flota en el mensaje, la parte no es candidata)
    ("Tengo 200 ONT, 50 de mis ONT no encienden", [200]), ("4 de las ONTs tienen luz roja", []),
    ("5 de las 20 no encienden", [20]),
])
def test_parte_de_la_flota_controles(texto: str, esperado: list[int]) -> None:
    assert sorted(quantity_candidates(texto)) == esperado


# ------------------------------- r6v-Q1-02: 'suman 30', 'en total', 'Además son 30, no 20' corrigen, no suman
TOTALES = ["Perdón, en total suman 30", "Perdón, suman 30", "Ah no, suman 30", "Perdón, entre todas suman 30",
           "Además son 30, no 20"]  # _origen: r6v-Q1-02


@pytest.mark.parametrize("texto", TOTALES)
def test_total_declarado_no_es_otro_lote(texto: str) -> None:
    assert additive_quantity(texto) is None
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("texto", ["Perdón, son 30 más/menos", "Perdón, son 30 más o menos"])
def test_mas_menos_no_es_otro_lote(texto: str) -> None:
    # _origen: r6v-Q1-02
    assert additive_quantity(texto) is None
    # como en el calificador: la cantidad de la corrección o, si no, la reafirmada
    assert is_correction(texto) and (correction_quantity(texto) or restated_quantity(texto)) == 30


@pytest.mark.parametrize("texto", [
    # _origen: r6v-Q1-02 (controles de la ronda 6: los lotes que sí se suman)
    "Perdón, tengo 30 más", "Ah perdón, son 30 más", "Perdón, súmale 30", "Perdón, agrega 30", "Perdón, me faltaron 30",
    "Perdón, también tengo otras 30 ONTs", "Perdón, son treinta más", "Perdón, agrega 30 al pedido",
    "Perdón, aparte de esas tengo 30", "Perdón, son 20 y otras 30 de otro modelo", "Tengo 30 más en la otra sucursal",
])
def test_total_declarado_controles(texto: str) -> None:
    assert additive_quantity(texto) == 30


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", TOTALES[:2] + TOTALES[4:])
def test_total_declarado_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: r6v-Q1-02 (el modelo simulado también extrae el 30)
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=20), data_turn(quantity=30),
                                                 data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, LOT_NO_QTY, "20", texto, "Puebla, Puebla")
    assert msg.extra_lot_later(["ONT"]) not in rs[2].text
    assert rs[3].folio and leads(c)[0]["quantity"] == 30 and "Cantidad: 30" in lead_notice(c)


# ----------- r6v-Q1-05: 'N más' que describe una parte del mismo lote no es otro lote; el dato pedido se conserva
@pytest.mark.parametrize("texto", [
    # _origen: r6v-Q1-05
    "5 más tienen luz roja", "Hay 10 más que se reinician solas", "Unas 10 más se reinician",
    "Las 20 más viejas no encienden", "No encienden, entre todas suman 40", "10 más con luz roja", "Huawei HG8245H, y 10 más son ZTE F670L",
])
def test_mas_dentro_de_la_falla_no_suma(texto: str) -> None:
    assert additive_quantity(texto) is None


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", ["No encienden y 5 más tienen luz roja", "No encienden, unas 10 más se reinician"])
def test_mas_dentro_de_la_falla_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: r6v-Q1-05 (antes respondía 'otro lote' y descartaba la falla)
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=20), data_turn(symptoms=texto),
                                                 data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, "Quiero cotizar ONTs Huawei HG8245H", "20", texto, "Puebla, Puebla")
    assert msg.extra_lot_later(["ONT"]) not in rs[2].text
    assert rs[3].folio and leads(c)[0]["quantity"] == 20 and "encienden" in leads(c)[0]["symptoms"]


@pytest.mark.parametrize("texto,campo,valor", [
    # _origen: r6v-Q1-05 (el dato pedido va ANTES de la cláusula del otro lote: es de este lote)
    ("No encienden. Aparte tengo 30 más", "symptoms", "No encienden"),
    ("No encienden, y tengo 30 más en la otra sucursal", "symptoms", "No encienden"),
])
def test_otro_lote_conserva_el_dato_pedido(fresh: Any, texto: str, campo: str, valor: str) -> None:
    c = fresh()
    rs = talk(c, LOT_20_NO_SYMPTOMS, texto)
    assert msg.extra_lot_later(["ONT"]) in rs[1].text
    assert slots(c).get(campo) == valor and slots(c).get("quantity") == 20


def test_otro_lote_conserva_el_modelo_pedido(fresh: Any) -> None:
    # _origen: r6v-Q1-05 (la marca y modelo pedidos antes de 'También tengo otras 30')
    c = fresh()
    rs = talk(c, "Quiero cotizar 20 ONT", "Huawei HG8245H. También tengo otras 30")
    assert msg.extra_lot_later(["ONT"]) in rs[1].text
    assert slots(c).get("brand_model") == "Huawei HG8245H" and slots(c).get("quantity") == 20


@pytest.mark.parametrize("texto", ["Aparte tengo 30 más, no encienden", "Tengo 30 más. No encienden"])
def test_otro_lote_sin_el_dato_pedido_sigue_igual(fresh: Any, texto: str) -> None:
    # _origen: r6v-Q1-05 (control: la falla que va DESPUÉS del otro lote puede ser de ese lote: no se toma)
    c = fresh()
    rs = talk(c, LOT_20_NO_SYMPTOMS, texto)
    assert msg.extra_lot_later(["ONT"]) in rs[1].text and not slots(c).get("symptoms")


# ------------------------------ r6v-Q1-03: '3 cajas de 50 repartidas/juntas' es 150 (de 50 cada una)
@pytest.mark.parametrize("texto,esperado", [
    ("Son 3 cajas de 50 ONT repartidas en 2 tarimas", 150), ("3 cajas de 50 juntas", 150),
    ("3 cajas de 50 repartidas", 150), ("Son 3 cajas de 50 ONT distribuidas en 2 racks", 150),  # _origen: r6v-Q1-03
    # controles de la ronda 6: con 'con' o un total explícito, M es el total
    ("2 cajas con 100 ONTs repartidas", 100), ("2 cajas con 100 ONTs todas juntas", 100),
    ("2 cajas con 100 ONTs en las dos", 100), ("2 cajas que suman 100 ONTs", 100), ("En 2 cajas tengo 100 ONTs", 100),
    ("3 cajas de 50 entre las tres", 50),
])
def test_cajas_de_cada_una(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


def test_cajas_repartidas_de_punta_a_punta(fresh: Any) -> None:
    # _origen: r6v-Q1-03
    c = fresh()
    rs = talk(c, LOT_NO_QTY, "Son 3 cajas de 50 ONT repartidas en 2 tarimas", "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 150


# ------------------------------------------------------ r6v-Q1-08: '4k pzs' después de un modelo son 4,000
@pytest.mark.parametrize("texto", ["Quiero cotizar ONT Huawei HG8245H 4k pzs que no encienden, en Puebla, Puebla",
                                   "Huawei HG8245H 4k piezas", "STB 4k piezas", "decos 4k piezas",
                                   "STB 4k unidades"])  # _origen: r6v-Q1-08
def test_4k_con_unidad_de_conteo_es_cantidad(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) == 4000
    assert validate_llm_extraction({"quantity": 4000}, texto) == {"quantity": 4000}


@pytest.mark.parametrize("texto", ["Quiero cotizar decos 4K Huawei EC6108V9 que no encienden, en Puebla",
                                   "Tengo STB 4K que se reinician", "EC6108V9 4K no da imagen", "decos 8K"])
def test_4k_resolucion_controles(texto: str) -> None:
    # _origen: r6v-Q1-08 (controles de la ronda 6: sin unidad de conteo es la resolución)
    assert find_quantity(texto, awaiting=True) is None and 4000 not in quantity_candidates(texto)


def test_4k_pzs_de_punta_a_punta(fresh: Any) -> None:
    # _origen: r6v-Q1-08
    c = fresh()
    r = talk(c, "Quiero cotizar ONT Huawei HG8245H 4k pzs que no encienden, en Puebla, Puebla")[0]
    assert r.folio and leads(c)[0]["quantity"] == 4000


# ------------------ r6v-Q1-04, r6v-Q1-10, r6v-README-01 y r6v-README-10: correcciones con interjección o recuento
CORRECCIONES = [
    "Ay nooo, son 30", "Ayyy, son 30", "Uyy son 30", "Upss, son 30", "Chale, son 30", "Ah caray, son 30", "Nop, son 30",
    "Mil disculpas, son 30", "Ay wey, son 30", "Son 30, ya las volví a contar", "Ya las contamos, son 30",
    "Las volví a contar y son 30", "Ay no, 30", "Ay no, como 30", "Ups! 30",  # _origen: r6v-Q1-10
    "Me falló, son 30",  # _origen: r6v-README-10
]


@pytest.mark.parametrize("texto", CORRECCIONES)
def test_correccion_alargada_o_con_otra_interjeccion(texto: str) -> None:
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("texto", [
    # _origen: r6v-Q1-04 y r6v-README-01 (la corrección en su cláusula, junto con otro dato)
    "Son 30, ups. No encienden", "Son 30, ups. Estamos en Puebla, Puebla", "Son 30, me equivoqué. Estamos en Puebla",
    "Son 30, ups. Puebla, Puebla", "Son 30, las acabo de contar. No encienden", "Me falló, son 30. No encienden",
])
def test_correccion_con_otro_dato(texto: str) -> None:
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("texto", [
    # _origen: r6v-Q1-10 (controles: sin marcador de corrección no corrige; el bot pregunta cuál vale)
    "Tengo 30 UPS. Estamos en Puebla", "Son 30 ONTs", "Son 30 jaja", "Ah, son las 3. Estamos en Puebla",
    "Uy, son 2 meses ya", "Oye, son 3 sucursales", "Ay no, 3 sucursales", "Me falló la fuente",
])
def test_correccion_controles(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", ["Son 30, ups. Estamos en Puebla, Puebla",
                                   "Son 30, me equivoqué. Estamos en Puebla, Puebla",
                                   "Ay nooo, son 30. Estamos en Puebla, Puebla",
                                   "Me falló, son 30. Estamos en Puebla, Puebla"])
def test_correccion_con_otro_dato_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: r6v-README-01, r6v-Q1-10 y r6v-README-10 (antes se registraba 20 sin preguntar)
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=30, location="Puebla, Puebla"))
    c = fresh(llm)
    r = talk(c, LOT_20, texto)[1]
    assert r.folio and leads(c)[0]["quantity"] == 30 and "Cantidad: 30" in lead_notice(c)


@pytest.mark.parametrize("kb", ["fab", "llena"])
@pytest.mark.parametrize("texto", ["Son 30, ups. No encienden", "Son 30, me equivoqué. No encienden",
                                   "Ay no, son 30. No encienden"])
def test_correccion_con_la_falla_de_punta_a_punta(fresh: Any, kb: str, texto: str) -> None:
    # _origen: r6v-Q1-04 (antes ignoraba la corrección en silencio y guardaba solo la falla)
    c = fresh(kb=kb)
    talk(c, LOT_20_NO_SYMPTOMS, texto)
    assert slots(c).get("quantity") == 30 and slots(c).get("symptoms") == "No encienden"


@pytest.mark.parametrize("texto", ["Son 30. No encienden", "Son 30, no encienden", "Son 30. Estamos en Puebla, Puebla",
                                   "Tengo 30. Puebla, Puebla"])
def test_cantidad_distinta_en_su_clausula_pregunta_cual_vale(fresh: Any, texto: str) -> None:
    # _origen: r6v-Q1-04 (red de seguridad: sin marcador de corrección, como 'Son 30 ONTs', se pregunta cuál vale y no
    # se registra con el valor viejo sin avisar)
    c = fresh()
    first = LOT_20 if "Puebla" in texto else LOT_20_NO_SYMPTOMS
    r = talk(c, first, texto)[1]
    assert "Veo un dato distinto" in r.text and not leads(c) and slots(c).get("quantity") == 20


@BOTH_KB
@pytest.mark.parametrize("texto,pendiente,esperado", [
    # _origen: r6v-Q1-04 (la cantidad propia en su cláusula, junto con otro dato, a media captura)
    ("Son 30. No encienden", "symptoms", 30), ("Son 30, no encienden", "symptoms", 30),
    ("Tengo 30. Puebla, Puebla", "location", 30), ("Son 40. De esas, 10 no encienden", "quantity", 40),
])
def test_cantidad_propia_en_su_clausula(kb: KnowledgeBase, texto: str, pendiente: str, esperado: int) -> None:
    assert deterministic_extract(texto, kb, pendiente).get("quantity") == esperado


@BOTH_KB
@pytest.mark.parametrize("texto", ["10 no encienden", "Tenemos 2 que no encienden", "Se reinician cada 5 minutos",
                                   "Son 2 sucursales, no encienden", "Son las 5. No encienden",
                                   "Son 30. Tengo 10 que no encienden", "Ay perdón, son 30"])
def test_cantidad_propia_en_su_clausula_controles(kb: KnowledgeBase, texto: str) -> None:
    # _origen: r6v-Q1-04 (controles: una parte, un número que no es el lote, otra cifra en el mensaje o una corrección,
    # que resuelve la captura)
    assert "quantity" not in deterministic_extract(texto, kb, "symptoms")
    assert "quantity" not in deterministic_extract("Es un lote de 2018, son 40", kb, None)  # control de la ronda 5


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r6v-Q1-04 ('Son 30, no encienden' describe la falla; 'son 30 no 20' y 'son F670L, no F660' corrigen)
    ("Son 30, no encienden", False), ("Son 30. No prenden", False), ("Son 30, no sirven", False),
    ("son 30 no 20", True), ("son F670L, no F660", True), ("son treinta no veinte", True), ("Son 30 no 20 jeje", True),
])
def test_son_n_no_verbo_no_es_correccion(texto: str, esperado: bool) -> None:
    assert is_correction(texto) is esperado


# ---------------------------- r6v-Q1-09: 'Me pidieron 40' como respuesta a la cantidad (sin marca de dinero)
REPORTADAS = ["Me pidieron 40", "Mi jefe dijo que es 40", "El cliente pidió 40", "Cotizo 40", "Me dijeron que sería 40",
              "Nos pidieron como 40", "Mi jefe me dijo que son 40"]  # _origen: r6v-Q1-09


@pytest.mark.parametrize("texto", REPORTADAS)
def test_cantidad_reportada(texto: str) -> None:
    assert reported_quantity(texto) == 40
    assert deterministic_extract(texto, KB, "quantity").get("quantity") == 40


@pytest.mark.parametrize("texto", ["Me pidieron 800 pesos", "Me pidieron $800", "Me cobraron 800",
                                   "Me pidieron 800 por equipo", "Me dijeron 40 c/u", "¿Me pidieron 40?",
                                   "Mi presupuesto es 800", "Me dijeron que mañana"])
def test_cantidad_reportada_controles(texto: str) -> None:
    # _origen: r6v-Q1-09 (controles: con una marca de dinero o una pregunta no es la cantidad)
    assert reported_quantity(texto) is None


@pytest.mark.parametrize("texto", REPORTADAS[:3])
def test_cantidad_reportada_solo_con_la_cantidad_pendiente(texto: str) -> None:
    # _origen: r6v-Q1-09 (find_quantity no cambia: para el guardarraíl 'Me pidieron 800' sigue siendo un monto)
    assert find_quantity(texto, awaiting=True) is None
    assert "quantity" not in deterministic_extract(texto, KB, "symptoms")


@pytest.mark.parametrize("respuesta", ["Nosotros quedaríamos en 800.", "Serían 800 por equipo."])
def test_cantidad_reportada_no_exime_al_bot_de_un_precio(respuesta: str) -> None:
    # _origen: r6v-Q1-09 (control de reverif-B1-11)
    res = OutputGuardrail(KB, max_chars=4000).check(respuesta, context_text="Cuánto cobran por reparar una ONT",
                                                    conversation_text="Me pidieron 800")
    assert "precio" in res.rules


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", REPORTADAS[:5])
def test_cantidad_reportada_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: r6v-Q1-09 (el modelo simulado también extrae el 40, que su validación rechaza: lo da la regla)
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=40),
                                                 data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, LOT_NO_QTY, texto, "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 40 and "Cantidad: 40" in lead_notice(c)


# ------------------------------------------ r6v-README-05 y r6v-README-06: cantidades pegadas
PEGADAS = [("200aprox", 200), ("Son 200aprox", 200), ("40u", 40), ("Tengo 40u", 40), ("3mil500", 3500),
           ("2-3mil", 3000), ("1k-2k", 2000), ("Son 2-3mil ONTs", 3000), ("Son 2-3 mil ONTs", 3000),
           ("2mil-3mil ONTs", 3000)]  # _origen: r6v-README-06
POR = [("3x50", 150), ("3x50 ONTs", 150), ("3 x 50 ONTs", 150), ("3×50 ONTs", 150), ("3*50 ONTs", 150),
       ("Quiero cotizar 3x50 ONT Huawei que no encienden", 150), ("son como 3x50", 150)]  # _origen: r6v-README-05


@pytest.mark.parametrize("texto,esperado", PEGADAS + POR)
def test_cantidad_pegada_es_cantidad(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado
    assert validate_llm_extraction({"quantity": esperado}, texto) == {"quantity": esperado}


@BOTH_KB
@pytest.mark.parametrize("texto", ["3x50", "3x50 ONTs", "2mil-3mil", "3mil500", "200aprox", "2-3mil", "1k-2k", "40u"])
def test_cantidad_pegada_no_es_modelo(kb: KnowledgeBase, texto: str) -> None:
    # _origen: r6v-README-05 (y la ronda 6: reverif-B1-19)
    assert extract_model_tokens(texto) == [] and not looks_like_brand_model(texto, kb)
    assert "brand_model" not in deterministic_extract(texto, kb, "quantity")


@pytest.mark.parametrize("texto", ["Router con MIMO 2x2", "antena 4x4", "SFP 1x10G", "HG8245Hx2"])
def test_por_sin_unidad_ni_respuesta_sola_no_multiplica(texto: str) -> None:
    # _origen: r6v-README-05 (controles: una especificación o un modelo no son N grupos de M)
    assert find_quantity(texto) is None and find_quantity(texto, awaiting=True) is None


@BOTH_KB
@pytest.mark.parametrize("texto", ["HG8245H", "F660", "MA5800-X7", "C320", "EC6108V9", "AN5516-01", "SFP 1x10G"])
def test_modelos_reales_siguen_siendo_modelo(kb: KnowledgeBase, texto: str) -> None:
    # _origen: r6v-README-05 (controles)
    assert extract_model_tokens(texto)


@pytest.mark.parametrize("kb", ["fab", "llena"])
@pytest.mark.parametrize("respuesta,esperado", [("200aprox", 200), ("3mil500", 3500), ("2-3mil", 3000),
                                                ("3x50", 150), ("3x50 ONTs", 150)])
def test_cantidad_pegada_de_punta_a_punta(fresh: Any, kb: str, respuesta: str, esperado: int) -> None:
    # _origen: r6v-README-05 y r6v-README-06 (antes repreguntaba la cantidad o abría un conflicto de modelo)
    c = fresh(kb=kb)
    rs = talk(c, "Quiero cotizar", "ONT", "Huawei HG8245H", respuesta, "No encienden", "Puebla, Puebla")
    assert "Veo un dato distinto" not in rs[3].text
    assert rs[-1].folio and leads(c)[0]["quantity"] == esperado and leads(c)[0]["brand_model"] == "Huawei HG8245H"


def test_cantidad_pegada_como_marca_sigue_sin_registrarse(fresh: Any) -> None:
    # _origen: r6v-README-06 (control de reverif-B1-19: a la pregunta de marca, '3mil500' no es el modelo)
    c = fresh()
    r = talk(c, "Quiero cotizar 40 ONT que no encienden, estamos en Puebla, Puebla", "3mil500")[1]
    assert r.stage == "capturing" and not leads(c) and slots(c).get("brand_model") in (None, "")
