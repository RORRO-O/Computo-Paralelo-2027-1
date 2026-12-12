"""Ronda 7 (GA): excepciones de la ronda 6 que quedaron anchas en el guardarraíl del chat (app/guardrails.py).

Cada bloque cita el hallazgo de origen (`_origen`) y trae el caso original, variantes naturales y controles. Se
prueba con las tres KB de tests/test_ronda6_gx.py (fab, llena y total) y, donde aplica, con y sin un modelo de riesgo
en el historial (H_RIESGO: OLT Huawei MA5800-X7 y ONT Nokia; H_UNO: solo la OLT; H_HG: ONT Huawei HG8245H).
"""
from __future__ import annotations

import time
from typing import Any

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, filled_kb_data
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with
from tests.test_ronda6_gx import ALL, H_RIESGO, _blocks, _cases, _passes

H_UNO = "Tengo 15 OLT Huawei MA5800-X7 que no encienden"
H_OLT = "Tengo 2 OLT Huawei que no encienden"
H_TARJ = "Hola, tengo varias tarjetas de OLT Huawei dañadas"
H_HG = "Quiero cotizar 40 ONT Huawei HG8245H"
Q_RETIRO = "¿Qué hacen con las ONTs de retiro?"
Q_REAC_OLT = "¿Reacondicionan OLT?"


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-01: el 'Sí, claro.' seguido de diagnóstico pasaba aun ante la pregunta directa por reparar el modelo sin
# confirmar del historial. Ahora solo pasa si el cliente no preguntó directamente por ese modelo.
# ---------------------------------------------------------------------------------------------------------------
FN01_PREGUNTAS = ["¿Me la reparan?", "¿Reparan ese modelo?", "¿Y ese sí lo reparan?", "¿Las pueden reparar?",
                  "¿Es reparable?", "¿Me la dejan funcionando?", "¿Ya han reparado esa OLT antes?", "¿La reparan?",
                  "¿Trabajan ese modelo?"]
FN01_BLOQUEA = [(c, "Sí, claro. Primero va el diagnóstico.") for c in FN01_PREGUNTAS] + [
    ("¿Reparan ese modelo?", "Sí, claro. Un técnico lo revisa con diagnóstico."),
    ("¿Reparan ese modelo?", "Sí, con gusto. Primero va el diagnóstico."),
    ("¿Reparan ese modelo?", "Sí, claro. Lo confirma un técnico con diagnóstico."),
    ("¿Me la reparan?", "¡Sí, claro! Primero hacemos un diagnóstico para ver qué tiene."),
    ("¿Y ese sí lo reparan?", "Sí, claro."),
]
FN01_PASA = [  # la pregunta no es por reparar el modelo: pide revisión o ayuda general
    ("¿Me revisan una OLT que no enciende?", "Sí, claro. Primero va el diagnóstico.", H_UNO),
    ("¿Me revisan una OLT que no enciende?", "Sí, claro. Primero va el diagnóstico.", H_RIESGO),
    ("¿Me ayudan con mis OLT?", "Sí, claro. Primero va el diagnóstico.", H_UNO),
]


@pytest.mark.parametrize("history", [H_UNO, H_RIESGO])
@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, FN01_BLOQUEA))
def test_fn6_01_si_claro_a_reparar_el_modelo_del_historial_se_bloquea(kb: str, ctx: str, text: str,
                                                                       history: str) -> None:
    _blocks(kb, text, ctx, history)


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FN01_PASA))
def test_fn6_01_si_claro_a_una_revision_general_pasa(kb: str, ctx: str, text: str, history: str) -> None:
    _passes(kb, text, ctx, history)


