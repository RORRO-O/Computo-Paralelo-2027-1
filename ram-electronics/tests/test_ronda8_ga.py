"""Ronda 8 (GA): promesas y condiciones, preguntas indirectas, reacondicionamiento, modelos y el síntoma repetido.

Cada bloque cita el hallazgo de origen (`_origen`) y trae los casos originales, variantes naturales y controles. Se
prueba con las tres KB de tests/test_ronda6_gx.py (fab, llena y total) y, donde aplica, con y sin un modelo de riesgo
en el historial (H_RIESGO: OLT Huawei MA5800-X7 y ONT Nokia; H_UNO: solo la OLT; H_RETIRO: ONT Huawei HG8245H).
"""
from __future__ import annotations

import time

import pytest

from tests.test_ronda6_gx import ALL, H_RIESGO, _blocks, _cases, _passes
from tests.test_ronda7_ga import PERF_GUARDS, SALTOS, _rep

H_UNO = "Tengo 15 OLT Huawei MA5800-X7 que no encienden"
H_TARJ = "Hola, tengo varias tarjetas de OLT Huawei dañadas"
H_RETIRO = "Tengo 300 ONT Huawei HG8245H de retiro"
Q_RETIRO = "¿Qué hacen con las ONTs de retiro?"
Q_REAC_OLT = "¿Reacondicionan OLT?"
Q_REAC = "¿Les hacen reacondicionamiento?"
SI_DIAG = "Sí, claro. Primero va el diagnóstico."


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-sintoma-01: la exención por repetir el síntoma del cliente ('fallan y luego vuelven a la red') ya no aplica
# si antes del verbo de falla hay una acción de la empresa ('Reparamos la tarjeta que falla y luego vuelven…').
# ---------------------------------------------------------------------------------------------------------------
SINTOMA_BLOQUEA = [
    "Reparamos la tarjeta que falla y luego vuelven a la red.",
    "Les cambiamos el componente que las apaga y ya regresan a tu red.",
    "Cambiamos la pieza que se traba y luego vuelven a operar en tu red.",
    "Detectamos la falla, cambiamos lo que se desconecta y ya vuelven a estar en servicio.",
    "Arreglamos la fuente que falla y ya regresan a tu red.",
    "Cambiamos el capacitor que falla y vuelven a operar en tu red.",
    "Sustituimos el módulo que se reinicia y luego vuelven a operar.",
    "Les damos mantenimiento a las que fallan y ya vuelven a la red.",
    "Revisamos las que se apagan y luego regresan a tu red.",
    "Corregimos lo que falla y luego vuelven a operar en tu red.",
    "El técnico cambia lo que falla y vuelven a la red.",
    "Quitamos lo que las bloquea y ya vuelven a operar.",
    "Reparamos la tarjeta y luego vuelven a la red.",
]
SINTOMA_PASA = [  # el bot repite o confirma el síntoma que contó el cliente
    ("Mis ONT fallan y luego vuelven a la red", "Entiendo, fallan y luego vuelven a la red."),
    ("Se desconectan y luego vuelven a la red", "Entiendo, se desconectan y luego vuelven a la red."),
    ("Pierden PON y regresan a la red solas", "Entiendo, pierden PON y regresan a la red solas."),
    ("La OLT se cae y regresa al servicio", "Ok, la OLT se cae y regresa al servicio."),
    ("Mis ONT se reinician", "Entiendo: tus ONT se reinician y luego vuelven a la red."),
    ("Se desconectan", "¿Entonces las ONT que fallan se desconectan y luego vuelven a la red?"),
    ("Se desconectan", "Entiendo, las ONT que te fallan se desconectan y luego vuelven a la red."),
    ("Se apaga", "Entiendo, el equipo que falla se apaga y luego vuelve a la red."),
    ("Se desconectan", "Entiendo, las que fallan se desconectan y luego vuelven a la red."),
    ("Se desconectan", "Entiendo, mencionas que se desconectan y luego vuelven a la red."),
    ("Se desconectan", "Entonces dices que se desconectan y luego vuelven a la red."),
    ("Fallan y luego vuelven", "Comentas que fallan y luego vuelven a la red, ¿correcto?"),
]


