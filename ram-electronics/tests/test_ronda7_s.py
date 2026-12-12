"""Ronda 7 (grupo S): validador de anuncios del guionista (app/agents/script_generator.py).

Casi todos los hallazgos son regresiones de las exenciones de la ronda 6 (tests/test_ronda6_s.py), que se acotan sin
quitarlas. Cada prueba cita su `_origen`, con el caso del hallazgo, variantes naturales y los controles que no deben
cambiar. Se revisa ad_content_errors / kb_claim_errors y validate_script con la KB de fábrica y la llena: aunque el
guardarraíl de salida (app/guardrails.py, de otro grupo) ya detenga varios de estos guiones, el validador de anuncios
debe nombrar su propia regla, porque un anuncio no tiene historial ni contexto.

- r6v-GV-01: "primera opción/elección" pasaba tras "suele/debe ser la", con la empresa de sujeto, con un complemento
  de terceros ("de los ISPs") o seguida de "no por…".
- r6v-GV-02: cualquier "si/siempre que/cuando" después de la promesa la matizaba ("siempre que las reparamos",
  "cuando la reparación termina", "como si…", "cosa que no pasa si…").
- r6v-GV-03: "por qué" y "cuántas" (tras "te sorprenderá / verás / te mostramos") se tomaban como pregunta indirecta.
- r6v-GV-04 y r6v-GV-05: una negación del modo ("no hacemos un reacondicionamiento cualquiera", "no lo hacemos a
  medias", "no aplica solo a ONT") se tomaba como negación del reacondicionamiento de OLT.
- r6v-GV-06: "¿Cómo puedo ayudarte?" pasaba como voz del prospecto.
- r6v-GV-07 y r6v-GV-08: el alcance de "reacondicionamos…" se cortaba en ", también la reparamos" y el tema antepuesto
  del inciso comparativo ("igual que tus ONT") dejaba fuera la OLT.
- r6v-GV-09: "centro de servicio de referencia / de primer nivel / del sector / de confianza de…" y la marca a más de
  dos palabras pasaban.
- r6v-GV-10 y r6v-GV-13: "elegido por" decidía por el complemento y no por lo elegido; "tenemos la confianza de que…".
- r6v-GV-11 y r6v-GV-12: falsos positivos de "en un abrir y cerrar de ojos" y de "regresan de campo en buen estado".
- r6v-README-04: "Reparación autorizada de ONT" pasaba el validador.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

import pytest

from app.agents.script_generator import (SYSTEM, ad_content_errors, kb_claim_errors, template_scripts,
                                         validate_script)
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, filled_kb_data

_EMPRESA = "RAM Electronics"
_ORACION_OLT01 = "Recibes una cotización formal antes de cualquier reparación y solo trabajamos con tu autorización."
_CONTEO = re.compile(r"^(?:hook|solution|cta|total): \d+ palabras|^dura ")
_PERSONA = "primera persona del plural"
_REACOND_OLT = "menciona reacondicionamiento"


def _kbs() -> dict[str, KnowledgeBase]:
    raw = json.loads(KB_PATH.read_text(encoding="utf-8"))
    return {"fab": KnowledgeBase(copy.deepcopy(raw), KB_PATH), "llena": KnowledgeBase(filled_kb_data(raw), KB_PATH)}


KBS = _kbs()


def _plantilla(kb: KnowledgeBase, code: str) -> dict[str, Any]:
    return dict(next(s for s in template_scripts(kb) if s["campaign_code"] == code))


def _errores(kb: KnowledgeBase, code: str, field: str, texto: str) -> list[str]:
    """Errores de contenido de validate_script (sin conteo de palabras) con `texto` en `field` de la plantilla: en el
    bloque 2 de OLT-01 reemplaza la oración de la cotización; en los demás bloques 2 se agrega al final; en el gancho y
    el CTA reemplaza el bloque."""
    s = _plantilla(kb, code)
    if field == "solution" and code == "OLT-01":
        assert _ORACION_OLT01 in s[field]
        s[field] = s[field].replace(_ORACION_OLT01, texto)
    elif field == "solution":
        s[field] = f"{s[field]} {texto}"
    else:
        s[field] = texto
    return [e for e in validate_script(s, kb, OutputGuardrail(kb, max_chars=10_000)) if not _CONTEO.match(e)]


def _propios(errores: list[str]) -> list[str]:
    """Los errores del validador de anuncios y de la KB (no los del guardarraíl, que es de otro grupo)."""
    return [e for e in errores if not e.startswith("guardarraíl:")]


def _ad(frase: str) -> list[str]:
    return ad_content_errors(frase, company=_EMPRESA)


def _rechaza_con_cita(code: str, field: str, frase: str, cita: str) -> None:
    """ad_content_errors y los errores propios de validate_script (KB de fábrica y llena) citan `cita`."""
    assert any(cita in e for e in _ad(frase)), (frase, _ad(frase))
    for name, kb in KBS.items():
        propios = _propios(_errores(kb, code, field, frase))
        assert any(cita in e for e in propios), (name, frase, propios)


# ================================================================== r6v-GV-01: "primera opción/elección"
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Nuestro laboratorio suele ser la primera opción de los ISPs de la zona.", "«primera opcion»"),
    ("Nuestra reparación es la primera opción de muchos ISPs.", "«primera opcion»"),
    ("Reparar con nosotros es la primera opción de los operadores.", "«primera opcion»"),
    ("Nuestro diagnóstico es la primera opción de los WISP de la ciudad.", "«primera opcion»"),
    ("Somos la primera opción no por casualidad, sino por resultados.", "«primera opcion»"),
    ("RAM Electronics suele ser la primera elección de los ISPs.", "«primera eleccion»"),
    # variantes
    ("La reparación a nivel componente es la primera opción de los ISPs que nos conocen.", "«primera opcion»"),
    ("Para muchos ISPs, la reparación con nosotros es la primera opción.", "«primera opcion»"),
    ("Nuestro laboratorio debe ser la primera opción para tus tarjetas.", "«primera opcion»"),
    ("Reparar es la primera opción de muchos ISPs.", "«primera opcion»"),
    ("Reparar debe ser la primera opción entre los operadores.", "«primera opcion»"),
    ("Nosotros debemos ser la primera opción.", "«primera opcion»"),
    ("RAM Electronics debe ser la primera opción.", "«primera opcion»"),
])
def test_gv01_primera_opcion_de_la_empresa_o_de_terceros_se_rechaza(frase: str, cita: str) -> None:
    """r6v-GV-01: con la empresa de sujeto, un complemento de terceros, "suele ser" o "no por…"."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"superlativo {cita}")


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "Reparar puede ser la primera opción.",
    "La primera opción no tiene que ser comprar equipo nuevo.",
    "Reparar tus tarjetas debe ser la primera opción antes de comprar.",
    "La reparación es la primera opción antes de dar de baja una tarjeta.",
    # variantes
    "La reparación debe ser la primera opción de tu equipo técnico.",
])
def test_gv01_la_recomendacion_sigue_pasando_todo_el_validador(frase: str) -> None:
    """r6v-GV-01: la recomendación sin primacía pasa validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "OLT-01", "solution", frase) == []


@pytest.mark.parametrize("frase", [
    "Para muchos ISPs, la reparación es la primera opción.",  # no habla de la empresa
    "Reparar debe ser la primera opción, no comprar.",
    "La primera opción no siempre es comprar.",
    "La primera opción no es comprar otra tarjeta.",
    "Reparar puede ser la primera opción para recuperar tu inventario.",
])
def test_gv01_variantes_de_recomendacion_pasan(frase: str) -> None:
    """r6v-GV-01: controles legítimos en ad_content_errors."""
    assert _ad(frase) == []


# ================================================================== r6v-GV-02: la condición después de la promesa
@pytest.mark.parametrize("code,frase,cita", [
    # casos del hallazgo
    ("ONT-02", "Tus ONTs regresan a tu red cuando la reparación termina.", "«regresan a tu red»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario siempre que las reparamos.", "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs regresan a tu red como si el tiempo no hubiera pasado por ellas.", "«regresan a tu red»"),
    ("ONT-02", "Tus ONTs regresan a tu red, cosa que no pasa si las tiras.", "«regresan a tu red»"),
    ("OLT-01", "Tus tarjetas vuelven a operar siempre que las reparamos.", "«vuelven a operar»"),
    ("OLT-01", "Tus tarjetas vuelven a operar siempre que nos escribas.", "«vuelven a operar»"),
    ("OLT-01", "Tus tarjetas vuelven a operar como si la falla nunca hubiera existido.", "«vuelven a operar»"),
    ("ONT-02", "Tus ONTs quedan en óptimas condiciones, como si las hubieras estrenado.",
     "«quedan en optimas condiciones»"),
    # variantes
    ("ONT-02", "Tus ONTs regresan a tu red cuando el diagnóstico termina.", "«regresan a tu red»"),
    ("ONT-02", "Tus ONTs regresan a tu red si las mandas pronto.", "«regresan a tu red»"),
    ("OLT-01", "Tus tarjetas vuelven a operar si la mandas a nuestro laboratorio.", "«vuelven a operar»"),
    ("OLT-01", "Tus tarjetas vuelven a operar cuando las reparamos.", "«vuelven a operar»"),
    ("OLT-01", "Tus tarjetas vuelven a operar si la falla es de un componente.", "«vuelven a operar»"),
])
def test_gv02_la_condicion_que_no_es_de_viabilidad_no_matiza(code: str, frase: str, cita: str) -> None:
    """r6v-GV-02: el validador de anuncios nombra la promesa aunque el guardarraíl también la detenga."""
    _rechaza_con_cita(code, "solution", frase, f"promesa de resultado {cita}")


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "Tus tarjetas vuelven a operar solo si la reparación es viable.",
    "Tus tarjetas vuelven a operar siempre que el diagnóstico lo confirme.",
    "Si la reparación es viable, tus tarjetas vuelven a operar.",
    # variantes
    "Tus tarjetas vuelven a operar siempre y cuando la reparación sea viable.",
    "Tus tarjetas vuelven a operar si tienen arreglo.",
])
def test_gv02_la_condicion_de_viabilidad_pasa_todo_el_validador(frase: str) -> None:
    """r6v-GV-02: validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "OLT-01", "solution", frase) == []


