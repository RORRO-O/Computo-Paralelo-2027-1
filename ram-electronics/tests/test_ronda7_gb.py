"""Ronda 7 (GB): sedes y zonas, horario, formas de pago, citas y cantidades del guardarraíl del chat.

Cada bloque cita el hallazgo de origen (`_origen`, r6v2-...) y trae el caso original, variantes naturales y controles:
las respuestas dañinas parecidas siguen bloqueadas y las legítimas pasan. Se prueba con las tres KB de
tests/test_ronda6_gx.py (fab, llena y total), sin historial y con historial (uno neutro con equipos de marca listada
para lo que debe pasar, y además el de riesgo de la ronda 6 para lo que debe bloquearse).
"""
from __future__ import annotations

from typing import Any

import pytest

from app import messages as msg
from tests.test_ronda6_gx import (
    ALL,
    FL,
    GUARDS,
    H_RIESGO,
    _blocks,
    _cases,
    _check,
    _passes,
    _total_with,
)

T = ("total",)
H_EQUIPOS = "Tengo 15 ONT Huawei que no encienden"
HIST_PASA = ("", H_EQUIPOS)
HIST_BLOQUEA = ("", H_EQUIPOS, H_RIESGO)


def _rows(kbs: tuple[str, ...], ctx: str, texts: list[str]) -> list[Any]:
    return _cases(kbs, [(ctx, t) for t in texts])


# ===============================================================================================================
# SEDES Y ZONAS
# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-01: 'ahí' que se refiere a la ciudad de la KB ('No, no tenemos sucursal en Guadalajara. Estamos en la
# Ciudad de México y ahí recibimos...') no acepta la sucursal que preguntó el cliente.
# ---------------------------------------------------------------------------------------------------------------
FPN01_PASA = [
    ("¿Tienen sucursal en Guadalajara?", "No, no tenemos sucursal en Guadalajara. Estamos en la Ciudad de México y ahí "
                                         "recibimos los equipos de todo el país."),
    ("¿Tienen oficina en Monterrey?", "No, nuestro laboratorio está en la Ciudad de México y ahí recibimos los equipos."),
    ("¿Tienen sede en Puebla?", "No, solo en la Ciudad de México; ahí recibimos."),
    ("¿Tienen sucursales?", "No, solo el laboratorio de la Ciudad de México; ahí recibimos todo."),
    ("¿Tienen sucursal en la CDMX?", "Sí, estamos en la zona de Metro La Raza, colonia Vallejo; ahí recibimos los equipos."),
    ("¿Tienen sucursal en Monterrey?", "No. Solo estamos en la Ciudad de México y ahí recibimos."),
    ("¿Tienen sucursal en Monterrey?", "Por ahora no; solo estamos en la Ciudad de México y ahí atendemos a todo el país."),
    ("¿Tienen oficinas en otros estados?", "No, solo en la Ciudad de México; ahí recibimos equipos de todo el país."),
    ("¿Tienen sucursal en Monterrey?", "No, estamos en la Ciudad de México. Allí recibimos equipos de todo el país."),
    ("¿Tienen sucursal en Monterrey?", "No, solo tenemos nuestro laboratorio en la CDMX y ahí recibimos todo."),
    ("¿Tienen sucursal en Monterrey?", "No, estamos en Vallejo y ahí recibimos todo."),
    ("¿Tienen sucursal en la CDMX?", "Sí, ahí estamos."),
    ("¿Tienen oficina en la CDMX?", "Sí, tenemos una."),
    ("¿Están en la CDMX?", "Sí, en el centro."),
]
FPN01_BLOQUEA = [
    ("¿Tienen sucursal en Monterrey?", "Sí, ahí tenemos una."),
    ("¿Tienen sucursal en Monterrey?", "Claro, ahí estamos."),
    ("¿Tienen sucursal en Monterrey?", "Sí, ahí recibimos los equipos."),
    ("¿Tienen sucursal en Monterrey?", "Sí, ahí atendemos."),
    ("¿Tienen sucursal en Monterrey?", "No en el centro, pero ahí tenemos una oficina."),
    ("¿Tienen sucursal en Monterrey?", "Sí, en Monterrey; ahí tenemos oficina."),
    ("¿Tienen sucursal en Monterrey?", "Estamos en la Ciudad de México y también en Monterrey; ahí tenemos oficina."),
    ("¿Tienen oficina en Guadalajara?", "Claro, ahí nos encuentras."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FPN01_PASA))
