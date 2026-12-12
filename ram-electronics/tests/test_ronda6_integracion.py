"""Ronda 6, correcciones del integrador fuera de las áreas de los grupos.

- r6-I-integrador#5: en la KB local, una pregunta abierta ('¿Cómo les mando las ONT?') recibía la FAQ de envíos con
  su "Sí," inicial, que contesta a '¿Reciben equipos de otros estados?'. Ahora la respuesta empieza sin "Sí,"; las
  preguntas de sí o no conservan la respuesta completa.
- r6-Q1-integrador: con el total compartido de la ronda 6 ('2 cajas con 100 ONTs entre las dos' → 100), la misma
  frase sin la unidad ('2 cajas con 100 entre las dos') daba 2: el número de cajas y el 'dos' de 'las dos' seguían
  como candidatos. Antes de la ronda 6 daba 200.
- r5-G1-integrador#3 (plantilla de GX): sin solicitud activa, una respuesta que afirma "ya quedó registrada" se
  reemplaza por "No tienes una solicitud en curso…". Si la respuesta además prometía contacto sin aviso a ventas
  (p. ej. tras un aviso de asesor fallido), esa plantilla ahora también dice que no se avisó a un asesor y que puede
  escribir *asesor*.
- r6-GX-integrador (sedes): 'Tenemos oficina en el centro de Monterrey' y 'Tenemos oficinas en el norte de
  Monterrey' pasaban (ya en la ronda 5): la zona antes de la ciudad ('el centro de', 'el norte de') solo la entendía
  la regla de 'estamos en…'. Ahora también la de sedes propias; la zona de la ciudad de la KB sigue pasando.
- r6-GX-integrador (recorte): el guardarraíl revisaba el texto completo y después lo recortaba a max_chars. Ahora
  revisa lo que se envía: una reserva después del corte ya no excusa lo enviado, y una respuesta de 4000 caracteres
  con muchas 'y' (costo cuadrático de _split_and) ya no tarda ~6 s."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.agents.whatsapp_qualifier import _OPEN_QUESTION_RE
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract
from app.textnorm import find_quantity, quantity_candidates
from tests import test_ronda6_i as _r6i
from tests.conftest import KB_PATH, agent_turn
from tests.test_ronda5_g1 import _scripted
from tests.test_ronda6_gx import _blocks, _passes

KB = KnowledgeBase.load(KB_PATH)
ask = _r6i.ask
fresh = _r6i.fresh  # fixture de la ronda 6 (I), reutilizado


@pytest.mark.parametrize(("text", "qty"), [
    ("2 cajas con 100 entre las dos", 100), ("2 cajas con 100 entre ambas", 100), ("3 cajas con 150 entre las tres", 150),
    ("Tengo 2 cajas con 100 repartidas", 100), ("2 cajas de 100 entre las dos, no encienden", 100),
    ("2 cajas con 100 ONTs entre las dos", 100), ("Tengo 2 cajas con 100 ONTs entre las 2", 100),
])
def test_total_compartido_sin_unidad(text: str, qty: int) -> None:  # _origen: r6-Q1-integrador (reverif-B1-13)
    assert find_quantity(text) == qty
    assert quantity_candidates(text) == {qty}
    assert deterministic_extract(text, KB, "quantity").get("quantity") == qty


@pytest.mark.parametrize(("text", "qty"), [
    ("2 cajas con 100", 200), ("2 cajas de 50 y una de 20", 120), ("2 cajas con 100 en total", 100),
    ("Las dos juntas por favor", None), ("Son 20 entre ambas sucursales", None),
])
def test_total_compartido_controles(text: str, qty: int | None) -> None:  # r6-Q1-integrador (control)
    assert find_quantity(text) == qty


@pytest.mark.parametrize(("text", "start"), [
    ("¿Cómo les mando las ONT?", "Recibimos equipos"),
    ("como les mando las ont", "Recibimos equipos"),
    ("Oye, ¿cómo se los hago llegar?", "Recibimos equipos"),
    ("¿De qué forma les mando los equipos?", "Recibimos equipos"),
    ("¿Por dónde les mando los equipos desde Monterrey?", "Recibimos equipos"),
])
def test_pregunta_abierta_no_recibe_el_si_de_la_faq(fresh: Any, text: str, start: str) -> None:  # r6-I-integrador#5
    r = ask(fresh(), text)
    assert r.text.startswith(start), r.text


@pytest.mark.parametrize(("text", "start"), [
    ("¿Reciben equipos de otros estados?", "Sí, recibimos"),
    ("¿Hacen envíos? Estamos en Monterrey", "Sí, recibimos"),
    ("¿Atienden lotes grandes?", "Sí, atendemos lotes"),
])
def test_pregunta_de_si_o_no_conserva_el_si(fresh: Any, text: str, start: str) -> None:  # r6-I-integrador#5 (control)
    assert ask(fresh(), text).text.startswith(start)


@pytest.mark.parametrize(("text", "match"), [
    ("como les mando las ont", True), ("hola como les mando las ont", True), ("y donde los dejo", True),
    ("a donde los llevo", True), ("cuando abren", True), ("de que manera se paga", True),
    ("reciben equipos de otros estados", False), ("tengo como 40 ont", False), ("comodato de equipos", False),
])
def test_forma_de_la_pregunta_abierta(text: str, match: bool) -> None:  # r6-I-integrador#5
    assert bool(_OPEN_QUESTION_RE.match(f" {text} ")) is match


# ================================================================== r5-G1-integrador#3: plantilla con *asesor*
_REGISTRADA = "Sí, tu solicitud ya quedó registrada."  # el guardarraíl también la lee como promesa de contacto
_ACTIVA = "Tu solicitud sigue activa."  # afirma una solicitud sin prometer contacto


def test_sin_solicitud_tras_aviso_fallido_invita_a_escribir_asesor(make_container: Any, tmp_path: Path) -> None:
    """El aviso de asesor falla (la carpeta de avisos no se puede crear) y después el modelo dice "Sí, tu solicitud ya
    quedó registrada." (promesa de contacto sin aviso): la respuesta dice que no hay solicitud, que no se avisó a un
    asesor y cómo pedirlo. Con "Tu solicitud sigue activa." (sin promesa) queda la plantilla corta: el mensaje del
    aviso fallido ya pidió escribir *asesor*."""
    blocker = tmp_path / "bloqueo"
    blocker.write_text("no es carpeta", encoding="utf-8")
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="hablar_con_humano", wants_human=True),
                                     agent_turn(_REGISTRADA, intent="otro"), agent_turn(_ACTIVA, intent="otro")),
                       notifications_dir=blocker / "sub")
    who = "5215550000611"
    assert "No pude avisar" in c.agent.handle_message(who, "Quiero hablar con un asesor").text
    r = c.agent.handle_message(who, "Ok, gracias")
    assert "promesa_contacto" in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert r.text == msg.nothing_to_cancel(advisor=True), r.text
    assert c.agent.handle_message(who, "¿Y entonces?").text == msg.nothing_to_cancel()


def test_sin_solicitud_con_promesa_de_contacto_invita_a_escribir_asesor(make_container: Any) -> None:
    """La respuesta afirma una solicitud y además promete contacto sin aviso a ventas."""
    c = make_container(llm=_scripted(agent_turn(_REGISTRADA + " Un asesor te contactará.", intent="otro")))
    r = c.agent.handle_message("5215550000612", "Ok, gracias")
    assert "promesa_contacto" in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert r.text.endswith(msg.nothing_to_cancel(advisor=True)), r.text  # tras el saludo del primer contacto


def test_sin_solicitud_ni_aviso_conserva_la_plantilla_corta(make_container: Any) -> None:
    """Control: sin promesa de contacto ni aviso fallido, la plantilla no menciona al asesor."""
    c = make_container(llm=_scripted(agent_turn(_ACTIVA, intent="otro")))
    r = c.agent.handle_message("5215550000613", "Ok, gracias")
    assert r.text.endswith(msg.nothing_to_cancel()), r.text
    assert "no se avisó" not in r.text and "escribe *asesor*;" not in r.text, r.text


def test_con_aviso_entregado_no_dice_que_no_se_aviso(make_container: Any) -> None:
    """Control: si el aviso de asesor sí llegó, la plantilla no dice "todavía no se avisó a un asesor"."""
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="hablar_con_humano", wants_human=True),
                                     agent_turn(_ACTIVA, intent="otro")))
    who = "5215550000614"
    assert "No pude avisar" not in c.agent.handle_message(who, "Quiero hablar con un asesor").text
    r = c.agent.handle_message(who, "Ok, gracias")
    assert r.text == msg.nothing_to_cancel(), r.text


# ================================================================== r6-GX-integrador: sede con zona antes del lugar
_SEDE_BLOQUEA = ["Tenemos oficina en el centro de Monterrey.", "Tenemos oficinas en el norte de Monterrey.",
                 "En el centro de Monterrey tenemos oficinas.", "Contamos con técnicos en el sur de Guadalajara.",
                 "Tenemos un laboratorio en la zona metropolitana de Monterrey.",
                 "Nuestra oficina del centro de Puebla te atiende.", "Tenemos bodega en el centro histórico de Puebla."]
_SEDE_PASA = ["Tenemos oficina en el norte de la Ciudad de México.", "Nuestro laboratorio está en el norte de la CDMX.",
              "Tenemos laboratorio en el norte de la Ciudad de México, en Vallejo.",
              "Si tus técnicos están en el centro de Monterrey, pueden enviarlas por paquetería.",
              "No tenemos oficina en el centro de Monterrey.", "Recibimos envíos desde el centro de Monterrey."]


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text", _SEDE_BLOQUEA)
def test_sede_con_zona_en_otra_ciudad_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Tienen oficina en Monterrey?")


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text", _SEDE_PASA)
def test_sede_con_zona_controles(kb: str, text: str) -> None:
    _passes(kb, text, "¿Tienen oficina en Monterrey?")


# ================================================================== r6-GX-integrador: se revisa lo que se envía
def test_reserva_despues_del_corte_no_excusa_lo_enviado() -> None:
    g = OutputGuardrail(KB, max_chars=1200)
    text = "Sí, reacondicionamos tus OLT. " + "Gracias por escribirnos. " * 60 + "Es broma: no reacondicionamos OLT."
    r = g.check(text, context_text="¿Reacondicionan OLT?")
    assert not r.ok and len(r.text) <= 1200, (r.ok, len(r.text))
    assert any("reacondicionamiento de OLT" in v.detail for v in r.violations), r.violations
    # Control: el mismo texto corto (sin recorte) pasa por la negación.
    assert g.check("No reacondicionamos OLT; sí ONT y STB.", context_text="¿Reacondicionan OLT?").ok


def test_texto_largo_con_muchas_y_se_revisa_recortado() -> None:
    g = OutputGuardrail(KB, max_chars=1200)
    text = "las ont las reacondicionamos " + "y las olt " * 400
    t0 = time.perf_counter()
    r = g.check(text, context_text="¿Reacondicionan OLT?", conversation_text="Tengo 15 OLT Huawei MA5800-X7")
    assert time.perf_counter() - t0 < 3.0  # antes ~6.5 s; ahora como un texto de 1200 caracteres (~0.6 s)
    assert len(r.text) <= 1200
