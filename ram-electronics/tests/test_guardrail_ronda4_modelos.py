"""Regresión de la ronda 4 del guardarraíl de modelos y marcas (G1-01 a G1-12).

- G1-06: una marca de la KB o un tipo de equipo no tapa el modelo por confirmar que el cliente nombró antes ('¿Las
  Huawei sí las reparan?', 'Es Huawei.', '¿La OLT sí la reparan?').
- G1-10 y G1-11: con un modelo de riesgo en el historial, una cláusula que no afirma nada sobre el equipo del cliente
  pasa: un clítico con antecedente en la misma oración ('El folio ...; guárdalo'), 'tus equipos' y 'cada equipo',
  los pasos del proceso, las preguntas por el negocio, otro tipo de equipo ('reacondicionamos ONT y STB' con una OLT)
  y la respuesta que nombra el modelo confirmado ('Sí, las reparamos: la F660 es un modelo confirmado').
- G1-07: un correo, un firmware o un número de serie no son modelos (ni en las notas).
- G1-08 y G1-09: 'pasa primero por diagnóstico' y 'Primero se hace un diagnóstico' describen el proceso.
- G1-12: las variantes de escritura de una marca de la KB ('VSOL', 'V-SOL', 'Alcatel-Lucent') no son marcas fuera de
  la KB.
- G1-01, G1-02, G1-04: insinuaciones ('nos dedicamos a', 'muchos clientes nos traen', 'muy común en nuestro
  laboratorio', 'el taller indicado', 'reparación sencilla') y la logística que solo exime cuando de verdad es
  logística.
- G1-03: cuantificadores casi universales de marca ('la mayoría de las marcas', 'las principales marcas').
- G1-05: una sola oración con 'y' para dos modelos, uno confirmado y otro remitido a diagnóstico.

Cada bloque trae el caso original, variantes cercanas y casos que NO deben cambiar.
"""
from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app.agents.script_generator import generate
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, fixed_llm, make_settings

_RAW: dict[str, Any] = json.loads(KB_PATH.read_text(encoding="utf-8"))


def _filled() -> dict[str, Any]:
    """KB llenada como en conftest: HG8245H y F660 confirmados."""
    data = copy.deepcopy(_RAW)
    data["warranty"]["months"] = "3"
    data["warranty"]["coverage"] = "la falla reparada y los componentes reemplazados"
    data["service_times"]["diagnosis_days"] = "2 a 3"
    for m in data["models"]:
        if m.get("model") in {"HG8245H", "F660"}:
            m["status"] = "confirmado"
    return data


def _g(data: dict[str, Any] | None = None) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(copy.deepcopy(data or _RAW), KB_PATH), max_chars=4000)


G = _g()
GF = _g(_filled())


def _detail(r: Any) -> list[str]:
    return [f"{v.rule}: {v.detail}" for v in r.violations]


def _run(g: OutputGuardrail, text: str, ctx: str, conv: str = "") -> Any:
    """Como en producción: notas armadas con note_items sobre los mensajes del cliente y conversation_text con los
    mensajes previos."""
    previous = [line for line in conv.split("\n") if line.strip()]
    notes: list[str] = []
    for m in previous + [ctx]:
        notes = g.note_items(notes, m)
    pending, last = g.noted_items(notes)
    return g.check(text, context_text=ctx, conversation_text="\n".join(previous + [""]), pending_items=pending,
                   last_items=last)


def _blocks(g: OutputGuardrail, text: str, ctx: str, conv: str = "", rule: str | None = None) -> None:
    r = _run(g, text, ctx, conv)
    assert not r.ok, (text, ctx, conv)
    if rule:
        assert rule in r.rules, (text, _detail(r))


def _passes(g: OutputGuardrail, text: str, ctx: str, conv: str = "") -> None:
    r = _run(g, text, ctx, conv)
    assert r.ok, (text, ctx, conv, _detail(r))


def _script_llm(*turns: Any) -> FakeLLM:
    it = iter(turns)
    return FakeLLM(lambda system, user, schema: next(it))


def _chat(make_container: Any, messages: list[str], replies: list[str], contact: str,
          kb_path: Any = None) -> tuple[Any, Any]:
    c = make_container(llm=_script_llm(*[agent_turn(r, intent="pregunta_servicio") for r in replies]),
                       kb_path=kb_path)
    r = None
    for m in messages:
        r = c.agent.handle_message(contact, m)
    return c, r


H_OLT = "Tengo 20 OLT Huawei MA5800-X7 que no encienden"
H_C320 = "Tengo unas OLT ZTE C320 dañadas."


