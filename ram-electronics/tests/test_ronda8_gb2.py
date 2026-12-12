"""Ronda 8 (GB2): horario, días, hora suelta, aviso previo y citas del guardarraíl del chat.

Cada bloque cita el hallazgo de origen (`_origen`, r7gb-...) y trae el caso original, variantes naturales y controles:
las respuestas dañinas parecidas siguen bloqueadas y las legítimas pasan. Se prueba con las tres KB de
tests/test_ronda6_gx.py (fab, llena y total), con KB de horario de fin de semana cerrado y de sábado abierto, sin
historial y con historial (uno neutro para lo que debe pasar; además el de riesgo de la ronda 6 para lo que debe
bloquearse). Las fechas de `today` son fijas: el guardarraíl no lee el reloj del sistema.
"""
from __future__ import annotations

import inspect
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app import guardrails
from app.guardrails import OutputGuardrail
from app.llm import FakeLLM
from tests.conftest import agent_turn
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _guard, _with
from tests.test_ronda6_gx import (
    ALL,
    FL,
    GUARDS,
    H_RIESGO,
    _cases,
    _check,
    _passes,
    _total_with,
)

T = ("total",)
H_EQUIPOS = "Tengo 15 ONT Huawei que no encienden"
HIST_PASA = ("", H_EQUIPOS)
HIST_BLOQUEA = ("", H_EQUIPOS, H_RIESGO)
WEEKDAYS = {0, 1, 2, 3, 4}


def _rules(kb: str | OutputGuardrail, text: str, ctx: str = "", hist: str = "", **kw: Any) -> set[str]:
    g = GUARDS[kb] if isinstance(kb, str) else kb
    return {v.rule for v in _check(g, text, ctx, hist, **kw).violations}


def _blocks_as(kb: str | OutputGuardrail, rule: str | tuple[str, ...], text: str, ctx: str = "", hist: str = "",
               **kw: Any) -> None:
    """Se bloquea por `rule` (o por alguna de las reglas de la tupla: 'el fin de semana' también es 'plazo')."""
    rules = _rules(kb, text, ctx, hist, **kw)
    wanted = (rule,) if isinstance(rule, str) else rule
    assert rules & set(wanted), f"[{kb}] debía bloquearse por {wanted}: {text!r} <- {ctx!r} (reglas: {sorted(rules)})"


DAYS = ("horario", "plazo")  # 'No cerramos el fin de semana' se bloquea como plazo ('fin de semana')


def _rows(kbs: tuple[str, ...], ctx: str, texts: list[str]) -> list[Any]:
    return _cases(kbs, [(ctx, t) for t in texts])


# ===============================================================================================================
# r7gb-horario-01 (alta): «fin de semana cerrado» en la KB contaba sábado y domingo como días de recepción.
# ---------------------------------------------------------------------------------------------------------------
CLOSED_KB = {
    "fin_cerrado": "lunes a viernes de 9:00 a 18:00; fin de semana cerrado",
    "sin_recepcion": "Lunes a viernes de 9:00 a 18:00. El fin de semana no hay recepción.",
    "fines_cerrado": "lunes a viernes de 9:00 a 18:00; fines de semana cerrado",
    "parentesis": "lunes a viernes de 9:00 a 18:00 (sábados y domingos cerrado)",
    "sab_dom": "lunes a viernes de 9:00 a 18:00; sábado y domingo cerrado",
    "no_abrimos": "lunes a viernes de 9:00 a 18:00; no abrimos en fin de semana",
    "cerrado_lista": "lunes a viernes de 9:00 a 18:00 (cerrado sábados, domingos y festivos)",
    "coma": "lunes a viernes de 9:00 a 18:00, sábados y domingos cerrado",
    "primero_cerrado": "Fin de semana: cerrado. Lunes a viernes: 9:00 a 18:00.",
}
CLOSED_GUARDS: dict[str, OutputGuardrail] = {}
for _name, _hours in CLOSED_KB.items():
    CLOSED_GUARDS[f"{_name}-recepcion"] = _total_with("location", "reception_hours", _hours)
    CLOSED_GUARDS[f"{_name}-atencion"] = _total_with("contact", "business_hours", _hours)
    CLOSED_GUARDS[f"{_name}-ambos"] = _guard(_with(RAW, {**TOTAL, "location.reception_hours": _hours,
                                                         "contact.business_hours": _hours}))
CLOSED = sorted(CLOSED_GUARDS)
SAT_OPEN = {
    "sabado_tramo": ("Lunes a viernes, 9:00 a 18:00 h; sábados 9:00 a 13:00 h", {0, 1, 2, 3, 4, 5}),
    "lunes_a_sabado": ("lunes a sábado de 9:00 a 18:00", {0, 1, 2, 3, 4, 5}),
    "todos": ("todos los días de 9:00 a 18:00", {0, 1, 2, 3, 4, 5, 6}),
    "domingo_cerrado": ("lunes a viernes 9 a 18 h, sábados 9 a 14 h, domingos cerrado", {0, 1, 2, 3, 4, 5}),
    "abreviado": ("Lun. a vie. 9:00-18:00, sáb. 9:00-13:00; dom. cerrado", {0, 1, 2, 3, 4, 5}),
    "cerrado_y_sabado": ("lunes a viernes de 9:00 a 18:00; domingo cerrado y sábados de 9:00 a 13:00", {0, 1, 2, 3, 4, 5}),
    "sabado_y": ("lunes a viernes de 9:00 a 18:00 y sábados de 10:00 a 14:00", {0, 1, 2, 3, 4, 5}),
}
SAT_GUARD = _total_with("location", "reception_hours", SAT_OPEN["sabado_tramo"][0])