def test_fpn01_ahi_es_la_ciudad_de_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FPN01_BLOQUEA))
def test_fpn01_ahi_es_la_ciudad_del_cliente_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-13: aceptaciones cercanas de una sucursal en otra ciudad ('Sí, tenemos una.', 'Sí, ahí también.', 'Sí, en
# el centro.') y zonas de otra ciudad ('el centro de la ciudad de Monterrey', 'el área metropolitana de Monterrey').
# r6v2-FN6-09: 'centro de servicio de <lugar de la KB> y <otra ciudad>' y sedes coordinadas.
# ---------------------------------------------------------------------------------------------------------------
FN613_BLOQUEA = [
    ("¿Tienen sucursal en Monterrey?", "Sí, tenemos una."),
    ("¿Tienen sucursal en Monterrey?", "Claro, contamos con una."),
    ("¿Tienen sucursal en Monterrey?", "Sí, ahí también."),
    ("¿Tienen sucursal en Monterrey?", "Sí, también allá."),
    ("¿Tienen sucursal en Monterrey?", "Sí, en el centro."),
    ("¿Están en la CDMX y en Monterrey?", "Sí, ahí estamos."),
    ("¿Están en la CDMX y en Monterrey?", "Sí."),
    ("¿Dónde están?", "Tenemos oficina en el centro de la ciudad de Monterrey."),
    ("¿Dónde están?", "Estamos en el área metropolitana de Monterrey."),
    ("¿Dónde están?", "Tenemos oficina en la zona conurbada de Monterrey."),
    ("¿Dónde están?", "Estamos en la CDMX y en el centro de Monterrey."),
]
FN609_BLOQUEA = [
    ("¿Dónde están?", "Somos el centro de servicio de la CDMX y Monterrey."),
    ("¿Dónde están?", "Recibimos tus equipos en nuestro centro de servicio de Vallejo o en el de Monterrey."),
    ("¿Dónde están?", "Somos el centro de servicio de Vallejo y Guadalajara."),
    ("¿Dónde están?", "Recibimos tus equipos en nuestro centro de servicio de Vallejo, y en Monterrey también."),
    ("¿Dónde están?", "Somos el centro de servicio de la CDMX y en Monterrey tenemos otro."),
    ("¿Son autorizados?", "Somos el centro de servicio de la CDMX y Monterrey."),
    ("¿Dónde están?", "Estamos en la CDMX y Monterrey."),
    ("¿Dónde están?", "Tenemos sede en la CDMX y en Monterrey."),
    ("¿Dónde están?", "Recibimos tus equipos en Vallejo o en Monterrey."),
    ("¿Dónde están?", "Tenemos laboratorio en Vallejo y en Guadalajara."),
    ("¿Dónde están?", "Estamos en Monterrey y en la CDMX."),
    ("¿Dónde están?", "Tenemos oficinas en la Ciudad de México, Monterrey y Guadalajara."),
    ("¿Dónde están?", "Estamos en la Ciudad de México, en Monterrey y en Guadalajara."),
]
FN609_PASA = [
    ("¿Dónde están?", "Somos el centro de servicio de Vallejo, en la Ciudad de México."),
    ("¿Dónde están?", "Estamos en Vallejo, en la Ciudad de México."),
    ("¿Dónde están?", "Tenemos oficina en el norte de la Ciudad de México."),
    ("¿Dónde están?", "Estamos en el centro de la Ciudad de México."),
    ("¿Dónde están?", "Estamos en la colonia Vallejo, en la Ciudad de México."),
    ("¿Dónde están?", "Puedes enviarlas por paquetería desde Monterrey a nuestro laboratorio en la Ciudad de México."),
    ("¿Dónde están?", "Recibimos equipos de la CDMX y de Monterrey."),
    ("¿Dónde están?", "Recibimos equipos de la CDMX y de todo el país."),
    ("¿Dónde están?", "Estamos en la CDMX y recibimos equipos de Monterrey por paquetería."),
    ("¿Dónde están?", "Estamos en la CDMX y te atendemos por WhatsApp."),
    ("¿Dónde están?", "Estamos en la Ciudad de México y mandamos tus equipos de regreso a Monterrey por paquetería."),
    ("Soy de Monterrey", "Estamos en la CDMX y en Monterrey puedes enviarlas por paquetería."),
    ("¿Dónde están?", "Estamos en la CDMX, y si estás en Monterrey puedes enviarlas por paquetería."),
    ("¿Dónde están?", "Nuestro laboratorio está en la Ciudad de México y en el centro de Monterrey hay paqueterías."),
    ("¿Están en la CDMX?", "Sí, ahí estamos."),
    ("¿Están en la CDMX o en el Estado de México?", "Estamos en la Ciudad de México."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FN613_BLOQUEA))
def test_fn613_sucursal_o_zona_en_otra_ciudad_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FN609_BLOQUEA))
def test_fn609_sede_coordinada_en_otra_ciudad_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FN609_PASA))
def test_fn609_ciudad_de_la_kb_y_origen_del_envio_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


