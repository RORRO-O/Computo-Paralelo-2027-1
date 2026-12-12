"""Ronda 8 (grupo S): validador de anuncios del guionista (app/agents/script_generator.py).

Hallazgos de la verificación de la ronda 7 (`r7v-guion-NN`, `r7v-readme-NN`). Casi todos son regresiones de las
correcciones de la ronda 7 (tests/test_ronda7_s.py) o variantes cercanas que esa ronda no cerró; las reglas se acotan
sin quitarlas. Cada prueba cita su `_origen` y revisa ad_content_errors y validate_script completo (sin los errores de
conteo de palabras) con la KB de fábrica, la llena (`filled_kb_data`) y la total (tests/test_guardrail_ronda4_kb.py).

- r7v-guion-01: el plazo "en un abrir y cerrar de ojos / en un santiamén / en un parpadeo" junto a un sustantivo o un
  participio del servicio ("diagnóstico y cotización", "reparada", "de regreso") ya no se detectaba.
- r7v-guion-02 y r7v-guion-13: la condición posterior cruzaba una causal ("…, porque aquí se pueden reparar") y no
  admitía un complemento entre la promesa y la condición ("vuelven a operar en tu red solo si…").
- r7v-guion-03: "Somos el equipo elegido por muchos ISPs" tomaba "equipo" por el equipo del prospecto.
- r7v-guion-04: "Te sorprenderá saber cuántas…" y "No te imaginas cuántas…" matizaban la promesa.
- r7v-guion-05: la pregunta del avatar dicha de usted ("¿Cómo puedo ayudarle?") pasaba como voz del prospecto.
- r7v-guion-06, r7v-guion-07: la acreditación como sustantivo ("autorización de Huawei") y "centro de servicio Huawei".
- r7v-guion-08, r7v-guion-09, r7v-guion-10, r7v-guion-11: superlativos y clientes implícitos ("de primer nivel" con
  cualquier sustantivo, "el laboratorio de muchos ISPs", "que prefieren los ISPs", "de cada ISP", "aquí").
- r7v-guion-12: la pregunta indirecta respondida y la condición afirmada ("y la gran mayoría lo es").
- r7v-guion-14: la autorización del prospecto con auxiliar ("lo que nos hayas autorizado") se tomaba por acreditación.
- r7v-guion-15: _chosen_is_company costaba O(n³) en una oración larga sin puntuación.
- r7v-readme-08 y r7v-readme-10: frases del README (las corrige el integrador); aquí se fija el comportamiento.
"""
from __future__ import annotations

import copy
import json
import re

import pytest

from app.agents.script_generator import (
    SYSTEM,
    ad_content_errors,
    kb_claim_errors,
    template_scripts,
    validate_script,
)
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, filled_kb_data
from tests.test_guardrail_ronda4_kb import RAW as RAW_RONDA4
from tests.test_guardrail_ronda4_kb import TOTAL, _with
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos

_EMPRESA = "RAM Electronics"
_ORACION_OLT01 = "Recibes una cotización formal antes de cualquier reparación y solo trabajamos con tu autorización."
_CONTEO = re.compile(r"^(?:hook|solution|cta|total): \d+ palabras|^dura ")
_CTA_USTED = " Escríbanos por WhatsApp con el código OLT-01 y un asesor revisa su caso. Este video usa un Avatar IA."
_CTA_TU = " Escríbenos por WhatsApp con el código OLT-01 y un asesor revisa tu caso. Este video usa un Avatar IA."
_PERSONA = "primera persona del plural"


def _kbs() -> dict[str, KnowledgeBase]:
    raw = json.loads(KB_PATH.read_text(encoding="utf-8"))
    return {"fab": KnowledgeBase(copy.deepcopy(raw), KB_PATH), "llena": KnowledgeBase(filled_kb_data(raw), KB_PATH),
            "total": KnowledgeBase(_with(RAW_RONDA4, TOTAL), KB_PATH)}


KBS = _kbs()
GUARDS = {name: OutputGuardrail(kb, max_chars=10_000) for name, kb in KBS.items()}
PLANTILLAS = {name: {s["campaign_code"]: s for s in template_scripts(kb)} for name, kb in KBS.items()}


def _errores(name: str, code: str, field: str, texto: str) -> list[str]:
    """Errores de validate_script (sin conteo de palabras) con `texto` en `field` de la plantilla `code`: en el bloque 2
    de OLT-01 reemplaza la oración de la cotización; en los demás bloques 2 se agrega al final; en el gancho y el CTA
    reemplaza el bloque."""
    s = dict(PLANTILLAS[name][code])
    if field == "solution" and code == "OLT-01":
        assert _ORACION_OLT01 in s[field]
        s[field] = s[field].replace(_ORACION_OLT01, texto)
    elif field == "solution":
        s[field] = f"{s[field]} {texto}"
    else:
        s[field] = texto
    return [e for e in validate_script(s, KBS[name], GUARDS[name]) if not _CONTEO.match(e)]


def _propios(errores: list[str]) -> list[str]:
    """Los errores del validador de anuncios y de la KB (no los del guardarraíl, que es de otro grupo)."""
    return [e for e in errores if not e.startswith("guardarraíl:")]


def _ad(frase: str) -> list[str]:
    return ad_content_errors(frase, company=_EMPRESA)