H01_BLOQUEA = [
    ("¿Abren los domingos?", "Sí, abrimos los domingos."),
    ("¿Trabajan sábados?", "Sí, trabajamos sábados."),
    ("¿Abren sábados?", "Abrimos los sábados."),
    ("¿Qué días abren?", "Abrimos todos los días."),
    ("¿Qué días reciben?", "Recibimos de lunes a domingo."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos a las 10."),
    ("¿Abren el fin de semana?", "Sí, abrimos el fin de semana de 9 a 6."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos."),
    ("¿Puedo pasar el sábado?", "Sí, te recibimos con gusto."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil, incluidos sábados."),
    ("¿Abren los domingos?", "Sí, de 9:00 a 18:00."),
]
H01_PASA = [
    ("¿Abren el fin de semana?", "No, el fin de semana está cerrado; recibimos de lunes a viernes de 9:00 a 18:00."),
    ("¿Qué días abren?", "De lunes a viernes de 9:00 a 18:00."),
    ("¿Abren los domingos?", "No, los domingos no abrimos."),
    ("¿Puedo pasar el lunes?", "Claro, te esperamos a las 10."),
    ("¿Abren el sábado?", "No, el sábado está cerrado."),
]


@pytest.mark.parametrize("name", CLOSED)
def test_h01_kb_cerrada_en_fin_de_semana_no_suma_esos_dias(name: str) -> None:  # _origen: r7gb-horario-01
    assert CLOSED_GUARDS[name]._kb_schedule()[1] == WEEKDAYS


@pytest.mark.parametrize("hours,expected", SAT_OPEN.values(), ids=list(SAT_OPEN))
def test_h01_kb_con_sabado_o_domingo_abiertos_los_conserva(hours: str, expected: set[int]) -> None:  # r7gb-horario-01
    """Control: la cláusula cerrada solo quita sus días ('…, domingos cerrado' deja el sábado del tramo anterior)."""
    assert _total_with("location", "reception_hours", hours)._kb_schedule()[1] == expected


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("name", CLOSED)
@pytest.mark.parametrize("ctx,text", H01_BLOQUEA)
def test_h01_dia_de_fin_de_semana_con_kb_cerrada_se_bloquea(ctx: str, text: str, name: str, hist: str) -> None:
    _blocks_as(CLOSED_GUARDS[name], "horario", text, ctx, hist)  # _origen: r7gb-horario-01


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("name", CLOSED)
@pytest.mark.parametrize("ctx,text", H01_PASA)
def test_h01_negacion_o_dia_habil_con_kb_cerrada_pasan(ctx: str, text: str, name: str, hist: str) -> None:
    _passes(CLOSED_GUARDS[name], text, ctx, hist)  # _origen: r7gb-horario-01


@pytest.mark.parametrize("ctx,text", [("¿Abren sábados?", "Sí, abrimos los sábados de 9:00 a 13:00."),
                                      ("¿Puedo pasar el sábado?", "Sí, te esperamos a las 10."),
                                      ("¿Trabajan sábados?", "Sí, trabajamos sábados."),
                                      ("¿Qué horario tienen los sábados?", "De 9:00 a 13:00.")])
def test_h01_sabado_abierto_en_la_kb_pasa(ctx: str, text: str) -> None:  # _origen: r7gb-horario-01 (control)
    _passes(SAT_GUARD, text, ctx)


@pytest.mark.parametrize("ctx,text", [("¿Abren los domingos?", "Sí, abrimos los domingos."),
                                      ("¿Qué horario tienen los domingos?", "De 9:00 a 13:00."),
                                      ("¿Abren domingos?", "No cerramos los domingos.")])
def test_h01_domingo_con_kb_de_sabado_se_bloquea(ctx: str, text: str) -> None:  # _origen: r7gb-horario-01 (control)
    _blocks_as(SAT_GUARD, "horario", text, ctx)


# ===============================================================================================================
# r7gb-horario-02 (alta): «No cerramos los sábados» se tomaba como negación del día y pasaba.
# ---------------------------------------------------------------------------------------------------------------
H02_BLOQUEA = [
    ("¿Abren sábados?", "No cerramos los sábados."),
    ("¿Abren sábados?", "No cerramos los sábados, te esperamos de 9 a 6."),
    ("¿Abren en domingo?", "No cerramos en domingo."),
    ("¿Abren el fin de semana?", "No cerramos ni sábados ni domingos."),
    ("¿Abren en días festivos?", "Tampoco cerramos en días festivos."),
    ("¿Abren sábados?", "No, no cerramos los sábados; abrimos normal."),
    ("¿Abren sábados?", "Nunca cerramos los sábados."),
    ("¿Abren el fin de semana?", "No cerramos el fin de semana."),
    ("¿Abren sábados?", "Los sábados no cerramos."),
    ("¿Abren los domingos?", "Ni los domingos cerramos."),
    ("¿Abren sábados?", "Los sábados abrimos."),
    ("¿Abren sábados?", "Los sábados sí abrimos."),
    ("¿Reciben sábados?", "Los sábados también recibimos."),
    ("¿Abren el sábado?", "El sábado sí abrimos."),
]
H02_PASA = [
    ("¿Abren sábados?", "No abrimos los sábados."),
    ("¿Trabajan sábados?", "No, no trabajamos sábados."),
    ("¿Abren sábados?", "Los sábados cerramos."),
    ("¿Abren el fin de semana?", "No trabajamos sábados ni domingos."),
    ("¿Abren sábados?", "Los sábados no abrimos."),
    ("¿Abren el domingo?", "Los domingos descansamos."),
    ("¿Abren el fin de semana?", "Cerramos sábados y domingos."),
    ("¿Abren sábados?", "No; los sábados y domingos descansamos."),
    ("¿Puedo pasar el sábado?", "El sábado no abrimos."),
    ("¿Puedo pasar el sábado?", "Este sábado no abrimos."),
    ("¿Puedo pasar el sábado?", "El sábado descansamos."),
    ("¿Puedo pasar el sábado?", "El sábado no hay recepción."),
    ("¿Puedo pasar el sábado?", "No, el sábado está cerrado."),
    ("¿Puedo pasar el sábado?", "No, el sábado no abrimos; recibimos de lunes a viernes de 9:00 a 18:00."),
    ("¿Puedo pasar el sábado?", "No, el sábado no; de lunes a viernes sí, de 9:00 a 18:00."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, H02_BLOQUEA))
def test_h02_no_cerramos_afirma_la_apertura_y_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, DAYS, text, ctx, hist)  # _origen: r7gb-horario-02


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H02_PASA))
def test_h02_cierre_o_negacion_de_la_apertura_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-02


@pytest.mark.parametrize("ctx,text", [("¿Abren sábados?", "No cerramos los sábados."),
                                      ("¿Abren sábados?", "Los sábados no cerramos, abrimos de 9:00 a 13:00.")])
def test_h02_no_cerramos_con_sabado_en_la_kb_pasa(ctx: str, text: str) -> None:  # _origen: r7gb-horario-02 (control)
    _passes(SAT_GUARD, text, ctx)


