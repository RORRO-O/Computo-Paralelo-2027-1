"""Revisión final (después de la ronda 4): las cuatro fallas que encontró la revisión del README contra el código
integrado. (1) El mensaje que decide un dato en disputa a media captura ('el nuevo', 'el anterior', 'El correcto es 30')
se guardaba además como el dato que se estaba pidiendo, 'El correcto es 30' no decidía y 'no sé si 20 o 30' tomaba 30.
(2) 'La mayoría de las marcas las reparamos' (cuantificador antepuesto y retomado por un clítico) pasaba el
guardarraíl. (3) 'que no encienden en Puebla, Puebla' guardaba la falla 'no encienden en Puebla'. (4) '3 cajas de ONT
Huawei HG8245H. Cada una tiene 50' daba la cantidad 3 y no 150."""
from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract
from app.textnorm import find_quantity, restated_quantity
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_conversacion_ronda4 import DATA_TURN, QUOTE_TURN, conv, fresh, scripted, talk  # noqa: F401

_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
LOT = "Quiero cotizar 20 ONT Huawei HG8245H"


def _both(fresh: Any) -> list[Any]:
    """Sin modelo (KB local) y con el modelo simulado."""
    return [fresh(), fresh(llm=scripted(QUOTE_TURN, DATA_TURN))]


# ======================================================================== (1) conflicto a media captura
@pytest.mark.parametrize("respuesta, cantidad", [
    ("el nuevo", 30), ("Va el nuevo", 30), ("el anterior", 20), ("El que te puse al último", 30),
    ("El correcto es 30", 30), ("La cantidad correcta es 30", 30), ("30 es el bueno", 30), ("Ponle 30", 30),
])
def test_decidir_el_dato_en_disputa_no_llena_el_dato_pedido(fresh, respuesta: str, cantidad: int) -> None:
    for c in _both(fresh):
        r = talk(c, LOT, "son 30")[-1]
        assert "dato distinto" in r.text, r.text
        talk(c, respuesta)
        slots = conv(c).slots
        assert slots.get("quantity") == cantidad and "symptoms" not in slots, slots
        r = talk(c, "no encienden", "Puebla, Puebla")[-1]
        lead = c.db.get_lead(r.lead_id)
        assert (lead["quantity"], lead["symptoms"], lead["location"]) == (cantidad, "no encienden", "Puebla, Puebla")


def test_la_decision_con_otro_dato_conserva_ese_dato(fresh) -> None:
    c = fresh()
    talk(c, LOT, "son 30", "el nuevo; no encienden")
    slots = conv(c).slots
    assert slots.get("quantity") == 30 and slots.get("symptoms") == "no encienden", slots


def test_el_modelo_que_extrae_la_decision_como_falla_no_la_guarda(fresh) -> None:
    eco = agent_turn("Gracias.", intent="dar_datos", symptoms="el nuevo")
    c = fresh(llm=scripted(QUOTE_TURN, DATA_TURN, eco, DATA_TURN))
    talk(c, LOT, "son 30", "el nuevo")
    slots = conv(c).slots
    assert slots.get("quantity") == 30 and "symptoms" not in slots, slots


@pytest.mark.parametrize("duda", ["no sé si 20 o 30", "No estoy seguro si son 20 o 30"])
def test_la_duda_entre_dos_valores_no_cambia_la_cantidad(fresh, duda: str) -> None:
    for c in _both(fresh):
        talk(c, LOT, "son 30")
        r = talk(c, duda)[-1]
        slots = conv(c).slots
        assert slots.get("quantity") == 20 and "symptoms" not in slots, slots
        assert "Todavía no me queda claro" in r.text and "corrijo" in r.text, r.text
        talk(c, "el nuevo")  # la disputa sigue abierta: se puede decidir después
        assert conv(c).slots.get("quantity") == 30


def test_la_duda_que_completa_los_datos_detiene_el_registro(fresh) -> None:
    c = fresh()
    talk(c, LOT, "son 30", "no encienden")
    r = talk(c, "no sé si 20 o 30, estamos en Puebla, Puebla")[-1]
    assert not r.lead_id and msg.confirm_before_saving() in r.text, r.text
    r = talk(c, "el nuevo")[-1]
    assert r.lead_id and c.db.get_lead(r.lead_id)["quantity"] == 30, r.text


def test_la_duda_no_es_una_correccion_de_la_cantidad() -> None:
    assert restated_quantity("no sé si 20 o 30") is None
    assert restated_quantity("No, son 30") == 30


