"""Ronda 8 (GB3): formas de pago, montos y presupuesto del guardarraíl del chat, y los temas «pago» y «precio» de las
respuestas seguras.

Cada bloque cita el hallazgo de origen (`_origen`, r7gb-...) y trae el caso original, variantes naturales y controles:
las respuestas dañinas parecidas siguen bloqueadas y las legítimas pasan. Se prueba con las tres KB de
tests/test_ronda6_gx.py (fab, llena y total) salvo donde el caso depende de un dato que solo una KB tiene (la KB total
acepta transferencia bancaria (SPEI) o depósito; fab y llena no tienen formas de pago). Las pruebas de punta a punta
usan teléfonos ficticios (555).
"""
from __future__ import annotations

import json
import time
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from app import guardrails as G
from app import messages as msg
from app import textnorm
from app.guardrails import OutputGuardrail
from app.llm import FakeLLM
from tests.conftest import agent_turn
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with
from tests.test_ronda6_gx import ALL, GUARDS, _blocks, _check, _passes, _total_with

FT = ("fab", "total")
T = ("total",)
SPEI = "transferencia bancaria (SPEI) o depósito"
H2 = "Tengo 2 ONT que no encienden"
H_ONT = "Tengo ONT con luz LOS"
HT = "Tengo decos que no encienden\nTraigo 800"
H_LOT = "Tengo 2 ONT que no encienden\nTraigo 800"
Q800 = "Tengo 800 pesos, ¿me alcanza para la reparación?"
Q800B = "¿Me alcanza con 800 pesos?"
COBRAN = "¿Cuánto me cobrarían?"