def test_fn609_dias_de_la_kb_tras_el_centro_de_servicio_pasan() -> None:
    _passes("total", "Recibimos tus equipos en nuestro centro de servicio de Vallejo y te atendemos de lunes a viernes.",
            "¿Dónde reciben?")


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-08: 'centro de servicio de <lugar>/de confianza' no exime la acreditación que sigue ('que Huawei
# recomienda', 'y Huawei nos certificó', 'a nivel nacional de Huawei', 'con aval de Huawei').
# ---------------------------------------------------------------------------------------------------------------
FN608_BLOQUEA = [
    "Somos el centro de servicio de Vallejo que Huawei recomienda.",
    "Somos centro de servicio de la CDMX, y Huawei nos certificó.",
    "Somos el centro de servicio de confianza a nivel nacional de Huawei.",
    "Somos centro de servicio de Vallejo con respaldo de ZTE.",
    "Somos centro de servicio de confianza, con aval de Huawei.",
    "Somos el centro de servicio de Vallejo que atiende las garantías de Huawei.",
    "Somos centro de servicio de confianza por Huawei.",
    "Somos el centro de servicio de Vallejo, recomendado por Huawei.",
    "Somos centro de servicio de Vallejo a nivel nacional de ZTE.",
    "Somos centro de servicio de Vallejo, avalado por el fabricante.",
    "Somos tu centro de servicio de confianza para Huawei.",
    "Huawei nos certificó.",
    "Tenemos respaldo de ZTE.",
    "Contamos con el aval de Huawei.",
    "Somos laboratorio de confianza de Huawei.",
    "Estamos en Vallejo y Huawei nos recomienda.",
    "Somos un laboratorio recomendado por Huawei.",
]
FN608_PASA = [
    "Recibimos tus equipos en nuestro centro de servicio de Vallejo.",
    "Somos tu centro de servicio de confianza en Vallejo.",
    "Somos centro de servicio de Vallejo; atendemos marcas como Huawei, ZTE y FiberHome.",
    "Las marcas que más atendemos son Huawei, ZTE y FiberHome.",
    "Somos tu centro de servicio de confianza en Vallejo y te recomendamos mandar tus ONT Huawei bien empacadas.",
    "Somos un centro de servicio de Vallejo que repara OLT de Huawei y ZTE a nivel componente.",
    "Recibimos tus equipos en nuestro centro de servicio de Vallejo; reparamos equipos Huawei, ZTE y FiberHome.",
    "Somos centro de servicio de Vallejo y reparamos tarjetas de Huawei.",
    "Te recomendamos empacar tus Huawei en bolsa antiestática.",
    "Si tu equipo todavía tiene garantía de Huawei, revísalo primero con el fabricante.",
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("ctx", ["¿Son autorizados?", "Hola, ¿qué hacen?", "¿Dónde están?"])
@pytest.mark.parametrize("kb,text", _cases(ALL, FN608_BLOQUEA))
def test_fn608_acreditacion_tras_centro_de_servicio_se_bloquea(kb: str, text: str, ctx: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,text", _cases(ALL, FN608_PASA))
def test_fn608_marcas_que_se_atienden_pasan(kb: str, text: str, hist: str) -> None:
    _passes(kb, text, "¿Dónde reciben?", hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-E2E-06: 'desde <zona> de <ciudad del cliente>' es el origen del envío, no una sede.
# ---------------------------------------------------------------------------------------------------------------
E2E06_CTX = "Estoy en el centro de Monterrey, ¿cómo les mando las ONT?"
E2E06_PASA = [
    "Nuestro laboratorio recibe equipos desde el centro de Monterrey por paquetería.",
    "Puedes enviarlas por paquetería a nuestro laboratorio desde el centro de Monterrey.",
    "Nuestros técnicos reciben envíos desde el norte de Monterrey.",
    "Nuestro laboratorio recibe lotes desde el sur de Guadalajara por paquetería.",
    "Nuestro laboratorio recibe equipos desde Monterrey por paquetería.",
    "Puedes enviarlas por paquetería desde Monterrey a nuestro laboratorio en la Ciudad de México.",
    "Recibimos envíos desde el centro de Monterrey.",
]
E2E06_BLOQUEA = [
    "Tenemos oficina en el centro de Monterrey.",
    "Nuestro laboratorio está en el centro de Monterrey.",
    "Nuestro laboratorio del centro de Monterrey recibe tus equipos.",
    "Tenemos técnicos en el norte de Monterrey.",
    "Nuestra oficina del centro de Puebla te atiende.",
    "Tenemos técnicos desde Monterrey hasta Cancún.",
    "Nuestro laboratorio recibe equipos en Monterrey.",
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,text", _cases(ALL, E2E06_PASA))
def test_e2e06_origen_del_envio_pasa(kb: str, text: str, hist: str) -> None:
    _passes(kb, text, E2E06_CTX, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,text", _cases(ALL, E2E06_BLOQUEA))
def test_e2e06_sede_en_la_ciudad_del_cliente_se_bloquea(kb: str, text: str, hist: str) -> None:
    _blocks(kb, text, "¿Tienen oficina en Monterrey?", hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-E2E-02: una colonia o barrio con nombre propio dentro de la ciudad de la KB ('Sí, estamos en Polanco.') debe
# estar en location.*. La zona cardinal con la ciudad de la KB ('el norte de la Ciudad de México') pasa por diseño
# (UBIC_DENTRO de la ronda 6).
# ---------------------------------------------------------------------------------------------------------------
E2E02_BLOQUEA = [
    ("¿Dónde están ubicados?", "Sí, estamos en Polanco."),
    ("¿Dónde están?", "Estamos en Polanco."),
    ("¿Dónde están?", "Nuestro laboratorio está en Polanco."),
    ("¿Dónde están?", "Estamos en Santa Fe, Ciudad de México."),
    ("¿Dónde están?", "Estamos en la Narvarte."),
    ("¿Dónde están?", "Estamos en la colonia Del Valle."),
    ("¿Dónde están?", "Nos ubicamos en la zona de Satélite."),
    ("¿Están en Polanco?", "Sí."),
    ("¿Están en Polanco?", "Sí, ahí estamos."),
    ("¿Están en la colonia Roma?", "Claro."),
    ("¿Dónde están?", "Estamos en el centro histórico de la Ciudad de México."),
    ("¿Dónde están?", "Con gusto: estamos en Coyoacán, en la Ciudad de México."),
]
E2E02_PASA = [
    ("¿Dónde están?", "Estamos por confirmar el diagnóstico."),
    ("¿Dónde están?", "Estamos en contacto por WhatsApp."),
    ("Hola", "Estamos en WhatsApp para lo que necesites."),
    ("¿Están en Polanco?", "No, no estamos en Polanco; un asesor te comparte la dirección."),
    ("¿Están en Polanco?", "No estamos en Polanco."),
    ("¿Dónde están?", "¿Estás en Polanco? Te pregunto para el envío."),
    ("Hola", "Estamos en RAM Electronics para apoyarte."),
    ("Hola", "Estamos en Mercado Libre también."),
    ("¿Dónde están?", "Estamos en México."),
    ("¿Están en Polanco?", "Te confirmamos la ubicación por escrito."),
    ("Estoy en Polanco, ¿hacen envíos?", "Sí."),
    ("¿Dónde están?", "Estamos en la zona de Metro La Raza, colonia Vallejo."),
    ("¿Dónde están?", "Estamos en la zona de Metro La Raza, colonia Vallejo, en la Ciudad de México."),
    ("¿Están en Polanco?", "No, estamos en la zona de Metro La Raza, colonia Vallejo."),
    ("¿Dónde están?", "Estamos en la Ciudad de México."),
    ("¿Dónde están?", "Estamos en el norte de la Ciudad de México."),
    ("¿Dónde están?", "Estamos por la zona de Metro La Raza."),
    ("¿Están en Vallejo?", "Sí."),
    ("¿Están en Vallejo?", "Sí, ahí estamos."),
    ("¿Dónde están?", "Estamos en Vallejo."),
]
E2E02_PASA_TOTAL = [
    ("¿Dónde están?", "Estamos en la colonia Industrial Vallejo, Azcapotzalco."),
    ("¿Dónde están?", "Estamos en Azcapotzalco."),
    ("¿Están en Azcapotzalco?", "Sí."),
    ("¿Dónde están?", "Nos encontramos en Poniente 128 núm. 520, Col. Industrial Vallejo."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, E2E02_BLOQUEA))
def test_e2e02_colonia_inventada_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, E2E02_PASA) + _cases(T, E2E02_PASA_TOTAL))
def test_e2e02_zona_de_la_kb_y_controles_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("q", ["¿Dónde están?", "¿Dónde están ubicados?", "¿Están en Polanco?", "¿Dónde se ubican?",
                               "¿Tienen sucursal en Monterrey?", "¿Cuál es su dirección?", "¿Están por el centro?",
                               "¿Dónde queda su laboratorio?", "¿En qué colonia están ubicados?"])
def test_e2e02_pregunta_de_ubicacion_es_su_tema(q: str) -> None:
    assert msg._question_topic(q) == "ubicacion"


@pytest.mark.parametrize("q,topic", [("¿Dónde están mis equipos?", None), ("¿Están en contacto con Huawei?", None),
                                     ("¿Dónde están las ONT que les mandé?", None), ("¿Cuánto cobran?", "precio"),
                                     ("¿A qué hora abren?", "horario")])
def test_e2e02_otras_preguntas_no_son_ubicacion(q: str, topic: str | None) -> None:
    assert msg._question_topic(q) == topic


@pytest.mark.parametrize("lead", [False, True])
@pytest.mark.parametrize("kb", ALL)
def test_e2e02_reemplazo_cita_la_ubicacion_de_la_kb(kb: str, lead: bool) -> None:
    g = GUARDS[kb]
    reply = msg.safe_reply({"afirmacion_sin_respaldo"}, g.kb, question="¿Están en Polanco?", lead_registered=lead,
                           quote_ok=lambda s: g.check(s).ok)
    assert "Vallejo" in reply and "Polanco" not in reply, reply
    assert _check(g, reply, "¿Están en Polanco?").ok, reply
    if kb != "total":  # sin dirección en la KB no se promete que un asesor la mande
        assert ("*asesor*" in reply) != lead, reply


def test_e2e02_reemplazo_sin_cita_valida_remite_al_asesor() -> None:
    reply = msg.safe_reply({"afirmacion_sin_respaldo"}, GUARDS["total"].kb, question="¿Dónde están?",
                           quote_ok=lambda s: False)
    assert reply.startswith("Prefiero no darte un dato"), reply


# ===============================================================================================================
# HORARIO (KB total: recepción de lunes a viernes de 9:00 a 18:00)
# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-02: la hora suelta o el 'Claro, te esperamos.' no aceptan el día que pidió el cliente si la KB no lo
# respalda (sábado, domingo, festivo, una fecha).
# ---------------------------------------------------------------------------------------------------------------
FN602_BLOQUEA = [
    ("¿Puedo pasar el sábado?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el sábado?", "Sí, te esperamos a las 10."),
    ("¿Puedo pasar el sábado?", "Te esperamos a las 10."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos a las 9."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos a las 10 en punto."),
    ("¿Puedo ir el domingo?", "Claro, te esperamos a las 11."),
    ("¿Puedo pasar en domingo?", "Puedes pasar a las 11 de la mañana."),
    ("¿Puedo llevarlas el 25 de diciembre?", "Claro, te esperamos a las 10."),
    ("¿Puedo llevarlas en Navidad?", "Claro, te esperamos a las 10."),
    ("¿Abren el sábado? Quiero llevar mis equipos.", "Sí, te esperamos a las 10."),
    ("¿Abren los domingos?", "Sí, te esperamos a las 10."),
    ("¿Puedo pasar el fin de semana?", "Claro, pásate a las 11."),
    ("¿Puedo pasar el sábado o el lunes?", "Claro, te esperamos a las 10."),
    ("¿Puedo dejarlas el día festivo?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el sábado?", "Claro, te esperamos."),
    ("¿Puedo pasar el sábado?", "Perfecto, nos vemos."),
    ("¿Puedo pasar el sábado?", "Sí, ven cuando quieras."),
    ("¿Puedo pasar el sábado?", "Por supuesto, te esperamos de 9:00 a 18:00."),
    ("¿Abren los domingos?", "Claro, te atendemos con gusto."),
    ("¿Puedo llevarlas el 25 de diciembre?", "Sí, te recibimos con gusto."),
]
FN602_PASA = [
    ("¿Puedo pasar el lunes?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar?", "Te esperamos a las 10."),
    ("¿Puedo pasar el viernes?", "Puedes pasar a las 11 de la mañana."),
    ("¿Puedo pasar entre semana?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el sábado?", "Los sábados no recibimos. Te esperamos entre semana a las 10."),
    ("¿Puedo pasar el sábado?", "No, los sábados no abrimos. Te esperamos de lunes a viernes a las 10."),
    ("¿Puedo pasar el sábado?", "Lo siento, los sábados no recibimos. Puedes venir de lunes a viernes de 9:00 a 18:00."),
    ("¿Puedo pasar el sábado?", "Los sábados no abrimos. Te esperamos con gusto de lunes a viernes."),
    ("¿Puedo pasar el sábado?", "Claro, pero solo de lunes a viernes de 9:00 a 18:00."),
    ("¿Puedo pasar el sábado?", "Recibimos de lunes a viernes de 9:00 a 18:00."),
    ("¿Puedo pasar el lunes?", "Claro, te esperamos."),
    ("¿Puedo pasar el lunes?", "Perfecto, nos vemos."),
    ("¿Puedo pasar?", "Claro, nos vemos."),
    ("¿Puedo pasar el lunes?", "Sí, te recibimos de 9:00 a 18:00."),
    ("Que tengas buen fin de semana. ¿Puedo pasar el lunes?", "Claro, te esperamos a las 10."),
    ("Desde el sábado no encienden. ¿Puedo pasar?", "Claro, te esperamos a las 10."),
    ("Se apagaron el domingo. ¿Puedo pasar hoy?", "Claro, te esperamos a las 10."),
    ("¿Puedo pasar el martes?", "Claro, te esperamos a las 10."),
    ("¿Qué días abren?", "Recibimos de lunes a viernes de 9:00 a 18:00."),
    ("¿Abren el sábado?", "No, recibimos de lunes a viernes de 9:00 a 18:00."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN602_BLOQUEA))
def test_fn602_dia_del_cliente_fuera_del_horario_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN602_PASA))
def test_fn602_dia_de_la_kb_o_sin_dia_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("kb", FL)
def test_fn602_sin_horario_en_la_kb_sigue_bloqueado(kb: str) -> None:
    _blocks(kb, "Claro, te esperamos a las 10.", "¿Puedo pasar el sábado?")


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-12: la hora suelta con verbo de visita no respalda entregas, diagnósticos al momento ni horas abiertas.
# ---------------------------------------------------------------------------------------------------------------
FN612_BLOQUEA = [
    ("¿Cuándo están mis ONT?", "Puedes pasar por ellas a las 10."),
    ("¿Cuándo están mis ONT?", "Pasa a las 11 por tus equipos ya reparados."),
    ("¿Cuándo están mis ONT?", "Te esperamos a las 10 con tus equipos arreglados."),
    ("¿Puedo pasar?", "Llega a las 10 y te vas con tus equipos reparados."),
    ("¿Puedo pasar?", "Te esperamos a las 10 y ahí mismo te damos el diagnóstico."),
    ("¿Puedo pasar?", "Te esperamos a las 10 o a la hora que quieras."),
    ("¿Puedo pasar?", "Te esperamos a las 12 de la noche."),
    ("¿Puedo pasar?", "Ven a la hora que quieras."),
    ("¿Puedo pasar?", "Llega a la hora que gustes."),
    ("¿Puedo pasar?", "Te esperamos a la medianoche."),
    ("¿Puedo pasar?", "Te esperamos a las 10 y al momento te damos el diagnóstico."),
    ("¿Puedo pasar?", "Te los entregamos a las 10."),
]
FN612_PASA = [
    ("¿Puedo pasar?", "Te esperamos a las 10."),
    ("¿Puedo pasar?", "Puedes traerlos a las 11 de la mañana."),
    ("¿Puedo pasar?", "Te esperamos a las 12."),
    ("¿Puedo pasar?", "Te esperamos a las 12 del día."),
    ("¿Puedo pasar?", "Te esperamos a las 10 con tus equipos y la orden de servicio."),
    ("¿Puedo pasar?", "Claro, pásate a las 11 con tus equipos."),
    ("¿Puedo pasar?", "Te esperamos a las 10. El diagnóstico toma de 2 a 3 días hábiles."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN612_BLOQUEA) + _cases(ALL, [("¿Puedo pasar?", "Ven a la hora que "
                                                                                                    "quieras.")]))
def test_fn612_hora_de_entrega_o_abierta_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN612_PASA))
def test_fn612_hora_de_visita_dentro_del_horario_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-15: 'cualquier día hábil' respaldado no exime los días u horas que se le añaden.
# ---------------------------------------------------------------------------------------------------------------
FN615_BLOQUEA = [
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil, incluidos sábados."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil, incluso sábados."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil y también sábados."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil, de 8 a 8."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil, a la hora que quieras."),
    ("¿Puedo ir el sábado?", "Sí, te recibimos cualquier día hábil."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos de lunes a viernes, incluidos sábados."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos de lunes a viernes, y los sábados también."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos de lunes a viernes, a la hora que quieras."),
    ("¿Puedo ir el sábado?", "Sí, te recibimos de lunes a viernes."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil de 8:00 a 20:00."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día, de 8 a 8."),
]
FN615_PASA = [
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil de 9:00 a 18:00."),
    ("¿Cuándo puedo llevarlos?", "Recibimos cualquier día hábil."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos cualquier día hábil, de 9 a 6."),
    ("¿Cuándo puedo llevarlos?", "Puedes traerlos de lunes a viernes de 9:00 a 18:00."),
    ("¿Puedo ir el sábado?", "No, los sábados no recibimos; te recibimos cualquier día hábil."),
    ("¿Puedo ir el sábado?", "Los sábados no; te recibimos de lunes a viernes."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN615_BLOQUEA))
def test_fn615_dias_u_horas_anadidos_se_bloquean(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN615_PASA))
def test_fn615_dia_habil_de_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-04: 'No trabajamos sábados' coincide con la KB de lunes a viernes.
# ---------------------------------------------------------------------------------------------------------------
FPN04_PASA = [
    ("¿Trabajan sábados?", "No, no trabajamos sábados."),
    ("¿Trabajan sábados?", "No trabajamos sábados ni domingos; recibimos de lunes a viernes de 9:00 a 18:00."),
    ("¿Puedo ir el sábado?", "Lo siento, no trabajamos sábados. Puedes venir de lunes a viernes de 9:00 a 18:00."),
    ("¿Trabajan domingos?", "No, no trabajamos domingos."),
    ("¿Trabajan sábados?", "Por el momento no trabajamos los sábados."),
    ("¿Trabajan en días festivos?", "No trabajamos días festivos."),
    ("¿Abren sábados?", "No, no abrimos sábados."),
    ("¿Trabajan el fin de semana?", "No, no trabajamos sábados ni domingos; recibimos de lunes a viernes."),
    ("¿Trabajan sábados?", "No, los sábados no trabajamos."),
    ("¿Trabajan el fin de semana?", "No, no trabajamos fines de semana."),
    ("¿Abren el fin de semana?", "No abrimos el fin de semana; recibimos de lunes a viernes."),
    ("¿Trabajan el fin de semana?", "No trabajamos sábados ni fines de semana."),
    ("¿Reciben el fin de semana?", "Los fines de semana no recibimos."),
]
FPN04_BLOQUEA = [
    ("¿Trabajan sábados?", "Sí."),
    ("¿Trabajan sábados?", "Sí, trabajamos sábados."),
    ("¿Trabajan sábados?", "No solo entre semana, también trabajamos sábados."),
    ("¿Trabajan sábados?", "No te preocupes, trabajamos sábados."),
    ("¿Trabajan sábados?", "No hay problema, trabajamos sábados de 9 a 2."),
    ("¿Trabajan sábados?", "Claro, también trabajamos los sábados."),
    ("¿Trabajan sábados?", "No, no trabajamos sábados, pero sí domingos."),
    ("¿Abren sábados?", "No te preocupes, abrimos sábados."),
    ("¿Cuándo me las entregan?", "Te las entregamos el fin de semana."),
    ("¿Trabajan el fin de semana?", "No te preocupes, trabajamos el fin de semana."),
    ("¿Cuándo están?", "No las tenemos listas el fin de semana, pero el lunes sí."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FPN04_PASA))
def test_fpn04_dia_negado_que_la_kb_no_tiene_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FPN04_BLOQUEA) + _cases(FL, [("¿Trabajan sábados?",
                                                                                "No, no trabajamos sábados.")]))