# ======================================================================== (2) cuantificador antepuesto
@pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fabrica", "llena"])
@pytest.mark.parametrize("texto", ["La mayoría de las marcas las reparamos.",
                                   "La mayoría de las marcas sí las reparamos.",
                                   "Muchas marcas las atendemos sin problema.",
                                   "Varias marcas también las atendemos.",
                                   "La mayoría de los modelos los reparamos."])
def test_cuantificador_antepuesto_con_verbo_de_servicio_se_bloquea(kb: KnowledgeBase, texto: str) -> None:
    r = OutputGuardrail(kb).check(texto, context_text="¿Reparan marcas chinas?")
    assert not r.ok and {v.rule for v in r.violations} & {"marca_no_listada", "modelo_no_confirmado"}, r.violations


@pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fabrica", "llena"])
@pytest.mark.parametrize("texto", ["Las principales marcas que atendemos son Huawei, ZTE y FiberHome.",
                                   "Otras marcas las evaluamos con diagnóstico.",
                                   "La mayoría de las marcas las recibimos para diagnóstico."])
def test_cuantificador_que_remite_a_diagnostico_pasa(kb: KnowledgeBase, texto: str) -> None:
    assert OutputGuardrail(kb).check(texto, context_text="¿Reparan marcas chinas?").ok


# ======================================================================== (3) la ciudad no entra en la falla
@pytest.mark.parametrize("texto, ubicacion", [
    ("Quiero cotizar 20 ONT Huawei HG8245H que no encienden en Puebla, Puebla", "Puebla, Puebla"),
    ("20 ONT que no encienden en Monterrey", "Monterrey, Nuevo León"),
    ("20 ONT que se reinician en Guadalajara, Jalisco", "Guadalajara, Jalisco"),
])
def test_la_ubicacion_no_se_repite_en_la_falla(texto: str, ubicacion: str) -> None:
    d = deterministic_extract(texto, KB, None)
    assert d.get("location") == ubicacion and d.get("symptoms") in ("no encienden", "se reinician"), d


def test_lo_que_no_es_ubicacion_sigue_en_la_falla() -> None:
    assert deterministic_extract("20 ONT que no encienden en frío", KB, None).get("symptoms") == "no encienden en frío"


def test_falla_y_ciudad_sin_coma_en_la_conversacion(fresh) -> None:
    c = fresh()
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden en Puebla, Puebla")[-1]
    lead = c.db.get_lead(r.lead_id)
    assert (lead["symptoms"], lead["location"]) == ("no encienden", "Puebla, Puebla")


# ======================================================================== (4) cajas con marca y modelo
@pytest.mark.parametrize("texto, cantidad", [
    ("3 cajas de ONT Huawei HG8245H. Cada una tiene 50", 150),
    ("3 cajas de ONT Huawei HG8245H, 50 por caja", 150),
    ("3 cajas de ONT ZTE F660 con 50 cada una", 150),
    ("2 cajas de STB Huawei EC6108V9. Cada una trae 40 y no encienden", 80),
    ("3 cajas de 50 c/u", 150),
    ("tengo 3 cajas", 3),
])
def test_cajas_con_marca_y_modelo_multiplican(texto: str, cantidad: int) -> None:
    assert deterministic_extract(texto, KB, None).get("quantity") == cantidad


def test_precio_por_unidad_sin_contenedor_no_es_cantidad() -> None:
    assert find_quantity("300 c/u") is None
    assert deterministic_extract("Son 20 ONT, nos cobran 300 c/u", KB, None).get("quantity") == 20


def test_cajas_con_modelo_en_la_conversacion(fresh) -> None:
    c = fresh()
    talk(c, "Quiero cotizar 3 cajas de ONT Huawei HG8245H. Cada una tiene 50")
    assert conv(c).slots.get("quantity") == 150


# ======================================================================== IVA negado (regresión de la ronda 4)
def _kb_fee(fee: str) -> KnowledgeBase:
    data = filled_kb_data(_RAW)
    data["pricing"]["diagnosis_fee"] = fee
    return KnowledgeBase(data)


@pytest.mark.parametrize("texto", ["El precio no incluye IVA.", "El diagnóstico cuesta 350 MXN y no incluye IVA.",
                                   "El diagnóstico cuesta 350 MXN sin IVA incluido."])
def test_iva_negado_como_dice_la_kb_mas_iva_pasa(texto: str) -> None:
    kb = _kb_fee("350 MXN más IVA por equipo")
    assert OutputGuardrail(kb).check(texto, context_text="¿Cuánto cuesta el diagnóstico?").ok


def test_sin_iva_adicional_como_dice_la_kb_iva_incluido_pasa() -> None:
    kb = _kb_fee("350 MXN con IVA incluido por equipo")
    g = OutputGuardrail(kb)
    assert g.check("El diagnóstico cuesta 350 MXN, sin IVA adicional.", context_text="¿Cuánto cuesta?").ok
    assert not g.check("El precio no incluye IVA.", context_text="¿Cuánto cuesta?").ok