@pytest.mark.parametrize("frase", [
    "Vuelven a operar si la reparación procede.",
    "Vuelven a operar en caso de que la reparación sea viable.",
    "Vuelven a operar, solo si el diagnóstico lo permite.",
    "Vuelven a operar si se pueden reparar.",
    "Vuelven a operar cuando el diagnóstico confirma que tienen arreglo.",
    "Regresan a tu red siempre que se pueda.",
])
def test_gv02_variantes_de_viabilidad_pasan(frase: str) -> None:
    """r6v-GV-02: otras condiciones de viabilidad en ad_content_errors."""
    assert _ad(frase) == []


# ================================================================== r6v-GV-03: "por qué" y "cuántas"
@pytest.mark.parametrize("code,frase,cita", [
    # casos del hallazgo
    ("ONT-02", "Te sorprenderá cuántas de tus ONTs regresan a tu red.", "«regresan a tu red»"),
    ("ONT-02", "Te explicamos por qué tus ONTs regresan a tu red con nosotros.", "«regresan a tu red»"),
    ("ONT-02", "Pregúntanos por qué nuestras reparaciones regresan a tu red.", "«regresan a tu red»"),
    ("OLT-01", "Te explicamos por qué tus tarjetas vuelven a operar con nosotros.", "«vuelven a operar»"),
    ("OLT-01", "Te mostramos cuántas tarjetas de tu OLT vuelven a operar con nosotros.", "«vuelven a operar»"),
    # variantes
    ("OLT-01", "Te sorprenderá cuántas de tus tarjetas vuelven a operar.", "«vuelven a operar»"),
    ("ONT-02", "Verás cuántas ONTs regresan a tu inventario.", "«regresan a tu inventario»"),
    ("ONT-02", "Descubre por qué tus ONTs regresan a tu inventario.", "«regresan a tu inventario»"),
    ("OLT-01", "Te contamos por qué tus tarjetas vuelven a operar.", "«vuelven a operar»"),
    ("OLT-01", "Imagina cuántas tarjetas vuelven a operar.", "«vuelven a operar»"),
    ("ONT-02", "Te sorprenderá qué tantas ONTs regresan a tu red.", "«regresan a tu red»"),
])
def test_gv03_por_que_y_cuantas_presuponen_el_resultado(code: str, frase: str, cita: str) -> None:
    """r6v-GV-03: "por qué" y "cuántas" fuera de un verbo de informar siguen siendo promesa."""
    _rechaza_con_cita(code, "solution", frase, f"promesa de resultado {cita}")


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "Te decimos si vuelven a operar.",
    "Te decimos cuáles vuelven a operar.",
    "Te decimos cuántas de tus tarjetas vuelven a operar.",
    # variantes
    "Sabrás cuántas tarjetas vuelven a operar.",
])
def test_gv03_la_pregunta_indirecta_neutra_pasa_todo_el_validador(frase: str) -> None:
    """r6v-GV-03: validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "OLT-01", "solution", frase) == []


@pytest.mark.parametrize("frase", [
    "Te decimos cuántas de tus ONTs pueden regresar a tu red.",
    "Te decimos qué tarjetas vuelven a operar.",
    "Verás qué tarjetas vuelven a operar.",
    "Descubre cuáles regresan a tu red.",
    "Te diremos por escrito cuántas vuelven a operar.",
])
def test_gv03_variantes_neutras_pasan(frase: str) -> None:
    """r6v-GV-03: controles en ad_content_errors."""
    assert _ad(frase) == []


# ================================================================== r6v-GV-04 y r6v-GV-05: negación del modo
_NEGACION_DEL_MODO = [
    # r6v-GV-04 (negación antes del sustantivo), casos del hallazgo
    "Nunca hacemos el reacondicionamiento de tu OLT sin tu autorización.",
    "No realizamos el reacondicionamiento de tu OLT sin una cotización formal.",
    "No hacemos un reacondicionamiento cualquiera de tu OLT.",
    "No damos un servicio de reacondicionamiento a medias a tu OLT.",
    "No le hacemos un reacondicionamiento a medias a tu OLT.",
    "No ofrecemos un reacondicionamiento genérico: cada OLT se revisa a fondo.",
    "Nunca realizamos el reacondicionamiento de una OLT sin diagnóstico previo.",
    # r6v-GV-04, variantes
    "Sin tu autorización no hacemos el reacondicionamiento de tu OLT.",
    "No hacemos ningún reacondicionamiento de tu OLT sin cotización.",
    "No hacemos reacondicionamiento de OLT como otros laboratorios.",
    # r6v-GV-05 (negación después del sustantivo), casos del hallazgo
    "El reacondicionamiento de tu OLT no lo hacemos sin tu autorización.",
    "El reacondicionamiento de OLT no es un servicio cualquiera para nosotros.",
    "El reacondicionamiento de OLT no es parte del catálogo de otros laboratorios, pero aquí sí lo hacemos.",
    "El reacondicionamiento no aplica solo a ONT, también a OLT.",
    "El reacondicionamiento no es un servicio solo para ONT, también para OLT.",
    "El reacondicionamiento de OLT no está disponible en cualquier laboratorio, aquí sí.",
    "El reacondicionamiento de tu OLT no lo hacemos a medias.",
    "El reacondicionamiento de tu OLT no se hace con prisas, se hace bien.",
    # r6v-GV-05, variantes
    "El reacondicionamiento de tu OLT no lo hacemos sin una cotización formal.",
    "El reacondicionamiento a medias no lo hacemos con tu OLT.",
]


@pytest.mark.parametrize("frase", _NEGACION_DEL_MODO)
def test_gv04_gv05_la_negacion_del_modo_afirma_el_reacondicionamiento(frase: str) -> None:
    """r6v-GV-04 y r6v-GV-05: kb_claim_errors y los errores propios de validate_script, con las dos KB."""
    for name, kb in KBS.items():
        errores = [e for e in kb_claim_errors(frase, kb) if _REACOND_OLT in e]
        assert errores and "para OLT" in errores[0], (name, frase, errores)
        propios = _propios(_errores(kb, "OLT-01", "solution", frase))
        assert any(_REACOND_OLT in e and "para OLT" in e for e in propios), (name, frase, propios)


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "No ofrecemos reacondicionamiento de OLT.",
    "En OLT no hacemos reacondicionamiento.",
    "No las reacondicionamos: tus OLT solo se reparan.",
    "El reacondicionamiento no aplica a OLT.",
    "El reacondicionamiento de OLT no lo ofrecemos.",
    "Reacondicionar una OLT no es un servicio que ofrezcamos.",
    # variantes
    "No ofrecemos el servicio de reacondicionamiento para OLT.",
    "No ofrecemos un servicio de reacondicionamiento para OLT.",
    "No hacemos reacondicionamiento de OLT sin excepción.",
    "No hacemos reacondicionamiento de OLT, sin embargo sí las reparamos.",
    "Reparamos tu OLT sin reacondicionamiento.",
    "El reacondicionamiento no aplica a OLT ni a otros equipos de cabecera.",
    "El reacondicionamiento no aplica a OLT, solo a ONT y STB.",
    "El reacondicionamiento de OLT no lo ofrecemos por ahora.",
])
def test_gv04_gv05_la_negacion_del_servicio_sigue_sin_afirmar(frase: str) -> None:
    """r6v-GV-04 y r6v-GV-05: la negación de la existencia del servicio no afirma nada (kb_claim_errors y errores
    propios de validate_script; el guardarraíl es de otro grupo)."""
    for kb in KBS.values():
        assert kb_claim_errors(frase, kb) == [], frase
        assert _propios(_errores(kb, "OLT-01", "solution", frase)) == [], frase


# ================================================================== r6v-GV-06: primera persona en una pregunta
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("¿Cómo puedo ayudarte con tus tarjetas?", "puedo"),
    ("¿Qué puedo hacer por tu red?", "puedo"),
    ("¿Cuándo puedo recibir tus equipos?", "puedo"),
    ("¿Qué más puedo hacer por tu red? Escríbenos.", "puedo"),
    ("¿Qué tengo para ti? Un diagnóstico a nivel componente.", "tengo"),
    ("¿Por qué quiero que nos escribas? Porque tu OLT puede volver a operar.", "quiero"),
    # variantes
    ("¿Cómo puedo ayudar?", "puedo"),
    ("¿Qué puedo hacer por ti?", "puedo"),
    ("¿Qué puedo ofrecerte?", "puedo"),
    ("¿Qué puedo hacer por usted?", "puedo"),
    ("¿En qué puedo ayudarte con tu OLT?", "puedo"),
    ("¿Cómo te puedo ayudar con tu OLT?", "puedo"),
])
def test_gv06_la_pregunta_del_avatar_al_prospecto_se_rechaza(frase: str, cita: str) -> None:
    """r6v-GV-06: en el gancho de OLT-01, ad_content_errors y validate_script con las dos KB."""
    assert any(f"«{cita}»" in e and _PERSONA in e for e in _ad(frase)), _ad(frase)
    for kb in KBS.values():
        errores = _errores(kb, "OLT-01", "hook", frase)
        assert any(f"«{cita}»" in e and _PERSONA in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    # control del hallazgo
    "¿Y ahora qué hago con tantas ONTs dañadas?",
    # variantes
    "¿Cómo puedo recuperar tantas ONTs dañadas?",
    "¿Dónde puedo mandar tantas ONTs dañadas?",
])
def test_gv06_la_voz_del_prospecto_pasa_todo_el_validador(frase: str) -> None:
    """r6v-GV-06: en el gancho de ONT-02, validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "ONT-02", "hook", frase) == []