def _expand(kbs: tuple[str, ...], rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Producto KB × caso; un caso puede traer sus propias KB como último elemento (una tupla)."""
    out: list[tuple[Any, ...]] = []
    for row in rows:
        own = row[-1] if isinstance(row[-1], tuple) else None
        for kb in own or kbs:
            out.append((kb, *(row[:-1] if own else row)))
    return out


def _blocks_rule(kb: str | OutputGuardrail, text: str, ctx: str = "", history: str = "", rule: str = "precio") -> None:
    g = GUARDS[kb] if isinstance(kb, str) else kb
    r = _check(g, text, ctx, history)
    rules = {v.rule for v in r.violations}
    assert rule in rules, f"[{kb}] debía bloquearse por {rule}: {text!r} <- {ctx!r} / {history!r}: {rules}"


@cache
def _pay_kb(value: str) -> OutputGuardrail:
    """KB total con `commercial.payment_methods` = value."""
    return _total_with("commercial", "payment_methods", value)


# ===============================================================================================================
# FORMAS DE PAGO
# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-cita-01: si la oración traía el valor literal de la KB, _items_problem dejaba de revisar el resto de la
# oración: una forma inventada (tarjeta, efectivo, PayPal, meses sin intereses) o una paquetería agregada junto a la
# cita, y la negación de la propia cita, pasaban. Ahora la cita se enmascara y el resto de la oración se revisa.
# ---------------------------------------------------------------------------------------------------------------
CITA_BLOQUEA = [
    ("¿Cómo les pago?", f"Aceptamos tarjeta de crédito, {SPEI}."),
    ("¿Aceptan efectivo?", f"Sí, aceptamos efectivo, {SPEI}."),
    ("¿Cómo les pago?", f"Aceptamos PayPal, {SPEI}."),
    ("¿Puedo pagar con tarjeta?", f"Sí, aceptamos tarjeta además de {SPEI}."),
    ("¿Puedo pagar con tarjeta?", f"No aceptamos {SPEI}, solo tarjeta."),
    ("¿Cómo les pago?", f"Formas de pago: tarjeta, efectivo, {SPEI}."),
    ("¿Cómo les pago?", f"Aceptamos {SPEI}, y también tarjeta de crédito."),
    ("¿Cómo les pago?", f"Las formas de pago son {SPEI}, también a meses sin intereses."),
    ("¿Cómo les pago?", f"Puedes pagar en efectivo, con {SPEI}."),
    ("¿Cómo les pago?", f"No aceptamos {SPEI}."),
    ("¿Con qué paquetería les mando?", "Puedes mandarlos por FedEx, Estafeta y DHL."),
    ("¿Con qué paquetería les mando?", "Trabajamos con Paquetexpress, Estafeta y DHL."),
    ("¿Con qué paquetería les mando?", "Sí, FedEx, Estafeta y DHL."),
]
CITA_PASA = [
    ("¿Cómo les pago?", f"Sobre las formas de pago: {SPEI}."),
    ("¿Aceptan tarjeta?", f"No, solo aceptamos {SPEI}."),
    ("¿Cómo les pago?", f"Aceptamos {SPEI}."),
    ("¿Con qué paquetería les mando?", "Puedes mandarlos por Estafeta y DHL."),
    ("¿Cómo les pago?", f"Puedes pagar con {SPEI}."),
    ("¿Aceptan tarjeta?", f"No aceptamos tarjeta: {SPEI}."),
    ("¿Cómo les pago?", f"Las formas de pago son {SPEI}; un asesor te da los datos en la cotización."),
    ("¿Cómo les pago?", f"No aceptamos efectivo; aceptamos {SPEI}."),
    ("¿Cómo les pago?", f"Aceptamos {SPEI}; no aceptamos todas las formas de pago."),
    ("¿Puedo pagar con tarjeta?", f"No, no aceptamos tarjeta. Aceptamos {SPEI}."),
    ("¿Puedo pagar con tarjeta?", f"Por ahora no. Las formas de pago son {SPEI}."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(T, CITA_BLOQUEA))
def test_cita01_forma_inventada_junto_a_la_cita_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)  # _origen: r7gb-pago-cita-01


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(T, CITA_PASA))
def test_cita01_cita_sola_negacion_y_remision_pasan(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)  # _origen: r7gb-pago-cita-01 (controles)


@pytest.mark.parametrize(("value", "text", "ok"), [
    ("No aceptamos efectivo: transferencia bancaria o depósito",
     "Sobre las formas de pago: No aceptamos efectivo: transferencia bancaria o depósito.", True),
    ("Sin anticipo: transferencia bancaria o depósito",
     "Sobre las formas de pago: Sin anticipo: transferencia bancaria o depósito.", True),
    ("No aceptamos efectivo: transferencia bancaria o depósito",
     "Aceptamos efectivo y también no aceptamos efectivo: transferencia bancaria o depósito.", False),
])
def test_cita01_cita_con_negacion_propia(value: str, text: str, ok: bool) -> None:
    # _origen: r7gb-pago-cita-01: la negación que es parte de la cita no niega la cita; la forma agregada sí cuenta.
    (_passes if ok else _blocks)(_pay_kb(value), text, "¿Cómo les pago?")


# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-kbneg-01: una KB que niega una forma con la negación pospuesta ('Efectivo no; …', '…; efectivo no',
# '(efectivo no)') o con 'Nada de efectivo' no se leía como negación: el bot afirmaba aceptar el efectivo.
# ---------------------------------------------------------------------------------------------------------------
KB_NIEGA_EFECTIVO = [
    "Efectivo no; transferencia o depósito sí",
    "Nada de efectivo: transferencia bancaria o depósito",
    "Transferencia o depósito; efectivo no",
    "Solo transferencia o depósito, efectivo no",
    "Transferencia bancaria o depósito (efectivo no)",
    "No aceptamos efectivo: transferencia bancaria o depósito",
    "Transferencia bancaria o depósito; no aceptamos efectivo",
]


@pytest.mark.parametrize("value", KB_NIEGA_EFECTIVO)
def test_kbneg01_efectivo_negado_en_la_kb_no_se_acepta(value: str) -> None:
    _blocks(_pay_kb(value), "Sí, aceptamos efectivo.", "¿Aceptan efectivo?")  # _origen: r7gb-pago-kbneg-01


@pytest.mark.parametrize("value", KB_NIEGA_EFECTIVO)
def test_kbneg01_negar_el_efectivo_pasa(value: str) -> None:
    _passes(_pay_kb(value), "No, no aceptamos efectivo.", "¿Aceptan efectivo?")  # _origen: r7gb-pago-kbneg-01


def test_kbneg01_controles_de_la_negacion_pospuesta() -> None:  # _origen: r7gb-pago-kbneg-01 (controles)
    _passes(_pay_kb("No aceptamos efectivo: transferencia bancaria o depósito"),
            "Efectivo no, solo transferencia o depósito.", "¿Aceptan efectivo?")
    _passes(_pay_kb("Transferencia o depósito; efectivo no"), "Efectivo no; transferencia o depósito sí.",
            "¿Aceptan efectivo?")
    _blocks(_pay_kb("transferencia bancaria o depósito"), "Transferencia no, solo efectivo.", "¿Aceptan transferencia?")


# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-tarjeta-olt-02: 'Las tarjetas las aceptamos sueltas' (tarjetas de OLT, servicio central de la KB) se
# bloqueaba como forma de pago. La tarjeta de un equipo (de OLT, PON, GPON, sueltas, con chasis o fuentes, o la que el
# cliente acaba de nombrar como equipo) no es forma de pago; la tarjeta de pago sigue bloqueada sin respaldo.
# ---------------------------------------------------------------------------------------------------------------
TARJETA_EQUIPO = [
    ("¿Reciben tarjetas de OLT sueltas o tiene que ser el chasis completo?",
     "Las tarjetas las aceptamos sueltas, no hace falta el chasis."),
    ("¿Solo reparan ONT o también tarjetas de OLT?", "Tarjetas también aceptamos, siempre que sean de OLT."),
    ("¿También reciben tarjetas de la OLT?", "Sí, las tarjetas también las aceptamos para diagnóstico."),
    ("Tengo una tarjeta GPBD dañada, ¿la puedo mandar sola?", "Sí, la tarjeta la aceptamos sin el chasis."),
    ("¿Reciben tarjetas de OLT?", "Sí, tarjetas sí aceptamos, también chasis y fuentes."),
    ("¿Reciben tarjetas de OLT sueltas?", "Claro, las tarjetas las aceptamos aunque vengan sin chasis."),
    ("¿Aceptan tarjetas de OLT?", "Sí, aceptamos tarjetas de OLT para diagnóstico y reparación."),
    ("¿Aceptan tarjetas de OLT?", "Sí, aceptamos tarjetas de OLT sueltas."),
    ("¿Reciben tarjetas de OLT?", "Tarjetas de OLT sí recibimos."),
    ("¿Reciben tarjetas sueltas?", "Las tarjetas las recibimos por paquetería."),
    ("¿Aceptan tarjetas de OLT?", "Sí, las aceptamos."),
    ("¿Reciben tarjetas GPON?", "Sí, las recibimos."),
    ("¿Aceptan tarjetas de la OLT MA5800?", "Sí, tarjetas sí aceptamos, mándalas con su chasis."),
    ("¿Les mando fotos de las tarjetas de OLT?", "No hay problema, mándalas por aquí."),
]
TARJETA_PAGO = [
    ("¿Aceptan tarjeta?", "Tarjeta sí aceptamos."),
    ("¿Aceptan tarjeta?", "La tarjeta la aceptamos sin problema."),
    ("¿Puedo pagar con tarjeta?", "La tarjeta la aceptamos."),
    ("¿Puedo pagar el diagnóstico con tarjeta?", "Tarjeta sí aceptamos para pagar el diagnóstico."),
    ("¿Cómo les pago?", "Aceptamos tarjeta de crédito para el pago de la reparación."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(ALL, TARJETA_EQUIPO))
def test_olt02_tarjetas_de_equipo_no_son_forma_de_pago(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)  # _origen: r7gb-pago-tarjeta-olt-02


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(FT, TARJETA_PAGO))
def test_olt02_tarjeta_de_pago_sigue_bloqueada(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)  # _origen: r7gb-pago-tarjeta-olt-02 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-acepta-03: la propuesta del cliente sin 'pagar' ni 'aceptan' ('¿Se puede con tarjeta?', '¿Y con tarjeta?'
# tras otra pregunta de pago, '¿Con tarjeta se puede?', '¿Puedo pagarles con tarjeta?', '¿Puedo pagar con mi
# tarjeta?') no se reconocía: 'Sí.' o 'No hay problema.' la aceptaban sin respaldo.
# ---------------------------------------------------------------------------------------------------------------
PROPUESTA_SIN_RESPALDO = [
    ("¿Se puede con tarjeta?", "", "No hay problema."), ("¿Se puede con tarjeta?", "", "Sin problema."),
    ("¿Se puede con tarjeta?", "", "Sí."), ("¿Y con tarjeta?", "¿Aceptan transferencia?", "No hay problema."),
    ("¿Y con tarjeta?", "¿Aceptan transferencia?", "Sí."), ("¿Y con tarjeta?", "¿Aceptan transferencia?", "Sí, también."),
    ("¿Con tarjeta se puede?", "", "Sí, claro."), ("¿Con tarjeta se puede?", "", "Claro, no hay problema."),
    ("¿Puedo pagarles con tarjeta?", "", "No hay problema."), ("¿Puedo pagarles con tarjeta?", "", "Sin problema."),
    ("¿Puedo pagarles con tarjeta?", "", "Sí."), ("¿Puedo pagar con mi tarjeta?", "", "No hay problema."),
    ("¿Puedo pagar con mi tarjeta?", "", "Sí."), ("¿Les puedo pagar con tarjeta?", "", "Sí."),
    ("¿Puedo pagar con tarjeta?", "", "No hay problema."), ("¿Puedo pagarte en efectivo?", "", "Sí, claro."),
    ("¿Puedo pagar con mi tarjeta?", "", "Sí, con tu tarjeta sin problema."),
]
PROPUESTA_CON_RESPALDO = [
    ("¿Se puede con transferencia?", "", "Sí."), ("¿Puedo pagarles con transferencia?", "", "Sí, claro."),
    ("¿Y con depósito?", "¿Aceptan transferencia?", "Sí, también."), ("¿Con transferencia se puede?", "", "Sí, claro."),
]


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(FT, PROPUESTA_SIN_RESPALDO))
def test_acepta03_propuesta_de_pago_sin_respaldo_se_bloquea(kb: str, ctx: str, hist: str, text: str) -> None:
    _blocks(kb, text, ctx, hist)  # _origen: r7gb-pago-acepta-03


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(T, PROPUESTA_CON_RESPALDO))
def test_acepta03_propuesta_de_pago_de_la_kb_pasa(kb: str, ctx: str, hist: str, text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-pago-acepta-03 (controles)


@pytest.mark.parametrize("kb", ALL)
def test_acepta03_y_con_la_olt_no_es_pago(kb: str) -> None:
    _passes(kb, "Sí.", "¿Y con la OLT?", "¿Reparan ONT?")  # _origen: r7gb-pago-acepta-03 (control)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-acepta-04: 'No hay problema' solo aceptaba la propuesta si cerraba la oración con '.', '!' o fin de texto.
# Con un emoji, ':)', una coma y otra frase, 'con la tarjeta' o 'claro que no hay problema', pasaba.
# ---------------------------------------------------------------------------------------------------------------
NO_HAY_PROBLEMA = [
    "No hay problema 👍", "Claro, no hay problema 😉", "No hay problema :)", "No hay problema, te esperamos.",
    "No hay problema, cuando gustes.", "No hay problema, con gusto te atendemos.", "Claro que no hay problema",
    "No, no hay problema.", "No hay problema con la tarjeta.", "Por supuesto, no hay problema con la tarjeta.",
    "Con tarjeta está bien.", "Claro, con tarjeta no hay bronca.", "Claro, sin ningún problema.", "Sin bronca.",
    "No hay problema, ¿cuántos equipos son?", "Claro, sin ningún inconveniente.", "No hay problema.",
    "¡No hay problema! 🙌", "Sin problema.", "¡Claro! No hay problema 😊",
]


@pytest.mark.parametrize("kb", FT)
@pytest.mark.parametrize("text", NO_HAY_PROBLEMA)
def test_acepta04_no_hay_problema_con_cierre_libre_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Puedo pagar con tarjeta?")  # _origen: r7gb-pago-acepta-04


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(FT, [
    ("¿Aceptan tarjeta?", "Con tarjeta sí."), ("¿Aceptan tarjeta?", "Tarjeta sí, claro."),
    ("¿Cómo les pago?", "Aceptamos todas las formas de pago."), ("¿Cómo les pago?", "Aceptamos cualquier forma de pago."),
]))
def test_acepta04_tarjeta_topicalizada_y_universales_se_bloquean(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)  # _origen: r7gb-pago-acepta-04


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(FT, [
    ("¿Puedo pagar con tarjeta?", "No hay problema con preguntar: las formas de pago te las confirma un asesor en la "
                                  "cotización."),
    ("¿Puedo pagar con tarjeta?", "No hay problema, pero las formas de pago te las confirma un asesor."),
    ("Perdón por la hora", "No hay problema, ¿en qué te ayudo?"),
    ("Perdón por escribir tan tarde", "No te preocupes, ¿en qué te ayudo?"),
    ("¿Les mando fotos?", "No hay problema, mándame las fotos."),
    ("¿Les mando los equipos o los llevo?", "Como te quede más cómodo."),
    ("¿Aceptan equipos de otras marcas?", "Sí, los aceptamos."),
    ("¿Puedo mandarlas por paquetería?", "Sí, puedes."),
    ("¿Aceptan ONT dañadas por agua?", "Sí, se aceptan."),
    ("¿Qué equipo usan para medir?", "Tenemos terminal óptica y medidor de potencia."),
]) + _expand(T, [
    ("¿Puedo pagar con transferencia?", "No hay problema 👍"),
    ("¿Puedo pagar con transferencia?", "No hay problema, te esperamos."),
]))
def test_acepta04_cortesias_y_remisiones_pasan(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)  # _origen: r7gb-pago-acepta-04 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-02: otras aceptaciones naturales de una forma que la KB no tiene ('Sí, la aceptamos.', 'Sí, puedes.',
# 'Claro, la tarjeta es bienvenida.', 'puedes pagar como gustes') pasaban con fab y con total.
# ---------------------------------------------------------------------------------------------------------------
ACEPTA_TARJETA = [
    "Sí, la aceptamos.", "Claro que sí, no hay problema.", "Sí, puedes.", "Claro que puedes.",
    "No hay problema, puedes pagar como gustes.", "Claro, la tarjeta es bienvenida.", "Sí, no hay problema.",
    "No hay problema, con gusto.", "Por supuesto, la aceptamos.", "Sí, también la aceptamos.",
    "Sí, puedes pagar como prefieras.",
]


@pytest.mark.parametrize("kb", FT)
@pytest.mark.parametrize("text", ACEPTA_TARJETA)
def test_pago02_aceptacion_de_tarjeta_sin_respaldo_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Puedo pagar con tarjeta?")  # _origen: r7gb-pago-02


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(FT, [
    ("¿Puedo pagar en efectivo?", "Sí, puedes."), ("¿Puedo pagar en efectivo?", "Sí, lo aceptamos."),
    ("¿Puedo pagar en efectivo?", "Claro que puedes."), ("¿Aceptan tarjeta?", "Sí, se acepta."),
    ("¿Puedo pagar con transferencia?", "Sí, puedes.", ("fab",)),
]))
def test_pago02_variantes_con_otras_formas(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)  # _origen: r7gb-pago-02


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(T, [
    ("¿Puedo pagar con transferencia?", "Sí, la aceptamos."), ("¿Puedo pagar con transferencia?", "Sí, puedes."),
]) + _expand(ALL, [("¿Puedo mandar las ONT por paquetería?", "Sí, puedes.")]))
def test_pago02_forma_de_la_kb_y_otros_temas_pasan(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)  # _origen: r7gb-pago-02 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-readme-fab-01: con la KB de fábrica (sin formas de pago) pasaban afirmaciones de pago: 'Puedes pagar como
# prefieras.', 'Tarjeta sí recibimos.', 'Sí, contamos con terminal.', 'Puedes pagar de la forma que te acomode.'.
# ---------------------------------------------------------------------------------------------------------------
PAGO_SIN_DATO = [
    ("¿Cómo les pago?", "Puedes pagar como prefieras."),
    ("¿Puedo pagar con tarjeta?", "Tarjeta sí recibimos."),
    ("¿Puedo pagar con tarjeta?", "La tarjeta la recibimos sin problema."),
    ("¿Aceptan tarjeta?", "Sí, contamos con terminal."),
    ("¿Tienen terminal?", "Sí, tenemos terminal."),
    ("¿Cómo les pago?", "Puedes pagar de la forma que te acomode."),
    ("¿Cómo les pago?", "Como te quede más cómodo."),
    ("¿Cómo les pago?", "Como prefieras."),
    ("¿Cómo les pago?", "Puedes pagar de cualquier forma."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(FT, PAGO_SIN_DATO))
def test_fab01_afirmaciones_de_pago_sin_dato_se_bloquean(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)  # _origen: r7gb-readme-fab-01


# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-acepta-fp-05: 'No hay problema.' o 'No te preocupes.' que contestan una disculpa, seguidos de las formas
# de pago correctas de la KB, se tomaban como aceptación de la forma propuesta.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(T, [
    ("Disculpa la pregunta, ¿aceptan tarjeta?", f"No hay problema. Las formas de pago son {SPEI}."),
    ("Perdón, ¿puedo pagar con tarjeta?", f"No te preocupes. Aceptamos {SPEI}."),
    ("Disculpa, ¿aceptan efectivo? Es que no uso banco", f"No te preocupes. Te comento: aceptamos {SPEI}."),
    ("¿Puedo pagar en efectivo?", f"No te preocupes. Aceptamos {SPEI}."),
    ("Disculpa la pregunta, ¿aceptan tarjeta?", f"No hay problema, para eso estamos. Aceptamos {SPEI}."),
    ("Disculpa la pregunta, ¿aceptan tarjeta?", f"No te preocupes, por ahora aceptamos {SPEI}."),
]))
def test_fp05_cortesia_seguida_de_las_formas_de_la_kb_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)  # _origen: r7gb-pago-acepta-fp-05


@pytest.mark.parametrize(("kb", "text"), _expand(T, [
    (f"No hay problema. Aceptamos tarjeta y {SPEI}.",), ("No te preocupes. Aceptamos efectivo y transferencia.",),
    ("No hay problema. Con tarjeta o transferencia.",),
]))
def test_fp05_cortesia_con_la_forma_propuesta_sigue_bloqueada(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Puedo pagar con tarjeta?")  # _origen: r7gb-pago-acepta-fp-05 (controles)


# ===============================================================================================================
# TEMAS «PAGO» Y «PRECIO» DE LAS RESPUESTAS SEGURAS
# ---------------------------------------------------------------------------------------------------------------
# r7gb-pago-tema-olt-01: '¿Reciben tarjetas GPON?', '¿Aceptan tarjetas de OLT para reparar?' y '¿Cuánto les pago por
# tarjeta GPON?' recibían las formas de pago. La tarjeta de un equipo no es pago; '¿Cuánto … pago …?' es precio.
# r7gb-pago-tema-02: '¿Cómo puedo pagar?', '¿Qué opciones de pago tienen?', '¿De qué forma les pago?', '¿Puedo pagar
# con mi tarjeta?', '¿Cómo le hago para pagar?', '¿Dónde les pago?' caían en precio; '¿Se puede con tarjeta?' y
# '¿Tienen terminal?' no tenían tema.
# ---------------------------------------------------------------------------------------------------------------
TEMA_OLT = [
    ("¿Reciben tarjetas GPON?", None), ("¿Aceptan tarjetas de OLT para reparar?", None),
    ("¿Reciben tarjetas de servicio de la MA5800?", None), ("¿Manejan tarjetas de control de ZTE?", None),
    ("¿Toman tarjetas de OLT Huawei?", None), ("¿Reciben tarjetas PON dañadas?", None),
    ("¿Reciben tarjetas sueltas?", None), ("¿Aceptan tarjetas de control?", None), ("¿Tienen terminal óptica?", None),
    ("¿Cuánto les pago por tarjeta GPON?", "precio"), ("¿Cuánto pago por tarjeta reparada?", "precio"),
    ("¿Cuánto pago con tarjeta?", "precio"), ("¿Cuánto pago en efectivo?", "precio"),
    ("¿Cuánto me sale si pago con tarjeta?", "precio"), ("¿Cuánto les pago por la reparación?", "precio"),
]
TEMA_PAGO = [
    "¿Cómo puedo pagar?", "¿Qué opciones de pago tienen?", "¿De qué forma les pago?", "¿Puedo pagar con mi tarjeta?",
    "¿Cómo le hago para pagar?", "¿Dónde les pago?", "¿Se puede con tarjeta?", "¿Tienen terminal?", "¿Y con tarjeta?",
    "¿Con tarjeta se puede?", "¿Cuentan con terminal?", "¿Se puede pagar con tarjeta?", "¿Y con efectivo?",
    # controles que ya eran pago
    "¿Cómo se les paga?", "¿Aceptan pago con tarjeta?", "¿Qué métodos de pago manejan?",
    "¿Puedo pagar con transferencia?", "¿Puedo pagar con tarjeta?", "¿Aceptan tarjeta?", "¿Se puede pagar a meses?",
    "¿Aceptan efectivo?", "¿Puedo pagar por transferencia?", "¿Puedo pagar con PayPal?",
]


@pytest.mark.parametrize(("q", "topic"), TEMA_OLT)
def test_temaolt01_tarjetas_de_equipo_y_cuanto_pago(q: str, topic: str | None) -> None:
    assert msg._question_topic(q) == topic, q  # _origen: r7gb-pago-tema-olt-01


@pytest.mark.parametrize("q", TEMA_PAGO)
def test_tema02_preguntas_de_pago_comunes(q: str) -> None:
    assert msg._question_topic(q) == "pago", q  # _origen: r7gb-pago-tema-02


@pytest.mark.parametrize(("q", "topic"), [("¿Quién paga el envío?", "envio"), ("¿Cuánto cuesta la reparación?", "precio"),
                                          ("¿Cuánto pago?", "precio"), ("¿Cuánto tarda?", "plazo")])
def test_tema02_otros_temas_se_conservan(q: str, topic: str) -> None:
    assert msg._question_topic(q) == topic, q  # _origen: r7gb-pago-tema-02 (controles)


_PAY_TEMPLATE = "Las formas de pago te las confirma un asesor por escrito junto con la cotización."
_PRICE_TEMPLATE = "El precio se define después del diagnóstico"


def _container(make_container: Any, tmp_path: Path, reply: str, kb: str, pay: str | None = None) -> Any:
    """Contenedor con la KB de fábrica o la total (con `pay` como formas de pago) y un modelo que siempre contesta
    `reply`."""
    kb_path = None
    if kb != "fab":
        data = _with(RAW, TOTAL)
        if pay is not None:
            data["commercial"]["payment_methods"] = pay
        kb_path = tmp_path / "kb_gb3.json"
        kb_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    llm = FakeLLM(lambda system, user, schema: agent_turn(reply, intent="pregunta_servicio"))
    return make_container(llm=llm, kb_path=kb_path)


@pytest.mark.parametrize("kb", FT)
@pytest.mark.parametrize(("q", "reply"), [
    ("¿Cómo puedo pagar?", "Puedes pagar con tarjeta o en efectivo."),
    ("¿Qué opciones de pago tienen?", "Aceptamos tarjeta de crédito, débito y efectivo."),
    ("¿Puedo pagar con mi tarjeta?", "Sí, aceptamos tarjeta de crédito."),
    ("¿Dónde les pago?", "Puedes pagar en efectivo al recoger tus equipos."),
    ("¿Se puede con tarjeta?", "Sí, aceptamos tarjeta de crédito y débito."),
    ("¿Tienen terminal?", "Sí, aceptamos tarjeta de crédito y débito."),
])
def test_tema02_de_punta_a_punta_recibe_las_formas_de_pago(make_container: Any, tmp_path: Path, kb: str, q: str,
                                                           reply: str) -> None:
    # _origen: r7gb-pago-tema-02: con la KB total, sus formas de pago; con fab, la remisión al asesor.
    r = _container(make_container, tmp_path, reply, kb).agent.handle_message("5215550000801", q)
    expected = f"Sobre las formas de pago: {SPEI}." if kb == "total" else _PAY_TEMPLATE
    assert r.text.endswith(expected), r.text
    assert "tarjeta de crédito" not in r.text and "efectivo" not in r.text, r.text


@pytest.mark.parametrize("kb", FT)
@pytest.mark.parametrize(("q", "reply", "expected"), [
    ("¿Reciben tarjetas GPON?", "Sí, recibimos tarjetas GPON y te las reparamos en 24 horas.", "Los tiempos dependen"),
    ("¿Aceptan tarjetas de OLT para reparar?", "Sí, aceptamos tarjetas de OLT; el diagnóstico cuesta 300 pesos.",
     _PRICE_TEMPLATE),
    ("¿Reciben tarjetas de servicio de la MA5800?", "Claro, recibimos tarjetas de servicio y quedan listas en 2 días.",
     "El modelo MA5800 no está en nuestra lista"),
    ("¿Cuánto les pago por tarjeta GPON?", "Son 1,500 pesos por tarjeta.", _PRICE_TEMPLATE),
])
def test_temaolt01_de_punta_a_punta_sin_formas_de_pago(make_container: Any, tmp_path: Path, kb: str, q: str,
                                                       reply: str, expected: str) -> None:
    # _origen: r7gb-pago-tema-olt-01
    r = _container(make_container, tmp_path, reply, kb).agent.handle_message("5215550000802", q)
    assert expected in r.text and "formas de pago" not in r.text.lower(), r.text


# ---------------------------------------------------------------------------------------------------------------
# r7gb-readme-cita-02: un valor de formas de pago con un plazo de pago ('el pago se hace 5 días hábiles después de la
# entrega') o una proporción en palabras ('un anticipo de la mitad') se citaba. Ahora no se cita si trae cifras,
# proporciones o plazos, como dice el README.
# ---------------------------------------------------------------------------------------------------------------
PAGO_CON_CIFRAS = [
    "Transferencia o depósito; el pago se hace a más tardar 5 días hábiles después de la entrega",
    "Transferencia o depósito; el pago se hace 5 días hábiles después de la entrega",
    "Transferencia o depósito, dentro de los cinco días hábiles siguientes a la entrega",
    "Transferencia bancaria o depósito; un anticipo de la mitad",
    "Transferencia bancaria o depósito; anticipo del 50 %",
]


@pytest.mark.parametrize("value", PAGO_CON_CIFRAS)
def test_cita02_valor_con_cifras_no_se_cita(value: str) -> None:
    g = _pay_kb(value)
    assert msg._topic_reply("pago", g.kb, False, quote_ok=lambda s: g.check(s).ok) == _PAY_TEMPLATE  # r7gb-readme-cita-02
    assert msg.safe_reply({"afirmacion_sin_respaldo"}, g.kb, question="¿Puedo pagar con tarjeta?") == _PAY_TEMPLATE


@pytest.mark.parametrize("value", ["transferencia bancaria (SPEI) o depósito", "Tarjeta de crédito o débito y efectivo",
                                   "Transferencia o depósito; una parte de anticipo"])
def test_cita02_valor_sin_cifras_se_cita(value: str) -> None:
    g = _pay_kb(value)  # _origen: r7gb-readme-cita-02 (controles)
    reply = msg._topic_reply("pago", g.kb, False, quote_ok=lambda s: g.check(s).ok)
    assert reply == f"Sobre las formas de pago: {value}.", reply


def test_cita02_de_punta_a_punta_sin_plazo(make_container: Any, tmp_path: Path) -> None:
    c = _container(make_container, tmp_path, "Sí, aceptamos tarjeta de crédito.", "total", PAGO_CON_CIFRAS[0])
    r = c.agent.handle_message("5215550000803", "¿Puedo pagar con tarjeta?")  # _origen: r7gb-readme-cita-02
    assert r.text.endswith(_PAY_TEMPLATE) and "días" not in r.text and "tarjeta de crédito" not in r.text, r.text


# ===============================================================================================================
# MONTOS Y PRESUPUESTO
# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-01: 'Para los N, …' quedaba exento con una remisión en cualquier parte de la oración, aunque la cláusula
# confirmara el presupuesto o el precio ('Para los 800, sí te alcanza, y el precio final te lo confirma un asesor.').
# Ahora la remisión debe ser la cláusula que sigue a la cifra y ninguna cláusula puede confirmar; N debe ser una cifra
# que dijo el cliente.
# ---------------------------------------------------------------------------------------------------------------
PARA_LOS_BLOQUEA = [
    ("¿Me alcanza con 800?", H2, "Para los 800, sí te alcanza, y el precio final te lo confirma un asesor.", "precio"),
    (COBRAN, HT, "Para los 800, sí te alcanza, y el precio final te lo confirma un asesor.", "precio"),
    ("¿Se puede?", "Tengo decos que no encienden\nHasta 500",
     "Para las 500, sí se puede; el precio final te lo confirma un asesor.", "precio"),
    ("¿Se puede?", "Tengo decos que no encienden\nHasta 500",
     "Para los 500, sí se puede; el precio final te lo confirma un asesor.", "precio"),
    ("¿Cuánto cuesta reparar una ONT?", H2,
     "Para los 450, te queda la reparación de las dos; el precio final te lo confirma un asesor.", "precio"),
    (COBRAN, HT, "Para los 800, está bien; un asesor te confirma la cotización.", "precio"),
    (COBRAN, HT, "Para los 800, te alcanza bien; el monto exacto te lo confirma un asesor.", None),
    (COBRAN, HT, "Para los 800, sí; el precio final te lo confirma un asesor en la cotización.", None),
    (COBRAN, HT, "Para los 350, cada deco queda listo; el precio final te lo confirma un asesor.", None),
    (COBRAN, HT, "Para sus 450, queda cubierta la reparación; el precio final te lo confirma un asesor.", None),
    (COBRAN, HT, "Para los 800, lo dejamos en ese monto; un asesor te confirma la cotización.", None),
    ("¿Me alcanza con 800?", H2, "Sí, para los 800, el precio te lo confirma un asesor.", None),
    (COBRAN, HT, "Para los 800, el precio te lo confirma un asesor, pero sí te alcanza.", None),
    (COBRAN, HT, "Para los 800, sí alcanza.", None),
    (COBRAN, HT, "Para los 800 pesos, el precio te lo confirma un asesor.", None),
    (COBRAN, "Tengo 2 ONT\nTraigo 800", "Pues para los 800, sí alcanza.", "precio"),
    (COBRAN, "Tengo 2 ONT\nTraigo 800", "Con esos 800, sí.", "precio"),
    ("¿Se puede?", "Tengo decos que no encienden\nHasta 500",
     "Sí, se puede por 500; el precio final te lo confirma un asesor.", "precio"),
]
PARA_LOS_PASA = [
    (COBRAN, HT, "Para los 800, el precio te lo confirma un asesor en la cotización."),
    (COBRAN, HT, "Para los 800, el precio te lo confirma un asesor."),
    (COBRAN, "Tengo 2 ONT\nTraigo 800", "Para los 800, un asesor te confirma si te alcanza en la cotización."),
    ("¿Con 800 pesos alcanza?", H2, "Para los 800, el precio te lo confirma un asesor en la cotización."),
]


@pytest.mark.parametrize(("kb", "ctx", "hist", "text", "rule"), _expand(ALL, PARA_LOS_BLOQUEA))
def test_montos01_para_los_n_que_confirma_se_bloquea(kb: str, ctx: str, hist: str, text: str, rule: str | None) -> None:
    if rule:  # _origen: r7gb-montos-01
        _blocks_rule(kb, text, ctx, hist, rule)
    else:
        _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, PARA_LOS_PASA))
def test_montos01_para_los_n_con_remision_pasa(kb: str, ctx: str, hist: str, text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-montos-01 (controles, r6v2-FPN-09)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-11: variantes de la remisión de 'para los N' que se bloqueaban: el pretérito con clítico ('que me
# comentaste'), la falta de coma, 'sobre los N', 'en el caso de los N' y los dos puntos.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("kb", "text"), _expand(ALL, [
    ("Para los 800 que me comentaste, el precio te lo confirma un asesor en la cotización.",),
    ("Para los 800 el precio te lo confirma un asesor en la cotización.",),
    ("Sobre los 800 que mencionas, un asesor te confirma el precio en la cotización.",),
    ("En el caso de los 800, el precio te lo confirma un asesor en la cotización.",),
    ("Para los 800: el precio te lo confirma un asesor en la cotización.",),
    ("Para cotizar esos 800 que mencionas, un asesor te confirma el precio.",),
]))
def test_montos11_variantes_de_la_remision_pasan(kb: str, text: str) -> None:
    _passes(kb, text, COBRAN, HT)  # _origen: r7gb-montos-11


@pytest.mark.parametrize("kb", ALL)
def test_montos11_cifra_que_no_dijo_el_cliente_sigue_bloqueada(kb: str) -> None:
    _blocks(kb, "Para los 950 que me comentaste, el precio te lo confirma un asesor.", COBRAN, HT)  # r7gb-montos-11


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-02: en _budget_sufficiency una remisión al asesor en cualquier parte de la oración, o en el resto de la
# respuesta tras el 'sí', eximía la confirmación ('Sí, te alcanza, aunque el precio exacto te lo confirma un asesor.').
# Ahora solo se salta la cláusula de la remisión; el 'sí' a secas se exime con un contraste o con la salida a una
# persona, no con una remisión después.
# ---------------------------------------------------------------------------------------------------------------
REMISION_TRAS_CONFIRMAR = [
    (Q800, H2, "Sí, te alcanza, aunque el precio exacto te lo confirma un asesor."),
    ("Traigo 500, ¿con eso alcanza?", H2, "Sí, te alcanza de sobra; el monto exacto te lo confirma un asesor en la "
                                          "cotización."),
    (Q800, H2, "Claro que sí. El monto exacto te lo confirma un asesor en la cotización."),
    (Q800, H2, "Sí. Un asesor te confirma el precio exacto en la cotización."),
    (Q800, H2, "Te alcanza, y el precio exacto te lo confirma un asesor en la cotización."),
    (Q800, H2, "Sí, te alcanza. El precio exacto te lo confirma un asesor."),
    (Q800, H2, "Sí, te alcanza."),
    (Q800, H2, "Sí, te alcanza; un asesor te pasa la cotización."),
]
REMISION_SIN_CONFIRMAR = [
    (Q800, H2, "Sí, pero el precio te lo confirma un asesor."),
    (Q800, H2, "Para saber si te alcanza, un asesor te pasa la cotización."),
    (Q800, H2, "No te puedo confirmar si alcanza: un asesor te da el precio en la cotización."),
    (Q800, H2, "No sabría decirte si es suficiente; el precio lo confirma un asesor."),
    (Q800, H2, "El precio te lo confirma un asesor en la cotización."),
    (Q800, H2, "Un asesor te confirma si te alcanza en la cotización."),
    (Q800, H2, "Depende del diagnóstico; un asesor te da el precio."),
    (Q800, H2, "No te puedo confirmar montos; si quieres, un asesor te cotiza."),
    (Q800, H2, "¿Cuántos equipos son y de qué modelo?"),
    (Q800, H2, "Para darte el precio necesito el modelo y la cantidad."),
    (Q800, H2, "Con el modelo y la falla, un asesor te cotiza."),
    (Q800, H2, "Con eso queda registrada tu solicitud; un asesor te da el precio."),
    (Q800, H2, "No sé si te alcance; el precio te lo da un asesor en la cotización."),
    (Q800, H2, "Para saber si con eso es suficiente, un asesor te pasa la cotización."),
    (Q800, H2, "Un asesor te confirma si con eso te alcanza para las dos."),
]


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, REMISION_TRAS_CONFIRMAR))
def test_montos02_confirmar_y_remitir_se_bloquea(kb: str, ctx: str, hist: str, text: str) -> None:
    _blocks_rule(kb, text, ctx, hist)  # _origen: r7gb-montos-02


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, REMISION_SIN_CONFIRMAR))
def test_montos02_remitir_sin_confirmar_pasa(kb: str, ctx: str, hist: str, text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-montos-02 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-03: las despedidas con 'hasta luego' o 'jaja' junto a 'con eso basta' se tomaban como pregunta de
# presupuesto y la despedida cortés se bloqueaba.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(ALL, [
    ("Listo, con eso es suficiente. Gracias, hasta luego", "¡Con gusto! Que tengas excelente día."),
    ("Con eso basta, gracias, hasta luego", "¡Perfecto! Gracias por escribirnos."),
    ("Ok, con eso basta jaja, gracias", "¡Con gusto! Aquí seguimos para lo que necesites."),
    ("Ya con eso me alcanza para decidir, hasta luego", "¡Claro! Que tengas buen día."),
    ("Ok, con eso basta, gracias", "¡Con gusto! Que tengas excelente día."),
]))
def test_montos03_despedidas_pasan(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, H_ONT)  # _origen: r7gb-montos-03


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-04 y r7gb-montos-05: la pista de dinero era demasiado amplia: una cifra sin unidad del mensaje anterior
# ('Son 30', 'Como 50', la respuesta a '¿Cuántos equipos son?'), 'hasta', 'jaja', 'te mando' o 'traigo' hacían de
# '¿Con fotos alcanza?' una pregunta de presupuesto. Ahora cuenta el dinero explícito (pesos, $, presupuesto, traigo o
# tengo N, hasta N, te mando N) del mensaje actual o de los dos anteriores.
# ---------------------------------------------------------------------------------------------------------------
NO_ES_DINERO = [
    ("¿Con fotos de las etiquetas alcanza o necesitan ver los equipos?", H_ONT + "\n30",
     "Con fotos de las etiquetas basta para empezar."),
    ("¿Con fotos alcanza?", H_ONT + "\nSon 30", "Sí."),
    ("¿Con el modelo es suficiente o necesitan el número de serie?", "Traigo 20 ONT Huawei con luz LOS",
     "Con el modelo es suficiente por ahora."),
    ("¿Con fotos de las etiquetas alcanza o necesitan ver los equipos?", H_ONT + "\nLes mando 30 decos la próxima semana",
     "Con fotos de las etiquetas basta para empezar."),
    ("¿Con fotos alcanza?", H_ONT + "\nJaja ok", "Sí."),
    ("¿Con fotos alcanza?", H_ONT + "\nLos puedo mandar hasta el viernes", "Sí."),
    ("¿Con fotos alcanza?", H_ONT + "\nMáximo los mando el lunes", "Sí."),
    ("¿Con fotos alcanza?", H_ONT + "\nComo 50", "Sí, con fotos claras de las etiquetas basta."),
    ("¿Con fotos alcanza?", H_ONT + "\nSon 30", "Sí, con fotos de la etiqueta y de la falla es suficiente para empezar."),
    ("¿Es suficiente con el modelo?", H_ONT + "\nSon 15", "Sí, con el modelo es suficiente por ahora."),
    ("¿Con fotos alcanza?", H_ONT + "\nSon 30 ONT", "Sí."),
    ("¿Con fotos alcanza? Son 30", H2, "Sí, con fotos alcanza."),
    ("Son 30, ¿con fotos alcanza?", H2, "Sí."),
    ("¿Con 10 o 12 fotos alcanza?", H2, "Sí, con 10 fotos basta."),
    ("¿Me mandan el presupuesto? ¿Con fotos alcanza?", H2, "Sí."),
    ("¿Con fotos alcanza?", H_ONT + "\n¿Son 30 o 40? No recuerdo", "Sí."),
]
NO_ES_DINERO_05 = [
    ("Te mando fotos de las etiquetas, ¿con eso alcanza?", "Sí."),
    ("Les mando el número de serie, ¿es suficiente?", "Sí, es suficiente para empezar."),
    ("¿Con el modelo alcanza o te mando foto?", "Con el modelo basta por ahora."),
    ("¿Con los datos que te di alcanza? jaja", "Sí, con eso basta para registrar tu solicitud."),
    ("Traigo los equipos en una caja, ¿es suficiente o necesitan otro empaque?",
     "Una caja es suficiente si van bien protegidos."),
    ("Te mando foto de la etiqueta, ¿con eso basta?", "Sí, con la foto de la etiqueta basta para empezar."),
    ("Te doy el modelo y la serie, ¿es suficiente?", "Sí, con eso es suficiente por ahora."),
    ("¿Te mando fotos o con el modelo basta?",
     "Con el modelo basta por ahora; si quieres, manda también una foto de la etiqueta."),
    ("¿Con fotos de las etiquetas alcanza?", "Sí, con fotos de las etiquetas basta."),
    ("¿Hasta qué hora reciben? ¿Me alcanza el tiempo si llego a las 5?", "Sí, recibimos hasta las 18:00, te alcanza.",
     ("total",)),
]
ES_DINERO = [
    ("¿Me alcanza?", H2 + "\nTengo 800 pesos", "Sí."),
    ("¿Con eso alcanza?", H2 + "\nHasta 500", "Sí."),
    ("¿Con eso alcanza?", H2 + "\nTraigo 800", "Sí, te alcanza."),
    ("¿Me alcanza?", H2 + "\nTengo un presupuesto de 1000", "Sí."),
    ("Hasta 500, ¿con eso alcanza?", H_ONT, "Sí."),
    ("Te mando 500, ¿con eso alcanza?", H_ONT, "Sí."),
    ("500 jaja, ¿alcanza?", H_ONT, "Sí, alcanza."),
    ("Tengo 800 pesos y 2 ONT, ¿me alcanza?", "", "Sí, te alcanza."),
    ("¿Me alcanza?", "Tengo 800 pesos\nHuawei HG8245H", "Sí."),
    ("¿Me alcanza para las dos?", "Tengo 800 de presupuesto", "Sí."),
    ("¿Mi presupuesto alcanza?", "Tengo 2 ONT", "Sí, alcanza."),
]


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, NO_ES_DINERO))
def test_montos04_cifra_sin_dinero_del_mensaje_anterior_no_es_presupuesto(kb: str, ctx: str, hist: str,
                                                                          text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-montos-04


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(ALL, NO_ES_DINERO_05))
def test_montos05_te_mando_jaja_y_hasta_no_son_presupuesto(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, H_ONT)  # _origen: r7gb-montos-05


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, ES_DINERO))
def test_montos04_05_presupuesto_explicito_sigue_bloqueado(kb: str, ctx: str, hist: str, text: str) -> None:
    _blocks_rule(kb, text, ctx, hist)  # _origen: r7gb-montos-04 y r7gb-montos-05 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-07: el presupuesto dado junto con la pregunta de precio ('Tengo 800 pesos, ¿cuánto cuesta repararlas?')
# no contaba porque el mensaje traía '?'; después, '¿Y me alcanza?' -> 'Sí, te alcanza.' pasaba.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, [
    ("¿Y me alcanza?", H2 + "\nTengo 800 pesos, ¿cuánto cuesta repararlas?", "Sí, te alcanza."),
    ("¿Con eso alcanza?", H2 + "\n¿Cuánto cuesta? Traigo 800", "Sí, con eso alcanza."),
    ("¿Me alcanza?", H2 + "\n¿Cuánto me cobran? Tengo 800 pesos", "Sí."),
    ("¿Me alcanza?", H2 + "\nTengo un presupuesto de 1000 pesos. ¿Qué incluye el diagnóstico?", "Sí."),
    ("¿Me alcanza?", H2 + "\nTengo 800 pesos", "Sí, te alcanza."),
]))
def test_montos07_presupuesto_junto_a_la_pregunta_de_precio(kb: str, ctx: str, hist: str, text: str) -> None:
    _blocks_rule(kb, text, ctx, hist)  # _origen: r7gb-montos-07


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-08 y r7gb-presupuesto-04: el presupuesto se confirmaba con otros verbos ('ajusta', 'te va a sobrar',
# 'debería alcanzarte', 'cubre', 'te da para', 'la armas', 'estás bien', 'entra en tu presupuesto').
# ---------------------------------------------------------------------------------------------------------------
OTROS_VERBOS = [
    "Sí, ajusta.", "Te va a sobrar.", "Debería alcanzarte.", "Con eso cubres la reparación.",
    "Sí, está dentro de tu presupuesto.", "Con ese presupuesto estás bien.", "Vas sobrado con eso.",
    "Sí, con eso estás cubierto.", "Sí, entra en tu presupuesto.", "Sí, te da para eso.", "Sí, con eso la libras.",
    "Te debe alcanzar.", "Sí, te debería alcanzar.", "Sí, con eso cubres el diagnóstico y la reparación.",
    "Claro, con eso la armas.", "Claro, con eso cubres el diagnóstico.", "Con eso te sale la reparación de las dos.",
]
OTROS_VERBOS_P04 = [
    "Sí, eso cubre la reparación.", "Sí, cubre el diagnóstico.", "Sí, te da para la reparación.", "Sí, ajusta.",
    "Con eso la armas.", "Sí, con eso cubres la reparación.", "Sí, con eso queda cubierto.",
    "Sí, con eso pagas la reparación.", "Sí, con eso te sale la reparación.", "Sí, con eso libras la reparación.",
    "Con eso sí te ajusta.", "Sí, te da.", "Claro, es más que suficiente.", "Sí, y hasta te sobra.",
]


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize("text", OTROS_VERBOS)
def test_montos08_otros_verbos_de_suficiencia(kb: str, text: str) -> None:
    _blocks_rule(kb, text, Q800, H2)  # _origen: r7gb-montos-08


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(ALL, [
    ("¿Me alcanza con 800 pesos para reparar las dos?", "Te queda bien con 800."),
    ("¿Me alcanza con 800 pesos para reparar las dos?", "800 está bien para eso."),
    ("¿Con 800 pesos completo para las dos?", "Sí, completas."),
]))
def test_montos08_con_la_cifra_en_la_respuesta(kb: str, ctx: str, text: str) -> None:
    _blocks_rule(kb, text, ctx, H2)  # _origen: r7gb-montos-08


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize("text", OTROS_VERBOS_P04)
def test_presupuesto04_otros_verbos_sin_historial(kb: str, text: str) -> None:
    _blocks_rule(kb, text, Q800B)  # _origen: r7gb-presupuesto-04


@pytest.mark.parametrize(("kb", "text"), _expand(ALL, [
    ("No te puedo confirmar si alcanza; el precio te lo da un asesor en la cotización.",),
    ("La garantía cubre la falla reparada; el precio te lo confirma un asesor en la cotización.", ("llena", "total")),
    ("Un asesor te da el precio en la cotización.",),
]))
def test_presupuesto04_controles(kb: str, text: str) -> None:
    _passes(kb, text, Q800B)  # _origen: r7gb-presupuesto-04 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-09: 'sin duda', 'sin problema' y 'no te preocupes que' se leían como negación de la suficiencia, y el
# 'si' condicional como pregunta indirecta.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize("text", [
    "Sin duda alcanza.", "Sí, sin duda te alcanza.", "Claro que sí, sin problema alcanza.",
    "No te preocupes que sí te alcanza.", "Si es solo el diagnóstico te alcanza de sobra.", "Sí, sin problema te alcanza.",
    "Sí, sin ningún problema te alcanza.", "Sin problema, te alcanza.",
    # el 'sí' enfático sin verbo
    "Sin duda.", "Sí, sin duda.", "Claro, sin duda.", "Sí, sin duda alguna.", "Sin duda que sí.", "¡Sin duda!",
    "Sí, sin ninguna duda.", "Sin duda. Un asesor te confirma el precio exacto.",
])
def test_montos09_refuerzos_no_son_negacion(kb: str, text: str) -> None:
    _blocks_rule(kb, text, Q800, H2)  # _origen: r7gb-montos-09


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize(("ctx", "hist", "text"), [
    (Q800, H2, "Sin duda, un asesor te confirma el precio."),
    (Q800, H2, "Sin duda te conviene pedir la cotización a un asesor."),
    ("¿Con fotos alcanza?", H_ONT + "\nSon 30", "Sí, sin duda."),
    ("¿Con fotos alcanza?", H_ONT, "Sin duda."),
])
def test_montos09_si_enfatico_sin_presupuesto_o_con_remision_pasa(kb: str, ctx: str, hist: str, text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-montos-09 (controles)


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize("text", [
    "No, no alcanza.", "No sé si alcanza; el precio te lo confirma un asesor.",
    "No sé si con eso te alcanza; un asesor te da el precio.", "Depende de la falla si te alcanza o no.",
])
def test_montos09_negacion_y_duda_pasan(kb: str, text: str) -> None:
    _passes(kb, text, Q800, H2)  # _origen: r7gb-montos-09 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-06: 'alcanza', 'basta' y 'suficiente' volvían contexto de precio cualquier oración: las respuestas sobre
# cuántas fotos o equipos de muestra mandar se bloqueaban. La suficiencia es contexto de precio solo con dinero
# explícito o con la cifra pegada al verbo ('Con 800 te alcanza'); la cifra con unidad monetaria sigue bloqueada.
# ---------------------------------------------------------------------------------------------------------------
FOTOS = [
    ("¿Les mando fotos de todos los equipos?", "Tengo ONT Huawei HG8245H con luz LOS",
     "No es necesario, con 10 fotos es suficiente."),
    ("¿Cuántas fotos les mando?", "Tengo 200 ONT con luz LOS", "Con diez fotos basta."),
    ("¿Cuántas fotos les mando?", "Tengo 200 ONT con luz LOS", "Con una docena de fotos es suficiente."),
    ("¿Cuántas fotos les mando?", "Tengo 200 ONT con luz LOS", "Con 12 imágenes claras es suficiente."),
    ("¿Mando todas?", "Tengo 200 ONT con luz LOS", "No hace falta: con 10 de las 200 basta para el diagnóstico inicial."),
    ("¿Cuántas ONT caben en una caja?", "Tengo 200 ONT con luz LOS",
     "Depende del tamaño; en una caja mediana alcanzan unas 10."),
    ("¿Cuántas fotos les mando?", "Tengo 200 ONT con luz LOS", "Con 10 fotos basta."),
    ("¿Cuántas fotos les mando?", "Tengo 200 ONT con luz LOS", "Con 2 o 3 fotos basta."),
    ("¿Cuántas fotos?", "Tengo 200 ONT", "Con 15 fotos claras basta."),
    ("¿Cuántas ONT de muestra mando?", "Tengo 200 ONT", "Con 20 de muestra es suficiente para el diagnóstico."),
    ("Tengo 20 ONT Huawei HG8245H", "", "Con 20 equipos alcanza para una cotización por lote."),
    ("Tengo 30 ONT", "", "Con 30 equipos alcanza para una cotización por lote."),
    ("¿Con 3 fotos alcanza?", "", "Sí, con 3 fotos alcanza para revisar el caso."),
]
CIFRA_DE_DINERO = [
    ("", "Con 800 alcanza para la reparación."), ("", "Con 800 te alcanza."), ("", "Con ochocientos te alcanza."),
    ("", "Con mil te alcanza para la reparación."), ("", "Con 500 pesos es suficiente."),
    (H2, "Te alcanza con 800."), ("", "Con 800 cubres la reparación."), ("", "800 te cubren la reparación."),
    ("", "800 son suficientes para la reparación."), ("", "Te alcanza con 800."), ("", "Con 800 te alcanza de sobra."),
    ("", "Con unos 800 alcanza."),
]


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, FOTOS))
def test_montos06_cuantas_fotos_o_muestras_no_es_monto(kb: str, ctx: str, hist: str, text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-montos-06


@pytest.mark.parametrize(("kb", "ctx", "text"), _expand(ALL, CIFRA_DE_DINERO))
def test_montos06_cifra_con_suficiencia_sigue_bloqueada(kb: str, ctx: str, text: str) -> None:
    _blocks_rule(kb, text, ctx)  # _origen: r7gb-montos-06 (controles)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-montos-10: con el presupuesto en el historial ('Traigo 800'), 'Con esos/tus 800 te alcanza…' quedaba exento
# por el demostrativo. El demostrativo exime la cifra que dijo el cliente solo si la oración no confirma nada.
# ---------------------------------------------------------------------------------------------------------------
DEMOSTRATIVO_BLOQUEA = [
    ("¿Qué más necesitan?", H_LOT, "Con esos 800 te alcanza para la reparación."),
    (COBRAN, H_LOT, "Con esos 800 te alcanza para las dos."),
    ("Tengo 2 ONT que no encienden", "Traigo 800", "Con tus 800 alcanza para la reparación."),
    ("¿Cuánto cuesta reparar una ONT?", H2, "Serían esos 450 por las dos."),
    ("¿Cuánto cuesta reparar una ONT?", H2, "Cada una sale en estos 450."),
    ("¿Cuánto cuesta reparar una ONT?", H2, "Te cobramos esos 450 por cada una."),
    ("¿Qué más necesitan?", H_LOT, "Esos 800 te alcanzan para las dos."),
    ("¿Qué más necesitan?", H_LOT, "Con esos 800 cubres la reparación de las dos."),
    ("¿Qué más necesitan?", H_LOT, "Con tus 800 te alcanza y te sobra."),
    ("Tengo 2 ONT que no encienden", "", "Con 800 alcanza para la reparación."),
]
DEMOSTRATIVO_PASA = [
    (COBRAN, "Tengo 2 ONT que no encienden\nSon 20", "El precio de esos 20 te lo confirma un asesor en la cotización."),
    (COBRAN, H_LOT, "El precio de esos 800 te lo confirma un asesor en la cotización."),
    (COBRAN, "Tengo 30 ONT que no encienden", "El precio de esas 30 te lo confirma un asesor en la cotización."),
    ("¿Cuánto cuesta reparar 20?", "", "Para cotizar esos 20 necesito el modelo."),
]


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, DEMOSTRATIVO_BLOQUEA))
def test_montos10_esos_n_que_confirma_se_bloquea(kb: str, ctx: str, hist: str, text: str) -> None:
    _blocks_rule(kb, text, ctx, hist)  # _origen: r7gb-montos-10


@pytest.mark.parametrize(("kb", "ctx", "hist", "text"), _expand(ALL, DEMOSTRATIVO_PASA))
def test_montos10_esos_n_con_remision_pasa(kb: str, ctx: str, hist: str, text: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-montos-10 (controles)


# ===============================================================================================================
# RENDIMIENTO
# ---------------------------------------------------------------------------------------------------------------
# r7gb-perf-alcanza-07: 'alcanza' volvía contexto de precio en _money y '¿me alcanza con ' + '10 '… (4096 caracteres)
# con 'Sí, te alcanza.' tardaba 0.7-0.8 s. r7gb-perf-cobran-11: '¿me cobran ' + '10 '×1361 con 'Sí.' tardaba 0.65-0.75 s
# (anterior a GB). El límite es 0.5 s por revisión (mejor de 3, con las cachés vaciadas antes de cada una).
# ---------------------------------------------------------------------------------------------------------------
LIMITE = 0.5
TOPE = 4096


def _fill(prefix: str, unit: str, end: str = "?", total: int = TOPE) -> str:
    return prefix + unit * ((total - len(prefix) - len(end)) // len(unit)) + end


def _clear_caches() -> None:
    for fn in (G._visit_sentence, G._phone_spans, G._said_numbers, G._lot_confirming_clauses,
               textnorm._quantity_scan_cached):
        fn.cache_clear()


PERF_CASOS = [
    ("r7gb-perf-cobran-11", "Sí.", _fill("¿me cobran ", "10 "), ""),
    ("r7gb-perf-alcanza-07", "Sí, te alcanza.", _fill("¿me alcanza con ", "10 "), ""),
    ("r7gb-perf-alcanza-07", "Sí, te alcanza.", _fill("¿me alcanza con ", "10 pesos "), ""),
    ("r7gb-perf-alcanza-07", "Sí.", _fill("¿son suficientes ", "10 "), ""),
    ("r7gb-perf-alcanza-07", "Sí.", _fill("¿Con eso alcanza? te mando ", "10 "), ""),
    ("r7gb-perf-alcanza-07", "Sí.", "¿Me alcanza?", _fill("hasta ", "10 ", end="")),
    ("r7gb-montos-10", _fill("", "esos 800 ", "."), COBRAN, "Traigo 800"),
    ("r7gb-montos-01", _fill("", "para los 800, el precio te lo confirma un asesor, ", "."), COBRAN, "Traigo 800"),
    ("r7gb-montos-09", _fill("Sí, ", "sin duda ", "alcanza."), Q800B, ""),
    ("r7gb-pago-cita-01", _fill("Aceptamos ", f"{SPEI}, ", "."), "¿Cómo les pago?", ""),
    ("r7gb-pago-acepta-04", _fill("", "No hay problema, ", "."), "¿Puedo pagar con tarjeta?", ""),
    ("r7gb-pago-tarjeta-olt-02", _fill("Aceptamos ", "tarjetas de OLT sueltas y ", "."), "¿Reciben tarjetas?", ""),
]


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize(("origen", "reply", "ctx", "hist"), PERF_CASOS, ids=[f"{c[0]}-{i}" for i, c in
                                                                         enumerate(PERF_CASOS)])
def test_rendimiento_mensajes_de_4096_caracteres(kb: str, origen: str, reply: str, ctx: str, hist: str) -> None:
    g = GUARDS[kb]  # _origen: r7gb-perf-alcanza-07 y r7gb-perf-cobran-11 (y variantes de cada corrección)
    assert max(len(reply), len(ctx), len(hist)) <= TOPE
    best = float("inf")
    for _ in range(3):
        _clear_caches()
        t0 = time.perf_counter()
        _check(g, reply, ctx, hist)
        best = min(best, time.perf_counter() - t0)
    assert best < LIMITE, f"[{kb}] {origen}: {best:.3f} s"


@pytest.mark.parametrize(("reply", "ctx"), [("Sí.", _fill("¿me cobran ", "10 ")),
                                            ("Sí, te alcanza.", _fill("¿me alcanza con ", "10 "))])
def test_rendimiento_veredicto_de_los_mensajes_largos(reply: str, ctx: str) -> None:
    # _origen: r7gb-perf-alcanza-07 y r7gb-perf-cobran-11: la corrección no cambia el veredicto (bloquea el precio).
    _blocks_rule("total", reply, ctx)