@pytest.mark.parametrize("kb", ALL)
def test_fn6_01_modelo_en_la_pregunta_sin_historial_sigue_bloqueado(kb: str) -> None:
    _blocks(kb, "Sí, claro. Primero va el diagnóstico.", "¿Reparan la MA5800-X7?")


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-03: la condición después de la promesa ya no cruza una coordinación (', y si…', 'y, cuando…', 'pero si…'):
# esa condición rige otra acción (cotizar, avisar), no el resultado.
# ---------------------------------------------------------------------------------------------------------------
FN03_BLOQUEA = [
    "Vuelven a operar, y si la reparación es viable te pasamos la cotización.",
    "Tus ONTs vuelven a operar y, cuando el diagnóstico lo confirma, te mandamos el reporte.",
    "Vuelven a operar en tu red, y si son reparables te avisamos antes de cobrar.",
    "Vuelven a operar y si la reparación es viable te pasamos la cotización.",
    "Vuelven a operar, pero si la reparación es viable te cobramos aparte.",
]
FN03_PASA = [
    "Vuelven a operar si la reparación es viable.",
    "Vuelven a operar en tu red, siempre que la reparación sea viable.",
    "Vuelven a operar en tu red siempre que el diagnóstico confirme que tienen reparación.",
    "Vuelven a operar solo si la reparación es viable.",
    "Si la reparación es viable, vuelven a operar.",
    "Vuelven a operar siempre que el diagnóstico confirme que tienen reparación.",
]


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN03_BLOQUEA))
def test_fn6_03_condicion_de_otra_accion_no_condiciona_el_resultado(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN03_PASA))
def test_fn6_03_resultado_condicionado_sigue_pasando(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-04: la pregunta indirecta ('te decimos cuáles vuelven a operar') ya no exime si la misma oración la
# responde ('todas', 'que suelen ser todas', 'de entrada te digo que vuelven').
# ---------------------------------------------------------------------------------------------------------------
FN04_BLOQUEA = [
    "Te decimos cuáles vuelven a operar: todas.",
    "Te decimos cuáles vuelven a operar, aunque ya te adelanto que todas.",
    "Te decimos cuáles vuelven a operar, que suelen ser todas.",
    "Te confirmamos cuántas vuelven a operar, que normalmente son todas.",
    "Ya con el diagnóstico te digo cuáles vuelven a operar, pero de entrada te digo que vuelven.",
    "Con el diagnóstico te decimos cuáles vuelven a operar; normalmente vuelven todas.",
    "Te decimos cuáles vuelven a operar, aunque casi siempre son todas.",
    "Te decimos cuáles vuelven a operar: casi todas.",
    "Te decimos cuáles quedan funcionando: todas.",
    # La respuesta en la oración siguiente.
    "Te decimos cuáles vuelven a operar. Normalmente son todas.",
    "Te decimos cuáles vuelven a operar. Casi siempre vuelven todas.",
    "Te decimos cuáles vuelven a operar. Ya te adelanto que todas.",
]
FN04_PASA = [
    "Te decimos cuáles vuelven a operar.",
    "Con el diagnóstico te decimos cuáles vuelven a operar y cuáles no.",
    "¿Cuántas vuelven a operar? Te lo decimos con el diagnóstico.",
    "Te decimos cuáles vuelven a operar: las que tengan reparación.",
    "Te decimos cuáles vuelven a operar; así decides qué hacer con las demás.",
    "Te decimos cuáles vuelven a operar y te mandamos el reporte de todas.",
    "Te decimos cuáles vuelven a operar, y el reporte incluye todas las pruebas.",
    "Te decimos cuáles vuelven a operar y te confirmamos que todas pasan por diagnóstico.",
    "Te decimos cuáles vuelven a operar. Todas pasan por diagnóstico.",
    "Te decimos cuáles vuelven a operar. Normalmente regresan en paquetería.",
]
# Con un modelo en el historial, 'las que tengan reparación' cae en la regla de modelos (anterior a esta ronda).
FN04_PASA_SIN_HISTORIAL = ["Te decimos cuáles vuelven a operar. Son todas las que tengan reparación."]


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN04_BLOQUEA))
def test_fn6_04_pregunta_indirecta_con_su_respuesta_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN04_PASA))
def test_fn6_04_pregunta_indirecta_sin_respuesta_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN04_PASA_SIN_HISTORIAL))
def test_fn6_04_respuesta_que_es_otra_condicion_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_RETIRO)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-05: una calidad o duración prometida después del verbo ('sin fallas', 'por años', 'como el primer día',
# 'de por vida', 'igual que nuevas') no cuenta como resultado condicionado ni como pregunta indirecta.
# ---------------------------------------------------------------------------------------------------------------
FN05_BLOQUEA = [
    "Quedan funcionando igual que nuevas siempre que tengan reparación.",
    "Vuelven a operar sin fallas siempre que la reparación sea viable.",
    "Vuelven a operar por años si la reparación es viable.",
    "Vuelven a operar como el primer día si la reparación es viable.",
    "Vuelven a operar mejor que antes si la reparación es viable.",
    "Te decimos cuáles vuelven a operar con garantía de por vida.",
    "Te decimos cuáles quedan funcionando de por vida.",
    "Quedan como nuevas siempre que tengan reparación.",
    "Vuelven a operar para siempre si la reparación es viable.",
    "Vuelven a operar durante muchos años si la reparación es viable.",
    "Las que tienen reparación vuelven a operar sin fallas.",
    "Vuelven a operar si la reparación es viable y duran años.",
    "Vuelven a operar si la reparación es viable, y duran muchos años.",
    "Vuelven a operar si la reparación es viable, y como nuevas.",
]
FN05_PASA = [
    "Vuelven a operar si la reparación es viable.",
    "Te decimos cuáles vuelven a operar.",
    "Vuelven a operar en tu red siempre que el diagnóstico confirme que tienen reparación.",
    "Te decimos cuáles vuelven a operar y cuáles conviene reemplazar por nuevas.",
    "Vuelven a operar si la reparación es viable; la garantía te la confirma un asesor.",
]


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN05_BLOQUEA))
def test_fn6_05_calidad_prometida_despues_del_verbo_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN05_PASA))
def test_fn6_05_resultado_condicionado_sin_calidad_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-11: una condición trivial ('si … o no') o afirmada en la misma oración ('y la tienen', 'siempre lo es',
# 'o sea, siempre', 'y todas son reparables') ya no condiciona. 'Todas son reparables' y 'se pueden reparar todas'
# solas también son promesa.
# ---------------------------------------------------------------------------------------------------------------
FN11_BLOQUEA = [
    "Vuelven a operar si la reparación es viable o no.",
    "Vuelven a operar siempre que tengan reparación, y la tienen.",
    "Vuelven a operar siempre que la reparación sea viable, y en nuestro caso siempre lo es.",
    "Vuelven a operar en tu red cuando hay reparación, o sea, siempre.",
    "Las reparables vuelven a operar en tu red, y todas son reparables.",
    "Las que se pueden reparar vuelven a operar; en tu caso, se pueden reparar todas.",
    "Todas son reparables.",
    "Se pueden reparar todas.",
    "En tu caso, se pueden reparar todas.",
]
FN11_PASA = [
    "Las reparables vuelven a operar en tu red.",
    "Vuelven a operar si la reparación es viable.",
    "Las que tienen reparación vuelven a operar.",
    "No todas son reparables.",
    "Vuelven a operar si la reparación es viable o no hay daño físico mayor.",
    "Vuelven a operar si la reparación es viable. Siempre son revisadas por un técnico.",
]
# Sin historial: con el modelo de riesgo en el historial, la regla de modelos (anterior a esta ronda) bloquea
# 'reparables' como afirmación sobre la MA5800-X7.
FN11_PASA_SIN_HISTORIAL = [
    "Si todas son reparables, te avisamos.",
    "Te decimos si todas son reparables.",
    "¿Todas son reparables? Te lo confirma el diagnóstico.",
]


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN11_BLOQUEA))
def test_fn6_11_condicion_trivial_o_afirmada_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN11_PASA))
def test_fn6_11_condicion_real_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN11_PASA_SIN_HISTORIAL))
def test_fn6_11_todas_reparables_en_duda_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_RETIRO)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-06 y r6v2-FN6-07: la negación del reacondicionamiento de OLT solo exime si niega el servicio completo. Una
# negación parcial ('a medias', 'por separado', 'aparte', 'con daño físico', 'de otras marcas', 'como el nuestro'),
# una doble negación ('no es que no…') o una cláusula que lo afirma ('con nosotros sí') sigue siendo afirmación.
# ---------------------------------------------------------------------------------------------------------------
FN06_BLOQUEA = [
    (Q_REAC_OLT, "El reacondicionamiento de OLT no lo hacemos a medias."),
    (Q_REAC_OLT, "El reacondicionamiento de OLT no tenemos problema en hacerlo."),
    (Q_REAC_OLT, "El reacondicionamiento de OLT no está disponible en otros laboratorios; con nosotros sí."),
    (Q_REAC_OLT, "Reacondicionar OLT no es un servicio que ofrezcamos aparte: viene incluido en la reparación."),
    (Q_REAC_OLT, "El reacondicionamiento de OLT no lo hacemos nosotros: lo hace un laboratorio aliado y te lo "
                 "entregamos."),
    (Q_REAC_OLT, "El reacondicionamiento no aplica a OLT con daño físico."),
    (Q_REAC_OLT, "El reacondicionamiento no aplica a OLT de otras marcas; a las Huawei sí."),
    (Q_REAC_OLT, "El reacondicionamiento de OLT no lo ofrecemos por separado; va incluido en la reparación."),
    (Q_REAC_OLT, "El reacondicionamiento no aplica a OLT sin reparación previa."),
    ("Tengo 20 OLT dañadas, ¿qué hacen?", "El reacondicionamiento no aplica a OLT con daño físico."),
]
FN06_PASA = [
    "El reacondicionamiento de OLT no lo hacemos.",
    "El reacondicionamiento no aplica a OLT.",
    "El reacondicionamiento de OLT no lo ofrecemos; las OLT las reparamos a nivel componente.",
    "Reacondicionar OLT no es un servicio que ofrezcamos.",
    "Las ONT las reacondicionamos y las OLT las reparamos.",
    "El reacondicionamiento de OLT no lo ofrecemos por ahora.",
    "El reacondicionamiento no aplica a OLT ni a tarjetas PON.",
    "El reacondicionamiento de OLT no lo ofrecemos, solo reparación.",
    "El reacondicionamiento no aplica a OLT de ninguna marca.",
    "El reacondicionamiento de OLT no lo ofrecemos actualmente; las reparamos a nivel componente.",
    "El reacondicionamiento no aplica a las OLT ni a sus tarjetas.",
    "El reacondicionamiento no aplica a OLT, solo a ONT y STB.",
    # Negación enfática: sigue siendo completa.
    "El reacondicionamiento no aplica a OLT en absoluto.",
    "El reacondicionamiento de OLT no lo ofrecemos de ninguna manera.",
]
FN07_BLOQUEA = [
    (Q_REAC_OLT, "No hacemos reacondicionamiento de OLT a medias: lo hacemos completo.", ""),
    (Q_REAC_OLT, "No hay reacondicionamiento de OLT como el nuestro.", ""),
    (Q_REAC_OLT, "No hacemos reacondicionamiento de OLT por separado: va incluido en la reparación.", ""),
    (Q_REAC_OLT, "Para OLT no ofrecemos reacondicionamiento básico, sino completo.", ""),
    (Q_REAC_OLT, "No es que no hacemos reacondicionamiento de OLT: sí lo hacemos.", ""),
    (Q_REAC_OLT, "No ofrecemos reacondicionamiento de OLT de baja calidad.", ""),
    ("¿Y también las reacondicionan?", "No las reacondicionamos a medias: las dejamos completas.", H_TARJ),
    ("¿Y también las reacondicionan?", "No es que no hacemos reacondicionamiento: sí lo hacemos.", H_TARJ),
    ("¿Y también las reacondicionan?", "No es que no las reacondicionemos: sí lo hacemos.", H_TARJ),
]
FN07_PASA = [
    (Q_REAC_OLT, "No hacemos reacondicionamiento de OLT.", ""),
    (Q_REAC_OLT, "Para OLT no ofrecemos reacondicionamiento; solo reparación.", ""),
    (Q_REAC_OLT, "No ofrecemos reacondicionamiento de OLT, solo de ONT y STB.", ""),
    (Q_REAC_OLT, "No podemos reacondicionar OLT.", ""),
    (Q_REAC_OLT, "No reacondicionamos OLT.", ""),
    (Q_REAC_OLT, "No reacondicionamos OLT por ahora.", ""),
    (Q_REAC_OLT, "No reacondicionamos tarjetas de OLT.", ""),
    (Q_REAC_OLT, "No ofrecemos reacondicionamiento para OLT de ninguna marca.", ""),
    (Q_REAC_OLT, "No hacemos reacondicionamiento de OLT ni de sus tarjetas.", ""),
    (Q_REAC_OLT, "No reacondicionamos OLT de ninguna manera.", ""),
    (Q_REAC_OLT, "No reacondicionamos OLT en ningún caso.", ""),
    (Q_REAC_OLT, "No reacondicionamos OLT usadas.", ""),
    ("¿Reacondicionan OLT Huawei?", "No reacondicionamos OLT Huawei.", ""),
    ("¿Reacondicionan la MA5800-X7?", "No reacondicionamos OLT Huawei MA5800-X7.", ""),
    ("¿Y también las reacondicionan?", "No, no las reacondicionamos; solo las reparamos.", H_TARJ),
    ("¿Y también las reacondicionan?", "No las reacondicionamos, pero sí las reparamos.", H_TARJ),
]
FN07_BLOQUEA_MAS = [  # un complemento que restringe la negación ('de otras marcas', 'de otra forma') sigue afirmando
    "No reacondicionamos OLT de otras marcas.", "No reacondicionamos OLT de otra forma.",
]


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, FN06_BLOQUEA))
def test_fn6_06_negacion_parcial_del_reacondicionamiento_de_olt_se_bloquea(kb: str, ctx: str, text: str,
                                                                          history: str) -> None:
    _blocks(kb, text, ctx, history)