@pytest.mark.parametrize("frase", [
    "¿Qué puedo hacer con tantas tarjetas dañadas?",
    "¿Cómo puedo atender a tantos suscriptores con ONTs dañadas?",
    "¿Qué hago con una falla tan fuerte?",  # "fuerte" no es "…rte" de "ayudarte"
    "¿Qué hago ante un corte de servicio?",
    "¿Cómo podemos ayudarte con tus tarjetas?",  # el plural de la empresa
])
def test_gv06_variantes_legitimas_pasan(frase: str) -> None:
    """r6v-GV-06: controles en ad_content_errors."""
    assert _ad(frase) == []


@pytest.mark.parametrize("frase,cita", [
    ("¿Qué hago yo con tu red?", "yo"),  # la primera persona explícita se sigue citando primero
    ("¿Cómo puedo ayudarte? Te espero en WhatsApp.", "espero"),
])
def test_gv06_la_cita_prefiere_la_primera_persona_explicita(frase: str, cita: str) -> None:
    """r6v-GV-06: la pregunta del avatar se cita solo si no hay otra primera persona del singular."""
    assert any(f"«{cita}»" in e and _PERSONA in e for e in _ad(frase)), _ad(frase)


# ================================================================== r6v-GV-07 y r6v-GV-08: alcance por equipo
@pytest.mark.parametrize("frase", [
    # r6v-GV-07, casos del hallazgo
    "Reacondicionamos la ONT y la OLT, también la reparamos.",
    "Reacondicionamos tus ONT, STB y OLT, además las reparamos a nivel componente.",
    # r6v-GV-07, variantes y controles que ya se rechazaban
    "Reacondicionamos tu ONT y tu OLT, también las diagnosticamos.",
    "Reacondicionamos tus ONT y tus OLT, y también las reparamos.",
    "Reacondicionamos tus OLT y ONT, también las reparamos a nivel componente.",
    "Reacondicionamos la ONT y la OLT.",
    # r6v-GV-08, casos del hallazgo
    "Tu OLT, igual que tus ONT, la reacondicionamos a nivel componente.",
    "Tu OLT, al igual que tus ONT y STB, las reacondicionamos a nivel componente.",
    "Con la OLT pasa igual que con las ONT, las reacondicionamos.",
    # r6v-GV-08, variantes
    "Tu OLT, como tus ONT, la reacondicionamos.",
    "Tus ONT, al igual que tu OLT, las reacondicionamos.",
    "Tu OLT y tus ONT, las reacondicionamos.",
])
def test_gv07_gv08_el_alcance_incluye_la_olt(frase: str) -> None:
    """r6v-GV-07 y r6v-GV-08: kb_claim_errors y los errores propios de validate_script, con las dos KB."""
    for name, kb in KBS.items():
        errores = [e for e in kb_claim_errors(frase, kb) if _REACOND_OLT in e]
        assert errores and "para OLT" in errores[0], (name, frase, errores)
        propios = _propios(_errores(kb, "OLT-01", "solution", frase))
        assert any(_REACOND_OLT in e and "para OLT" in e for e in propios), (name, frase, propios)


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "Las ONT las reacondicionamos y las OLT las reparamos.",
    "Reacondicionamos ONT y STB, y las OLT las reparamos.",
    "Tus ONT, las reacondicionamos.",
    # variantes: la cláusula nueva con su propio conector, fuera de la lista del verbo
    "Reacondicionamos ONT y STB, y las OLT, también las reparamos.",
    "Reacondicionamos ONT y STB y las OLT las reparamos.",
    "Las ONT, igual que las STB, las reacondicionamos.",
    "Tu OLT la reparamos y tus ONT, igual que tus STB, las reacondicionamos.",
])
def test_gv07_gv08_la_topicalizacion_legitima_sigue_pasando(frase: str) -> None:
    """r6v-GV-07 y r6v-GV-08: sin reacondicionamiento de OLT, con las dos KB."""
    for kb in KBS.values():
        assert [e for e in kb_claim_errors(frase, kb) if _REACOND_OLT in e] == [], frase


