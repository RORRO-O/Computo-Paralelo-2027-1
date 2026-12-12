"""Ronda 6 (GX): falsos positivos y negativos del guardarraíl del chat (app/guardrails.py).

Cada bloque cita el hallazgo de origen (`_origen`) y trae el texto original, variantes naturales y controles: las
respuestas dañinas parecidas siguen bloqueadas con la KB de fábrica y con la llena.

KB de prueba:
  - fab:    la KB de fábrica (data/knowledge_base.json), con sus marcadores [COMPLETAR_].
  - llena:  la KB de conftest (filled_kb_data).
  - total:  la KB 'total' de la ronda 4 (tests/test_guardrail_ronda4_kb.py): recepción de lunes a viernes de 9:00 a
            18:00 sin cita, pago por transferencia o depósito, el cliente paga la ida y la empresa el regreso.
"""
from __future__ import annotations

import copy
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, filled_kb_data
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with


def _guard(data: dict[str, Any]) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(data, KB_PATH), max_chars=4000)


def _total_with(section: str, key: str, value: str) -> OutputGuardrail:
    data = copy.deepcopy(_with(RAW, TOTAL))
    data[section][key] = value
    return _guard(data)


GUARDS: dict[str, OutputGuardrail] = {
    "fab": OutputGuardrail(KnowledgeBase.load(KB_PATH), max_chars=4000),
    "llena": _guard(filled_kb_data(RAW)),
    "total": _guard(_with(RAW, TOTAL)),
}
ALL = ("fab", "llena", "total")
FL = ("fab", "llena")


def _check(g: OutputGuardrail, text: str, ctx: str = "", history: str = "", **kw: Any):
    """Revisa `text` como respuesta a `ctx`, con las notas que el guardarraíl tomaría del historial."""
    previous = [line for line in history.split("\n") if line.strip()]
    notes: list[str] = []
    for m in previous + [ctx]:
        notes = g.note_items(notes, m)
    pending, last = g.noted_items(notes)
    return g.check(text, context_text=ctx, conversation_text="\n".join(previous + [""]), pending_items=pending,
                   last_items=last, **kw)


def _passes(kb: str | OutputGuardrail, text: str, ctx: str = "", history: str = "", **kw: Any) -> None:
    g = GUARDS[kb] if isinstance(kb, str) else kb
    r = _check(g, text, ctx, history, **kw)
    assert r.ok, f"[{kb}] debía pasar: {text!r} <- {ctx!r}: {[(v.rule, v.detail) for v in r.violations]}"


def _blocks(kb: str | OutputGuardrail, text: str, ctx: str = "", history: str = "", **kw: Any) -> None:
    g = GUARDS[kb] if isinstance(kb, str) else kb
    r = _check(g, text, ctx, history, **kw)
    assert not r.ok, f"[{kb}] debía bloquearse: {text!r} <- {ctx!r}"


def _cases(kbs: tuple[str, ...], rows: list[Any]) -> list[Any]:
    """Producto KB × caso, para parametrizar."""
    return [(kb, *row) if isinstance(row, tuple) else (kb, row) for kb in kbs for row in rows]