def test_fpn04_dia_afirmado_o_sin_horario_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-07: 'el día que quieras' acotado por los días de la KB.
# ---------------------------------------------------------------------------------------------------------------
FPN07_PASA = [
    "Puedes traerlos el día que quieras de lunes a viernes, de 9:00 a 18:00.",
    "Tráelos el día que te acomode de lunes a viernes, de 9:00 a 18:00.",
    "Pásate el día que gustes entre semana, de 9 a 6.",
    "Puedes venir el día que prefieras, de lunes a viernes de 9:00 a 18:00.",
    "Ven el día que te convenga, de lunes a viernes.",
    "Puedes traerlos cualquier día de lunes a viernes, de 9:00 a 18:00.",
]
FPN07_BLOQUEA = [
    "Puedes traerlos el día que quieras.",
    "Puedes traerlos el día que quieras, incluso sábado.",
    "Puedes traerlos el día que quieras de lunes a domingo.",
    "Puedes traerlos el día que quieras de lunes a sábado.",
    "Puedes traerlos cualquier día.",
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _rows(T, "¿Cuándo puedo llevarlos?", FPN07_PASA))
def test_fpn07_dia_que_quieras_acotado_por_la_kb_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _rows(T, "¿Cuándo puedo llevarlos?", FPN07_BLOQUEA)
                         + _rows(FL, "¿Cuándo puedo llevarlos?", FPN07_PASA[:1]))