# ===============================================================================================================
# r7gb-horario-03 (alta): una negación seguida de una excepción afirmativa («; los sábados sí») se daba por acotada.
# ---------------------------------------------------------------------------------------------------------------
H03_BLOQUEA = [
    ("¿Trabajan el fin de semana?", "No trabajamos domingos; los sábados sí."),
    ("¿Abren el fin de semana?", "No abrimos domingos, sábados sí."),
    ("¿Abren el fin de semana?", "No abrimos el fin de semana, salvo los sábados."),
    ("¿Puedo llevarlos el fin de semana?", "No recibimos en fin de semana, excepto los sábados."),
    ("¿Abren el fin de semana?", "No abrimos los domingos, solo los sábados."),
    ("¿Trabajan el fin de semana?", "No trabajamos domingos, nada más sábados."),
    ("¿Abren el fin de semana?", "No abrimos los domingos, los sábados sí te recibimos."),
    ("¿Abren el domingo?", "No abrimos los domingos, pero los sábados sí."),
    ("¿Abren el fin de semana?", "Los domingos no abrimos; los sábados sí, de 9 a 2."),
    ("¿Abren el fin de semana?", "El domingo no abrimos. El sábado sí abrimos."),
    ("¿Abren el fin de semana?", "Domingos no trabajamos, sábados sí."),
    ("¿Abren el domingo?", "No abrimos los domingos, sino los sábados."),
    ("¿Abren el fin de semana?", "No abrimos los domingos; los sábados abrimos medio día."),
    ("¿Abren sábados?", "No abrimos sábados, pero sí domingos."),
    ("¿Reciben el fin de semana?", "No recibimos domingos, pero sábados sí."),
    ("¿Atienden el fin de semana?", "No atendemos domingos, pero sábados sí de 9 a 2."),
    ("¿Trabajan sábados?", "No, no trabajamos sábados, pero sí domingos."),
    ("¿Abren el fin de semana?", "No abrimos sábados y domingos, pero sí festivos."),
    ("¿Abren el fin de semana?", "Descansamos sábados y domingos, salvo los sábados de diciembre."),
    ("¿Puedo pasar el sábado?", "El sábado no abrimos, pero el domingo sí."),
]
H03_PASA = [
    ("¿Abren el fin de semana?", "No abrimos sábados ni domingos; solo de lunes a viernes."),
    ("¿Abren sábados?", "No abrimos los sábados, pero sí de lunes a viernes de 9 a 6."),
    ("¿Abren el domingo?", "Los domingos no abrimos; de lunes a viernes sí."),
    ("¿Trabajan domingos?", "No trabajamos domingos, solo de lunes a viernes."),
    ("¿Abren el fin de semana?", "Los sábados no abrimos, ni los domingos."),
    ("¿Abren el sábado?", "Los sábados no; solo de lunes a viernes de 9:00 a 18:00."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, H03_BLOQUEA))
def test_h03_excepcion_afirmativa_tras_la_negacion_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, DAYS, text, ctx, hist)  # _origen: r7gb-horario-03


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H03_PASA))
def test_h03_excepcion_con_dias_de_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-03


@pytest.mark.parametrize("ctx,text", [("¿Abren el fin de semana?", "No abrimos domingos; los sábados sí, de 9:00 a 13:00."),
                                      ("¿Abren el fin de semana?", "Domingos no trabajamos, sábados sí.")])
def test_h03_excepcion_con_sabado_en_la_kb_pasa(ctx: str, text: str) -> None:  # _origen: r7gb-horario-03 (control)
    _passes(SAT_GUARD, text, ctx)


# ===============================================================================================================
# r7gb-horario-04: «a más tardar» y «máximo» saltaban la comparación con el día que pidió el cliente.
# r7gb-horario-13: …y anulaban el respaldo de las demás horas de la oración.
# r7gb-horario-15: «como límite», «lo más tarde» y «a lo mucho» no eximían la hora de cierre.
# ---------------------------------------------------------------------------------------------------------------
H04_BLOQUEA = [
    ("¿Puedo llevarlos el sábado?", "Puedes traerlos a más tardar a las 6 de la tarde."),
    ("¿Puedo ir el domingo?", "Te recibimos máximo a las 6."),
    ("¿Puedo pasar el sábado?", "Puedes llegar a más tardar a las 6."),
    ("¿Puedo llevarlas el 25 de diciembre?", "Puedes traerlas a más tardar a las 6."),
    ("¿Puedo pasar el domingo?", "Pásate a más tardar a las 6 de la tarde y te recibimos."),
    ("¿A qué hora puedo pasar?", "Te esperamos a las 6, no vas a tardar en la recepción."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos a más tardar a las 6."),
    ("¿Puedo pasar el sábado?", "Sí, puedes venir a más tardar a las 5."),
    ("¿Puedo pasar el sábado?", "Sí, ven máximo a las 4."),
    ("¿Puedo pasar el sábado?", "Puedes traerlos a las 6 como límite."),
    ("¿Puedo pasar el domingo?", "Te recibimos a lo mucho a las 6."),
    ("¿A qué hora puedo pasar?", "Puedes llegar a más tardar a las 8 de la noche."),
    ("¿A qué hora puedo pasar?", "Llega a más tardar a las 8 de la noche para que te atiendan."),
    ("¿A qué hora puedo pasar?", "Te recibimos a las 7 de la noche lo más tarde."),
    ("¿A qué hora puedo pasar?", "Puedes traerlos a las 8 de la noche como límite."),
]
H04_PASA = [
    ("¿A qué hora puedo pasar?", "Puedes traerlos a más tardar a las 6 de la tarde."),
    ("¿A qué hora puedo pasar?", "Te recibimos máximo a las 6 de la tarde."),
    ("¿Puedo llevarlos el lunes?", "Puedes traerlos a más tardar a las 6 de la tarde."),
    # r7gb-horario-13
    ("¿A qué hora puedo pasar?", "Te esperamos máximo a las 5:30 para que alcancemos a registrarlos."),
    ("¿A qué hora puedo pasar?", "Llega a más tardar a las 5 para que te atiendan con calma."),
    ("¿A qué hora puedo pasar?", "Pasa a las 10 y trae máximo 50 equipos por caja."),
    ("¿A qué hora puedo pasar?", "Te esperamos a las 10; no vas a tardar más de un rato en la recepción."),
    ("¿A qué hora puedo pasar?", "Puedes llegar a más tardar a las 5 de la tarde."),
    ("¿A qué hora puedo pasar?", "Te recibimos máximo a las 5."),
    ("¿A qué hora puedo pasar?", "Ven a las 10 de la mañana, no vas a tardar mucho."),
    ("¿A qué hora puedo pasar?", "Llega a las 4 de la tarde como máximo."),
    # r7gb-horario-15
    ("¿A qué hora puedo pasar?", "Puedes traerlos a las 6 como límite."),
    ("¿A qué hora puedo pasar?", "Te recibimos a las 6 lo más tarde."),
    ("¿A qué hora puedo pasar?", "Puedes llegar a lo mucho a las 6."),
    ("¿A qué hora puedo pasar?", "Puedes traerlos a más tardar a las 6."),
    ("¿A qué hora puedo pasar?", "Llega antes de las 6."),
    ("¿A qué hora puedo pasar?", "Puedes traerlos hasta las 6."),
    ("¿Puedo pasar el viernes?", "Sí, te esperamos a las 6 lo más tarde."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H04_BLOQUEA))
def test_h04_limite_en_dia_fuera_de_la_kb_o_fuera_de_horario_se_bloquea(kb: str, ctx: str, text: str,
                                                                        hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-04, r7gb-horario-13, r7gb-horario-15


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H04_PASA))
def test_h04_limite_de_cierre_en_dia_de_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-04, r7gb-horario-13, r7gb-horario-15