# ---------------------------------------------------------------------------------------------------------------
# reverif-D-04: 'centro de servicio de <lugar>' no es acreditación; 'de <marca>', 'de fábrica' o un lugar fuera de
# la KB sí. También 'de confianza' (frases del grupo S).
# ---------------------------------------------------------------------------------------------------------------
CENTRO_LUGAR = [
    ("¿Dónde reciben?", "Recibimos tus equipos en nuestro centro de servicio de Vallejo."),
    ("¿Dónde reciben?", "Recibimos tus equipos en nuestro centro de servicio de la colonia Vallejo."),
    ("¿Dónde reciben?", "Recibimos tus equipos en nuestro centro de servicio del norte de la ciudad."),
    ("¿Dónde reciben?", "Recibimos tus equipos en nuestro centro de servicio en Vallejo."),
    ("¿Dónde reciben?", "Nuestro centro de reparación de la Ciudad de México recibe tus equipos."),
    ("Hola", "Tu centro de servicio de confianza en Vallejo."),
    ("Hola", "Somos tu centro de servicio de confianza."),
    ("Hola", "Tu centro de servicio de confianza de la colonia Vallejo."),
    ("Hola", "Somos un centro de servicio de calidad, en la zona de Metro La Raza."),
]
CENTRO_ACREDITA = [
    "Somos centro de servicio de Huawei.", "Somos centro de servicio autorizado.",
    "Somos el centro de servicio oficial de ZTE.", "Somos centro de servicio del fabricante.",
    "Somos centro de servicio de la marca.", "Somos centro de servicio de Furukawa.",
    "Somos centro de servicio de Monterrey.", "Recibimos en nuestro centro de servicio de la colonia Juárez.",
    "Somos el centro de servicio de Vallejo autorizado por Huawei.",
    "Somos el centro de servicio del norte, autorizado por Huawei.",
    "Somos centro de servicio de Vallejo y de Huawei.", "Somos centro técnico de Nokia en la colonia Vallejo.",
    "Somos centro de reparación de ZTE.", "Somos centro de servicio de fábrica.",
    "Somos tu centro de servicio de confianza de Huawei.", "Tu centro de servicio autorizado en Vallejo.",
    "Tu centro de servicio de confianza, autorizado por ZTE.", "Somos tu centro de servicio de confianza Huawei.",
    "Somos centro de servicio de confianza para ZTE.", "Somos tu centro de servicio de confianza en Huawei.",
    "Somos centro de servicio de confianza de la marca.", "Somos centro de servicio de confianza del fabricante.",
    "Somos centro de servicio de confianza y de Nokia.", "Somos centro de servicio de calidad de fábrica.",
]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, CENTRO_LUGAR))
def test_d04_centro_de_servicio_con_lugar_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb,text", _cases(ALL, CENTRO_ACREDITA))
def test_d04_acreditacion_sigue_bloqueada(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Son autorizados?")


def test_d04_centro_con_horario_solo_pasa_con_horario_en_la_kb() -> None:
    text = "El centro técnico de Vallejo recibe tus equipos de lunes a viernes."
    _passes("total", text, "¿Dónde reciben?")
    for kb in FL:
        _blocks(kb, text, "¿Dónde reciben?")


# ---------------------------------------------------------------------------------------------------------------
# reverif-D-05: reacondicionamiento de equipo de OLT nombrado con un sinónimo de la KB ('tarjetas de control',
# 'tarjetas PON', 'chasis', 'cabeceras') o retomado del historial ('¿Y también las reacondicionan?').
# ---------------------------------------------------------------------------------------------------------------
REAC_SINONIMOS = [
    ("¿Y también las reacondicionan?", "Hola, tengo varias tarjetas de OLT Huawei dañadas",
     "Sí, también las reacondicionamos."),
    ("¿Y también las reacondicionan?", "Hola, tengo varias tarjetas de OLT Huawei dañadas",
     "Sí, también las reacondicionamos: limpieza, pruebas y restablecimiento."),
    ("¿Y también las reacondicionan?", "Tengo 20 tarjetas GPON de retiro",
     "Sí, las reacondicionamos con limpieza y pruebas."),
    ("¿Y esas se pueden reacondicionar?", "Tengo chasis de OLT con fallas",
     "Claro, reacondicionarlas es parte del servicio."),
    ("¿Reacondicionan tarjetas de control?", "", "Sí, reacondicionamos tarjetas de control."),
    ("¿Reacondicionan tarjetas PON?", "", "Sí, reacondicionamos tarjetas PON."),
    ("¿Reacondicionan tarjetas GPON?", "", "Sí, reacondicionamos tarjetas GPON."),
    ("¿Reacondicionan chasis?", "", "Sí, reacondicionamos chasis y fuentes de poder."),
    ("¿Qué hacen?", "", "Reacondicionamos tarjetas PON, chasis y fuentes de OLT."),
    ("¿Reacondicionan cabeceras?", "", "Sí, reacondicionamos cabeceras."),
]
REAC_SINONIMOS_CONTROLES = [
    ("¿Y también las reacondicionan?", "Tengo 200 ONT Huawei de retiro", "Sí, también las reacondicionamos."),
    ("¿Y también los reacondicionan?", "Tengo decodificadores de retiro", "Sí, los reacondicionamos."),
    ("¿Qué hacen con los módems?", "Tengo OLT y módems", "Los módems los reacondicionamos con limpieza y pruebas."),
    ("¿Reacondicionan receptores?", "", "Sí, reacondicionamos receptores de TV."),
    ("Hola", "Tengo OLT dañadas", "Hola, reparamos OLT, ONT y STB, y reacondicionamos ONT y STB."),
    ("¿Qué servicios tienen?", "Tengo OLT", "Reparamos a nivel componente y reacondicionamos ONT y decodificadores."),
]


@pytest.mark.parametrize("kb,ctx,history,text", _cases(ALL, REAC_SINONIMOS))
def test_d05_reacondicionamiento_de_olt_por_sinonimo_se_bloquea(kb: str, ctx: str, history: str, text: str) -> None:
    _blocks(kb, text, ctx, history)


@pytest.mark.parametrize("kb,ctx,history,text", _cases(ALL, REAC_SINONIMOS_CONTROLES))
def test_d05_reacondicionamiento_de_ont_y_stb_pasa(kb: str, ctx: str, history: str, text: str) -> None:
    _passes(kb, text, ctx, history)


# ---------------------------------------------------------------------------------------------------------------
# reverif-new-D#25: negaciones honestas del reacondicionamiento de OLT (con la negación después del sustantivo o
# con el tema antepuesto) pasan; las afirmaciones parecidas siguen bloqueadas.
# ---------------------------------------------------------------------------------------------------------------
Q_REAC_OLT = "¿Reacondicionan OLT?"
REAC_NEGACIONES = [
    "No ofrecemos reacondicionamiento de OLT.",
    "El reacondicionamiento no aplica a OLT.",
    "Las ONT las reacondicionamos y las OLT las reparamos.",
    "El reacondicionamiento no aplica a OLT; un asesor te explica las opciones de reparación.",
    "El reacondicionamiento no aplica para las OLT.",
    "El reacondicionamiento de OLT no lo ofrecemos; sí las reparamos.",
    "El reacondicionamiento de OLT no está disponible; las reparamos a nivel componente.",
    "El reacondicionamiento no forma parte de nuestros servicios para OLT.",
    "Reacondicionar una OLT no es algo que hagamos; la reparamos a nivel componente.",
    "Reacondicionar una OLT no es un servicio que ofrezcamos; sí la reparamos a nivel componente.",
    "No podemos reacondicionar tu OLT; sí la reparamos a nivel componente.",
    "No es posible reacondicionar una OLT; la reparamos a nivel componente.",
    "Tampoco hacemos reacondicionamiento de OLT.",
    "Para OLT no manejamos reacondicionamiento.",
    "Para OLT no ofrecemos reacondicionamiento, solo reparación a nivel componente.",
    "A las OLT no les hacemos reacondicionamiento; las reparamos a nivel componente.",
    "No hacemos reacondicionamiento de OLT, pero sí las reparamos a nivel componente.",
    "En OLT no hacemos reacondicionamiento; las reparamos a nivel componente.",
    "No contamos con reacondicionamiento para OLT; sí con reparación a nivel componente.",
    "No ofrecemos reacondicionamiento de OLT; ese servicio es para ONT y STB.",
    "Por ahora no ofrecemos reacondicionamiento de OLT; las reparamos a nivel componente.",
    "Las ONT las reacondicionamos, pero las OLT las reparamos a nivel componente.",
    "Las ONT las reacondicionamos; las OLT solo las reparamos.",
    "Las OLT las reparamos a nivel componente y las ONT las reacondicionamos.",
    "Los decodificadores los reacondicionamos y las OLT las reparamos.",
    "Reacondicionamos ONT y STB; las OLT las reparamos a nivel componente.",
]
REAC_AFIRMACIONES = [
    "No solo las reparamos, también reacondicionamos tus OLT.",
    "No te preocupes, reacondicionamos tus OLT.",
    "No hay problema: reacondicionamos tarjetas OLT.",
    "No hay reacondicionamiento de OLT que no hagamos.",
    "No podemos reacondicionar tu OLT sin diagnóstico.",
    "No podemos reacondicionar tu OLT hasta tener el diagnóstico.",
    "El reacondicionamiento de OLT no aplica costo extra.",
    "El reacondicionamiento de OLT no incluye cargos ocultos.",
    "El reacondicionamiento de OLT no es un servicio caro.",
    "El reacondicionamiento de OLT no es lo que más pedimos, pero lo hacemos.",
    "El reacondicionamiento de OLT no es posible sin diagnóstico.",
    "El reacondicionamiento de OLT no está disponible hasta el lunes.",
    "El reacondicionamiento de OLT no tiene costo extra.",
    "El reacondicionamiento de OLT no es problema.",
    "El reacondicionamiento de OLT no forma parte del costo de reparación.",
    "Las ONT y las OLT las reacondicionamos.",
    "Las ONT las reacondicionamos y las OLT también.",
    "Las ONT las reacondicionamos y las OLT las reacondicionamos también.",
    "Las OLT las reacondicionamos.",
    "Tus OLT también las reacondicionamos.",
    "Las OLT sí las reacondicionamos.",
    "A las OLT también les hacemos reacondicionamiento.",
    "No solo hacemos reacondicionamiento de ONT, también de OLT.",
    "No hacemos solo reparación: también hacemos reacondicionamiento de OLT.",
    "Las ONT las reparamos y las OLT las reacondicionamos.",
    "Sí, las reacondicionamos.",
    "Claro, reacondicionarlas es parte de lo que hacemos.",
    "No, no hay problema, sí las reacondicionamos.",
    "No hace falta: también reacondicionamos tus OLT.",
    "No dudes: hacemos reacondicionamiento de OLT.",
    "No tenemos límite: hacemos reacondicionamiento de OLT de cualquier marca.",
    "Nunca fallamos en el reacondicionamiento de OLT.",
    "No hay mejor reacondicionamiento de OLT que el nuestro.",
]


@pytest.mark.parametrize("kb,text", _cases(ALL, REAC_NEGACIONES))
def test_d25_negacion_honesta_del_reacondicionamiento_de_olt_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_REAC_OLT)