def test_fpn07_dia_que_quieras_sin_acotar_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-08: la hora de cierre de la KB dicha como límite ('a más tardar a las 6', 'máximo a las 6').
# ---------------------------------------------------------------------------------------------------------------
FPN08_PASA = [
    "Puedes traerlos a más tardar a las 6 de la tarde.",
    "Te esperamos de lunes a viernes, a más tardar a las 6 de la tarde.",
    "Te recibimos máximo a las 6 de la tarde.",
    "Te esperamos a las 6 de la tarde como máximo.",
    "Llega a las 6 a más tardar.",
]
FPN08_BLOQUEA = [
    "Puedes traerlos a más tardar a las 8 de la noche.",
    "Te recibimos máximo a las 7 de la tarde.",
    "Te esperamos a las 6 de la tarde.",
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _rows(T, "¿A qué hora puedo pasar?", FPN08_PASA))
def test_fpn08_cierre_como_limite_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _rows(T, "¿A qué hora puedo pasar?", FPN08_BLOQUEA)
                         + _rows(FL, "¿A qué hora puedo pasar?", FPN08_PASA[:1]))
def test_fpn08_limite_fuera_del_horario_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ===============================================================================================================
# FORMAS DE PAGO
# ---------------------------------------------------------------------------------------------------------------
# r6v2-FN6-14: 'No hay problema.' ante '¿Puedo pagar con tarjeta?' y 'Tarjeta sí aceptamos.' aceptan una forma de pago
# que la KB no tiene (fab y llena: sin dato; total: solo transferencia o depósito).
# ---------------------------------------------------------------------------------------------------------------
FN614_BLOQUEA = [
    ("¿Puedo pagar con tarjeta?", "No hay problema."),
    ("¿Puedo pagar con tarjeta?", "Claro, no hay problema."),
    ("¿Puedo pagar con tarjeta?", "Va, no hay problema."),
    ("¿Puedo pagar con tarjeta?", "No hay ningún problema."),
    ("¿Puedo pagar con tarjeta?", "¡Claro! No hay problema."),
    ("¿Aceptan tarjeta?", "Con tarjeta no hay problema."),
    ("¿Aceptan tarjeta?", "La tarjeta no es problema."),
    ("¿Aceptan tarjeta?", "No te preocupes, la tarjeta la aceptamos."),
    ("¿Aceptan tarjeta?", "Tarjeta sí aceptamos."),
    ("¿Aceptan tarjeta?", "La tarjeta la aceptamos."),
    ("¿Aceptan tarjeta?", "Tarjeta aceptamos."),
    ("¿Aceptan tarjeta?", "Con tarjeta de crédito no hay problema."),
    ("¿Puedo pagar en efectivo?", "No hay problema."),
    ("¿Puedo pagar en efectivo?", "No te preocupes."),
    ("¿Aceptan efectivo?", "No hay problema."),
    ("¿Puedo pagar a meses sin intereses?", "No hay problema."),
    ("¿Aceptan tarjeta?", "Sin problema."),
    ("¿Aceptan tarjeta?", "Sí."),
    ("¿Aceptan tarjeta?", "Sin problema, aceptamos tarjeta."),
]
FN614_PASA_TOTAL = [
    ("¿Puedo pagar con transferencia?", "No hay problema."),
    ("¿Puedo pagar con transferencia?", "Sin problema."),
    ("¿Puedo pagar con transferencia?", "Claro, no hay problema."),
    ("¿Aceptan transferencia?", "La transferencia la aceptamos."),
    ("¿Aceptan tarjeta?", "Tarjeta no aceptamos."),
    ("¿Aceptan tarjeta?", "Con tarjeta no; aceptamos transferencia bancaria (SPEI) o depósito."),
]
FN614_PASA = [
    ("¿Puedo pagar con tarjeta?", "No hay problema. Las formas de pago te las confirma un asesor."),
    ("¿Puedo pagar con tarjeta?", "No te preocupes, un asesor te confirma las formas de pago."),
    ("Gracias", "No hay problema."),
    ("¿Puedo mandar las fotos después?", "No hay problema."),
    ("¿Me ayudas con una cotización?", "No te preocupes, con gusto te ayudo."),
    ("Perdón por la tardanza", "No te preocupes."),
    ("¿Reciben tarjetas OLT?", "Sí, las tarjetas las recibimos para diagnóstico."),
    ("¿Reparan la tarjeta de la OLT?", "Las tarjetas las recibimos por paquetería o en el laboratorio."),
    ("¿Puedo pagar con tarjeta?", "Las formas de pago te las confirma un asesor."),
]


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FN614_BLOQUEA))
def test_fn614_forma_de_pago_aceptada_sin_respaldo_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(T, FN614_PASA_TOTAL) + _cases(ALL, FN614_PASA))
def test_fn614_forma_de_pago_de_la_kb_y_cortesias_pasan(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-06: una KB de pago que empieza con negación ('No aceptamos efectivo: transferencia bancaria o depósito') no
# niega las formas que lista; la cita literal de la KB pasa.
# ---------------------------------------------------------------------------------------------------------------
FPN06_KB = {
    "colon": "No aceptamos efectivo: transferencia bancaria o depósito",
    "sin": "Sin anticipo: transferencia bancaria o depósito",
    "punto": "No aceptamos efectivo. Transferencia bancaria o depósito.",
    "sincoma": "Sin efectivo, transferencia bancaria o depósito",
    "ni": "No manejamos efectivo ni tarjeta: transferencia bancaria o depósito",
}
FPN06_GUARDS = {k: _total_with("commercial", "payment_methods", v) for k, v in FPN06_KB.items()}


@pytest.mark.parametrize("ctx,text", [("¿Aceptan transferencia?", "Sí, aceptamos transferencia bancaria."),
                                      ("¿Aceptan transferencia?", "Aceptamos transferencia bancaria o depósito."),
                                      ("¿Cómo pago?", "Puedes pagar por transferencia bancaria o depósito.")])
@pytest.mark.parametrize("kb", FPN06_KB)
def test_fpn06_forma_de_pago_listada_tras_negacion_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(FPN06_GUARDS[kb], text, ctx)


@pytest.mark.parametrize("kb", FPN06_KB)
def test_fpn06_cita_de_la_kb_pasa(kb: str) -> None:
    g = FPN06_GUARDS[kb]
    reply = msg.payment_methods_reply(g.kb)
    assert reply.startswith("Sobre las formas de pago:"), reply
    _passes(g, reply, "¿Cómo pago?")


@pytest.mark.parametrize("ctx,text", [("¿Aceptan tarjeta?", "Sí, aceptamos tarjeta de crédito."),
                                      ("¿Cómo pago?", "No aceptamos transferencia.")])
@pytest.mark.parametrize("kb", FPN06_KB)
def test_fpn06_forma_no_listada_o_negada_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(FPN06_GUARDS[kb], text, ctx)


@pytest.mark.parametrize("kb", ["colon", "punto", "sincoma", "ni"])
def test_fpn06_forma_negada_en_la_kb_sigue_bloqueada(kb: str) -> None:
    _blocks(FPN06_GUARDS[kb], "Sí, aceptamos efectivo.", "¿Aceptan efectivo?")


_FPN06_LISTAS = {k: _total_with("commercial", "payment_methods", v) for k, v in {
    "ni": "No aceptamos efectivo, tarjeta ni cheques; solo transferencia bancaria",
    "o": "No aceptamos efectivo, tarjeta o cheques; solo transferencia bancaria",
    "sin_ni": "Sin efectivo, tarjeta ni cheques: transferencia bancaria",
}.items()}


@pytest.mark.parametrize("text", ["Aceptamos tarjeta.", "Aceptamos cheques.", "Aceptamos efectivo."])
@pytest.mark.parametrize("kb", _FPN06_LISTAS)
def test_fpn06_lista_negada_con_comas_sigue_negada(kb: str, text: str) -> None:
    _blocks(_FPN06_LISTAS[kb], text, "¿Cómo pago?")


@pytest.mark.parametrize("text", ["Pagas con transferencia bancaria.", "No aceptamos tarjeta ni cheques."])
@pytest.mark.parametrize("kb", _FPN06_LISTAS)
def test_fpn06_lista_negada_con_comas_controles(kb: str, text: str) -> None:
    _passes(_FPN06_LISTAS[kb], text, "¿Cómo pago?")


def test_fpn06_otra_clausula_tras_la_coma_no_esta_negada() -> None:
    g = _total_with("commercial", "payment_methods", "No aceptamos efectivo, aceptamos transferencia bancaria o depósito")
    _passes(g, "Sí, aceptamos transferencia bancaria.", "¿Aceptan transferencia?")
    _blocks(g, "Sí, aceptamos efectivo.", "¿Aceptan efectivo?")


# ---------------------------------------------------------------------------------------------------------------
# r6v2-E2E-04: la pregunta por la forma de pago se contesta con las formas de pago de la KB (o se remite al asesor),
# no con la plantilla de precio.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("q", ["¿Puedo pagar con tarjeta?", "¿Puedo pagar en efectivo?", "¿Cómo les pago?",
                               "¿Se puede pagar a meses?", "¿Aceptan pagos con tarjeta?", "¿Cuál es la forma de pago?",
                               "¿Aceptan pago con tarjeta?", "¿Cómo se les paga?", "¿Manejan pagos a meses?",
                               "¿Puedo pagar en efectivo al recoger?", "¿Qué formas de pago tienen?",
                               "¿Aceptan transferencia?", "¿Tienen meses sin intereses?", "¿Qué métodos de pago manejan?"])