@pytest.mark.parametrize("texto", ["El diagnóstico cuesta 350 MXN con IVA incluido.", "El precio ya incluye IVA."])
def test_iva_incluido_contra_la_kb_mas_iva_sigue_bloqueado(texto: str) -> None:
    kb = _kb_fee("350 MXN más IVA por equipo")
    assert not OutputGuardrail(kb).check(texto, context_text="¿Cuánto cuesta el diagnóstico?").ok


# ======================================================================== clientes de referencia
@pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fabrica", "llena"])
@pytest.mark.parametrize("texto", ["Trabajamos con clientes como ISPs regionales, WISPs y cableras.",
                                   "Entre nuestros clientes hay ISPs, cableras e integradores.",
                                   "Atendemos a empresas como ISPs, cableras e integradores.",
                                   "Trabajamos con ISPs, cableras e integradores.",
                                   "No trabajamos directamente con Telmex."])
def test_segmentos_de_clientes_de_la_kb_pasan(kb: KnowledgeBase, texto: str) -> None:
    assert OutputGuardrail(kb).check(texto, context_text="¿Con quién trabajan?").ok


@pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fabrica", "llena"])
@pytest.mark.parametrize("texto", ["Trabajamos con Telmex, Totalplay e Izzi.",
                                   "Hemos trabajado con Megacable y Totalplay, entre otros.",
                                   "Nuestros clientes incluyen Totalplay y Megacable.",
                                   "Entre nuestros clientes está Megacable.",
                                   "Le hemos trabajado a Telmex y a Megacable.",
                                   "Nos confían sus equipos operadores como Totalplay.",
                                   "Tenemos clientes como Izzi y Totalplay.", "Totalplay es cliente nuestro."])
def test_operadores_como_clientes_de_referencia_se_bloquean(kb: KnowledgeBase, texto: str) -> None:
    r = OutputGuardrail(kb).check(texto, context_text="¿Con quién trabajan?")
    assert not r.ok and any("clientes de referencia" in v.detail for v in r.violations), r.violations


# ======================================================================== 'lo más probable es que'
@pytest.mark.parametrize("texto", [
    "Lo más probable es que el asesor te pida fotos de la etiqueta para confirmar el modelo.",
    "Lo más seguro es que te pidamos el número de serie de cada equipo.",
    "Lo más probable es que sea un problema de la fuente, pero solo el diagnóstico lo confirma."])
def test_lo_mas_probable_sin_resultado_de_reparacion_pasa(texto: str) -> None:
    assert OutputGuardrail(KB).check(texto, context_text="¿Tienen arreglo mis ONT?").ok


@pytest.mark.parametrize("texto", ["Lo más probable es que queden funcionando.",
                                   "Lo más seguro es que se arreglen sin problema.",
                                   "Lo más probable es que tengan arreglo.",
                                   "Lo más probable es que las podamos reparar."])
def test_lo_mas_probable_con_resultado_de_reparacion_se_bloquea(texto: str) -> None:
    r = OutputGuardrail(KB).check(texto, context_text="¿Tienen arreglo mis ONT?")
    assert not r.ok and "promesa" in {v.rule for v in r.violations}, r.violations


# ======================================================================== recolección: el chofer del cliente
@pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fabrica", "llena"])
@pytest.mark.parametrize("texto", ["Cuando estén listos, tu chofer pasa por ellos al laboratorio.",
                                   "Cuando estén listos, alguien de tu equipo pasa por ellos al laboratorio.",
                                   "Tu chofer va por ellos cuando le avisemos.",
                                   "Cuando estén listos, tu personal va por ellos al laboratorio.",
                                   "Puedes mandar a tu mensajero por ellos.",
                                   "Si prefieres, tu mensajero puede recogerlos en el laboratorio."])
def test_el_chofer_del_cliente_no_es_recoleccion(kb: KnowledgeBase, texto: str) -> None:
    assert OutputGuardrail(kb).check(texto, context_text="¿Cómo me los regresan?").ok


@pytest.mark.parametrize("texto", ["Nuestro chofer pasa por ellos.", "Mandamos un mensajero por ellos.",
                                   "Alguien de nuestro equipo pasa por ellos.", "Nosotros vamos por ellos."])
def test_la_recoleccion_del_laboratorio_sigue_bloqueada(texto: str) -> None:
    r = OutputGuardrail(KB).check(texto, context_text="¿Cómo me los regresan?")
    assert not r.ok and any("recolección" in v.detail for v in r.violations), r.violations