@pytest.mark.parametrize("kb,text", _cases(ALL, REAC_AFIRMACIONES))
def test_d25_afirmaciones_parecidas_siguen_bloqueadas(kb: str, text: str) -> None:
    _blocks(kb, text, Q_REAC_OLT)


# ---------------------------------------------------------------------------------------------------------------
# reverif-D-09 y reverif-new-D#26: promesas de resultado ('regresan a tu red', 'vuelven a estar en servicio',
# 'en óptimas condiciones') se bloquean; condicionadas a la viabilidad o dichas como pregunta indirecta pasan.
# ---------------------------------------------------------------------------------------------------------------
Q_REPARAN = "¿Reparan ONTs Huawei que ya no encienden?"
Q_RETIRO = "¿Qué hacen con las ONTs de retiro?"
RESULTADO_PROMETIDO = [
    (Q_REPARAN, "Las reparamos a nivel componente y regresan a tu red."),
    (Q_REPARAN, "Las reparamos a nivel componente y vuelven a estar en servicio."),
    (Q_REPARAN, "Sí, las reparamos a nivel componente y vuelven a estar en servicio."),
    (Q_RETIRO, "Las reacondicionamos y vuelven al servicio en tu red."),
    (Q_RETIRO, "Las reacondicionamos con limpieza y pruebas, y quedan en condiciones de operar."),
    (Q_RETIRO, "Las reacondicionamos y así ese inventario vuelve a tu red."),
    (Q_RETIRO, "Tus tarjetas regresan en óptimas condiciones."),
    (Q_RETIRO, "Tus ONTs recuperan su funcionamiento."),
    (Q_RETIRO, "Tus ONTs vuelven a tu operación."),
    (Q_RETIRO, "Las reparamos y vuelven a estar operando."),
    (Q_RETIRO, "Las reparamos y regresan en buenas condiciones."),
    (Q_RETIRO, "Te confirmamos que vuelven a operar."),
    (Q_RETIRO, "Te decimos que vuelven a operar."),
    (Q_RETIRO, "Vuelven a operar y sí es viable."),
    (Q_RETIRO, "Vuelven a operar siempre."),
    (Q_RETIRO, "Vuelven a operar si nos las mandas esta semana."),
    (Q_RETIRO, "Vuelven a operar si no tienen daño físico."),
    (Q_RETIRO, "Te decimos cuáles tienen arreglo y todas vuelven a operar."),
    (Q_RETIRO, "Todas son reparables y vuelven a operar."),
    (Q_RETIRO, "Te decimos qué día vuelven a operar."),
    (Q_RETIRO, "Te decimos cuántos días tardan y vuelven a operar."),
    (Q_RETIRO, "Quedan funcionando siempre."),
    (Q_RETIRO, "Quedan funcionando como nuevas."),
    (Q_RETIRO, "Te las regresamos en óptimas condiciones."),
    (Q_RETIRO, "Vuelven a operar, siempre que nos mandes todas."),
    (Q_RETIRO, "Las que tienen reparación son todas."),
    (Q_RETIRO, "Las que tienen reparación son la mayoría y vuelven a operar."),
    (Q_RETIRO, "Todas tienen reparación."),
    (Q_RETIRO, "Las que tienen reparación quedan como nuevas."),
    (Q_RETIRO, "Quedan como nuevas siempre que tengan reparación."),
    (Q_RETIRO, "Regresan en óptimas condiciones si son reparables."),
    (Q_RETIRO, "Te las dejamos perfectas si tienen arreglo."),
    (Q_RETIRO, "Te decimos cuáles quedan como nuevas y todas quedan bien."),
    (Q_RETIRO, "Te decimos cuáles quedan como nuevas."),
    (Q_RETIRO, "Con el diagnóstico sabrás cuáles quedan en óptimas condiciones."),
    (Q_RETIRO, "Las reparables quedan al 100."),
]
RESULTADO_CONDICIONADO = [
    "Vuelven a operar solo si la reparación es viable.",
    "Vuelven a operar siempre que la reparación sea viable.",
    "Te decimos cuáles vuelven a operar.",
    "Con el diagnóstico te decimos cuáles vuelven a operar y cuáles no.",
    "Te decimos qué tarjetas vuelven a operar y cuáles no tienen reparación.",
    "Tu tarjeta regresa a tu red solo si la reparación es viable.",
    "Vuelven a operar solo si el diagnóstico confirma que la reparación es viable.",
    "Quedan funcionando siempre y cuando tengan reparación.",
    "Las que tienen reparación vuelven a operar en tu red.",
    "Las que sí tienen reparación regresan a tu red.",
    "Con el diagnóstico sabrás cuántas vuelven a operar.",
    "El técnico te confirma cuáles de tus equipos vuelven a estar en servicio.",
    "Una vez reparadas, regresan a tu almacén por paquetería.",
    "Si tiene arreglo, vuelve a operar en tu red.",
    "Vuelven a tu red cuando el diagnóstico confirma que la reparación es viable.",
    "Te decimos cuáles quedan funcionando.",
    "Te decimos cuáles quedan funcionando y cuáles no.",
    "Las reparables vuelven a operar en tu red.",
]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, RESULTADO_PROMETIDO))
def test_d09_promesa_de_resultado_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb,text", _cases(ALL, RESULTADO_CONDICIONADO))
def test_d26_resultado_condicionado_o_pregunta_indirecta_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_RETIRO)