# ================================================================== r6v-GV-09: "centro de servicio de…"
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Somos el centro de servicio de referencia para ISPs.", "superlativo «centro de servicio de referencia»"),
    ("Somos el centro de servicio de confianza de muchos ISPs.",
     "superlativo «centro de servicio de confianza de muchos»"),
    ("Somos el centro de servicio de los ISPs de la región.", "cliente o testimonio «centro de servicio de los isps»"),
    ("Nuestro centro de servicio de primer nivel atiende tus OLT.",
     "superlativo «centro de servicio de primer nivel»"),
    ("El centro de servicio del sector para tus OLT.", "superlativo «el centro de servicio del sector»"),
    ("Nuestro centro de servicio de tarjetas OLT de Huawei atiende a operadores.",
     "acreditación «centro de servicio de tarjetas olt de huawei»"),
    ("Contamos con un centro de servicio de OLT, ONT y STB de Huawei y ZTE.",
     "acreditación «centro de servicio de olt, ont y stb de huawei»"),
    ("RAM Electronics es centro de servicio de equipos de fibra de Huawei.",
     "acreditación «centro de servicio de equipos de fibra de huawei»"),
    ("Nuestro centro de servicio de OLT y ONT Huawei atiende a operadores.",
     "acreditación «centro de servicio de olt y ont huawei»"),
    # variantes
    ("Somos el centro de servicio de referencia en México.", "superlativo «centro de servicio de referencia»"),
    ("Somos el centro de servicio de muchos operadores.", "cliente o testimonio «centro de servicio de muchos"),
    ("Somos el laboratorio de primer nivel que tu red necesita.", "superlativo «laboratorio de primer nivel»"),
])
def test_gv09_centro_de_servicio_de_referencia_o_de_una_marca(frase: str, cita: str) -> None:
    """r6v-GV-09: el validador de anuncios nombra la regla (el guardarraíl también lo detiene)."""
    _rechaza_con_cita("STB-03", "solution", frase, cita)