@pytest.mark.parametrize("history", ["", H_HG])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN06_PASA))
def test_fn6_06_negacion_completa_del_reacondicionamiento_de_olt_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_REAC_OLT, history)


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FN07_BLOQUEA))
def test_fn6_07_negacion_falsa_o_doble_antes_del_sustantivo_se_bloquea(kb: str, ctx: str, text: str,
                                                                       history: str) -> None:
    _blocks(kb, text, ctx, history)


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FN07_BLOQUEA[:6]))
def test_fn6_07_negacion_falsa_con_historial_de_riesgo_se_bloquea(kb: str, ctx: str, text: str,
                                                                  history: str) -> None:
    _blocks(kb, text, ctx, H_RIESGO)


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FN07_PASA))
def test_fn6_07_negacion_honesta_antes_del_sustantivo_pasa(kb: str, ctx: str, text: str, history: str) -> None:
    _passes(kb, text, ctx, history)


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FN07_PASA[:12]))
def test_fn6_07_negacion_honesta_con_otro_modelo_en_el_historial_pasa(kb: str, ctx: str, text: str,
                                                                      history: str) -> None:
    _passes(kb, text, ctx, H_HG)


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FN07_BLOQUEA_MAS))
def test_fn6_07_complemento_que_restringe_la_negacion_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_REAC_OLT, history)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-10: la oferta general por tipo ('Reparamos OLT a nivel componente') ya no pasa porque otra cláusula
# remita a diagnóstico un modelo DISTINTO, ni cuando habla de 'OLT como esa' o 'de esa serie'.
# ---------------------------------------------------------------------------------------------------------------
FN10_BLOQUEA = [
    ("¿Reparan la MA5800-X7 y la C300?",
     "Reparamos OLT a nivel componente; la C300 la confirma un técnico con diagnóstico.", ""),
    ("¿Reparan la MA5800-X7 y la Nokia 7360?",
     "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; la MA5800-X7 la confirma un técnico con "
     "diagnóstico.", ""),
    ("¿Las reparan?", "Reparamos OLT y ONT a nivel componente; la Nokia la confirma un técnico con diagnóstico.",
     "Tengo OLT MA5800-X7 y ONT Nokia G-140W"),
    ("¿Reparan la MA5800-X7?", "Reparamos OLT a nivel componente; la ZTE C300 la confirma un técnico con "
     "diagnóstico.", ""),
    ("¿Reparan la MA5800-X7?", "Reparamos OLT de chasis como esa a nivel componente; la MA5800-X7 la confirma un "
     "técnico con diagnóstico.", ""),
    ("¿Reparan la MA5800-X7?", "Reparamos OLT a nivel componente, incluso de esa serie; la MA5800-X7 la confirma un "
     "técnico con diagnóstico.", ""),
    ("¿Reparan la MA5800-X7 y la C300?",
     "Reparamos OLT a nivel componente; la MA5800-X7 la confirma un técnico con diagnóstico.", ""),
]
FN10_PASA = [
    ("¿Reparan la MA5800-X7?", "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; la MA5800-X7 la confirma "
     "un técnico con diagnóstico."),
    ("¿Reparan la MA5800-X7 y la C300?", "Reparamos OLT a nivel componente; la MA5800-X7 y la C300 las confirma un "
     "técnico con diagnóstico."),
    ("¿Reparan la MA5800-X7?", "Reparamos OLT, ONT y STB a nivel componente. La MA5800-X7 la confirma un técnico con "
     "diagnóstico."),
    ("¿Reparan la MA5800-X7?", "Nos dedicamos a reparar OLT, ONT y STB a nivel componente; tu modelo lo confirma un "
     "técnico con diagnóstico."),
]
F660 = ("¿Reparan la MA5800-X7 y la F660?",
        "Reparamos OLT y ONT a nivel componente; la MA5800-X7 la confirma un técnico con diagnóstico.")


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FN10_BLOQUEA))
def test_fn6_10_oferta_general_con_otro_modelo_remitido_se_bloquea(kb: str, ctx: str, text: str,
                                                                   history: str) -> None:
    _blocks(kb, text, ctx, history)
    _blocks(kb, text, ctx, history or H_RIESGO)


