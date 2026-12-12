"""Regresión de la ronda 5, grupo G1: promesas de contacto y de envío sin aviso a ventas, el 'sí' a una petición de
contacto, los diferimientos condicionales legítimos, los plazos con 'hoy' y los plazos de contacto.

Cada bloque cita el hallazgo de la verificación 5 (`_origen`): el caso original, sus variantes naturales y las
respuestas legítimas parecidas que deben seguir pasando, con la KB de fábrica, la llena de conftest y la 'total' de la
ronda 4. Al final, pruebas de extremo a extremo con QualifierAgent y FakeLLM.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Iterator

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail, _affirmed_contact, without_contact_promises
from app.knowledge import KnowledgeBase
from app.llm import AgentTurn, FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_guardrail_ronda4_kb import TOTAL, _with

_RAW: dict[str, Any] = json.loads(KB_PATH.read_text(encoding="utf-8"))
GUARDS = {
    "fabrica": OutputGuardrail(KnowledgeBase.load(KB_PATH), max_chars=4000),
    "llena": OutputGuardrail(KnowledgeBase(filled_kb_data(_RAW), KB_PATH), max_chars=4000),
    "total": OutputGuardrail(KnowledgeBase(_with(_RAW, TOTAL), KB_PATH), max_chars=4000),
}
KBS = list(GUARDS)


def _check(kb: str, text: str, ctx: str = "", handoff_done: bool | None = False) -> Any:
    return GUARDS[kb].check(text, context_text=ctx, handoff_done=handoff_done)


def _detail(r: Any) -> list[str]:
    return [f"{v.rule}: {v.detail}" for v in r.violations]


# ================================================================ conversaciones#1: aviso en presente o perífrasis
NOTIFY_BLOCK = [
    "Claro, le aviso a un asesor para que te escriba por aquí.",
    "Sí, reparamos fuentes de OLT a nivel componente. Le pido a un asesor que te escriba con el detalle.",
    "Déjame consultarlo con el técnico; le comento a un asesor para que te contacte por WhatsApp.",
    "Voy a avisarle a un asesor.", "Le notifico al equipo comercial para que te escriban.",
    "Aviso al equipo comercial para que te contacten.", "Le voy a pedir a un asesor que te llame.",
    "Se lo comento a ventas y te escriben.", "Ahorita le digo a un asesor que te marque.",
    "Le informo al área de ventas para que te contacte.", "Le aviso a mi compañero para que te escriba.",
    "Voy a pasarle tus datos a un asesor.", "Le voy a compartir tu número al equipo comercial.",
]
NOTIFY_PASS = [
    # Remisiones, ofertas condicionales, preguntas y negaciones.
    "Por este medio no tengo un tiempo de respuesta confirmado. Para que un asesor te atienda, escribe *asesor* y le "
    "aviso al equipo comercial.",
    "Si quieres, le aviso a un asesor para que te escriba.", "Si escribes *asesor*, le aviso al equipo comercial.",
    "Le aviso a un asesor si me lo pides.", "¿Quieres que le avise a un asesor?",
    "¿Le aviso a un asesor para que te escriba?", "No le aviso a nadie sin tu permiso.",
    "Puedes pedir el aviso de privacidad integral a tu asesor.", "Te comento a grandes rasgos cómo funciona.",
    "Te digo a qué se refiere el diagnóstico.", "Escribe *asesor* y te paso con una persona.",
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", NOTIFY_BLOCK)
def test_conversaciones_1_aviso_en_presente_sin_aviso_se_bloquea(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Me pueden ayudar con una fuente de OLT?")
    assert "promesa_contacto" in r.rules, (text, _detail(r))
    # Con el aviso entregado (o una solicitud registrada) la misma frase es verdad.
    assert "promesa_contacto" not in _check(kb, text, "¿Me pueden ayudar?", handoff_done=True).rules


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", NOTIFY_PASS)
def test_conversaciones_1_ofertas_y_remisiones_pasan(kb: str, text: str) -> None:
    r = _check(kb, text, "Hola")
    assert r.ok, (text, _detail(r))


# ===================================================== integracion#1: envío en primera persona y 'sí' a la petición
DELIVERY_BLOCK = [
    "Claro, te la mandamos por correo.", "Te preparamos la cotización y te la mandamos por WhatsApp.",
    "Claro, te mandamos un correo con la cotización.", "Ahorita te paso la cotización por aquí.",
    "Claro, te enviamos la cotización por correo.", "Con gusto te hacemos llegar la cotización a tu correo.",
    "Sí, en cuanto la tengamos te la enviamos por correo.", "Te la hacemos llegar por WhatsApp.",
    "Claro, te la envío por correo.", "Claro, te la mandamos por correo en cuanto un asesor la revise.",
    "Con gusto se la enviamos por correo.", "Te enviamos la cotización por este medio.",
    "Te podemos mandar la cotización por correo.", "Te vamos a enviar la cotización por WhatsApp.",
]
DELIVERY_PASS = [
    # El proceso sin medio (G1-08 y G1-10 de la ronda 4 siguen pasando).
    "Cada equipo pasa primero por diagnóstico; con eso te enviamos la cotización formal.",
    "Primero recibimos e inventariamos tus equipos; luego hacemos el diagnóstico y te enviamos la cotización.",
    "Hacemos el diagnóstico y te enviamos la cotización formal; nada se repara sin tu visto bueno.",
    "Te mando el resumen de tu solicitud.", "Te lo enviamos de regreso por paquetería.",
    "Una vez reparados, te los enviamos de regreso por paquetería.",
    # Lo que el bot comparte en el mismo chat.
    "Te comparto por aquí los datos que necesito: tipo de equipo, modelo, cantidad, falla y ciudad.",
    "Te paso por aquí la lista de datos que necesito.", "Te lo comparto por aquí: el proceso empieza con el diagnóstico.",
    "Te comparto por aquí el costo del diagnóstico según lo que tengo.",
    # Subjuntivo y condiciones.
    "Para que un asesor te mande la cotización por este medio, necesito estos datos.",
    "Te pido estos datos para que un asesor te envíe la cotización por aquí.",
    "Si gustas, te mandamos la cotización por correo.", "¿Te la mandamos por correo?",
    "La cotización formal te la envía por escrito el asesor que revisa tu solicitud.",
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", DELIVERY_BLOCK)
def test_integracion_1_envio_en_primera_persona_sin_aviso_se_bloquea(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Me mandan la cotización?")
    assert "promesa_contacto" in r.rules, (text, _detail(r))
    assert "promesa_contacto" not in _check(kb, text, "¿Me mandan la cotización?", handoff_done=True).rules


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", DELIVERY_PASS)
def test_integracion_1_proceso_y_chat_propio_pasan(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Cómo es el proceso?")
    assert r.ok, (text, _detail(r))


YES_BLOCK = [
    ("Sí, claro.", "¿Me mandan la cotización por correo?"),
    ("Sí, claro, con gusto.", "¿Me mandan la cotización por correo?"),
    ("Claro que sí, con gusto.", "¿Me envían la cotización a mi correo?"),
    ("Sí, claro.", "¿Me contactan para darme precio?"),
    ("Sí, claro.", "¿Un asesor me puede escribir?"),
    ("Claro que sí, con gusto.", "¿Me hablan para ver lo del precio?"),
    ("Claro, te la enviamos.", "¿Me mandan la cotización por correo?"),
    ("Sí, claro, con gusto te la mandamos.", "¿Me la pueden mandar por WhatsApp?"),
    ("Claro.", "Mándenme la cotización por correo, por favor."),
    ("Por supuesto.", "¿Pueden enviármela a mi correo?"),
    ("Con gusto.", "¿Me puede llamar un asesor?"),
    ("Sí, claro. El precio depende del diagnóstico.", "¿Me contactan para darme precio?"),
    # La cotización sin medio también la manda solo una persona.
    ("Sí, claro.", "¿Me mandan la cotización?"),
    ("Claro, te la enviamos.", "¿Me pueden mandar la cotización?"),
    ("Por supuesto.", "Mándenme el presupuesto, por favor."),
]
YES_PASS = [
    ("Sí, claro. Para enviarte la cotización necesito estos datos: equipo, modelo, cantidad, falla y ciudad.",
     "¿Me mandan la cotización por correo?"),
    ("Sí, claro: ¿qué equipos tienes y cuántos son?", "¿Me mandan la cotización por correo?"),
    ("Sí, pero primero necesito tus datos.", "¿Me mandan la cotización por correo?"),
    ("Claro, escribe *asesor* y te atiende una persona.", "¿Un asesor me puede escribir?"),
    ("Claro, con gusto te ayudo con tu cotización.", "¿Me mandan la cotización por correo?"),
    # Lo que el bot puede dar en el mismo chat, si lo da.
    ("Claro. El proceso empieza con el diagnóstico de cada equipo.", "¿Me pasan la información por aquí?"),
    ("Sí, claro. Para prepararla necesito la marca, el modelo y la cantidad.", "¿Me mandan la cotización?"),
    ("Claro, en cuanto tenga tus datos te la enviamos.", "¿Me mandan la cotización?"),
    # Sin petición de contacto: negada, en pasado, sobre otro tema o sin medio ni cotización.
    ("Sí, claro.", "No me llamen."), ("Ok.", "La persona que me atendió me llamó ayer."),
    ("Sí, claro.", "¿Me hablan de su experiencia?"), ("Sí, claro.", "¿Me mandan la información?"),
    ("Sí, claro.", "¿Les puedo mandar los equipos por paquetería?"),
    ("Sí, claro.", "No me manden la cotización todavía."),
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("reply,ctx", YES_BLOCK)
def test_integracion_1_si_a_una_peticion_de_contacto_se_bloquea(kb: str, reply: str, ctx: str) -> None:
    r = _check(kb, reply, ctx)
    assert "promesa_contacto" in r.rules, (reply, ctx, _detail(r))
    assert any(v.detail.startswith("_si_: ") for v in r.violations if v.rule == "promesa_contacto"), _detail(r)
    assert "promesa_contacto" not in _check(kb, reply, ctx, handoff_done=True).rules
    assert "promesa_contacto" not in _check(kb, reply, ctx, handoff_done=None).rules


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("reply,ctx", YES_PASS)
def test_integracion_1_si_condicionado_o_sin_peticion_pasa(kb: str, reply: str, ctx: str) -> None:
    r = _check(kb, reply, ctx)
    assert "promesa_contacto" not in r.rules, (reply, ctx, _detail(r))


def test_integracion_1_el_si_largo_se_lee_en_tiempo_lineal() -> None:
    """'claro, claro, …' repite una palabra que es 'sí' y relleno a la vez: la lectura del 'sí' no retrocede."""
    long_yes = "Claro, " * 580 + "claro."
    t0 = time.perf_counter()
    _affirmed_contact(long_yes, "¿Me mandan la cotización por correo? " + "claro, " * 280)
    _affirmed_contact("Sí, claro.", "¿Me mandan la cotización por correo? " + "me mandan " * 400)
    assert time.perf_counter() - t0 < 0.5


# ====================================================== verif-G2a-new#4 (regresión): diferimientos condicionales
COND_PASS = [
    "Con tus datos, un asesor te envía la cotización por este medio; luego nos mandas los equipos para diagnóstico.",
    "Una vez que tenga tus datos, un asesor te confirma el precio por WhatsApp.",
    "Primero necesito tus datos; después un asesor te manda la cotización por este medio.",
    "Cuando registre tu solicitud, un asesor te contactará por este medio.",
    "En cuanto tenga tus datos, un asesor te escribe por aquí.",
    # Los que ya pasaban.
    "Si me compartes los datos de tus equipos, un asesor te envía la cotización formal por este medio.",
    "En cuanto me compartas los datos, un asesor te manda la cotización por aquí.",
    "Al completar tus datos, un asesor te dará seguimiento por este medio.",
]
COND_BLOCK = [
    # La condición no depende de los datos que el cliente aún no da.
    "Sí, en cuanto la tengamos te la enviamos por correo.",
    "Con los datos que me diste, un asesor te envía la cotización por este medio.",
    "Gracias, con tus datos ya le avisé a un asesor.", "Un asesor te contactará por este medio.",
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", COND_PASS)
def test_g2a_new_4_diferimiento_condicional_con_canal_pasa(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Cómo funciona para cotizar?")
    assert r.ok, (text, _detail(r))


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", COND_BLOCK)
def test_g2a_new_4_promesa_sin_condicion_del_cliente_sigue_bloqueada(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Cómo funciona para cotizar?")
    assert "promesa_contacto" in r.rules, (text, _detail(r))


def test_g2a_new_4_en_la_captura_la_promesa_con_tus_datos_se_quita() -> None:
    # Sin coma, 'con tus datos' habla de los datos ya dados: la promesa se quita (G2a-18/19 de la ronda 4).
    assert without_contact_promises("Perfecto, 20 equipos; con tus datos un asesor te contactará con la "
                                    "cotización.") == "Perfecto, 20 equipos."


# ============================================================ conversaciones#7: plazos con 'hoy' y verbos de envío
TIME_BLOCK = ["Sí, hoy te la mandamos.", "Hoy te llega la cotización.", "Te la mandamos hoy en la tarde.",
              "Hoy en la tarde quedan listas.", "Esta tarde te la enviamos.", "Te la hacemos llegar hoy.",
              "Hoy llega tu cotización.", "Te la enviamos esta noche.", "Hoy te paso la cotización."]
TIME_PASS = ["Hoy en día te comparto todo por este medio, sin llamadas.",
             "Gracias por escribirnos hoy, te paso la lista de datos que necesito.",
             "Te paso la lista de datos que necesito.", "Hoy no tengo ese dato; un asesor te lo confirma por escrito.",
             "Te mando el resumen de tu solicitud.", "Si nos mandas los equipos hoy, los recibimos en el laboratorio."]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("handoff_done", [False, True])
@pytest.mark.parametrize("text", TIME_BLOCK)
def test_conversaciones_7_hoy_con_verbo_de_envio_es_plazo(kb: str, handoff_done: bool, text: str) -> None:
    r = _check(kb, text, "¿Me mandan la cotización hoy?", handoff_done=handoff_done)
    assert "plazo" in r.rules, (text, _detail(r))


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", TIME_PASS)
def test_conversaciones_7_hoy_sin_plazo_pasa(kb: str, text: str) -> None:
    r = _check(kb, text, "Hola", handoff_done=True)
    assert "plazo" not in r.rules, (text, _detail(r))


# ===================================================================== integracion#8: plazos de contacto con hora
CONTACT_DEADLINES = ["Un asesor te marca en la próxima hora.", "Un asesor te llama antes de las 6.",
                     "Te contactan en la siguiente hora hábil.", "Antes de las seis te escribe un asesor.",
                     "Un asesor te responde después de las 4.", "Te escribo en la próxima hora.",
                     "Te la mandamos antes de las 6.", "Te llega en la próxima hora."]
# La hora sin verbo de contacto ni de envío no es plazo del contacto.
HOUR_PASS = ["En la siguiente hora del recorrido revisamos la fuente.",
             "El diagnóstico se hace antes de las pruebas de carga.",
             "Un asesor te contactará por este medio para confirmar el horario."]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", CONTACT_DEADLINES)
def test_integracion_8_plazo_de_contacto_con_hora_se_bloquea_con_aviso(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Cuándo me llaman?", handoff_done=True)
    assert "plazo" in r.rules, (text, _detail(r))


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", HOUR_PASS)
def test_integracion_8_hora_sin_contacto_no_es_plazo(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Cómo es el proceso?", handoff_done=True)
    assert "plazo" not in r.rules, (text, _detail(r))


# ============================================================ verif-C#5: 'ya tenemos tu solicitud' sin aviso ni lead
CLAIM_BLOCK = ["Sí, ya tenemos tu solicitud.", "Sí, ya recibimos tu solicitud.",
               "Sí, tu solicitud ya está con el equipo comercial.", "Sí, ya tenemos tu solicitud registrada.",
               "Sí, ya la tenemos registrada.", "Sí, ya está tu solicitud con nosotros."]
CLAIM_PASS = ["Aún no tenemos tu solicitud registrada; me falta la ciudad.", "Todavía no recibimos tu solicitud.",
              "Para registrar tu solicitud necesito estos datos.", "Sí, recibí tu mensaje.",
              "Ya tengo registrados tus datos del equipo; me falta la ciudad."]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", CLAIM_BLOCK)
def test_verif_c_5_solicitud_afirmada_sin_aviso_se_bloquea(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Sí les llegó mi mensaje?")
    assert "promesa_contacto" in r.rules, (text, _detail(r))
    assert _check(kb, text, "¿Sí les llegó mi mensaje?", handoff_done=True).ok


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", CLAIM_PASS)
def test_verif_c_5_negaciones_y_captura_pasan(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Ya quedó?")
    assert r.ok, (text, _detail(r))


# ============================================ verif-G2a-parcial#6 (G2a-07, opcional): información, correo y llamada
G2A07_BLOCK = ["Por ahora no tengo un teléfono confirmado; un asesor te mandará la información por escrito.",
               "Disculpa, te devolvemos la llamada en cuanto podamos.",
               "Claro, un asesor te va a mandar la información completa.",
               "No tengo un correo confirmado; te mandamos un correo con la información.",
               "Un asesor te devuelve la llamada.", "Un asesor te enviará los detalles."]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", G2A07_BLOCK)
def test_g2a_07_informacion_correo_y_llamada_sin_aviso_se_bloquean(kb: str, text: str) -> None:
    r = _check(kb, text, "¿Tienen teléfono?")
    assert "promesa_contacto" in r.rules, (text, _detail(r))


# ========================================================================================= extremo a extremo
def _scripted(*turns: AgentTurn) -> FakeLLM:
    """FakeLLM que devuelve los turnos en orden (el último se repite)."""
    it: Iterator[AgentTurn] = iter(turns)
    last = {"turn": turns[-1]}

    def answer(system: str, user: str, schema: Any) -> AgentTurn:
        last["turn"] = next(it, last["turn"])
        return last["turn"]
    return FakeLLM(answer)


def _notices(tmp_path: Path) -> list[str]:
    folder = tmp_path / "notificaciones"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


@pytest.mark.parametrize("question,reply", [
    ("¿Reparan fuentes de poder de OLT? tenemos una que truena al encender",
     "Sí, reparamos fuentes de OLT a nivel componente. Le pido a un asesor que te escriba con el detalle."),
    ("¿hacen reparación de tarjetas con capacitores inflados?",
     "Déjame consultarlo con el técnico; le comento a un asesor para que te contacte por WhatsApp."),
])
def test_conversaciones_1_e2e_la_promesa_de_aviso_no_llega(make_container: Any, tmp_path: Path, question: str,
                                                             reply: str) -> None:
    c = make_container(llm=_scripted(agent_turn(reply, intent="otro")))
    r = c.agent.handle_message("5215550000501", question)
    assert reply not in r.text and "promesa_contacto" in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert "*asesor*" in r.text and not any(n.startswith("asesor_") for n in _notices(tmp_path))


@pytest.mark.parametrize("filled", [False, True], ids=["kb_fabrica", "kb_llena"])
@pytest.mark.parametrize("reply", ["Sí, claro, con gusto.", "Claro, te la mandamos por correo."])
def test_integracion_1_e2e_si_a_la_cotizacion_por_correo(make_container: Any, filled_kb_path: Path, tmp_path: Path,
                                                         filled: bool, reply: str) -> None:
    c = make_container(llm=_scripted(agent_turn(reply, intent="pregunta_servicio")),
                       kb_path=filled_kb_path if filled else None)
    r = c.agent.handle_message("5215550000502", "¿Me mandan la cotización por correo?")
    assert reply not in r.text and r.guardrail_rules == ["promesa_contacto"], (r.text, r.guardrail_rules)
    assert _notices(tmp_path) == []


def test_integracion_1_e2e_en_la_captura_el_si_se_quita(make_container: Any) -> None:
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True),
                                     agent_turn("Sí, claro.", intent="otro")))
    who = "5215550000503"
    c.agent.handle_message(who, "Quiero cotizar unas ONT")
    r = c.agent.handle_message(who, "¿Me mandan la cotización por correo?")
    assert "Sí, claro" not in r.text and r.stage == "capturing", r.text
    assert "promesa_contacto" in r.guardrail_rules


@pytest.mark.parametrize("question,reply", [
    ("¿Cómo funciona para cotizar?", "Una vez que tenga tus datos, un asesor te confirma el precio por WhatsApp."),
    ("¿Cómo le hago para que me coticen?",
     "Primero necesito tus datos; después un asesor te manda la cotización por este medio."),
    ("¿Cómo es el proceso?",
     "Con tus datos, un asesor te envía la cotización por este medio; luego nos mandas los equipos para diagnóstico."),
])
def test_g2a_new_4_e2e_la_explicacion_del_proceso_llega(make_container: Any, question: str, reply: str) -> None:
    c = make_container(llm=_scripted(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215550000504", question)
    assert reply in r.text and r.guardrail_rules == [], (r.text, r.guardrail_rules)


@pytest.mark.parametrize("question,reply", [("¿me mandan la cotización hoy?", "Sí, hoy te la mandamos."),
                                            ("¿cuándo me llega la cotización?", "Hoy te llega la cotización.")])
def test_conversaciones_7_e2e_con_solicitud_registrada(make_container: Any, question: str, reply: str) -> None:
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True),
                                     agent_turn(reply, intent="otro")))
    who = "5215550000505"
    lead = c.agent.handle_message(who, "Quiero cotizar 40 ONT ZTE F660 que se reinician, en León, Guanajuato")
    assert lead.folio == "RAM-000001", lead.text
    r = c.agent.handle_message(who, question)
    assert reply not in r.text and "plazo" in r.guardrail_rules, (r.text, r.guardrail_rules)


def test_verif_c_5_e2e_tras_un_aviso_fallido(make_container: Any, tmp_path: Path) -> None:
    blocker = tmp_path / "bloqueo"
    blocker.write_text("no es carpeta", encoding="utf-8")
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="hablar_con_humano", wants_human=True),
                                     agent_turn("Sí, ya tenemos tu solicitud.", intent="otro")),
                       notifications_dir=blocker / "sub")
    who = "5215550000506"
    assert "No pude avisar" in c.agent.handle_message(who, "Quiero hablar con un asesor").text
    r = c.agent.handle_message(who, "¿Sí les llegó mi mensaje?")
    assert "ya tenemos tu solicitud" not in r.text and "promesa_contacto" in r.guardrail_rules, r.text
    assert "*asesor*" in r.text


@pytest.mark.parametrize("kb", KBS)
def test_las_plantillas_siguen_pasando_sin_aviso(kb: str) -> None:
    """Las respuestas fijas que se mandan sin aviso a ventas no chocan con las reglas nuevas."""
    g = GUARDS[kb]
    texts = [msg.safe_reply({rule}, g.kb, question=q) for rule in ("promesa_contacto", "precio", "plazo", "x")
             for q in ("", "¿Me mandan la cotización por correo?", "¿Cuándo me llaman?", "¿Me la mandan hoy?")]
    texts += [msg.default_help(g.kb), msg.handoff_failed(), msg.nothing_to_cancel(), msg.non_text_received(),
              msg.question_without_answer(), msg.offer_human_for_field("location")]
    for text in texts:
        r = g.check(text, context_text="¿Me mandan la cotización por correo?", handoff_done=False)
        assert r.ok, (text, _detail(r))