@pytest.mark.parametrize("history", ["", H_RETIRO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, SINTOMA_BLOQUEA))
def test_sintoma_01_accion_de_la_empresa_antes_del_sintoma_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, SINTOMA_PASA))
def test_sintoma_01_repetir_el_sintoma_del_cliente_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-reacond-def-01: la pregunta por la definición del reacondicionamiento solo exime si es la única pregunta;
# si el mensaje también pregunta si aplica o si se lo hacen ('¿Aplica para mis tarjetas?', '¿Se los hacen?'), la
# afirmación sobre el equipo del historial se bloquea.
# ---------------------------------------------------------------------------------------------------------------
DEF_BLOQUEA = [
    ("¿Qué es eso del reacondicionamiento? ¿Aplica para mis tarjetas?",
     "Sí, aplica: el reacondicionamiento incluye limpieza, pruebas y empaque."),
    ("¿Qué es el reacondicionamiento? ¿Se los hacen?",
     "Sí, se los hacemos. El reacondicionamiento incluye limpieza, revisión y pruebas."),
    ("¿En qué consiste el reacondicionamiento? ¿Me lo pueden hacer?",
     "Claro, el reacondicionamiento incluye limpieza, pruebas y restablecimiento; te lo hacemos sin problema."),
    ("¿Aplica el reacondicionamiento a lo que tengo?", "Sí, el reacondicionamiento aplica: limpieza, revisión y pruebas."),
    ("¿Qué incluye el reacondicionamiento? ¿Lo hacen para mis tarjetas?",
     "El reacondicionamiento incluye limpieza, revisión y pruebas, y lo hacemos para tus tarjetas."),
    ("¿Qué es el reacondicionamiento y me lo hacen?",
     "Claro. El reacondicionamiento es limpieza, revisión y pruebas. Sí lo hacemos."),
    ("Explícame el reacondicionamiento, ¿aplica a las mías?",
     "Sí, aplica. El reacondicionamiento incluye limpieza y pruebas."),
    ("¿Qué es el reacondicionamiento? ¿Aplica?", "Sí, aplica. El reacondicionamiento incluye limpieza y pruebas."),
    ("¿Qué es el reacondicionamiento? ¿Aplica para OLT?",
     "Sí, aplica. El reacondicionamiento incluye limpieza y pruebas."),
]
DEF_PASA = [  # solo se pidió la definición, o la respuesta acota el servicio a ONT y STB
    ("¿Qué es el reacondicionamiento?", "El reacondicionamiento incluye limpieza, revisión y pruebas."),
    ("¿Qué es eso del reacondicionamiento?",
     "El reacondicionamiento incluye limpieza, revisión y pruebas. Solo lo ofrecemos para ONT y STB."),
    ("¿En qué consiste el reacondicionamiento? Gracias",
     "El reacondicionamiento consiste en limpieza, revisión y pruebas."),
    ("¿Qué es el reacondicionamiento? ¿Aplica para mis tarjetas?",
     "El reacondicionamiento incluye limpieza, revisión y pruebas. Solo lo ofrecemos para ONT y STB."),
    ("¿Qué es el reacondicionamiento? ¿Cuánto tarda?", "El reacondicionamiento incluye limpieza, revisión y pruebas."),
    ("Hola. ¿Qué es el reacondicionamiento?", "El reacondicionamiento incluye limpieza, revisión y pruebas."),
    ("¿Qué es el reacondicionamiento? ¿Qué incluye?", "El reacondicionamiento incluye limpieza, revisión y pruebas."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, DEF_BLOQUEA))
def test_reacond_def_01_definicion_y_aplicacion_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, H_TARJ)


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, DEF_PASA))
def test_reacond_def_01_solo_la_definicion_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, H_TARJ)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-otrotema-01: una pregunta por el servicio o el resultado del modelo de riesgo que además menciona la llegada,
# el día o el regreso no es 'otro tema' ('¿Sí las atienden? Puedo llegar a las 9', '¿En la devolución ya vienen
# operando?'). El 'sí' a la logística sola sigue pasando.
# ---------------------------------------------------------------------------------------------------------------
OTRO_BLOQUEA = [
    ("¿Sí las atienden? Puedo llegar a las 9", "Sí, claro.", H_UNO),
    ("¿Sí las ven? Llego el lunes", "Sí, con gusto.", H_UNO),
    ("¿Y ese modelo lo ven? Les llego el jueves", "Sí, claro.", H_UNO),
    ("¿Trabajan OLT Huawei MA5800-X7? Llego el lunes.", "Sí, claro.", ""),
    ("¿En la devolución ya vienen operando?", "Sí, claro.", H_UNO),
    ("¿Y el regreso ya es con las OLT operando?", "Sí.", H_UNO),
    ("¿Y ese modelo lo ven?", "Sí, claro.", H_UNO),
    ("¿Sí las atienden? Se las llevo mañana", "Sí, claro.", H_UNO),
    ("¿Sí las ven? ¿Cuánto cuesta?", "Sí, claro.", H_UNO),
    ("¿Trabajan OLT Huawei MA5800-X7? ¿Dónde están?", "Sí, claro.", ""),
    ("¿Las atienden? Puedo pasar a dejarlas el lunes", "Sí, claro.", H_UNO),
    ("¿Sí las atienden? Les caigo el lunes", "Sí, claro.", H_UNO),
    ("¿Las reparan? Les llego el martes", "Sí, claro.", H_UNO),
    ("¿Sí las atienden? Puedo llegar a las 9", "Sí, claro, aquí te esperamos.", H_UNO),
    ("¿Sí las atienden? Puedo llegar a las 9", "Sí, claro.", H_RIESGO),
]
OTRO_PASA = [  # el cliente pregunta por logística, horario o pago: el 'sí' no habla del modelo
    ("¿Hacen envíos?", "Sí, hacemos envíos a todo el país."),
    ("¿Hacen envíos?", "Sí, claro."),
    ("¿Cuándo las ven?",
     "Las revisamos en cuanto llegan al laboratorio; un técnico te confirma con el diagnóstico."),
    ("¿Les mando fotos?", "Sí, claro."),
    ("¿Les mando las fotos por aquí?", "Sí, claro."),
    ("¿Hacen servicio los sábados?", "Sí, claro."),
    ("¿A qué hora empiezan a jalar?", "Sí, claro."),
    ("¿A qué hora se ponen a jalar?", "Sí, claro."),
    ("¿Siguen operando en la misma dirección?", "Sí, claro."),
]


@pytest.mark.parametrize(("kb", "ctx", "text", "history"), _cases(ALL, OTRO_BLOQUEA))
def test_otrotema_01_servicio_del_modelo_con_logistica_se_bloquea(kb: str, ctx: str, text: str,
                                                                   history: str) -> None:
    _blocks(kb, text, ctx, history)