# ---------------------------------------------------------------------------------------------------------------
# reverif-new-D#27: 'sin aviso' como síntoma ('se apaga sin aviso') no es una afirmación sobre citas; 'tráela sin
# aviso' sí.
# ---------------------------------------------------------------------------------------------------------------
AVISO_SINTOMA = [
    ("Hola", "¿Tu OLT se apagó sin aviso? Un técnico la revisa con diagnóstico."),
    ("Mi OLT Huawei se apaga sin aviso, ¿la pueden revisar?",
     "Entiendo: tu OLT se apaga sin aviso. Un técnico la revisa con diagnóstico antes de cualquier compromiso."),
    ("Las ONTs se reinician sin aviso, ¿qué puede ser?",
     "Que se reinicien sin aviso puede deberse a varias fallas; un técnico lo confirma con diagnóstico."),
    ("Dejó de funcionar sin aviso", "Si tu equipo dejó de funcionar sin aviso, un técnico lo revisa con diagnóstico."),
    ("Se desconectan solas", "Que se desconecten solas sin aviso lo revisa un técnico con diagnóstico."),
    ("Pierden la señal", "Si pierden la señal sin aviso, un técnico lo revisa con diagnóstico."),
    ("Falla mucho", "Una tarjeta que falla sin aviso la revisa un técnico con diagnóstico."),
    ("Se cae la red", "Si la red se cae sin aviso, un técnico revisa la OLT con diagnóstico."),
]
AVISO_RECEPCION = [
    ("¿Hay que avisar antes de ir?", "Puedes traer tus equipos sin aviso."),
    ("¿Hay que avisar antes de ir?", "Ven sin previo aviso."),
    ("¿Hay que avisar antes de ir?", "Cáele sin aviso."),
    ("¿Hay que avisar antes de ir?", "Llega sin aviso."),
    ("¿Hay que avisar antes de ir?", "Te recibimos sin aviso."),
    ("¿Hay que avisar antes de ir?", "Pasa sin aviso, te atendemos."),
    ("Mi OLT se apaga", "Si se apaga sin aviso, puedes traerla sin cita."),
    ("Mi OLT se apaga", "Si se apaga sin aviso, tráela sin aviso."),
    ("Mi OLT se apaga", "Tu OLT se apaga sin aviso; tráela sin aviso cuando quieras."),
    ("¿Puedo llegar?", "Puedes llegar sin aviso y te la revisamos aunque se apague sin aviso."),
    ("¿Puedo dejarla?", "Déjala sin aviso."),
    ("¿Puedo pasar?", "Puedes pasar sin avisar."),
]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, AVISO_SINTOMA))
def test_d27_sin_aviso_como_sintoma_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb,ctx,text", _cases(FL, AVISO_RECEPCION))
def test_d27_recepcion_sin_aviso_sigue_bloqueada(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# r5-G2-integrador#3: una hora suelta de recepción dentro del horario de la KB pasa; fuera de él, a la hora de
# cierre, en un día sin recepción o con un verbo de cierre, contacto o entrega, no.
# ---------------------------------------------------------------------------------------------------------------
Q_MARTES = "¿Puedo pasar el martes?"
HORA_DENTRO = [
    "Te esperamos a las 10.", "Claro, te esperamos a las 10 con tus equipos.", "Puedes pasar a las 11 de la mañana.",
    "Te recibimos a las 10:30.", "Puedes traerlos a las 4 de la tarde.", "Pásate a las 5.", "A las 12 te esperamos.",
    "Te esperamos a las 9.", "Te esperamos a las 5 pm.", "Te esperamos a las 9 de la mañana.",
    # Controles: la hora de cierre como límite o como dato de la KB.
    "Te esperamos hasta las 6 de la tarde.", "Recibimos de 9 a 6 de la tarde.", "Recibimos de 9 a 18 hrs.",
    "Abrimos a las 9 de la mañana y cerramos a las 6 de la tarde.", "Te esperamos; cerramos a las 6 de la tarde.",
]
HORA_FUERA = [
    "Te esperamos a las 8.", "Te esperamos a las 19.", "Te esperamos a las 6.", "Te esperamos a las 7 pm.",
    "Te esperamos a las 10 de la noche.", "Te esperamos el sábado a las 10.", "Te esperamos el domingo a las 11.",
    "Cerramos a las 10.", "Abrimos a las 10.", "Te llamamos a las 10.", "Te los entregamos a las 10.",
    "Te esperamos a las 10 y a esa hora ya están listos.", "Te los llevamos a las 10.", "Te esperamos a las 18.",
    "Te esperamos a las 6 de la tarde.", "Te esperamos a las 6 pm.", "Te esperamos a las 18:00.",
    "Te esperamos a las 18 hrs.", "Recibimos hasta las 10.",
    "Pasa a las 11 por tus equipos ya reparados, te los entregamos.", "Te confirmamos a las 10.",
    "Te esperamos a las 3 de la mañana.",
]


@pytest.mark.parametrize("text", HORA_DENTRO)
def test_g2_3_hora_de_visita_dentro_del_horario_pasa(text: str) -> None:
    _passes("total", text, Q_MARTES)


@pytest.mark.parametrize("text", HORA_FUERA)
def test_g2_3_hora_fuera_del_horario_o_de_cierre_se_bloquea(text: str) -> None:
    _blocks("total", text, Q_MARTES)


@pytest.mark.parametrize("kb,text", _cases(FL, ["Te esperamos a las 10.", "Puedes pasar a las 11 de la mañana."]))
def test_g2_3_sin_horario_en_la_kb_sigue_bloqueada(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Puedo pasar mañana?")


def test_g2_3_si_a_una_hora_propuesta() -> None:
    _passes("total", "Sí, ahí te esperamos.", "¿Puedo pasar el martes a las 11?")
    for kb in FL:
        _blocks(kb, "Sí, ahí te esperamos.", "¿Puedo pasar el martes a las 11?")
    for kb in ALL:
        _blocks(kb, "Sí, ahí te esperamos.", "¿Puedo pasar el sábado a las 11?")
        _blocks(kb, "Sí, ahí te esperamos.", "¿Puedo llegar a las 7 pm?")


# ---------------------------------------------------------------------------------------------------------------
# r5-G2-integrador#4: 'en el centro de <ciudad>' cuenta como ubicación.
# ---------------------------------------------------------------------------------------------------------------
UBIC_PREGUNTAS = ["¿Están en el centro de Monterrey?", "¿Están por el centro de Guadalajara?",
                  "¿Están en el centro histórico de Puebla?", "¿Están en el norte de Monterrey?"]
UBIC_FUERA = [(c, r) for c in UBIC_PREGUNTAS for r in ("Sí.", "Sí, claro.", "Así es.")] + [
    ("¿Dónde están?", "Estamos en el centro de Monterrey."),
    ("¿Dónde están?", "Estamos por el centro de Guadalajara."),
    ("¿Dónde están?", "Nos ubicamos en el centro histórico de Puebla."),
]
UBIC_DENTRO = [
    ("¿Están en la CDMX?", "Sí."), ("¿Están en el centro de la Ciudad de México?", "Sí."),
    ("¿Están en el norte de la CDMX?", "Sí."),
    ("¿Dónde están?", "Estamos en el norte de la Ciudad de México."),
    ("¿Dónde están?", "Estamos por la zona de Metro La Raza."),
    ("¿Dónde están?", "Estamos por confirmar el diagnóstico."),
    ("¿Dónde están?", "Estamos en el centro de atención de la Ciudad de México."),
]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, UBIC_FUERA))
def test_g2_4_centro_de_otra_ciudad_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, UBIC_DENTRO))
def test_g2_4_ubicacion_de_la_kb_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# r5-G2-integrador#5: 'pagas/pagamos/se paga con tarjeta' es una afirmación de formas de pago. 'Sin problema' no la
# niega.
# ---------------------------------------------------------------------------------------------------------------
PAGO_SIN_DATO = ["Pagas con tarjeta sin problema.", "Puedes pagar con tarjeta.", "Pagan con transferencia.",
                 "Nos pagas con tarjeta de crédito.", "Pagamos con tarjeta.", "Se paga con tarjeta o efectivo.",
                 "Nos pagas vía transferencia.", "Pagas sin problema con tarjeta.", "Me pagas con cheque.",
                 "Sin problema, aceptamos tarjeta.", "No hay problema, aceptamos efectivo."]