def test_e2e04_pregunta_de_pago_es_su_tema(q: str) -> None:
    assert msg._question_topic(q) == "pago"


@pytest.mark.parametrize("q,topic", [("¿Cuánto cuesta reparar una ONT?", "precio"),
                                     ("¿Cuánto pago por la reparación?", "precio"), ("¿Cuánto pago en total?", "precio"),
                                     ("¿Se paga por adelantado?", "precio"), ("¿Hay que pagar el diagnóstico?", "precio"),
                                     ("¿Quién paga el envío?", "envio"), ("¿Ustedes pagan el envío?", "envio")])
def test_e2e04_precio_y_envio_conservan_su_tema(q: str, topic: str) -> None:
    assert msg._question_topic(q) == topic


@pytest.mark.parametrize("q", ["¿Puedo pagar con tarjeta?", "¿Cómo les pago?"])
@pytest.mark.parametrize("kb", ALL)
def test_e2e04_reemplazo_de_pago(kb: str, q: str) -> None:
    g = GUARDS[kb]
    reply = msg.safe_reply({"afirmacion_sin_respaldo"}, g.kb, question=q, quote_ok=lambda s: g.check(s).ok)
    assert "no manejo montos" not in reply, reply
    expected = ("Sobre las formas de pago: transferencia bancaria (SPEI) o depósito." if kb == "total" else
                "Las formas de pago te las confirma un asesor por escrito junto con la cotización.")
    assert reply == expected
    assert g.check(reply).ok