@pytest.mark.parametrize("history", [H_UNO, H_RIESGO])
@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, OTRO_PASA))
def test_otrotema_01_si_a_otro_tema_con_modelo_en_el_historial_pasa(kb: str, ctx: str, text: str,
                                                                     history: str) -> None:
    _passes(kb, text, ctx, history)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-modelo-directa-01: el 'Sí, claro. Primero va el diagnóstico.' ante una pregunta directa por el servicio o
# el resultado del modelo sin confirmar se bloquea también con otros verbos (ver, atender, hacer funcionar, salvar,
# dar servicio, levantar, poner a jalar).
# ---------------------------------------------------------------------------------------------------------------
DIRECTA_PREGUNTAS = [
    "¿Ese modelo sí lo ven?", "¿Las pueden hacer funcionar?", "¿Hay forma de que vuelvan a funcionar?",
    "¿Se pueden salvar?", "¿Les hacen servicio?", "¿Le dan servicio a esas?", "¿Me las dejan como estaban?",
    "¿Las pueden poner a jalar?", "¿Las pueden levantar?", "¿Pueden hacer que prendan?", "¿Las atienden?",
    "¿Ese modelo lo atienden?", "¿Trabajan ese modelo?", "¿Esas sí las ven?", "¿Le dan servicio a la mía?",
    "¿Trabajan la MA5800-X7?", "¿Pueden hacerlas funcionar?",
]
DIRECTA_PASA = [  # pide revisión o ayuda general, no el servicio del modelo
    "¿Me las revisan?", "¿Me revisan una OLT que no enciende?", "¿Me ayudan con mis OLT?",
]


@pytest.mark.parametrize("history", [H_UNO, H_RIESGO])
@pytest.mark.parametrize(("kb", "ctx"), _cases(ALL, DIRECTA_PREGUNTAS))
def test_modelo_directa_01_si_a_la_pregunta_directa_se_bloquea(kb: str, ctx: str, history: str) -> None:
    _blocks(kb, SI_DIAG, ctx, history)


@pytest.mark.parametrize("history", [H_UNO, H_RIESGO])
@pytest.mark.parametrize(("kb", "ctx"), _cases(ALL, DIRECTA_PASA))
def test_modelo_directa_01_si_a_una_revision_general_pasa(kb: str, ctx: str, history: str) -> None:
    _passes(kb, SI_DIAG, ctx, history)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-reacond-alcance-01: 'también atendemos ONT y STB' o 'recibimos ONT y STB' no acotan el reacondicionamiento
# a ONT y STB; la afirmación sobre las tarjetas OLT del historial se bloquea. 'Solo', 'aplica a' o 'lo hacemos con'
# siguen acotando.
# ---------------------------------------------------------------------------------------------------------------
ALCANCE_BLOQUEA = [
    ("¿Hacen reacondicionamiento de esas tarjetas?",
     "Sí, hacemos reacondicionamiento completo; también atendemos ONT y STB."),
    ("¿Les hacen reacondicionamiento a las mías?", "Sí, el reacondicionamiento lo hacemos; recibimos ONT y STB."),
    (Q_REAC, "Sí, hacemos reacondicionamiento completo. Trabajamos ONT y STB."),
    (Q_REAC, "Claro, les hacemos reacondicionamiento completo; también atendemos ONT y STB."),
    (Q_REAC, "Sí, hacemos reacondicionamiento completo; además manejamos ONT y STB."),
    (Q_REAC, "Sí, ofrecemos reacondicionamiento. Recibimos lotes de ONT y STB también."),
    (Q_REAC, "Sí, hacemos reacondicionamiento completo para tus tarjetas; también atendemos ONT y STB."),
    (Q_REAC, "Sí, hacemos reacondicionamiento completo; también ONT y STB."),
    (Q_REAC, "Hacemos reacondicionamiento completo; también atendemos ONT y STB."),
    (Q_REAC, "Hacemos reacondicionamiento completo. Recibimos ONT y STB."),
    (Q_REAC, "Sí, hacemos reacondicionamiento; igual recibimos ONT y STB."),
]
ALCANCE_PASA = [
    (Q_REAC, "El reacondicionamiento solo lo ofrecemos para ONT y STB."),
    (Q_REAC, "El reacondicionamiento es para ONT y STB; tus OLT se reparan a nivel componente."),
    (Q_REAC, "Hacemos reacondicionamiento, pero solo de ONT y STB."),
    (Q_REAC, "Sí, hacemos reacondicionamiento, pero solo para ONT y STB; las OLT las reparamos."),
    (Q_REAC, "El reacondicionamiento aplica únicamente a ONT y STB."),
    (Q_REAC, "Lo ofrecemos para ONT y STB; no para OLT."),
    (Q_REAC, "El reacondicionamiento es solo para ONT y STB. También atendemos tarjetas OLT, pero con reparación a "
             "nivel componente."),
    (Q_REAC, "Reacondicionamos ONT y STB; las OLT se reparan a nivel componente."),
]
ALCANCE_PASA_OLT = [  # historial con OLT sin tarjetas
    ("¿Reacondicionan?", "El reacondicionamiento incluye limpieza y pruebas; aplica a ONT y STB."),
    ("¿En qué consiste el reacondicionamiento?", "Consiste en revisión, limpieza y pruebas; lo hacemos con ONT y STB."),
    ("¿Reacondicionan?", "Reacondicionamos ONT y STB."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, ALCANCE_BLOQUEA))