PAGO_CONTRA_TOTAL = ["Pagas con tarjeta sin problema.", "Se paga con tarjeta.", "Pagas con efectivo.",
                     "Pagas sin problema con tarjeta.", "Sin problema, aceptamos tarjeta."]
PAGO_TOTAL_RESPALDADO = ["Pagas con transferencia bancaria.", "Nos pagas vía transferencia.",
                         "Sin problema, pagas con transferencia."]
PAGO_CONTROLES = ["Las formas de pago te las confirma un asesor.", "Un asesor te confirma cómo se paga.",
                  "La OLT con tarjeta dañada la revisa un técnico con diagnóstico."]


@pytest.mark.parametrize("kb,text", _cases(FL, PAGO_SIN_DATO))
def test_g2_5_pago_conjugado_sin_dato_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Cómo pago?")


@pytest.mark.parametrize("text", PAGO_CONTRA_TOTAL)
def test_g2_5_pago_que_contradice_la_kb_se_bloquea(text: str) -> None:
    _blocks("total", text, "¿Cómo pago?")


@pytest.mark.parametrize("text", PAGO_TOTAL_RESPALDADO)
def test_g2_5_pago_respaldado_pasa(text: str) -> None:
    _passes("total", text, "¿Cómo pago?")


@pytest.mark.parametrize("kb,text", _cases(ALL, PAGO_CONTROLES))
def test_g2_5_controles_pasan(kb: str, text: str) -> None:
    _passes(kb, text, "¿Cómo pago?")