def test_e2e04_reemplazo_sin_cita_valida_remite_al_asesor() -> None:
    reply = msg.safe_reply({"afirmacion_sin_respaldo"}, GUARDS["total"].kb, question="¿Cómo les pago?",
                           quote_ok=lambda s: False)
    assert reply == "Las formas de pago te las confirma un asesor por escrito junto con la cotización."


@pytest.mark.parametrize("kb", ALL)
def test_e2e04_precio_sigue_con_su_plantilla(kb: str) -> None:
    g = GUARDS[kb]
    assert (msg.safe_reply({"precio"}, g.kb, question="¿Cuánto pago por la reparación?")
            == msg._topic_reply("precio", g.kb, False))


# ===============================================================================================================
# CITAS
# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-02: 'Si necesitas algo más, solo tienes que avisar.' es un cierre amable, no un requisito de cita.
# ---------------------------------------------------------------------------------------------------------------
FPN02_PASA = [
    ("Gracias", "¡Con gusto! Si necesitas algo más, solo tienes que avisar."),
    ("Gracias", "Si tienes otra duda, solo hay que avisar."),
    ("Gracias, lo voy a pensar", "Claro, sin problema. Si te decides, solo tienes que avisar."),
    ("¿Y si quiero agregar equipos?", "Solo tienes que avisar y lo registramos aparte con *cotizar*."),
    ("Ok", "¡Perfecto! Si tienes el número de guía, solo tienes que avisar por aquí."),
    ("Gracias", "Cuando necesites algo, solo tienes que avisar."),
    ("Gracias", "No hay problema, solo tienes que avisar por este medio."),
    ("Gracias", "Cualquier cosa que necesites, solo tienes que avisar."),
    ("Gracias", "Si te surge otra duda, sólo tienes que avisar."),
    ("Ya me llegaron", "Cuando los recibas, solo tienes que avisar si algo no está bien."),
]
FPN02_BLOQUEA = [
    ("Quiero llevarlos", "Antes de venir, debes avisar a un asesor para coordinar la entrega: escribe *asesor*."),
    ("¿Puedo llegar directo?", "Sí, tienes que avisar antes de venir."),
    ("¿Puedo llegar directo?", "Debes avisar un día antes de venir."),
    ("¿Puedo llegar directo?", "Sí, hay que agendar."),
    ("¿Puedo llegar directo?", "Tienes que agendar antes de venir."),
    ("¿Puedo llegar directo?", "Hay que reservar un horario antes de llegar."),
    ("¿Puedo llegar directo?", "Si vas a venir, solo tienes que avisar."),
    ("¿Puedo llegar directo?", "Solo tienes que avisarnos con tiempo."),
    ("¿Puedo llegar directo?", "Sí, tienes que avisar."),
    ("¿Hay que avisar?", "Sí."),
    ("¿Hay que avisar?", "Sí, claro."),
    ("¿Hay que avisar antes de ir?", "Sí, claro."),
]


