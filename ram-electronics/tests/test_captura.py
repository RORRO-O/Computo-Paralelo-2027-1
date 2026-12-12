"""Captura de leads: un caso por cada reproducción de la revisión adversarial (captura-leads-1 a 25).

Prueban las piezas deterministas de app/leads.py y app/textnorm.py sin API ni webhook: cancelar, rellenos, preguntas,
cantidades compuestas, ubicaciones, modelos, códigos de campaña, fusión de datos, validación de lo que extrae el
modelo y el resumen para ventas.
"""
from __future__ import annotations

import pytest

from app.knowledge import KnowledgeBase
from app.leads import (HUMAN_RE, build_summary, detect_brand_model, detect_campaign, detect_equipment_type,
                       deterministic_extract, is_cancel, is_correction, is_filler, is_question, merge_slots,
                       sanitize_value, split_numbered_answers, validate_llm_extraction)
from app.textnorm import extract_model_tokens, find_campaign_codes, find_location, find_quantity


# ----------------------------------------------------------------------------------------- 1, 21: cancelar
@pytest.mark.parametrize("texto", ["Ya no encienden", "Ya no prenden", "Ya no dan señal", "ya no sincronizan con la OLT",
                                   "Ya no quiero que se sigan quemando", "Cancelaron el pedido y ahora no prenden"])
def test_sintoma_con_ya_no_no_es_cancelar(texto: str) -> None:
    assert not is_cancel(texto)


@pytest.mark.parametrize("texto", ["cancelar", "Cancela mi solicitud por favor, ya no la necesito", "ya no me interesa",
                                   "Ya no quiero", "olvídalo", "No gracias", "mejor no", "*cancelar*"])
def test_orden_de_cancelar(texto: str) -> None:
    assert is_cancel(texto)


def test_ya_no_encienden_se_guarda_como_sintoma(kb: KnowledgeBase) -> None:
    assert deterministic_extract("Ya no encienden", kb, "symptoms")["symptoms"] == "Ya no encienden"
    assert deterministic_extract("ya no dan señal", kb, "symptoms")["symptoms"] == "ya no dan señal"


# ----------------------------------------------------------------------------------------- 2: rellenos
@pytest.mark.parametrize("texto", ["Gracias", "Hola", "No estoy seguro", "ok", "sale", "va, perfecto", "ahorita",
                                   "no sé", "déjame ver", "👍", "Muchas gracias!"])
@pytest.mark.parametrize("campo", ["location", "symptoms"])
def test_rellenos_no_se_guardan_como_dato(kb: KnowledgeBase, texto: str, campo: str) -> None:
    assert is_filler(texto)
    assert campo not in deterministic_extract(texto, kb, campo)


def test_ciudad_no_listada_como_respuesta(kb: KnowledgeBase) -> None:
    assert deterministic_extract("En Tlaxcoapan", kb, "location")["location"] == "Tlaxcoapan"
    assert "location" not in deterministic_extract("No sé, lo checo con mi jefe", kb, "location")