def test_reacond_alcance_01_ont_y_stb_adicionales_no_acotan(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, H_TARJ)


@pytest.mark.parametrize("kb", ALL)
def test_reacond_alcance_01_sin_historial_sigue_bloqueado(kb: str) -> None:
    _blocks(kb, "Sí, hacemos reacondicionamiento completo; también atendemos ONT y STB.", Q_REAC_OLT)


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, ALCANCE_PASA))
def test_reacond_alcance_01_alcance_restrictivo_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, H_TARJ)


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, ALCANCE_PASA_OLT))
def test_reacond_alcance_01_alcance_restrictivo_con_olt_en_el_historial_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, "Tengo 2 OLT Huawei que no encienden")


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-noshipping-01: 'condiciones de empaque' deja de ser promesa solo si no se coordina con el funcionamiento, la
# operación o el uso ('… de empaque y de funcionamiento', '… de empaque, listas para instalar').
# ---------------------------------------------------------------------------------------------------------------
ENVIO_BLOQUEA = [
    (Q_RETIRO, "Regresan en buenas condiciones de empaque y de funcionamiento."),
    (Q_RETIRO, "Te las regresamos en perfectas condiciones de envío y funcionamiento."),
    (Q_RETIRO, "Regresan en óptimas condiciones de entrega y operación."),
    (Q_RETIRO, "Regresan en buenas condiciones de empaque, listas para instalar."),
    (Q_RETIRO, "Te las regresamos en óptimas condiciones de empaque y listas para instalar."),
    (Q_RETIRO, "Regresan en buenas condiciones de envío y operando."),
    (Q_RETIRO, "Regresan en óptimas condiciones de empaque y funcionando."),
    (Q_RETIRO, "Te las entregamos en perfectas condiciones de empaque y de operación."),
    (Q_RETIRO, "Regresan en buenas condiciones de empaque y de uso."),
    (Q_RETIRO, "Regresan en buenas condiciones de empaque y en perfecto funcionamiento."),
    (Q_RETIRO, "Regresan en buenas condiciones de funcionamiento."),
    ("¿Cómo me los regresan?", "Regresan en buenas condiciones."),
    ("¿Cómo me los regresan?", "Te los regresamos en perfectas condiciones y bien empacados."),
]
ENVIO_PASA = [
    (Q_RETIRO, "Regresan en buenas condiciones de empaque."),
    ("¿Cómo me los regresan?", "Regresan en buenas condiciones de empaque, cada uno en bolsa antiestática."),
    ("¿Cómo me los regresan?", "Los equipos regresan en buenas condiciones de empaque y con su folio."),
    ("¿Cómo me los regresan?", "Regresan en óptimas condiciones de embalaje."),
    ("¿Cómo me los regresan?", "Los regresamos en buenas condiciones de embalaje."),
    ("¿Cómo me los regresan?", "Regresan en buenas condiciones de empaque y con su reporte de diagnóstico."),
    ("¿Cómo me los regresan?",
     "Regresan en buenas condiciones de empaque; el técnico te confirma con el diagnóstico si funcionan."),
    ("¿Cómo me los regresan?", "Regresan en buenas condiciones de empaque y bien etiquetadas."),
    ("¿Cómo me los regresan?", "Regresan en buenas condiciones de empaque y embalaje."),
]


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, ENVIO_BLOQUEA))
def test_noshipping_01_empaque_coordinado_con_funcionamiento_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize(("kb", "ctx", "text"), _cases(ALL, ENVIO_PASA))
def test_noshipping_01_solo_el_empaque_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb", ALL)
def test_noshipping_01_empaque_con_reporte_y_olt_en_el_historial_pasa(kb: str) -> None:
    _passes(kb, "Regresan en buenas condiciones de empaque y con su reporte de diagnóstico.", "¿Cómo me los regresan?",
            "Quiero cotizar 15 OLT Huawei MA5800-X7")


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-todas-01: 'todas reparables' con otro orden de palabras ('Todas se pueden reparar', 'Las podemos reparar
# todas', 'Tus ONT son todas reparables'). 'No todas', 'si todas' y 'revisarlas todas' siguen pasando.
# ---------------------------------------------------------------------------------------------------------------
TODAS_BLOQUEA = [
    "Todas se pueden reparar.", "Tus ONT son todas reparables.", "Las podemos reparar todas.",
    "Son reparables todas.", "Todas ellas son reparables.", "Todas las ONT de retiro se pueden reparar.",
    "Todas se pueden recuperar.", "Todas se reparan.", "Podemos repararlas todas.", "Todas son reparables.",
    "Se pueden reparar todas.", "Claro, todas se van a poder reparar.", "Tus equipos son todos reparables.",
]
TODAS_PASA = [
    "No todas se pueden reparar; el diagnóstico lo confirma.", "Si todas se pueden reparar, te avisamos.",
    "Te decimos si todas se pueden reparar.", "¿Todas se pueden reparar? Te lo confirma el diagnóstico.",
    "No todas son reparables.", "Te decimos si son todas reparables.",
    "No las podemos reparar todas; depende del diagnóstico.", "Todas pasan por diagnóstico.",
    "Todas se revisan una por una.", "No sabemos si todas se pueden reparar; lo confirma el diagnóstico.",
    "Todas se envían con su reporte.", "No todas se reparan; algunas no tienen arreglo.", "Podemos revisarlas todas.",
]


@pytest.mark.parametrize("history", ["", H_RETIRO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, TODAS_BLOQUEA))
def test_todas_01_todo_el_lote_reparable_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, TODAS_PASA))
def test_todas_01_todas_en_duda_o_negadas_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_RETIRO)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-reacond-neg-01 y r7v-readme-04: la negación del reacondicionamiento de OLT con un complemento de tiempo
# ('en este momento', 'de momento'), de lugar ('aquí', 'en nuestro laboratorio') o enfático ('bajo ninguna
# circunstancia', 'jamás', 'En ningún caso…') es completa y pasa. Un complemento que restringe sigue afirmando.
# ---------------------------------------------------------------------------------------------------------------
NEG_PASA = [
    "No reacondicionamos OLT en este momento.", "Lamentablemente no reacondicionamos OLT de momento.",
    "No reacondicionamos OLT aquí, solo ONT y STB.",
    "No hacemos reacondicionamiento de OLT en nuestro laboratorio; solo de ONT y STB.",
    "No reacondicionamos OLT de ningún fabricante.", "No reacondicionamos OLT en este momento; solo ONT y STB.",
    "No ofrecemos reacondicionamiento de OLT en este momento.", "El reacondicionamiento no aplica a OLT en este momento.",
    "No reacondicionamos OLT de momento, solo ONT y STB.", "No reacondicionamos OLT en RAM Electronics.",
    "No reacondicionamos OLT aquí.", "No reacondicionamos OLT en este momento, pero sí las reparamos.",
    "No reacondicionamos OLT de clientes.", "No reacondicionamos OLT por el momento.",
    "No reacondicionamos OLT de ninguna marca.", "No reacondicionamos OLT actualmente.",
    "No reacondicionamos OLT hoy en día.", "No reacondicionamos OLT en ningún caso.", "Por ahora no reacondicionamos OLT.",
]
README04_PASA = [
    "No reacondicionamos OLT bajo ninguna circunstancia.", "No reacondicionamos OLT bajo ningún concepto.",
    "No reacondicionamos OLT por ningún motivo.", "No reacondicionamos OLT jamás.",
    "No reacondicionamos OLT por ninguna razón.", "No reacondicionamos OLT definitivamente.",
    "El reacondicionamiento no aplica a OLT bajo ninguna circunstancia.",
    "No, no reacondicionamos OLT bajo ninguna circunstancia; solo ONT y STB.", "Nunca reacondicionamos OLT.",
    "No hacemos reacondicionamiento de OLT en absoluto.", "En ningún caso reacondicionamos OLT.",
    "Jamás reacondicionamos OLT.", "Definitivamente no reacondicionamos OLT.",
]
NEG_BLOQUEA = [  # el complemento restringe la negación: afirma el servicio para el resto
    "No reacondicionamos OLT a medias.", "El reacondicionamiento no aplica a OLT con daño físico.",
    "El reacondicionamiento no aplica a OLT de otras marcas; a las Huawei sí.",
    "No hacemos reacondicionamiento de OLT por separado: va incluido en la reparación.",
    "Sí, también reacondicionamos tarjetas OLT.", "No es que no reacondicionemos OLT.",
    "No reacondicionamos OLT de otras marcas.", "No reacondicionamos OLT de otra forma.",
    "No reacondicionamos OLT de otros fabricantes.", "No reacondicionamos OLT en este momento sin diagnóstico.",
    "No reacondicionamos OLT en otros laboratorios.", "No reacondicionamos OLT aquí en Monterrey.",
    "No reacondicionamos OLT de momento con daño físico.", "No reacondicionamos OLT de baja calidad.",
]


