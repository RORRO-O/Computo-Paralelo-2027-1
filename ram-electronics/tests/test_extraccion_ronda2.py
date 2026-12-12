"""Extracción determinista, segunda ronda: casos que la re-verificación encontró todavía fallando en app/textnorm.py.

Cubre captura-leads-2 (parte de textnorm), 3, 4, 5, 8, 9, 16, 17, 19, NV4, NV5, H8, H11 y H15. Cada bloque trae el
caso original, variantes cercanas y casos que NO deben cambiar (para no introducir falsos positivos).
"""
from __future__ import annotations

import pytest

from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract, validate_llm_extraction
from app.textnorm import (campaign_spans, extract_model_tokens, find_campaign_codes, find_location, find_quantity,
                          is_number_words, number_phrases, quantity_candidates, restated_quantity,
                          strip_campaign_codes)

KB_CODES = ("OLT-01", "ONT-02", "STB-03", "OLT-04", "ONT-05")


# ----------------------------------------------------------------------------------------- 3, H11: cantidades compuestas
@pytest.mark.parametrize("texto,esperado", [
    ("Quiero cotizar 2mil ONTs ZTE F660 que no encienden", 2000), ("2mil ONTs", 2000), ("10mil equipos", 10000),
    ("Quiero cotizar 2 mil 500 ONTs ZTE F660", 2500), ("dos mil 500 decos", 2500), ("2 mil 50 equipos", 2050),
    ("1,5 mil ONTs", 1500), ("1.2 mil ONTs", 1200), ("1,25 mil tarjetas", 1250), ("1.5k ONTs", 1500),
    ("1'200 equipos", 1200), ("1’500 ONTs", 1500), ("treinta i cinco onts", 35), ("un millón de ONTs", 1_000_000),
])
def test_cantidades_compuestas_ronda2(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [("un millon doscientos mil", 1_200_000), ("1 millon 200 mil", 1_200_000),
                                            ("dos mil quinientos", 2500), ("2 mil 500", 2500)])
def test_millones_y_miles_se_componen(texto: str, esperado: int) -> None:
    assert [p[2] for p in number_phrases(texto)] == [esperado]