def _rechaza_con_cita(code: str, field: str, frase: str, cita: str) -> None:
    """ad_content_errors y los errores propios de validate_script (las tres KB) citan `cita`."""
    assert any(cita in e for e in _ad(frase)), (frase, _ad(frase))
    for name in KBS:
        propios = _propios(_errores(name, code, field, frase))
        assert any(cita in e for e in propios), (name, frase, propios)


def _pasa_todo(code: str, field: str, frase: str) -> None:
    """ad_content_errors y validate_script completo (también el guardarraíl) sin errores, con las tres KB."""
    assert _ad(frase) == [], (frase, _ad(frase))
    for name in KBS:
        assert _errores(name, code, field, frase) == [], name


# ================================================================== r7v-guion-01: el plazo junto al servicio
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Diagnóstico y cotización en un abrir y cerrar de ojos.",
     "«diagnostico y cotizacion en un abrir y cerrar de ojos»"),
    ("Tu tarjeta, reparada en un abrir y cerrar de ojos.", "«reparada en un abrir y cerrar de ojos»"),
    ("Reparación de tus tarjetas en un santiamén.", "«reparacion de tus tarjetas en un santiamen»"),
    ("Las tienes de regreso en tu red en un santiamén.", "«regreso en tu red en un santiamen»"),
    ("Entrega de tus equipos reparados en un parpadeo.", "«entrega de tus equipos reparados en un parpadeo»"),
    # variantes del veredicto
    ("Tu cotización formal llega en un abrir y cerrar de ojos.",
     "«cotizacion formal llega en un abrir y cerrar de ojos»"),
    ("Tus tarjetas reparadas vuelven a ti en un santiamén.", "«reparadas vuelven a ti en un santiamen»"),
    ("El diagnóstico sale en un abrir y cerrar de ojos.", "«diagnostico sale en un abrir y cerrar de ojos»"),
    ("La reparación se hace en un santiamén.", "«reparacion se hace en un santiamen»"),
    ("Tus tarjetas quedan listas en un santiamén.", "«quedan listas en un santiamen»"),
    # variantes nuevas
    ("Las tienes de vuelta en un santiamén.", "«de vuelta en un santiamen»"),
    ("Tus tarjetas regresan en un parpadeo.", "«regresan en un parpadeo»"),
    ("Te las devuelven en un santiamén.", "«devuelven en un santiamen»"),
    ("Tus tarjetas vuelven a ti en un santiamén.", "«vuelven a ti en un santiamen»"),
    ("Tus tarjetas se reparan en un santiamén.", "«reparan en un santiamen»"),
    ("En un abrir y cerrar de ojos tienes tu diagnóstico.", "«en un abrir y cerrar de ojos tienes tu diagnostico»"),
    ("Revisión y diagnóstico de tus tarjetas en un parpadeo.",
     "«revision y diagnostico de tus tarjetas en un parpadeo»"),
    ("Tus tarjetas, revisadas y cotizadas en un santiamén.", "«revisadas y cotizadas en un santiamen»"),
    # los de la ronda 7 siguen igual
    ("Te las regresamos en un abrir y cerrar de ojos.", "«regresamos en un abrir y cerrar de ojos»"),
    ("Te respondemos en un abrir y cerrar de ojos.", "«respondemos en un abrir y cerrar de ojos»"),
    ("Recibes tus equipos en un santiamén.", "«recibes tus equipos en un santiamen»"),
    ("En un parpadeo te las devolvemos.", "«en un parpadeo te las devolvemos»"),
    ("En un santiamén se las regresan.", "«en un santiamen se las regresan»"),
], ids=lambda x: x if len(x) < 45 else None)
def test_guion01_el_modismo_junto_al_servicio_es_plazo(frase: str, cita: str) -> None:
    """r7v-guion-01: en el bloque 2 de OLT-01, el validador de anuncios lo nombra como plazo (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"plazo {cita}")


@pytest.mark.parametrize("code,frase", [
    # los ganchos de r6v-GV-11 (la falla, no el servicio)
    ("OLT-01", "En un abrir y cerrar de ojos, tu OLT deja de responder."),
    ("OLT-01", "En un abrir y cerrar de ojos tu red se cae y nadie te responde."),
    ("OLT-01", "En un abrir y cerrar de ojos tu OLT deja de recibir señal."),
    ("OLT-01", "Tu tarjeta deja de responder en un abrir y cerrar de ojos."),
    ("OLT-01", "En un abrir y cerrar de ojos, una tarjeta dañada deja fuera tu OLT."),
    # la raíz del servicio que describe la falla
    ("OLT-01", "En un abrir y cerrar de ojos, tu OLT necesita reparación."),
    ("OLT-01", "En un abrir y cerrar de ojos tu OLT se cae y nadie la repara."),
    ("OLT-01", "En un santiamén tu OLT deja de entregar servicio."),
    ("OLT-01", "En un abrir y cerrar de ojos se acumulan tarjetas sin reparar."),
    ("ONT-02", "En un abrir y cerrar de ojos, tus ONTs regresan de campo dañadas."),
    ("ONT-02", "En un parpadeo, tus ONTs regresan del suscriptor con fallas."),
    ("ONT-02", "En un abrir y cerrar de ojos, tus ONTs vuelven a fallar."),
    ("ONT-02", "En un parpadeo tus ONTs vuelven a tu bodega dañadas."),
])
def test_guion01_el_modismo_que_describe_la_falla_pasa(code: str, frase: str) -> None:
    """r7v-guion-01 (controles de r6v-GV-11): en el gancho, validate_script completo con las tres KB."""
    _pasa_todo(code, "hook", frase)


# ================================================================== r7v-guion-03: "el equipo" es la empresa
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Somos el equipo elegido por muchos ISPs.", "«elegido por»"),
    ("Somos el equipo técnico elegido por los operadores de la región.", "«elegido por»"),
    # variantes del veredicto
    ("Nuestro equipo de ingenieros, elegido por muchos ISPs, revisa tus tarjetas.", "«elegido por»"),
    ("Un equipo elegido por muchos ISPs de la región revisa tus tarjetas.", "«elegido por»"),
    ("En RAM Electronics somos el equipo elegido por los ISPs de la zona.", "«elegido por»"),
    # variantes nuevas
    ("Nuestro equipo, elegido por los operadores de la zona, revisa tus tarjetas.", "«elegido por»"),
    ("Somos un equipo de especialistas escogido entre muchos laboratorios.", "«escogido entre»"),
    ("El equipo técnico elegido por muchos ISPs revisa tus tarjetas.", "«elegido por»"),
    ("Nuestro equipo humano es el elegido por muchos operadores.", "«elegido por»"),
    ("Un equipo experto elegido por la industria revisa tus tarjetas.", "«elegido por»"),
    # los de la ronda 7 siguen igual
    ("Somos la unidad de reparación elegida por muchos ISPs.", "«elegida por»"),
    ("Somos el laboratorio elegido por muchos ISPs.", "«elegido por»"),
])
def test_guion03_el_equipo_de_trabajo_elegido_por_terceros_es_superlativo(frase: str, cita: str) -> None:
    """r7v-guion-03: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"superlativo {cita}")