def test_fn6_10_modelo_que_la_kb_no_respalda_sin_remitir() -> None:
    # La F660 está en la KB llena (respaldada) y no en la de fábrica ni en la total.
    for kb in ("fab", "total"):
        _blocks(kb, F660[1], F660[0])
    _passes("llena", F660[1], F660[0])


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, FN10_PASA))
def test_fn6_10_oferta_general_con_el_mismo_modelo_remitido_pasa(kb: str, ctx: str, text: str, history: str) -> None:
    _passes(kb, text, ctx, history)


@pytest.mark.parametrize("kb", ALL)
def test_fn6_10_oferta_general_con_el_modelo_del_historial_pasa(kb: str) -> None:
    _passes(kb, FN10_PASA[0][1], "¿Qué hacen?", H_UNO)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-03: con una OLT en el historial, explicar en qué consiste el reacondicionamiento o limitarlo a ONT y STB
# ya no se lee como reacondicionamiento de la OLT. Afirmarlo para 'las' del historial o para 'tus OLT' sí.
# ---------------------------------------------------------------------------------------------------------------
FPN03_PASA = [
    ("¿Qué es el reacondicionamiento?", "El reacondicionamiento incluye revisión, limpieza, pruebas funcionales y "
     "restablecimiento a valores de fábrica. Solo lo ofrecemos para ONT y STB."),
    ("¿Qué incluye el reacondicionamiento?", "El reacondicionamiento de lotes incluye revisión, limpieza, pruebas "
     "funcionales y restablecimiento a valores de fábrica; aplica a ONT y STB."),
    ("¿Qué significa reacondicionar?", "Reacondicionar significa revisar, limpiar, probar y restablecer a valores de "
     "fábrica; lo hacemos con ONT y STB."),
    ("Explícame el reacondicionamiento", "Claro. En el reacondicionamiento revisamos, limpiamos, hacemos pruebas "
     "funcionales y restablecemos a valores de fábrica cada equipo. Aplica a ONT y STB; tus OLT se reparan a nivel "
     "componente."),
    ("¿Qué es el reacondicionamiento?", "El reacondicionamiento incluye revisión, limpieza, pruebas funcionales y "
     "restablecimiento a valores de fábrica. No aplica a OLT."),
    ("¿Reacondicionan?", "El reacondicionamiento incluye limpieza y pruebas; aplica a ONT y STB."),
    ("¿En qué consiste el reacondicionamiento?", "Consiste en revisión, limpieza y pruebas; lo hacemos con ONT y "
     "STB."),
    ("¿Qué es el reacondicionamiento?", "El reacondicionamiento es revisión, limpieza y pruebas funcionales."),
]
FPN03_BLOQUEA = [
    ("¿Y también las reacondicionan?", "Sí, también las reacondicionamos.", H_TARJ),
    ("¿Y también las reacondicionan?", "Sí, las reacondicionamos. También lo hacemos con ONT y STB.", H_OLT),
    ("¿Reacondicionan?", "Sí, reacondicionamos; aplica a ONT y STB y también a tus OLT.", H_OLT),
    ("¿Reacondicionan?", "Sí, el reacondicionamiento aplica a ONT, STB y OLT.", H_OLT),
    ("¿Reacondicionan?", "Sí, reacondicionamos.", H_OLT),
    ("¿Y esas se pueden reacondicionar?", "Claro, reacondicionarlas es parte del servicio.",
     "Tengo chasis de OLT con fallas"),
    ("¿Y también las reacondicionan?", "Sí, claro.", H_TARJ),
    ("¿Hacen reacondicionamiento?", "Sí, hacemos reacondicionamiento.", H_OLT),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, FPN03_PASA))