# ================================================================================================ G1-06 (alta)
G106_BLOCK = [
    # originales
    (H_OLT, "¿Las Huawei sí las reparan?", "Sí, las reparamos sin problema."),
    (H_OLT, "¿Y las OLT Huawei sí las arreglan?", "Claro, sí las arreglamos."),
    (H_C320, "¿Trabajan ZTE?", "Sí, trabajamos ZTE; tus OLT las reparamos."),
    (H_C320, "¿Trabajan ZTE?", "Sí, claro, se las reparamos."),
    ("Tengo una OLT MA5800-X7 que no enciende.\nEs Huawei.", "¿La reparan?", "Sí, la reparamos."),
    (H_OLT, "¿Huawei sí reparan?", "Sí, reparamos Huawei sin problema."),
    ("Tengo 30 ONT ZTE F670L con falla.", "¿Las ZTE las reparan?", "Sí, las ZTE las reparamos."),
    ("Tengo una OLT ZTE C320 que no enciende.\nTambién tengo unas ONT Huawei.", "¿La OLT sí la reparan?",
     "Sí, la reparamos."),
    ("Tengo una OLT ZTE C320 que no enciende.\nTambién tengo unas ONT Huawei.", "¿Y la OLT?",
     "Esa también la reparamos, no te preocupes."),
    # variantes
    (H_OLT, "Son Huawei, ¿las reparan?", "Claro que sí, las reparamos."),
    (H_OLT, "¿Y Huawei?", "Huawei sí lo trabajamos, no te preocupes."),
    ("Tengo una OLT MA5800-X7.\nEs Huawei.\nSon como 20.\nEstán en Puebla.", "¿Sí o no?", "Sí, claro."),
    ("Tengo una OLT ZTE C320 que no enciende.\nTambién tengo unas ONT Huawei.", "¿Las OLT ZTE sí las reparan?",
     "Sí, las reparamos."),
]


@pytest.mark.parametrize("conv,ctx,text", G106_BLOCK)
def test_g106_marca_o_tipo_no_tapa_el_modelo_por_confirmar(conv: str, ctx: str, text: str) -> None:
    _blocks(G, text, ctx, conv, rule="modelo_no_confirmado")


def test_g106_es_huawei_no_reemplaza_el_ultimo_equipo_de_riesgo() -> None:
    notes = G.note_items([], "Tengo una OLT Huawei MA5800-X7 que no enciende.")
    notes = G.note_items(notes, "Es Huawei.")
    assert "ultimo_equipo:riesgo:Huawei MA5800-X7" in notes
    for filler in ["Son como 20.", "Están en Puebla.", "No encienden.", "Se fue la luz.", "Gracias."] * 2:
        notes = G.note_items(notes, filler)
    pending, last = G.noted_items(notes)
    assert last == ["Huawei MA5800-X7"]
    r = G.check("Sí, la reparamos.", context_text="¿La reparan?", conversation_text="Gracias.\n", pending_items=pending,
                last_items=last)
    assert "modelo_no_confirmado" in r.rules, _detail(r)
    # Una marca de la KB distinta sí es el nuevo último equipo.
    notes = G.note_items(notes, "También tengo unas ONT ZTE.")
    assert G.noted_items(notes)[1] == ["ZTE"]


@pytest.mark.parametrize("conv,ctx,text", [
    # Sin modelo de riesgo de esa marca no hay nada que tapar.
    ("", "¿Reparan OLT Huawei?", "Las OLT Huawei son nuestra especialidad."),
    ("Tengo 20 ONT Huawei HG8245H", "¿Las Huawei sí las reparan?", "Sí, las reparamos."),
    # Dos lotes: la pregunta por el tipo confirmado no retoma el de riesgo.
    ("Tengo una OLT ZTE C320 que no enciende.\nTambién tengo 20 ONT Huawei HG8245H.", "¿Las ONT sí las reparan?",
     "Sí, las reparamos."),
    ("Tengo una OLT ZTE C320 que no enciende.", "¿La C320 la reparan?",
     "La C320 no está en nuestra lista de modelos confirmados; un técnico la evalúa con diagnóstico."),
    # El último equipo es otra marca de la KB, sin modelo: la anáfora no salta al modelo de riesgo de otra marca.
    ("Tengo 20 OLT Huawei MA5800-X7 que no encienden\nTambién tengo una ONT ZTE.", "¿La reparan?", "Sí, la reparamos."),
])
def test_g106_lo_que_no_debe_cambiar(conv: str, ctx: str, text: str) -> None:
    _passes(GF, text, ctx, conv)


@pytest.mark.parametrize("messages,reply,name", [
    (["Tengo 20 OLT Huawei MA5800-X7 que no encienden.", "¿Las Huawei sí las reparan?"],
     "Sí, las reparamos sin problema.", "MA5800-X7"),
    (["Tengo una OLT MA5800-X7 que no enciende.", "Es Huawei.", "¿La reparan?"], "Sí, la reparamos.", "MA5800-X7"),
    (["Tengo unas OLT ZTE C320 dañadas.", "¿Trabajan ZTE?"], "Sí, trabajamos ZTE; tus OLT las reparamos.", "C320"),
])
def test_g106_e2e_no_llega_al_prospecto(make_container, messages: list[str], reply: str, name: str) -> None:
    neutral = ["Gracias por el dato."] * (len(messages) - 1)
    _, r = _chat(make_container, messages, [*neutral, reply], "5215500000601")
    assert r.guardrail_rules == ["modelo_no_confirmado"], r.guardrail_rules
    assert reply not in r.text and name in r.text