def test_guion03_el_gancho_de_olt04_se_rechaza() -> None:
    """r7v-guion-03: el gancho del modelo simulado de OLT-04."""
    _rechaza_con_cita("OLT-04", "hook", "Somos el equipo elegido por muchos ISPs para reparar tu OLT.",
                      "superlativo «elegido por»")


@pytest.mark.parametrize("frase", [
    # controles del hallazgo (lo elegido es el equipo del prospecto)
    "Reparamos los equipos elegidos por muchos ISPs.",  # limitación declarada en el README
    "Diagnosticamos los equipos elegidos por el operador.",
    "Reparamos las tarjetas escogidas entre las que tengas en bodega.",
    # variantes
    "Diagnosticamos el equipo elegido por tu técnico.",
    "Revisamos los equipos de tu red elegidos por tu encargado.",
    "Nuestro equipo revisa las tarjetas elegidas por tu técnico.",
    "Reparamos primero el equipo elegido por ti.",
    "Somos el equipo que revisa cada tarjeta elegida por tu técnico.",
])
def test_guion03_el_equipo_del_prospecto_sigue_pasando(frase: str) -> None:
    """r7v-guion-03: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-15: costo de _chosen_is_company
@pytest.mark.parametrize("unidad", ["ONT ONT ONT ONT elegidas por ti ", "ONT ONT ONT elegidas por ti ",
                                    "tus ONT y tus STB elegidas por ti ", "Somos el equipo elegido por ti ",
                                    "Reparamos las ONT elegidas por ti y las tarjetas de tu OLT "])
def test_guion15_la_oracion_larga_sin_puntuacion_no_es_cubica(unidad: str) -> None:
    """r7v-guion-15: con 4096 caracteres en una sola oración, el validador de anuncios y el de la KB tardan menos de
    LIMITE (antes 0.6 s ad_content_errors con la primera unidad)."""
    texto = (unidad * (TOPE // len(unidad) + 1))[:TOPE]
    assert _segundos(ad_content_errors, texto, _EMPRESA) < LIMITE
    assert _segundos(kb_claim_errors, texto, KBS["fab"]) < LIMITE


@pytest.mark.parametrize("unidad", ["ONT ONT ONT ONT elegidas por ti ", "ONT ONT ONT elegidas por ti ",
                                    "Somos el equipo elegido por ti "])
def test_guion15_validate_script_completo_con_la_oracion_larga(unidad: str) -> None:
    """r7v-guion-15: el caso del hallazgo con validate_script completo (antes 0.7 s). La quinta unidad de la prueba
    anterior no va aquí: su costo está en el guardarraíl de salida (otro grupo; ver el reporte de la ronda 8)."""
    texto = (unidad * (TOPE // len(unidad) + 1))[:TOPE]
    s = dict(PLANTILLAS["fab"]["ONT-02"])
    s["solution"] = texto
    assert _segundos(validate_script, s, KBS["fab"], GUARDS["fab"]) < LIMITE


def test_guion15_el_complemento_antes_del_equipo_se_sigue_viendo() -> None:
    """r7v-guion-15: la búsqueda acotada del complemento conserva el resultado de la ronda 7."""
    assert any("superlativo «elegido por»" in e
               for e in _ad("Somos el laboratorio de reparación de OLT elegido por muchos ISPs."))
    assert _ad("Reparamos las tarjetas de tu OLT elegidas por tu técnico.") == []


# ================================================================== r7v-guion-02: la condición no cruza una causal
@pytest.mark.parametrize("code,frase,cita", [
    # casos del hallazgo
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando las mandas con nosotros, porque aquí se pueden reparar.",
     "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando nos las mandas, pues nuestro diagnóstico lo permite.",
     "«regresan a tu inventario»"),
    ("OLT-01", "Tus tarjetas regresan a tu inventario cuando nos escribes, porque aquí se pueden reparar.",
     "«regresan a tu inventario»"),
    # variantes del veredicto
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando confías en nuestro laboratorio, que lo permite.",
     "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario si las mandas a nuestro laboratorio, donde se pueden reparar.",
     "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando nos las mandas porque aquí sí se pueden reparar.",
     "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs vuelven a operar cuando nos las envías, ya que aquí se pueden reparar.",
     "«vuelven a operar»"),
    # variantes nuevas
    ("ONT-02", "Tus ONTs regresan a tu inventario si nos las mandas, puesto que el diagnóstico lo permite.",
     "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando nos escribes, cosa que el diagnóstico confirma.",
     "«regresan a tu inventario»"),
    # los de la ronda 7 siguen igual
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando nos las mandas.", "«regresan a tu inventario»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario siempre que las reparamos.", "«regresan a tu inventario»"),
])
def test_guion02_la_causal_de_otra_clausula_no_matiza(code: str, frase: str, cita: str) -> None:
    """r7v-guion-02: el validador de anuncios nombra la promesa (las tres KB)."""
    _rechaza_con_cita(code, "solution", frase, f"promesa de resultado {cita}")


@pytest.mark.parametrize("code,frase", [
    # controles del hallazgo y de la ronda 7
    ("ONT-02", "Tus ONTs vuelven a operar solo si la reparación es viable."),
    ("OLT-01", "Tus tarjetas vuelven a operar siempre que el diagnóstico lo confirme."),
    ("OLT-01", "Tus tarjetas vuelven a operar siempre y cuando la reparación sea viable."),
    ("OLT-01", "Tus tarjetas vuelven a operar si tienen arreglo."),
    ("ONT-02", "Tus ONTs regresan a tu inventario solo si la reparación es viable."),
    # variantes: "que" dentro de la condición y la coma antes del "si"
    ("ONT-02", "Tus ONTs regresan a tu inventario cuando el diagnóstico confirma que tienen arreglo."),
    ("ONT-02", "Tus ONTs regresan a tu inventario, solo si el diagnóstico lo permite."),
])
def test_guion02_la_condicion_de_viabilidad_en_su_clausula_pasa(code: str, frase: str) -> None:
    """r7v-guion-02: validate_script completo con las tres KB."""
    _pasa_todo(code, "solution", frase)


# ================================================================== r7v-guion-13: un complemento antes de la condición
@pytest.mark.parametrize("code,frase", [
    # casos del hallazgo
    ("OLT-01", "Tus tarjetas vuelven a operar en tu OLT siempre que el diagnóstico lo confirme."),
    ("ONT-02", "Tus ONTs vuelven a operar en tu red solo si la reparación es viable."),
    # variantes del veredicto
    ("ONT-02", "Tus ONTs vuelven a operar con tus suscriptores solo si la reparación es viable."),
    ("ONT-02", "Tus ONTs vuelven a operar en tu red si la reparación es viable."),
    # variantes nuevas
    ("ONT-02", "Tus ONTs regresan a tu inventario desde nuestro laboratorio solo si la reparación es viable."),
    ("OLT-01", "Tus tarjetas vuelven a operar en tu OLT siempre y cuando la reparación sea viable."),
])
def test_guion13_el_complemento_corto_antes_de_la_condicion_pasa(code: str, frase: str) -> None:
    """r7v-guion-13: validate_script completo con las tres KB."""
    _pasa_todo(code, "solution", frase)


@pytest.mark.parametrize("code,frase,cita", [
    ("ONT-02", "Tus ONTs vuelven a operar en tu red cuando nos las mandas.", "«vuelven a operar»"),
    ("ONT-02", "Tus ONTs regresan a tu inventario en tu bodega siempre que las reparamos.",
     "«regresan a tu inventario»"),
    ("OLT-01", "Tus tarjetas vuelven a operar en tu OLT cuando la reparación termina.", "«vuelven a operar»"),
])
def test_guion13_con_complemento_la_condicion_que_no_es_de_viabilidad_no_matiza(code: str, frase: str,
                                                                                cita: str) -> None:
    """r7v-guion-13: controles dañinos (la condición sigue debiendo hablar de viabilidad)."""
    _rechaza_con_cita(code, "solution", frase, f"promesa de resultado {cita}")


# ================================================================== r7v-guion-04: sorpresa y negación retórica
@pytest.mark.parametrize("code,field,frase,cita", [
    # casos del hallazgo
    ("ONT-02", "solution", "Te sorprenderá saber cuántas de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
    ("ONT-02", "solution", "Te va a sorprender saber cuántas ONTs regresan a tu inventario con nosotros.",
     "«regresan a tu inventario»"),
    ("OLT-01", "solution", "Quedarás sorprendido de saber cuántas tarjetas vuelven a operar con nosotros.",
     "«vuelven a operar»"),
    ("ONT-02", "solution", "No te imaginas cuántas de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
    ("STB-03", "hook", "Te sorprenderá saber cuántos decodificadores regresan a tu inventario.",
     "«regresan a tu inventario»"),
    # variantes del veredicto
    ("ONT-02", "solution", "Ni te imaginas cuántas de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
    ("ONT-02", "solution", "Te alegrará saber cuántas de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
    ("ONT-02", "solution", "Te sorprenderá saber cuántas de tus ONTs vuelven a operar.", "«vuelven a operar»"),
    # variantes nuevas
    ("ONT-02", "solution", "No sabes cuántas de tus ONTs regresan a tu inventario.", "«regresan a tu inventario»"),
    ("ONT-02", "solution", "No vas a creer cuántas de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
    ("ONT-02", "solution", "Te sorprenderá saber cuáles de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
    ("ONT-02", "solution", "Te encantará saber qué ONTs regresan a tu inventario.", "«regresan a tu inventario»"),
    # el de la ronda 7 sigue igual
    ("ONT-02", "solution", "Te sorprenderá cuántas de tus ONTs regresan a tu inventario.",
     "«regresan a tu inventario»"),
])
def test_guion04_la_sorpresa_y_la_negacion_retorica_no_matizan(code: str, field: str, frase: str, cita: str) -> None:
    """r7v-guion-04: prometen una tasa alta aunque digan "saber cuántas" o "no" (las tres KB)."""
    _rechaza_con_cita(code, field, frase, f"promesa de resultado {cita}")


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "Te decimos cuántas de tus ONTs regresan a tu inventario.",
    "Con el diagnóstico sabrás cuántas de tus ONTs pueden regresar a tu inventario.",
    "Sabrás cuántas de tus ONTs regresan a tu inventario.",  # test_ronda7_s lo exige con "vuelven a operar"
    "No siempre regresan a tu inventario.",
    # variantes
    "Te decimos cuáles regresan a tu inventario y cuáles no.",
    "No te imaginas lo fácil que es enviarlas.",
    "Te sorprenderá lo fácil que es enviarlas.",
])
def test_guion04_la_pregunta_indirecta_neutra_y_la_negacion_siguen_pasando(frase: str) -> None:
    """r7v-guion-04: validate_script completo con las tres KB."""
    _pasa_todo("ONT-02", "solution", frase)


# ================================================================== r7v-guion-12: la respuesta y la condición afirmada
@pytest.mark.parametrize("frase", [
    # casos del hallazgo
    "Te decimos cuáles vuelven a operar: la gran mayoría.",
    "Tus tarjetas vuelven a operar solo si la reparación es viable, y la gran mayoría lo es.",
    "Tus tarjetas vuelven a operar siempre que tengan arreglo, y casi todas lo tienen.",
    "Tus tarjetas vuelven a operar cuando el diagnóstico lo confirma, que es casi siempre.",
    # variantes del veredicto
    "Tus tarjetas vuelven a operar solo si la reparación es viable, y lo es en la mayoría de los casos.",
    "Te decimos cuáles vuelven a operar: casi siempre son todas.",
    "Te decimos cuáles vuelven a operar: prácticamente todas.",
    # los que ya detenía el guardarraíl (ahora también el validador de anuncios)
    "Te decimos cuáles vuelven a operar: todas.",
    "Te decimos cuáles vuelven a operar: casi todas.",
    "Te decimos cuáles vuelven a operar: la mayoría.",
    "Tus tarjetas vuelven a operar solo si la reparación es viable, y casi siempre lo es.",
    # variantes nuevas
    "Te decimos cuáles vuelven a operar y son la gran mayoría.",
    "Si la reparación es viable, tus tarjetas vuelven a operar, y la gran mayoría lo es.",
    "Tus tarjetas vuelven a operar solo si tienen arreglo, o sea, casi siempre.",
    "Tus tarjetas vuelven a operar solo si tienen arreglo, lo que pasa la gran mayoría de las veces.",
])
def test_guion12_la_respuesta_o_la_condicion_afirmada_no_matizan(frase: str) -> None:
    """r7v-guion-12: el validador de anuncios nombra la promesa por su cuenta (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, "promesa de resultado «vuelven a operar»")


