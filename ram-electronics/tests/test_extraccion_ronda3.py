"""Extracción determinista, tercera ronda: cantidades, ubicación, marca y modelo, códigos de campaña y respuestas
evasivas que la re-verificación y la caza de conversaciones reales encontraron todavía fallando en app/textnorm.py.

Cubre NF14, NF15, NF16, NF17, NF18, NF19 (parte de textnorm), NF21, NF22, NV3-5 (parte de textnorm), NV3-6, NV3-7 y
HU3-7. Cada bloque trae el caso original, variantes cercanas y casos que NO deben cambiar (para no introducir falsos
positivos). Las pruebas de punta a punta usan el modo sin modelo (KB local) o un modelo simulado fijo.
"""
from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app.knowledge import KnowledgeBase
from app.leads import detect_brand_model, deterministic_extract, validate_llm_extraction
from app.textnorm import (extract_model_tokens, find_campaign_codes, find_location, find_quantity, number_phrases,
                          quantity_candidates, restated_quantity)
from tests.conftest import KB_PATH, agent_turn, fixed_llm

WHO = "5215550000003"
KB = KnowledgeBase(copy.deepcopy(json.loads(KB_PATH.read_text(encoding="utf-8"))), KB_PATH)
KB_CODES = tuple(KB.campaigns())
LOT = "Quiero cotizar 30 ONTs Huawei HG8245H que no encienden"


def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def only_lead(c: Any) -> dict[str, Any]:
    leads = c.db.list_leads()
    assert len(leads) == 1, leads
    return leads[0]


def llm_lead(make_container: Any, text: str, quantity: int, **fields: Any) -> tuple[Any, Any]:
    """Un mensaje completo con un modelo simulado que extrae `quantity` (y lo demás del lote) de una sola vez."""
    lot = dict(equipment_type="ONT", brand_model="ZTE F660", symptoms="no encienden", location="Puebla")
    lot.update(fields)
    turn = agent_turn("Gracias, lo anoto.", intent="cotizar", wants_quote=True, quantity=quantity, **lot)
    c = make_container(llm=fixed_llm(turn))
    return c, c.agent.handle_message(WHO, text)