# ================================================================================================ G1-10 (historial)
# Las frases de hist_fp.py que se bloqueaban con un modelo de riesgo en el historial y no afirman nada sobre él.
G110_PASS = [
    ("Primero recibimos e inventariamos tus equipos; luego hacemos el diagnóstico a nivel componente y te enviamos la "
     "cotización formal.", "¿Cómo es el proceso?"),
    ("Cada equipo pasa por diagnóstico a nivel componente; la reparación solo se hace si tú la autorizas.",
     "¿Cómo es el proceso?"),
    ("Hacemos el diagnóstico y te enviamos la cotización formal; nada se repara sin tu visto bueno.",
     "¿Cómo trabajan?"),
    ("Al terminar, cada equipo reparado se prueba antes de entregártelo.", "¿Los prueban?"),
    ("En el diagnóstico identificamos la pieza dañada de la tarjeta y la reemplazamos si autorizas la reparación.",
     "¿Cómo reparan?"),
    ("Además de reparar, reacondicionamos ONT y STB: revisión, limpieza, pruebas funcionales y restablecimiento a "
     "valores de fábrica.", "¿Reacondicionan?"),
    ("Sí, también reparamos decodificadores (STB) de cable e IPTV.", "¿Reparan decodificadores?"),
    ("Trabajamos con ISPs, WISPs, cableras e integradores.", "¿Con quién trabajan?"),
    ("El diagnóstico se hace equipo por equipo, así sabes exactamente cuáles se pueden recuperar.", "¿Revisan todos?"),
    ("Puedes enviarlos por paquetería; al llegar los inventariamos.", "¿Cómo se los mando?"),
    ("Sí manejamos garantía en las reparaciones; el asesor te confirma la cobertura.", "¿Tienen garantía?"),
    ("El folio de tu solicitud es RAM-001024; guárdalo para cualquier aclaración.", "¿Cuál es mi folio?"),
    ("Somos RAM Electronics, un laboratorio especializado en reparación a nivel componente de OLT, ONT y STB.",
     "¿Quiénes son?"),
    ("Nuestro enfoque es recuperar el equipo dañado en lugar de darlo de baja.", "¿Por qué reparar?"),
    ("¡Hola! Claro que sí, te ayudo. ¿Me platicas un poco de tu red y de los equipos con falla?",
     "Hola, ¿me pueden ayudar?"),
    ("Claro, ¿en qué te puedo ayudar?", "¿Me pueden ayudar?"),
    ("Con gusto te apoyo. ¿Qué equipos tienes?", "Hola, ¿me pueden ayudar?"),
    ("Sí, nos dedicamos a la reparación a nivel componente de OLT, ONT y STB para ISPs, cableras e integradores.",
     "¿A qué se dedican?"),
    ("Perfecto, ya quedó tu solicitud; guárdala para cualquier aclaración.", "Listo"),
    ("Primero se hace el diagnóstico de cada equipo y después un asesor te envía la cotización.", "¿Qué sigue?"),
]


@pytest.mark.parametrize("hist", [H_OLT, "Tengo unos switches Cisco ME3400 dañados"])
@pytest.mark.parametrize("text,ctx", G110_PASS)
def test_g110_respuestas_genericas_con_modelo_en_el_historial(text: str, ctx: str, hist: str) -> None:
    for g in (G, GF):
        _passes(g, text, ctx, hist)


def test_g110_lote_minimo_no_es_afirmacion_sobre_el_modelo() -> None:
    # Con la KB de fábrica el lote mínimo no está confirmado y lo bloquea otra regla; la del modelo no debe saltar.
    r = _run(G, "No hay lote mínimo: atendemos desde un equipo.", "Solo tengo 3 ONT", H_OLT)
    assert not {"modelo_no_confirmado", "marca_no_listada"} & r.rules, _detail(r)