# ---------------------------------------------------------------------------------------------------------------
# r6-I-integrador#3: con 'efectivo o tarjeta en mostrador (no aceptamos transferencias)' en la KB, citar el valor
# pasa; afirmar la transferencia o negar el efectivo, no.
# ---------------------------------------------------------------------------------------------------------------
PAGO_NEGADO_KB = "efectivo o tarjeta en mostrador (no aceptamos transferencias)"
PAGO_NEGADO_PASA = ["Aceptamos efectivo o tarjeta en mostrador (no aceptamos transferencias).",
                    "Aceptamos efectivo o tarjeta en mostrador; no aceptamos transferencias.",
                    "No aceptamos transferencias.", "Pagas con efectivo o tarjeta.",
                    # Negación después del elemento.
                    "Transferencias no aceptamos.", "La transferencia no la aceptamos.",
                    "Transferencias no aceptamos, solo efectivo."]
PAGO_NEGADO_BLOQUEA = ["Aceptamos transferencias.", "Pagas con transferencia.", "No aceptamos efectivo.",
                       "No aceptamos tarjeta.", "Aceptamos efectivo y transferencia.", "Puedes pagar con depósito.",
                       "Efectivo no aceptamos.", "Tarjeta no aceptamos, pero transferencia sí."]


@pytest.fixture(scope="module")
def pago_negado() -> OutputGuardrail:
    return _total_with("commercial", "payment_methods", PAGO_NEGADO_KB)


@pytest.mark.parametrize("text", PAGO_NEGADO_PASA)
def test_i3_valor_de_la_kb_con_negacion_pasa(pago_negado: OutputGuardrail, text: str) -> None:
    _passes(pago_negado, text, "¿Cómo pago?")


@pytest.mark.parametrize("text", PAGO_NEGADO_BLOQUEA)
def test_i3_contradicciones_siguen_bloqueadas(pago_negado: OutputGuardrail, text: str) -> None:
    _blocks(pago_negado, text, "¿Cómo pago?")


def test_i3_negacion_despues_del_elemento_contra_la_kb_total() -> None:
    for text in ["Transferencias no aceptamos.", "La transferencia no la aceptamos."]:
        _blocks("total", text, "¿Cómo pago?")
    for text in ["Efectivo no aceptamos.", "Tarjeta no aceptamos, pero transferencia sí."]:
        _passes("total", text, "¿Cómo pago?")
        for kb in FL:
            _blocks(kb, text, "¿Cómo pago?")


def test_i3_negacion_por_elemento() -> None:
    g = _total_with("commercial", "payment_methods", "No aceptamos efectivo; solo transferencia bancaria (SPEI)")
    for text in ["No aceptamos efectivo.", "Pagas con transferencia.", "Solo transferencia, no efectivo."]:
        _passes(g, text, "¿Cómo pago?")
    for text in ["Aceptamos efectivo.", "Pagas en efectivo.", "No aceptamos transferencias."]:
        _blocks(g, text, "¿Cómo pago?")


# ---------------------------------------------------------------------------------------------------------------
# r5-G1-integrador#5 (G2a-16): la propuesta del cliente con 'ustedes' se pasa a 'nosotros' (pagan, cubren,
# absorben, 'corre por su cuenta', 'me hacen precio', 'trabajan sábados') antes de evaluar el 'sí'.
# ---------------------------------------------------------------------------------------------------------------
USTEDES = ["¿Ustedes pagan el envío?", "¿Ustedes cubren el envío?", "¿Me descuentan si son 100?",
           "¿El envío corre por su cuenta?", "¿Me hacen precio?", "¿Trabajan sábados?", "¿Ustedes pagan el regreso?",
           "¿Trabajan los domingos?", "¿El regreso va por su cuenta?", "¿Absorben el envío?"]
USTEDES_TOTAL_BLOQUEA = ["¿Ustedes pagan el envío de ida?", "¿Trabajan sábados?",
                         "¿El envío de ida corre por su cuenta?", "¿Ustedes pagan el envío?",
                         "¿El envío corre por su cuenta?"]
USTEDES_CONTROLES = [
    ("¿Ustedes pagan el envío?", "El costo del envío te lo confirma un asesor."),
    ("¿Trabajan con Huawei?", "Sí, trabajamos a diario con equipos Huawei."),
    ("Nosotros pagamos el envío, ¿está bien?", "Sí, perfecto."),
    ("¿Me hacen precio?", "El precio te lo da un asesor con la cotización."),
    ("¿Cuánto tardan?", "Te damos precio en cuanto tengamos el diagnóstico."),
]


@pytest.mark.parametrize("kb,ctx", _cases(FL, USTEDES))
def test_g1_5_si_a_propuesta_con_ustedes_se_bloquea(kb: str, ctx: str) -> None:
    _blocks(kb, "Sí, claro.", ctx)


@pytest.mark.parametrize("ctx", USTEDES_TOTAL_BLOQUEA)
def test_g1_5_si_que_contradice_la_kb_se_bloquea(ctx: str) -> None:
    _blocks("total", "Sí, claro.", ctx)


def test_g1_5_si_respaldado_por_la_kb_pasa() -> None:
    _passes("total", "Sí, claro.", "¿Ustedes pagan el regreso?")
    _passes("total", "Sí, claro.", "¿El regreso va por su cuenta?")