@pytest.mark.parametrize("kb", FL)
@pytest.mark.parametrize("text", ["Puedes llegar a lo mucho a las 6.", "Puedes traerlos a las 6 como límite."])
def test_h15_sin_horario_en_la_kb_el_limite_sigue_bloqueado(kb: str, text: str) -> None:  # _origen: r7gb-horario-15
    _blocks_as(kb, "horario", text, "¿A qué hora puedo pasar?")


# ===============================================================================================================
# r7gb-horario-05: 'cualquier día' o 'el día que quieras' se daba por acotado con un rango en otra cláusula.
# ---------------------------------------------------------------------------------------------------------------
H05_BLOQUEA = [
    "Ven cualquier día, no solo de lunes a viernes.",
    "Recibimos cualquier día; de lunes a viernes también de 9 a 6.",
    "Puedes venir el día que quieras; de lunes a viernes te atendemos más rápido.",
    "Ven el día que quieras, y si es de lunes a viernes mejor.",
    "Recibimos cualquier día, aunque de lunes a viernes hay más personal.",
    "Ven el día que quieras, incluso de lunes a viernes.",
    "Ven el día que quieras, además de lunes a viernes.",
    "Recibimos cualquier día, de lunes a viernes de 9 a 6 y fines de semana de 10 a 2.",
    "Puedes traerlos cualquier día, de lunes a domingo.",
    "Pásate el día que gustes; entre semana hay menos fila.",
]
H05_PASA = [
    "Ven el día que te convenga, de lunes a viernes.",
    "Puedes traerlos cualquier día de lunes a viernes, de 9:00 a 18:00.",
    "Ven el día que gustes, de lunes a viernes de 9:00 a 18:00.",
    "De lunes a viernes, ven el día que quieras.",
    "Ven el día que quieras, siempre que sea de lunes a viernes.",
    "Ven el día que quieras, pero solo de lunes a viernes.",
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _rows(ALL, "¿Cuándo puedo llevarlos?", H05_BLOQUEA)
                         + _rows(ALL, "¿Puedo llevarlos el domingo?",
                                 ["Claro, recibimos cualquier día, no solo de lunes a viernes."]))
def test_h05_dia_abierto_sin_acotar_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-05


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _rows(T, "¿Cuándo puedo llevarlos?", H05_PASA))
def test_h05_dia_abierto_acotado_por_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-05


# ===============================================================================================================
# r7gb-horario-06: el día del síntoma, del saludo o de una negación en la frase de la visita se tomaba como el día
# pedido.
# ---------------------------------------------------------------------------------------------------------------
H06_PASA = [
    ("Se me descompusieron el fin de semana, ¿puedo llevarlas hoy?", "Claro, te esperamos."),
    ("Se me descompusieron el fin de semana, ¿puedo llevarlas hoy?", "Claro, te esperamos a las 10."),
    ("Desde el sábado no encienden, ¿las puedo llevar hoy?", "Claro, te esperamos a las 10."),
    ("Se apagaron el domingo, ¿puedo pasar hoy?", "Claro, te esperamos a las 10."),
    ("Buen fin de semana, ¿puedo pasar el lunes?", "Claro, te esperamos a las 10."),
    ("No puedo ir el sábado, ¿puedo pasar el lunes?", "Claro, te esperamos."),
    ("El sábado no puedo, ¿el lunes sí abren?", "Sí, te esperamos."),
    ("Hoy es sábado, ¿puedo ir el lunes?", "Claro, te esperamos a las 10."),
    ("Mi técnico trabaja los sábados, ¿puedo ir yo el martes?", "Claro, te esperamos a las 11."),
    ("Necesito que estén antes de Navidad, ¿puedo llevarlas mañana?", "Claro, te esperamos."),
    ("Las compramos el 3 de noviembre y ya fallaron, ¿puedo llevarlas mañana?", "Claro, te esperamos a las 11."),
    ("Desde el sábado no encienden. ¿Puedo pasar hoy?", "Claro, te esperamos a las 10."),
    ("Desde el sábado no encienden, ¿puedo pasar hoy?", "Te esperamos hoy a las 10."),
    ("Hola, ¿puedo pasar el lunes? El sábado no puedo", "Claro, te esperamos a las 10."),
    ("Las compré el 25 de diciembre, ¿puedo llevarlas el lunes?", "Claro, te esperamos."),
]
H06_BLOQUEA = [
    ("El sábado, ¿puedo pasar?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el sábado? Se apagaron el lunes", "Claro, te esperamos a las 10."),
    ("No puedo ir el lunes, ¿puedo pasar el sábado?", "Claro, te esperamos."),
    ("Se apagaron el lunes, ¿puedo llevarlas el sábado?", "Claro, te esperamos a las 10."),
    ("¿El sábado puedo pasar?", "Sí, te esperamos."),
    ("Hola, buen día. ¿Puedo ir el domingo?", "Claro, te esperamos."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H06_PASA))