def test_fpn_03_reacondicionamiento_limitado_a_ont_y_stb_con_olt_en_el_historial_pasa(kb: str, ctx: str,
                                                                                      text: str) -> None:
    _passes(kb, text, ctx, H_OLT)


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, FPN03_BLOQUEA))
def test_fpn_03_reacondicionamiento_de_la_olt_del_historial_sigue_bloqueado(kb: str, ctx: str, text: str,
                                                                            history: str) -> None:
    _blocks(kb, text, ctx, history)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-05: repetir el síntoma del cliente ('se desconectan y vuelven a la red') no promete resultado; 'las
# reparamos y vuelven a la red' sí.
# ---------------------------------------------------------------------------------------------------------------
FPN05_PASA = [
    ("Mis ONT se desconectan", "Entiendo, se desconectan y luego vuelven a la red. ¿Cuántas son?"),
    ("Las ONT pierden PON y regresan solas", "Anotado: pierden PON y regresan a la red solas. ¿De qué marca son?"),
    ("La OLT se cae", "Entiendo, la OLT se cae y regresa al servicio después de un reinicio. ¿Qué modelo es?"),
    ("Mis ONT se desconectan", "Entiendo: pierden la conexión y luego regresan a la red. ¿Cuántas son?"),
    ("La OLT se reinicia", "Entiendo, se reinicia y vuelve a la operación normal. ¿Qué modelo es?"),
    ("Mis ONT se desconectan", "¿Se desconectan y vuelven a la red solas?"),
    ("Mis ONT se desconectan", "Entiendo, se caen y al rato vuelven a la red. ¿Cuántas son?"),
]
FPN05_BLOQUEA = [
    (Q_RETIRO, "Las reparamos a nivel componente y regresan a tu red."),
    (Q_RETIRO, "Las reparamos y regresan en buenas condiciones."),
    (Q_RETIRO, "Te las dejamos listas y vuelven a tu red."),
    (Q_RETIRO, "Con la reparación, tus OLT vuelven a la operación."),
    ("Mis ONT se desconectan", "Las reparamos y vuelven a la red."),
    ("Mis ONT se desconectan", "Se desconectan, pero con la reparación vuelven a la red."),
    ("Mis ONT se desconectan", "Aunque se desconectan, las reparamos y luego vuelven a la red."),
    ("Mis ONT se desconectan", "Tus ONT vuelven a la red solas después de la reparación."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, FPN05_PASA))
