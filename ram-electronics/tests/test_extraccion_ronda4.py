"""Extracción determinista, cuarta ronda: cantidades, correcciones, ubicación, marca y modelo y síntomas que la
re-verificación, las cacerías de la ronda 4 y la revisión del README encontraron todavía fallando.

Cubre B1-01 (NF14), B1-02 (NF15), B1-03 (NF16), B1-04 (NF17), B1-05 (NF18), B1-06 (NF19), B1-07 (NF21), B1-08
(NV3-5), B1-09 (HU3-7), B1-10 a B1-20 y las discrepancias 1 y 9 del README de la ronda 3. Cada bloque trae el caso
original, variantes cercanas y casos que NO deben cambiar. Las pruebas de punta a punta usan el modo sin modelo (KB
local) o un modelo simulado.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract, looks_like_brand_model, validate_llm_extraction
from app.llm import FakeLLM
from app.textnorm import (clause_windows, extract_model_tokens, find_location, find_quantity, number_phrases,
                          quantity_candidates, restated_quantity)
from tests.conftest import KB_PATH, agent_turn, fixed_llm

WHO = "5215550000004"
KB = KnowledgeBase(copy.deepcopy(json.loads(KB_PATH.read_text(encoding="utf-8"))), KB_PATH)
LOT_NO_QTY = "Quiero cotizar ONTs Huawei HG8245H que no encienden"
LOT_NO_LOC = "Quiero cotizar 30 ONTs Huawei HG8245H que no encienden"
LOT_NO_SYMPTOM = "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla"


def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def only_lead(c: Any) -> dict[str, Any]:
    leads = c.db.list_leads()
    assert len(leads) == 1, leads
    return leads[0]


def lead_notice(c: Any) -> str:
    return (c.settings.notifications_dir / "lead_RAM-000001.md").read_text(encoding="utf-8")


def switchable_llm(first: Any) -> tuple[FakeLLM, dict[str, Any]]:
    """Modelo simulado cuyo turno se cambia entre mensajes (state['turn'])."""
    state = {"turn": first}
    return FakeLLM(lambda system, user, schema: state["turn"]), state


# --------------------------------------------------------------- B1-01 (NF14): 'El lote es de 2000' como respuesta
@pytest.mark.parametrize("texto", ["El lote es de 2000", "Es de 2000", "Como de 2000", "De 2000", "Sería de 2000"])
def test_lote_es_de_2000_como_respuesta(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) == 2000
    assert validate_llm_extraction({"quantity": 2000}, texto) == {"quantity": 2000}


@pytest.mark.parametrize("texto", ["Es de 2019", "Son del 2019", "desde 2018", "Es modelo 2020", "del año 2019",
                                   "El lote es de 2019", "Como de 2018"])
def test_ano_suelto_sigue_sin_ser_cantidad(texto: str) -> None:
    assert find_quantity(texto) is None
    assert find_quantity(texto, awaiting=True) is None


def test_lote_es_de_2000_de_punta_a_punta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden, estamos en Puebla", "El lote es de 2000")[1]
    assert r.folio and only_lead(c)["quantity"] == 2000


# ------------------------------------------------- B1-12: el año de un lote ('un lote de 2019') no es la cantidad
@pytest.mark.parametrize("texto,esperado", [
    ("Es un lote de 2019, unas 300 ONTs", 300), ("Tenemos un lote de 2018 con 40 ONTs", 40),
    ("un lote de 2019 de 300 decos", 300),
])
def test_ano_del_lote_no_desplaza_la_cantidad(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado
    assert find_quantity(texto, awaiting=True) == esperado
    assert 2019 not in quantity_candidates(texto) and 2018 not in quantity_candidates(texto)


@pytest.mark.parametrize("texto", ["un lote de 2000 ONTs", "Es un pedido de 2000 decos", "lote de 2,000 equipos"])
def test_lote_de_2000_con_unidad_sigue_siendo_cantidad(texto: str) -> None:
    assert find_quantity(texto) == 2000


def test_lote_de_2019_sin_cantidad_no_registra_el_ano(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H de un lote de 2019 que no encienden, estamos en Puebla")[0]
    assert not r.folio and not c.db.list_leads()
    assert "cantidad" in r.text.lower()


def test_ano_del_lote_y_cantidad_como_respuesta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden, estamos en Puebla",
             "Es un lote de 2018, son 40")[1]
    assert r.folio and only_lead(c)["quantity"] == 40


# -------------------------------------------------------- B1-02 (NF15): jerga en mayúsculas después de la marca
@pytest.mark.parametrize("palabra", ["URGEEE", "ASAP", "PLIS", "PLISSS", "HELP", "RESET", "LOOP", "BOOT", "FLASH",
                                     "FULL", "STOCK", "MODEL"])
def test_jerga_en_mayusculas_no_es_modelo(palabra: str) -> None:
    texto = f"Necesito cotizar 30 ONTs Huawei {palabra}, no encienden, estamos en Puebla"
    assert extract_model_tokens(texto) == []
    assert "brand_model" not in deterministic_extract(texto, KB, None)


@pytest.mark.parametrize("modelo", ["GPBD", "GTGO", "SCXN", "MPLA", "PRAM", "HG8245H"])
def test_siglas_reales_despues_de_la_marca_se_conservan(modelo: str) -> None:
    assert extract_model_tokens(f"Tengo 30 tarjetas Huawei {modelo} dañadas") == [modelo]


@pytest.mark.parametrize("texto", ["Huawei ASAP", "Huawei", "ZTE URGEEE"])
def test_marca_y_jerga_no_son_ubicacion(texto: str) -> None:
    assert "location" not in deterministic_extract(texto, KB, "location")


def test_jerga_de_punta_a_punta_no_se_anuncia_como_modelo(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Necesito cotizar 30 ONTs Huawei URGEEE, no encienden, estamos en Puebla")[0]
    assert "URGEEE" not in r.text and not r.folio and "marca y modelo" in r.text.lower()


# ----------------------------------------------------- B1-03 (NF16): calle sin coma, 'No.' y firmas al final
@pytest.mark.parametrize("texto,esperado", [
    ("Morelos 45 Toluca", "Toluca, Estado de México"), ("Hidalgo 200 Puebla", "Puebla"),
    ("Estamos en Morelos 45 Toluca", "Toluca, Estado de México"), ("Juárez No. 120, Puebla", "Puebla"),
    ("Morelos Núm. 45, Toluca", "Toluca, Estado de México"), ("Juárez NUM 120, Puebla", "Puebla"),
])
def test_calle_con_numero_sin_coma_o_abreviado(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto", ["Saludos, Juan Hidalgo", "Gracias. Juan Hidalgo", "Saludos, Pedro Guerrero",
                                   "Muchas gracias, Laura León", "Quedo atento, Ing. Juan Morelos",
                                   "Cordialmente, Ana Guerrero"])
def test_firma_no_es_la_ubicacion(texto: str) -> None:
    assert find_location(texto) is None


@pytest.mark.parametrize("texto,esperado", [
    ("Gracias, Puebla", "Puebla"), ("Saludos desde Monterrey", "Monterrey, Nuevo León"),
    ("Hidalgo #200, Pachuca", "Pachuca, Hidalgo"), ("Estamos en Puebla 40", "Puebla"),
    ("Ciudad Juárez", "Ciudad Juárez, Chihuahua"), ("Estamos en Morelos", "Morelos"),
])
def test_ubicaciones_cercanas_no_cambian(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("firma", ["Saludos, Juan Hidalgo", "Muchas gracias, Laura León", "Saludos, Pedro Guerrero"])
def test_firma_al_final_del_primer_mensaje_no_registra(make_container: Any, firma: str) -> None:
    c = make_container()
    r = talk(c, f"{LOT_NO_LOC}. {firma}")[0]
    assert not r.folio and not c.db.list_leads() and "ciudad y estado" in r.text.lower()


def test_calle_sin_coma_de_punta_a_punta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, LOT_NO_LOC, "Morelos 45 Toluca")[1]
    assert r.folio and only_lead(c)["location"] == "Toluca, Estado de México"


# --------------------------------------------- Discrepancia 9: 'Estamos en Morelos 45' es una calle sin ciudad
@pytest.mark.parametrize("texto", ["Estamos en Morelos 45", "Estamos en Hidalgo 15", "Calle Morelos 45",
                                   "Av. Juárez 120"])
def test_calle_de_procer_sin_ciudad_no_es_la_ubicacion(texto: str) -> None:
    assert find_location(texto) is None


def test_calle_sin_ciudad_de_punta_a_punta_pregunta(make_container: Any) -> None:
    c = make_container()
    r1, r2 = talk(c, LOT_NO_LOC, "Estamos en Morelos 45")
    assert not r2.folio and not c.db.list_leads()
    r3 = talk(c, "Toluca")[0]
    assert r3.folio and only_lead(c)["location"] == "Toluca, Estado de México"


# ------------------------------------------------------------ B1-14: la presentación no cruza la puntuación
@pytest.mark.parametrize("texto,esperado", [
    ("Soy Ana, Guadalajara", "Guadalajara, Jalisco"), ("Me llamo Pedro, Toluca", "Toluca, Estado de México"),
    ("Soy Juan Pérez, Monterrey", "Monterrey, Nuevo León"), ("Lic. Ana Gómez, Mérida, Yucatán", "Mérida, Yucatán"),
    ("Soy Luis de Telecable, Puebla", "Puebla"),
])
def test_presentacion_y_ciudad_separadas_por_coma(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto", ["Hola, soy Juan Hidalgo de Telecable", "Mi nombre es Carlos Guerrero",
                                   "Hola soy Laura León", "Buen día, le escribe Ana Guerrero"])
def test_apellido_con_nombre_de_lugar_sigue_sin_ser_ubicacion(texto: str) -> None:
    assert find_location(texto) is None


@pytest.mark.parametrize("respuesta,esperado", [
    ("Me llamo Pedro, Toluca", "Toluca, Estado de México"), ("Soy Luis de Telecable, Puebla", "Puebla"),
])
def test_presentacion_y_ciudad_de_punta_a_punta(make_container: Any, respuesta: str, esperado: str) -> None:
    c = make_container()
    r = talk(c, LOT_NO_LOC, respuesta)[1]
    assert r.folio and only_lead(c)["location"] == esperado


# --------------------------------------------- Discrepancia 1: 'Soy Juan Pérez' como respuesta a la ciudad
@pytest.mark.parametrize("texto", ["Soy Juan Pérez", "Me llamo Juan Pérez", "Mi nombre es Ana López",
                                   "Atentamente Juan Pérez", "Soy Juan Pérez, de Telecable"])
def test_presentacion_sola_no_es_la_ubicacion(texto: str) -> None:
    assert "location" not in deterministic_extract(texto, KB, "location")


@pytest.mark.parametrize("texto,esperado", [("Soy de Puebla", "Puebla"), ("Soy Juan, de Puebla", "Puebla"),
                                            ("Tlaquepaque", "Tlaquepaque, Jalisco")])
def test_respuestas_de_ubicacion_reales_no_cambian(texto: str, esperado: str) -> None:
    assert deterministic_extract(texto, KB, "location") == {"location": esperado}


def test_soy_juan_perez_de_punta_a_punta_no_registra(make_container: Any) -> None:
    c = make_container()
    r = talk(c, LOT_NO_LOC, "Soy Juan Pérez")[1]
    assert not r.folio and not c.db.list_leads()


# --------------------------------------------------------- B1-04 (NF17): direcciones, precios y partitivos
@pytest.mark.parametrize("texto", [
    "estamos en Reforma 222, CDMX", "estamos en Insurgentes 1500, CDMX", "nos cobran 350 por equipo",
    "nos cobraban 500 por pieza", "nos cobraban 500 varos", "nos cobraban 300 c/u", "tenemos un presupuesto de 50 mil",
    "en otro lado nos dijeron que 1,500 cada una", "4 de ellas tienen la luz roja",
])
def test_numero_que_no_es_cantidad_no_es_candidato(texto: str) -> None:
    assert quantity_candidates(texto) == set()
    assert find_quantity(texto, awaiting=True) is None


@pytest.mark.parametrize("texto,esperado", [
    ("Tengo 300 ONTs, nos cobraban 500 por pieza", 300), ("me cotizaron 30 ONTs", 30),
    ("Son 4 cajas de 25 ONTs", 100), ("Estamos en Reforma 222, CDMX, son 40 ONTs", 40),
])
def test_cantidad_junto_a_precio_o_direccion_se_conserva(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


@pytest.mark.parametrize("extra,falso", [
    ("estamos en Reforma 222, CDMX", 222), ("estamos en Puebla, nos cobran 350 por equipo", 350),
    ("estamos en Puebla, tenemos un presupuesto de 50 mil", 50000),
    ("estamos en Puebla, 4 de ellas tienen la luz roja", 4),
])
def test_modelo_simulado_no_registra_precio_ni_direccion(make_container: Any, extra: str, falso: int) -> None:
    turn = agent_turn("Gracias, lo anoto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                      brand_model="ZTE F660", symptoms="no encienden", quantity=falso, location="Puebla")
    c = make_container(llm=fixed_llm(turn))
    r = c.agent.handle_message(WHO, f"Quiero cotizar ONTs ZTE F660 que no encienden, {extra}")
    assert not r.folio and not c.db.list_leads()


# ---------------------------------------------- B1-11: el precio que menciona el cliente no exenta la cifra
def _guard() -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(copy.deepcopy(json.loads(KB_PATH.read_text(encoding="utf-8"))), KB_PATH),
                           max_chars=4000)


@pytest.mark.parametrize("historial", ["En otro lado me dijeron 800", "El técnico anterior me dijo que 800",
                                       "Allá nos la dejaban como en 800", "Nos cobran 800 por equipo"])
@pytest.mark.parametrize("respuesta", ["Nosotros quedaríamos en 800.", "Serían 800.", "Andaría por los 800."])
def test_precio_del_cliente_no_exenta_la_regla_de_precio(historial: str, respuesta: str) -> None:
    r = _guard().check(respuesta, context_text="Cuanto cobran por reparar una ONT", conversation_text=historial)
    assert "precio" in r.rules


@pytest.mark.parametrize("historial", ["Tengo 800 ONTs", "Ahorita tengo 800", "Son 800", "800"])
def test_cantidad_del_cliente_sigue_exenta(historial: str) -> None:
    assert find_quantity(historial, awaiting=True) == 800
    r = _guard().check("Anoté 800 ONTs para tu cotización.", context_text="ok", conversation_text=historial)
    assert "precio" not in r.rules


def test_precio_del_cliente_no_llega_como_cotizacion(make_container: Any) -> None:
    turns = iter([agent_turn("Hola, con gusto te ayudo. ¿Qué equipo quieres reparar?", "otro"),
                  agent_turn("Nosotros quedaríamos en 800.", "pregunta_precio")])
    c = make_container(llm=FakeLLM(lambda system, user, schema: next(turns)))
    r = talk(c, "Hola, en otro lado me dijeron 800", "Cuanto cobran por reparar una ONT")[1]
    assert "800" not in r.text and "precio" in r.guardrail_rules


# --------------------------------------------------- B1-05 (NF18): cantidad suelta con una cola coloquial
@pytest.mark.parametrize("texto", ["Tenemos 40 en bodega", "40 jaja", "son 40 la neta",
                                   "Son unas 40, luego te mando más", "Unas 40, ahí te encargo", "40 en bodega",
                                   "Son 40 en este lote"])
def test_cantidad_con_cola_coloquial(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) == 40
    assert deterministic_extract(texto, KB, "quantity") == {"quantity": 40}


@pytest.mark.parametrize("texto", ["dame 5 minutos", "En 5 te confirmo", "Te marco en 5", "Tengo 3 sucursales",
                                   "Le pregunto a mi jefe y en 20 te digo", "2 de ellas sí prenden",
                                   "Solo 2 funcionan"])
def test_numero_suelto_que_no_es_cantidad_no_cambia(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) is None


@pytest.mark.parametrize("respuesta", ["Tenemos 40 en bodega", "son 40 la neta", "Unas 40, ahí te encargo"])
def test_cola_coloquial_de_punta_a_punta(make_container: Any, respuesta: str) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden, estamos en Puebla", respuesta)[1]
    assert r.folio and only_lead(c)["quantity"] == 40


# ------------------------------------- B1-06 (NF19), B1-15 y discrepancia 9: la respuesta a la falla
@pytest.mark.parametrize("texto", [
    "Ahí van las fotos", "Perdón, se me pasó", "Disculpa, andaba ocupado", "Estoy con un cliente",
    "Perdón no había visto el mensaje", "Lo tengo que checar", "Lo veo con el ingeniero", "Sorry, andaba ocupado",
    "Ahorita estoy fuera de la oficina", "No estoy en la oficina", "En las fotos se ve", "Mira, te mando unas fotos",
    "varias cosas", "lo normal", "lo de siempre", "de todo un poco",
])
def test_respuesta_sin_falla_no_es_sintoma(texto: str) -> None:
    assert "symptoms" not in deterministic_extract(texto, KB, "symptoms")


@pytest.mark.parametrize("texto,esperado", [
    ("La luz PON parpadea, el técnico te explica mejor", "La luz PON parpadea"),
    ("Se queda en el logo, ahorita te mando fotos", "Se queda en el logo"),
    ("Disculpa, andaba ocupado. Se reinician solas", "Se reinician solas"),
])
def test_sintoma_con_una_clausula_evasiva_se_conserva(texto: str, esperado: str) -> None:
    assert deterministic_extract(texto, KB, "symptoms") == {"symptoms": esperado}


@pytest.mark.parametrize("texto", ["Están rotas", "Estoy teniendo cortes", "Se calientan mucho", "Pantalla negra",
                                   "fallas varias", "Tienen la luz LOS en rojo", "No encienden"])
def test_sintomas_reales_no_cambian(texto: str) -> None:
    assert deterministic_extract(texto, KB, "symptoms") == {"symptoms": texto}


@pytest.mark.parametrize("respuesta", ["Disculpa, andaba ocupado", "Ahí van las fotos", "Lo veo con el ingeniero",
                                       "varias cosas"])
def test_respuesta_sin_falla_de_punta_a_punta_no_registra(make_container: Any, respuesta: str) -> None:
    c = make_container()
    r = talk(c, LOT_NO_SYMPTOM, respuesta)[1]
    assert not r.folio and not c.db.list_leads()


def test_sintoma_con_evasiva_de_punta_a_punta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, LOT_NO_SYMPTOM, "La luz PON parpadea, el técnico te explica mejor")[1]
    assert r.folio and only_lead(c)["symptoms"] == "La luz PON parpadea"


# -------------------------------------------------------------- B1-07 (NF21): municipio + estado sin coma
@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en Hidalgo Michoacán", "Hidalgo, Michoacán"), ("Somos de Guerrero Coahuila", "Guerrero, Coahuila"),
    ("Estamos en Morelos Zacatecas", "Morelos, Zacatecas"),
])
def test_municipio_y_estado_sin_coma(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [("Puebla Tlaxcala y Veracruz", "Puebla"), ("Estamos en Hidalgo", "Hidalgo"),
                                            ("Zapopan Jalisco", "Zapopan, Jalisco")])
def test_listas_de_estados_y_ciudades_no_cambian(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


# ------------------------------------------- B1-08 (NV3-5): corrección de cantidad seguida de otra oración
@pytest.mark.parametrize("texto", [
    "Perdón, son 30. Estamos en Puebla", "Serían 30, en Puebla", "Me equivoqué, son 30. Estamos en Puebla",
    "No, son 30. Estamos en Puebla", "Corrijo: son 30, estamos en Puebla", "Perdón, eran 30. Somos de Puebla",
    "Espera, son 30", "Ah no espera, son 30", "Fueron 30",
])
def test_correccion_con_otra_clausula(texto: str) -> None:
    assert restated_quantity(texto) == 30


def test_ventanas_de_clausulas() -> None:
    assert clause_windows("Perdón, son 30. Estamos en Puebla") == [
        "Perdón", "Perdón, son 30", "son 30", "son 30. Estamos en Puebla", "Estamos en Puebla"]
    assert clause_windows("son 30") == [] and clause_windows("x, " * 200) == []


@pytest.mark.parametrize("texto", ["Son 30 ONTs", "son 30", "No, estamos en Puebla", "no, son de 2019",
                                   "No, eran 2 de 30", "Estamos en Puebla. Son 30 ONTs"])
def test_no_es_correccion_de_cantidad_ronda4(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("correccion", ["Perdón, son 30. Estamos en Puebla", "Me equivoqué, son 30. Estamos en Puebla",
                                        "Espera, son 30. Estamos en Puebla"])
def test_correccion_y_ubicacion_de_punta_a_punta(make_container: Any, correccion: str) -> None:
    c = make_container()
    r = talk(c, LOT_NO_QTY, "20", correccion)[2]
    assert r.folio and only_lead(c)["quantity"] == 30 and only_lead(c)["location"] == "Puebla"
    assert "Cantidad: 30" in lead_notice(c)


# --------------------------------------- B1-09 (HU3-7) y B1-13: cajas con 'cada una', 'x' y 'en total'
@pytest.mark.parametrize("texto,esperado", [
    ("3 cajas, cada una con 50", 150), ("Tengo 3 cajas. Cada una tiene 50 ONTs", 150), ("3 cajas x 50", 150),
    ("Son 3 cajas, en total 150 ONTs", 150), ("2 cajas con 20 ONTs en total", 20),
    ("Son 2 cajas con 100 ONTs en total", 100), ("3 cajas con 150 ONTs entre todas", 150),
    ("2 cajas, una de 30 y otra de 20", 50), ("3 cajas: una de 10, otra de 20 y otra de 30", 60),
])
def test_cajas_distributivo_total_y_enumeracion(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado
    assert esperado in quantity_candidates(texto)


@pytest.mark.parametrize("texto,esperado", [
    ("Tengo 2 OLTs con 16 tarjetas cada una", 2), ("3 cajas de Izzi", 3), ("40 decos en 2 cajas", 40),
    ("4 cajas de 25 ONT", 100), ("son 20 ONTs en 2 cajas", 20),
])
def test_cajas_que_no_cambian(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


@pytest.mark.parametrize("extraida,esperado", [(150, 150), (3, 150)])
def test_cajas_cada_una_con_modelo_simulado(make_container: Any, extraida: int, esperado: int) -> None:
    turn = agent_turn("Gracias, lo anoto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                      brand_model="Huawei HG8245H", symptoms="no encienden", quantity=extraida, location="Puebla")
    c = make_container(llm=fixed_llm(turn))
    r = c.agent.handle_message(WHO, "Quiero cotizar ONTs Huawei HG8245H que no encienden, son 3 cajas, cada una "
                                    "con 50, estamos en Puebla")
    assert r.folio and only_lead(c)["quantity"] == esperado


@pytest.mark.parametrize("extraida", [100, 200])
def test_cajas_en_total_con_modelo_simulado(make_container: Any, extraida: int) -> None:
    turn = agent_turn("Gracias, lo anoto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                      brand_model="Huawei HG8245H", symptoms="no encienden", quantity=extraida, location="Puebla")
    c = make_container(llm=fixed_llm(turn))
    r = c.agent.handle_message(WHO, "Quiero cotizar ONTs Huawei HG8245H que no encienden, son 2 cajas con 100 ONTs "
                                    "en total, estamos en Puebla")
    assert r.folio and only_lead(c)["quantity"] == 100


def test_cajas_en_total_de_punta_a_punta_sin_modelo(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden, son 2 cajas con 100 ONTs en total, estamos en "
                "Puebla")[0]
    assert r.folio and only_lead(c)["quantity"] == 100


# ---------------------------------------- B1-10: un lote adicional no corrige la cantidad del lote en curso
@pytest.mark.parametrize("texto", [
    "Perdón, también tengo otras 30 ONTs", "Ah perdón, otras 30 ONTs", "Perdón, también tengo 30",
    "Ah, perdón, además tengo 30 decos", "No, también hay 30 STB", "Perdón, igual tengo 50 STB",
    "Perdón, y otras 30 ONTs ZTE", "Disculpa, aparte tengo 30",
])
def test_lote_adicional_no_es_cantidad_reafirmada(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("texto", ["Me equivoqué, también son 30", "Perdón, son 30", "en vez de 20 son 30"])
def test_reemplazo_explicito_sigue_corrigiendo(texto: str) -> None:
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("extra", ["Perdón, también tengo otras 30 ONTs", "Ah perdón, otras 30 ONTs",
                                   "Perdón, también tengo 30"])
def test_lote_adicional_durante_la_captura_conserva_la_cantidad(make_container: Any, extra: str) -> None:
    c = make_container()
    talk(c, LOT_NO_QTY, "20", extra)
    r = talk(c, "Estamos en Puebla")[0]
    assert r.folio and only_lead(c)["quantity"] == 20


@pytest.mark.parametrize("extra,tipo", [
    ("Perdón, también tengo 30 STB", "STB"), ("Ah, perdón, además tengo 30 decos", "STB"),
    ("No, también hay 30 STB", "STB"), ("Ah perdón, otras 30 ONTs", "ONT"),
])
def test_lote_adicional_tras_el_registro_abre_otra_captura(make_container: Any, extra: str, tipo: str) -> None:
    c = make_container()
    talk(c, "Quiero cotizar 20 ONTs Huawei HG8245H que no encienden, estamos en Puebla")
    r = talk(c, extra)[0]
    assert r.stage == "capturing" and "no puedo modificarla" not in r.text
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.slots.get("equipment_type") == tipo and conv.slots.get("quantity") == 30
    assert only_lead(c)["quantity"] == 20


def test_cambio_de_cantidad_tras_el_registro_sigue_sin_aplicarse(make_container: Any) -> None:
    c = make_container()
    talk(c, "Quiero cotizar 20 ONTs Huawei HG8245H que no encienden, estamos en Puebla")
    r = talk(c, "Perdón, son 30")[0]
    assert "no puedo modificarla" in r.text and only_lead(c)["quantity"] == 20


# ------------------------------------- B1-16: la cantidad de otro tipo de equipo no reemplaza la del lote
@pytest.mark.parametrize("extra", ["Perdón, igual tengo 50 STB", "Disculpa, se me olvidaba, son 50 STB",
                                   "Perdón, es que se me pasó, hay 20 OLT"])
def test_cantidad_de_otro_tipo_durante_la_captura(make_container: Any, extra: str) -> None:
    c = make_container()
    talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden", extra)
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.slots.get("equipment_type") == "ONT" and conv.slots.get("quantity") == 200


def test_otro_tipo_tras_el_registro_abre_otra_captura(make_container: Any) -> None:
    c = make_container()
    talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden, estamos en Monterrey")
    r = talk(c, "Perdón, igual tengo 50 STB")[0]
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert r.stage == "capturing" and conv.slots.get("equipment_type") == "STB" and conv.slots.get("quantity") == 50
    assert only_lead(c)["quantity"] == 200


def test_misma_cantidad_de_otro_tipo_no_cambia_la_correccion_del_mismo_tipo(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden", "20", "Perdón, son 30 ONTs", "Puebla")[3]
    assert r.folio and only_lead(c)["quantity"] == 30


# ------------------------------------------------- B1-17: corrección de modelo que nombra el modelo anterior
@pytest.mark.parametrize("correccion", ["no es F660, es F670L", "son F670L, no F660", "perdón, no son F660, son F670L",
                                        "en vez del F660 es el F670L"])
def test_correccion_de_modelo_con_el_anterior_negado(correccion: str) -> None:
    assert deterministic_extract(correccion, KB, None).get("brand_model") == "ZTE F670L"


def test_negacion_que_no_es_del_modelo_no_cambia() -> None:
    assert deterministic_extract("No sé el modelo", KB, "brand_model") == {"brand_model":
                                                                            "sin modelo (el cliente no lo sabe)"}
    assert deterministic_extract("no es Huawei, es ZTE F660", KB, None).get("brand_model") == "ZTE F660"
    assert deterministic_extract("Las ZTE F660 no encienden", KB, None).get("brand_model") == "ZTE F660"


def test_modelo_negado_no_valida_la_extraccion_del_modelo() -> None:
    texto = "no es F660, es F670L"
    assert validate_llm_extraction({"brand_model": "ZTE F660"}, texto, KB) == {}
    assert validate_llm_extraction({"brand_model": "F670L"}, texto, KB) == {"brand_model": "F670L"}


@pytest.mark.parametrize("correccion", ["no es F660, es F670L", "son F670L, no F660", "perdón, no son F660, son F670L"])
def test_correccion_de_modelo_de_punta_a_punta(make_container: Any, filled_kb_path: Path, correccion: str) -> None:
    c = make_container(kb_path=filled_kb_path)
    r = talk(c, "quiero cotizar 30 ONT ZTE F660 que no encienden", correccion)[1]
    assert "ya lo tengo registrado" not in r.text and "F670L" in r.text
    r = talk(c, "Saltillo, Coahuila")[0]
    assert r.folio and only_lead(c)["brand_model"] == "ZTE F670L" and not only_lead(c)["model_confirmed"]
    aviso = lead_notice(c)
    assert "«ZTE F670L»" in aviso and "CONFIRMADO en la base" not in aviso


def test_correccion_de_modelo_con_modelo_simulado(make_container: Any, filled_kb_path: Path) -> None:
    llm, state = switchable_llm(agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                                           brand_model="ZTE F660", quantity=30, symptoms="no encienden"))
    c = make_container(llm=llm, kb_path=filled_kb_path)
    talk(c, "quiero cotizar 30 ONT ZTE F660 que no encienden")
    state["turn"] = agent_turn("Gracias, corrijo el modelo.", intent="dar_datos", brand_model="ZTE F670L")
    r = talk(c, "son F670L, no F660")[0]
    assert "ya lo tengo registrado" not in r.text
    state["turn"] = agent_turn("Gracias.", intent="dar_datos", location="Saltillo, Coahuila")
    r = talk(c, "Saltillo, Coahuila")[0]
    assert r.folio and only_lead(c)["brand_model"] == "ZTE F670L"


# ---------------------------------------------------------- B1-18: una corrida enorme de dígitos no rompe nada
@pytest.mark.parametrize("digitos", [16, 309, 310, 400, 1900])
def test_corrida_de_digitos_no_lanza(digitos: int) -> None:
    texto = f"Mi número de serie es {'7' * digitos}"
    number_phrases(texto)
    assert find_quantity(texto) is None and find_quantity(texto, awaiting=True) is None
    quantity_candidates(texto)
    deterministic_extract(texto, KB, None)
    deterministic_extract(texto, KB, "quantity")


@pytest.mark.parametrize("texto,esperado", [("1.5 ONTs", None), ("Son 2,000 ONTs", 2000),
                                            ("Tengo 999999999999999 ONTs", None)])
def test_cantidades_con_separador_no_cambian(texto: str, esperado: int | None) -> None:
    assert find_quantity(texto) == esperado


def test_corrida_de_digitos_no_bloquea_la_captura(make_container: Any) -> None:
    c = make_container()
    r1, r2 = talk(c, f"Mi número de serie es {'7' * 400}", "quiero cotizar")
    assert "No pude procesar" not in r1.text and "No pude procesar" not in r2.text
    assert r2.stage == "capturing"


# ------------------------------------------------------------------- B1-19: '2mil' suelto no es marca y modelo
@pytest.mark.parametrize("texto", ["2mil", "2 mil", "2k", "300pzs", "2000"])
def test_cantidad_suelta_no_es_modelo(texto: str) -> None:
    assert "brand_model" not in deterministic_extract(texto, KB, "brand_model")
    assert not looks_like_brand_model(texto, KB)


@pytest.mark.parametrize("texto,esperado", [("HG8245H", "Huawei HG8245H"), ("F660", "ZTE F660"),
                                            ("No sé", "sin modelo (el cliente no lo sabe)")])
def test_respuestas_de_modelo_reales_no_cambian(texto: str, esperado: str) -> None:
    assert deterministic_extract(texto, KB, "brand_model") == {"brand_model": esperado}


def test_2mil_como_respuesta_al_modelo_no_registra(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar 40 ONT que no encienden, estamos en Puebla, Puebla", "2mil")[1]
    assert not r.folio and not c.db.list_leads() and "marca y modelo" in r.text.lower()


# ---------------------------------------- B1-20: la ubicación que el modelo saca de una pregunta se descarta
@pytest.mark.parametrize("texto,ubicacion", [("¿Ustedes están en Puebla?", "Puebla"),
                                             ("¿Tienen sucursal en Monterrey?", "Monterrey"),
                                             ("¿Ustedes están en Puebla? ¿la garantía es de 6 meses?", "Puebla")])
def test_ubicacion_de_una_pregunta_no_se_valida(texto: str, ubicacion: str) -> None:
    assert validate_llm_extraction({"location": ubicacion}, texto, KB) == {}


@pytest.mark.parametrize("texto,ubicacion", [("Estamos en Puebla, ¿recogen?", "Puebla"), ("Puebla", "Puebla"),
                                             ("Somos de Monterrey", "Monterrey")])
def test_ubicacion_afirmada_sigue_validandose(texto: str, ubicacion: str) -> None:
    assert validate_llm_extraction({"location": ubicacion}, texto, KB) == {"location": ubicacion}


@pytest.mark.parametrize("intent", ["pregunta_ubicacion", "otro", "pregunta_envio"])
def test_ubicacion_de_una_pregunta_no_registra_el_lead(make_container: Any, intent: str) -> None:
    llm, state = switchable_llm(agent_turn("Con gusto.", intent="dar_datos", wants_quote=True))
    c = make_container(llm=llm)
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden")
    state["turn"] = agent_turn("Tenemos recepción en Ciudad de México.", intent=intent, location="Puebla")
    r1, r2 = talk(c, "¿Ustedes están en Puebla?", "¿Ustedes están en Puebla?")
    assert not r1.folio and not r2.folio and not c.db.list_leads()
    state["turn"] = agent_turn("Gracias.", intent="dar_datos", location="Puebla")
    r = talk(c, "Estamos en Puebla, ¿recogen?")[0]
    assert r.folio and only_lead(c)["location"] == "Puebla"


# ------------------------------------- B1-16 (integración): otro tipo con la cantidad repetida, sin 'también'
def test_otro_tipo_con_cantidad_tras_el_registro_abre_otra_captura(make_container: Any) -> None:
    c = make_container()
    talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden, estamos en Monterrey")
    r = talk(c, "Disculpa, se me olvidaba, son 50 STB")[0]
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert r.stage == "capturing" and conv.slots.get("equipment_type") == "STB" and conv.slots.get("quantity") == 50
    assert only_lead(c)["quantity"] == 200


def test_cantidad_del_mismo_tipo_tras_el_registro_no_abre_otra_captura(make_container: Any) -> None:
    c = make_container()
    talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden, estamos en Monterrey")
    r = talk(c, "Disculpa, se me olvidaba, son 50 ONT")[0]
    assert r.stage != "capturing" and only_lead(c)["quantity"] == 200, r.text


# ------------------------------------- B2-01 (integración): lugares de operación sin ciudad no son ubicación
@pytest.mark.parametrize("texto", ["En campo", "En el CEDIS", "En el data center", "En el POP", "En el hub",
                                   "En el telepuerto"])
def test_lugar_de_operacion_sin_ciudad_no_es_ubicacion(texto: str) -> None:
    kb = KnowledgeBase.load(KB_PATH)
    assert deterministic_extract(texto, kb, "location").get("location") is None


def test_lugar_de_operacion_con_ciudad_conserva_la_ciudad() -> None:
    kb = KnowledgeBase.load(KB_PATH)
    assert deterministic_extract("En el CEDIS de Monterrey", kb, "location").get("location") == "Monterrey, Nuevo León"