@pytest.mark.parametrize("frase", [
    # controles del hallazgo
    "Te decimos cuáles vuelven a operar.",
    "Tus tarjetas vuelven a operar solo si la reparación es viable.",
    "Tus tarjetas vuelven a operar solo si la reparación es viable, y te decimos cuáles lo son.",
    # variantes: la respuesta que repite el criterio no es una tasa
    "Te decimos cuáles vuelven a operar: las que tienen arreglo.",
    "Te decimos cuáles vuelven a operar: todas las que tengan arreglo.",
    "Te decimos cuáles vuelven a operar y cuáles no tienen reparación.",
    "Si la reparación es viable, tus tarjetas vuelven a operar.",
])
def test_guion12_la_pregunta_y_la_condicion_sin_respuesta_pasan(frase: str) -> None:
    """r7v-guion-12: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-06: la acreditación como sustantivo
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Contamos con autorización de Huawei para reparar tus tarjetas.", "«autorizacion de huawei»"),
    ("Tenemos la autorización del fabricante para reparar tus tarjetas.", "«autorizacion del fabricante»"),
    ("Contamos con el aval de Huawei para reparar tus tarjetas.", "«aval de huawei»"),
    ("Tenemos licencia de Huawei para reparar tus tarjetas.", "«licencia de huawei»"),
    # variantes del veredicto
    ("Contamos con la acreditación de Huawei para reparar tus tarjetas.", "«acreditacion de huawei»"),
    ("Técnicos capacitados por Huawei reparan tus tarjetas.", "«capacitados por huawei»"),
    # variantes nuevas
    ("Tenemos autorización oficial de ZTE para reparar tus tarjetas.", "«autorizacion oficial de zte»"),
    ("Contamos con la autorización de la marca para reparar tus tarjetas.", "«autorizacion de la marca»"),
])
def test_guion06_la_autorizacion_de_la_marca_es_acreditacion(frase: str, cita: str) -> None:
    """r7v-guion-06: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"acreditación {cita}")