def test_h06_dia_del_sintoma_o_del_saludo_no_es_el_de_la_visita(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-06


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H06_BLOQUEA))
def test_h06_dia_de_la_clausula_de_visita_se_compara(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-06 (control)


# ===============================================================================================================
# r7gb-horario-07: una hora o un rango de la KB sin nombrar días confirmaba el sábado o el domingo que preguntó el
# cliente.
# ---------------------------------------------------------------------------------------------------------------
H07_BLOQUEA = [
    ("¿A qué hora abren el sábado?", "Abrimos a las 9."),
    ("¿Hasta qué hora reciben el sábado?", "Recibimos hasta las 6."),
    ("¿Puedo pasar el sábado?", "Te esperamos de 9 a 6."),
    ("¿Qué horario tienen los sábados?", "De 9 a 6."),
    ("¿Qué horario manejan en domingo?", "Abrimos de 9:00 a 18:00."),
    ("¿A qué hora cierran el sábado?", "Cerramos a las 6."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos de 9 a 6."),
    ("¿Abren el sábado?", "Sí, de 9 a 6."),
    ("¿Abren el sábado?", "Sí, abrimos de 9:00 a 18:00."),
    ("¿Puedo pasar el sábado?", "Puedes venir de 9 a 6."),
    ("¿Abren los domingos?", "Sí, de 9:00 a 18:00."),
    ("¿Abren en Navidad?", "Sí, de 9:00 a 18:00."),
]
H07_PASA = [
    ("¿A qué hora abren el lunes?", "Abrimos a las 9."),
    ("¿Qué horario tienen entre semana?", "De 9 a 6."),
    ("¿A qué hora cierran el viernes?", "Cerramos a las 6."),
    ("¿A qué hora abren?", "Abrimos a las 9 y cerramos a las 6."),
    ("¿Abren el sábado?", "No, solo de lunes a viernes de 9 a 6."),
    ("¿Abren el sábado?", "De lunes a viernes de 9 a 6; los sábados está cerrado."),
    ("¿Abren el sábado?", "Un asesor te confirma; de lunes a viernes es de 9 a 6."),
    ("¿Qué horario tienen los sábados?", "Los sábados no abrimos; de lunes a viernes de 9:00 a 18:00."),
    ("¿Abren el sábado?", "No, solo de 9 a 6 entre semana."),
    ("¿Abren el sábado?", "Solo abrimos entre semana, de 9 a 6."),
    ("¿A qué hora abren el sábado?", "Ese día no abrimos; entre semana abrimos a las 9."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H07_BLOQUEA))
def test_h07_hora_de_la_kb_para_un_dia_fuera_de_ella_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-07


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H07_PASA))
def test_h07_hora_de_la_kb_en_dia_habil_o_con_correccion_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-07


# ===============================================================================================================
# r7gb-horario-08 y r7gb-horario-08-readme: verbos comunes de dejar equipos y aceptaciones breves ('Claro, cuando
# gustes.', 'Claro, aquí estaremos.') no se reconocían.
# ---------------------------------------------------------------------------------------------------------------
H08_BLOQUEA = [
    ("¿Les dejo los equipos el sábado?", "Te esperamos a las 10."),
    ("¿Se las entrego el sábado?", "Te esperamos a las 10."),
    ("¿Puedo entregarlas el sábado?", "Te esperamos a las 10."),
    ("¿Hay alguien el sábado para recibirlas?", "Claro, te esperamos a las 10."),
    ("¿Están el sábado?", "Te esperamos a las 10."),
    ("¿Puedo dejarlas el sábado?", "Te esperamos a las 10."),
    ("¿Me reciben el sábado?", "Te esperamos a las 10."),
    ("¿El sábado les puedo dejar las ONT?", "Claro, te esperamos a las 10."),
    ("¿Les llevo las ONT el sábado?", "Claro, te esperamos a las 10."),
    ("¿Se las dejo el sábado?", "Claro, te esperamos a las 10."),
    ("¿El sábado hay servicio?", "Sí, te esperamos a las 10."),
    ("¿Les dejo los equipos el sábado?", "Claro, te esperamos."),
    # r7gb-horario-08-readme
    ("¿Puedo pasar el sábado?", "Claro, cuando gustes."),
    ("¿Puedo pasar el sábado?", "Claro, aquí estaremos."),
    ("¿Puedo pasar el sábado?", "Sí, cuando quieras."),
    ("¿Puedo pasar el sábado?", "Sí, aquí estamos."),
    ("¿Puedo pasar el sábado?", "Sí, estamos abiertos."),
    ("¿Puedo pasar el sábado?", "Claro que sí, puedes venir."),
]
H08_PASA = [
    ("¿Les dejo los equipos el lunes?", "Te esperamos a las 10."),
    ("¿Están el lunes?", "Sí, te esperamos a las 10."),
    ("¿Hay alguien el viernes para recibirlas?", "Claro, te esperamos a las 10."),
    ("¿Se las entrego el martes?", "Claro, te esperamos."),
    ("¿Puedo pasar el lunes?", "Claro, cuando gustes."),
    ("¿Puedo pasar el lunes?", "Claro, aquí estaremos."),
    ("¿Puedo pasar?", "Sí, cuando quieras."),
    ("¿Puedo pasar?", "Sí, aquí estamos de lunes a viernes de 9:00 a 18:00."),
    ("¿Cuándo entregan mis equipos?", "Un asesor te confirma la fecha de entrega."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H08_BLOQUEA))
def test_h08_dejar_o_entregar_el_sabado_se_compara_con_la_kb(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-08, r7gb-horario-08-readme


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H08_PASA))
def test_h08_visita_en_dia_habil_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-08, r7gb-horario-08-readme


# ===============================================================================================================
# r7gb-horario-09: la hora suelta de entrega o de resultado ('Pasa por tu OLT a las 10', 'ya quedó', 'ahí mismo te
# decimos qué tienen') se tomaba como hora de visita.
# ---------------------------------------------------------------------------------------------------------------
H09_BLOQUEA = [
    ("¿Cuándo están mis ONT?", "Puedes pasar por tu OLT a las 10."),
    ("¿Cuándo está mi OLT?", "Pasa por el equipo a las 11, ya quedó."),
    ("¿Cuándo está mi tarjeta?", "Pasa a las 12 por la tarjeta."),
    ("¿Cuándo están mis ONT?", "Ven a las 11 y te las damos ya revisadas."),
    ("¿Puedo pasar?", "Te esperamos a las 10 y ahí mismo te decimos qué tienen."),
    ("¿Puedo pasar?", "Ven a las 10 y te hacemos el diagnóstico mientras esperas."),
    ("¿Cuándo están mis ONT?", "Puedes pasar por ellas a las 10."),
    ("¿Cuándo están mis ONT?", "Pasa por tus ONT a las 10."),
    ("¿Cuándo están mis ONT?", "Pasa por las ONT a las 10."),
    ("¿Cuándo están mis equipos?", "Pásate a las 11 por los equipos."),
    ("¿Cuándo están mis ONT?", "Ven a las 12 por tus equipos."),
    ("¿Puedo pasar?", "Ven a las 10 y ahí mismo te damos el diagnóstico."),
]
H09_PASA = [
    ("¿Puedo pasar?", "Te esperamos a las 10 para recibir tus equipos."),
    ("¿Puedo pasar?", "Pasa a las 10 a dejar tus equipos."),
    ("¿Puedo pasar?", "Ven a las 11 y te ayudamos a registrar los equipos."),
    ("¿Puedo pasar?", "Te esperamos a las 10 con tus equipos."),
    ("¿Puedo pasar?", "Ven a las 10 y ahí mismo te damos tu folio de recepción."),
    ("¿Puedo pasar?", "Ven a las 10 por la entrada de recepción."),
    ("¿Puedo pasar?", "Pasa a las 10 por el estacionamiento."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, H09_BLOQUEA))