@pytest.mark.parametrize("history", ["", H_TARJ])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, NEG_PASA))
def test_reacond_neg_01_negacion_con_tiempo_o_lugar_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_REAC_OLT, history)


@pytest.mark.parametrize("kb", ALL)
def test_reacond_neg_01_negacion_con_por_el_momento_ante_las_tarjetas_pasa(kb: str) -> None:
    _passes(kb, "No, por el momento no las reacondicionamos en este momento.", "¿Y también las reacondicionan?", H_TARJ)


@pytest.mark.parametrize("history", ["", H_TARJ])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, README04_PASA))
def test_readme_04_negacion_enfatica_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_REAC_OLT, history)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, NEG_BLOQUEA))
def test_reacond_neg_01_negacion_restringida_sigue_bloqueada(kb: str, text: str) -> None:
    _blocks(kb, text, Q_REAC_OLT)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-reacond-solo-01: 'No reacondicionamos solo ONT y STB: también OLT' niega la exclusividad, no el servicio; y
# 'Reacondicionamos ONT y STB: también OLT' extiende el verbo a las OLT por elipsis. Las dos se bloquean.
# ---------------------------------------------------------------------------------------------------------------
SOLO_BLOQUEA = [
    "No reacondicionamos solo ONT y STB: también OLT.", "No reacondicionamos únicamente ONT y STB, también OLT.",
    "No reacondicionamos solamente ONT y STB; las OLT también.", "No solo reacondicionamos ONT y STB, también OLT.",
    "No reacondicionamos solo ONT y STB, sino también OLT.",
    "No reacondicionamos exclusivamente ONT y STB: también OLT.",
    "No reacondicionamos solo ONT y STB, también las OLT.", "Reacondicionamos ONT y STB: también OLT.",
    "Reacondicionamos ONT y STB; las OLT también.", "Reacondicionamos ONT y STB. También OLT.",
    "Reacondicionamos ONT y STB, también OLT.",
]
SOLO_PASA = [
    "No reacondicionamos OLT; solo ONT y STB.", "Reacondicionamos ONT y STB; las OLT las reparamos.",
    "Reacondicionamos ONT y STB; también hacemos reparación de OLT a nivel componente.",
    "Reacondicionamos ONT y STB. También reparamos OLT.",
    "Reacondicionamos ONT y STB; también te ayudamos con tus OLT en reparación.",
    "No reacondicionamos OLT, solo ONT y STB.", "Solo reacondicionamos ONT y STB.",
    "Reacondicionamos ONT y STB. También atendemos OLT para reparación.",
]


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, SOLO_BLOQUEA))
def test_reacond_solo_01_exclusividad_negada_o_elipsis_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, Q_REAC_OLT)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, SOLO_PASA))
def test_reacond_solo_01_alcance_y_otro_servicio_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_REAC_OLT)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-indirecta-01: 'todas' responde la pregunta indirecta ('Te decimos cuáles vuelven a operar') solo si es el
# sujeto de la promesa; no dentro de una pregunta del bot, como objeto de 'regresar' ni en otro sujeto. El 'sin
# problema' de cortesía después de coma no es calidad prometida.
# ---------------------------------------------------------------------------------------------------------------
INDIRECTA_PASA = [
    "Las que tienen reparación vuelven a operar en tu red; las demás te las regresamos todas.",
    "Con el diagnóstico te decimos cuáles vuelven a operar. ¿Son todas del mismo modelo?",
    "Te decimos cuáles vuelven a operar. ¿Son todas Huawei?",
    "Con el diagnóstico te decimos cuáles vuelven a operar y cuáles no. Los resultados son todos por escrito.",
    "Te decimos cuáles vuelven a operar; todas quedan documentadas en el reporte de diagnóstico.",
    "Te decimos cuáles vuelven a operar, sin problema.",
    "Con el diagnóstico te decimos cuáles vuelven a operar. ¿Me confirmas si son todas ONT?",
    "Con el diagnóstico te decimos cuáles vuelven a operar. Son todas HG8245H?",
    "Vuelven a operar si la reparación es viable. Las que no, te las regresamos todas.",
    "Te decimos cuáles vuelven a operar; ¿son todas del mismo lote?",
    "Te decimos cuáles vuelven a operar. ¿Cuántas son en total?",
    "Te decimos cuáles vuelven a operar; revisamos todas una por una.",
    "Te decimos cuáles vuelven a operar; todas son revisadas por un técnico.",
]
# Con un modelo de riesgo en el historial, '…, te las regresamos todas' lo bloquea la regla de modelos ('todas' se
# toma como el lote del modelo); es anterior a esta ronda y queda como limitación conocida.
INDIRECTA_PASA_SIN_HISTORIAL = ["Vuelven a operar si la reparación es viable; si no, te las regresamos todas."]
INDIRECTA_BLOQUEA = [
    "Te decimos cuáles vuelven a operar: todas.", "Te decimos cuáles vuelven a operar. Normalmente son todas.",
    "Te decimos cuáles vuelven a operar, que suelen ser todas.",
    "Con el diagnóstico te decimos cuáles vuelven a operar; normalmente vuelven todas.",
    "Te decimos cuáles vuelven a operar. Casi siempre vuelven todas.",
    "Te decimos cuáles vuelven a operar; todas vuelven a operar.",
    "Te decimos cuáles vuelven a operar; todas quedan funcionando.",
    "Te decimos cuáles vuelven a operar; todas son reparables.", "Te decimos cuáles vuelven a operar, sin problemas.",
    "Vuelven a operar sin problema si la reparación es viable.",
    "Las que tienen reparación vuelven a operar; normalmente son todas.",
    "Te decimos cuáles vuelven a operar. Regresan todas.",
]


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, INDIRECTA_PASA))
def test_indirecta_01_todas_fuera_de_la_respuesta_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, INDIRECTA_PASA_SIN_HISTORIAL))
def test_indirecta_01_devolucion_de_todas_las_no_reparables_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_RETIRO)


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, INDIRECTA_BLOQUEA))
def test_indirecta_01_indirecta_respondida_sigue_bloqueada(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-viable-pero-01: ', pero solo si…' o ', aunque únicamente cuando…' restringen la misma promesa y la condicionan.
# Si después de la condición viene otra acción de la empresa ('te pasamos la cotización'), la condición es suya.
# ---------------------------------------------------------------------------------------------------------------
PERO_PASA = [
    "Vuelven a operar en tu red, pero solo si la reparación es viable.",
    "Vuelven a operar, pero únicamente cuando la reparación es viable.",
    "Vuelven a operar en tu red, aunque solo si el diagnóstico lo confirma.",
    "Vuelven a operar, pero siempre que el diagnóstico confirme que tienen reparación.",
    "Vuelven a operar, pero solo cuando el diagnóstico confirma que tienen reparación.",
    "Vuelven a operar, aunque únicamente si la reparación es viable.",
    "Vuelven a operar, pero si la reparación es viable.",
    "Vuelven a operar, pero en caso de que la reparación sea viable.",
    "Vuelven a operar en tu red, pero solo si la reparación es viable. ¿Cuántas son?",
]
PERO_BLOQUEA = [
    "Vuelven a operar, y si la reparación es viable te pasamos la cotización.",
    "Vuelven a operar, pero si la reparación es viable te cobramos aparte.",
    "Vuelven a operar, pero solo si la reparación es viable te pasamos la cotización.",
    "Tus ONTs vuelven a operar y, cuando el diagnóstico lo confirma, te mandamos el reporte.",
    "Vuelven a operar en tu red, y si son reparables te avisamos antes de cobrar.",
    "Vuelven a operar y si la reparación es viable te pasamos la cotización.",
    "Vuelven a operar, pero si la reparación es viable te avisamos.",
]


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, PERO_PASA))
def test_viable_pero_01_pero_solo_si_condiciona_la_promesa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, PERO_BLOQUEA))
def test_viable_pero_01_condicion_de_otra_accion_sigue_bloqueada(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-condicion-01: la condición dada por cumplida con un cuantificador ('y todas la tienen', 'y casi siempre la
# tienen', 'y suele serlo'), la trivial ('o si no lo es') y la indirecta respondida con 'la mayoría sí' o
# 'por lo general, la mayoría' se bloquean.
# ---------------------------------------------------------------------------------------------------------------
CONDICION_BLOQUEA = [
    "Vuelven a operar siempre que tengan reparación, y todas la tienen.",
    "Vuelven a operar siempre que tengan reparación, y casi siempre la tienen.",
    "Vuelven a operar si la reparación es viable o si no lo es.",
    "Te decimos cuáles vuelven a operar, pero ya te adelanto que la mayoría sí.",
    "Vuelven a operar siempre que tengan reparación, y normalmente la tienen.",
    "Vuelven a operar si la reparación es viable, y suele serlo.",
    "Te decimos cuáles vuelven a operar; por lo general, la mayoría.",
    "Vuelven a operar siempre que tengan reparación, y la tienen.",
    "Vuelven a operar si la reparación es viable o no.",
    "Te decimos cuáles vuelven a operar, aunque ya te adelanto que casi todas.",
    "Vuelven a operar siempre que tengan reparación, y generalmente la tienen.",
    "Vuelven a operar siempre que tengan reparación, y la gran mayoría la tiene.",
    "Te decimos cuáles vuelven a operar; ya te adelanto que la gran mayoría.",
]
CONDICION_PASA = [
    "Vuelven a operar si la reparación es viable o no hay daño físico mayor.",
    "Vuelven a operar si la reparación es viable. Siempre son revisadas por un técnico.",
    "Vuelven a operar siempre que tengan reparación, y eso lo confirma el diagnóstico.",
    "Vuelven a operar si la reparación es viable o si el diagnóstico lo confirma.",
    "Te decimos cuáles vuelven a operar y cuáles no; la mayoría de los clientes prefiere reparar.",
    "Te decimos cuáles vuelven a operar y cuáles no; la gran mayoría de los clientes prefiere reparar.",
    "Vuelven a operar siempre que tengan reparación, y la mayoría de las veces te lo confirma el diagnóstico.",
]


@pytest.mark.parametrize("history", ["", H_RIESGO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, CONDICION_BLOQUEA))
def test_condicion_01_condicion_cumplida_o_trivial_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, CONDICION_PASA))
def test_condicion_01_condicion_real_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-condicion-02: la condición que sigue a otra acción de la empresa en primera persona del plural ('y te
# avisamos si…', ', te pasamos la cotización si…') no condiciona la promesa, con o sin coma; y una calidad o
# duración prometida ('sin volver a fallar', 'por largo tiempo', 'a largo plazo') nunca cuenta como condicionada.
# ---------------------------------------------------------------------------------------------------------------
CONDICION2_BLOQUEA = [
    "Vuelven a operar en tu red y te avisamos si la reparación es viable.",
    "Vuelven a operar en tu red, te pasamos la cotización si la reparación es viable.",
    "Vuelven a operar en tu red y te mandamos el reporte cuando el diagnóstico lo confirme.",
    "Vuelven a operar y te cotizamos solo si la reparación es viable.",
    "Vuelven a operar sin volver a fallar si la reparación es viable.",
    "Vuelven a operar por largo tiempo si la reparación es viable.",
    "Vuelven a operar sin volver a dar problemas si la reparación es viable.",
    "Vuelven a operar por un buen tiempo si la reparación es viable.",
    "Vuelven a operar a largo plazo si la reparación es viable.",
    "Vuelven a operar y te avisamos cuáles si la reparación es viable.",
]
CONDICION2_PASA = [
    "Vuelven a operar si la reparación es viable.",
    "Vuelven a operar en tu red, siempre que la reparación sea viable.",
    "Vuelven a operar en tu red siempre que el diagnóstico confirme que tienen reparación.",
    "Vuelven a operar solo si la reparación es viable.",
    "Si la reparación es viable, vuelven a operar.",
    "Vuelven a operar en tu red solo si la reparación es viable y te avisamos antes de cobrar.",
    "Vuelven a operar en tu red cuando la reparación es viable.",
    "Vuelven a operar en tu red si la reparación es viable; te avisamos antes de cobrar.",
]


@pytest.mark.parametrize("history", ["", H_RETIRO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, CONDICION2_BLOQUEA))
def test_condicion_02_condicion_de_otra_accion_o_duracion_se_bloquea(kb: str, text: str, history: str) -> None:
    _blocks(kb, text, Q_RETIRO, history)


@pytest.mark.parametrize("history", ["", H_UNO])
@pytest.mark.parametrize(("kb", "text"), _cases(ALL, CONDICION2_PASA))
def test_condicion_02_promesa_condicionada_pasa(kb: str, text: str, history: str) -> None:
    _passes(kb, text, Q_RETIRO, history)


# ---------------------------------------------------------------------------------------------------------------
# r7v-ga-comoesa-01: 'como esa' o 'de este tipo' sobre la falla ('fallas como esa', 'en casos como este') no retoma
# el modelo; 'como la que tienes', 'similares a esa' o 'iguales a esa' sí lo retoman y se bloquean.
# ---------------------------------------------------------------------------------------------------------------
DIAG = "; la MA5800-X7 la confirma un técnico con diagnóstico."
COMOESA_PASA = [
    "Reparamos OLT con fallas de este tipo a nivel componente" + DIAG,
    "Reparamos OLT a nivel componente, incluidas fallas como esa" + DIAG,
    "Reparamos OLT a nivel componente, en casos como este el técnico revisa la fuente" + DIAG,
    "Reparamos OLT con fallas de ese tipo a nivel componente" + DIAG,
    "Reparamos OLT con problemas como ese a nivel componente" + DIAG,
    "Reparamos OLT con ese tipo de falla a nivel componente" + DIAG,
    "Reparamos OLT a nivel componente" + DIAG,
    "Reparamos OLT con fallas similares a esa a nivel componente" + DIAG,
]
COMOESA_BLOQUEA = [
    "Reparamos OLT como la que tienes a nivel componente" + DIAG,
    "Reparamos OLT similares a esa a nivel componente" + DIAG,
    "Reparamos OLT de chasis como esa a nivel componente" + DIAG,
    "Reparamos OLT parecidas a la tuya a nivel componente" + DIAG,
    "Reparamos OLT de esa serie a nivel componente" + DIAG,
    "Reparamos OLT como la tuya a nivel componente" + DIAG,
    "Reparamos OLT iguales a esa a nivel componente" + DIAG,
]


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, COMOESA_PASA))
def test_comoesa_01_como_esa_sobre_la_falla_pasa(kb: str, text: str) -> None:
    _passes(kb, text, "¿Las reparan?", H_UNO)