# ------------------------------------------------------------------------- NF14, NF22: 'mil y quinientas', '2 mil y 500'
@pytest.mark.parametrize("texto,esperado", [
    ("Quiero cotizar dos mil y quinientas ONTs ZTE F660 que no encienden, estamos en Puebla", 2500),
    ("Quiero cotizar mil y quinientas ONTs ZTE F660 que no encienden, estamos en Puebla", 1500),
    ("Quiero cotizar 2 mil y 500 ONTs ZTE F660 que no encienden, estamos en Puebla", 2500),
    ("dos mil y quinientos decos", 2500), ("3 mil y 200 equipos", 3200), ("mil y cien ONTs", 1100),
])
def test_mil_y_centenas_se_componen(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado
    assert quantity_candidates(texto) == {esperado}
    assert validate_llm_extraction({"quantity": esperado}, texto) == {"quantity": esperado}


@pytest.mark.parametrize("texto,esperado", [("2 mil y 500", 2500), ("mil y quinientas", 1500), ("dos mil y 50", 2050)])
def test_mil_y_centenas_como_respuesta_suelta(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("texto,frases", [
    ("entre mil y dos mil ONTs", [1000, 2000]),  # dos cantidades, no 3000
    ("2 mil y 3 mil", [2000, 3000]),
    ("mil y un problemas", [1000, 1]),  # un artículo después de la 'y' no es un grupo de centenas
])
def test_mil_y_otra_cantidad_no_se_suman(texto: str, frases: list[int]) -> None:
    assert [p[2] for p in number_phrases(texto)] == frases


@pytest.mark.parametrize("texto", [
    "Quiero cotizar la reparación de 2000 ONTs Huawei", "un lote de 2000 ONTs", "Son cerca de 2000 ONTs",
    "Cotización de 2,000 ONTs", "cotización de 2 mil ONTs", "alrededor de 2000 equipos",
])
def test_cantidad_entre_1900_y_2099_con_unidad_no_es_un_ano(texto: str) -> None:
    assert find_quantity(texto) == 2000
    assert 2000 in quantity_candidates(texto)


@pytest.mark.parametrize("texto", ["Las ONTs de 2019 ya no encienden", "desde 2023 fallan", "las compramos en 2020",
                                   "son modelo del 2018"])
def test_anos_siguen_sin_ser_cantidad(texto: str) -> None:
    assert find_quantity(texto) is None
    assert quantity_candidates(texto) == set()


def test_mil_y_quinientas_de_punta_a_punta_sin_modelo(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar dos mil y quinientas ONTs ZTE F660 que no encienden, estamos en Puebla")[0]
    assert r.folio and only_lead(c)["quantity"] == 2500


@pytest.mark.parametrize("texto,esperado", [
    ("Quiero cotizar mil y quinientas ONTs ZTE F660 que no encienden, estamos en Puebla", 1500),
    ("Quiero cotizar 2 mil y 500 ONTs ZTE F660 que no encienden, estamos en Puebla", 2500),
])
def test_mil_y_quinientas_con_modelo_simulado(make_container: Any, texto: str, esperado: int) -> None:
    c, r = llm_lead(make_container, texto, esperado)
    assert r.folio and only_lead(c)["quantity"] == esperado


# ------------------------------------------------------------------------------------- NV3-7: '2mil' no es un modelo
@pytest.mark.parametrize("texto", [
    "Quiero cotizar 2mil ONTs Huawei que no encienden, estamos en Puebla", "Tengo 2mil decos ZTE que no prenden",
    "Son 100mil ONTs Huawei", "Tengo 1.5mil ONTs Huawei", "2mil", "3MIL ONTS HUAWEI",
])
def test_cantidad_pegada_a_mil_no_es_modelo(texto: str) -> None:
    assert extract_model_tokens(texto) == []
    assert detect_brand_model(texto, KB) is None


def test_modelos_con_digitos_y_letras_se_conservan() -> None:
    assert extract_model_tokens("Huawei HG8245H y ZTE F660") == ["HG8245H", "F660"]
    assert extract_model_tokens("Calix 844G") == ["844G"]
    assert extract_model_tokens("tarjeta H901MPLA") == ["H901MPLA"]


def test_2mil_de_punta_a_punta_pregunta_el_modelo(make_container: Any) -> None:
    c = make_container()
    r1, r2 = talk(c, "Quiero cotizar 2mil ONTs Huawei que no encienden, estamos en Puebla", "HG8245H")
    assert not r1.folio and "2mil" not in r1.text and "marca y modelo" in r1.text
    lead = only_lead(c)
    assert r2.folio and lead["quantity"] == 2000 and lead["brand_model"] == "Huawei HG8245H"


# ------------------------------------------------------------------- NV3-6: código de campaña sin guion ('OLT04')
@pytest.mark.parametrize("texto", [
    "Vengo del video OLT04, quiero cotizar tarjetas de control", "Vengo del anuncio olt04", "Tengo OLT04 y la H901MPLA",
    "vi el video ont02 y quiero cotizar",
])
def test_codigo_de_campana_sin_guion_no_es_modelo(texto: str) -> None:
    found = KB.analyze_models(texto)
    assert not any(m.upper().startswith(("OLT0", "ONT0")) for ms in found.values() for m in ms)
    assert (detect_brand_model(texto, KB) or "").upper() not in {"OLT04", "ONT02"}


@pytest.mark.parametrize("texto,codigo", [("Vengo del video OLT04, quiero cotizar tarjetas de control", "OLT-04"),
                                          ("vi el video ont02 y quiero cotizar", "ONT-02"),
                                          ("Vengo del video OLT-04", "OLT-04")])
def test_codigo_de_campana_sin_guion_se_reconoce_con_los_de_la_kb(texto: str, codigo: str) -> None:
    assert find_campaign_codes(texto, KB_CODES) == [codigo]


def test_codigo_sin_guion_fuera_de_la_kb_no_cambia() -> None:
    assert find_campaign_codes("Vengo del video OLT04") == []  # sin la lista de la KB no se adivina
    assert find_campaign_codes("Tengo una OLT09 Huawei", KB_CODES) == []  # OLT-09 no es una campaña
    assert detect_brand_model("Tengo una OLT09 Huawei", KB) == "Huawei OLT09"
    assert extract_model_tokens("Tengo OLT04 y la H901MPLA", KB_CODES) == ["H901MPLA"]


def test_codigo_sin_guion_no_se_guarda_como_modelo(make_container: Any) -> None:
    assert "brand_model" not in deterministic_extract("Vengo del video OLT04, quiero cotizar tarjetas de control",
                                                      KB, None)
    c = make_container()
    r1, r2 = talk(c, "Vengo del video OLT04, quiero cotizar tarjetas de control",
                  "Son 12 tarjetas Huawei H901MPLA que no encienden en Puebla")
    assert "OLT04" not in r1.text and "OLT04" not in r2.text
    lead = only_lead(c)
    assert r2.folio and lead["brand_model"] == "Huawei H901MPLA" and lead["quantity"] == 12


# ------------------------------------------------------------ NF15: palabra enfática en mayúsculas después de la marca
@pytest.mark.parametrize("texto", [
    "Hola, tengo 30 ONTs Huawei MOJADAS que ya no prenden, estamos en Puebla",
    "Quiero cotizar una OLT Huawei COMPLETA que no enciende, estamos en Puebla", "ONTs ZTE SIEMPRE fallan",
    "Huawei NUNCA prende", "ONTs Huawei ROJAS", "ZTE VIEJOS", "ZTE APAGADAS", "Huawei LENTAS",
    "Las ONTs Huawei SIEMPRE se reinician", "ONTS HUAWEI MOJADAS",
])
def test_palabra_en_mayusculas_no_es_modelo(texto: str) -> None:
    assert extract_model_tokens(texto) == []
    assert detect_brand_model(texto, KB) is None


@pytest.mark.parametrize("texto,modelo", [
    ("Tarjeta Huawei GPBD", "GPBD"), ("Tarjeta Huawei GTGO", "GTGO"), ("Huawei SCXN", "SCXN"), ("ZTE PRAM", "PRAM"),
    ("Huawei MPLA", "MPLA"), ("Huawei ETGO", "ETGO"), ("Huawei SPUA", "SPUA"), ("Huawei SCUN", "SCUN"),
    ("TENGO 30 ONTS HUAWEI HG8245H MOJADAS", "HG8245H"),
])
def test_siglas_reales_siguen_siendo_modelo(texto: str, modelo: str) -> None:
    assert extract_model_tokens(texto) == [modelo]


def test_modelo_registrado_no_choca_con_palabra_enfatica(make_container: Any) -> None:
    c = make_container()
    r1, r2 = talk(c, "Quiero cotizar 30 ONTs Huawei HG8245H, estamos en Puebla", "Las ONTs Huawei SIEMPRE se reinician")
    assert not r1.folio and "SIEMPRE" not in r2.text and r2.folio
    lead = only_lead(c)
    assert lead["brand_model"] == "Huawei HG8245H" and "reinician" in lead["symptoms"]


def test_mojadas_de_punta_a_punta_no_se_registra_como_modelo(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Hola, tengo 30 ONTs Huawei MOJADAS que ya no prenden, estamos en Puebla")[0]
    assert "MOJADAS no está" not in r.text and not r.folio and "marca y modelo" in r.text


# ------------------------------------------------------------- NF16: número de casa y apellido no son la ubicación
@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en Morelos 45, Toluca", "Toluca, Estado de México"),
    ("Morelos 45, centro, Toluca", "Toluca, Estado de México"), ("Hidalgo 200, Puebla", "Puebla"),
    ("Juárez 120 col. Centro, Puebla", "Puebla"), ("Estamos en Juárez #120, Puebla", "Puebla"),
])
def test_calle_con_numero_no_es_la_ubicacion(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto", [
    "Hola, soy Juan Hidalgo de Telecable, quiero cotizar 30 ONTs Huawei HG8245H que no encienden",
    "Hola, soy Laura León de compras. Quiero cotizar", "le escribe el Ing. Morelos", "Mi nombre es Carlos Guerrero",
    "Me llamo Ana Durango", "Habla Pedro Juárez", "Atte. Lic. Hidalgo",
])
def test_nombre_de_persona_no_es_la_ubicacion(texto: str) -> None:
    assert find_location(texto) is None


@pytest.mark.parametrize("texto,esperado", [
    ("Soy de Hidalgo", "Hidalgo"), ("Somos de León", "León, Guanajuato"), ("Soy de Monterrey", "Monterrey, Nuevo León"),
    ("Soy Juan, de Monterrey", "Monterrey, Nuevo León"), ("Soy el Ing. Pérez de Monterrey", "Monterrey, Nuevo León"),
    ("Ing. Hidalgo, estamos en Puebla", "Puebla"),
    ("Estamos en Morelos 45", None),  # ronda 4: calle de prócer sin ciudad; el bot pregunta la ciudad
    ("Estamos en Puebla 40", "Puebla"),
    ("Hidalgo del Parral, Chihuahua", "Hidalgo del Parral, Chihuahua"), ("Oaxaca de Juárez", "Oaxaca de Juárez"),
])
def test_ubicaciones_reales_no_cambian(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en CDMX, pero los equipos están en Toluca", "Toluca, Estado de México"),
    ("La oficina está en CDMX y los equipos en Puebla", "Puebla"),
    ("Compramos las ONTs en Monterrey, estamos en Puebla", "Puebla"),
])
def test_donde_estan_los_equipos_tiene_prioridad(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


def test_calle_con_numero_de_punta_a_punta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, LOT, "Estamos en Morelos 45, Toluca")[1]
    assert r.folio and only_lead(c)["location"] == "Toluca, Estado de México"