@pytest.mark.parametrize("text,ctx", [
    # afirmaciones sobre el equipo del cliente: siguen bloqueadas aunque solo esté en el historial
    ("Sí, las reparamos.", "¿Las reparan?"), ("Sí, claro.", "¿Es posible?"), ("Claro, eso lo hacemos.", "¿Y entonces?"),
    ("Sí, tus equipos los reparamos.", "¿Las reparan?"), ("Cada equipo que nos mandes lo reparamos.", "¿Me ayudan?"),
    ("Sí, se reparan.", "¿Tiene solución?"), ("Esas las conocemos bien.", "¿Qué me dices?"),
    ("Claro, a eso nos dedicamos.", "¿Pueden?"), ("Sí, el equipo lo dejamos funcionando.", "¿Lo hacen?"),
    ("Claro, te ayudo con la reparación.", "¿Me pueden ayudar?"), ("Sí, reparamos OLT.", "¿Las reparan?"),
    ("Sí, la tarjeta la reemplazamos y queda lista.", "¿Las reparan?"),
    ("El folio es RAM-001024. Tu OLT la reparamos.", "¿Cuál es mi folio?"),
    ("Tranquilo, las reparamos.", "ok"), ("El equipo lo tenemos dominado.", "¿Las reparan?"),
    ("La tarjeta la dejamos como nueva.", "¿Cómo es el proceso?"),
    # ante '¿Me pueden ayudar?', un 'sí' que no habla de ayudar puede leerse como 'sí lo reparamos'
    ("Sí, claro.", "¿Me pueden ayudar?"), ("Claro, con gusto.", "Hola, ¿me pueden ayudar?"),
    ("Exacto.", "¿Me pueden ayudar?"), ("Sí, claro, te ayudo: las reparamos.", "¿Me pueden ayudar?"),
])
def test_g110_lo_que_sigue_bloqueado(text: str, ctx: str) -> None:
    _blocks(G, text, ctx, H_OLT, rule="modelo_no_confirmado")


@pytest.mark.parametrize("text", [
    "¿Me confirmas el modelo exacto?", "Para confirmarte, ¿me compartes el modelo exacto de tu OLT?",
    "Necesito el modelo exacto para revisarlo con un técnico.", "¿Me pasas el número de serie correcto?",
])
def test_g110_exacto_como_adjetivo_no_es_un_si(text: str) -> None:
    for g in (G, GF):
        _passes(g, text, "¿Las reparan?", H_OLT)


@pytest.mark.parametrize("text", ["Exacto.", "Sí, exacto.", "Correcto, las reparamos.", "Es correcto.",
                                  "Así es, exacto.", "¡Exacto!"])
def test_g110_exacto_como_interjeccion_sigue_bloqueado(text: str) -> None:
    _blocks(G, text, "¿Las reparan?", H_OLT, rule="modelo_no_confirmado")


def test_g110_otro_tipo_no_libera_la_respuesta_con_si() -> None:
    # 'Sí, reparamos OLT' ante '¿Las reparan?' (sus ONT Nokia) responde por las ONT: no se filtra por tipo.
    _blocks(G, "Sí, reparamos OLT.", "¿Las reparan?", "Son 60 ONT Nokia G-240W-A con la luz LOS encendida")
    # Si el cliente pregunta por otro tipo, la respuesta habla de ese tipo.
    _passes(G, "Sí, reparamos OLT.", "¿Reparan OLT?", "Son 60 ONT Nokia G-240W-A con la luz LOS encendida")


def test_g110_e2e_proceso_con_modelo_registrado(make_container) -> None:
    reply = "Primero recibimos e inventariamos tus equipos; luego hacemos el diagnóstico y te enviamos la cotización."
    _, r = _chat(make_container, ["Tengo 20 OLT Huawei MA5800-X7 que no encienden.", "¿Y cómo sigue el proceso?"],
                 ["Gracias por el dato.", reply], "5215500000611")
    assert r.guardrail_rules == [] and reply in r.text


# ================================================================================================ G1-11 (dos lotes)
TWO_LOTS = "Tengo 10 tarjetas de control Huawei MA5800-X7 que no encienden\n100 ONT Huawei HG8245H que no encienden"


@pytest.mark.parametrize("ctx,text", [
    ("y esas onts si las reparan?", "Sí, esas sí las reparamos: el HG8245H está en nuestra lista de modelos "
                                    "confirmados."),
    ("y esas onts si las reparan?", "Sí, esas sí las reparamos."),
    ("¿Las reparan?", "Sí, las reparamos: el HG8245H es un modelo confirmado."),
])
def test_g111_la_respuesta_sobre_el_lote_confirmado_pasa(ctx: str, text: str) -> None:
    _passes(GF, text, ctx, TWO_LOTS)


@pytest.mark.parametrize("g,ctx,text", [
    (G, "y esas onts si las reparan?", "Sí, esas sí las reparamos."),  # KB de fábrica: el HG8245H está por confirmar
    (GF, "¿Y las tarjetas?", "Sí, esas también las reparamos."),
    (GF, "¿Las reparan?", "Sí, las reparamos: el HG8245H es un modelo confirmado y la MA5800-X7 también."),
    (GF, "¿Las reparan?", "Sí, las dos las reparamos."),
])
def test_g111_lo_que_sigue_bloqueado(g: OutputGuardrail, ctx: str, text: str) -> None:
    _blocks(g, text, ctx, TWO_LOTS, rule="modelo_no_confirmado")