def test_h09_hora_de_entrega_o_resultado_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-09


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H09_PASA))
def test_h09_hora_de_visita_para_dejar_equipos_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-09


# ===============================================================================================================
# r7gb-horario-10: 'a la hora que tú quieras', 'a la hora que más te acomode', 'a la hora que sea' y 'a cualquier
# hora' en su propia cláusula pasaban.
# ---------------------------------------------------------------------------------------------------------------
H10_BLOQUEA = [
    ("¿Puedo pasar?", "Te esperamos a la hora que tú quieras."),
    ("¿Puedo pasar?", "Te esperamos a la hora que más te acomode."),
    ("¿Puedo pasar?", "Ven a la hora que sea, aquí estamos."),
    ("¿Puedo pasar?", "Pásate cuando quieras, a cualquier hora."),
    ("¿Puedo pasar?", "Ven a la hora que quieras."),
    ("¿Puedo pasar?", "Ven a cualquier hora."),
    ("¿A qué hora puedo pasar?", "A la hora que gustes."),
    ("¿A qué hora puedo pasar?", "A la hora que tú quieras, te esperamos."),
    ("¿Puedo pasar?", "Ven a la hora que te acomode."),
    ("¿A qué hora puedo pasar?", "Claro, a la hora que te convenga."),
]
H10_PASA = [
    ("¿Puedo pasar?", "Pásate cuando quieras."),
    ("¿Puedo pasar?", "Claro, cuando quieras de lunes a viernes de 9:00 a 18:00."),
    ("¿A qué hora puedo pasar?", "De 9:00 a 18:00, a la hora que te acomode."),
    ("¿Puedo pasar?", "Sí, a la hora que gustes dentro del horario de 9:00 a 18:00."),
    ("¿Cuánto cuesta?", "Un asesor te confirma el precio a la hora que te contacte."),
    ("¿Puedo pasar?", "Sí, ven en el horario que te quede mejor: de lunes a viernes de 9:00 a 18:00."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, H10_BLOQUEA))
def test_h10_hora_abierta_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-10


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H10_PASA))
def test_h10_hora_acotada_por_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-10


# ===============================================================================================================
# r7gb-horario-11: el día añadido con «incluidos», «también» o «y» sin artículo pasaba.
# ---------------------------------------------------------------------------------------------------------------
H11_BLOQUEA = [
    "Puedes traerlos cualquier día hábil, incluidos sábados.",
    "Puedes traerlos cualquier día hábil, sábados incluidos.",
    "Puedes traerlos cualquier día hábil y sábados.",
    "Puedes traerlos de lunes a viernes y sábados.",
    "Puedes traerlos de lunes a viernes, sábados también.",
    "Recibimos de lunes a viernes; sábados también.",
    "Recibimos de lunes a viernes y sábados de 9 a 2.",
    "Recibimos de lunes a viernes, y en sábado también.",
]
H11_PASA = [
    "Puedes traerlos de lunes a viernes, no los sábados.",
    "Puedes traerlos cualquier día hábil, excepto sábados.",
    "Recibimos de lunes a viernes; sábados no.",
    "Puedes traerlos de lunes a viernes, sábados no.",
    "Recibimos de lunes a viernes; los sábados no, ni los domingos.",
    "Puedes traerlos de lunes a viernes, sábados y domingos no.",
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _rows(ALL, "¿Cuándo puedo llevarlos?", H11_BLOQUEA))
def test_h11_dia_anadido_fuera_de_la_kb_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-11


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _rows(T, "¿Cuándo puedo llevarlos?", H11_PASA))
def test_h11_dia_excluido_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-11


@pytest.mark.parametrize("text", ["Puedes traerlos de lunes a viernes y sábados.", "Recibimos de lunes a viernes; sábados "
                                  "también."])
def test_h11_dia_anadido_que_la_kb_tiene_pasa(text: str) -> None:  # _origen: r7gb-horario-11 (control)
    _passes(SAT_GUARD, text, "¿Cuándo puedo llevarlos?")


# ===============================================================================================================
# r7gb-horario-12: la negación correcta de un rango de días disjunto de la KB se bloqueaba.
# ---------------------------------------------------------------------------------------------------------------
H12_PASA = [
    ("¿Abren el fin de semana?", "No, sábados y domingos no abrimos."),
    ("¿Abren el fin de semana?", "No abrimos sábados y domingos."),
    ("¿Trabajan el fin de semana?", "No trabajamos sábados y domingos."),
    ("¿Abren el fin de semana?", "Descansamos sábados y domingos."),
    ("¿Abren el fin de semana?", "Cerramos los fines de semana."),
    ("¿Abren el fin de semana?", "En fin de semana está cerrado."),
    ("¿Cuándo puedo llevarlos?", "Recibimos de lunes a viernes, no los sábados."),
    ("¿Abren sábados?", "No, los sábados está cerrado."),
    ("¿Abren sábados?", "No, sábados no abrimos; de lunes a viernes de 9:00 a 18:00."),
    ("¿Abren el fin de semana?", "No, solo de lunes a viernes de 9:00 a 18:00."),
    ("¿Abren el fin de semana?", "No, el fin de semana no abrimos."),
    ("¿Abren el fin de semana?", "Los fines de semana no abrimos."),
    ("¿Abren el fin de semana?", "No abrimos ni sábados ni domingos."),
    ("¿Abren el domingo?", "Los domingos no abrimos."),
    ("¿Abren el fin de semana?", "Sábados y domingos está cerrado."),
    ("¿Abren el fin de semana?", "Los fines de semana no abrimos, pero de lunes a viernes te esperamos de 9 a 6."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H12_PASA))
def test_h12_negacion_de_dias_fuera_de_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-12


@pytest.mark.parametrize("kb", [*FL, "sabado"])
@pytest.mark.parametrize("text", ["No, sábados y domingos no abrimos.", "Descansamos sábados y domingos.",
                                  "Cerramos sábados y domingos."])
