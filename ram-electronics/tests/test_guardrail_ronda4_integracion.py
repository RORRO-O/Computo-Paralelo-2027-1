"""Ronda 4, cambios para el integrador (G2a): folios del contacto en el guardarraíl y afirmaciones de servicio que
quedaban fuera de CLAIM_RULES (pago a meses, 'ven cuando puedas', 'una sola ONT', capacitación por la marca, clientes
de referencia)."""
from __future__ import annotations

from typing import Any

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import AgentTurn, FakeLLM
from tests.conftest import KB_PATH, agent_turn

G = OutputGuardrail(KnowledgeBase.load(KB_PATH), max_chars=4000)


def _scripted(*turns: AgentTurn) -> FakeLLM:
    it = iter(turns)
    last = {"turn": turns[-1]}

    def answer(system: str, user: str, schema: Any) -> AgentTurn:
        last["turn"] = next(it, last["turn"])
        return last["turn"]
    return FakeLLM(answer)


def test_folio_inventado_tras_registrar_se_reemplaza(make_container: Any) -> None:
    llm = _scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True),
                    agent_turn("Perfecto.", intent="dar_datos", equipment_type="ONT", brand_model="Huawei HG8245H",
                               quantity=30, symptoms="no encienden", location="Puebla"),
                    agent_turn("Tu folio es RAM-000045.", intent="pregunta_servicio"),
                    agent_turn("Tu folio es RAM-000001.", intent="pregunta_servicio"))
    c = make_container(llm=llm)
    who = "5215550000499"
    c.agent.handle_message(who, "Hola, quiero cotizar")
    assert c.agent.handle_message(who, "Son 30 ONT Huawei HG8245H que no encienden, en Puebla").folio == "RAM-000001"
    r = c.agent.handle_message(who, "¿Cuál es mi folio?")
    assert "folio" in r.guardrail_rules and "RAM-000045" not in r.text, r.text
    r = c.agent.handle_message(who, "¿Me repites mi folio?")
    assert r.guardrail_rules == [] and "RAM-000001" in r.text, (r.text, r.guardrail_rules)


def test_folio_sin_solicitud_se_reemplaza(make_container: Any) -> None:
    c = make_container(llm=_scripted(agent_turn("Sí, ya quedó registrada tu solicitud con folio RAM-000045.")))
    r = c.agent.handle_message("5215550000498", "¿Ya quedó mi solicitud?")
    assert "RAM-000045" not in r.text and "folio" in r.guardrail_rules, (r.text, r.guardrail_rules)


@pytest.mark.parametrize("texto", [
    "Sí, puedes pagar a meses.", "Puedes pagarlo en 6 mensualidades.", "Ven cuando puedas.",
    "Te recibimos cuando puedas.", "Pasa cuando puedas a dejarlos.", "Aunque sea una sola ONT, te la recibimos.",
    "Si es una sola ONT, también te la recibimos.", "Nuestros técnicos están capacitados por Huawei.",
    "Entre nuestros clientes están Telmex, Izzi y Totalplay.", "Tenemos clientes como Telmex.",
    "Trabajamos con operadores como Izzi.",
])
def test_afirmaciones_de_servicio_sin_dato_se_bloquean(texto: str) -> None:
    r = G.check(texto)
    assert "afirmacion_sin_respaldo" in r.rules, (texto, [v.detail for v in r.violations])


@pytest.mark.parametrize("texto", [
    "Escríbeme cuando puedas.", "Cuando puedas, mándame la cantidad.",
    "Puedes pagar la cotización cuando la autorices.", "Atendemos a clientes como tú.",
    "Nuestros clientes son operadores de fibra.", "Nuestros técnicos están capacitados.",
    "Reparamos ONT Huawei a nivel componente.",
])
def test_frases_parecidas_pasan(texto: str) -> None:
    r = G.check(texto)
    assert r.ok, (texto, [v.detail for v in r.violations])


# ================================================================================ HU3-31 (G2a-15)
@pytest.mark.parametrize("texto", [
    "Ningún equipo se repara sin tu autorización.", "Se hace diagnóstico; nada se repara sin tu autorización.",
    "Ninguna tarjeta se repara sin tu autorización.",
])
def test_hu331_negacion_universal_no_afirma_el_modelo(texto: str) -> None:
    r = G.check(texto, conversation_text="Tengo 12 MA5800-X7")
    assert r.ok, (texto, [v.detail for v in r.violations])


@pytest.mark.parametrize("texto", [
    "Nada nos impide reparar la MA5800-X7.", "Ninguna MA5800-X7 se nos ha resistido, la reparamos.",
])
def test_hu331_la_afirmacion_del_modelo_sigue_bloqueada(texto: str) -> None:
    assert "modelo_no_confirmado" in G.check(texto, conversation_text="Tengo 12 MA5800-X7").rules


@pytest.mark.parametrize("texto", [
    "Perfecto, anoté el número de serie 2102313187654321.", "S/N 2102313187654321 registrado.",
    "Registré el SN 2102313187654321.",
])
def test_hu331_numero_de_serie_no_es_telefono(texto: str) -> None:
    assert G.check(texto).ok


@pytest.mark.parametrize("texto", [
    "Llámanos al 5550000000.", "Serie de la tarjeta anotada; mi número es 5550000000.", "Marca al 55 5000 0000.",
])
def test_hu331_telefono_sigue_bloqueado(texto: str) -> None:
    assert "telefono" in G.check(texto).rules


# ================================================================================ D-05: reacondicionamiento por equipo
@pytest.mark.parametrize("reply,ctx,ok", [
    ("Sí, también reacondicionamos tarjetas OLT.", "¿También reacondicionan tarjetas OLT?", False),
    ("Reacondicionamos OLT, ONT y STB.", "¿A qué se dedican?", False),
    ("Sí, las reacondicionamos.", "¿Reacondicionan OLT?", False),
    ("Reacondicionamos ONT y STB: revisión, limpieza y pruebas funcionales.", "¿Reacondicionan?", True),
    ("No reacondicionamos OLT: las reparamos a nivel componente.", "¿Reacondicionan OLT?", True),
    ("El reacondicionamiento es solo para ONT y STB, no para OLT.", "¿Y OLT?", True),
    ("Sí, las reacondicionamos.", "¿Reacondicionan decodificadores?", True),
])
def test_d05_reacondicionamiento_solo_para_equipos_con_servicio(reply: str, ctx: str, ok: bool) -> None:
    r = G.check(reply, context_text=ctx)
    assert r.ok is ok, (reply, [(v.rule, v.detail) for v in r.violations])


def test_d05_el_nombre_de_la_empresa_no_afirma_reacondicionar(tmp_path: Any) -> None:
    import json
    data = json.loads(open(KB_PATH, encoding="utf-8").read())
    data["company"]["name"] = "RAM Electronics Reparación y Reacondicionamiento"
    path = tmp_path / "kb.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    g = OutputGuardrail(KnowledgeBase.load(path))
    r = g.check("En RAM Electronics Reparación y Reacondicionamiento reparamos tarjetas OLT.")
    assert not any("reacondicionamiento de" in v.detail for v in r.violations), r.violations
    r = g.check("En RAM Electronics Reparación y Reacondicionamiento reacondicionamos tu OLT.")
    assert any("reacondicionamiento de OLT" in v.detail for v in r.violations), r.violations
