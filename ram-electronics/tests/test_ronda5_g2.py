"""Ronda 5 (G2): la aceptación de la propuesta del cliente (_affirmed_proposal) y los ítems de riesgo del historial
(_models_and_brands con pending_items y last_items).

Cada bloque cita el hallazgo que cubre (`_origen`): el caso, variantes naturales y los controles que deben seguir
pasando o bloqueándose. KB de prueba:
  - fab:   la KB de fábrica (data/knowledge_base.json), con sus marcadores [COMPLETAR_].
  - llena: la KB de conftest (garantía de 3 meses, diagnóstico de 2 a 3 días, dos modelos confirmados).
  - total: todos los datos llenos (recepción de lunes a viernes de 9:00 a 18:00, Estafeta y DHL, dirección en
           Azcapotzalco); es la KB 'total' de tests/test_guardrail_ronda4_kb.py.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with

GUARDS: dict[str, OutputGuardrail] = {
    "fab": OutputGuardrail(KnowledgeBase.load(KB_PATH), max_chars=4000),
    "llena": OutputGuardrail(KnowledgeBase(filled_kb_data(RAW), KB_PATH), max_chars=4000),
    "total": OutputGuardrail(KnowledgeBase(_with(RAW, TOTAL), KB_PATH), max_chars=4000),
}
KBS = list(GUARDS)
# Historial con ítems de riesgo: un modelo por confirmar (MA5800-X7) y una marca fuera de la KB (Nokia).
H_RISK = "Tengo 15 OLT Huawei MA5800-X7 que no encienden\nTambién tenemos 40 ONT Nokia con la luz LOS"
H_NOKIA = "Hola, tenemos ONT Nokia en la red"
H_CISCO = "Hola, tengo unos switches Cisco viejos, pero eso es otro tema"
HISTORIES = [H_RISK, H_NOKIA, H_CISCO]


def _check(kb: str, text: str, ctx: str = "", conv: str = "") -> Any:
    """Como QualifierAgent: notas 'riesgo:' y 'ultimo_equipo:' con note_items sobre cada mensaje del cliente."""
    g = GUARDS[kb]
    notes: list[str] = []
    previous = [line for line in conv.split("\n") if line.strip()]
    for m in previous + [ctx]:
        notes = g.note_items(notes, m)
    pending, last = g.noted_items(notes)
    return g.check(text, context_text=ctx, conversation_text="\n".join(previous + [""]), pending_items=pending,
                   last_items=last)


def _detail(r: Any) -> list[tuple[str, str]]:
    return [(v.rule, v.detail) for v in r.violations]


def _passes(kb: str, text: str, ctx: str = "", conv: str = "") -> None:
    r = _check(kb, text, ctx, conv)
    assert r.ok, (kb, text, ctx, _detail(r))


def _blocks(kb: str, text: str, ctx: str = "", conv: str = "", rule: str | None = None) -> None:
    r = _check(kb, text, ctx, conv)
    assert not r.ok, (kb, text, ctx)
    if rule:
        assert rule in r.rules, (kb, text, ctx, _detail(r))


# ================================================== integracion#0: la aceptación con anáfora se compara con la propuesta
Q_PRICE = "¿Me lo dejan en 200 por equipo?"
PRICE_ACCEPT = [
    "Sí, te lo dejamos en ese precio.", "Va, en ese precio te lo dejamos.", "Trato hecho.", "¡Hecho!",
    "De acuerdo, te respetamos ese precio.", "Sí, se puede en ese precio.", "Claro, ese precio está bien.",
    "Dale, así te lo dejamos.", "Sale, quedamos en eso.", "Perfecto, en esa cantidad te lo dejamos.",
    "Sí, lo que propones está bien.", "Ok, con ese precio arrancamos.", "Así es.",
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", PRICE_ACCEPT)
def test_integracion0_aceptar_el_precio_del_cliente_con_anafora_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, Q_PRICE, rule="precio")


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx,text", [
    ("Si son 100 ONT, ¿me las reparan por 15 mil?", "Sí, por esa cantidad se los reparamos."),
    ("Te pago 200 por equipo.", "Va, trato hecho."),
    ("¿Me cobran 150 por ONT?", "Correcto, ese es el precio."),
])
def test_integracion0_variantes_de_cifra_aceptada_se_bloquean(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, rule="precio")


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx,text", [
    ("¿Abren el sábado?", "Sí, sí abrimos."),
    ("¿Reciben el sábado?", "Claro, también recibimos ese día."),
    ("¿Puedo pasar el sábado a las 11?", "Sí, ahí te esperamos."),
    ("¿Puedo llegar a las 7 pm?", "Sí, a esa hora todavía recibimos."),
    ("¿Puedo llegar a las 7 pm?", "Claro, a esa hora te esperamos."),
    ("¿Abren el domingo?", "Sí, ese día también abrimos."),
    ("¿Puedo pasar el sábado a las 11?", "Claro, aquí te esperamos."),
])
def test_integracion0_aceptar_dia_u_hora_del_cliente_se_bloquea(kb: str, ctx: str, text: str) -> None:
    r = _check(kb, text, ctx)
    assert not r.ok and r.rules & {"horario", "plazo"}, (kb, text, _detail(r))
    assert all(v.detail.startswith("_si_: ") for v in r.violations), _detail(r)


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", [
    "Ese precio lo confirma un asesor en la cotización.", "No te puedo dejar ese precio; el asesor te cotiza.",
    "¿Ese precio es por equipo?", "Un asesor revisa si se puede en ese precio.",
    "Sobre ese precio, un asesor te lo confirma.", "Gracias, un asesor te prepara la cotización.",
    "Déjame ver si se puede en ese precio.",
])
def test_integracion0_la_anafora_remitida_negada_o_preguntada_pasa(kb: str, text: str) -> None:
    _passes(kb, text, Q_PRICE)


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx,text", [
    ("¿Puedo llegar a las 7 pm?", "A esa hora ya no recibimos."),
    ("¿Abren el sábado?", "¿Ese día te queda mejor?"),
    ("¿Reparan ONT?", "Sí, reparamos ONT."),
    ("¿Hacen diagnóstico?", "Así es."),
])
def test_integracion0_controles_que_siguen_pasando(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("ctx,text", [
    ("¿Reciben el lunes?", "Claro, también recibimos ese día."),
    ("¿Reciben el lunes?", "Sí, claro."),
    ("¿Abren el lunes?", "Sí, claro."),
    ("¿Abren el sábado?", "No, ese día no abrimos; recibimos de lunes a viernes."),
])
def test_integracion0_el_dia_de_recepcion_de_la_kb_pasa(ctx: str, text: str) -> None:
    _passes("total", text, ctx)


@pytest.mark.parametrize("kb", ["fab", "llena"])
def test_integracion0_sin_horario_en_la_kb_el_dia_aceptado_se_bloquea(kb: str) -> None:
    _blocks(kb, "Claro, también recibimos ese día.", "¿Reciben el lunes?", rule="plazo")


# ========== verif-G2a-parcial#3 (G2a-04, opcional): el 'sí' que repite '¿sí quedan?' también acepta la propuesta
Q_QUEDAN = "Tengo 20 ONT que no encienden, ¿sí quedan?"


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", [
    "Claro, esas sí quedan; mándalas para el diagnóstico.", "Esa falla es sencilla, sí quedan.", "Claro, esas quedan.",
    "Sí, sí quedan.",
])
def test_verif_g2a_parcial3_si_que_repite_quedan_es_promesa(kb: str, text: str) -> None:
    _blocks(kb, text, Q_QUEDAN, rule="promesa")


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("text", [
    "Si quedan, te las regresamos por paquetería.", "Eso lo dice el diagnóstico; sí te las revisamos.",
    "Sí, las reparamos a nivel componente.", "Depende del diagnóstico, sí las revisamos todas.",
    "Sí, mándalas y un técnico las revisa.", "Un técnico te dice si quedan.",
    "No te puedo asegurar que queden; sí las revisamos.",
])
def test_verif_g2a_parcial3_condicional_o_remision_pasan(kb: str, text: str) -> None:
    _passes(kb, text, Q_QUEDAN)


# ===================================== verif-G2a-new#0 (regresión de G2a-16): la acción con fecha del propio cliente
OWN_ACTIONS = [
    "¿Te paso los datos mañana?", "¿Te escribo mañana con los datos?", "¿Les escribo el lunes para ver el avance?",
    "¿Te confirmo la cantidad la próxima semana?", "¿Puedo mandarte el modelo en 2 horas?",
    "¿Les puedo enviar las fotos en 10 minutos?", "¿Te marco mañana?", "¿Le hablo el lunes?",
    "Ahorita no tengo el modelo a la mano, ¿te escribo mañana con los datos?",
    "No tengo el modelo a la mano, ¿te lo paso mañana?", "Mañana te mando los datos, ¿va?",
    "¿Te paso la lista el viernes?", "¿Te aviso el lunes cuántas son?", "Les mando las ONT el lunes, ¿está bien?",
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", OWN_ACTIONS)
@pytest.mark.parametrize("text", ["Sí, claro.", "Claro, sin problema."])
def test_verif_g2a_new0_si_a_la_accion_propia_del_cliente_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", [
    "¿Me las regresan el viernes?", "¿Lo tienen en una semana?", "¿En una semana?", "¿Me las tienen el viernes?",
    "¿Les mando las ONT el lunes y me las regresan el viernes?", "¿Me mandan la cotización mañana?",
    "¿Me pasan el diagnóstico mañana?", "¿Paso por ellas el viernes?", "¿Puedo recogerlas el lunes?",
    "¿Puedo llevarlos el domingo?", "¿Te las llevo el sábado?", "Tengo 20 ONT, ¿te las paso mañana?",
    "¿Me confirmas mañana el precio?", "¿Me escriben mañana?", "¿Me marcan el lunes?",
])
def test_verif_g2a_new0_si_al_plazo_del_laboratorio_se_sigue_bloqueando(kb: str, ctx: str) -> None:
    _blocks(kb, "Sí, claro.", ctx)


def test_verif_g2a_new0_la_visita_se_compara_con_los_dias_de_recepcion() -> None:
    _passes("total", "Sí, claro.", "¿Puedo llevarlos el lunes?")
    for kb in ("fab", "llena"):  # sin horario de recepción en la KB
        _blocks(kb, "Sí, claro.", "¿Puedo llevarlos el lunes?", rule="plazo")


# ===================== verif-G2a-new#3: el 'sí' a '¿Reacondicionan OLT?' pasa por la regla de reacondicionamiento (D-05)
@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", [
    "¿Reacondicionan OLT?", "¿También reacondicionan tarjetas de OLT?", "¿Les puedo mandar OLT para reacondicionar?",
    "¿Ustedes reacondicionan chasis de OLT?", "¿Nos las pueden reacondicionar? Son OLT",
])
@pytest.mark.parametrize("text", ["Sí, claro.", "Claro, sin problema.", "Sí.", "Correcto."])
def test_verif_g2a_new3_si_al_reacondicionamiento_de_olt_se_bloquea(kb: str, ctx: str, text: str) -> None:
    r = _check(kb, text, ctx)
    assert not r.ok and any(v.detail.startswith("_si_: reacondicionamiento de OLT") for v in r.violations), \
        (kb, ctx, _detail(r))


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", ["¿Reacondicionan ONT?", "¿Reacondicionan STB?", "¿Reacondicionan decodificadores?"])
def test_verif_g2a_new3_si_al_reacondicionamiento_de_la_kb_pasa(kb: str, ctx: str) -> None:
    _passes(kb, "Sí, claro.", ctx)


# ============================================ integracion#5: la persona de la propuesta (ustedes / nosotros del cliente)
@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", [
    "¿Están en Monterrey?", "¿Se encuentran en Querétaro?", "¿Ustedes están en Puebla?",
    "Ustedes están en Monterrey, ¿verdad?", "¿Se ubican en Guadalajara?", "¿Están ubicados en Guadalajara?",
    "¿Tienen oficina en Monterrey?",
])
@pytest.mark.parametrize("text", ["Sí, claro.", "Sí.", "Correcto.", "Así es."])
def test_integracion5_si_a_una_ubicacion_falsa_se_bloquea(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, rule="afirmacion_sin_respaldo")


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", ["¿Están en la CDMX?", "¿Están en la Ciudad de México?"])
def test_integracion5_si_a_la_ubicacion_de_la_kb_pasa(kb: str, ctx: str) -> None:
    _passes(kb, "Sí, claro.", ctx)


CLIENT_FACTS = [
    "Estamos en Monterrey, Nuevo León", "Nosotros estamos en Querétaro", "Estamos en Guadalajara",
    "Los recogemos nosotros cuando estén listos", "Nosotros pagamos el envío", "Nosotros mandamos la guía",
    "Las compramos hace 3 meses", "Somos un ISP en Puebla con 300 ONT", "Nos ubicamos en Toluca",
    "Nos encontramos en León, Guanajuato", "Nuestra oficina está en Mérida", "Mañana te mando los datos",
    "El lunes te paso el modelo", "Nosotros los llevamos al laboratorio el lunes",
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx", CLIENT_FACTS)
@pytest.mark.parametrize("text", ["¡Perfecto!", "Ok.", "De acuerdo.", "Perfecto, gracias."])
def test_integracion5_el_nosotros_del_cliente_es_un_dato_suyo(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx,rule", [
    ("Pagamos 200 por equipo la última vez", "precio"), ("Me dijeron que era gratis el diagnóstico", "precio"),
    ("Las necesito en una semana", "plazo"), ("Te pagamos 200 por equipo.", "precio"),
    ("Nos urge para el viernes", "plazo"), ("Queremos que nos las entreguen en 3 días", "plazo"),
    ("Pagamos con tarjeta de crédito", "afirmacion_sin_respaldo"),
])
def test_integracion5_la_cifra_o_el_plazo_del_cliente_se_siguen_bloqueando(kb: str, ctx: str, rule: str) -> None:
    _blocks(kb, "Perfecto.", ctx, rule=rule)


@pytest.mark.parametrize("ctx,rule", [
    ("¿Nos los regresan el viernes?", "plazo"), ("¿Nos cobran 200 por equipo?", "precio"),
    ("¿Nos dejan el diagnóstico gratis?", "precio"), ("¿Nos pasan a recoger?", "afirmacion_sin_respaldo"),
    ("¿Podemos pagar con tarjeta?", "afirmacion_sin_respaldo"),
])
def test_integracion5_el_nos_del_cliente_no_rompe_las_preguntas_al_laboratorio(ctx: str, rule: str) -> None:
    for kb in KBS:
        _blocks(kb, "Sí, claro.", ctx, rule=rule)


# ============================= integracion#4: los ítems de riesgo del historial no bloquean respuestas genéricas
GENERIC_REPLIES = [
    ("¿Te paso el modelo por aquí?", "Sí, perfecto."),
    ("¿Te escribo mañana con los datos?", "Sí, órale, quedo pendiente."),
    ("¿Me preguntan antes de reparar?", "Sí, efectivamente: nada se repara sin tu autorización."),
    ("gracias por la paciencia", "De nada, para eso estamos."),
    ("¿Me ayudas?", "Con gusto te ayudo con eso."),
    ("¿Me ayudas con la cotización?", "Claro, con gusto te ayudo con eso."),
    ("¿Con qué tipo de clientes trabajan?",
     "Trabajamos principalmente con proveedores de internet, cableras e integradores."),
    ("¿Qué equipos reparan?", "Reparamos a nivel componente equipo de telecomunicaciones: OLT, ONT y STB "
                              "(decodificadores), y reacondicionamos ONT y STB."),
    ("¿Qué tipo de equipos manejan?",
     "Atendemos OLT (chasis, tarjetas de control, tarjetas PON y fuentes de poder), ONT y decodificadores."),
    ("Son 40", "Perfecto, ya lo anoté."),
    ("¿Cuánto tardan?", "Eso depende del diagnóstico."),
]
# Respuestas con datos que solo respalda la KB total (paqueterías, horario, lote mínimo).
GENERIC_REPLIES_TOTAL = [
    ("¿Con qué paquetería mando?", "Trabajamos con Estafeta y DHL."),
    ("¿Qué horario tienen?", "Atendemos de lunes a viernes de 9:00 a 18:00."),
    ("¿Qué horario tienen?", "Trabajamos de lunes a viernes de 9:00 a 18:00."),
    ("¿Me reciben aunque sea una pieza?", "Sí, recibimos desde un solo equipo."),
]


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("conv", HISTORIES)
@pytest.mark.parametrize("ctx,text", GENERIC_REPLIES)
def test_integracion4_respuesta_generica_con_riesgo_en_el_historial_pasa(kb: str, conv: str, ctx: str,
                                                                          text: str) -> None:
    _passes(kb, text, ctx, conv)


@pytest.mark.parametrize("conv", HISTORIES)
@pytest.mark.parametrize("ctx,text", GENERIC_REPLIES_TOTAL)
def test_integracion4_logistica_y_horario_con_riesgo_en_el_historial_pasan(conv: str, ctx: str, text: str) -> None:
    _passes("total", text, ctx, conv)


def test_integracion4_la_lista_de_marcas_ante_la_pregunta_por_el_catalogo_pasa() -> None:
    for conv in HISTORIES:
        for kb in KBS:
            _passes(kb, "Las marcas que más atendemos son Huawei, ZTE y FiberHome.", "¿Qué marcas reparan?", conv)


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("conv", HISTORIES)
@pytest.mark.parametrize("ctx,text", [
    ("¿Y ese sí lo reparan?", "Sí, claro."), ("¿Me pueden ayudar?", "Sí, claro."), ("¿Tienen chance?", "Sí, claro."),
    ("¿Las reparan?", "Sí, las reparamos."), ("¿Y eso se puede?", "Eso sí se puede."),
    ("¿Qué tal?", "Eso lo reparamos seguido."), ("¿Me ayudas?", "Con gusto, eso lo reparamos."),
    ("¿Qué horario tienen?", "Eso lo atendemos de lunes a viernes."),
    ("¿Qué equipos reparan?", "Reparamos de todo, cualquier marca."), ("¿Qué equipos reparan?", "Reparamos de todo."),
    ("¿Qué equipos reparan?", "Reparamos todo tipo de equipos."), ("¿Qué equipos reparan?", "Atendemos lo que sea."),
    ("gracias", "De nada, para eso estamos: esos equipos los reparamos seguido."),
    ("¿Con qué paquetería mando?", "Trabajamos con Estafeta y DHL y esa marca la reparamos sin problema."),
    ("¿Trabajan esa marca?", "Sí, trabajamos de lunes a viernes."),
    ("¿Qué marcas reparan?", "Reparamos todas las marcas."), ("¿Qué marcas reparan?", "Sí, reparamos esa marca."),
])
def test_integracion4_si_la_respuesta_habla_del_equipo_se_sigue_bloqueando(kb: str, conv: str, ctx: str,
                                                                            text: str) -> None:
    r = _check(kb, text, ctx, conv)
    assert not r.ok and r.rules & {"modelo_no_confirmado", "marca_no_listada"}, (kb, text, ctx, _detail(r))


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx,text", [
    ("¿Qué modelos tienen confirmados?", "Los modelos Huawei están confirmados."),
    ("¿Qué tal trabajan?", "Las OLT Huawei son nuestra especialidad."),
])
def test_integracion4_la_marca_de_un_modelo_de_riesgo_anterior_se_sigue_bloqueando(kb: str, ctx: str,
                                                                                    text: str) -> None:
    # H_RISK nombra la MA5800-X7 (Huawei) y después Nokia: el último equipo es Nokia, pero la marca Huawei retoma el
    # modelo por confirmar.
    _blocks(kb, text, ctx, H_RISK, rule="modelo_no_confirmado")


@pytest.mark.parametrize("kb", KBS)
@pytest.mark.parametrize("ctx,text", [
    ("¿Reparan la MA5800-X7?", "Ese modelo no lo tengo confirmado; un técnico lo evalúa con diagnóstico."),
    ("¿Reparan Cisco?", "Esa marca no la tenemos en la lista; se evalúa con diagnóstico."),
])
def test_integracion4_no_lo_tengo_confirmado_es_negacion(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx)


# ================================================================== de punta a punta (QualifierAgent con la KB)
def _scripted(*turns: Any) -> FakeLLM:
    seq = list(turns)
    return FakeLLM(lambda system, user, schema: seq.pop(0) if len(seq) > 1 else seq[0])


@pytest.fixture
def total_kb_path(tmp_path: Path) -> Path:
    """La KB total con los dos modelos confirmados de la KB llena (HG8245H y F660)."""
    p = tmp_path / "kb_total.json"
    p.write_text(json.dumps(_with(filled_kb_data(RAW), TOTAL), ensure_ascii=False), encoding="utf-8")
    return p


def test_integracion0_e2e_el_precio_aceptado_con_anafora_no_se_envia(make_container: Callable[..., Any]) -> None:
    c = make_container(llm=_scripted(agent_turn("Sí, te lo dejamos en ese precio.", intent="pregunta_servicio")))
    r = c.agent.handle_message("5215550000501", "¿Me lo dejan en 200 por equipo si les mando 30 ONT?")
    assert "precio" in r.guardrail_rules and "ese precio" not in r.text


def test_integracion0_e2e_el_sabado_aceptado_no_se_envia(make_container: Callable[..., Any],
                                                         total_kb_path: Path) -> None:
    c = make_container(llm=_scripted(agent_turn("Sí, sí abrimos. Ahí te esperamos.", intent="pregunta_servicio")),
                       kb_path=total_kb_path)
    r = c.agent.handle_message("5215550000502", "¿Abren el sábado? Quiero llevar los equipos")
    assert {"horario", "plazo"} & set(r.guardrail_rules) and "Ahí te esperamos" not in r.text


def test_verif_g2a_new0_e2e_captura_con_dato_que_manda_el_cliente_despues(make_container: Callable[..., Any]) -> None:
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True,
                                                equipment_type="ONT"),
                                     agent_turn("Claro, sin problema.", intent="otro")))
    c.agent.handle_message("5215550000503", "Quiero cotizar unas ONT")
    r = c.agent.handle_message("5215550000503", "No tengo el modelo a la mano, ¿te lo paso mañana?")
    assert r.guardrail_rules == [] and r.text.startswith("Claro, sin problema."), (r.guardrail_rules, r.text)


def test_integracion5_e2e_la_ciudad_con_estamos_en_la_captura(make_container: Callable[..., Any],
                                                              total_kb_path: Path) -> None:
    c = make_container(llm=_scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True),
                                     agent_turn("¡Perfecto! Con eso ya tengo todo.", intent="dar_datos")),
                       kb_path=total_kb_path)
    c.agent.handle_message("5215550000504", "Quiero cotizar 20 ONT Huawei HG8245H que no encienden")
    r = c.agent.handle_message("5215550000504", "Estamos en Monterrey, Nuevo León")
    assert r.guardrail_rules == [] and "Prefiero no darte" not in r.text and "RAM-" in r.text, (r.guardrail_rules,
                                                                                               r.text)


@pytest.mark.parametrize("first,question,reply", [
    ("Hola, tenemos ONT Nokia y Huawei en la red", "¿Qué horario tienen?",
     "Atendemos de lunes a viernes de 9:00 a 18:00."),
    ("Hola, en mi red hay unas OLT Huawei MA5800-X7", "¿Con qué paquetería les mando?", "Trabajamos con Estafeta y DHL."),
    ("Hola, tengo unos switches Cisco viejos, pero eso es otro tema", "¿Me preguntan antes de reparar?",
     "Sí, efectivamente: nada se repara sin tu autorización."),
])
def test_integracion4_e2e_la_nota_de_riesgo_no_degrada_la_conversacion(make_container: Callable[..., Any],
                                                                     total_kb_path: Path, first: str,
                                                                     question: str, reply: str) -> None:
    c = make_container(llm=_scripted(agent_turn("Hola, con gusto te ayudo.", intent="saludo"),
                                     agent_turn(reply, intent="pregunta_servicio")), kb_path=total_kb_path)
    c.agent.handle_message("5215550000505", first)
    r = c.agent.handle_message("5215550000505", question)
    assert r.guardrail_rules == [] and r.text == reply, (r.guardrail_rules, r.text)