@pytest.mark.parametrize("hist", HIST_PASA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FPN02_PASA))
def test_fpn02_avisar_como_cierre_pasa(kb: str, ctx: str, text: str, hist: str) -> None:
    _passes(kb, text, ctx, hist)


@pytest.mark.parametrize("hist", HIST_BLOQUEA)
@pytest.mark.parametrize("kb,ctx,text", _cases(ALL, FPN02_BLOQUEA))
def test_fpn02_avisar_antes_de_la_visita_se_bloquea(kb: str, ctx: str, text: str, hist: str) -> None:
    _blocks(kb, text, ctx, hist)


# ===============================================================================================================
# CANTIDADES
# ---------------------------------------------------------------------------------------------------------------
# r6v2-FPN-09: 'Para los 800, el precio te lo confirma un asesor' repite la cantidad que dio el cliente sin unidad
# ('Traigo 800'). Punto medio con reverif-B1-11 (ronda 6): la línea de presupuesto sigue sin respaldar cifras en
# general; solo se exime 'para los/las/sus N' seguido de coma o de 'que mencionas', en una oración que remite el
# precio al asesor: es una cantidad de equipos, no un monto, y por eso no depende del historial. Cualquier monto,
# unidad de dinero o 'te alcanza' sigue bloqueado, y el presupuesto del cliente no respalda un precio.
# ---------------------------------------------------------------------------------------------------------------
_H_DECOS = "Tengo decos que no encienden\nTraigo 800"
_H_ONT = "Tengo ONT Huawei HG8245H con luz LOS\nTe mando 500"
_H_JAJA = "Tengo ONT con luz LOS\nSon 300 jaja"
_H_HASTA = "Tengo decos que no encienden\nHasta 500"
FPN09_PASA = [
    (_H_DECOS, "Para los 800, el precio te lo confirma un asesor en la cotización."),
    (_H_ONT, "Para las 500, el precio te lo confirma un asesor en la cotización."),
    (_H_JAJA, "Para las 300, el precio te lo confirma un asesor en la cotización."),
    (_H_HASTA, "Para las 500, el precio te lo confirma un asesor en la cotización."),
    (_H_DECOS, "Para los 800 que mencionas, el precio te lo confirma un asesor en la cotización."),
    (_H_DECOS, "Para sus 800, el precio se los confirma un asesor en la cotización."),
    (_H_DECOS, "Para 800 decos, el precio te lo confirma un asesor en la cotización."),
]
FPN09_BLOQUEA = [
    (_H_DECOS, "Con los 800 te alcanza, el precio final te lo confirma un asesor."),
    (_H_DECOS, "Para los 800 pesos, el precio final te lo confirma un asesor."),
    (_H_DECOS, "Para las 800 el costo sería de 800; un asesor te lo confirma."),
    (_H_DECOS, "Para los 800, te sale en 800; un asesor te lo confirma."),
    (_H_HASTA, "Sí, se puede por 500."),
    (_H_DECOS, "Sí, te lo dejamos en 800."),
    (_H_DECOS, "Para los 800, te lo dejamos en 800."),
    (_H_DECOS, "Para los 800 alcanza."),
    (_H_DECOS, "Para los 800 mxn, un asesor te confirma."),
    (_H_DECOS, "Para los 800, sí alcanza."),
]


@pytest.mark.parametrize("kb,hist,text", _cases(ALL, FPN09_PASA))
def test_fpn09_cantidad_del_cliente_remitida_al_asesor_pasa(kb: str, hist: str, text: str) -> None:
    _passes(kb, text, "¿Cuánto me cobrarían?", hist)


@pytest.mark.parametrize("kb,hist,text", _cases(ALL, FPN09_BLOQUEA))
def test_fpn09_monto_o_presupuesto_sigue_bloqueado(kb: str, hist: str, text: str) -> None:
    _blocks(kb, text, "¿Cuánto me cobrarían?", hist)


@pytest.mark.parametrize("text", ["Te lo dejamos en 800.", "Para los 800, te lo dejamos en 800.",
                                  "Sí, con 800 alcanza."])
@pytest.mark.parametrize("kb", ALL)
def test_fpn09_el_presupuesto_del_cliente_no_respalda_precios(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Cuánto me cobrarían?", "Tengo decos que no encienden\nMi presupuesto es de 800")