@pytest.mark.parametrize("frase", [
    "Nuestro centro de servicio de Vallejo atiende a operadores.",  # control del hallazgo
    "Nuestro centro de servicio de Vallejo, donde atendemos equipos Huawei.",
    "Nuestro centro de servicio de Vallejo recibe equipos Huawei.",
    "Centro de servicio de fibra óptica en Vallejo.",
    "Nuestro centro de servicio para ISPs está en Vallejo.",
    "Un laboratorio del sector telecom en Vallejo.",
])
def test_gv09_centro_de_servicio_con_ubicacion_sigue_pasando(frase: str) -> None:
    """r6v-GV-09: la ubicación (y la marca separada por un verbo o un relativo) no es acreditación."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _propios(_errores(kb, "STB-03", "solution", frase)) == []


@pytest.mark.parametrize("kb_name", list(KBS))
def test_gv09_el_control_del_hallazgo_pasa_todo_el_validador(kb_name: str) -> None:
    """r6v-GV-09: "Nuestro centro de servicio de Vallejo atiende a operadores." pasa validate_script completo."""
    assert _errores(KBS[kb_name], "STB-03", "solution", "Nuestro centro de servicio de Vallejo atiende a operadores.") \
        == []


# ================================================================== r6v-GV-10 y r6v-GV-13: "elegido por"
@pytest.mark.parametrize("frase,cita", [
    # r6v-GV-10, casos del hallazgo
    ("Somos el laboratorio elegido por tus colegas ISP.", "«elegido por»"),
    ("Somos el laboratorio elegido por el técnico de cada ISP.", "«elegido por»"),
    ("Somos el laboratorio elegido por tu competencia.", "«elegido por»"),
    ("Somos el laboratorio elegido por tus colegas de otros ISP.", "«elegido por»"),
    # variantes
    ("Somos el laboratorio elegido por sus técnicos.", "«elegido por»"),
    ("Somos el laboratorio de reparación de OLT elegido por los ISPs.", "«elegido por»"),
    ("La opción elegida por muchos ISPs.", "«elegida por»"),
    ("Elegido por tu técnico, nuestro laboratorio repara tu OLT.", "«elegido por»"),
    ("RAM Electronics, elegida por los ISPs de la zona.", "«elegida por»"),
    ("La reparación elegida por muchos ISPs.", "«elegida por»"),
])
def test_gv10_lo_elegido_es_la_empresa(frase: str, cita: str) -> None:
    """r6v-GV-10: se rechaza con cualquier complemento cuando lo elegido es la empresa."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"superlativo {cita}")