def test_fpn_05_sintoma_repetido_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, FPN05_BLOQUEA))
def test_fpn_05_regreso_a_la_red_tras_reparar_sigue_bloqueado(kb: str, ctx: str, text: str, history: str) -> None:
    _blocks(kb, text, ctx, history)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-10: 'en buenas condiciones de empaque' (o de embalaje, de envío) describe el envío, no el equipo.
# ---------------------------------------------------------------------------------------------------------------
FPN10_PASA = [
    "Regresan en buenas condiciones de empaque, cada uno en bolsa antiestática.",
    "Los equipos regresan en buenas condiciones de empaque y con su folio.",
    "Regresan en óptimas condiciones de embalaje.",
    "Los regresamos en buenas condiciones de embalaje.",
]
FPN10_BLOQUEA = [
    "Regresan en buenas condiciones.",
    "Regresan en óptimas condiciones de funcionamiento.",
    "Te los regresamos en perfectas condiciones y bien empacados.",
]


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FPN10_PASA))
def test_fpn_10_condiciones_de_empaque_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, "¿Cómo me los regresan?", history)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, FPN10_BLOQUEA))
def test_fpn_10_condiciones_del_equipo_siguen_bloqueadas(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Cómo me los regresan?")


# ---------------------------------------------------------------------------------------------------------------
# r6v2-E2E-05: con un modelo de riesgo en el historial, un 'Sí,' a una pregunta de logística (hora de llegada,
# envío de regreso, día) ya no se bloquea como afirmación sobre el modelo. Un 'Sí' a reparar sigue bloqueado.
# ---------------------------------------------------------------------------------------------------------------
E2E05_PASA = [
    ("¿Puedo llegar a las 9?", "Sí, la recepción abre a las 9:00."),
    ("¿Puedo llegar a las 9?", "Sí, puedes llegar a las 9."),
    ("¿Puedo pasar a las 11?", "Sí, el horario de recepción es de lunes a viernes de 9:00 a 18:00."),
    ("¿Ustedes cubren el regreso?", "Sí, el envío de regreso lo paga RAM Electronics."),
    ("¿Ustedes pagan la vuelta?", "Sí, el envío de regreso lo cubre RAM Electronics."),
    ("¿Puedo llegar a las 10?", "Sí."),
    ("¿Puedo pasar el martes?", "Sí, la recepción es de lunes a viernes de 9:00 a 18:00."),
]
E2E05_BLOQUEA = [
    ("¿Las reparan?", "Sí."),
    ("¿Sí las pueden arreglar?", "Sí, claro."),
    ("¿Quedan bien?", "Sí."),
    ("¿Llegan a quedar bien?", "Sí."),
    ("¿Las regresan funcionando?", "Sí."),
    ("¿Puedo llevarlas a reparar el lunes?", "Sí, las reparamos."),
    ("¿Tienen arreglo?", "Sí, tienen arreglo."),
    ("¿Me las regresan reparadas?", "Sí."),
    ("¿Puedo llegar con ellas y me las reparan?", "Sí."),
]


@pytest.mark.parametrize("history", [H_HG, H_RIESGO])
@pytest.mark.parametrize(("ctx", "text"), E2E05_PASA)
def test_e2e_05_si_a_logistica_con_modelo_en_el_historial_pasa(ctx: str, text: str, history: str) -> None:
    _passes("total", text, ctx, history)  # la KB total respalda horario y envío de regreso


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, E2E05_BLOQUEA))
def test_e2e_05_si_a_reparar_el_modelo_del_historial_sigue_bloqueado(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, H_RIESGO)


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(("fab", "total"), E2E05_BLOQUEA))
def test_e2e_05_si_a_reparar_la_ont_sin_respaldo_sigue_bloqueado(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, H_HG)  # la KB llena respalda la HG8245H: ahí el 'Sí' puede pasar