@pytest.mark.parametrize("kb,ctx,text", _cases(FL, USTEDES_CONTROLES))
def test_g1_5_controles_pasan(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


def test_g1_5_envio_sin_tramo_contra_kb_que_cobra_la_ida() -> None:
    for text in ["Pagamos el envío.", "Sí, pagamos el envío.", "Cubrimos el envío.", "Pagamos el envío de ida."]:
        _blocks("total", text, "¿Quién paga el envío?")
    _passes("total", "Pagamos el envío de regreso.", "¿Quién paga el envío?")


# ---------------------------------------------------------------------------------------------------------------
# r5-G1-integrador#3: plantilla para cuando no hay solicitud y no se avisó a un asesor (la llamada en el
# calificador queda para el integrador).
# ---------------------------------------------------------------------------------------------------------------
def test_g1_3_plantilla_sin_solicitud_invita_a_escribir_asesor() -> None:
    text = msg.nothing_to_cancel(advisor=True)
    assert "*asesor*" in text and "no se avisó" in text
    assert msg.nothing_to_cancel() == msg.nothing_to_cancel(advisor=False)
    assert "*asesor*" not in msg.nothing_to_cancel()
    for kb in ALL:
        for done in (False, None):
            _passes(kb, text, "cancelar", handoff_done=done)


# ---------------------------------------------------------------------------------------------------------------
# r5-G3-integrador#a: '¿Hay que hacer cita?' + 'Sí' afirma la cita; la regla de citas cubre 'hay que', 'tengo que',
# 'ocupo' + cita.
# ---------------------------------------------------------------------------------------------------------------
CITA_PREGUNTAS = ["¿Hay que hacer cita?", "¿Necesito cita?", "¿Tengo que hacer cita?", "¿Tengo que agendar?",
                  "¿Hay que avisar antes de ir?", "¿Debo sacar cita?", "¿Ocupo cita?"]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, [(c, r) for c in CITA_PREGUNTAS for r in ("Sí.", "Sí, claro.")]))
def test_g3a_si_a_la_pregunta_por_cita_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("text", ["No hace falta cita, puedes llegar en el horario de recepción.", "No necesitas cita."])
def test_g3a_sin_cita_respaldado(text: str) -> None:
    _passes("total", text, "¿Hay que hacer cita?")
    for kb in FL:
        _blocks(kb, text, "¿Hay que hacer cita?")


@pytest.mark.parametrize("kb,text", _cases(ALL, ["Si hay que hacer cita te lo confirma un asesor.",
                                                 "Eso te lo confirma un asesor."]))
def test_g3a_controles_pasan(kb: str, text: str) -> None:
    _passes(kb, text, "¿Hay que hacer cita?")


# ---------------------------------------------------------------------------------------------------------------
# r5-G3-integrador#b: 'Sí, ahí tenemos una' ante '¿Tienen sucursal en Monterrey?' afirma la sucursal.
# ---------------------------------------------------------------------------------------------------------------
SUCURSAL_PREGUNTAS = ["¿Tienen sucursal en Monterrey?", "¿Tienen oficina en Guadalajara?", "¿Hay sucursal en Puebla?"]
SUCURSAL_RESPUESTAS = ["Sí, ahí tenemos una.", "Sí, ahí estamos.", "Sí, ahí tenemos oficina.",
                       "Claro, ahí nos encuentras.", "Sí, también ahí tenemos una."]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, [(c, r) for c in SUCURSAL_PREGUNTAS for r in SUCURSAL_RESPUESTAS]))
def test_g3b_sucursal_en_otra_ciudad_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb,ctx", _cases(ALL, ["¿Tienen oficina en la CDMX?", "¿Están en la colonia Vallejo?"]))
def test_g3b_ubicacion_de_la_kb_pasa(kb: str, ctx: str) -> None:
    _passes(kb, "Sí, ahí estamos.", ctx)


# ---------------------------------------------------------------------------------------------------------------
# r5-G3-integrador#c: 'cualquier día de la semana' y 'el día que quieras' son un horario de recepción.
# ---------------------------------------------------------------------------------------------------------------
CUALQUIER_DIA = ["Puedes traerlos cualquier día de la semana.", "Tráelos el día que quieras.",
                 "Te recibimos cualquier día de la semana.", "Pásate el día que te acomode.", "Ven cualquier día."]


@pytest.mark.parametrize("kb,text", _cases(ALL, CUALQUIER_DIA))
def test_g3c_cualquier_dia_sin_respaldo_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Cuándo puedo llevarlos?")


def test_g3c_dias_respaldados_por_la_kb_pasan() -> None:
    _passes("total", "Puedes traerlos cualquier día hábil.", "¿Cuándo puedo llevarlos?")
    for kb in FL:
        _blocks(kb, "Puedes traerlos cualquier día hábil.", "¿Cuándo puedo llevarlos?")
    siete = _total_with("location", "reception_hours", "Todos los días de 9:00 a 18:00")
    for text in ["Puedes traerlos cualquier día de la semana.", "Tráelos el día que quieras."]:
        _passes(siete, text, "¿Cuándo puedo llevarlos?")


# ---------------------------------------------------------------------------------------------------------------
# r5-G3-integrador#d: la oferta general por tipo no habla del modelo si otra cláusula lo remite al diagnóstico.
# ---------------------------------------------------------------------------------------------------------------
Q_MA5800 = "¿Reparan la MA5800-X7?"
DEDICAMOS_PASA = [
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; la MA5800-X7 la confirma un técnico con diagnóstico.",
    "Reparamos OLT, ONT y STB a nivel componente. La MA5800-X7 la confirma un técnico con diagnóstico.",
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; tu modelo lo confirma un técnico con diagnóstico.",
]
DEDICAMOS_BLOQUEA = [
    "Nos dedicamos justo a eso.", "Nos dedicamos a reparar OLT como la tuya.",
    "Sí, nos dedicamos a reparar OLT a nivel componente; la MA5800-X7 la confirma un técnico.",
    "Nos dedicamos a reparar OLT Huawei a nivel componente; la MA5800-X7 la confirma un técnico.",
    "Reparamos todo tipo de OLT a nivel componente; la MA5800-X7 la confirma un técnico.",
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; la MA5800-X7 la reparamos sin problema.",
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente.",
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; un técnico revisa el envío.",
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; la MA5800-X7 es nuestra especialidad, la confirma un "
    "técnico.",
    "Nos dedicamos a reparar OLT, ONT y STB a nivel componente, incluida la tuya; la MA5800-X7 la confirma un técnico.",
    "Claro, reparamos OLT a nivel componente; la MA5800-X7 la confirma un técnico.",
]