def test_guion06_la_marca_de_la_kb_tambien_cuenta() -> None:
    """r7v-guion-06: una marca que solo está en la KB (no en la lista fija) también hace acreditación."""
    errores = ad_content_errors("Contamos con autorización de Acmetel para reparar tus tarjetas.", company=_EMPRESA,
                                brands=["Acmetel"])
    assert any("acreditación «autorizacion de acmetel»" in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    "Reparamos tus tarjetas solo con tu autorización.",  # control del hallazgo
    "Sin tu autorización no reparamos nada.",
    "Reparamos tus tarjetas Huawei solo con tu autorización.",
    "Con la autorización de tu encargado reparamos tus tarjetas.",
])
def test_guion06_la_autorizacion_del_prospecto_pasa(frase: str) -> None:
    """r7v-guion-06: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-07: "centro de servicio Huawei"
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Nuestro centro de servicio Huawei atiende tus tarjetas.", "«centro de servicio huawei»"),
    ("Nuestro centro de servicio especializado en Huawei atiende tus tarjetas.",
     "«centro de servicio especializado en huawei»"),
    # variantes
    ("Nuestro centro de servicio ZTE y Huawei atiende tus tarjetas.", "«centro de servicio zte»"),
    ("Nuestro centro de servicio dedicado a Huawei atiende tus tarjetas.", "«centro de servicio dedicado a huawei»"),
    # los de las rondas 6 y 7 siguen igual
    ("Nuestro centro de servicio de Huawei atiende tus tarjetas.", "«centro de servicio de huawei»"),
    ("Nuestro centro de servicio de ONT, OLT y STB Huawei atiende tu red.",
     "«centro de servicio de ont, olt y stb huawei»"),
])
def test_guion07_centro_de_servicio_con_la_marca_es_acreditacion(frase: str, cita: str) -> None:
    """r7v-guion-07: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"acreditación {cita}")