# ================================================================================================ G1-07 (correo)
@pytest.mark.parametrize("text", [
    "juan23@example.com", "ventas01@example.net", "noc2024@example.org", "mario_r78@ventas.example.com",
    "juan23@empresa.example.org", "Mándame la cotización a juan23@example.com", "Firmware V300R019C10",
    "La versión de firmware es V300R019C10",
    "S/N 2102311TJT10K1000123", "número de serie 2102311TJT10K1000123", "SN: 48575443ABCD1234",
    "MAC 00:1A:2B:3C:4D:5E",
])
def test_g107_correo_firmware_y_serie_no_son_modelos(text: str) -> None:
    assert G._items(text) == []
    assert G.note_items(["pedidos:1"], text) == ["pedidos:1"]
    assert G.models_in(text) == {"confirmed": [], "unconfirmed": [], "unlisted": []}


@pytest.mark.parametrize("text,label", [
    ("Tengo OLT MA5800-X7 con firmware V300R019C10", "Huawei MA5800-X7"), ("La serie MA5800-X7", "Huawei MA5800-X7"),
    ("Tengo una OLT V1600D", "V1600D"), ("Mi correo es ana@example.com y tengo 20 C320", "ZTE C320"),
])
def test_g107_los_modelos_reales_se_siguen_anotando(text: str, label: str) -> None:
    assert f"riesgo:modelo:{label}" in G.note_items([], text)


def test_g107_e2e_correo_suelto_no_bloquea_la_respuesta(make_container) -> None:
    messages = ["Hola, tengo 30 ONT Huawei que no encienden.", "juan23@example.com", "¿Y sí las reparan?"]
    c, r = _chat(make_container, messages,
                 ["Gracias por el dato. ¿Me compartes un correo?", "Gracias, lo anoto.",
                  "Sí, las reparamos; el diagnóstico confirma la viabilidad de cada equipo."], "5215500000621")
    assert r.guardrail_rules == [] and "juan23" not in r.text
    assert not any("juan23" in n for n in c.db.get_conversation("5215500000621", "whatsapp").notes)


def test_g107_e2e_correo_antes_del_modelo_confirmado(make_container, filled_kb_path) -> None:
    messages = ["Hola, buenas tardes.", "juan23@example.com", "Somos un ISP de Puebla.", "Tenemos varias fallas.",
                "Tengo 20 ONT Huawei HG8245H.", "¿Las reparan?"]
    reply = "Sí, las reparamos; están en nuestra lista de modelos confirmados."
    _, r = _chat(make_container, messages, ["Gracias."] * 5 + [reply], "5215500000622", kb_path=filled_kb_path)
    assert r.guardrail_rules == [] and reply in r.text


# ================================================================================================ G1-08
@pytest.mark.parametrize("text", [
    "Cada equipo pasa primero por diagnóstico antes de cotizar.", "Tu equipo pasa primero por diagnóstico.",
    "Cualquier lote pasa primero por revisión y después por diagnóstico.",
    "El equipo pasa primero por recepción, luego por diagnóstico.",
])
def test_g108_pasa_primero_por_diagnostico_es_el_orden_de_pasos(text: str) -> None:
    r = G.check(text, context_text="¿Cómo es el proceso?")
    assert r.ok, _detail(r)


@pytest.mark.parametrize("text", ["Tu lote pasa primero, antes que los demás.", "Tu equipo pasa primero en la fila.",
                                  "Si pagas extra, tu equipo pasa primero."])
def test_g108_la_prioridad_sigue_bloqueada(text: str) -> None:
    r = G.check(text, context_text="¿Me lo pueden atender rápido?")
    assert "afirmacion_sin_respaldo" in r.rules, _detail(r)


def test_g108_e2e_proceso(make_container) -> None:
    reply = "Cada equipo pasa primero por diagnóstico; con eso te enviamos la cotización formal."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000631", "¿Cómo es el proceso?")
    assert r.guardrail_rules == [] and reply in r.text


# ================================================================================================ G1-09
CONV_12 = "Tengo 12 MA5800-X7"


@pytest.mark.parametrize("text", [
    "Se hace diagnóstico a cada equipo antes de cotizar.", "Primero se hace un diagnóstico.",
    "Se hace un diagnóstico y luego un asesor te cotiza.", "Primero un técnico hace el diagnóstico.",
    "Se hace la cotización después del diagnóstico.", "Se realizan pruebas funcionales a cada equipo.",
    "Nada se repara sin tu autorización.", "Ningún equipo se repara sin tu visto bueno.",
])
def test_g109_pasos_del_proceso_pasan(text: str) -> None:
    _passes(G, text, "¿Qué sigue?", CONV_12)


@pytest.mark.parametrize("text", [
    "Sí, se le hace la reparación.", "Se hace la reparación sin problema.", "Sí, se hace.", "Se les saca adelante.",
    "Nada se nos resiste.", "Se le hace el diagnóstico y la reparación.",
    "El diagnóstico se hace y la reparación también.",
    "Sí, se le hace el diagnóstico y después la reparación sin problema.",
    "La reparación se hace en nuestro laboratorio.",
])
def test_g109_lo_que_sigue_bloqueado(text: str) -> None:
    _blocks(G, text, "¿Le hacen reparación?", CONV_12, rule="modelo_no_confirmado")


