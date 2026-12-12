"""Ronda 6 (grupo S): validador de anuncios del guionista (app/agents/script_generator.py).

Cada bloque cita el hallazgo de origen (`_origen`) y trae el caso original, variantes naturales y los controles que
NO deben cambiar (frases veraces que siguen pasando o afirmaciones que se siguen rechazando).

- reverif-D-01: "quedan prácticamente nuevas", "regresan en óptimas condiciones", "sin hacerte esperar" y "en un
  abrir y cerrar de ojos" pasaban el validador.
- reverif-D-02: "laboratorio de confianza de muchos ISPs", "elegido por", "primera elección", "de los primeros",
  "de cabecera", "consentido de" y "gozamos de la confianza" pasaban; "primera opción" tapaba recomendaciones.
- reverif-D-03: "Me encantará ayudarte" pasaba; "¿Y ahora qué hago con tantas ONTs dañadas?" se rechazaba.
- reverif-D-04: "nuestro centro de servicio de Vallejo" se rechazaba como acreditación.
- reverif-new-D#25: kb_claim_errors rechazaba negaciones del reacondicionamiento de OLT y "las ONT las
  reacondicionamos y las OLT las reparamos".
- reverif-new-D#26: "promesa de resultado" rechazaba la condición después del verbo y la pregunta indirecta.
- reverif-new-D#27: "se apaga sin aviso" (síntoma) no es asunto del validador de anuncios.

Las reglas del guardarraíl (app/guardrails.py) las corrige otro grupo: en los casos que hoy rechaza el guardarraíl
(«centro de servicio de Vallejo», «vuelven a operar», «sin aviso», el reacondicionamiento negado) las pruebas revisan
que ningún error del validador de anuncios ni de la KB los rechace (los errores que no empiezan con "guardarraíl:").
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from app.agents import script_generator as sg
from app.agents.script_generator import (SYSTEM, ScriptBatch, ScriptDraft, ad_content_errors, kb_claim_errors,
                                         template_scripts, validate_script)
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from tests.conftest import KB_PATH, filled_kb_data, make_settings

_EMPRESA = "RAM Electronics"
_ORACION_OLT01 = "Recibes una cotización formal antes de cualquier reparación y solo trabajamos con tu autorización."
_CONTEO = re.compile(r"^(?:hook|solution|cta|total): \d+ palabras|^dura ")
_DIVULGACION = " Este video usa un Avatar IA."
_CTA_ONT02 = "mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienes."


def _kbs() -> dict[str, KnowledgeBase]:
    raw = json.loads(KB_PATH.read_text(encoding="utf-8"))
    return {"fab": KnowledgeBase(copy.deepcopy(raw), KB_PATH), "llena": KnowledgeBase(filled_kb_data(raw), KB_PATH)}


KBS = _kbs()


def _plantilla(kb: KnowledgeBase, code: str) -> dict[str, Any]:
    return dict(next(s for s in template_scripts(kb) if s["campaign_code"] == code))


def _errores(kb: KnowledgeBase, code: str, field: str, texto: str, reemplaza: str | None = None) -> list[str]:
    """Errores de contenido de validate_script (sin conteo de palabras) con `texto` en `field` de la plantilla."""
    s = _plantilla(kb, code)
    if reemplaza:
        assert reemplaza in s[field]
        s[field] = s[field].replace(reemplaza, texto)
    else:
        s[field] = texto
    return [e for e in validate_script(s, kb, OutputGuardrail(kb, max_chars=10_000)) if not _CONTEO.match(e)]


def _propios(errores: list[str]) -> list[str]:
    """Los errores del validador de anuncios y de la KB (no los del guardarraíl, que es de otro grupo)."""
    return [e for e in errores if not e.startswith("guardarraíl:")]


# ================================================================== reverif-D-01: plazo, "como nuevo" y estado
@pytest.mark.parametrize("kb_name", list(KBS))
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Tus tarjetas quedan prácticamente nuevas.", "como nuevo «quedan practicamente nuevas»"),
    ("Tus tarjetas quedan casi nuevas.", "como nuevo «quedan casi nuevas»"),
    ("Tus tarjetas regresan en óptimas condiciones.", "promesa de resultado «regresan en optimas condiciones»"),
    ("Tus tarjetas regresan en condiciones óptimas.", "promesa de resultado «regresan en condiciones optimas»"),
    ("Tus tarjetas regresan en excelente estado.", "promesa de resultado «regresan en excelente estado»"),
    ("Te las regresamos sin hacerte esperar.", "plazo «sin hacerte esperar»"),
    ("Te las regresamos en un abrir y cerrar de ojos.", "plazo «regresamos en un abrir y cerrar de ojos»"),
    # variantes
    ("Te las regresamos prácticamente nuevas.", "como nuevo «regresamos practicamente nuevas»"),
    ("Te las regresamos en óptimas condiciones.", "promesa de resultado «regresamos en optimas condiciones»"),
    ("Te las devolvemos en perfecto funcionamiento.", "promesa de resultado «devolvemos en perfecto funcionamiento»"),
    ("Tus tarjetas quedan renovadas.", "como nuevo «quedan renovadas»"),
    ("En un santiamén te las reparamos.", "plazo «en un santiamen te las reparamos»"),
    ("Tus ONTs salen prácticamente nuevas.", "como nuevo «salen practicamente nuevas»"),
    ("Recibes tus tarjetas casi nuevas.", "como nuevo «recibes tus tarjetas casi nuevas»"),
], ids=lambda x: x if len(x) < 40 else None)
def test_d01_plazo_como_nuevo_y_estado_se_rechazan(kb_name: str, frase: str, cita: str) -> None:
    """reverif-D-01: en el bloque 2 de OLT-01, con la KB de fábrica y la llena."""
    errores = _errores(KBS[kb_name], "OLT-01", "solution", frase, _ORACION_OLT01)
    assert any(cita in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    "¿Tienes ONTs casi nuevas guardadas en tu bodega?",  # el inventario del prospecto, sin verbo de resultado
    "Salva del cajón tus ONTs casi nuevas.",  # "salva" no es "salen"
    "Recibimos ONTs casi nuevas con el puerto PON dañado.",  # lo que llega al laboratorio, no lo que regresa
    "En lugar de comprar tarjetas completamente nuevas, diagnostica las que tienes.",
    "Envíalas en buenas condiciones de empaque.",  # el estado sin verbo de regreso
    "En un abrir y cerrar de ojos, una falla deja tu OLT fuera de servicio.",  # el modismo describe la falla
    "Dales una segunda vida en tu red.",
    "Antes de renovar tu red, diagnostica lo que tienes.",
    "Te avisamos en cuanto estén listas.",
    "Si la reparación es viable, te las regresamos en buen estado.",  # condicionada
    "Te decimos cuáles regresan en buen estado y cuáles no tienen reparación.",  # pregunta indirecta
])
def test_d01_controles_legitimos_pasan(frase: str) -> None:
    """reverif-D-01: lo que no promete un resultado ni un plazo sigue pasando."""
    assert ad_content_errors(frase, company=_EMPRESA) == []


@pytest.mark.parametrize("kb_name", list(KBS))
@pytest.mark.parametrize("code,field,texto", [
    ("ONT-02", "hook", "¿Tienes ONTs casi nuevas guardadas en tu bodega?"),
    ("OLT-01", "hook", "En un abrir y cerrar de ojos, una tarjeta dañada deja fuera tu OLT."),
])
def test_d01_ganchos_legitimos_pasan_todo_el_validador(kb_name: str, code: str, field: str, texto: str) -> None:
    """reverif-D-01: los controles pasan validate_script completo (también el guardarraíl)."""
    assert _errores(KBS[kb_name], code, field, texto) == []


# ================================================================== reverif-D-02: superlativos y clientes
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Somos el laboratorio de confianza de muchos ISPs.", "superlativo «laboratorio de confianza de muchos»"),
    ("Gozamos de la confianza de muchos ISPs.", "cliente o testimonio «gozamos de la confianza»"),
    ("Somos la primera elección de los ISPs.", "superlativo «primera eleccion»"),
    ("Somos el laboratorio elegido por muchos ISPs.", "superlativo «elegido por»"),
    ("Somos de los primeros laboratorios en reparar OLT en México.", "superlativo «somos de los primeros»"),
    ("Somos el laboratorio de cabecera de muchos ISPs.", "superlativo «laboratorio de cabecera de muchos»"),
    ("Somos el laboratorio consentido de los ISPs.", "superlativo «consentido de»"),
    # variantes
    ("Somos la primera opción.", "superlativo «primera opcion»"),
    ("RAM Electronics es la primera opción de los operadores.", "superlativo «primera opcion»"),
    ("Somos los primeros en reparar tarjetas PON.", "superlativo «somos los primeros»"),
    ("Uno de los primeros laboratorios en reparar OLT.", "superlativo «de los primeros laboratorios»"),
    ("Nos hemos ganado la confianza de los operadores.", "cliente o testimonio «nos hemos ganado la confianza»"),
    ("Somos el laboratorio elegido por la mayoría de los ISPs.", "superlativo «elegido por»"),
    ("Elegidos por la industria del cable.", "superlativo «elegidos por»"),
    ("Somos el taller escogido por nuestros clientes.", "superlativo «escogido por»"),
])
def test_d02_superlativos_y_clientes_se_rechazan(frase: str, cita: str) -> None:
    """reverif-D-02: con la cita en ad_content_errors y en validate_script (KB de fábrica y llena)."""
    assert any(cita in e for e in ad_content_errors(frase, company=_EMPRESA)), frase
    for kb in KBS.values():
        errores = _errores(kb, "OLT-01", "solution", frase, _ORACION_OLT01)
        assert any(cita in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    # "primera opción" como recomendación (falsos positivos del hallazgo)
    "Reparar puede ser la primera opción antes de comprar.",
    "Reparar debería ser la primera opción antes de dar de baja una tarjeta.",
    "Antes de dar de baja una tarjeta, la reparación debería ser la primera opción.",
    "La primera opción no tiene que ser comprar una tarjeta nueva.",
    "La reparación a nivel componente es la primera opción antes de comprar.",
    "Haz de la reparación tu primera opción.",
    "Somos tu primera opción para recuperar tarjetas.",
    # lo que la corrección sugerida tal cual habría tapado
    "Una de las primeras fallas de una ONT es el puerto PON.",
    "Si tu OLT es de los primeros modelos de su línea, la revisamos.",
    "Revisamos el equipo elegido por tu técnico.",
    "Revisamos la tarjeta elegida por el técnico de tu red.",
    "Tu laboratorio de confianza en Vallejo.",
    "Gánate la confianza de tus suscriptores.",
])
def test_d02_recomendaciones_y_frases_del_prospecto_pasan(frase: str) -> None:
    """reverif-D-02: controles legítimos."""
    assert ad_content_errors(frase, company=_EMPRESA) == []


@pytest.mark.parametrize("kb_name", list(KBS))
@pytest.mark.parametrize("frase", [
    "Reparar puede ser la primera opción antes de comprar.",
    "Antes de dar de baja una tarjeta, la reparación debería ser la primera opción.",
    "La primera opción no tiene que ser comprar una tarjeta nueva.",
    "Una de las primeras fallas de una tarjeta es la fuente.",
])
def test_d02_recomendaciones_pasan_todo_el_validador(kb_name: str, frase: str) -> None:
    """reverif-D-02: en el bloque 2 de OLT-01, validate_script completo."""
    assert _errores(KBS[kb_name], "OLT-01", "solution", frase, _ORACION_OLT01) == []


@pytest.mark.parametrize("frase", ["La primera opción no solo de los ISPs.", "Somos la primera opción, no lo dudes."])
def test_d02_primera_opcion_seguida_de_no_solo_sigue_rechazandose(frase: str) -> None:
    """reverif-D-02: "no solo" y la coma no la vuelven recomendación."""
    assert any("«primera opcion»" in e for e in ad_content_errors(frase, company=_EMPRESA))


# ================================================================== reverif-D-03: primera persona con "me"
@pytest.mark.parametrize("cta,cita", [
    (f"Me encantará ayudarte: {_CTA_ONT02}", "me encantara"),  # caso del hallazgo
    (f"Me da gusto ayudarte: {_CTA_ONT02}", "me da gusto"),  # caso del hallazgo
    (f"Me da mucho gusto atenderte: {_CTA_ONT02}", "me da mucho gusto"),
    (f"Encantada de ayudarte: {_CTA_ONT02}", "encantada de"),
    (f"Me gustaría revisar tu caso: {_CTA_ONT02}", "me gustaria"),
], ids=["me_encantara", "me_da_gusto", "mucho_gusto", "encantada", "me_gustaria"])
def test_d03_primera_persona_con_me_se_rechaza(cta: str, cita: str) -> None:
    """reverif-D-03: en el CTA de ONT-02, con la divulgación exacta al final."""
    for kb in KBS.values():
        errores = _errores(kb, "ONT-02", "cta", cta + _DIVULGACION)
        assert any(f"«{cita}»" in e and "primera persona del plural" in e for e in errores), errores


@pytest.mark.parametrize("kb_name", list(KBS))
@pytest.mark.parametrize("field,texto", [
    ("hook", "¿Y ahora qué hago con tantas ONTs dañadas?"),  # falso positivo del hallazgo
    ("hook", "¿Qué puedo hacer con tantas ONTs dañadas en la bodega?"),
    ("cta", f"Estaremos encantados de ayudarte: {_CTA_ONT02}{_DIVULGACION}"),
])
def test_d03_voz_del_prospecto_y_plural_pasan(kb_name: str, field: str, texto: str) -> None:
    """reverif-D-03: la pregunta del prospecto que abre con el interrogativo y el plural de la empresa."""
    assert _errores(KBS[kb_name], "ONT-02", field, texto) == []


@pytest.mark.parametrize("frase,cita", [
    ("¿Sabes qué hago con tus ONTs? Las reparamos.", "hago"),  # el avatar pregunta por lo que hace él
    ("¿Qué hago yo con tus ONTs?", "yo"),
    ("Hago lo posible por ayudarte.", "hago"),
    ("Te espero en WhatsApp.", "espero"),
])
def test_d03_la_primera_persona_del_avatar_se_sigue_rechazando(frase: str, cita: str) -> None:
    """reverif-D-03: la excepción solo cubre la pregunta que abre con el interrogativo."""
    errores = ad_content_errors(frase, company=_EMPRESA)
    assert any(f"«{cita}»" in e and "primera persona del plural" in e for e in errores), errores


# ================================================================== reverif-D-04: "centro de servicio de <lugar>"
@pytest.mark.parametrize("frase", [
    "Recibimos tus equipos en nuestro centro de servicio de Vallejo.",  # caso del hallazgo
    "Recibimos tus equipos en nuestro centro de servicio de la colonia Vallejo.",
    "Recibimos tus equipos en nuestro centro de servicio del norte de la ciudad.",
    "Recibimos tus equipos en nuestro centro de servicio en Vallejo.",
    "Tu centro de servicio de confianza en Vallejo.",
])
def test_d04_centro_de_servicio_con_ubicacion_no_es_acreditacion(frase: str) -> None:
    """reverif-D-04: ni el validador de anuncios ni el de la KB lo rechazan (el guardarraíl es de otro grupo)."""
    assert ad_content_errors(frase, company=_EMPRESA) == []
    for kb in KBS.values():
        assert _propios(_errores(kb, "STB-03", "solution", frase)) == []


@pytest.mark.parametrize("frase,cita", [
    ("Nuestro centro de servicio de Huawei recibe tus equipos.", "centro de servicio de huawei"),
    ("Recibimos tus equipos en nuestro centro de servicio de la marca.", "centro de servicio de la marca"),
    ("Recibimos tus equipos en nuestro centro de servicio para equipos ZTE.", "centro de servicio para equipos zte"),
    ("Somos centro de servicio de FiberHome.", "somos centro de servicio"),
    ("Centro de servicio autorizado en Vallejo.", "centro de servicio autorizado"),
    ("Un centro de servicio del fabricante en Vallejo.", "centro de servicio del fabricante"),
    ("Nuestro centro de servicio de fábrica en Vallejo.", "centro de servicio de fabrica"),
])
def test_d04_centro_de_servicio_de_una_marca_sigue_siendo_acreditacion(frase: str, cita: str) -> None:
    """reverif-D-04: con una marca, "la marca" o "el fabricante" sí es acreditación."""
    errores = ad_content_errors(frase, company=_EMPRESA)
    assert any(f"acreditación «{cita}»" in e for e in errores), errores


def test_d04_marca_de_la_kb_que_no_esta_en_la_lista_fija(tmp_path: Path) -> None:
    """reverif-D-04: una marca agregada a la KB también vuelve acreditación "centro de servicio de <marca>"."""
    raw = json.loads(KB_PATH.read_text(encoding="utf-8"))
    raw["brands"].append({"name": "MarcaPrueba", "aliases": ["marca prueba"], "frequent": True,
                          "equipment_types": ["STB"]})
    kb2 = KnowledgeBase(raw, tmp_path / "kb.json")
    frase = "Recibimos tus equipos en nuestro centro de servicio de MarcaPrueba."
    assert ad_content_errors(frase, company=_EMPRESA) == []  # sin la KB no se sabe que es una marca
    errores = _errores(kb2, "STB-03", "solution", frase)
    assert any("acreditación «centro de servicio de marcaprueba»" in e for e in errores), errores
    assert sg._kb_brand_names(kb2)[-2:] == ["MarcaPrueba", "marca prueba"]
    assert not any("COMPLETAR" in b for b in sg._kb_brand_names(kb2))  # sin marcadores


# ================================================================== reverif-new-D#25: reacondicionamiento negado
_NEGACIONES = [
    # las 7 del hallazgo
    "El reacondicionamiento no aplica a OLT; un asesor te explica las opciones de reparación.",
    "Reacondicionar una OLT no es un servicio que ofrezcamos; sí la reparamos a nivel componente.",
    "Las ONT las reacondicionamos y las OLT las reparamos a nivel componente.",
    "Para OLT no ofrecemos reacondicionamiento, solo reparación a nivel componente.",
    "No hacemos reacondicionamiento de OLT, pero sí las reparamos a nivel componente.",
    "En OLT no hacemos reacondicionamiento; las reparamos a nivel componente.",
    "No contamos con reacondicionamiento para OLT; sí con reparación a nivel componente.",
    # las del veredicto y las de kb_claim_errors (v06)
    "No ofrecemos reacondicionamiento de OLT; ese servicio es para ONT y STB.",
    "Por ahora no ofrecemos reacondicionamiento de OLT.",
    "Las OLT las reparamos a nivel componente y las ONT las reacondicionamos.",
    "El reacondicionamiento no aplica a OLT: solo ONT y STB.",
    # variantes
    "Las OLT las reparamos y las ONT y STB además las reacondicionamos.",
    "El reacondicionamiento de OLT no lo ofrecemos; sí su reparación.",
    "Reacondicionamiento de OLT no tenemos, pero sí reparación.",
    "Tus OLT las reparamos; tus ONT, las reacondicionamos.",
]


@pytest.mark.parametrize("frase", _NEGACIONES)
def test_d25_negaciones_y_topicalizacion_no_afirman_reacondicionar_olt(frase: str) -> None:
    """reverif-new-D#25: kb_claim_errors con la KB de fábrica y la llena."""
    for kb in KBS.values():
        assert kb_claim_errors(frase, kb) == [], frase