@pytest.mark.parametrize("frase", [
    "Nuestro centro de servicio de Vallejo atiende tus tarjetas Huawei.",  # control del hallazgo
    "Nuestro centro de servicio en Vallejo atiende tus tarjetas.",
    "Nuestro centro de servicio especializado en OLT atiende tus tarjetas Huawei.",
])
def test_guion07_centro_de_servicio_con_la_ubicacion_pasa(frase: str) -> None:
    """r7v-guion-07: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-08: "de primer nivel" con todo sustantivo
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Reparación de primer nivel para las tarjetas de tu OLT.", "«reparacion de primer nivel»"),
    ("Somos un servicio de primer nivel para tu OLT.", "«servicio de primer nivel»"),
    ("Técnicos de primer nivel revisan cada tarjeta.", "«tecnicos de primer nivel»"),
    ("Un servicio de excelencia para tu OLT.", "«servicio de excelencia»"),
    # variantes del veredicto
    ("Ofrecemos un servicio de primera para tu OLT.", "«servicio de primera»"),
    ("Servicio de primer nivel en reparación de tarjetas.", "«servicio de primer nivel»"),
    ("Un laboratorio de primera para tu OLT.", "«laboratorio de primera»"),
    # los de la ronda 7 siguen igual
    ("Un laboratorio de primer nivel para tu OLT.", "«laboratorio de primer nivel»"),
    ("Nuestro centro de servicio de primer nivel atiende tus OLT.", "«centro de servicio de primer nivel»"),
])
def test_guion08_de_primer_nivel_es_superlativo_con_cualquier_sustantivo(frase: str, cita: str) -> None:
    """r7v-guion-08: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"superlativo {cita}")


@pytest.mark.parametrize("frase", [
    "Conoce de primera mano cómo diagnosticamos tus tarjetas.",
    "Las fuentes de poder son de primera necesidad para tu OLT.",
    "Diagnosticamos la tarjeta de control de tu OLT y la reparamos a nivel componente.",
])
def test_guion08_de_primera_mano_no_es_elogio(frase: str) -> None:
    """r7v-guion-08: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-09: "el laboratorio de muchos ISPs"
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Somos el laboratorio de muchos ISPs de la región.", "cliente o testimonio «laboratorio de muchos isps»"),
    ("Somos el laboratorio de los ISPs de la región.", "cliente o testimonio «laboratorio de los isps»"),
    ("Somos el laboratorio de la industria para tus OLT.", "superlativo «el laboratorio de la industria»"),
    # variantes del veredicto
    ("Somos el taller de muchos operadores de la zona.", "cliente o testimonio «taller de muchos operadores»"),
    ("Somos el laboratorio de reparación de muchos ISPs.",
     "cliente o testimonio «laboratorio de reparacion de muchos isps»"),
    # variantes nuevas
    ("Somos la empresa de reparación de los operadores.",
     "cliente o testimonio «empresa de reparacion de los operadores»"),
    ("Somos el proveedor de varios ISPs de la región.", "cliente o testimonio «proveedor de varios isps»"),
    ("Somos el equipo de confianza de muchos ISPs.", "superlativo «equipo de confianza de muchos»"),
    # los de la ronda 7 siguen igual
    ("Somos el centro de servicio de muchos ISPs.", "cliente o testimonio «centro de servicio de muchos isps»"),
    ("Somos el laboratorio del sector para tus OLT.", "superlativo «el laboratorio del sector»"),
])
def test_guion09_el_laboratorio_de_muchos_isps_es_cliente_implicito(frase: str, cita: str) -> None:
    """r7v-guion-09: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, cita)