def test_apellido_en_el_saludo_no_cierra_la_ubicacion(make_container: Any) -> None:
    c = make_container()
    r1, r2 = talk(c, "Hola, soy Juan Hidalgo de Telecable, quiero cotizar 30 ONTs Huawei HG8245H que no encienden",
                  "Estamos en Puebla")
    assert not r1.folio and "ciudad y estado" in r1.text.lower()
    assert r2.folio and only_lead(c)["location"] == "Puebla"


# ---------------------------------------------------------------- NF21: municipio con nombre de estado + otro estado
@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en Hidalgo, Michoacán", "Hidalgo, Michoacán"), ("Estamos en Hidalgo, Mich.", "Hidalgo, Michoacán"),
    ("Somos de Guerrero, Coahuila", "Guerrero, Coahuila"), ("Estamos en Morelos, Zacatecas", "Morelos, Zacatecas"),
    ("Estamos en Guerrero, Chihuahua", "Guerrero, Chihuahua"), ("Somos de Hidalgo, Nuevo León", "Hidalgo, Nuevo León"),
])
def test_municipio_con_nombre_de_estado_conserva_el_estado_escrito(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en Puebla, Tlaxcala y Veracruz", "Puebla"),  # una lista de estados no es municipio + estado
    ("Puebla y Tlaxcala", "Puebla"), ("Estamos en Puebla, Pue.", "Puebla, Puebla"),
    ("Juárez, Nuevo León", "Juárez, Nuevo León"), ("Estamos en Puebla", "Puebla"),
])
def test_estado_seguido_de_otro_no_cambia(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


def test_municipio_con_nombre_de_estado_de_punta_a_punta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, LOT, "Estamos en Hidalgo, Michoacán")[1]
    assert r.folio and only_lead(c)["location"] == "Hidalgo, Michoacán"


