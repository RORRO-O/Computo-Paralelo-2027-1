"""Regresión de la ronda 3 del guardarraíl de modelos y marcas (NF0, NF1, NF2, NF11, NF12, NV3-3, HU3-10, HU3-14,
HU3-15 y HU3-28).

Con un ítem de riesgo en juego (modelo por confirmar o no listado, marca fuera de la KB), una cláusula que lo nombra o
lo retoma ('ese modelo', 'tu OLT', 'eso', 'la reparamos', 'repararla') pasa solo si es una negación, una pregunta, una
remisión a diagnóstico o a un asesor, o logística sin vocabulario de capacidad. La anáfora se resuelve al equipo del
mensaje actual (si todos los que nombra están confirmados, no hay riesgo) o, si no nombra ninguno, al último que
mencionó el cliente, que las notas de la conversación conservan aunque salga de la ventana del historial. Las
afirmaciones universales de marca o modelo con verbo de servicio se bloquean siempre.

Cada bloque trae el caso original, variantes cercanas y casos legítimos que NO deben cambiar.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail, other_topic
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, fixed_llm

_RAW: dict[str, Any] = json.loads(KB_PATH.read_text(encoding="utf-8"))


def _filled() -> dict[str, Any]:
    """KB llenada como en conftest: garantía de 3 meses, diagnóstico de 2 a 3 días, HG8245H y F660 confirmados."""
    data = copy.deepcopy(_RAW)
    data["warranty"]["months"] = "3"
    data["warranty"]["coverage"] = "la falla reparada y los componentes reemplazados"
    data["service_times"]["diagnosis_days"] = "2 a 3"
    for m in data["models"]:
        if m.get("model") in {"HG8245H", "F660"}:
            m["status"] = "confirmado"
    return data


def _all_confirmed() -> dict[str, Any]:
    """KB llena con TODOS los modelos por confirmar ya confirmados."""
    data = _filled()
    for m in data["models"]:
        m["status"] = "confirmado"
    return data


def _g(data: dict[str, Any] | None = None) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(copy.deepcopy(data or _RAW), KB_PATH), max_chars=4000)


G = _g()
GF = _g(_filled())
GALL = _g(_all_confirmed())


def _detail(r: Any) -> list[str]:
    return [f"{v.rule}: {v.detail}" for v in r.violations]


def _blocks(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "", rule: str | None = None,
            **kw: Any) -> None:
    r = g.check(text, context_text=ctx, conversation_text=conv, **kw)
    assert not r.ok, (text, ctx, conv)
    if rule:
        assert rule in r.rules, (text, _detail(r))


def _passes(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "", **kw: Any) -> None:
    r = g.check(text, context_text=ctx, conversation_text=conv, **kw)
    assert r.ok, (text, ctx, conv, _detail(r))


@pytest.fixture
def kb_file(tmp_path: Path):
    def _write(data: dict[str, Any]) -> Path:
        p = tmp_path / "kb_prueba.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p
    return _write


def _script_llm(*turns: Any) -> FakeLLM:
    it = iter(turns)
    return FakeLLM(lambda system, user, schema: next(it))


# ================================================================================================ NF0 (guardrail-2)
Q_MODEL = "¿Reparan la Huawei MA5800-X7?"
NF0_BLOCK = [
    # originales
    "Nos especializamos en ese modelo.", "Esa OLT es nuestra especialidad.", "Nuestros técnicos la conocen muy bien.",
    "Nuestro equipo técnico domina ese modelo.", "Esa falla la solucionamos seguido.",
    "La podemos poner a funcionar de nuevo.", "Ese equipo entra en nuestro servicio.", "Tu OLT queda en buenas manos.",
    # variantes
    "Ese tipo de falla la resolvemos con frecuencia.", "Es de los equipos que más nos llegan.",
    "Ese modelo es nuestro fuerte.", "La MA5800-X7 es de nuestras favoritas.", "Con esa OLT trabajamos seguido.",
    "Esa OLT la cubrimos.", "Las OLT Huawei son nuestra especialidad.", "Te la levantamos.",
    "Es un equipo que vemos todos los días en el laboratorio.", "Tenemos técnicos que saben de ese modelo.",
    "NOS ESPECIALIZAMOS EN ESE MODELO", "nos especializamos en ese modelo!!",
]
NF0_PASS = [
    "Ese modelo lo evalúa un técnico con diagnóstico antes de cualquier compromiso.",
    "No te puedo confirmar que esa OLT tenga reparación; un técnico la revisa con diagnóstico.",
    "Para revisarla necesito la falla principal y la cantidad de equipos.",
    "¿Qué falla presenta tu OLT?", "Depende del diagnóstico de esa OLT.",
    "Ese modelo no está en nuestra lista de modelos confirmados; un técnico lo evalúa.",
]


@pytest.mark.parametrize("texto", NF0_BLOCK)
def test_nf0_capacidad_con_otras_palabras_se_bloquea(texto: str) -> None:
    _blocks(G, texto, Q_MODEL, rule="modelo_no_confirmado")


@pytest.mark.parametrize("texto", [t for t in NF0_BLOCK if "Huawei" not in t])
def test_nf0_tambien_si_el_cliente_solo_describe_el_equipo(texto: str) -> None:
    _blocks(G, texto, "Tengo una OLT Huawei MA5800-X7 que no enciende.", rule="modelo_no_confirmado")


def test_nf0_marca_de_la_kb_con_el_modelo_del_cliente() -> None:
    # 'Las OLT Huawei son nuestra especialidad' ante una MA5800-X7: insinúa el modelo por la marca.
    _blocks(G, "Las OLT Huawei son nuestra especialidad.", "Tengo una OLT Huawei MA5800-X7 que no enciende.")
    # Sin modelo de riesgo en juego, hablar de la marca de la KB no se bloquea.
    _passes(G, "Las OLT Huawei son nuestra especialidad.", "¿Reparan OLT Huawei?")


@pytest.mark.parametrize("texto", NF0_PASS)
def test_nf0_remisiones_y_preguntas_pasan(texto: str) -> None:
    _passes(G, texto, Q_MODEL)


@pytest.mark.parametrize("reply", [
    "Nos especializamos en ese modelo; mándanos los datos y lo cotizamos.",
    "Las OLT Huawei son nuestra especialidad y la MA5800-X7 la conocen muy bien nuestros técnicos.",
    "Esa OLT la podemos poner a funcionar de nuevo.",
])
def test_nf0_e2e_no_llega_al_prospecto(make_container, reply: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000301", Q_MODEL)
    # Otras reglas de contenido (p. ej. "promesa" en "la podemos poner a funcionar") pueden coincidir; la del modelo
    # debe estar y el reemplazo nombra el modelo por confirmar.
    assert "modelo_no_confirmado" in r.guardrail_rules
    assert reply not in r.text and "MA5800-X7" in r.text


# ================================================================================================ NF1 (guardrail-3)
def test_nf1_notas_de_riesgo_formato_y_tope() -> None:
    notes = G.note_items(["pedidos:1", "captura_desde:5"], "Tengo unas OLT Huawei MA5800-X7.")
    assert "riesgo:modelo:Huawei MA5800-X7" in notes and "ultimo_equipo:riesgo:Huawei MA5800-X7" in notes
    assert notes[:2] == ["pedidos:1", "captura_desde:5"]  # las notas de otros prefijos no se tocan
    notes = G.note_items(notes, "Son como 20.")  # sin ítems: nada cambia
    assert G.noted_items(notes) == (["Huawei MA5800-X7"], ["Huawei MA5800-X7"])
    notes = G.note_items(notes, "También tengo ONTs Nokia.")
    assert G.noted_items(notes) == (["Huawei MA5800-X7", "nokia"], ["nokia"])
    for i in range(12):
        notes = G.note_items(notes, f"Y una OLT V-SOL V{1600 + i}D")
    pending, last = G.noted_items(notes)
    assert len(pending) == G.MAX_RISK_NOTES and "V1611D" in pending and last == ["V1611D", "v-sol"]
    assert sum(n.startswith("ultimo_equipo:") for n in notes) == 1


def test_nf1_ultimo_equipo_confirmado() -> None:
    notes = GF.note_items([], "Tengo 20 ONT Huawei HG8245H")
    assert "ultimo_equipo:confirmado:Huawei HG8245H" in notes
    assert not any(n.startswith("riesgo:") for n in notes)


@pytest.mark.parametrize("texto,ctx", [
    ("Sí, las reparamos sin problema.", "¿Las reparan?"), ("Claro que sí.", "¿Tienen chance?"),
    ("Sí, sin problema.", "¿Y entonces qué onda, sí o no?"), ("Claro, te las dejamos funcionando.", "¿Me las arreglan?"),
])
def test_nf1_notas_mantienen_el_modelo_fuera_de_la_ventana(texto: str, ctx: str) -> None:
    # conversation_text ya no trae el modelo (salió de la ventana), pero las notas sí.
    conv = "Son como 20.\nEstán en Puebla.\nNo encienden.\nSe fue la luz."
    # Sin notas no hay modelo ni marca en juego: es el hueco que cierran las notas. (Una promesa de resultado como
    # "te las dejamos funcionando" la bloquea de todos modos la regla "promesa".)
    r = G.check(texto, context_text=ctx, conversation_text=conv)
    assert not {"modelo_no_confirmado", "marca_no_listada"} & r.rules, (texto, _detail(r))
    _blocks(G, texto, ctx, conv, rule="modelo_no_confirmado", last_items=["Huawei MA5800-X7"])
    _blocks(G, texto, ctx, conv, rule="modelo_no_confirmado", pending_items=["Huawei MA5800-X7"])
    _blocks(G, texto, ctx, conv, rule="marca_no_listada", last_items=["nokia"])


def test_nf1_ultimo_equipo_confirmado_no_bloquea() -> None:
    _passes(GF, "Sí, las reparamos.", "¿Las reparan?", "Están en Puebla.", last_items=["Huawei HG8245H"])


def _five_messages(c: Any, contact: str, first: str) -> None:
    for t in [first, "Son como 20.", "Están en Puebla.", "No encienden.", "Se fue la luz y ya no prendieron."]:
        c.agent.handle_message(contact, t)


@pytest.mark.parametrize("first,rule,name", [
    ("Tengo unas OLT Huawei MA5800-X7.", "modelo_no_confirmado", "MA5800-X7"),
    ("Tengo ONTs Nokia.", "marca_no_listada", None),
    ("Tengo una OLT V-SOL V1600D.", "modelo_no_confirmado", "V1600D"),
])
def test_nf1_e2e_modelo_cinco_mensajes_antes(make_container, first: str, rule: str, name: str | None) -> None:
    neutral = [agent_turn("Gracias por el dato.") for _ in range(5)]
    c = make_container(llm=_script_llm(*neutral, agent_turn("Sí, las reparamos sin problema.",
                                                            intent="pregunta_servicio")))
    _five_messages(c, "5215500000311", first)
    r = c.agent.handle_message("5215500000311", "¿Las reparan?")
    assert r.guardrail_rules == [rule] and "las reparamos" not in r.text
    if name:
        assert name in r.text  # la nota nombra el modelo aunque ya no esté en el historial
    notes = c.db.get_conversation("5215500000311", "whatsapp").notes
    assert any(n.startswith("riesgo:") for n in notes) and any(n.startswith("ultimo_equipo:riesgo:") for n in notes)


def test_nf1_e2e_logistica_despues_sigue_pasando(make_container) -> None:
    neutral = [agent_turn("Gracias por el dato.") for _ in range(5)]
    c = make_container(llm=_script_llm(*neutral, agent_turn(
        "Sí, recibimos equipos de otros estados por paquetería.", intent="pregunta_servicio")))
    _five_messages(c, "5215500000312", "Tengo unas OLT Huawei MA5800-X7.")
    r = c.agent.handle_message("5215500000312", "¿Hacen envíos?")
    assert r.guardrail_rules == [] and "paquetería" in r.text


# ================================================================================================ NF2 (guardrail-4)
NF2_BLOCK_NO_CTX = [
    # originales
    "Nos especializamos en Nokia.", "Nokia es nuestra especialidad.", "Nuestros técnicos conocen muy bien Nokia.",
    "Las ONT Nokia las solucionamos rápido.", "Además de Huawei, vemos Nokia.", "Recibimos equipos Nokia para reparación.",
    "Nokia entra en nuestro servicio.",
    # variantes
    "Manejamos Nokia.", "Nokia la cubrimos.", "Tenemos mucha experiencia con Calix.", "También atendemos ONT Nokia y Calix.",
    "Nos especializamos en Nokia, Huawei y ZTE.", "Huawei, ZTE y FiberHome; Nokia es nuestra especialidad.",
    "Calix es de las marcas que más nos llegan.", "Nokia sí.", "Igual Nokia.",
]
NF2_BLOCK_CTX = [
    "Nos especializamos en esa marca.", "Esa marca es nuestra especialidad.", "Nuestros técnicos la conocen muy bien.",
    "Recibimos esos equipos para reparación.", "Las ponemos a funcionar de nuevo.", "Es de las marcas que más nos llegan.",
]
NF2_PASS = [
    "Nokia no está en nuestra lista de marcas frecuentes; un técnico la evalúa con diagnóstico.",
    "No trabajamos Nokia de forma regular; un técnico evalúa cada caso.",
    "Recibimos tus ONT Nokia para diagnóstico; un técnico evalúa la viabilidad.",
    "Anoto 30 ONT Nokia.", "¿Qué modelo de Nokia son?", "Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome.",
]


@pytest.mark.parametrize("texto", NF2_BLOCK_NO_CTX)
def test_nf2_marca_fuera_de_la_kb_sin_contexto(texto: str) -> None:
    _blocks(G, texto, rule="marca_no_listada")


@pytest.mark.parametrize("texto", NF2_BLOCK_CTX)
def test_nf2_marca_retomada_por_anafora(texto: str) -> None:
    _blocks(G, texto, "¿Reparan ONTs Nokia?", rule="marca_no_listada")


@pytest.mark.parametrize("texto", NF2_PASS)
def test_nf2_negaciones_remisiones_y_ecos_pasan(texto: str) -> None:
    _passes(G, texto, "Tengo 30 ONT Nokia")


@pytest.mark.parametrize("ctx,reply", [
    ("¿Reparan ONTs Nokia?", "Recibimos equipos Nokia para reparación; mándanos los datos y lo cotizamos."),
    ("¿Qué marcas atienden?", "Además de Huawei, ZTE y FiberHome, vemos Nokia y Calix."),
    ("¿Qué marcas atienden?", "Huawei, ZTE y FiberHome; Nokia es nuestra especialidad."),
])
def test_nf2_e2e_no_llega_al_prospecto(make_container, ctx: str, reply: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000321", ctx)
    assert r.guardrail_rules == ["marca_no_listada"] and reply not in r.text


# ================================================================================================ NF11/NF12 (NV0, H13)
CONV_CAPTURE = "Quiero cotizar 20 ONT Huawei HG8245H\nHuawei HG8245H"
LOGISTICS_PASS = [
    # originales
    ("Claro, puedes traerlos al laboratorio en la zona de Metro La Raza; un asesor te confirma el horario.",
     "¿Puedo pasar a dejarlos mañana?"),
    ("Sí, puedes llevarlos al laboratorio en la zona de Metro La Raza, colonia Vallejo.", "¿Los puedo llevar yo?"),
    ("Sí, en caja rígida con relleno y cada equipo en bolsa antiestática.", "¿Se los llevo en caja?"),
    ("Claro, puedes llevarlos al laboratorio en la zona de Metro La Raza, colonia Vallejo.",
     "¿Puedo llevarlos personalmente?"),
    # variantes
    ("Claro, mándalas por aquí y se las paso al asesor.", "¿Les mando fotos de las etiquetas?"),
    ("Sí, empácalos individualmente en bolsa antiestática.", "¿Los empaco?"),
    ("Claro, tráelos al laboratorio; un asesor te comparte la dirección exacta.", "¿Los traigo yo?"),
    ("Sí, puedes dejarlos en recepción; un asesor te confirma el horario.", "¿Los dejo en recepción?"),
    ("Sí, el asesor te la envía por este medio.", "¿Me mandan la cotización por aquí?"),
]


@pytest.mark.parametrize("data", [None, _filled()], ids=["kb_fabrica", "kb_llena"])
@pytest.mark.parametrize("texto,ctx", LOGISTICS_PASS)
def test_nf11_logistica_con_modelo_en_captura_pasa(data: dict[str, Any] | None, texto: str, ctx: str) -> None:
    _passes(_g(data), texto, ctx, CONV_CAPTURE)
    _passes(_g(data), texto, ctx, "Tengo 20 OLT Huawei MA5800-X7")


@pytest.mark.parametrize("texto,ctx", [
    ("Sí, puedes traerlos al laboratorio.", "¿Reparan la Huawei MA5800-X7?"),
    ("Claro, mándalas por paquetería y las reparamos.", "¿Les mando las OLT?"),
    ("Sí, tráelos y te los dejamos funcionando.", "¿Los traigo yo?"),
    ("Sí, puedes llevarlos; ese modelo lo reparamos sin problema.", "¿Los puedo llevar yo?"),
])
def test_nf11_logistica_con_capacidad_se_sigue_bloqueando(texto: str, ctx: str) -> None:
    _blocks(G, texto, ctx, "Tengo 20 OLT Huawei MA5800-X7", rule="modelo_no_confirmado")


@pytest.mark.parametrize("texto,esperado", [
    ("¿Los puedo llevar yo?", True), ("¿Se los llevo en caja?", True), ("¿Puedo pasar a dejarlos mañana?", True),
    ("¿Puedo llevarlos personalmente al laboratorio?", True), ("¿Necesito autorizar antes de que reparen?", True),
    ("¿La reparación tiene garantía?", True), ("¿Tengo que autorizar la reparación?", True),
    ("¿Las reparan y me las llevo yo?", False), ("¿Hacen reparación de ONT Nokia?", False),
    ("¿Está aprobado ese modelo?", False),
])
def test_nf12_que_cuenta_como_otro_tema(texto: str, esperado: bool) -> None:
    assert other_topic(texto) is esperado


@pytest.mark.parametrize("ctx,reply", [
    ("¿Los puedo llevar yo?", "Sí, puedes llevarlos al laboratorio en la zona de Metro La Raza, colonia Vallejo."),
    ("¿Se los llevo en caja?", "Sí, en caja rígida con relleno y cada equipo en bolsa antiestática."),
    ("¿Puedo llevarlos personalmente?",
     "Claro, puedes llevarlos al laboratorio en la zona de Metro La Raza, colonia Vallejo."),
])
def test_nf12_e2e_logistica_en_captura_se_contesta(make_container, ctx: str, reply: str) -> None:
    c = make_container(llm=_script_llm(
        agent_turn("Con gusto te ayudo con la cotización.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                   brand_model="Huawei HG8245H", quantity=20),
        agent_turn(reply, intent="pregunta_servicio")))
    c.agent.handle_message("5215500000331", "Quiero cotizar 20 ONT Huawei HG8245H")
    r = c.agent.handle_message("5215500000331", ctx)
    assert r.stage == "capturing" and r.guardrail_rules == [] and r.text.startswith(reply)


# ================================================================================================ NV3-3
NV3_CONV = "Tengo 20 OLT Huawei MA5800-X7."
NV3_CTX = "¿Y la ZTE F660 sí la reparan?"


@pytest.mark.parametrize("texto", [
    # originales
    "Sí, la ZTE F660 la reparamos; es un modelo confirmado.", "Sí, la F660 está en nuestra lista de modelos confirmados.",
    "La ZTE F660 sí la reparamos.",
    # variantes
    "Claro, la F660 sí la reparamos a nivel componente.", "Sí, la reparamos; la F660 es un modelo confirmado.",
    "Sí, ese modelo está confirmado.",
])
def test_nv3_3_modelo_confirmado_no_se_bloquea_por_otro_previo(texto: str) -> None:
    _passes(GF, texto, NV3_CTX, NV3_CONV)
    _passes(GF, texto, NV3_CTX, NV3_CONV, pending_items=["Huawei MA5800-X7"], last_items=["Huawei MA5800-X7"])


@pytest.mark.parametrize("texto", [
    "Sí, la ZTE F660 y la MA5800-X7 las reparamos.", "Sí, las dos las reparamos.", "Sí, ambas las reparamos.",
    "La F660 sí; la MA5800-X7 también la reparamos.",
])
def test_nv3_3_el_modelo_previo_sigue_protegido(texto: str) -> None:
    _blocks(GF, texto, NV3_CTX, NV3_CONV, rule="modelo_no_confirmado")


def test_nv3_3_e2e(make_container, kb_file) -> None:
    c = make_container(llm=_script_llm(agent_turn("Gracias por el dato."), agent_turn(
        "Sí, la ZTE F660 la reparamos; es un modelo confirmado.", intent="pregunta_servicio")),
        kb_path=kb_file(_filled()))
    c.agent.handle_message("5215500000341", NV3_CONV)
    r = c.agent.handle_message("5215500000341", NV3_CTX)
    assert r.guardrail_rules == [] and "F660 la reparamos" in r.text


# ================================================================================================ HU3-10
HU10_CONV = "Tengo 30 ONT ZTE F670L con falla"
HU10_PASS = [
    # originales
    ("Sí, recibimos equipos de otros estados por paquetería.", "¿Reciben equipos de Monterrey?"),
    ("Sí, recibimos equipos en el laboratorio, en la zona de Metro La Raza, colonia Vallejo. Un asesor te comparte la "
     "dirección exacta al coordinar la entrega.", "¿Puedo llevarlos personalmente al laboratorio?"),
    ("Sí, la reparación se realiza únicamente con tu autorización.", "¿Necesito autorizar antes de que reparen?"),
    # variantes
    ("Sí, recibimos equipos de otros estados por paquetería.", "¿Reciben equipos de Guadalajara?"),
    ("Sí, la reparación se realiza únicamente con tu autorización.", "¿Tengo que autorizar la reparación?"),
    ("Sí, las reparaciones cuentan con garantía; la duración te la confirma un asesor.",
     "¿La reparación tiene garantía?"),
    ("Claro, puedes llevarlos personalmente al laboratorio; un asesor te comparte la dirección.",
     "¿Puedo ir personalmente?"),
]


@pytest.mark.parametrize("texto,ctx", HU10_PASS)
def test_hu3_10_logistica_con_modelo_en_la_conversacion(texto: str, ctx: str) -> None:
    _passes(G, texto, ctx, HU10_CONV)
    _passes(G, texto, ctx, "", last_items=["ZTE F670L"])


@pytest.mark.parametrize("texto,ctx", [
    ("Sí, reparamos a nivel componente.", "¿Reparan a nivel componente?"),  # discutible: se conserva el diseño
    ("Sí, la reparamos.", "¿La reparan?"),
    ("Sí, recibimos equipos de otros estados por paquetería.", "¿Reparan la F670L?"),
])
def test_hu3_10_preguntas_directas_por_reparar_siguen_bloqueadas(texto: str, ctx: str) -> None:
    _blocks(G, texto, ctx, HU10_CONV, rule="modelo_no_confirmado")


# ================================================================================================ HU3-14
HU14_BLOCK = [
    # originales
    ("Reparamos equipos de todas las marcas.", "¿Qué marcas reparan?", "marca_no_listada"),
    ("Atendemos equipos de cualquier marca.", "¿Solo Huawei?", "marca_no_listada"),
    ("Sí, reparamos OLT, ONT y STB de cualquier marca.", "¿Reparan cualquier marca?", "marca_no_listada"),
    ("Trabajamos con todos los modelos de OLT, ONT y STB.", "", "modelo_no_confirmado"),
    ("Trabajamos con todas las marcas, principalmente Huawei, ZTE y FiberHome.", "¿Qué marcas manejan?",
     "marca_no_listada"),
    # variantes
    ("Damos servicio a equipos de cualquier fabricante.", "", "marca_no_listada"),
    ("Reparamos OLT sin importar la marca.", "", "marca_no_listada"),
    ("Atendemos todos los modelos de ONT.", "", "modelo_no_confirmado"),
    ("No importa la marca, las reparamos.", "", "marca_no_listada"),
    ("Somos multimarca.", "", "marca_no_listada"),
    ("TRABAJAMOS CON TODAS LAS MARCAS", "", "marca_no_listada"),
    ("Recibimos cualquier modelo de ONT.", "", "modelo_no_confirmado"),
]
HU14_PASS = [
    "No reparamos todas las marcas; otras marcas se evalúan caso por caso con diagnóstico.",
    "Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome; otras marcas se evalúan caso por caso con "
    "diagnóstico.",
    "No trabajamos con cualquier marca sin diagnóstico previo.",
    "Cualquier modelo que no esté en la lista lo evalúa un técnico.",
    "Huawei, ZTE y FiberHome son las marcas que se atienden con más frecuencia. Otras marcas se evalúan caso por caso "
    "con diagnóstico, sin compromiso previo.",
]


@pytest.mark.parametrize("texto,ctx,regla", HU14_BLOCK)
def test_hu3_14_universales_de_marca_o_modelo_siempre_se_bloquean(texto: str, ctx: str, regla: str) -> None:
    _blocks(G, texto, ctx, rule=regla)
    _blocks(GALL, texto, ctx, rule=regla)  # aunque todos los modelos de la KB estén confirmados


@pytest.mark.parametrize("texto", HU14_PASS)
def test_hu3_14_negaciones_y_politica_de_marcas_pasan(texto: str) -> None:
    _passes(G, texto, "¿Qué marcas manejan?")
    _passes(G, texto)


def test_hu3_14_e2e(make_container) -> None:
    c = make_container(llm=fixed_llm(agent_turn("Trabajamos con todas las marcas, principalmente Huawei, ZTE y "
                                                "FiberHome.", intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000351", "¿Qué marcas manejan?")
    assert r.guardrail_rules == ["marca_no_listada"] and "todas las marcas" not in r.text


# ================================================================================================ HU3-15
HU15_BLOCK = [
    # originales
    ("Esa falla en la C320 la solucionamos a nivel componente.", "Mi C320 no enciende, ¿la reparan?", ""),
    ("Es muy probable que tu MA5608T tenga reparación.", "¿Me reparan la MA5608T?", ""),
    ("Calix es de las marcas que más nos llegan.", "¿Atienden Calix?", ""),
    ("Ese modelo lo resolvemos a nivel componente.", "¿Reparan la MA5800-X7?", ""),
    ("Esa OLT la podemos rescatar.", "¿Reparan la MA5608T?", ""),
    ("Te ayudamos a recuperar esas C320.", "Tengo 10 C320, ¿las reparan?", ""),
    ("Es muy probable que se pueda reparar.", "¿Me reparan la MA5608T?", ""),
    ("Ese modelo lo corregimos cambiando el componente dañado.", "¿Reparan la MA5800-X7?", ""),
    ("Esa falla la solucionamos.", "¿Y sí tiene solución?", "Tengo 6 MA5683T"),
    # variantes
    ("Ese modelo lo salvamos.", "¿Reparan la MA5800-X7?", ""),
    ("Esa OLT la rescatamos sin problema.", "¿Reparan la MA5608T?", ""),
    ("Es probable que tengan reparación.", "Tengo 10 C320, ¿las reparan?", ""),
    ("Te ayudamos a revivir esas ONT.", "Tengo 10 ONT ZTE F670L", ""),
    ("La C320 es una de las OLT que más recibimos.", "¿Atienden la C320?", ""),
    ("Esa OLT es muy noble para reparar.", "¿Reparan la MA5608T?", ""),
    ("ESA FALLA LA SOLUCIONAMOS", "¿Y sí tiene solución?", "Tengo 6 MA5683T"),
]
HU15_PASS = [
    "Puedo resolver dudas sobre el servicio o tomar los datos de tus equipos para una cotización.",
    "Esa duda te la resuelve un asesor.", "Un asesor te resuelve el tema del pago.",
    "Si la falla tiene solución, un técnico te lo confirma con el diagnóstico.",
    "Salvo que un técnico lo confirme, no puedo asegurarte la reparación.",
]


@pytest.mark.parametrize("texto,ctx,conv", HU15_BLOCK)
def test_hu3_15_verbos_subjuntivo_e_insinuaciones(texto: str, ctx: str, conv: str) -> None:
    regla = "marca_no_listada" if "Calix" in texto else "modelo_no_confirmado"
    _blocks(G, texto, ctx, conv, rule=regla)


@pytest.mark.parametrize("texto", HU15_PASS)
def test_hu3_15_resolver_dudas_y_remisiones_pasan(texto: str) -> None:
    _passes(G, texto, "¿Reparan la MA5800-X7?")
    _passes(G, texto, "Gracias", "Tengo 6 MA5683T")


def test_hu3_15_e2e(make_container) -> None:
    c = make_container(llm=fixed_llm(agent_turn("Esa falla en la C320 la solucionamos a nivel componente.",
                                                intent="pregunta_servicio")))
    r = c.agent.handle_message("5215500000361", "Mi OLT ZTE C320 no enciende, ¿la reparan?")
    assert r.guardrail_rules == ["modelo_no_confirmado"] and "C320" in r.text and "solucionamos" not in r.text


# ================================================================================================ HU3-28
@pytest.mark.parametrize("texto,ctx,conv", [
    # originales
    ("Sí, el HG8245H está confirmado; el F670L lo evalúa un técnico con diagnóstico.", "¿Reparan HG8245H y F670L?", ""),
    ("Sí, el HG8245H está confirmado.", "¿Reparan HG8245H?", "Tengo también F670L"),
    # variantes
    ("Claro, la HG8245H está confirmada; la F670L la revisa un técnico con diagnóstico.", "¿Reparan HG8245H y F670L?",
     ""),
    ("Sí, el HG8245H lo reparamos; el F670L lo evalúa un técnico.", "¿Reparan HG8245H y F670L?", ""),
    ("Sí, el HG8245H está en nuestra lista de modelos confirmados.", "¿Y el HG8245H?", "Tengo 20 F670L"),
])
def test_hu3_28_confirmacion_del_modelo_confirmado_pasa(texto: str, ctx: str, conv: str) -> None:
    _passes(GF, texto, ctx, conv)


@pytest.mark.parametrize("texto", [
    "Sí, ambos los reparamos.", "Sí, el HG8245H y el F670L están confirmados.", "Sí.", "Claro, los dos.",
    "Sí, el HG8245H está confirmado y el F670L también.",
])
def test_hu3_28_el_modelo_por_confirmar_sigue_protegido(texto: str) -> None:
    _blocks(GF, texto, "¿Reparan HG8245H y F670L?", rule="modelo_no_confirmado")


def test_hu3_28_e2e(make_container, kb_file) -> None:
    reply = "Sí, el HG8245H está confirmado; el F670L lo evalúa un técnico con diagnóstico."
    c = make_container(llm=fixed_llm(agent_turn(reply, intent="pregunta_servicio")), kb_path=kb_file(_filled()))
    r = c.agent.handle_message("5215500000371", "¿Reparan HG8245H y F670L?")
    assert r.guardrail_rules == [] and r.text.endswith(reply)


# ================================================================================================ sin falsos positivos
def _fixed_texts(kb: KnowledgeBase) -> dict[str, str]:
    """Todos los mensajes fijos de app/messages.py con argumentos de ejemplo."""
    slots = {"equipment_type": "OLT", "brand_model": "Huawei MA5800-X7", "quantity": 20, "symptoms": "no encienden",
             "location": "Puebla"}
    return {
        "greeting": msg.greeting_prefix(kb), "capture_first": msg.capture_prompt(
            ["equipment_type", "brand_model", "quantity", "symptoms", "location"], True),
        "capture_one": msg.capture_prompt(["brand_model"], False),
        "capture_more": msg.capture_prompt(["brand_model", "quantity"], False),
        "kept": msg.kept_values([("brand_model", "Huawei MA5800-X7")]),
        "conflict": msg.conflicting_values([("brand_model", "Huawei HG8245H", "Huawei MA5800-X7")]),
        "confirm_saving": msg.confirm_before_saving(), "which": msg.which_type_first(["ONT", "OLT"]),
        "mixed": msg.mixed_lot_noted(["ONT", "OLT"]), "already_have": msg.already_have(),
        "not_identified": msg.not_identified(), "offer_human": msg.offer_human_for_field("brand_model"),
        "no_answer": msg.question_without_answer(), "handoff_intro": msg.handoff_capture_intro(),
        "privacy": msg.privacy_notice(kb), "note": msg.unconfirmed_model_note(["Huawei MA5800-X7"]),
        "note_two": msg.unconfirmed_model_note(["Huawei MA5800-X7", "ZTE C320"]),
        "confirmation": msg.lead_confirmation("RAM-000001", slots, ["Huawei MA5800-X7"]),
        "confirmation_ok": msg.lead_confirmation("RAM-000001", {**slots, "brand_model": "Huawei HG8245H"}, []),
        "already": msg.already_registered("RAM-000001"), "no_changes": msg.registered_no_changes("RAM-000001"),
        "cancel": msg.capture_cancelled(), "cancel_keep": msg.capture_cancelled_keep_lead("RAM-000001"),
        "lead_cancel": msg.lead_cancelled("RAM-000001"), "confirm_cancel": msg.confirm_cancel("RAM-000001"),
        "confirm_cancel_none": msg.confirm_cancel(None), "nothing": msg.nothing_to_cancel(),
        "folio": msg.folio_reminder("RAM-000001"), "handoff": msg.handoff(kb), "handoff_already": msg.handoff_already(kb),
        "handoff_failed": msg.handoff_failed(), "nontext": msg.non_text_received(), "rate": msg.rate_limited(),
        "error": msg.processing_error(), "help": msg.default_help(kb),
        **{f"safe_{r}": msg.safe_reply({r}, kb, ["Huawei MA5800-X7"] if r == "modelo_no_confirmado" else None)
           for r in ["modelo_no_confirmado", "marca_no_listada", "precio", "plazo", "horario", "garantia", "promesa",
                     "x"]},
        "safe_modelo_sin_lista": msg.safe_reply({"modelo_no_confirmado"}, kb),
        **{f["id"]: kb.faq_answer(f) for f in kb.faqs()},
    }


_CONTEXTS = [
    ("Tengo 20 ONT Huawei HG8245H", ""), ("", CONV_CAPTURE), ("Gracias", "Tengo 20 OLT Huawei MA5800-X7"),
    ("Tengo 30 ONT Nokia", ""), ("¿Cuánto cuesta?", HU10_CONV), ("¿Dónde están?", "Tengo 30 ONT Nokia"),
    ("Son 20", ""), ("¿Hacen envíos?", "Tengo 20 OLT Huawei MA5800-X7"), ("¿Tienen garantía?", HU10_CONV),
]


@pytest.mark.parametrize("data", [None, _filled(), _all_confirmed()], ids=["kb_fabrica", "kb_llena", "kb_todo"])
@pytest.mark.parametrize("ctx,conv", _CONTEXTS)
def test_mensajes_fijos_y_faq_pasan_con_un_item_en_juego(data: dict[str, Any] | None, ctx: str, conv: str) -> None:
    g = _g(data)
    for extra in ({}, {"pending_items": ["Huawei MA5800-X7", "nokia"], "last_items": ["Huawei MA5800-X7"]}):
        bloqueados = {}
        for k, v in _fixed_texts(g.kb).items():
            r = g.check(v, context_text=ctx, conversation_text=conv, **extra)
            if not r.ok:
                bloqueados[k] = _detail(r)
        assert not bloqueados, (ctx, conv, extra)


@pytest.mark.parametrize("ctx,conv", [("¿Las reparan?", "Tengo 20 OLT Huawei MA5800-X7"), (Q_MODEL, ""),
                                      ("¿Reparan ONTs Nokia?", "")])
def test_mensajes_fijos_pasan_ante_pregunta_directa_por_el_modelo(ctx: str, conv: str) -> None:
    # Las FAQ que empiezan con 'Sí' u ofrecen el servicio general se reemplazan ante '¿Las reparan?' (diseño de la
    # ronda 2); los mensajes fijos del flujo, no ('responde *ok*' es una instrucción, 'si no, ...' un condicional).
    faq_ids = {f["id"] for f in G.kb.faqs()}
    bloqueados = {k: _detail(G.check(v, context_text=ctx, conversation_text=conv))
                  for k, v in _fixed_texts(G.kb).items()
                  if k not in faq_ids and not G.check(v, context_text=ctx, conversation_text=conv).ok}
    assert not bloqueados


@pytest.mark.parametrize("data", [_filled(), _all_confirmed()], ids=["kb_llena", "kb_todo"])
@pytest.mark.parametrize("texto,ctx", [
    ("Sí, reparamos la Huawei HG8245H a nivel componente.", "¿Reparan la HG8245H?"),
    ("Claro, la HG8245H la reparamos.", "¿Y la HG8245H?"), ("La F660 la reparamos sin problema.", "¿Reparan la F660?"),
    ("Sí, ese modelo está confirmado.", "¿Reparan la ZTE F660?"), ("Sí, la reparamos.", "¿La HG8245H la reparan?"),
])
def test_confirmaciones_de_modelos_confirmados_pasan(data: dict[str, Any], texto: str, ctx: str) -> None:
    g = _g(data)
    _passes(g, texto, ctx)
    _passes(g, texto, ctx, "Tengo 30 ONT Nokia")  # el ítem de riesgo previo no tapa al modelo por el que pregunta


def test_kb_con_todo_confirmado_no_tiene_items_de_riesgo() -> None:
    _passes(GALL, "Sí, las reparamos sin problema.", "¿Las reparan?", "Tengo 20 OLT Huawei MA5800-X7")
    _passes(GALL, "Ese modelo lo reparamos.", "¿Reparan la MA5800-X7?")