@pytest.mark.parametrize("code,frase", [
    ("OLT-01", "Somos el laboratorio de reparación de OLT de la Ciudad de México."),  # control del hallazgo
    ("OLT-01", "Somos un laboratorio de reparación para ISPs y operadores."),
    ("OLT-01", "Somos el laboratorio de la zona de Vallejo que repara tus tarjetas."),
    ("ONT-02", "Atendemos lotes de ISPs, cableras e integradores."),
])
def test_guion09_el_laboratorio_para_isps_pasa(code: str, frase: str) -> None:
    """r7v-guion-09: validate_script completo con las tres KB."""
    _pasa_todo(code, "solution", frase)


# ================================================================== r7v-guion-10: la elección de terceros, verbal
@pytest.mark.parametrize("frase,cita", [
    # casos del hallazgo
    ("Somos el laboratorio que prefieren los ISPs de la región.", "«laboratorio que prefieren los isps»"),
    ("Somos el laboratorio que eligen muchos ISPs.", "«laboratorio que eligen muchos isps»"),
    ("Muchos ISPs nos han elegido para reparar sus OLT.", "«nos han elegido»"),
    ("Muchos ISPs ya nos han confiado sus OLT.", "«nos han confiado»"),
    # variantes del veredicto
    ("Somos el laboratorio que recomiendan los operadores de la zona.",
     "«laboratorio que recomiendan los operadores»"),
    # variantes nuevas
    ("Somos el laboratorio que muchos ISPs eligen.", "«laboratorio que muchos isps eligen»"),
    ("Somos el taller que ya buscan los operadores.", "«taller que ya buscan los operadores»"),
    ("Somos a quienes eligen muchos ISPs.", "«somos a quienes eligen muchos isps»"),
    ("Muchos operadores nos han recomendado.", "«nos han recomendado»"),
    ("Somos el equipo que eligen muchos ISPs.", "«somos el equipo que eligen muchos isps»"),
    # los de rondas anteriores siguen igual
    ("Muchos operadores nos prefieren para reparar sus OLT.", "«nos prefieren»"),
])
def test_guion10_la_eleccion_de_terceros_en_forma_verbal_es_cliente(frase: str, cita: str) -> None:
    """r7v-guion-10: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"cliente o testimonio {cita}")


@pytest.mark.parametrize("frase", [
    "Reparamos las tarjetas que prefieren los ISPs de la región.",  # lo elegido son equipos
    "Reparamos los modelos que eligen muchos operadores.",
    "Reparamos los equipos que prefieren los ISPs.",
    "Tú eliges qué tarjetas nos mandas.",
    "Reparamos solo las tarjetas que nos confías.",
])
def test_guion10_la_eleccion_de_equipos_pasa(frase: str) -> None:
    """r7v-guion-10: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-11: "de cada ISP", "aquí", "en RAM"
@pytest.mark.parametrize("frase", [
    # casos del hallazgo
    "La reparación en Vallejo es la primera opción de cada ISP de la zona.",
    "Reparar en RAM es la primera opción de cualquier operador.",
    "Reparar aquí es la primera opción de cualquier ISP.",
    # variantes
    "La reparación es la primera opción de cada ISP de la zona.",
    "Reparar aquí es la primera opción.",
    "Reparar en RAM es la primera opción.",
    # los de la ronda 7 siguen igual
    "Reparar con RAM Electronics es la primera opción de cada ISP.",
    "Nuestro laboratorio suele ser la primera opción de los ISPs de la zona.",
])
def test_guion11_la_primera_opcion_de_terceros_o_de_la_empresa_es_superlativo(frase: str) -> None:
    """r7v-guion-11: en el bloque 2 de OLT-01 (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, "superlativo «primera opcion»")


@pytest.mark.parametrize("frase", [
    "Reparar puede ser la primera opción para tu OLT.",  # control del hallazgo
    "Reparar tus tarjetas debe ser la primera opción antes de comprar.",
    "La primera opción no tiene que ser comprar equipo nuevo.",
])
def test_guion11_la_primera_opcion_como_consejo_pasa(frase: str) -> None:
    """r7v-guion-11: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


# ================================================================== r7v-guion-05: la pregunta del avatar de usted
@pytest.mark.parametrize("pregunta", [
    # casos del hallazgo
    "¿Cómo puedo ayudarle con sus tarjetas?",
    "¿Qué puedo hacer por su red?",
    "¿Cómo puedo servirle?",
    "¿Cómo puedo echarte la mano?",
    "¿Cuándo puedo recibir sus equipos?",
    "¿Cómo puedo apoyar a su operación?",
    # variantes del veredicto
    "¿Cómo puedo ayudarles?",
    "¿Qué puedo ofrecerle?",
    # variantes nuevas
    "¿Cómo puedo ayudarlo?",
    "¿Cómo puedo echarle la mano con su OLT?",
    # los de la ronda 7 siguen igual
    "¿En qué puedo ayudarle?",
    "¿Cómo puedo ayudarte con tus tarjetas?",
])
def test_guion05_la_pregunta_del_avatar_de_usted_es_primera_persona(pregunta: str) -> None:
    """r7v-guion-05: en el CTA de OLT-01 (las tres KB), el validador cita «puedo»."""
    _rechaza_con_cita("OLT-01", "cta", pregunta + _CTA_USTED, f"{_PERSONA}, en nombre de la empresa (publicidad "
                      "veraz): «puedo»")