# ------------------------------------------------------------ NF17: código postal, calle, precio, porcentaje, fecha
@pytest.mark.parametrize("texto", [
    "C.P. 72000", "código postal 72000", "CP 72000", "Av. Reforma 222", "Avenida Reforma 222", "Morelos #45",
    "calle 5 de Mayo 30", "nos cobraban 500 pesos", "$500", "500 mxn", "factura 1234", "el día 15", "a las 3",
    "el 80%", "el 30 por ciento", "lo intenté 3 veces", "de 100 megas", "hace 2 semanas", "50 mts de fibra",
    "son 200 kilos de ONTs",
    "Quiero cotizar ONTs ZTE F660 que no encienden, estamos en Puebla, C.P. 72000",
])
def test_numeros_que_no_son_cantidad(texto: str) -> None:
    assert find_quantity(texto) is None
    assert find_quantity(texto, awaiting=True) is None
    assert quantity_candidates(texto) == set()


@pytest.mark.parametrize("texto,esperado", [
    ("en la calle tenemos 30 ONTs", 30), ("son 30 ONTs de 100 megas", 30), ("Estamos en Puebla, son 40 ONTs", 40),
    ("Quiero cotizar 30 ONTs, estamos en Av. Reforma 222, CDMX", 30), ("pedido de 50 equipos", 50),
])
def test_cantidades_junto_a_direcciones_se_conservan(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


@pytest.mark.parametrize("texto,falsa", [
    ("Quiero cotizar ONTs ZTE F660 que no encienden, estamos en Puebla, C.P. 72000", 72000),
    ("Quiero cotizar ONTs ZTE F660 que no encienden, estamos en Av. Reforma 222, CDMX", 222),
    ("Quiero cotizar ONTs ZTE F660 que no encienden en Puebla, nos cobraban 500 pesos por pieza", 500),
])
def test_modelo_simulado_no_registra_numero_de_direccion_o_precio(make_container: Any, texto: str,
                                                                  falsa: int) -> None:
    assert validate_llm_extraction({"quantity": falsa}, texto) == {}
    c, r = llm_lead(make_container, texto, falsa)
    assert not r.folio and c.db.list_leads() == []
    assert c.db.get_conversation(WHO, "whatsapp").slots.get("quantity") is None


def test_numero_grande_sin_unidad_no_se_acepta_del_modelo() -> None:
    assert validate_llm_extraction({"quantity": 72000}, "Estamos en Puebla 72000, ONTs ZTE F660") == {}
    assert validate_llm_extraction({"quantity": 12000}, "Son 12000 ONTs ZTE F660") == {"quantity": 12000}


# --------------------------------------------------- NF18: cantidad suelta con muletillas, emojis, rangos y vocativos
@pytest.mark.parametrize("texto,esperado", [
    ("40 👍", 40), ("40 🙏", 40), ("40 ✅", 40), ("50 😊", 50), ("Ahorita tengo 40", 40), ("Yo creo que unas 40", 40),
    ("La verdad como 40", 40), ("Mmm como 40", 40), ("Mira, son 50", 50), ("Ya te dije, 50", 50),
    ("Como te dije, 50", 50), ("Son 50 jefe", 50), ("Casi 40", 40), ("Por el momento 40", 40), ("más de 100", 100),
    ("menos de 20", 20), ("40-50", 50), ("50 te digo", 50), ("Son 50 ok", 50),
])
def test_cantidad_suelta_con_muletillas(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado
    assert find_quantity(texto) is None  # sin la pregunta de cantidad no se toma


@pytest.mark.parametrize("texto", [
    "dame 5", "Opción 2", "la 2", "el 5", "Paso 3", "Somos 5 técnicos", "Tengo 3 sucursales", "espérame 5 minutos",
    "En 2 días te digo", "cada 3 días", "dentro de 5", "tipo 2", "versión 3", "Estamos en Puebla 40",
    "Huawei HG8245H 40", "No sé", "No",
])
def test_numero_suelto_que_no_es_la_cantidad(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) is None


@pytest.mark.parametrize("respuesta,esperado", [("40 👍", 40), ("Ahorita tengo 40", 40), ("Yo creo que unas 40", 40),
                                                ("La verdad como 40", 40), ("Casi 40", 40)])
def test_cantidad_suelta_de_punta_a_punta(make_container: Any, respuesta: str, esperado: int) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden, estamos en Puebla", respuesta)[1]
    assert r.folio and only_lead(c)["quantity"] == esperado


# --------------------------------------------------------------- NF19 (parte de textnorm): disculpa antes del lugar
@pytest.mark.parametrize("texto,esperado", [
    ("Perdón la tardanza, Jalisco", "Jalisco"), ("Estoy en junta, Puebla", "Puebla"),
    ("Disculpa la demora, estamos en Toluca", "Toluca, Estado de México"),
    ("Perdón, estamos en Monterrey", "Monterrey, Nuevo León"),
])
def test_disculpa_antes_del_lugar_no_entra_en_la_ubicacion(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto", ["Perdón la tardanza", "Estoy en junta", "Disculpa la demora", "Con el cliente"])
def test_disculpa_sola_no_es_ubicacion(texto: str) -> None:
    assert find_location(texto) is None


def test_disculpa_y_estado_de_punta_a_punta(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H que no encienden", "Perdón la tardanza, Jalisco")[1]
    assert r.folio and only_lead(c)["location"] == "Jalisco"


# ------------------------------------------------------------- HU3-7: 'N cajas o tarimas de M cada una' = N × M
@pytest.mark.parametrize("texto,esperado", [
    ("son 3 cajas con 50 cada una", 150), ("2 tarimas de 200 decodificadores cada una", 400),
    ("4 cajas de 25 ONT", 100), ("3 cajas de 50 ONTs c/u", 150), ("tengo 2 tarimas con 100 equipos", 200),
    ("son 2 cajas de 50 y una de 20", 120), ("5 paquetes de 10 piezas", 50),
])
def test_contenedores_se_multiplican(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado
    assert find_quantity(texto, awaiting=True) == esperado
    assert esperado in quantity_candidates(texto)


@pytest.mark.parametrize("texto,falsos", [("son 3 cajas con 50 cada una", {3, 50}),
                                          ("2 tarimas de 200 decodificadores cada una", {2, 200}),
                                          ("4 cajas de 25 ONT", {4, 25})])
def test_contenedores_no_dejan_los_factores_como_candidatos(texto: str, falsos: set[int]) -> None:
    assert not falsos & quantity_candidates(texto)
    for valor in falsos:
        assert validate_llm_extraction({"quantity": valor}, texto) == {}


@pytest.mark.parametrize("texto,esperado", [
    ("3 cajas de Izzi", 3),  # 'de' + marca u operador: no hay segundo número
    ("40 decos en 2 cajas", 40),  # la cantidad va antes del contenedor
    ("4 tarjetas de 16 puertos", 4), ("un lote de 50 ONTs", 50), ("son 30 ONTs", 30),
])
def test_sin_contenedor_multiplicable_no_cambia(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


def test_cajas_de_punta_a_punta_sin_modelo(make_container: Any) -> None:
    c = make_container()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden, estamos en Toluca",
             "son 3 cajas con 50 cada una")[1]
    assert r.folio and only_lead(c)["quantity"] == 150


@pytest.mark.parametrize("extraida", [150, 3, 50])
def test_cajas_con_modelo_simulado(make_container: Any, extraida: int) -> None:
    # El 150 del modelo se acepta; un 3 o un 50 se descartan y la regla determinista pone el 150 del mensaje.
    texto = "Son 3 cajas con 50 cada una de ONTs ZTE F660 que no encienden, estamos en Puebla"
    c, r = llm_lead(make_container, texto, extraida)
    assert r.folio and only_lead(c)["quantity"] == 150


# ---------------------------------------------- NV3-5 (parte de textnorm): mensajes que NO corrigen la cantidad
@pytest.mark.parametrize("texto", [
    "Son 30 ONTs", "son 30", "40", "como 40", "No", "no gracias", "No sé", "No tengo idea", "No, estamos en Puebla",
    "¿serían 30?", "No, la falla es que no encienden", "no, son de 2019", "No, eran 2 de 30",
])
def test_no_es_correccion_de_cantidad(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("texto", ["No, son 30 ONTs", "serían 30 ONTs", "No, eran 30", "Serán 30", "no 20, 30",
                                   "Ni 20, son 30", "No son 20, son 30 y estamos en Puebla"])
def test_variantes_de_correccion_de_cantidad(texto: str) -> None:
    assert restated_quantity(texto) == 30