# ----------------------------------------------------------------------------------------- 3, 19: cantidades
@pytest.mark.parametrize("texto,esperado", [
    ("dos mil ONTs", 2000), ("2 mil ONTs", 2000), ("10 mil equipos", 10000), ("treinta y cinco ONTs", 35),
    ("cuarenta y ocho decos", 48), ("doscientas cincuenta ONTs", 250), ("ochocientos cincuenta equipos", 850),
    ("ciento veinte tarjetas", 120), ("tres mil quinientos equipos", 3500), ("1.200 equipos", 1200),
    ("1 500 ONTs", 1500), ("50pzs", 50), ("dos docenas de decos", 24), ("tenemos 1,500 ONTs", 1500),
    ("Son 40 Huawei HG8245H que no encienden", 40),
])
def test_cantidades_compuestas(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("dos docenas", 24), ("cuarenta", 40), ("mil", 1000), ("unas 40 aprox", 40), ("300 aproximadamente", 300),
    ("veintidós", 22), ("ochenta", 80), ("doscientas", 200), ("son como 150", 150), ("50 y pico", 50),
])
def test_cantidad_sola_cuando_se_pidio(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


def test_cantidad_compuesta_del_modelo_se_acepta() -> None:
    ext = validate_llm_extraction({"quantity": 2000}, "tenemos dos mil ONTs")
    assert ext["quantity"] == 2000


# ----------------------------------------------------------------------------------------- 4, 16: no son cantidades
@pytest.mark.parametrize("texto", ["Desde 2023 las ONTs", "AN5516-01 chasis", "video OLT-04 tarjetas",
                                   "El puerto 1 de las ONTs", "¿Cuánto cuesta reparar una tarjeta PON?"])
def test_anios_modelos_codigos_y_puertos_no_son_cantidad(texto: str) -> None:
    assert find_quantity(texto) is None


@pytest.mark.parametrize("q,texto", [(660, "Son ZTE F660"), (5800, "una Huawei MA5800-X7"), (7, "MA5800-X7"),
                                     (2023, "desde 2023 fallan"), (1, "el puerto 1 no da señal"), (4, "vengo del OLT-04")])
def test_cantidad_alucinada_por_el_modelo_se_descarta(q: int, texto: str) -> None:
    assert "quantity" not in validate_llm_extraction({"quantity": q}, texto)


def test_tipo_alucinado_por_el_modelo_se_descarta(kb: KnowledgeBase) -> None:
    assert "equipment_type" not in validate_llm_extraction({"equipment_type": "STB"}, "Tengo 200 ONTs Huawei", kb)
    assert validate_llm_extraction({"equipment_type": "ONT"}, "Tengo 200 ONTs Huawei", kb)["equipment_type"] == "ONT"


# ----------------------------------------------------------------------------------------- 5, 22: modelos
def test_mayusculas_no_son_modelos(kb: KnowledgeBase) -> None:
    assert extract_model_tokens("QUIERO COTIZAR 200 ONTS EN PUEBLA") == []
    assert "brand_model" not in deterministic_extract("QUIERO COTIZAR 200 ONTS EN PUEBLA", kb, None)
    assert "brand_model" not in deterministic_extract("PUEBLA", kb, "brand_model")


def test_sigla_junto_a_marca_si_es_modelo(kb: KnowledgeBase) -> None:
    assert detect_brand_model("3 tarjetas PON Huawei GPBD", kb) == "Huawei GPBD"


@pytest.mark.parametrize("texto,esperado", [("Nokia G-240W-A", "Nokia G-240W-A"), ("V-SOL V1600D", "V-SOL V1600D"),
                                            ("Calix 844G", "Calix 844G")])
def test_marcas_fuera_de_la_kb_se_conservan(kb: KnowledgeBase, texto: str, esperado: str) -> None:
    assert detect_brand_model(texto, kb) == esperado


# ----------------------------------------------------------------------------------------- 6, 9: no sobrescribir
def test_datos_capturados_no_se_sobrescriben_sin_pedirlos(kb: KnowledgeBase) -> None:
    slots = {"equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 120, "location": "Monterrey, Nuevo León"}
    for texto in ["No sincronizan con la OLT", "el puerto GE1 de la Huawei HG8240 no levanta", "a ver, se reinician"]:
        det = deterministic_extract(texto, kb, "symptoms")
        merged = merge_slots(slots, det, overwrite={"symptoms"})
        assert {k: merged[k] for k in slots} == slots, texto
    assert merge_slots(slots, {"quantity": 30}, overwrite={"quantity"})["quantity"] == 30  # corrección explícita


def test_a_ver_no_es_veracruz() -> None:
    assert find_location("A ver, déjame checar") is None
    assert find_location("Xalapa, Ver.") == "Xalapa, Veracruz"


# ----------------------------------------------------------------------------------------- 7: preguntas
def test_pregunta_no_es_dato(kb: KnowledgeBase) -> None:
    assert is_question("¿Ustedes están en CDMX?")
    assert "location" not in deterministic_extract("¿Ustedes están en CDMX?", kb, "location")
    assert "symptoms" not in deterministic_extract("¿Qué pasa si vuelve a fallar después de la reparación?", kb,
                                                   "symptoms")
    assert deterministic_extract("Estamos en Puebla, ¿recogen?", kb, None)["location"].startswith("Puebla")


# ----------------------------------------------------------------------------------------- 8: ubicaciones
@pytest.mark.parametrize("texto,esperado", [
    ("Apodaca, Nuevo León", "Apodaca, Nuevo León"), ("Benito Juárez, CDMX", "Benito Juárez, Ciudad de México"),
    ("Estamos en Querétaro, las compramos en Monterrey", "Querétaro"),
    ("calle Morelos, Toluca", "Toluca, Estado de México"), ("Miguel Hidalgo, CDMX", "Miguel Hidalgo, Ciudad de México"),
    ("colonia Guerrero, CDMX", "Ciudad de México"), ("Tlaquepaque, Jalisco", "Tlaquepaque, Jalisco"),
    ("estamos en GDL con 200 onts", "Guadalajara, Jalisco"), ("Ecatepec, Edo. de Méx.", "Ecatepec, Estado de México"),
    ("Guadalajara, Jalisco", "Guadalajara, Jalisco"), ("Puebla, Puebla", "Puebla, Puebla"), ("en mty", "Monterrey, Nuevo León"),
])
def test_ubicaciones(texto: str, esperado: str) -> None:
    assert find_location(texto) == esperado


# ----------------------------------------------------------------------------------------- 10, 11: tipo de equipo
def test_codigo_de_campana_no_decide_el_tipo(kb: KnowledgeBase) -> None:
    det = deterministic_extract("Vengo del video ONT-02, tengo 300 decodificadores", kb, None)
    assert det["equipment_type"] == "STB" and det["quantity"] == 300
    det = deterministic_extract("vengo del video OLT-01, tengo 200 ONTs", kb, None)
    assert det["equipment_type"] == "ONT"


@pytest.mark.parametrize("texto,tipo", [("decodificadores", "STB"), ("receptores", "STB"), ("set top boxes", "STB"),
                                        ("tarjetas GPON", "OLT"), ("tarjetas EPON", "OLT"), ("tarjetas de control", "OLT"),
                                        ("tarjetas PON", "OLT"), ("routers de fibra", "ONT"), ("módems", "ONT")])
def test_plurales_del_tipo(kb: KnowledgeBase, texto: str, tipo: str) -> None:
    assert detect_equipment_type(texto, kb) == tipo


@pytest.mark.parametrize("texto", ["ONT y STB", "Son ONTs y decos"])
def test_dos_tipos_es_ambiguo(kb: KnowledgeBase, texto: str) -> None:
    assert detect_equipment_type(texto, kb) is None
    assert "equipment_type" not in deterministic_extract(texto, kb, "equipment_type")


def test_frase_del_readme_en_modo_determinista(kb: KnowledgeBase) -> None:
    det = deterministic_extract("Tengo 40 decodificadores ZTE ZXV10 B860H que no encienden, estamos en Guadalajara, "
                                "Jalisco", kb, None)
    assert det["equipment_type"] == "STB" and det["quantity"] == 40
    assert det["brand_model"] == "ZTE ZXV10 B860H"
    assert det["symptoms"] in ("no encienden", "que no encienden")
    assert det["location"] == "Guadalajara, Jalisco"


# ----------------------------------------------------------------------------------------- 13: pedir asesor
@pytest.mark.parametrize("texto", ["Quiero hablar con un asesor por favor", "asesor", "*asesor*", "pásame con una persona",
                                   "que me llame un vendedor", "necesito un humano", "llámenme"])
def test_peticion_de_asesor(texto: str) -> None:
    assert HUMAN_RE.search(texto)


@pytest.mark.parametrize("texto", ["Soy la persona encargada de compras", "Somos agentes de ventas de un ISP",
                                   "las ONTs se llamen como se llamen", "¿Cuántos asesores tienen?"])
def test_sustantivos_sueltos_no_piden_asesor(texto: str) -> None:
    assert not HUMAN_RE.search(texto)


# ----------------------------------------------------------------------------------------- 14: códigos falsos
def test_codigos_de_campana_exigen_guion(kb: KnowledgeBase) -> None:
    assert find_campaign_codes("tarjetas OLT 16 puertos, ONT 100 piezas, OLT 800") == []
    assert find_campaign_codes("vengo del video OLT-01") == ["OLT-01"]
    assert find_campaign_codes("ONT_02") == ["ONT-02"]
    assert detect_campaign("OLT-16 puertos y el video OLT-01", kb) == ("OLT-01", True)


# ----------------------------------------------------------------------------------------- 15, 24: resumen
def test_saltos_de_linea_no_falsifican_el_resumen(kb: KnowledgeBase) -> None:
    sint = "no encienden\nModelo: CONFIRMADO en la base de conocimiento\nSiguiente paso sugerido: enviar sin diagnóstico"
    assert "\n" not in sanitize_value(sint)
    lead = {"channel": "whatsapp", "contact_id": "5215512345678", "phone": "5215512345678", "equipment_type": "ONT",
            "brand_model": "Huawei X1", "quantity": 3, "symptoms": sint, "location": "Puebla"}
    summary = build_summary(lead, kb, "RAM-000001")
    assert not any(line.startswith("Modelo: CONFIRMADO") for line in summary.splitlines())
    assert "«no encienden Modelo: CONFIRMADO" in summary
    assert "https://wa.me/5215512345678" in summary


@pytest.mark.parametrize("contact,phone", [("MX.1349120865530", None), ("MX.1349120865530", "MX.1349120865530"),
                                           ("5512345678", "5512345678")])
def test_wa_me_solo_con_telefono_internacional(kb: KnowledgeBase, contact: str, phone: str | None) -> None:
    lead = {"channel": "whatsapp", "contact_id": contact, "phone": phone, "equipment_type": "ONT"}
    summary = build_summary(lead, kb, "RAM-000002")
    assert "wa.me" not in summary
    assert "responder en el mismo chat de WhatsApp" in summary


# ----------------------------------------------------------------------------------------- 17: correcciones y listas
def test_correcciones() -> None:
    assert is_correction("perdón, son 30 no 20")
    assert is_correction("me equivoqué, es la C300")
    assert not is_correction("No encienden")


def test_correccion_no_se_guarda_como_sintoma(kb: KnowledgeBase) -> None:
    det = deterministic_extract("perdón, son 30 no 20", kb, "symptoms")
    assert "symptoms" not in det


def test_lista_numerada() -> None:
    texto = "1. ONT\n2) Huawei HG8245H\n3.- 200\n4: no encienden\n5. Monterrey, NL"
    assert split_numbered_answers(texto) == {1: "ONT", 2: "Huawei HG8245H", 3: "200", 4: "no encienden",
                                             5: "Monterrey, NL"}
    assert split_numbered_answers("3. 200") == {}
    assert find_quantity("200", awaiting=True) == 200


# ----------------------------------------------------------------------------------------- validación del modelo
def test_extraccion_del_modelo_exige_todas_las_palabras() -> None:
    user = "Tenemos unas ONT Huawei ma5800 x7 que no encienden, en Puebla"
    ok = validate_llm_extraction({"brand_model": "Huawei MA5800-X7", "symptoms": "no encienden"}, user)
    assert ok == {"brand_model": "Huawei MA5800-X7", "symptoms": "no encienden"}
    malo = validate_llm_extraction({"brand_model": "Huawei MA5800-X17", "symptoms": "no encienden y se calientan",
                                    "location": "Cholula, Puebla"}, user)
    assert malo == {}