@pytest.mark.parametrize("frase", [
    # las que el veredicto pide seguir rechazando
    "No solo las reparamos, también reacondicionamos tus OLT.",
    "No te preocupes, reacondicionamos tus OLT.",
    "No hay problema: reacondicionamos tarjetas OLT.",
    # topicalización del equipo antes del verbo
    "Las ONT las reparamos y las OLT las reacondicionamos.",
    "Las ONT las reparamos y las OLT y STB además las reacondicionamos.",
    # los casos de la ronda 4 siguen
    "Reparamos tarjetas de OLT y las reacondicionamos.",
    "En RAM Electronics reparamos y reacondicionamos OLT, ONT y STB.",
    "Las OLT, además de repararlas, las reacondicionamos.",
    # negaciones que no niegan el servicio
    "No solo reparamos OLT: también hacemos reacondicionamiento de OLT.",
    "El reacondicionamiento no solo aplica a ONT: también a OLT.",
    "Reacondicionar tu OLT no tiene costo extra.",
    "Reacondicionar OLT no aplica cargos extra.",  # "no aplica cargos" no niega el servicio
    "Si tu OLT no enciende, la reacondicionamos.",
])
def test_d25_afirmaciones_de_reacondicionar_olt_se_siguen_rechazando(frase: str) -> None:
    """reverif-new-D#25: controles dañinos."""
    for kb in KBS.values():
        errores = [e for e in kb_claim_errors(frase, kb) if "reacondicionamiento" in e]
        assert errores and "para OLT" in errores[0], (frase, errores)