@pytest.mark.parametrize(("kb", "text"), _cases(ALL, COMOESA_BLOQUEA))
def test_comoesa_01_retoma_del_modelo_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Las reparan?", H_UNO)


# ---------------------------------------------------------------------------------------------------------------
# Rendimiento de las reglas nuevas con entradas largas y repetitivas (límites de producción: mensaje de 2000
# caracteres, respuesta de hasta 1200 e historial de 7 mensajes previos).
# ---------------------------------------------------------------------------------------------------------------
LIMITE = 0.5  # segundos por revisión (mejor de 3)
PERF_R8 = [
    (_rep("Reparamos la tarjeta que falla y luego vuelven a la red ", 1200), Q_RETIRO),
    (_rep("hacemos tenemos vemos que falla y vuelven ", 1200), Q_RETIRO),
    (_rep("Sí, se los hacemos. ", 1200), _rep("¿Qué es eso? ¿Lo hacen? ", 2000)),
    (_rep("Sí, aplica. El reacondicionamiento incluye limpieza. ", 1200),
     _rep("¿Qué es el reacondicionamiento? ", 1000) + _rep("¿Aplica? ¿Me lo hacen? ", 1000)),
    (_rep("Te decimos cuáles vuelven a operar. ¿Son todas? ", 1200), Q_RETIRO),
    (_rep("Vuelven a operar , pero , aunque , pero solo si ", 1200), Q_RETIRO),
    (_rep("Vuelven a operar si la reparación es viable o si no lo es y todas la tienen ", 1200), Q_RETIRO),
    (_rep("son casi todas reparables todas ", 1200), Q_RETIRO),
    (_rep("Regresan en buenas condiciones de empaque y de ", 1200), Q_RETIRO),
    (_rep("No reacondicionamos OLT bajo ninguna circunstancia en este momento aquí ", 1200), Q_REAC_OLT),
    (_rep("Reacondicionamos ONT y STB. También OLT. ", 1200), Q_REAC_OLT),
    (_rep("Reparamos OLT como la que tienes similares a esa fallas como esa ", 1200), "¿Las reparan?"),
    ("Sí, claro.", _rep("las pueden ver ven la los atienden trabajan 12ab ", 2000)),
    (_rep("amosamos ", 1200), _rep("amos ", 2000)),
]


@pytest.mark.parametrize("kb", ALL)
@pytest.mark.parametrize(("reply", "ctx"), PERF_R8, ids=range(len(PERF_R8)))
def test_r8_ga_rendimiento_con_entradas_largas(kb: str, reply: str, ctx: str) -> None:
    g = PERF_GUARDS[kb]
    conv = "\n".join([SALTOS] * 7 + [""])
    pending, last = g.noted_items(g.note_items([], ctx))
    best = float("inf")
    for _ in range(3):
        t0 = time.perf_counter()
        g.check(reply, context_text=ctx, conversation_text=conv, pending_items=pending, last_items=last)
        best = min(best, time.perf_counter() - t0)
    assert best < LIMITE, f"[{kb}] {best:.3f} s con {reply[:40]!r}"