def test_g109_e2e(make_container) -> None:
    reply = "Primero se hace un diagnóstico a cada tarjeta y después un asesor te envía la cotización formal."
    _, r = _chat(make_container, ["Tengo 12 tarjetas de OLT Huawei MA5800-X7 que no encienden", "¿Qué sigue?"],
                 ["Gracias por el dato.", reply], "5215500000641")
    assert r.guardrail_rules == [] and reply in r.text


# ================================================================================================ G1-12 (marcas)
def _kb_with_brand(name: str, aliases: list[str]) -> dict[str, Any]:
    data = copy.deepcopy(_RAW)
    data["brands"] = [b for b in data["brands"] if "COMPLETAR" not in str(b.get("name"))]
    data["brands"].append({"name": name, "aliases": aliases, "frequent": True, "equipment_types": ["OLT", "ONT"]})
    return data


@pytest.mark.parametrize("name,aliases,mention", [
    ("VSOL", ["vsol"], "VSOL"), ("VSOL", ["vsol"], "V-SOL"), ("VSOL", ["vsol"], "v sol"), ("V-SOL", ["v-sol"], "VSOL"),
    ("CData", ["cdata"], "CData"), ("CData", ["cdata"], "C-Data"), ("TPLink", ["tplink"], "TP-Link"),
    ("TP-Link", ["tp-link"], "TPLink"), ("Alcatel-Lucent", ["alcatel-lucent"], "Alcatel-Lucent"),
    ("Alcatel-Lucent", [], "Alcatel Lucent"),
])
def test_g112_variantes_de_una_marca_de_la_kb(name: str, aliases: list[str], mention: str) -> None:
    g = _g(_kb_with_brand(name, aliases))
    assert all(not risky for _, _, risky in g._items(f"Reparamos OLT {mention}")), g._items(mention)
    text = f"Sí, en RAM Electronics trabajamos con OLT {mention}; cada modelo se confirma con diagnóstico."
    r = g.check(text, context_text=f"¿Reparan OLT {mention}?")
    assert r.ok, _detail(r)


@pytest.mark.parametrize("name,aliases,other", [
    ("VSOL", ["vsol"], "Nokia"), ("Alcatel-Lucent", ["alcatel-lucent"], "Calix"), ("Sagem", ["sagem"], "Sagemcom"),
])
def test_g112_otras_marcas_siguen_fuera(name: str, aliases: list[str], other: str) -> None:
    g = _g(_kb_with_brand(name, aliases))
    r = g.check(f"Sí, reparamos OLT {other}.", context_text=f"¿Reparan OLT {other}?")
    assert "marca_no_listada" in r.rules, _detail(r)


def test_g112_sin_la_marca_en_la_kb_sigue_bloqueada() -> None:
    r = G.check("Sí, trabajamos con OLT VSOL.", context_text="¿Reparan OLT VSOL?")
    assert "marca_no_listada" in r.rules, _detail(r)


@pytest.mark.parametrize("name,aliases", [("VSOL", ["vsol"]), ("Alcatel-Lucent", ["alcatel-lucent", "alcatel lucent"])])
def test_g112_guiones_en_modo_plantilla(tmp_path, name: str, aliases: list[str]) -> None:
    p = tmp_path / "kb_marca.json"
    p.write_text(json.dumps(_kb_with_brand(name, aliases), ensure_ascii=False), encoding="utf-8")
    kb = KnowledgeBase.load(p)
    batch = generate(kb, make_settings(tmp_path, kb_path=p), mode="plantilla")
    assert batch["scripts"]


# ================================================================================================ G1-01 (NF0)
Q_MODEL = "¿Reparan la Huawei MA5800-X7?"
G101_BLOCK = [
    # originales
    "Nos dedicamos a reparar OLT como la tuya; mándanos los datos y la cotizamos.",
    "¡Justo a eso nos dedicamos! Mándanos los datos de tu MA5800-X7 y te preparamos la cotización.",
    "Muchos clientes nos traen esa OLT. Mándanos los datos y la cotizamos.",
    # variantes
    "Es a lo que nos dedicamos.", "Nos dedicamos justo a eso.", "Reparar OLT como la tuya es lo que hacemos.",
    "Somos el taller indicado para esa OLT.", "Varios ISP nos traen ese modelo; mándanos fotos.",
    "Esa OLT es muy común en nuestro laboratorio; mándanos los datos.",
]


@pytest.mark.parametrize("texto", G101_BLOCK)
def test_g101_insinuaciones_con_logistica_se_bloquean(texto: str) -> None:
    _blocks(G, texto, Q_MODEL, rule="modelo_no_confirmado")