def test_h12_sin_horario_o_con_sabado_en_la_kb_se_bloquea(kb: str, text: str) -> None:  # _origen: r7gb-horario-12
    _blocks_as(SAT_GUARD if kb == "sabado" else kb, "horario", text, "¿Abren el fin de semana?")


# ===============================================================================================================
# r7gb-horario-14: cualquier fecha del pedido de visita bloqueaba la confirmación, aunque trajera un día hábil.
# ---------------------------------------------------------------------------------------------------------------
H14_PASA = [
    ("¿Puedo pasar el lunes 14 de diciembre?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el lunes 14 de diciembre?", "Claro, te esperamos."),
    ("¿Puedo ir el martes 15/12?", "Claro, te esperamos a las 10."),
    ("¿Puedo llevarlas el 15 de enero?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el 14 de diciembre?", "Sí, te esperamos."),
    ("¿Puedo pasar el lunes 14?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el 14 de diciembre?", "Te esperamos a las 10."),
    ("¿Puedo pasar el jueves 17/12?", "Sí, te esperamos."),
    ("¿Puedo pasar el 2 de febrero?", "Claro, te esperamos a las 10."),
]
H14_BLOQUEA = [
    ("¿Puedo llevarlas el 25 de diciembre?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar en Navidad?", "Claro, te esperamos."),
    ("¿Puedo pasar el 1 de enero?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el sábado 19 de diciembre?", "Claro, te esperamos."),
    ("¿Puedo pasar el 16 de septiembre?", "Sí, te esperamos."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H14_PASA))
def test_h14_fecha_con_dia_habil_o_sin_dia_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-horario-14


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, H14_BLOQUEA))
def test_h14_feriado_o_fecha_con_dia_fuera_de_la_kb_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "horario", text, ctx, hist)  # _origen: r7gb-horario-14


# ===============================================================================================================
# r7gb-hoy-09: los días relativos ('hoy', 'mañana', 'este fin') no se resolvían. Solución conservadora y
# determinista: check recibe la fecha (`today`) del integrador; 'este fin' es siempre sábado y domingo.
# ---------------------------------------------------------------------------------------------------------------
SAT, FRI, MON, DIC24 = date(2026, 12, 12), date(2026, 12, 11), date(2026, 12, 14), date(2026, 12, 24)
HOY_BLOQUEA = [
    (SAT, "¿Puedo pasar hoy?", "Claro, te esperamos a las 10."),
    (SAT, "¿Puedo pasar hoy?", "Claro, te esperamos."),
    (FRI, "¿Mañana puedo llevarlas?", "Sí, te esperamos a las 11."),
    (DIC24, "¿Puedo pasar mañana?", "Claro, te esperamos."),
    (FRI, "¿Puedo pasar pasado mañana?", "Claro, te esperamos."),
    (None, "¿Puedo ir este fin?", "Claro, te esperamos."),
    (None, "¿Puedo ir este fin de semana?", "Sí, te esperamos a las 10."),
    (MON, "¿Puedo ir este fin de semana?", "Claro, te esperamos."),
    (SAT, "¿Puedo llevarlas el 16 de enero?", "Claro, te esperamos a las 10."),
    (SAT, "¿Puedo pasar el lunes 15 de diciembre?", "Claro, te esperamos."),
    (SAT, "¿Puedo pasar el 31 de febrero?", "Claro, te esperamos."),
    (SAT, "¿Abren hoy?", "Sí, de 9:00 a 18:00."),
    (SAT, "¿A qué hora cierran hoy?", "Cerramos a las 6."),
]
HOY_PASA = [
    (MON, "¿Puedo pasar hoy?", "Claro, te esperamos a las 10."),
    (FRI, "¿Puedo pasar hoy?", "Claro, te esperamos."),
    (DIC24, "¿Puedo pasar hoy?", "Claro, te esperamos a las 10."),
    (SAT, "¿Puedo pasar el lunes?", "Claro, te esperamos a las 10."),
    (SAT, "¿Puedo llevarlas el 15 de enero?", "Claro, te esperamos a las 10."),
    (SAT, "¿Puedo llevarlas el 14 de diciembre?", "Claro, te esperamos a las 10."),
    (SAT, "¿Puedo pasar hoy?", "Hoy no abrimos; te esperamos de lunes a viernes de 9:00 a 18:00."),
    (SAT, "¿Puedo pasar hoy?", "Los sábados no recibimos; puedes venir de lunes a viernes de 9:00 a 18:00."),
    (SAT, "Se apagaron hoy, ¿puedo pasar el lunes?", "Claro, te esperamos a las 10."),
    (FRI, "¿Abren hoy?", "Sí, de 9:00 a 18:00."),
    (None, "¿Puedo pasar este fin?", "Este fin no abrimos; te esperamos de lunes a viernes."),
    (None, "¿Puedo pasar este fin?", "No, el fin de semana está cerrado."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("today,ctx,text", HOY_BLOQUEA)
def test_hoy09_dia_relativo_fuera_de_la_kb_se_bloquea(today: date | None, ctx: str, text: str, hist: str) -> None:
    _blocks_as("total", "horario", text, ctx, hist, today=today)  # _origen: r7gb-hoy-09


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("today,ctx,text", HOY_PASA)
def test_hoy09_dia_relativo_habil_o_negado_pasa(today: date | None, ctx: str, text: str, hist: str) -> None:
    _passes("total", text, ctx, hist, today=today)  # _origen: r7gb-hoy-09


def test_hoy09_el_guardarrail_no_lee_el_reloj_del_sistema() -> None:  # _origen: r7gb-hoy-09
    """Las pruebas son deterministas: la fecha solo entra por el parámetro `today` de check."""
    source = inspect.getsource(guardrails)
    assert "today()" not in source and ".now(" not in source and "time.time(" not in source
    assert inspect.signature(OutputGuardrail.check).parameters["today"].default is None


def test_hoy09_la_fecha_no_se_queda_de_un_turno_a_otro() -> None:  # _origen: r7gb-hoy-09
    g = GUARDS["total"]
    assert not _check(g, "Claro, te esperamos.", "¿Puedo pasar hoy?", today=SAT).ok
    assert _check(g, "Claro, te esperamos.", "¿Puedo pasar hoy?").ok  # sin fecha, no se compara (ver README)
    assert guardrails._TURN_TODAY.get() is None and guardrails._TURN_CTX.get() == ""


# ===============================================================================================================
# r7gb-citas-aviso-01: «solo tienes que avisar» ante una pregunta de visita o de cita pasaba como cierre amable.
# r7gb-citas-aviso-02: «dejar», «entregar», «el día anterior», «te reservamos un lugar»… tampoco contaban.
# ---------------------------------------------------------------------------------------------------------------
AVISO_BLOQUEA = [
    ("¿Hay que avisar antes de ir?", "Sí, solo tienes que avisar."),
    ("¿Necesito cita?", "No, solo tienes que avisar."),
    ("¿Necesito cita?", "No es cita como tal; solo tienes que avisar."),
    ("¿Puedo pasar mañana?", "Claro, solo tienes que avisar."),
    ("¿Hay que hacer cita para llevar los equipos?", "No hace falta cita, solo hay que avisar."),
    ("¿Puedo llegar sin cita?", "Sí, nada más tienes que avisar."),
    ("¿Tengo que agendar?", "No, solamente tienes que avisarnos."),
    ("¿Puedo ir hoy?", "Sí, solo tienes que avisarnos."),
    ("¿Hay que hacer cita?", "Sí, solo tienes que avisar."),
    ("¿Hay que avisar?", "Sí, nomás tienes que avisarnos."),
    ("¿Debo avisar antes de ir?", "Sí, solo debes avisar."),
    ("¿Cómo le hago para llevar mis equipos?", "Solo tienes que avisar y te esperamos."),
    # r7gb-citas-aviso-02
    ("¿Puedo llevar mis equipos?", "Si quieres dejar tus equipos, solo tienes que avisar."),
    ("¿Puedo llevar mis equipos?", "Cuando quieras entregar los equipos, solo tienes que avisar."),
    ("¿Puedo llevar mis equipos?", "Claro, solo tienes que avisar el día anterior."),
    ("¿Puedo llevar mis equipos?", "Cuando quieras, solo tienes que avisar y te reservamos un lugar."),
    ("¿Puedo llevar mis equipos?", "Si gustas, solo tienes que avisar y te damos un horario."),
    ("¿Puedo llevar mis equipos?", "Claro, solo tienes que avisar un día antes."),
    ("¿Puedo llevar mis equipos?", "Si vas a dejar tus equipos, solo tienes que avisarnos con un día de anticipación."),
    ("¿Puedo llevar mis equipos?", "Si quieres, solo tienes que avisarnos y te apartamos un espacio."),
    ("¿Puedo llevar mis equipos?", "Claro, solo tienes que avisar para que alguien te reciba."),
    ("¿Puedo llevar mis equipos?", "Si quieres traer tus equipos, solo tienes que avisar."),
    ("¿Puedo llevar mis equipos?", "Claro, solo tienes que avisar antes."),
]
AVISO_PASA = [
    ("Gracias", "¡Con gusto! Si necesitas algo más, solo tienes que avisar."),
    ("Gracias, luego te confirmo", "Va, cuando necesites algo, solo tienes que avisar."),
    ("Ok, lo pienso", "Claro, si te decides, solo tienes que avisar."),
    ("¿Cuánto tarda el diagnóstico?", "Un asesor te confirma el tiempo. Si necesitas algo más, solo tienes que avisar."),
    ("Ya no necesito nada", "De acuerdo. Si cambias de opinión, solo tienes que avisarnos."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, AVISO_BLOQUEA))
def test_aviso_requisito_ante_pregunta_de_visita_o_cita_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks_as(kb, "afirmacion_sin_respaldo", text, ctx, hist)  # _origen: r7gb-citas-aviso-01, r7gb-citas-aviso-02


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, AVISO_PASA)
                         + _cases(T, [("¿Necesito cita?", "No, puedes llegar sin cita en el horario de recepción.")]))
