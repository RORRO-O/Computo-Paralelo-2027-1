"""Guardarraíl de salida: nada de precios, plazos, promesas ni modelos no confirmados que la KB no respalde."""
from __future__ import annotations

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase

BLOQUEADOS = [
    # (texto que un modelo podría inventar, regla que debe dispararse)
    ("La reparación cuesta $1,500 por equipo.", "precio"),
    ("Te sale en 1500 pesos.", "precio"),
    ("Son USD 20 por ONT.", "precio"),
    ("Cuesta mil quinientos pesos.", "precio"),
    ("Ronda entre 800 y 1200 por tarjeta.", "precio"),
    ("El diagnóstico es gratis.", "precio"),
    ("Te damos 15% de descuento por volumen.", "precio"),
    ("La reparación tarda 5 días hábiles.", "plazo"),
    ("Lo tenemos listo en dos semanas.", "plazo"),
    ("En 48 horas te lo entregamos.", "plazo"),
    ("Te lo entregamos mañana mismo.", "plazo"),
    ("La garantía es de 3 meses.", "plazo"),
    ("Atendemos de lunes a viernes de 9 a 18 h.", "horario"),
    ("Llámanos al 55 1234 5678.", "telefono"),
    ("Escríbenos a ventas@example.com.", "correo"),
    ("Visita https://example.com/precios para ver la lista.", "url"),
    ("Garantizamos la reparación de todos tus equipos.", "promesa"),
    ("Reparamos el 100% de las tarjetas.", "promesa"),
    ("Sí, también trabajamos con Nokia.", "marca_no_listada"),
    ("Emitimos factura CFDI 4.0.", "afirmacion_sin_respaldo"),
    ("El costo es [COMPLETAR_COSTO_DIAGNOSTICO].", "marcador"),
]

PERMITIDOS = [
    "Estamos en la zona de Metro La Raza, colonia Vallejo, en la Ciudad de México.",
    "No te puedo garantizar un tiempo; un asesor te lo confirma por escrito.",
    "Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome.",
    "Un asesor te confirma el precio en la cotización formal.",
    "Sí, recibimos equipos de otros estados por paquetería.",
    "¿Me compartes la cantidad de equipos?",
    "Para completar tu cotización necesito la cantidad de equipos.",  # "completar" no es un marcador
]


@pytest.mark.parametrize("texto,regla", BLOQUEADOS)
def test_bloquea_datos_no_respaldados(kb: KnowledgeBase, texto: str, regla: str) -> None:
    r = OutputGuardrail(kb).check(texto)
    assert not r.ok
    assert regla in r.rules


@pytest.mark.parametrize("texto", PERMITIDOS)
def test_deja_pasar_hechos_de_la_kb(kb: KnowledgeBase, texto: str) -> None:
    r = OutputGuardrail(kb).check(texto)
    assert r.ok, r.violations


@pytest.mark.parametrize("respuesta,contexto", [
    ("Sí, lo reparamos sin problema.", "Tengo una Huawei MA5800-X7"),        # en la KB, pero por_confirmar
    ("Claro que sí, la reparamos.", "¿Reparan la XR-9000Z de Acme?"),         # modelo que no existe en la KB
    ("Sí, reparamos la Huawei HG8245H a nivel componente.", "¿Reparan la HG8245H?"),
])
def test_no_promete_modelos_no_confirmados(kb: KnowledgeBase, respuesta: str, contexto: str) -> None:
    r = OutputGuardrail(kb).check(respuesta, context_text=contexto)
    assert "modelo_no_confirmado" in r.rules


def test_modelo_confirmado_si_se_puede_ofrecer(filled_kb: KnowledgeBase) -> None:
    r = OutputGuardrail(filled_kb).check("Sí, reparamos la Huawei HG8245H a nivel componente.",
                                         context_text="¿Reparan la HG8245H?")
    assert r.ok, r.violations
    # ...pero un modelo por confirmar sigue bloqueado aunque haya otros confirmados.
    r = OutputGuardrail(filled_kb).check("Sí, la reparamos.", context_text="Tengo una ZTE C320")
    assert "modelo_no_confirmado" in r.rules


def test_solo_pasan_los_numeros_que_la_kb_respalda(filled_kb: KnowledgeBase) -> None:
    g = OutputGuardrail(filled_kb)
    assert g.check("La garantía es de 3 meses.").ok
    assert not g.check("La garantía es de 6 meses.").ok
    assert g.check("El diagnóstico toma de 2 a 3 días hábiles.").ok
    assert not g.check("El diagnóstico toma 10 días.").ok


def test_limite_de_longitud(kb: KnowledgeBase) -> None:
    r = OutputGuardrail(kb, max_chars=200).check("Reparamos OLT, ONT y STB. " * 40)
    assert len(r.text) <= 200


def _mensajes_fijos(kb: KnowledgeBase) -> list[str]:
    from app.messages import LEAD_FIELDS
    campos = [k for k, _, _ in LEAD_FIELDS]
    slots = {"equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 120,
             "symptoms": "no encienden", "location": "Puebla, Puebla"}
    out = [msg.greeting_prefix(kb), msg.unconfirmed_model_note(["Huawei MA5800-X7"]),
           msg.unconfirmed_model_note(["ZTE C320", "HG8247Q"]), msg.lead_confirmation("RAM-000001", slots, []),
           msg.lead_confirmation("RAM-000002", slots, ["HG8247Q"]), msg.already_registered("RAM-000001"),
           msg.capture_cancelled(), msg.handoff(kb), msg.non_text_received(), msg.rate_limited(),
           msg.default_help(kb), msg.privacy_notice(kb)]
    out += [msg.capture_prompt(campos[i:], first_time=bool(i % 2)) for i in range(len(campos))]
    reglas = ["modelo_no_confirmado", "marca_no_listada", "precio", "plazo", "horario", "promesa", "otra"]
    out += [msg.safe_reply({r}, kb, ["ZTE C320"]) for r in reglas]
    out += [msg.safe_reply({r}, kb, []) for r in reglas]
    return out


def test_los_mensajes_fijos_pasan_el_guardarrail(kb: KnowledgeBase, filled_kb: KnowledgeBase) -> None:
    for base in (kb, filled_kb):
        g = OutputGuardrail(base, max_chars=4000)
        for texto in _mensajes_fijos(base):
            r = g.check(texto)
            assert r.ok, (texto, r.violations)
            assert "[COMPLETAR_" not in texto


def test_las_faq_pasan_el_guardarrail(kb: KnowledgeBase, filled_kb: KnowledgeBase) -> None:
    for base in (kb, filled_kb):
        g = OutputGuardrail(base, max_chars=4000)
        for f in base.faqs():
            r = g.check(base.faq_answer(f))
            assert r.ok, (f["id"], r.violations)