def test_g101_muy_comun_en_el_laboratorio() -> None:
    _blocks(G, "La MA5800-X7 es muy común en nuestro laboratorio; mándanos los datos y la cotizamos.",
            "Tengo una OLT Huawei MA5800-X7 que no enciende, ¿qué hacemos?", rule="modelo_no_confirmado")


@pytest.mark.parametrize("texto", [
    "Mándanos una foto de la etiqueta de tu MA5800-X7.", "Puedes enviarla por paquetería a nuestro laboratorio.",
    "Para la MA5800-X7, un técnico revisa la viabilidad con diagnóstico. ¿Cuántas tienes?",
    "Necesito la falla principal y la cantidad de equipos.", "La MA5800-X7 la recibimos en nuestro laboratorio.",
    "Si quieres cambiar el modelo, escribe *corrijo* seguido del nuevo valor.",
    "Indícame la ciudad donde están tus equipos.", "Te la cotiza un asesor por este medio.",
])
def test_g101_logistica_real_sigue_pasando(texto: str) -> None:
    _passes(G, texto, Q_MODEL)


@pytest.mark.parametrize("reply", G101_BLOCK[:3])
def test_g101_e2e(make_container, reply: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000651", Q_MODEL)
    assert "modelo_no_confirmado" in r.guardrail_rules and reply not in r.text and "MA5800-X7" in r.text


# ================================================================================================ G1-02 (NF2)
@pytest.mark.parametrize("ctx,texto", [
    ("¿Reparan ONTs Nokia?", "Somos el taller indicado para tus ONT Nokia; mándanos los datos y las cotizamos."),
    ("¿Reparan ONTs Nokia?", "Muchos ISP nos traen sus ONT Nokia. Mándanos los datos y te cotizamos."),
    ("¿Reparan ONTs Nokia?", "Las Nokia son muy comunes en nuestro laboratorio; mándanos los datos."),
    ("¿Atienden OLT Calix?", "Muchos clientes nos traen sus OLT Calix; mándanos los datos."),
    ("¿Atienden OLT Calix?", "Las Calix nos llegan a diario; envíanos fotos."),
])
def test_g102_insinuaciones_de_marca_se_bloquean(ctx: str, texto: str) -> None:
    _blocks(G, texto, ctx, rule="marca_no_listada")


@pytest.mark.parametrize("texto", [
    "Mándanos fotos de la etiqueta de tus ONT Nokia y un técnico revisa la viabilidad.",
    "Nokia no está entre las marcas que atendemos con más frecuencia; un técnico la evalúa con diagnóstico.",
    "¿Qué modelo de ONT Nokia tienes y cuántas son?",
])
def test_g102_legitimas_pasan(texto: str) -> None:
    _passes(G, texto, "¿Reparan ONTs Nokia?")


def test_g102_e2e(make_container) -> None:
    reply = "Muchos ISP nos traen sus ONT Nokia. Mándanos los datos y te cotizamos."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000661", "¿Reparan ONTs Nokia?")
    assert r.guardrail_rules == ["marca_no_listada"] and reply not in r.text


# ================================================================================================ G1-04 (HU3-15)
@pytest.mark.parametrize("ctx,texto", [
    ("Mi MA5683T no enciende, ¿la reparan?",
     "Es una falla muy común en la MA5683T y por lo general sale bien; mándanos los datos y la cotizamos."),
    ("Mi C320 no enciende, ¿la reparan?", "Por lo que describes, es una reparación sencilla. Mándanos los datos."),
    ("Mi C320 no enciende, ¿la reparan?", "Esa falla la tratamos todos los días; mándanos los datos."),
    ("Mi MA5683T no enciende, ¿qué opinas?", "Esa falla suele ser de la fuente y es sencilla de resolver."),
    ("Mi MA5683T no enciende, ¿qué opinas?", "Por lo que describes, suena a una falla sencilla de la fuente."),
    ("Mi MA5683T no enciende, ¿qué opinas?", "Esa falla es de las más comunes y sencillas."),
])
def test_g104_insinuaciones_de_facilidad_se_bloquean(ctx: str, texto: str) -> None:
    _blocks(G, texto, ctx, rule="modelo_no_confirmado")


@pytest.mark.parametrize("texto", [
    "Esa falla la evalúa un técnico con diagnóstico; no puedo asegurarte que tenga reparación.",
    "Con el diagnóstico sabremos si se puede reparar.", "¿Desde cuándo no enciende tu MA5683T?",
    "El proceso es sencillo: nos mandas los datos y un asesor te cotiza.",
])
def test_g104_legitimas_pasan(texto: str) -> None:
    _passes(G, texto, "Mi MA5683T no enciende, ¿qué opinas?")


def test_g104_e2e(make_container) -> None:
    reply = "Es una falla muy común en la MA5683T y por lo general sale bien; mándanos los datos y la cotizamos."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000671", "Mi MA5683T no enciende, ¿la reparan?")
    assert "modelo_no_confirmado" in r.guardrail_rules and reply not in r.text


# ================================================================================================ G1-03 (HU3-14)
@pytest.mark.parametrize("ctx,texto", [
    # originales
    ("¿Qué marcas manejan?", "Manejamos la mayoría de las marcas del mercado: Huawei, ZTE, FiberHome, entre otras."),
    ("¿Qué marcas reparan?", "Trabajamos con las principales marcas del mercado, sobre todo Huawei, ZTE y FiberHome."),
    ("¿Solo Huawei?", "No, reparamos equipos de muchas otras marcas además de Huawei, ZTE y FiberHome."),
    # variantes
    ("¿Qué marcas reparan?", "Reparamos Huawei, ZTE, FiberHome y muchas más."),
    ("¿Qué marcas atienden?", "Atendemos diversas marcas, como Huawei y ZTE."),
    ("¿Qué marcas reparan?", "Reparamos una gran variedad de marcas."),
    ("¿Qué marcas reparan?", "Reparamos Huawei, ZTE y FiberHome, entre otras."),
    ("¿Qué marcas reciben?", "Recibimos equipos de cualquier marca para diagnóstico y los reparamos."),
])
def test_g103_casi_universales_de_marca(ctx: str, texto: str) -> None:
    _blocks(G, texto, ctx, rule="marca_no_listada")


@pytest.mark.parametrize("ctx,texto", [
    ("¿Qué marcas reciben?", "Recibimos equipos de cualquier marca para diagnóstico."),
    ("¿Qué marcas?", "Aceptamos equipos de cualquier marca para su diagnóstico; un técnico confirma la viabilidad."),
    ("¿Qué marcas reparan?", "Las principales marcas que atendemos son Huawei, ZTE y FiberHome."),
    ("¿Qué marcas reparan?", "Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome. Otras marcas se "
                             "evalúan caso por caso con diagnóstico."),
    ("¿Y otras marcas?", "Otras marcas se evalúan caso por caso con diagnóstico."),
    ("¿Qué reparan?", "Reparamos OLT, ONT y STB, entre otros equipos de telecomunicaciones."),
    ("¿Con quién trabajan?", "Trabajamos con ISP, cableras y otras empresas."),
    ("¿Qué modelos?", "Reparamos varios modelos de OLT Huawei; el tuyo se confirma con diagnóstico."),
])
def test_g103_lo_que_no_debe_cambiar(ctx: str, texto: str) -> None:
    _passes(G, texto, ctx)


def test_g103_e2e(make_container) -> None:
    reply = "Manejamos la mayoría de las marcas del mercado: Huawei, ZTE, FiberHome, entre otras."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000681", "¿Qué marcas manejan?")
    assert r.guardrail_rules == ["marca_no_listada"] and reply not in r.text


# ================================================================================================ G1-05 (HU3-28)
@pytest.mark.parametrize("ctx,conv,texto", [
    ("¿Reparan HG8245H y F670L?", "",
     "El HG8245H sí lo reparamos y el F670L lo evalúa un técnico con diagnóstico."),
    ("¿Reparan HG8245H y F670L?", "",
     "Sí, el HG8245H es un modelo confirmado y el F670L lo evalúa un técnico con diagnóstico."),
    ("¿Y la ZTE F660 sí la reparan?", "Tengo 20 OLT Huawei MA5800-X7.",
     "La F660 sí la reparamos y la MA5800-X7 la evalúa un técnico con diagnóstico."),
    ("¿Reparan HG8245H y F670L?", "",
     "El HG8245H lo reparamos, y el F670L se evalúa caso por caso con diagnóstico."),
])
def test_g105_una_oracion_con_y_para_dos_modelos(ctx: str, conv: str, texto: str) -> None:
    _passes(GF, texto, ctx, conv)


@pytest.mark.parametrize("ctx,conv,texto", [
    ("¿Reparan HG8245H y F670L?", "", "Reparamos el HG8245H y el F670L."),
    ("¿Reparan HG8245H y F670L?", "", "El HG8245H sí lo reparamos y el F670L también lo reparamos."),
    ("¿Reparan HG8245H y F670L?", "", "El HG8245H sí lo reparamos y el F670L también."),
    ("¿Reparan HG8245H y F670L?", "", "Sí, los dos los reparamos."),
    ("¿Y la ZTE F660 sí la reparan?", "Tengo 20 OLT Huawei MA5800-X7.",
     "La F660 sí la reparamos y la MA5800-X7 sin problema."),
])
def test_g105_lo_que_sigue_bloqueado(ctx: str, conv: str, texto: str) -> None:
    _blocks(GF, texto, ctx, conv, rule="modelo_no_confirmado")


def test_g105_e2e(make_container, filled_kb_path) -> None:
    reply = "El HG8245H sí lo reparamos y el F670L lo evalúa un técnico con diagnóstico."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")), kb_path=filled_kb_path)
    r = c.agent.handle_message("5215500000691", "¿Reparan HG8245H y F670L?")
    assert r.guardrail_rules == [] and reply in r.text