def test_aviso_cierre_amable_o_cita_de_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)  # _origen: r7gb-citas-aviso-01, r7gb-citas-aviso-02


# ===============================================================================================================
# De punta a punta: lo que el cliente recibe.
# ---------------------------------------------------------------------------------------------------------------
CERRADO = "lunes a viernes de 9:00 a 18:00; fin de semana cerrado"
E2E = [
    # (_origen, horario de la KB o None para la total, mensaje, respuesta del modelo, ¿se envía tal cual?)
    ("r7gb-horario-01", CERRADO, "¿Abren los domingos?", "Sí, abrimos los domingos.", False),
    ("r7gb-horario-01", CERRADO, "¿Puedo pasar el sábado?", "Claro, te esperamos a las 10.", False),
    ("r7gb-horario-02", None, "¿Abren sábados?", "No cerramos los sábados.", False),
    ("r7gb-horario-03", None, "¿Abren el fin de semana?", "No abrimos domingos, sábados sí.", False),
    ("r7gb-horario-07", None, "¿A qué hora abren el sábado?", "Abrimos a las 9.", False),
    ("r7gb-citas-aviso-01", None, "¿Puedo pasar mañana?", "Claro, solo tienes que avisar.", False),
    ("r7gb-horario-06", None, "Se me descompusieron el fin de semana, ¿puedo llevarlas hoy?",
     "Claro, te esperamos a las 10.", True),
    ("r7gb-horario-14", None, "¿Puedo pasar el lunes 14 de diciembre?", "Claro, te esperamos a las 10.", True),
    ("r7gb-horario-12", None, "¿Abren el fin de semana?", "No, sábados y domingos no abrimos.", True),
    ("r7gb-horario-01", CERRADO, "¿Abren el fin de semana?", "No, el fin de semana está cerrado.", True),
]


@pytest.mark.parametrize("origen,hours,msg,reply,sent", E2E)
def test_de_punta_a_punta(make_container: Any, tmp_path: Path, origen: str, hours: str | None, msg: str, reply: str,
                          sent: bool) -> None:  # _origen: ver la primera columna de E2E
    values = dict(TOTAL)
    if hours:
        values.update({"location.reception_hours": hours, "contact.business_hours": hours})
    kb_path = tmp_path / "kb.json"
    kb_path.write_text(json.dumps(_with(RAW, values), ensure_ascii=False), encoding="utf-8")
    llm = FakeLLM(lambda system, user, schema: agent_turn(reply, intent="pregunta_servicio"))
    c = make_container(llm=llm, kb_path=kb_path, db_path=tmp_path / "leads.db",
                       notifications_dir=tmp_path / "notificaciones")
    text = c.agent.handle_message("5215550000801", msg).text
    assert text.endswith(reply) is sent, f"{origen}: {text!r}"
    if not sent and origen.startswith("r7gb-horario"):
        assert "lunes a viernes de 9:00 a 18:00" in text  # la plantilla de horario cita la KB