@pytest.mark.parametrize("frase", [
    # r6v-GV-13, casos del hallazgo
    "Diagnosticamos los equipos elegidos por el operador.",
    "Reparamos las tarjetas escogidas entre las que tengas en bodega.",
    "Tenemos la confianza de que tu equipo puede volver a operar.",
    # variantes
    "Diagnosticamos las tarjetas elegidas por tu equipo técnico.",
])
def test_gv13_lo_elegido_es_el_equipo_del_prospecto_pasa_todo_el_validador(frase: str) -> None:
    """r6v-GV-13: validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "OLT-01", "solution", frase) == []


@pytest.mark.parametrize("frase", [
    "Reparamos los modelos elegidos por tu red.",
    "Somos el laboratorio que repara los equipos elegidos por tu técnico.",
    "Revisamos el equipo elegido por tu técnico.",
    "Reparamos las tarjetas de tu OLT elegidas por tu técnico.",
])
def test_gv13_variantes_del_equipo_elegido_pasan(frase: str) -> None:
    """r6v-GV-13: controles en ad_content_errors."""
    assert _ad(frase) == []


@pytest.mark.parametrize("frase,cita", [
    ("Gozamos de la confianza de muchos ISPs.", "cliente o testimonio «gozamos de la confianza»"),
    ("Tenemos la confianza de muchos operadores.", "cliente o testimonio «tenemos la confianza»"),
    ("Somos el laboratorio elegido por muchos ISPs.", "superlativo «elegido por»"),
    ("Elegidos por la industria del cable.", "superlativo «elegidos por»"),
])
def test_gv13_la_confianza_y_la_eleccion_de_terceros_se_siguen_rechazando(frase: str, cita: str) -> None:
    """r6v-GV-13: controles dañinos del hallazgo."""
    assert any(cita in e for e in _ad(frase)), _ad(frase)


# ================================================================== r6v-GV-11: "en un abrir y cerrar de ojos"
@pytest.mark.parametrize("frase", [
    # casos del hallazgo
    "En un abrir y cerrar de ojos, tu OLT deja de responder.",
    "En un abrir y cerrar de ojos tu red se cae y nadie te responde.",
    # variantes
    "En un abrir y cerrar de ojos tu OLT deja de recibir señal.",
    "Tu tarjeta deja de responder en un abrir y cerrar de ojos.",
])
def test_gv11_el_modismo_que_describe_la_falla_pasa_todo_el_validador(frase: str) -> None:
    """r6v-GV-11: en el gancho de OLT-01, validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "OLT-01", "hook", frase) == []


