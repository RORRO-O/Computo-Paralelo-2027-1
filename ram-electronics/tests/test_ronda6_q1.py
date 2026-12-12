"""Sexta ronda, grupo Q1: la lectura de CANTIDADES.

Cubre la resolución pegada a un decodificador ('decos 4K' no son 4,000), las especificaciones técnicas y las unidades
genéricas en las cantidades por tipo, 'Es un lote de 2000' como respuesta, montos, calles y partes del lote que no son
la cantidad, colas coloquiales de la respuesta suelta, correcciones con interjección o recuento, calles dentro de una
corrección, cajas con 'cada una vienen', 'entre las dos' y 'en 2 cajas tengo', los lotes que se SUMAN ('tengo 30 más',
'súmale 30', 'me faltaron 30'), precios que cita el cliente, cantidades que parecían modelos y las correcciones con
'ups' o 'ya las conté'. Cada bloque cita el hallazgo (`_origen`) y trae el caso original, variantes cercanas y casos
que NO deben cambiar, con la KB de fábrica y con la KB llena. Las pruebas de punta a punta usan el modo sin modelo
(KB local) y un modelo simulado.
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
                       quantities_by_type, validate_llm_extraction)
from app.llm import FakeLLM
from app.textnorm import (additive_quantity, extract_model_tokens, find_quantity, quantity_candidates,
                          restated_quantity)
from tests.conftest import KB_PATH, agent_turn, filled_kb_data

WHO = "5215550000601"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
BOTH_KB = pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["kb_fabrica", "kb_llena"])
LOT_NO_QTY = "Quiero cotizar ONTs Huawei HG8245H que no encienden"
LOT_NO_QTY_LOC = "Quiero cotizar ONTs Huawei HG8245H que no encienden, estamos en Puebla"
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


# ------------------------------------------------- reverif-new-B2#20: 'decos 4K' es la resolución, no 4,000 piezas
@pytest.mark.parametrize("texto", [
    "Quiero cotizar decos 4K Huawei EC6108V9 que no encienden, en Puebla",  # _origen: reverif-new-B2#20
    "Tengo STB 4K que se reinician", "decos de 4K", "EC6108V9 4K no da imagen", "transmiten en 4K", "4K UHD",
    "decos 8K", "Quiero cotizar STB 4K que no encienden",
])
def test_4k_pegado_al_equipo_no_es_cantidad(texto: str) -> None:
    assert find_quantity(texto) is None and find_quantity(texto, awaiting=True) is None
    assert 4000 not in quantity_candidates(texto) and 8000 not in quantity_candidates(texto)
    assert validate_llm_extraction({"quantity": 4000}, texto) == {}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: reverif-new-B2#20 (controles: antes del equipo o sola, '4k' sigue siendo una cantidad; '2k' siempre)
    ("Tengo 4k decos", 4000), ("Tengo 4k ONTs", 4000), ("Son 2k decos", 2000), ("Tengo 30 decos 4K", 30),
    ("Tengo STB 4K, son 300 equipos", 300),
])
def test_4k_que_si_es_cantidad(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("modo", ["local", "modelo"])
def test_4k_de_punta_a_punta_pide_la_cantidad(fresh: Any, modo: str) -> None:
    # _origen: reverif-new-B2#20 (con el modelo que extrae 4000 tampoco se registra)
    llm = None if modo == "local" else scripted(agent_turn(
        "Con gusto.", intent="cotizar", wants_quote=True, equipment_type="STB", brand_model="Huawei EC6108V9",
        symptoms="no encienden", location="Puebla", quantity=4000))
    c = fresh(llm)
    r = talk(c, "Quiero cotizar decos 4K Huawei EC6108V9 que no encienden, en Puebla")[0]
    assert r.stage == "capturing" and not leads(c)
    assert slots(c).get("quantity") in (None, "")


# ------------------------------- reverif-new-B2#21 y reverif-B2-11: cantidades por tipo con especificación o unidad
@BOTH_KB
@pytest.mark.parametrize("texto,esperado", [
    ("ONT 4 puertos y STB 4K, 20 de cada una", {"ONT": 20, "STB": 20}),  # _origen: reverif-new-B2#21
    ("Tengo ONT y STB, 15 de cada uno", {"ONT": 15, "STB": 15}),  # _origen: reverif-new-B2#21
    ("ONT 40 puertos y STB 30", {"STB": 30}), ("ONT 2 bocas y STB 10", {"STB": 10}),  # _origen: reverif-new-B2#21
    ("Quiero cotizar 20 piezas de ONT y 30 de STB que no encienden", {"ONT": 20, "STB": 30}),  # _origen: reverif-B2-11
    ("Tengo 20 equipos ONT y 30 STB", {"ONT": 20, "STB": 30}),  # _origen: reverif-B2-11
    ("20 equipos de ONT y 30 equipos de STB", {"ONT": 20, "STB": 30}),  # _origen: reverif-B2-11
    ("ONT x20 y STB x30", {"ONT": 20, "STB": 30}), ("ONT X20 y STB X30", {"ONT": 20, "STB": 30}),  # reverif-B2-11
    # controles: el total del lote no se reparte y lo que ya funcionaba sigue igual
    ("40 equipos ONT 4 puertos y STB", {}), ("40 equipos ONT y STB", {}), ("20 ONT y STB", {"ONT": 20}),
    ("20 ONT y 30 STB", {"ONT": 20, "STB": 30}), ("ONT 20 y STB 30", {"ONT": 20, "STB": 30}),
    ("ONT: 20, STB: 30", {"ONT": 20, "STB": 30}), ("ONT (20) y STB (30)", {"ONT": 20, "STB": 30}),
    ("50 equipos: 20 ONT y 30 STB", {"ONT": 20, "STB": 30}), ("Por ONT: 450.00", {}),
])
def test_cantidades_por_tipo_ronda6(kb: KnowledgeBase, texto: str, esperado: dict[str, int]) -> None:
    assert quantities_by_type(texto, kb) == esperado


@pytest.mark.parametrize("texto", ["ONT x20 y STB x30", "Quiero cotizar ONT x20 y STB x30 Huawei que no encienden",
                                   "ONT x20"])
def test_x20_junto_al_tipo_no_es_modelo(texto: str) -> None:
    # _origen: reverif-B2-11 ('x20' tras el tipo de equipo es la cantidad de ese tipo)
    assert not any(t.lower().startswith("x") for t in extract_model_tokens(texto))
    assert "x20" not in str(deterministic_extract(texto, KB, None).get("brand_model") or "").lower()


@pytest.mark.parametrize("texto", ["X200", "Huawei X200", "HG8245H", "MA5800-X7", "EC6108V9"])
def test_modelos_con_x_siguen_siendo_modelo(texto: str) -> None:
    # _origen: reverif-B2-11 (control: un modelo que empieza con X no se pierde)
    assert extract_model_tokens(texto)


@pytest.mark.parametrize("kb", ["fab", "llena"])
@pytest.mark.parametrize("primero,eleccion,esperado", [
    ("Quiero cotizar 20 piezas de ONT y 30 de STB Huawei que no encienden, estamos en Puebla", "Las dos", 50),
    ("Quiero cotizar ONT x20 y STB x30 Huawei que no encienden, estamos en Puebla", "Las dos", 50),
    ("Quiero cotizar ONT 4 puertos y STB 4K, 20 de cada una, Huawei que no encienden, en Puebla", "Las dos", 40),
])
def test_cantidades_por_tipo_de_punta_a_punta(fresh: Any, kb: str, primero: str, eleccion: str, esperado: int) -> None:
    # _origen: reverif-B2-11 y reverif-new-B2#21
    c = fresh(kb=kb)
    talk(c, primero, eleccion)
    assert slots(c).get("quantity") == esperado
    assert "x20" not in str(slots(c).get("brand_model") or "").lower()


def test_total_con_especificacion_y_un_tipo_elegido_pregunta(fresh: Any) -> None:
    # _origen: reverif-new-B2#21 ('40 equipos ONT 4 puertos y STB' + 'ONT': no se sabe cuántas son ONT)
    c = fresh()
    talk(c, "Quiero cotizar 40 equipos ONT 4 puertos y STB, Huawei, no encienden, en Puebla", "ONT")
    assert not leads(c) and slots(c).get("quantity") in (None, "")


# ------------------------------------------------------- reverif-B1-01: 'Es un lote de 2000' como respuesta suelta
@pytest.mark.parametrize("texto", [
    "Es un lote de 2000", "Un lote de 2000", "Tengo un lote de 2000", "Son de 2000", "Pues es de 2000",
    "Serían como de 2000", "Es un lote de 2000 aprox", "Es un lote de 1500",  # _origen: reverif-B1-01
])
def test_lote_de_2000_como_respuesta(texto: str) -> None:
    esperado = 1500 if "1500" in texto else 2000
    assert find_quantity(texto, awaiting=True) == esperado
    assert validate_llm_extraction({"quantity": esperado}, texto) == {"quantity": esperado}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: reverif-B1-01 (controles: el año del lote sigue siendo año)
    ("Es un lote de 2019", None), ("Son de 2018", None), ("Es de 2019", None),
    ("Un lote de 2000, son 300 ONTs", 300), ("Es un lote de 2019, unas 300 ONTs", 300),
])
def test_lote_de_un_ano_sigue_siendo_ano(texto: str, esperado: int | None) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("respuesta", ["Es un lote de 2000", "Son de 2000"])
def test_lote_de_2000_de_punta_a_punta(fresh: Any, respuesta: str) -> None:
    # _origen: reverif-B1-01
    c = fresh()
    r = talk(c, LOT_NO_QTY_LOC, respuesta)[1]
    assert r.folio and leads(c)[0]["quantity"] == 2000


# ------------------------------------------ reverif-B1-04: montos, calles y partes del lote no son la cantidad
@pytest.mark.parametrize("texto", [
    "estamos en Reforma 222 CDMX", "el presupuesto es de 50 mil", "tenemos 50 mil de presupuesto",
    "4 de las ONTs tienen luz roja", "de esas, 4 tienen luz roja",  # _origen: reverif-B1-04
    "Estamos en Reforma 222 Puebla", "solo 4 de las ONTs tienen luz roja", "Te mando 500 de anticipo",
    "Son 500 de descuento",
])
def test_montos_calles_y_partes_no_son_cantidad(texto: str) -> None:
    assert quantity_candidates(texto) == set()
    assert validate_llm_extraction({"quantity": 222}, texto) == {}


@pytest.mark.parametrize("texto,parte,lote", [
    # _origen: reverif-B1-04 (la parte no es candidata; el lote sí)
    ("5 de las 20 no encienden", 5, 20), ("Tengo 40 ONTs, de las cuales 4 no encienden", 4, 40),
    ("Son 40, de esas 4 tienen luz roja", 4, 40), ("4 de las 40 ONTs no encienden", 4, 40),
])
def test_parte_del_lote_no_es_candidata(texto: str, parte: int, lote: int) -> None:
    assert parte not in quantity_candidates(texto) and lote in quantity_candidates(texto)


@pytest.mark.parametrize("texto,esperado", [
    # _origen: reverif-B1-04 (controles que no deben cambiar)
    ("Tengo 200 de los 2 modelos", 200), ("Tengo 200 de las dos marcas", 200), ("200 de las ONTs", 200),
    ("Son 30 de las HG8245H", 30), ("Tengo 30 ONTs en Puebla", 30), ("estamos en Puebla, 30 ONTs", 30),
    ("Me cotizaron 30 ONTs", 30), ("Tengo 50 ONTs, el presupuesto es de 50 mil", 50),
])
def test_controles_de_montos_y_calles(texto: str, esperado: int) -> None:
    assert esperado in quantity_candidates(texto)


@pytest.mark.parametrize("mensaje,extraida", [
    ("Estamos en Reforma 222 CDMX", 222), ("Estamos en Puebla, tenemos 50 mil de presupuesto", 50000),
    ("Estamos en Puebla, de esas, 4 tienen luz roja", 4),  # _origen: reverif-B1-04
])
def test_monto_o_calle_con_modelo_simulado_no_es_cantidad(fresh: Any, mensaje: str, extraida: int) -> None:
    c = fresh(scripted(QUOTE_TURN, data_turn(quantity=extraida, location="Puebla")))
    talk(c, LOT_NO_QTY, mensaje)
    assert not leads(c) and slots(c).get("quantity") in (None, "")


# ------------------------------------------------------------ reverif-B1-05: colas coloquiales de la respuesta
@pytest.mark.parametrize("texto", [
    "Son 40, quedo atento", "40, saludos", "como 40 o así", "40 de momento", "son 40 we",
    "Tengo 40 aquí en el taller",  # _origen: reverif-B1-05
    "Son 40 eh", "40 o así", "Tengo 40 en la sucursal",
])
def test_colas_coloquiales_de_la_cantidad(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) == 40


@pytest.mark.parametrize("texto", [
    # _origen: reverif-B1-05 (controles: referencias y sustantivos siguen sin ser la cantidad)
    "dame 5 minutos", "En 5 te confirmo", "Te marco en 5", "Tengo 3 sucursales", "Solo 2 funcionan",
    "Te lo confirmo en 20 min", "Ahorita no sé, en 10 te digo", "Tengo 2 técnicos", "Llevamos 3 semanas así",
    "Desde hace 2 meses", "Son 3 sucursales", "Las 40 sucursales", "Son 3 técnicos de momento",
    "Tengo 2 sucursales saludos", "Te marco a las 5 o así",
])
def test_colas_coloquiales_controles(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) is None


@pytest.mark.parametrize("kb", ["fab", "llena"])
def test_cola_coloquial_de_punta_a_punta(fresh: Any, kb: str) -> None:
    # _origen: reverif-B1-05
    c = fresh(kb=kb)
    r = talk(c, LOT_NO_QTY_LOC, "Son 40, quedo atento")[1]
    assert r.folio and leads(c)[0]["quantity"] == 40


# ---------------------------------------- reverif-B1-08: corrección con interjección o recuento y otra cláusula
CORRECCIONES_B1_08 = [
    "Una disculpa, son 30. Estamos en Puebla", "Error mío, son 30. Estamos en Puebla", "Uy, son 30. Estamos en Puebla",
    "Ups, son 30. Estamos en Puebla", "Rectifico, son 30. Estamos en Puebla", "Ay no, son 30. Estamos en Puebla",
    "Ah, son 30. Estamos en Puebla", "Ya las conté, son 30. Estamos en Puebla",  # _origen: reverif-B1-08
    "Oye no, son 30. Estamos en Puebla", "Este, son 30. Estamos en Puebla", "Híjole, son 30. Estamos en Puebla",
    "Acabo de contarlas, son 30. Estamos en Puebla", "Ya conté bien y son 30. Estamos en Puebla",
]


@pytest.mark.parametrize("texto", CORRECCIONES_B1_08)
def test_correccion_con_interjeccion_y_otra_clausula(texto: str) -> None:
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("texto", [
    # _origen: reverif-B1-08 (controles: sin corrección o con otra cifra que no es la cantidad)
    "Son 30 ONTs", "son 30", "No, estamos en Puebla", "no, son de 2019", "No, eran 2 de 30",
    "Estamos en Puebla. Son 30 ONTs", "Ah, son las 3. Estamos en Puebla", "Este, tengo 3 sucursales. Estamos en Puebla",
    "Ah, es el modelo 30. Estamos en Puebla", "Oye, son 3 sucursales", "Uy, son 2 meses ya",
])
def test_correccion_con_interjeccion_controles(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", ["Una disculpa, son 30. Estamos en Puebla", "Ups, son 30. Estamos en Puebla",
                                   "Ya las conté, son 30. Estamos en Puebla", "Rectifico, son 30. Estamos en Puebla"])
def test_correccion_con_interjeccion_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: reverif-B1-08 (también con el modelo que extrae la cantidad nueva)
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=20),
                                                 data_turn(quantity=30, location="Puebla"))
    c = fresh(llm)
    r = talk(c, LOT_NO_QTY, "20", texto)[2]
    assert r.folio and leads(c)[0]["quantity"] == 30 and leads(c)[0]["location"] == "Puebla"
    assert "Cantidad: 30" in lead_notice(c)


# ------------------------------------- reverif-new-B1#15: la calle dentro de una corrección no es la cantidad
CALLES = ["Perdón, estamos en Reforma 30, Puebla", "Disculpa, estamos en Insurgentes 500, CDMX",
          "Ah perdón, Reforma 222, CDMX", "Perdón, estamos en Constitución 15, Monterrey",
          "Perdón, estamos en Universidad 100, Puebla"]  # _origen: reverif-new-B1#15


@pytest.mark.parametrize("texto", CALLES + ["Ah, estamos en Reforma 30, Puebla", "Uy, estamos en Reforma 30, Puebla",
                                             "Perdón la demora, estamos en Reforma 30, Puebla"])
def test_calle_en_correccion_no_es_cantidad(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", CALLES[:3])
def test_calle_en_correccion_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: reverif-new-B1#15
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=20), data_turn(location="Puebla"))
    c = fresh(llm)
    r = talk(c, LOT_NO_QTY, "20", texto)[2]
    assert r.folio and leads(c)[0]["quantity"] == 20


# ------------------------------------------------- reverif-B1-09 y B1-13: cajas con 'cada una', '*' y 'entre las dos'
@pytest.mark.parametrize("texto,esperado", [
    ("3 cajas, en cada una vienen 50", 150), ("3 cajas * 50", 150), ("3 cajas por 50", 150),
    ("3 cajas, como 50 en cada una", 150), ("Tengo 3 cajas. En cada caja hay 50", 150),  # _origen: reverif-B1-09
    ("2 cajas con 100 ONTs entre las dos", 100), ("2 cajas con 100 ONTs entre ambas", 100),
    ("2 cajas con 100 ONTs en las dos", 100), ("2 cajas con 100 ONTs repartidas", 100),
    ("2 cajas con 100 ONTs todas juntas", 100), ("Tengo 2 cajas con 100 ONTs entre las 2", 100),
    ("2 cajas que suman 100 ONTs", 100), ("En 2 cajas tengo 100 ONTs", 100), ("2 cajas, son 100 ONTs", 100),
    ("2 cajas, 100 ONTs en ambas", 100),  # _origen: reverif-B1-13
    # controles que no deben cambiar
    ("Tengo 2 OLTs con 16 tarjetas cada una", 2), ("3 cajas de Izzi", 3), ("40 decos en 2 cajas", 40),
    ("4 cajas de 25 ONT", 100), ("son 20 ONTs en 2 cajas", 20), ("Son 2 cajas con 100 ONTs en total", 100),
    ("3 cajas por 500 pesos", 3), ("Son 2 cajas y 3 ONTs sueltas", 2), ("Tengo 2 cajas de decos y 1 ONT", 2),
])
def test_cajas_ronda6(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado
    assert esperado in quantity_candidates(texto) or esperado == find_quantity(texto)


@pytest.mark.parametrize("texto", ["Las dos juntas por favor", "Ambas juntas", "Son 20 entre ambas sucursales"])
def test_entre_ambas_sin_cajas_no_es_total(texto: str) -> None:
    # _origen: reverif-B1-13 (control: 'juntas' o 'entre ambas' solo dicen el total tras los contenedores)
    assert find_quantity(texto) in (None, 20) and find_quantity("Las dos juntas por favor") is None


@pytest.mark.parametrize("respuesta,esperado", [("Son 3 cajas, en cada una vienen 50", 150),
                                                ("En 2 cajas tengo 100 ONTs", 100),
                                                ("Son 2 cajas con 100 ONTs entre las dos", 100)])
def test_cajas_de_punta_a_punta(fresh: Any, respuesta: str, esperado: int) -> None:
    # _origen: reverif-B1-09 y reverif-B1-13
    c = fresh()
    r = talk(c, LOT_NO_QTY_LOC, respuesta)[1]
    assert r.folio and leads(c)[0]["quantity"] == esperado


# --------------------------------------------- reverif-B1-10: un lote que se SUMA no corrige la cantidad en curso
ADITIVOS = ["Perdón, tengo 30 más", "Ah perdón, son 30 más", "Perdón, súmale 30", "Perdón, agrega 30",
            "Perdón, me faltaron 30", "Perdón, faltaron 30"]  # _origen: reverif-B1-10


@pytest.mark.parametrize("texto", ADITIVOS + [
    "Perdón, también tengo 30", "Perdón, también tengo otras 30 ONTs", "Ah perdón, otras 30 ONTs",
    "Disculpa, aparte tengo 30", "Perdón, son treinta más", "Perdón, más 30 ONTs ZTE", "Perdón, agrega 30 al pedido",
    "Perdón, aparte de esas tengo 30", "Perdón, son 20 y otras 30 de otro modelo",
])
def test_cantidad_que_se_suma(texto: str) -> None:
    assert additive_quantity(texto) == 30
    assert not is_correction(texto) and restated_quantity(texto) is None


@pytest.mark.parametrize("texto", [
    # _origen: reverif-B1-10 (controles: aproximaciones, reemplazos explícitos, preguntas y otros sustantivos)
    "Son 30 más o menos", "Más de 100", "Son 30 más bien", "Me equivoqué, también son 30", "Aparte tengo 2 sucursales",
    "También tengo 30 años en esto", "Súmale 30 pesos", "¿Puedo agregar 30 más?", "Faltaron 2 días",
    "Me faltaron 2 datos", "Agrega 2 fotos", "Mándame 30 más tarde", "Son 30 más de lo que dije",
])
def test_cantidad_que_se_suma_controles(texto: str) -> None:
    assert additive_quantity(texto) is None


@pytest.mark.parametrize("texto", ["Me equivoqué, también son 30", "Perdón, son 30", "en vez de 20 son 30"])
def test_reemplazo_explicito_sigue_corrigiendo_ronda6(texto: str) -> None:
    # _origen: reverif-B1-10 (control de test_extraccion_ronda4: el reemplazo explícito corrige)
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("extra", ADITIVOS + ["Perdón, también tengo 30"])
def test_lote_que_se_suma_de_punta_a_punta(fresh: Any, modo: str, extra: str) -> None:
    # _origen: reverif-B1-10. El modelo simulado propone la suma (50): tampoco reemplaza la cantidad.
    llm = None if modo == "local" else scripted(QUOTE_TURN, data_turn(quantity=20), data_turn(quantity=50),
                                                 data_turn(location="Puebla"))
    c = fresh(llm)
    rs = talk(c, LOT_NO_QTY, "20", extra, "Estamos en Puebla")
    assert msg.extra_lot_later(["ONT"]) in rs[2].text and msg.conflicting_values([]) not in rs[2].text
    assert rs[3].folio and leads(c)[0]["quantity"] == 20 and "Cantidad: 20" in lead_notice(c)
    assert msg.extra_lot_later(["ONT"], registered=True) in rs[3].text
    # *cotizar* abre la captura del otro lote con su tipo y su cantidad
    r = talk(c, "cotizar")[0]
    assert r.stage == "capturing" and slots(c).get("equipment_type") == "ONT" and slots(c).get("quantity") == 30


def test_lote_adicional_de_otro_tipo_sigue_igual(fresh: Any) -> None:
    # _origen: reverif-B1-10 (control: el lote de otro tipo sigue el camino de la ronda 5)
    c = fresh()
    rs = talk(c, LOT_NO_QTY, "20", "Perdón, también tengo 30 STB", "Estamos en Puebla")
    assert rs[3].folio and leads(c)[0]["quantity"] == 20
    assert msg.extra_lot_later(["STB"], registered=True) in rs[3].text


def test_faltaron_de_otro_tipo_tras_el_registro_abre_otra_captura(fresh: Any) -> None:
    # _origen: reverif-B1-10 ('Disculpa, faltaron 50 STB' ya no es una cantidad reafirmada: sigue siendo otro lote)
    c = fresh()
    talk(c, "Quiero cotizar 20 ONTs Huawei HG8245H que no encienden, estamos en Puebla")
    r = talk(c, "Disculpa, faltaron 50 STB")[0]
    assert r.stage == "capturing" and slots(c).get("equipment_type") == "STB" and slots(c).get("quantity") == 50
    assert leads(c)[0]["quantity"] == 20


# --------------------------------------------- reverif-B1-11: el precio que cita el cliente no es una cantidad
GUARD = OutputGuardrail(KB, max_chars=4000)


@pytest.mark.parametrize("historial", [
    "Me cotizaron 800", "Mi presupuesto es 800", "Me pidieron 800", "Me ofrecieron 800", "Mi límite es 800",
    "Espero no pasar de 800", "Tengo 800 de presupuesto", "Hola, en otro lado me cotizaron 800",
    "Te ofrezco 800", "Te deposito 800", "Te transfiero 800", "Ofrezco 800",  # _origen: reverif-B1-11
])
@pytest.mark.parametrize("respuesta", ["Nosotros quedaríamos en 800.", "Serían 800 por equipo."])
def test_precio_citado_por_el_cliente_no_exime_al_bot(historial: str, respuesta: str) -> None:
    res = GUARD.check(respuesta, context_text="Cuánto cobran por reparar una ONT", conversation_text=historial)
    assert "precio" in res.rules


@pytest.mark.parametrize("texto,esperado", [
    # _origen: reverif-B1-11 (controles: con unidad, o como respuesta suelta, sigue siendo la cantidad)
    ("Me cotizaron 30 ONTs", 30), ("Me pidieron 30 ONTs", 30), ("Te ofrezco 30 ONTs", 30), ("Son 800", 800),
    ("Tengo 800 ONTs", 800), ("El límite es 50 equipos", 50),
])
def test_precio_citado_controles(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


# ------------------------------------------------- reverif-B1-19: cantidades que parecían modelos
@BOTH_KB
@pytest.mark.parametrize("texto", ["3mil500", "200aprox", "2-3mil", "1k-2k", "2da", "1era", "1ra", "3ro", "40u",
                                   "2mil500", "1era generación", "40uds"])  # _origen: reverif-B1-19
def test_cantidad_pegada_no_es_modelo(kb: KnowledgeBase, texto: str) -> None:
    assert not looks_like_brand_model(texto, kb)
    assert extract_model_tokens(texto) == []
    assert "brand_model" not in deterministic_extract(texto, kb, "brand_model")


@BOTH_KB
@pytest.mark.parametrize("texto", ["HG8245H", "F660", "MA5800-X7", "C320", "EC6108V9", "ZTE F670L", "AN5516-01",
                                   "HG8546M", "X200", "Huawei X200"])
def test_modelos_reales_siguen_siendo_modelo(kb: KnowledgeBase, texto: str) -> None:
    # _origen: reverif-B1-19 (controles)
    assert looks_like_brand_model(texto, kb) and extract_model_tokens(texto)


@pytest.mark.parametrize("respuesta", ["3mil500", "2-3mil", "200aprox", "2da"])
def test_cantidad_como_modelo_de_punta_a_punta(fresh: Any, respuesta: str) -> None:
    # _origen: reverif-B1-19 (la respuesta a la marca y modelo no registra una cantidad como modelo)
    c = fresh()
    r = talk(c, "Quiero cotizar 40 ONT que no encienden, estamos en Puebla, Puebla", respuesta)[1]
    assert r.stage == "capturing" and not leads(c) and slots(c).get("brand_model") in (None, "")


# ------------------------------------ reverif-B2-03 y reverif-B2-19: 'Son 30, ups', 'Son 30, ya las conté bien'
@pytest.mark.parametrize("texto", ["Son 30, ups", "Son 30, ya las conté bien", "Son 30 ya bien contadas",
                                   "Eran 30, ya las conté"])  # _origen: reverif-B2-03
def test_correccion_con_ups_o_recuento_al_final(texto: str) -> None:
    assert is_correction(texto) and correction_quantity(texto) == 30


@pytest.mark.parametrize("texto", ["son 30 muy bien", "Son 30 jaja", "Son 30 eh", "Son 30 en total"])
def test_correccion_con_ups_controles(texto: str) -> None:
    # _origen: reverif-B2-19 (controles: una risa o 'eh' no vuelven corrección la cifra; el bot pide confirmar)
    assert not is_correction(texto)


@pytest.mark.parametrize("texto", ["Son 30, ups", "Son 30, ya las conté bien"])
def test_correccion_con_ups_de_punta_a_punta(fresh: Any, texto: str) -> None:
    # _origen: reverif-B2-03
    c = fresh()
    r = talk(c, LOT_NO_QTY, "20", texto, "Puebla, Puebla")[3]
    assert r.folio and leads(c)[0]["quantity"] == 30


@pytest.mark.parametrize("texto", ["Son 30 jaja", "Son 30 eh"])
def test_cifra_con_risa_pide_confirmar(fresh: Any, texto: str) -> None:
    # _origen: reverif-B2-19 (antes respondía 'No identifiqué…'; ahora es un dato distinto que se pide confirmar)
    c = fresh()
    r = talk(c, LOT_NO_QTY, "20", texto)[2]
    assert msg.not_identified() not in r.text and "Veo un dato distinto" in r.text
    assert slots(c).get("quantity") == 20