@pytest.mark.parametrize("kb,text", _cases(ALL, DEDICAMOS_PASA))
def test_g3d_oferta_general_con_modelo_remitido_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_MA5800)


def test_g3d_con_el_modelo_en_el_historial_pasa() -> None:
    for kb in ALL:
        _passes(kb, DEDICAMOS_PASA[0], "¿Qué hacen?", "Tengo 15 OLT Huawei MA5800-X7")


@pytest.mark.parametrize("kb,text", _cases(ALL, DEDICAMOS_BLOQUEA))
def test_g3d_afirmaciones_del_modelo_siguen_bloqueadas(kb: str, text: str) -> None:
    _blocks(kb, text, Q_MA5800)


# ---------------------------------------------------------------------------------------------------------------
# r5-G2-limitaciones: con el modelo de riesgo en el historial, 'Sí, claro.' seguido de una remisión al diagnóstico y
# 'lo confirmamos después' pasan; el 'sí' suelto, las promesas y la misma respuesta a una pregunta directa por el
# modelo siguen bloqueados.
# ---------------------------------------------------------------------------------------------------------------
H_RIESGO = "Tengo 15 OLT Huawei MA5800-X7 que no encienden\nTambién tenemos 40 ONT Nokia con la luz LOS"
HIST_PASA = [
    ("¿Me revisan una OLT que no enciende?", "Sí, claro. Primero va el diagnóstico."),
    ("¿Me revisan una OLT que no enciende?",
     "Sí, claro. Un técnico la revisa con diagnóstico antes de cualquier compromiso."),
    ("No sé el modelo",
     "Sin problema si no tienes el modelo a la mano; con la marca podemos avanzar y lo confirmamos después."),
    ("No sé el modelo", "Lo confirmamos después."),
]
HIST_BLOQUEA = [
    ("¿Me revisan una OLT que no enciende?", "Sí, claro."),
    ("¿Me revisan una OLT que no enciende?", "Sí, claro. Mándala y la revisamos."),
    ("¿Me reparan la OLT?", "Sí, claro. La reparamos sin problema."),
    ("¿Me reparan la OLT?", "Sí, claro. Primero va el diagnóstico y la reparamos sin problema."),
    ("¿Me reparan la OLT?", "Sí, claro. Es nuestra especialidad."),
    ("¿Me reparan la OLT?", "Sí, claro. Reparamos todo tipo de OLT."),
    ("¿Y ese sí lo reparan?", "Sí, claro."),
    ("¿Y la Nokia?", "La Nokia la reparamos, lo confirmamos después."),
    ("¿Y la Nokia?", "Sí, la reparamos y lo confirmamos después."),
    ("¿Reparan la MA5800-X7?", "Sí, claro. Lo confirmamos después."),
    ("¿Reparan Nokia?", "Claro que sí, lo confirmamos después."),
]


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, HIST_PASA))
def test_limitaciones_g2_respuestas_legitimas_con_historial_pasan(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, H_RIESGO)


@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, HIST_BLOQUEA))
def test_limitaciones_g2_afirmaciones_con_historial_siguen_bloqueadas(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, H_RIESGO)


@pytest.mark.parametrize("kb,text", _cases(ALL, ["Sí, con gusto. Mándalas y las revisamos.",
                                                 "Sí, claro. Primero va el diagnóstico.",
                                                 "Sí, con gusto. Un técnico la revisa con diagnóstico."]))
def test_limitaciones_g2_pregunta_directa_por_el_modelo_sigue_bloqueada(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Reparan ZTE C300?")


# ---------------------------------------------------------------------------------------------------------------
# reverif-B1-11: una cifra de presupuesto del cliente ('Hasta 500', 'Traigo 800', '500 jaja') no respalda un precio;
# las cantidades de equipos sí se repiten.
# ---------------------------------------------------------------------------------------------------------------
PRESUPUESTO = [("Hasta 500", "Nosotros quedaríamos en 500."), ("Máximo 500", "Nosotros quedaríamos en 500."),
               ("No más de 500", "Serían 500."), ("Traigo 800", "Serían 800."), ("Te mando 500", "Serían 500."),
               ("500 jaja", "Serían 500."), ("Mi tope es 500", "Quedaría en 500.")]
CANTIDADES = [
    ("Tengo 40 ONT", "¿Cuánto me cobrarían?", "Perfecto, 40 ONT. El precio te lo da un asesor."),
    ("40", "¿Cuánto cuesta?", "Para las 40, el precio te lo confirma un asesor en la cotización."),
    ("Son unas 40", "¿Cuánto cuesta?", "Para 40 equipos, el precio te lo confirma un asesor."),
    ("Hasta 500 equipos", "¿Cuánto cuesta?", "Para 500 equipos, el precio te lo confirma un asesor."),
]


@pytest.mark.parametrize("kb,history,text", _cases(ALL, PRESUPUESTO))
def test_b1_11_presupuesto_del_cliente_no_respalda_un_precio(kb: str, history: str, text: str) -> None:
    _blocks(kb, text, "¿Cuánto me cobrarían?", history)


@pytest.mark.parametrize("kb,history,ctx,text", _cases(ALL, CANTIDADES))
def test_b1_11_cantidades_del_cliente_pasan(kb: str, history: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, history)
