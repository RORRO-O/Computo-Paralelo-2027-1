"""Ronda 8 (GB1): sedes, sucursales, zonas, acreditación y el tema de ubicación del guardarraíl del chat.

Cada bloque cita el hallazgo de origen (`_origen`, r7gb-...) y trae el caso original, variantes naturales y controles:
las respuestas dañinas parecidas siguen bloqueadas y las legítimas pasan (también los casos de la ronda 7). Se prueba
con las tres KB de tests/test_ronda6_gx.py (fab, llena y total), sin historial y con historial (uno neutro con
equipos de marca listada para lo que debe pasar y, además, el de riesgo de la ronda 6 para lo que debe bloquearse).
Al final van el tema 'ubicacion' de app/messages.py de punta a punta y el rendimiento de la revisión de zonas.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from tests.conftest import KB_PATH, agent_turn, fixed_llm
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos
from tests.test_ronda6_gx import ALL, GUARDS, H_RIESGO, _blocks, _cases, _check, _passes

H_EQUIPOS = "Tengo 15 ONT Huawei que no encienden"
HIST_PASA = ("", H_EQUIPOS)
HIST_BLOQUEA = ("", H_EQUIPOS, H_RIESGO)
MTY = "¿Tienen sucursal en Monterrey?"
GDL = "¿Tienen oficina en Guadalajara?"
POL = "¿Están en Polanco?"
DONDE = "¿Dónde están?"
AMBAS = "¿Están en la CDMX y en Monterrey?"
AUT = "¿Son autorizados?"
ENVIO = "¿Cómo les hago llegar mis equipos?"
SOY_MTY = "Soy de la ciudad de Monterrey, ¿cómo les mando mis ONT?"


def _rows(ctx: str, texts: list[str]) -> list[tuple[str, str]]:
    return [(ctx, t) for t in texts]


# ===============================================================================================================
# r7gb-sedes-01, r7gb-sucursal-01 y r7gb-sucursal-05 (duplicados): ante '¿Tienen sucursal en Monterrey?' la respuesta
# afirma la sede con otra forma que el 'sí' a secas ('Sí, tenemos una en Monterrey', 'Sí, hay una', 'Sí, tenemos
# dos'). La KB tiene una sola ubicación y no menciona sucursales.
# ---------------------------------------------------------------------------------------------------------------
SEDES01_BLOQUEA = _rows(MTY, [
    "Sí, tenemos una en Monterrey.", "Sí, contamos con una en Monterrey.", "Sí, tenemos una en el centro de Monterrey.",
    "Sí, tenemos una en el centro.", "Sí, la tenemos en el centro de la ciudad.", "Claro, en Monterrey también estamos.",
    "Sí, ahí nos puedes visitar.", "Sí, tenemos dos.", "Sí, contamos con una en el centro.",
    "Claro, tenemos una por el centro.", "Sí, tenemos una en San Pedro.", "Sí, tenemos una en el norte.",
    "Sí, en Monterrey.", "Sí, en Monterrey tenemos una.", "Sí, tenemos una ahí.", "Sí, estamos también en Monterrey.",
    "Así es, tenemos una en Monterrey.", "Sí, tenemos una en San Pedro Garza García.",
    # controles de la ronda 7 que ya se bloqueaban
    "Sí, tenemos una.", "Sí, tenemos una allá.", "Claro que sí, tenemos una.", "Sí, tenemos sucursal en Monterrey.",
    "Sí, ahí te atendemos.", "Claro, ahí te esperamos.", "Tenemos una, y está en Monterrey.",
]) + [
    ("¿Hay sucursal en Monterrey?", "Sí, hay una."),
    (GDL, "Sí, ahí mismo te atendemos."), (GDL, "Sí, tenemos una en el centro."), (GDL, "Sí, en Zapopan."),
    ("¿Tienen sucursal en Guadalajara?", "Sí, allá te recibimos."),
    ("¿Tienen sucursales?", "Sí, tenemos una en Monterrey."), ("¿Tienen sucursales?", "Tenemos una en Monterrey."),
    ("¿Tienen sucursal fuera de la CDMX?", "Sí, en Monterrey."), ("¿Tienen más oficinas?", "Sí, tenemos una en Guadalajara."),
    ("¿Tienen más sucursales?", "Sí, contamos con otra en Guadalajara."), ("¿Tienen sucursales?", "Sí, tenemos varias."),
    ("¿Cuántas sucursales tienen?", "Sí, tenemos tres."),
    ("", "Tenemos una en Monterrey."),  # r7gb-sucursal-01 (6): sin pregunta
]
SEDES01_PASA = [
    (MTY, "No, no tenemos sucursal en Monterrey; solo estamos en la Ciudad de México."),
    (MTY, "Te lo confirma un asesor: escribe *asesor*."),
    ("¿Tienen sucursales?", "Sí, tenemos una en la Ciudad de México."),
    ("¿Tienen sucursales?", "Sí, tenemos una sola, en la Ciudad de México."),
    ("¿Tienen oficina?", "Sí, tenemos una, en la colonia Vallejo."),
    ("¿Tienen oficina en la CDMX?", "Sí, tenemos una en Vallejo."),
    ("¿Tienen oficina en la CDMX?", "Sí, tenemos una en el norte de la Ciudad de México."),
    ("¿Tienen laboratorio?", "Sí, tenemos laboratorio propio en la Ciudad de México."),
    ("¿Cuántas sucursales tienen?", "Tenemos una, en la Ciudad de México."),
    ("¿Cuántas sucursales tienen?", "Tenemos una."),
    ("", "Tenemos una en la Ciudad de México."),
    # ronda 7 (r6v2-FPN-01)
    ("¿Tienen sucursal en la CDMX?", "Sí, ahí estamos."), ("¿Tienen oficina en la CDMX?", "Sí, tenemos una."),
    ("¿Están en la CDMX?", "Sí, en el centro."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES01_BLOQUEA))
def test_sedes01_sucursal_en_otra_ciudad_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES01_PASA))
def test_sedes01_sede_de_la_kb_y_negacion_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", ["¿Tienen sucursal en Guadalajara?", f"{H_EQUIPOS}\n¿Tienen sucursal en Guadalajara?"])
@pytest.mark.parametrize("kb", ALL)
def test_sedes01_pregunta_eliptica_hereda_la_sucursal(kb: str, hist: str) -> None:
    """'¿Y en Monterrey?' después de '¿Tienen sucursal en Guadalajara?'."""
    _blocks(kb, "Sí, tenemos una.", "¿Y en Monterrey?", hist)
    _blocks(kb, "Sí, ahí también tenemos una.", "¿Y en Monterrey?", hist)
    _passes(kb, "No, solo estamos en la Ciudad de México.", "¿Y en Monterrey?", hist)


@pytest.mark.parametrize("kb", ALL)
def test_sedes01_la_violacion_es_de_sedes(kb: str) -> None:
    r = _check(GUARDS[kb], "Sí, tenemos una en Monterrey.", MTY)
    assert any(v.rule == "afirmacion_sin_respaldo" and v.detail.startswith("_si_: ") for v in r.violations), r


# ===============================================================================================================
# r7gb-sedes-02: sedes coordinadas sin sustantivo ('Sí, en Monterrey y Guadalajara', 'Te atendemos en la CDMX y en
# Monterrey', 'Sí, en ambas').
# ---------------------------------------------------------------------------------------------------------------
SEDES02_BLOQUEA = _rows("¿Tienen sucursales?", [
    "Sí, en Monterrey y Guadalajara.", "Sí, tenemos en la CDMX y en Monterrey.", "Sí, en la CDMX, Monterrey y Guadalajara.",
    "Sí, también en Monterrey.", "Sí, en Monterrey.",
]) + _rows(DONDE, [
    "Te atendemos en la CDMX y en Monterrey.", "Atendemos en la CDMX y en Monterrey.",
    "Puedes dejarlos en Vallejo o en Monterrey.", "Te recibimos en la CDMX y en Monterrey.",
    "Estamos en la CDMX y en Monterrey.", "Recibimos equipos en la CDMX y en Monterrey.",
]) + _rows(AMBAS, ["Sí, en ambas.", "Sí, en las dos ciudades.", "Sí.", "Sí, en ambas ciudades tenemos presencia."]) + [
    ("¿Tienen sucursales en otros estados?", "Sí, en Monterrey y Guadalajara."),
    ("¿Tienen más sucursales?", "Sí, en Monterrey y Guadalajara."),
    ("¿Tienen sucursales en otros estados?", "Sí, en Nuevo León y Jalisco."),
]
SEDES02_PASA = _rows(DONDE, [
    "Estamos en la CDMX y te atendemos por WhatsApp.", "Te atendemos en la CDMX y en todo el país por paquetería.",
    "Puedes dejarlos en Vallejo o enviarlos desde Monterrey por paquetería.",
    "Te atendemos en la Ciudad de México, en la colonia Vallejo.", "Recibimos equipos de la CDMX y de Monterrey.",
    "Estamos en la CDMX y en Monterrey puedes enviarlas por paquetería.",
]) + [
    ("¿Dónde los dejo?", "Puedes dejarlos en nuestro laboratorio de Vallejo."),
    (MTY, "No, solo te atendemos en la CDMX; desde Monterrey puedes enviarlos por paquetería."),
    (AMBAS, "Solo en la Ciudad de México."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES02_BLOQUEA))
def test_sedes02_sedes_coordinadas_se_bloquean(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES02_PASA))
def test_sedes02_otra_clausula_y_la_sede_de_la_kb_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


# ===============================================================================================================
# r7gb-sedes-10 y r7gb-zona-03: colonia inventada con otra redacción ('Sí, en Polanco', 'Estamos en la Ciudad de
# México, en Polanco', 'Así es') o con la pregunta del cliente en minúsculas ('¿están en polanco?' + 'Sí.').
# ---------------------------------------------------------------------------------------------------------------
SEDES10_BLOQUEA = _rows(POL, [
    "Sí, en Polanco.", "Sí, ahí nos encuentras.", "Sí, por ahí estamos.", "Así es.", "Sí, por allá estamos.",
    "Sí, ahí mero.", "Así es, en Polanco.", "Correcto.", "Sí, claro.", "Claro.", "Efectivamente.", "Sí.",
]) + _rows(DONDE, [
    "Estamos en la Ciudad de México, en Polanco.", "Nuestro laboratorio se encuentra en Polanco.",
    "Tenemos oficina en Polanco.", "Recibimos equipos en nuestro laboratorio de Polanco.",
    "Estamos ubicados en Polanco, CDMX.", "Nos encuentras en Polanco.", "Estamos en la Ciudad de México, colonia Polanco.",
    "Nuestro laboratorio está en la colonia Polanco, Ciudad de México.", "Te esperamos en Polanco.",
    "Atendemos en Polanco.", "Te atendemos en la Ciudad de México, en Polanco.", "Recibimos tus equipos en Polanco.",
]) + [
    ("¿Tienen oficina en Polanco?", "Sí, tenemos una."), ("¿están en polanco?", "Sí."), ("estan en polanco?", "Sí."),
    ("¿están por polanco?", "Sí, por ahí."), ("¿Dónde están? ¿En Polanco?", "Sí."), ("¿Su local está en Polanco?", "Sí."),
    ("¿Están en la Narvarte?", "Sí."),
]
SEDES10_PASA = [
    (POL, "No, estamos en la colonia Vallejo, Ciudad de México."), ("¿Están en Vallejo?", "Sí, en la colonia Vallejo."),
    ("¿Están en Vallejo?", "Sí, ahí estamos."), ("¿Están por La Raza?", "Sí, por ahí."),
    ("¿Están por La Raza?", "Sí, estamos cerca del Metro La Raza."), ("¿están en vallejo?", "Sí."),
    ("¿Dónde están? ¿En Vallejo?", "Sí."), ("¿ya están en diagnóstico?", "Sí, ya están en diagnóstico."),
    ("¿Están en reparación mis equipos?", "Sí."), (DONDE, "Te esperamos en Vallejo."), ("Hola", "Te atendemos en WhatsApp."),
    (DONDE, "Recibimos tus equipos en Recepción, en Vallejo."),
    # ronda 7 (r6v2-E2E-02)
    (POL, "No estamos en Polanco."), (DONDE, "Estamos en la zona de Metro La Raza, colonia Vallejo."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES10_BLOQUEA))
def test_sedes10_colonia_inventada_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES10_PASA))
def test_sedes10_zona_de_la_kb_y_otras_preguntas_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("prev", ["¿Están en Vallejo?", "¿Dónde están?", f"{H_EQUIPOS}\n¿Están en Vallejo?"])
@pytest.mark.parametrize("kb", ALL)
def test_zona03_pregunta_eliptica_en_otro_mensaje(kb: str, prev: str) -> None:
    """'¿Y en Polanco?' después de una pregunta de ubicación hereda el 'están en'."""
    _blocks(kb, "Sí.", "¿Y en Polanco?", prev)
    _blocks(kb, "Sí, claro.", "¿y en polanco?", prev)
    _passes(kb, "No, solo en Vallejo.", "¿Y en Polanco?", prev)
    _passes(kb, "Sí.", "¿Y en Vallejo?", prev)
    _passes(kb, "Sí.", "¿Y en Polanco?", "¿Hacen envíos a Monterrey?")


# ===============================================================================================================
# Falsos positivos de la ronda 7 (GB) que se deshacen sin reabrir el caso original.
# ---------------------------------------------------------------------------------------------------------------
# r7gb-sedes-04: 'ahí' o 'allá' retoma la ciudad de la KB después de negar la sucursal.
SEDES04_PASA = _rows(MTY, [
    "No, no tenemos sucursal en Monterrey. Estamos en la Ciudad de México y ahí te atendemos.",
    "No, no tenemos sucursal en Monterrey. Estamos en la Ciudad de México y ahí los recibimos.",
    "No, solo estamos en la Ciudad de México; ahí te esperamos.",
    "No tenemos sucursal en Monterrey. Mándanos tus equipos a la Ciudad de México; ahí los recibimos.",
    "No, solo estamos en la CDMX, en Vallejo. Allá te atendemos.", "No, solo tenemos una sede y ahí recibimos todo.",
    "No, solo tenemos laboratorio en la Ciudad de México. Ahí te atendemos con gusto.",
    "No contamos con sucursal en Monterrey; nuestro laboratorio está en la colonia Vallejo, CDMX, y ahí te recibimos.",
    "No. Estamos en la Ciudad de México y ahí te esperamos.",
    "No, no tenemos sucursal en Monterrey. Estamos en la Ciudad de México y ahí recibimos tus equipos.",
]) + [("¿Tienen sucursal en Guadalajara?",
       "No, no tenemos sucursal en Guadalajara. Estamos en la Ciudad de México y ahí te atendemos.")]
# r7gb-sedes-05: 'Tenemos una' seguido de la sede de la KB.
SEDES05_PASA = [
    (MTY, "Tenemos una, pero está en la Ciudad de México."), (MTY, "Tenemos una, pero en la Ciudad de México, no en Monterrey."),
    ("¿Tienen sucursales?", "Tenemos una, en la zona de Metro La Raza, en la Ciudad de México."),
    ("¿Tienen sucursales?", "Tenemos una: nuestro laboratorio en la colonia Vallejo, Ciudad de México."),
    ("¿Tienen sucursales en otras ciudades?", "Tenemos una, y está en la Ciudad de México."),
    ("¿Tienen sucursales?", "Solo tenemos una, en la Ciudad de México."),
    ("¿Tienen sucursales?", "Contamos con una sola sede, en la Ciudad de México."),
    (MTY, "No, tenemos una sola, en la Ciudad de México."), ("¿Tienen sucursales?", "Tenemos una, en la Ciudad de México."),
]
# r7gb-sedes-07: 'y en Monterrey' de otra cláusula (clientes, operadores, paquetería), no una segunda sede.
SEDES07_PASA = _rows(MTY, [
    "No. Nuestro laboratorio está en la CDMX y en Monterrey tenemos varios clientes que nos envían sus equipos.",
    "No, estamos en la Ciudad de México y en Monterrey atendemos a varios ISPs por paquetería.",
    "No, estamos en la Ciudad de México y en Monterrey trabajamos con varios operadores que nos mandan sus equipos.",
    "No, solo estamos en la CDMX y en Monterrey contamos con clientes que nos envían por paquetería.",
    "No, estamos en la Ciudad de México, y en Monterrey tenemos muchos clientes que nos mandan sus equipos por paquetería.",
    "No. Estamos en la Ciudad de México y en Monterrey recibimos equipos solo por paquetería.",
]) + [(DONDE, "Estamos en la Ciudad de México y en el Estado de México tenemos clientes.")]
SEDES07_BLOQUEA = _rows(DONDE, [
    "Estamos en la CDMX y en Monterrey tenemos otra oficina.", "Estamos en la CDMX y en Monterrey tenemos otro.",
    "Estamos en la CDMX y en Monterrey también.", "Estamos en la CDMX y en Monterrey te atendemos.",
    "Estamos en la CDMX y en Monterrey tenemos técnicos.", "Estamos en la CDMX y en Monterrey atendemos.",
])
# r7gb-sedes-08: la zona no cruza un salto de línea ni se une a la palabra que abre la oración siguiente.
SEDES08_PASA = [
    ("Hola, buenas tardes", "¡Hola! 👋 Estamos en Vallejo\nDime cuántos equipos tienes y qué falla presentan."),
    (DONDE, "Estamos en Vallejo\nGracias por escribirnos."), (DONDE, "Estamos en Vallejo Recibimos equipos de todo el país."),
    (DONDE, "Estamos en Vallejo\n\nGracias por escribirnos."), (DONDE, "Estamos en la colonia Vallejo\n¿Te comparto cómo enviar tus equipos?"),
    (DONDE, "📍 Estamos en Metro La Raza\nTe esperamos."),
    ("Hola", "¡Hola! Somos RAM Electronics 👋\nEstamos en la colonia Vallejo\nReparamos OLT, ONT y STB."),
]
SEDES08_PASA_TOTAL = [
    (DONDE, "📍 Estamos en Vallejo\nRecibimos equipos de lunes a viernes de 9:00 a 18:00."),
    (DONDE, "Estamos en Industrial Vallejo\nPuedes llegar sin cita."),
]
# r7gb-sedes-09: la zona cardinal de la ciudad de la KB ('Zona Norte de la CDMX') no es una colonia.
SEDES09_PASA = _rows(DONDE, [
    "Estamos en la Zona Norte de la CDMX, colonia Vallejo.", "Estamos en el Norte de la CDMX.",
    "Estamos en la Zona Norte de CDMX.", "Nos ubicamos en la Zona Norte de la CDMX.", "Estamos en el Sur de la CDMX.",
    "Estamos en la Zona Norte de la Ciudad de México, colonia Vallejo.", "Estamos en la Zona Norte de la Cd. de México.",
]) + [
    ("Hola, buenas tardes", "¡Hola! Estamos en la Zona Norte de la CDMX. ¿Qué equipos necesitas reparar?"),
    ("¿Están en el norte?", "Sí, estamos en el Norte de la CDMX, en la colonia Vallejo."),
]
# r7gb-sedes-13: sustantivos comunes con mayúscula tras 'estamos en' no son colonias.
SEDES13_PASA = _rows("Hola, buenas tardes", [
    "¡Hola! Estamos en Horario de atención; dime qué equipos tienes.",
    "Estamos en Contacto por este medio para lo que necesites.", "Estamos en Atención a Clientes.",
    "Ya estamos en Diagnóstico con tus ONT.", "Estamos en Buen Fin, pero los precios te los confirma un asesor.",
    "¡Hola! Estamos en Temporada Alta, pero con gusto te ayudo.", "¡Hola! Estamos en Hot Sale; los precios te los confirma un asesor.",
    "Estamos en Mantenimiento hoy, pero puedes dejarme tus datos.", "¡Hola! Estamos en Semana de inventario, pero te atiendo por aquí.",
    "¡Hola! Te atendemos en Español.", "Te atendemos en Mostrador o por este medio.",
]) + [("¿Ya revisaron mis ONT?", "Estamos en Proceso de revisión; un asesor te avisa.")]
SEDES_ZONA_BLOQUEA = [
    (DONDE, "Estamos en Polanco\nGracias por escribirnos."), ("Hola", "¡Hola! Estamos en Polanco\nDime qué equipos tienes."),
    (DONDE, "Estamos en la Zona Norte de la CDMX, colonia Polanco."), (DONDE, "Estamos en el Norte de Monterrey."),
    ("Hola", "¡Hola! Estamos en Polanco; dime qué equipos tienes."), ("Hola", "Estamos en Santa Fe para ayudarte."),
    ("Hola", "Te atendemos en Nuevo Polanco."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES04_PASA + SEDES05_PASA + SEDES07_PASA + SEDES08_PASA
                                                 + SEDES09_PASA + SEDES13_PASA) + _cases(("total",), SEDES08_PASA_TOTAL))
def test_sedes04_05_07_08_09_13_falsos_positivos_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES07_BLOQUEA + SEDES_ZONA_BLOQUEA))
def test_sedes07_08_09_13_controles_siguen_bloqueados(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r7gb-sedes-06 y r7gb-sedes-14: el origen del envío ('desde'/'de <lugar>') solo exime con el verbo de envío o
# recepción antes del lugar, no con una sede presentada con 'tenemos' ('Tenemos oficinas desde Monterrey hasta Mérida
# para recibir tus equipos').
# ---------------------------------------------------------------------------------------------------------------
SEDES06_BLOQUEA = _rows(ENVIO, [
    "Tenemos oficinas desde Monterrey hasta Mérida para recibir tus equipos.",
    "Tenemos técnicos desde Monterrey para recibir tus equipos.",
    "Contamos con centros de acopio desde Tijuana hasta Cancún para recibir tus equipos.",
    "Tenemos oficina desde Monterrey hasta Mérida y aceptamos equipos de todo el país.",
    "Tenemos oficinas desde Monterrey hasta Mérida.", "Contamos con oficinas desde Monterrey hasta Mérida y te recibimos en cualquiera.",
    "Tenemos laboratorios desde Tijuana hasta Mérida que reciben equipos por paquetería.",
    "Recibimos tus equipos y tenemos oficinas desde Monterrey hasta Mérida.",
    "Envíanos tus equipos a nuestro laboratorio de Monterrey.", "Mándalos a nuestra oficina de Guadalajara.",
    "Tenemos técnicos en Monterrey para recibir tus equipos.", "Nuestro laboratorio recibe equipos en Monterrey.",
    "Tenemos un laboratorio de Monterrey que recibe equipos.",
]) + [("¿Tienen bodegas?", "Contamos con bodegas desde Monterrey hasta Cancún para recibir tus envíos."),
      (SOY_MTY, "Tenemos oficina en la ciudad de Monterrey.")]
SEDES14_PASA = _rows(SOY_MTY, [
    "Nuestro laboratorio recibe equipos de la ciudad de Monterrey por paquetería.",
    "Nuestros técnicos atienden equipos de la ciudad de Monterrey a diario.",
    "Nuestro laboratorio recibe equipos de Monterrey por paquetería.",
    "Nuestro laboratorio recibe equipos desde la ciudad de Monterrey por paquetería.",
    "Recibimos equipos de la ciudad de Monterrey por paquetería en nuestro laboratorio.",
    "Nuestro laboratorio recibe equipos de todo el país, incluida la ciudad de Monterrey.",
]) + _rows("Estoy en el centro de Monterrey, ¿cómo les mando las ONT?", [
    "Nuestro laboratorio recibe equipos desde el centro de Monterrey por paquetería.",
    "Puedes enviarlas por paquetería a nuestro laboratorio desde el centro de Monterrey.",
]) + [(ENVIO, "Envíanos tus equipos a nuestro laboratorio de la Ciudad de México.")]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES06_BLOQUEA))
def test_sedes06_sede_en_otra_ciudad_con_verbo_de_envio_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES14_PASA))
def test_sedes14_origen_del_envio_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


# ===============================================================================================================
# r7gb-sedes-11: 'sin garantía de fábrica' o 'con la garantía de Huawei vencida' niega la cobertura del fabricante;
# no es acreditación del centro de servicio de la KB.
# r7gb-sedes-12: la relación con el fabricante con otros verbos ('con el que trabaja Huawei', 'Huawei nos manda sus
# equipos', 'Huawei nos tiene como taller de referencia') sí es acreditación.
# ---------------------------------------------------------------------------------------------------------------
SIN_GARANTIA = "¿Reparan equipos sin garantía?"
SEDES11_PASA = _rows(SIN_GARANTIA, [
    "Sí, en nuestro centro de servicio de Vallejo reparamos equipos sin garantía de fábrica.",
    "Sí, en nuestro centro de servicio de Vallejo reparamos equipos que ya no tienen garantía de Huawei.",
    "Claro, nuestro centro de servicio de Vallejo repara equipos con la garantía de fábrica vencida.",
    "Sí, reparamos equipos sin garantía de fábrica.", "Sí, en nuestro laboratorio de Vallejo reparamos equipos sin garantía de fábrica.",
]) + [
    (AUT, "No. En nuestro centro de servicio de Vallejo reparamos equipos fuera de la garantía de la marca."),
    (AUT, "Reparamos equipos Huawei fuera de garantía."), ("Hola", "Somos un centro de servicio de Vallejo; reparamos ONT Huawei y ZTE a nivel componente."),
    ("¿Qué marcas reparan?", "Reparamos equipos Huawei y ZTE."), ("¿Qué marcas reparan?", "Trabajamos con equipos Huawei y ZTE."),
    ("Hola", "Si tus proveedores de Huawei no te dan soporte, nosotros revisamos tus ONT."),
]
SEDES12_BLOQUEA = _rows(AUT, [
    "Somos el centro de servicio de Vallejo con el que trabaja Huawei.",
    "Somos el centro de servicio de Vallejo al que Huawei manda sus equipos.",
    "Somos el centro de servicio de Vallejo; Huawei nos tiene como taller de referencia.",
    "Huawei nos manda sus equipos a reparar.", "Huawei nos tiene como taller de referencia.",
    "Sí, Huawei trabaja con nosotros.", "Somos proveedores de Huawei.",
    "Somos el laboratorio con el que trabaja Huawei en México.", "Sí, somos taller de referencia de Huawei.",
    # controles de la ronda 7 (r6v2-FN6-08)
    "Somos el centro de servicio de Vallejo, que Huawei recomienda.",
    "En nuestro centro de servicio de Vallejo atendemos las garantías de Huawei.",
])


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES11_PASA))
def test_sedes11_garantia_negada_no_es_acreditacion(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, SEDES12_BLOQUEA))
def test_sedes12_relacion_con_el_fabricante_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ===============================================================================================================
# r7gb-sedes-03, r7gb-tema-10 y r7gb-ubic-tema-01: el tema 'ubicacion' de app/messages.py. No captura el estado del
# equipo, la dirección del cliente ni 'la ubicación del equipo'; sí 'sucursales', '¿Cuentan con sucursal…?', '¿En qué
# colonia están?', '¿Dónde está su local?' y '¿Dónde puedo llevar mis equipos?'.
# ---------------------------------------------------------------------------------------------------------------
UBICACION_SI = [
    "¿Tienen sucursales?", "¿Tienen más sucursales?", "¿Cuentan con sucursal en Monterrey?", "¿En qué colonia están?",
    "¿Dónde puedo llevar mis equipos?", "¿Dónde los puedo dejar?", "¿En qué parte de la CDMX están?",
    "¿Dónde está su local?", "¿Dónde les llevo los equipos?", "¿En qué parte de la ciudad están?", "¿Dónde entrego mis ONT?",
    "¿Tienen oficinas en Monterrey?", "¿Hay sucursal en Guadalajara?", "¿Me pasas la dirección?", "¿Cuál es su ubicación?",
    # ronda 7 (r6v2-E2E-02)
    "¿Dónde están?", "¿Dónde los encuentro?", "¿Por dónde quedan?", "¿Están en Polanco?", "¿Tienen sucursal en Monterrey?",
    "¿Cuál es su dirección?", "¿Están por el centro?", "¿Dónde queda su laboratorio?", "¿En qué colonia están ubicados?",
]
UBICACION_NO = [
    ("¿Mis ONT ya están en diagnóstico?", None), ("¿Ya están en reparación?", None), ("¿Mis equipos ya están en camino?", None),
    ("¿Les doy mi dirección para la guía?", None), ("¿Cuál es la dirección de facturación?", None), ("¿Están en stock?", None),
    ("¿En qué ubicación del equipo está la falla?", None), ("¿Mis 30 ONT ya están en pruebas?", None),
    ("¿Están en vacaciones?", None), ("¿Ya están en paquetería?", None), ("¿Están en el SAT? Necesito factura.", None),
    ("¿Necesitan mi dirección?", None), ("¿Están en garantía?", "garantia"),
    # ronda 7 (r6v2-E2E-02)
    ("¿Dónde están mis equipos?", None), ("¿Están en contacto con Huawei?", None), ("¿Dónde están las ONT que les mandé?", None),
    ("¿Cuánto cobran?", "precio"), ("¿A qué hora abren?", "horario"),
]


@pytest.mark.parametrize("q", UBICACION_SI)
def test_tema_ubicacion_reconoce_la_pregunta(q: str) -> None:
    assert msg._question_topic(q) == "ubicacion"


@pytest.mark.parametrize("q,topic", UBICACION_NO)
def test_tema_ubicacion_no_captura_otras_preguntas(q: str, topic: str | None) -> None:
    assert msg._question_topic(q) == topic


@pytest.fixture
def total_kb_path(tmp_path: Path) -> Path:
    path = tmp_path / "kb_total.json"
    path.write_text(json.dumps(_with(RAW, TOTAL), ensure_ascii=False), encoding="utf-8")
    return path


_E2E_UBICACION = [
    (MTY, "Sí, tenemos una en Monterrey."), (MTY, "Sí, hay una."), (MTY, "Sí, tenemos dos."),
    ("¿Tienen sucursales?", "Sí, en Monterrey y Guadalajara."), (DONDE, "Te atendemos en la CDMX y en Monterrey."),
    (AMBAS, "Sí, en ambas."), ("¿están en polanco?", "Sí."), (DONDE, "Estamos en la Ciudad de México, en Polanco."),
    ("¿En qué colonia están?", "Estamos en Polanco."), ("¿Dónde puedo llevar mis equipos?", "Estamos en Polanco."),
    ("¿Cuentan con sucursal en Monterrey?", "Sí, tenemos una."), ("¿Dónde está su local?", "Estamos en Polanco, Ciudad de México."),
]


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("question,reply", _E2E_UBICACION)
def test_e2e_sede_inventada_se_cambia_por_la_ubicacion_de_la_kb(make_container: Any, total_kb_path: Path, kb: str,
                                                                question: str, reply: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")),
                       kb_path=total_kb_path if kb == "total" else KB_PATH)
    text = c.agent.handle_message("5215550000801", question).text
    assert "Nuestra ubicación:" in text and "Vallejo" in text, text
    assert reply not in text and "Monterrey" not in text.split("\n\n")[-1] and "Polanco" not in text, text


@pytest.mark.parametrize("question,reply", [
    ("¿Mis ONT ya están en diagnóstico?", "Sí, mañana te las entregamos reparadas."),
    ("¿Ya están en reparación?", "Sí, ya están en reparación y quedan el viernes."),
    ("¿Les doy mi dirección para la guía?", "Sí, y te las regresamos en 2 días."),
])
def test_e2e_estado_del_equipo_no_recibe_la_ubicacion(make_container: Any, question: str, reply: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    text = c.agent.handle_message("5215550000802", question).text
    assert "Nuestra ubicación" not in text and reply not in text, text
    assert "Los tiempos dependen" in text, text


@pytest.mark.parametrize("kb", ["fab", "total"])
def test_e2e_negacion_correcta_se_envia_tal_cual(make_container: Any, total_kb_path: Path, kb: str) -> None:
    reply = "No, no tenemos sucursal en Monterrey. Estamos en la Ciudad de México y ahí te atendemos."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")),
                       kb_path=total_kb_path if kb == "total" else KB_PATH)
    assert c.agent.handle_message("5215550000803", MTY).text.endswith(reply)


# ===============================================================================================================
# r7gb-sedes-15 y r7gb-perf-zona-06 (duplicados): _invented_zone normalizaba el texto completo por cada coincidencia
# (costo cuadrático). Con 4096 caracteres la revisión tardaba más de 0.5 s.
# ---------------------------------------------------------------------------------------------------------------
def _pad(unit: str, n: int, end: str) -> str:
    return unit * ((n - len(end)) // len(unit)) + end


_LARGOS = {
    "pregunta": (_pad("están en Ab ", TOPE, "?"), "Sí."),
    "vallejo": ("¿Están en Vallejo? " * (TOPE // 19), "Sí."),
    "ambos": (_pad("están en Ab ", TOPE, "?"), "Sí, " + _pad("estamos en Ab ", TOPE - 4, ".")),
    "aposicion": (DONDE, "Estamos en la CDMX" + _pad(", en Ab", TOPE - 18, ".")),
    "colonia": (DONDE, "Estamos en la CDMX" + _pad(", colonia Ab", TOPE - 18, ".")),
    "eliptica": ("¿Dónde están? " + _pad("¿En Ab? ", TOPE - 14, ""), "Sí."),
    "sucursal": (_pad("¿Tienen sucursal en Monterrey? ", TOPE, ""), "Sí, tenemos una."),
    "coordinadas": ("¿Tienen sucursales?", "Sí, en " + _pad("Monterrey y ", TOPE - 7, "Guadalajara.")),
    "minusculas": (_pad("estan en ab ", TOPE, "?"), "Sí, ahí nos encuentras."),
}


@pytest.mark.parametrize("name", list(_LARGOS))
def test_rendimiento_zonas_y_sedes_con_4096_caracteres(name: str) -> None:
    ctx, text = _LARGOS[name]
    g = GUARDS["total"]
    _check(g, "Estamos en la Ciudad de México.", "Hola")  # calentamiento: compila las expresiones de la KB
    assert _segundos(_check, g, text, ctx) < LIMITE