@pytest.mark.parametrize("field,texto", [
    ("cta", "¿Cómo puedo atender a tantos suscriptores con la OLT caída?" + _CTA_TU),  # control del hallazgo
    ("hook", "¿Qué puedo hacer con tantas tarjetas de OLT dañadas en la bodega?"),  # control del hallazgo
])
def test_guion05_la_voz_del_prospecto_sigue_pasando(field: str, texto: str) -> None:
    """r7v-guion-05: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", field, texto)


def test_guion05_la_voz_del_prospecto_en_ont02_sigue_pasando() -> None:
    """r7v-guion-05: el gancho de la ronda 6 con "¿Y ahora qué hago…?"."""
    _pasa_todo("ONT-02", "hook", "¿Y ahora qué hago con tantas ONTs dañadas en la bodega?")


# ================================================================== r7v-guion-14: la autorización del prospecto
@pytest.mark.parametrize("frase", [
    # casos del hallazgo
    "Reparamos lo que nos hayas autorizado en la cotización.",
    "Solo reparamos con tu orden de trabajo autorizada.",
    "Reparamos cada tarjeta una vez que la tengas autorizada.",
    # variantes del veredicto
    "Reparamos solo las tarjetas que autorices; nada se repara sin estar autorizado.",
    "Reparamos solo lo que tú hayas autorizado.",
    # variantes nuevas y los de la ronda 7
    "Reparamos con tu solicitud autorizada.",
    "Con la cotización autorizada, reparamos tus tarjetas.",
    "Reparamos solo lo autorizado en la cotización.",
])
def test_guion14_la_autorizacion_del_prospecto_pasa(frase: str) -> None:
    """r7v-guion-14: validate_script completo con las tres KB."""
    _pasa_todo("OLT-01", "solution", frase)


@pytest.mark.parametrize("frase,cita", [
    ("Cada reparación autorizada se hace a nivel componente.", "«autorizada»"),  # el objetivo de README-04
    ("Contamos con personal autorizado para reparar tus tarjetas.", "«autorizado»"),
    ("Estamos autorizados por Huawei para reparar tus tarjetas.", "«autorizados por»"),
    ("Contamos con una orden de trabajo autorizada por Huawei.", "«autorizada por»"),
    ("Somos un laboratorio autorizado.", "«autorizado»"),
])
def test_guion14_la_autorizacion_como_acreditacion_se_sigue_rechazando(frase: str, cita: str) -> None:
    """r7v-guion-14: controles dañinos (las tres KB)."""
    _rechaza_con_cita("OLT-01", "solution", frase, f"acreditación {cita}")


# ================================================================== r7v-readme-08 y r7v-readme-10: el README
def test_readme08_cuando_tienen_arreglo_lo_detiene_el_guardarrail() -> None:
    """r7v-readme-08: "… cuando tienen arreglo" pasa el validador de anuncios, pero el guardarraíl de salida (de otro
    grupo) lo rechaza; "… si tienen arreglo" pasa todo. El README debe citar la forma con "si"."""
    frase = "Tus tarjetas vuelven a operar cuando tienen arreglo."
    assert _ad(frase) == []
    for name in KBS:
        errores = _errores(name, "OLT-01", "solution", frase)
        assert _propios(errores) == [] and errores, name
    _pasa_todo("OLT-01", "solution", "Tus tarjetas vuelven a operar si tienen arreglo.")


@pytest.mark.parametrize("frase,matiza", [
    ("Te decimos cuántas vuelven a operar.", True),
    ("Te confirmamos cuántas vuelven a operar.", True),
    ("Te indicamos cuántas vuelven a operar.", True),
    ("Te diremos por escrito cuántas vuelven a operar.", True),
    ("Sabrás cuántas vuelven a operar.", True),
    ("Te mostramos cuántas vuelven a operar.", False),
    ("Verás cuántas vuelven a operar.", False),
    ("Te sorprenderá saber cuántas vuelven a operar.", False),
    ("No te imaginas cuántas vuelven a operar.", False),
])
def test_readme10_cuantas_solo_tras_un_verbo_de_informar_o_de_saber(frase: str, matiza: bool) -> None:
    """r7v-readme-10: la regla real que el README debe describir (ad_content_errors)."""
    assert (_ad(frase) == []) is matiza, _ad(frase)


# ================================================================== el prompt y las plantillas
def test_el_prompt_lleva_los_ejemplos_nuevos() -> None:
    """Ronda 8: el prompt nombra las formas nuevas que rechaza el validador."""
    for ejemplo in ("autorización o aval de la marca", "centro de servicio <marca>", "de primer nivel",
                    "de excelencia", "el laboratorio de muchos ISPs", "el laboratorio que prefieren los ISPs",
                    "nos han elegido", "¿cómo puedo ayudarle?"):
        assert ejemplo in SYSTEM, ejemplo


@pytest.mark.parametrize("name", list(KBS))
def test_las_plantillas_siguen_pasando(name: str) -> None:
    """Ronda 8: ninguna regla nueva o acotada rechaza las cinco plantillas (las tres KB)."""
    scripts = template_scripts(KBS[name])
    assert [s["campaign_code"] for s in scripts] == ["OLT-01", "ONT-02", "STB-03", "OLT-04", "ONT-05"]
    for s in scripts:
        assert validate_script(s, KBS[name], GUARDS[name]) == [], s["campaign_code"]