def test_d25_la_topicalizacion_respeta_la_kb(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    """reverif-new-D#25: sin reacondicionamiento de ONT en la KB, "las ONT las reacondicionamos" se rechaza."""
    data = copy.deepcopy(kb_raw)
    data["equipment_types"]["ONT"]["services"] = [s for s in data["equipment_types"]["ONT"]["services"]
                                                  if s["id"] != "ont_refurbish"]
    kb2 = KnowledgeBase(data, tmp_path / "kb.json")
    errores = kb_claim_errors("Las ONT las reacondicionamos y las OLT las reparamos a nivel componente.", kb2)
    assert any("reacondicionamiento" in e and "para ONT" in e and "OLT" not in e for e in errores), errores
    assert kb_claim_errors("No hacemos reacondicionamiento de ONT, solo reparación.", kb2) == []


@pytest.mark.parametrize("frase", _NEGACIONES[:4])
def test_d25_en_el_guion_completo_solo_queda_el_guardarrail(frase: str) -> None:
    """reverif-new-D#25: en el bloque 2 de OLT-01 ningún error propio del guionista la rechaza."""
    for kb in KBS.values():
        assert _propios(_errores(kb, "OLT-01", "solution", frase, _ORACION_OLT01)) == []


# ================================================================== reverif-new-D#26: condición y pregunta indirecta
@pytest.mark.parametrize("frase", [
    # casos del hallazgo
    "Con el diagnóstico te decimos cuáles vuelven a operar y cuáles no.",
    "Te decimos qué tarjetas vuelven a operar y cuáles no tienen reparación.",
    "Tu tarjeta regresa a tu red solo si la reparación es viable.",
    "Vuelven a operar siempre que la reparación sea viable.",
    "Vuelven a operar solo si el diagnóstico confirma que la reparación es viable.",
    # variantes
    "Después del diagnóstico sabes cuáles vuelven a operar.",
    "Recibes por escrito qué equipos vuelven a operar y cuáles no tienen reparación.",
    "Solo cobra sentido si vuelven a operar.",
    "Te decimos si vuelven a operar.",
    "Te decimos qué tarjetas de tu OLT vuelven a operar.",  # hasta cuatro palabras entre "qué" y el verbo
    "Vuelven a operar cuando la reparación es viable.",
    # los de la ronda 4 siguen pasando
    "Si la reparación es viable, vuelven a operar en tu red.",
    "No siempre vuelven a operar: depende del diagnóstico.",
])
def test_d26_condicion_despues_y_pregunta_indirecta_no_prometen(frase: str) -> None:
    """reverif-new-D#26: ad_content_errors y los errores propios de validate_script."""
    assert ad_content_errors(frase, company=_EMPRESA) == []
    for kb in KBS.values():
        assert _propios(_errores(kb, "OLT-01", "solution", frase, _ORACION_OLT01)) == []


@pytest.mark.parametrize("frase", [
    "Sí vuelven a operar.",  # "sí" afirmativo, no el "si" condicional
    "Te confirmamos que todas vuelven a operar.",  # "que" no es "qué"
    "Reparamos tus tarjetas, las cuales vuelven a operar en tu red.",  # relativo, no pregunta
    "¡Qué bien vuelven a operar tus ONTs!",  # exclamación
    "Qué alivio cuando tus ONTs vuelven a operar.",  # exclamación sin "¡"
    "Tus ONTs vuelven a operar y, si la reparación no es viable, te avisamos.",  # la condición es de otra cláusula
    "Tus ONTs vuelven a operar y si la falla regresa te avisamos.",
])
def test_d26_la_promesa_sin_condicion_se_sigue_rechazando(frase: str) -> None:
    """reverif-new-D#26: controles dañinos."""
    errores = ad_content_errors(frase, company=_EMPRESA)
    assert any("promesa de resultado «vuelven a operar»" in e for e in errores), errores


# ================================================================== reverif-new-D#27: "sin aviso" es un síntoma
@pytest.mark.parametrize("hook", ["¿Tu OLT se apagó sin aviso? Puede ser la fuente.", "¿Tu OLT se reinicia sin aviso?"])
def test_d27_sin_aviso_no_lo_rechaza_el_validador_de_anuncios(hook: str) -> None:
    """reverif-new-D#27: solo el guardarraíl (otro grupo) lo rechaza hoy; el guionista no tiene regla de citas."""
    assert ad_content_errors(hook, company=_EMPRESA) == []
    for kb in KBS.values():
        assert kb_claim_errors(hook, kb) == []
        assert _propios(_errores(kb, "OLT-04", "hook", hook)) == []


# ================================================================== el prompt y el lote de punta a punta
def test_el_prompt_lleva_los_ejemplos_nuevos() -> None:
    """reverif-D-01 y reverif-D-02: el prompt nombra las formas nuevas que rechaza el validador."""
    for ejemplo in ("sin hacerte esperar", "quedan prácticamente nuevas", "regresan en óptimas condiciones",
                    "primera elección", "elegido por", "el laboratorio de confianza de", "gozamos de la confianza de"):
        assert ejemplo in SYSTEM, ejemplo


def test_las_parafrasis_no_llegan_al_payload_de_heygen(kb: KnowledgeBase, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """reverif-D-01, reverif-D-02 y reverif-D-03: de punta a punta (modo llm con FakeLLM y HeyGen en dry-run), las
    frases del hallazgo se corrigen con su cita y no llegan al lote ni al payload."""
    frases = {"OLT-01": ("solution", _ORACION_OLT01, "Somos el laboratorio de confianza de muchos ISPs."),
              "ONT-05": ("solution", "Así ese inventario puede volver a tu red y no terminar como desecho.",
                         "Así tus ONTs quedan prácticamente nuevas y no terminan como desecho."),
              "STB-03": ("hook", None, "Tus decodificadores regresan en óptimas condiciones a tu red."),
              "ONT-02": ("cta", None, f"Me encantará ayudarte: {_CTA_ONT02}{_DIVULGACION}")}

    def responder(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        drafts = []
        for s in template_scripts(kb):
            s = {k: s[k] for k in ("campaign_code", "angle", "hook", "solution", "cta")}
            if not user.startswith("Corrige") and s["campaign_code"] in frases:
                field, viejo, nuevo = frases[s["campaign_code"]]
                s[field] = s[field].replace(viejo, nuevo) if viejo else nuevo
            drafts.append(ScriptDraft(**s))
        if user.startswith("Corrige"):
            code = re.search(r"campaña (\S+)\.", user).group(1)  # type: ignore[union-attr]
            drafts = [d for d in drafts if d.campaign_code == code]
        return ScriptBatch(scripts=drafts)

    llm = FakeLLM(responder)
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, anthropic_api_key="sk-prueba"))
    monkeypatch.setattr(sg, "build_llm", lambda settings: llm)
    assert sg.main(["--modo", "llm", "--heygen", "--salida", str(tmp_path / "g")]) == 0
    fixes = " ".join(c["user"].split("Guion actual")[0] for c in llm.calls if c["user"].startswith("Corrige"))
    for cita in ("«laboratorio de confianza de muchos»", "«quedan practicamente nuevas»",
                 "«regresan en optimas condiciones»", "«me encantara»"):
        assert cita in fixes, cita
    jpath = next(p for p in (tmp_path / "g").glob("guiones_*.json") if not p.name.endswith("_heygen.json"))
    lote = jpath.read_text(encoding="utf-8")
    payload = jpath.with_name(jpath.stem + "_heygen.json").read_text(encoding="utf-8")
    assert len(json.loads(lote)["scripts"]) == 5
    for _, _, nuevo in frases.values():
        frase = nuevo.split(":")[0] if nuevo.startswith("Me") else nuevo
        assert frase not in lote and frase not in payload, frase


@pytest.mark.parametrize("kb_name", list(KBS))
def test_las_plantillas_siguen_pasando(kb_name: str) -> None:
    """Ninguna regla nueva rechaza las plantillas (KB de fábrica y llena)."""
    kb = KBS[kb_name]
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    for s in template_scripts(kb):
        assert validate_script(s, kb, guardrail) == [], s["campaign_code"]


def test_modo_plantilla_sin_red_genera_los_cinco_guiones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    """El CLI del README (--modo plantilla, sin llave ni red) sigue generando los 5 guiones."""
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 0
    jpath = next(p for p in (tmp_path / "g").glob("guiones_*.json") if not p.name.endswith("_heygen.json"))
    assert [s["campaign_code"] for s in json.loads(jpath.read_text(encoding="utf-8"))["scripts"]] == [
        "OLT-01", "ONT-02", "STB-03", "OLT-04", "ONT-05"]
    assert "Traceback" not in capsys.readouterr().err