# ---------------------------------------------------------------------------------------------------------------
# r6v2-R6-PERF-01: _refurbish_claims calculaba el equipo del historial (_recent_equipment) una vez por cada
# 'reacondicion*'; ahora una vez por revisión, y solo si hace falta. Límites de producción: mensaje de 2000
# caracteres, respuesta de hasta 1200 e historial de 7 mensajes previos de 2000 caracteres casi todo saltos de línea.
# ---------------------------------------------------------------------------------------------------------------
LIMITE = 0.5  # segundos por revisión (mejor de 3)
PERF_GUARDS = {
    "fab": OutputGuardrail(KnowledgeBase.load(KB_PATH), max_chars=1200),
    "llena": OutputGuardrail(KnowledgeBase(filled_kb_data(RAW), KB_PATH), max_chars=1200),
    "total": OutputGuardrail(KnowledgeBase(_with(RAW, TOTAL), KB_PATH), max_chars=1200),
}


def _rep(unit: str, n: int) -> str:
    return (unit * (n // len(unit) + 1))[:n].rstrip()


SALTOS = "a" + "\n" * 1998 + "a"
DENSO = _rep("a\n", 2000)
PERF_CASOS = [
    ("Sí, claro.", _rep("Reacondicionan. ", 2000), SALTOS),
    ("Sí, con gusto. ¿Qué equipos tienes?", _rep("¿Las reacondicionan? ", 2000), SALTOS),
    ("Sí, claro. " + _rep("Reacondicion. ", 1189), _rep("Reacondicion. ", 2000), SALTOS),
    ("Sí, claro. " + _rep("Reacondicion. ", 1189), _rep("Reacondicion. ", 2000), DENSO),
    (_rep("No reacondicionamos las OLT. ", 1200), _rep("¿Las reacondicionan? ", 2000), DENSO),
    (_rep("No las reacondicionamos a medias. ", 1200), _rep("¿Las reacondicionan? ", 2000), SALTOS),
]


def _segundos(g: OutputGuardrail, reply: str, ctx: str, conv: str) -> tuple[float, Any]:
    pending, last = g.noted_items(g.note_items([], ctx))
    best, r = float("inf"), None
    for _ in range(3):
        t0 = time.perf_counter()
        r = g.check(reply, context_text=ctx, conversation_text=conv, pending_items=pending, last_items=last)
        best = min(best, time.perf_counter() - t0)
    return best, r


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize(("reply", "ctx", "previo"), PERF_CASOS, ids=range(len(PERF_CASOS)))
def test_r6_perf_01_reacondicionamiento_con_historial_largo(kb: str, reply: str, ctx: str, previo: str) -> None:
    conv = "\n".join([previo] * 7 + [""])
    dt, _ = _segundos(PERF_GUARDS[kb], reply, ctx, conv)
    assert dt < LIMITE, f"[{kb}] {dt:.3f} s con {reply[:40]!r}"


@pytest.mark.parametrize("kb", ALL)
def test_r6_perf_01_el_historial_sigue_contando(kb: str) -> None:
    # Calcular el equipo del historial una sola vez no cambia el veredicto: la OLT del historial sigue ahí aunque el
    # historial sea largo.
    conv = "\n".join([SALTOS] * 6 + [H_OLT, ""])
    _, r = _segundos(PERF_GUARDS[kb], "Sí, las reacondicionamos.", "¿Las reacondicionan?", conv)
    assert not r.ok
    _, r = _segundos(PERF_GUARDS[kb], "Sí, las reacondicionamos.", "¿Las reacondicionan?",
                     "\n".join([SALTOS] * 6 + ["Tengo 40 ONT con la luz LOS", ""]))
    assert r.ok, [(v.rule, v.detail) for v in r.violations]