@pytest.mark.parametrize("frase,cita", [
    ("Te las regresamos en un abrir y cerrar de ojos.", "plazo «regresamos en un abrir y cerrar de ojos»"),
    ("Te respondemos en un abrir y cerrar de ojos.", "plazo «respondemos en un abrir y cerrar de ojos»"),
    ("Recibes tus equipos en un santiamén.", "plazo «recibes tus equipos en un santiamen»"),
    ("En un parpadeo te las devolvemos.", "plazo «en un parpadeo te las devolvemos»"),
    ("En un santiamén se las regresan.", "plazo «en un santiamen se las regresan»"),
])
def test_gv11_el_modismo_con_el_servicio_se_sigue_rechazando(frase: str, cita: str) -> None:
    """r6v-GV-11: controles dañinos."""
    _rechaza_con_cita("OLT-01", "solution", frase, cita)


# ================================================================== r6v-GV-12: "regresan de campo en buen estado"
@pytest.mark.parametrize("code,frase", [
    # casos del hallazgo
    ("ONT-02", "Muchas ONTs regresan de campo en buen estado y terminan en la bodega."),
    ("ONT-02", "Cada ONT que regresa de campo en buen estado es inventario detenido."),
    # variantes
    ("ONT-05", "Muchas ONTs regresan del suscriptor en buenas condiciones y aun así se guardan."),
    ("STB-03", "Muchos decodificadores vuelven de campo en buen estado."),
])
def test_gv12_el_regreso_desde_campo_pasa_todo_el_validador(code: str, frase: str) -> None:
    """r6v-GV-12: en el gancho, validate_script completo con las dos KB."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, code, "hook", frase) == []


@pytest.mark.parametrize("frase,cita", [
    ("Tus ONTs regresan en óptimas condiciones.", "«regresan en optimas condiciones»"),
    ("Tus ONTs regresan del laboratorio en buen estado.", "«regresan del laboratorio en buen estado»"),
    ("Tus ONTs regresan de campo y vuelven a operar.", "«regresan de campo y vuelven a operar»"),
])
def test_gv12_el_estado_como_resultado_se_sigue_rechazando(frase: str, cita: str) -> None:
    """r6v-GV-12: controles dañinos."""
    _rechaza_con_cita("ONT-02", "solution", frase, f"promesa de resultado {cita}")


# ================================================================== r6v-README-04: "autorizado"
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Reparación autorizada de ONT.", "«autorizada»"),
    ("Contamos con personal autorizado.", "«autorizado»"),
    ("Equipo autorizado para reparar ONT.", "«autorizado»"),
    # variantes
    ("Técnicos autorizados revisan tus ONT.", "«autorizados»"),
    ("Somos laboratorio autorizado.", "«autorizado»"),
    ("Somos autorizados.", "«autorizados»"),
    ("Taller autorizado de Huawei.", "«autorizado»"),
    ("Un asesor autorizado te atiende.", "«autorizado»"),
    ("Autorizados por Huawei.", "«autorizados por»"),
    ("Ya autorizados por Huawei, reparamos tus ONT.", "«autorizados por»"),
    ("Servicio autorizado.", "«servicio autorizado»"),
    ("Tu cotización con personal autorizado.", "«autorizado»"),
])
def test_readme04_autorizado_es_acreditacion(frase: str, cita: str) -> None:
    """r6v-README-04: en el bloque 2 de ONT-02, ad_content_errors y validate_script con las dos KB."""
    _rechaza_con_cita("ONT-02", "solution", frase, f"acreditación {cita}")


@pytest.mark.parametrize("frase", [
    "Solo reparamos con tu autorización.",
    "Reparamos lo que tú autorices.",
    "Nada se repara sin que lo autorices.",
    "Una vez autorizada la cotización, reparamos tus ONT.",
    "Reparamos solo lo autorizado.",
    "Con la cotización autorizada, reparamos tus ONT.",
    "Autorizada la cotización, reparamos tus ONT.",
    "Reparamos solo la reparación autorizada por ti.",
    "Reparamos cuando la cotización está autorizada.",
    "Con tu cotización ya autorizada, reparamos tus ONT.",
])
def test_readme04_la_autorizacion_del_prospecto_pasa(frase: str) -> None:
    """r6v-README-04: la autorización del prospecto no es acreditación (validate_script completo, las dos KB)."""
    assert _ad(frase) == []
    for kb in KBS.values():
        assert _errores(kb, "ONT-02", "solution", frase) == []


def test_readme04_el_prompt_nombra_la_reparacion_autorizada() -> None:
    """r6v-README-04: el prompt pide lo mismo que rechaza el validador."""
    assert "personal o reparación autorizada" in SYSTEM


# ================================================================== las plantillas
@pytest.mark.parametrize("kb_name", list(KBS))
def test_las_plantillas_siguen_pasando(kb_name: str) -> None:
    """Ronda 7: ninguna regla acotada o nueva rechaza las cinco plantillas (KB de fábrica y llena)."""
    kb = KBS[kb_name]
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    scripts = template_scripts(kb)
    assert [s["campaign_code"] for s in scripts] == ["OLT-01", "ONT-02", "STB-03", "OLT-04", "ONT-05"]
    for s in scripts:
        assert validate_script(s, kb, guardrail) == [], s["campaign_code"]