@pytest.mark.parametrize("texto,esperado", [
    ("2 mil 500", 2500), ("2mil", 2000), ("1,5 mil", 1500), ("un millar", 1000), ("un ciento", 100), ("mil", 1000),
    ("dos millares", 2000),
])
def test_cantidades_compuestas_como_respuesta(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("texto,candidatos", [
    ("2mil ONTs", {2000}), ("2 mil 500 ONTs", {2500}), ("1,5 mil ONTs", {1500}), ("1'200 equipos", {1200}),
    ("Son 2 mil 500 ONTs Huawei", {2500}),
])
def test_candidatos_con_el_valor_compuesto(texto: str, candidatos: set[int]) -> None:
    assert quantity_candidates(texto) == candidatos


def test_modelo_con_el_valor_compuesto_se_acepta() -> None:
    assert validate_llm_extraction({"quantity": 2500}, "Quiero cotizar 2 mil 500 ONTs ZTE F660")["quantity"] == 2500
    assert validate_llm_extraction({"quantity": 2000}, "Quiero cotizar 2mil ONTs ZTE F660")["quantity"] == 2000
    assert "quantity" not in validate_llm_extraction({"quantity": 500}, "Quiero cotizar 2 mil 500 ONTs ZTE F660")


@pytest.mark.parametrize("texto", ["2.4 mil", "mil gracias", "Mil gracias por la info", "F660 mil"])
def test_mil_suelto_no_es_1000_por_error(texto: str) -> None:
    assert 1000 not in quantity_candidates(texto)
    assert find_quantity(texto, awaiting=True) != 1000


def test_compuestas_que_ya_funcionaban_no_cambian() -> None:
    assert find_quantity("dos mil quinientas ONTs") == 2500
    assert find_quantity("1 500 ONTs") == 1500
    assert find_quantity("tenemos 1,500 ONTs") == 1500
    assert find_quantity("2k ONTs") == 2000
    assert find_quantity("tengo 2 mil ONTs y 500 decos") == 2000


# ----------------------------------------------------------------------------------------- 4: sufijos de modelo y códigos
@pytest.mark.parametrize("texto", ["Quiero cotizar tarjetas FiberHome AN5516 01 chasis dañado", "AN5516 06 chasis",
                                   "vengo del video ONT 02 equipos", "GE 1 ONTs", "HG8245H 5 que no prenden",
                                   "Es la ONT 2"])
def test_numero_pegado_a_un_modelo_no_es_cantidad(texto: str) -> None:
    assert find_quantity(texto) is None
    assert find_quantity(texto, awaiting=True) is None
    assert quantity_candidates(texto) == set()


@pytest.mark.parametrize("texto,esperado", [("ZTE F660 20 piezas", 20), ("HG8245H 20 piezas", 20),
                                            ("tengo ONT 20 piezas", 20), ("tengo C300 2 tarjetas", 2),
                                            ("Tengo 20 ONT Huawei HG8245H 5 que no prenden", 20)])
def test_cantidad_despues_de_un_modelo_si_cuenta(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


# ----------------------------------------------------------------------------------------- 5: mayúsculas
@pytest.mark.parametrize("texto", ["QUIERO COTIZAR 40 DECOS ZTE TODOS DAÑADOS, ESTAMOS EN PUEBLA",
                                   "COTIZACION DE 30 ONTS HUAWEI NUEVAS QUE NO PRENDEN EN PUEBLA", "HUAWEI PUEBLA",
                                   "FIBERHOME CHASIS QUEMADO", "ZTE ESTAN dañadas", "Son ZTE PERO no prenden",
                                   "HUAWEI MODELO NUEVO", "ZTE SOLO UNA"])
def test_palabras_comunes_y_toponimos_no_son_modelos(kb: KnowledgeBase, texto: str) -> None:
    assert extract_model_tokens(texto) == []
    assert "brand_model" not in deterministic_extract(texto, kb, None)


@pytest.mark.parametrize("texto,esperado", [("Huawei GPBD", ["GPBD"]), ("3 TARJETAS PON HUAWEI GPBD", ["GPBD"]),
                                            ("ZTE C320 con tarjeta ZTE GTGO", ["C320", "GTGO"]),
                                            ("QUIERO COTIZAR 30 ONTS HUAWEI HG8245H", ["HG8245H"])])
def test_siglas_y_modelos_reales_se_conservan(texto: str, esperado: list[str]) -> None:
    assert extract_model_tokens(texto) == esperado


# ----------------------------------------------------------------------------------------- 8, H8: ubicaciones
@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en Cuauhtémoc, Chihuahua", "Cuauhtémoc, Chihuahua"),
    ("Hidalgo del Parral, Chihuahua", "Hidalgo del Parral, Chihuahua"),
    ("hidalgo del parral, chihuahua", "hidalgo del parral, Chihuahua"),
    ("Las compramos en Monterrey pero estamos en Querétaro", "Querétaro"),
    ("Los equipos están en Zapopan, los compramos en CDMX", "Zapopan, Jalisco"),
    ("Juárez, Nuevo León", "Juárez, Nuevo León"), ("Estamos en Juárez, N.L.", "Juárez, Nuevo León"),
    ("San Andrés Tuxtla, Veracruz", "San Andrés Tuxtla, Veracruz"), ("Matamoros, Coahuila", "Matamoros, Coahuila"),
    ("Benito Juárez, Quintana Roo", "Benito Juárez, Quintana Roo"),
    ("Puerto Morelos, Quintana Roo", "Puerto Morelos, Quintana Roo"), ("Puerto Morelos", "Puerto Morelos"),
    ("Ciudad Hidalgo, Michoacán", "Ciudad Hidalgo, Michoacán"), ("Dolores Hidalgo, Guanajuato", "Dolores Hidalgo, Guanajuato"),
    ("Oaxaca de Juárez", "Oaxaca de Juárez"),
])
def test_ubicaciones_conservan_lo_que_escribio_el_cliente(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("Estamos en Hidalgo", "Hidalgo"), ("ESTAMOS EN HIDALGO", "Hidalgo"), ("Pachuca Hidalgo", "Pachuca, Hidalgo"),
    ("Cuernavaca, Morelos", "Cuernavaca, Morelos"), ("En Guerrero", "Guerrero"), ("Megacable Puebla", "Puebla"),
    ("Monterrey, NL", "Monterrey, Nuevo León"), ("Las compramos en Monterrey", "Monterrey, Nuevo León"),
    ("estamos en Monterrey Nuevo León", "Monterrey, Nuevo León"), ("León, Guanajuato", "León, Guanajuato"),
    ("Guadalupe, Zacatecas", "Guadalupe, Zacatecas"), ("Estamos en Querétaro, las compramos en Monterrey", "Querétaro"),
])
def test_ubicaciones_que_no_cambian(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


# ----------------------------------------------------------------------------------------- 9, NV4: abreviaturas comunes
@pytest.mark.parametrize("texto", [
    "Hola, son 30 ONTs Huawei HG8245H que no encienden, quiero cotizar", "Sí, son 50 piezas y no encienden",
    "Las ONT, sin señal", "No encienden, sin luz en el panel", "Equipos, col. Roma", "Mira, ver si me ayudas",
    "Me equivoqué, son ZTE F660", "perdón, son 30 no 20", "corrijo, son 30", "No, son 30", "gracias, son 40",
    "A ver, déjame revisar con el técnico", "pues a ver qué onda", "Bueno, ver.",
])
def test_abreviatura_que_es_palabra_comun_no_inventa_estado(texto: str) -> None:
    assert find_location(texto) is None


def test_la_h_de_un_modelo_no_es_un_lugar() -> None:
    texto = "Quiero cotizar ONTs Huawei HG8245H, son 50 piezas, estamos en Monterrey"
    assert find_location(texto) == "Monterrey, Nuevo León"


@pytest.mark.parametrize("texto,esperado", [
    ("Xalapa, Ver.", "Xalapa, Veracruz"), ("Tehuacán, Pue.", "Tehuacán, Puebla"), ("Navojoa, Son.", "Navojoa, Sonora"),
    ("Hermosillo, Son", "Hermosillo, Sonora"), ("Culiacán, Sin.", "Culiacán, Sinaloa"),
    ("Manzanillo, Col.", "Manzanillo, Colima"), ("Somos de Tuxpan, Ver.", "Tuxpan, Veracruz"),
    ("Puebla, Pue.", "Puebla, Puebla"), ("Ensenada, BC", "Ensenada, Baja California"),
    ("Xalapa, Ver. Tenemos 30 ONTs", "Xalapa, Veracruz"),
])
def test_abreviatura_tras_un_lugar_si_cuenta(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


def test_correccion_y_relleno_no_se_guardan_como_ubicacion(kb: KnowledgeBase) -> None:
    assert "location" not in deterministic_extract("perdón, son 30 no 20", kb, "symptoms")
    assert "location" not in deterministic_extract("Sí, son 50 piezas y no encienden", kb, None)
    assert "location" not in deterministic_extract("Las ONT, sin señal", kb, "symptoms")


# ----------------------------------------------------------------------------------------- 16: candidatos del modelo
@pytest.mark.parametrize("texto,falso", [
    ("Quiero cotizar una OLT Huawei MA5608T de 16 puertos que no enciende, estamos en Puebla", 16),
    ("Quiero cotizar ONTs ZTE F 660 que no encienden", 660), ("OLT Huawei MA 5800 X7", 5800),
    ("Quiero cotizar ONTs ZTE F660 que no encienden, mi tel 55 5000 0000", 5000),
    ("mi tel 55 5000 0001", 1), ("mi cel es 5550000000", 5550000000), ("WhatsApp: (55) 5000-0000", 5000),
    ("fuente de 48 V", 48), ("calle 15 sur 304", 304), ("calle 15 sur 304", 15), ("switch de 10 G", 10),
    ("tarjeta de 8 bocas", 8), ("en 2 días te confirmo", 2), ("El 5 de mayo las mandamos", 5),
    ("a las 3:30 te marco", 30), ("1. ONT\n2. Huawei HG8245H\n3. 200", 3), ("No son 20, son 30", 20),
])
def test_candidatos_aplican_los_filtros_de_find_quantity(texto: str, falso: int) -> None:
    assert falso not in quantity_candidates(texto)
    assert "quantity" not in validate_llm_extraction({"quantity": falso}, texto)


@pytest.mark.parametrize("texto,valor", [("4 tarjetas de 16 puertos", 4), ("Son 30 ONTs, mi tel 55 5000 0000", 30),
                                         ("1. ONT\n2. Huawei HG8245H\n3. 200", 200), ("No son 20, son 30", 30),
                                         ("son 20 ZTE C300", 20)])
def test_candidatos_reales_se_conservan(texto: str, valor: int) -> None:
    assert valor in quantity_candidates(texto)
    assert validate_llm_extraction({"quantity": valor}, texto)["quantity"] == valor


# ----------------------------------------------------------------------------------------- 17: correcciones de cantidad
@pytest.mark.parametrize("texto", [
    "perdón, son 30 no 20", "Me equivoqué, son 30", "No son 20, son 30", "son 30, no 20", "Perdón, quise decir 30",
    "Corrijo, la cantidad es 30", "Más bien 30", "mejor 30", "corrijo, son 30", "Corrijo: 30", "serían 30",
    "No, son 30", "no tengo 20, tengo 30", "en vez de 20 son 30",
])
def test_correccion_de_cantidad(texto: str) -> None:
    # Cuando el bot pide la cantidad (awaiting) la respuesta suelta ya se leía.
    assert find_quantity(texto, awaiting=True) == 30
    # NV3-5 (ronda 3): en la conversación la corrección llega cuando la cantidad ya está guardada y el bot pide otro
    # dato, así que no hay awaiting. Esa lectura la hace restated_quantity (los casos que NO son corrección están en
    # tests/test_extraccion_ronda3.py); que _absorb la use es un cambio de flujo descrito en el reporte de la ronda 3.
    assert restated_quantity(texto) == 30


def test_numero_negado_no_es_la_cantidad() -> None:
    assert find_quantity("no son 20 ONTs, son 30 ONTs") == 30
    assert find_quantity("No son 20 ONTs") is None
    assert find_quantity("son 30 ONTs") == 30


def test_correccion_completa_en_la_extraccion(kb: KnowledgeBase) -> None:
    det = deterministic_extract("perdón, son 30 no 20", kb, "quantity")
    assert det.get("quantity") == 30 and "location" not in det


# ----------------------------------------------------------------------------------------- 19: aproximaciones y rangos
@pytest.mark.parametrize("texto,esperado", [
    ("Solo una", 1), ("solo 1", 1), ("Es una sola", 1), ("nada más una", 1), ("nomás 3", 3), ("100 uds", 100),
    ("100 unid", 100), ("100 u", 100), ("100uds", 100), ("Como 40, no sé exacto", 40), ("Creo que 40", 40),
    ("como, 40", 40), ("40 creo", 40), ("3 o 4", 4), ("entre 30 y 40", 40), ("de 30 a 40", 40), ("una o dos", 2),
    ("son 40, gracias", 40), ("40 piezas por favor", 40),
])
def test_cantidad_aproximada_cuando_se_pidio(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("texto", ["Tengo 3 sucursales", "en 2 semanas te confirmo", "30 y 40", "el puerto 1",
                                   "No son 20", "a las 3:30 te marco", "Te marco a las 5"])
def test_numero_que_no_responde_la_cantidad(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) is None


def test_rango_con_unidad_toma_el_maximo() -> None:
    assert find_quantity("Tengo 3 o 4 tarjetas") == 4
    assert find_quantity("entre 30 y 40 ONTs") == 40


# ----------------------------------------------------------------------------------------- H15: listas y síntomas
@pytest.mark.parametrize("texto,esperado", [("3. 200", 200), ("3.- 200", 200), ("3) 200", 200), ("3: 200", 200),
                                            ("200 que no encienden", 200), ("200, no encienden", 200),
                                            ("son 200 y no prenden", 200), ("30. Gracias", 30)])
def test_numero_de_lista_o_seguido_de_sintoma(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("texto", ["4. No encienden", "1. ONT", "5. Puebla"])
def test_linea_de_lista_sin_cantidad(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) is None


# ----------------------------------------------------------------------------------------- 2: números no son lugares
@pytest.mark.parametrize("texto", ["mil", "cuarenta", "dos mil", "treinta y cinco", "300"])
def test_palabras_numericas_no_son_ubicacion(texto: str) -> None:
    assert is_number_words(texto)
    assert find_location(texto) is None
    assert find_location(f"{texto}, Jalisco") == "Jalisco"


@pytest.mark.parametrize("texto", ["Tres Valles", "Tlaquepaque", "y", "Puebla"])
def test_nombres_no_numericos(texto: str) -> None:
    assert not is_number_words(texto)


@pytest.mark.parametrize("texto", ["Aquí mismo, Jalisco", "Por allá, Jalisco", "Mañana, Jalisco",
                                   "Déjame ver, Jalisco"])
def test_deicticos_y_evasivas_no_son_lugares(texto: str) -> None:
    assert find_location(texto) == "Jalisco"


# ----------------------------------------------------------------------------------------- NV5: códigos de la KB
@pytest.mark.parametrize("texto,codigo", [
    ("Hola, vengo del video OLT-04 tarjetas de control dañadas, quiero cotizar", "OLT-04"),
    ("Vengo del video ONT-05 equipos de baja", "ONT-05"), ("Vengo del STB-03 decos en desuso", "STB-03"),
    ("vengo del ONT-02 onts dañadas", "ONT-02"), ("vengo del olt_04 tarjetas", "OLT-04"),
])
def test_codigo_conocido_seguido_de_unidad(texto: str, codigo: str) -> None:
    assert find_campaign_codes(texto) == []  # sin la KB, se conserva el comportamiento anterior
    assert find_campaign_codes(texto, KB_CODES) == [codigo]
    assert extract_model_tokens(texto, KB_CODES) == []
    assert codigo not in strip_campaign_codes(texto, KB_CODES).upper().replace("_", "-")
    assert len(campaign_spans(texto, KB_CODES)) == 1


def test_codigo_desconocido_con_unidad_sigue_sin_contar() -> None:
    assert find_campaign_codes("OLT-16 puertos y el video OLT-01", KB_CODES) == ["OLT-01"]
    assert find_campaign_codes("tarjetas OLT 16 puertos, ONT 100 piezas", KB_CODES) == []
    assert extract_model_tokens("OLT-16 puertos", KB_CODES) == ["OLT-16"]
    assert extract_model_tokens("Tengo OLT04 y la H901MPLA", KB_CODES) == ["H901MPLA"]


def test_codigos_de_la_kb_coinciden_con_la_prueba(kb: KnowledgeBase) -> None:
    assert set(KB_CODES) <= set(kb.campaigns())
    assert find_campaign_codes("vengo del video OLT-04 tarjetas", kb.campaigns()) == ["OLT-04"]
