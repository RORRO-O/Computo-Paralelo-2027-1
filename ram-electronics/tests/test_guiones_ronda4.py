"""Guionista, prompt del bot y validador de anuncios, ronda 4 de correcciones.

Cubre: plazos y "como nuevo" en forma de superlativo (NF35, D-01); superlativos y clientes por su forma (NF36, D-02);
primera persona del singular sin pronombre (NF37, D-03); "Te saluda <empresa>" y "¿Se te descompuso…?" (NV3-12 y
D-07); el prompt del bot ya no afirma reacondicionar OLT (D-05); reacondicionamiento, reparación y tarjetas por cada
equipo nombrado (D-06, D-10); frases opcionales de la KB que no pasan el validador (D-08); promesas de resultado en
tercera persona (D-09); campañas sin nombre o sin equipo en modo llm (D-11); tiempo estimado por bloque en la tabla
(D-12), y la frase o el dato citados entre « » en cada error (D-13). Ninguna prueba llama a una API real: el modelo es
FakeLLM y HeyGen va en dry-run.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Callable

import pytest
from pydantic import BaseModel

from app.agents import script_generator as sg
from app.agents.script_generator import (SYSTEM, TEMPLATES, WORDS_BLOCK, WORDS_PER_SECOND, ScriptBatch, ScriptDraft,
                                         ad_content_errors, finalize, generate, kb_claim_errors, template_scripts,
                                         to_markdown, validate_script)
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from tests.conftest import agent_turn, make_settings

_CONTEO = re.compile(r"^(?:hook|solution|cta|total): \d+ palabras|^dura ")
_ORACION_OLT01 = "Recibes una cotización formal antes de cualquier reparación y solo trabajamos con tu autorización."
_EMPRESA = "RAM Electronics"


@pytest.fixture
def guardrail(kb: KnowledgeBase) -> OutputGuardrail:
    return OutputGuardrail(kb, max_chars=10_000)


def _kb(kb_raw: dict[str, Any], tmp_path: Path, change: Callable[[dict[str, Any]], None]) -> KnowledgeBase:
    data = copy.deepcopy(kb_raw)
    change(data)
    path = tmp_path / "kb.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return KnowledgeBase(data, path)


def _contenido(errores: list[str]) -> list[str]:
    """Errores que no son de conteo de palabras ni de duración."""
    return [e for e in errores if not _CONTEO.match(e)]


def _plantilla(kb: KnowledgeBase, code: str) -> dict[str, Any]:
    return dict(next(s for s in template_scripts(kb) if s["campaign_code"] == code))


def _texto(s: dict[str, Any]) -> str:
    return " ".join(s[b] for b in WORDS_BLOCK)


def _sin_servicio(*ids: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        for et in data["equipment_types"].values():
            et["services"] = [s for s in et["services"] if s["id"] not in ids]
    return change


def _area(area: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        data["location"]["area"] = area
    return change


def _respondedor(kb: KnowledgeBase, cambio: Callable[[dict[str, Any]], None] = lambda s: None
                 ) -> Callable[[str, str, type[BaseModel]], BaseModel]:
    """FakeLLM: en la primera llamada devuelve las plantillas (con `cambio`) y en las correcciones las plantillas
    intactas."""
    def responder(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        drafts = []
        for s in template_scripts(kb):
            s = {k: s[k] for k in ("campaign_code", "angle", "hook", "solution", "cta")}
            if not user.startswith("Corrige"):
                cambio(s)
            drafts.append(ScriptDraft(**s))
        if user.startswith("Corrige"):
            code = re.search(r"campaña (\S+)\.", user).group(1)  # type: ignore[union-attr]
            drafts = [d for d in drafts if d.campaign_code == code]
        return ScriptBatch(scripts=drafts)
    return responder


def _correcciones(llm: FakeLLM) -> list[str]:
    return [c["user"] for c in llm.calls if c["user"].startswith("Corrige")]


# ================================================================== D-01 (NF35): plazo y "como nuevo"
PLAZO_Y_COMO_NUEVO = [
    # casos originales del hallazgo
    ("Te las regresamos reparadas en el menor tiempo posible.", "menor tiempo"),
    ("Tus tarjetas regresan a tu red como si fueran nuevas.", "como si fueran nuevas"),
    # variantes
    ("Te entregamos el diagnóstico en el plazo más corto.", "plazo mas corto"),
    ("Mándanos tus tarjetas y las revisamos cuanto antes.", "cuanto antes"),
    ("Tus tarjetas quedan como si estuvieran recién compradas.", "como si estuvieran recien compradas"),
]


@pytest.mark.parametrize("frase,cita", PLAZO_Y_COMO_NUEVO, ids=[c for _, c in PLAZO_Y_COMO_NUEVO])
def test_plazo_y_como_nuevo_se_rechazan_en_la_solucion(kb: KnowledgeBase, guardrail: OutputGuardrail, frase: str,
                                                       cita: str) -> None:
    s = _plantilla(kb, "OLT-01")
    assert _ORACION_OLT01 in s["solution"]
    s["solution"] = s["solution"].replace(_ORACION_OLT01, frase)
    errores = _contenido(validate_script(s, kb, guardrail))
    assert any(f"«{cita}»" in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    "Te avisamos en cuanto estén listas.",
    "Recibes una cotización formal antes de cualquier reparación.",
    "En lugar de comprar una nueva, diagnosticamos la que ya tienes.",
    "Dinos cuánto tiempo lleva detenida tu OLT.",
])
def test_frases_de_tiempo_y_de_lo_nuevo_que_no_prometen_pasan(frase: str) -> None:
    assert ad_content_errors(frase, company=_EMPRESA) == []


# ================================================================== D-02 (NF36): superlativos y clientes
SUPERLATIVOS = [
    # casos originales del hallazgo
    ("Somos la primera opción de los ISPs para reparar OLT.", "primera opcion"),
    ("Con la confianza de ISPs de todo el país, reparamos tus tarjetas.", "con la confianza de"),
    ("Somos pioneros en la reparación de OLT en México.", "pioneros"),
    ("Somos el laboratorio preferido de muchos ISPs.", "preferido de"),
    ("Somos el laboratorio favorito de los ISPs en México.", "favorito de"),
    # variantes
    ("Un laboratorio reconocido en el sector de telecomunicaciones.", "reconocido en"),
    ("Somos los preferidos por los ISPs del país.", "preferidos por"),
    ("Las cableras confiaron sus tarjetas a nuestro laboratorio.", "confiaron"),
]


@pytest.mark.parametrize("frase,cita", SUPERLATIVOS, ids=[c for _, c in SUPERLATIVOS])
def test_superlativos_y_clientes_por_su_forma_se_rechazan(kb: KnowledgeBase, guardrail: OutputGuardrail, frase: str,
                                                          cita: str) -> None:
    assert any(f"«{cita}»" in e for e in ad_content_errors(frase, company=_EMPRESA))
    errores = _contenido(validate_script(_plantilla(kb, "OLT-01") | {"hook": frase}, kb, guardrail))
    assert any(f"«{cita}»" in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    "Haz de la reparación tu primera opción.",
    "Recupera la confianza de tus suscriptores.",
    "Tus suscriptores confían en tu red y tu red depende de tu OLT.",
    "Una falla conocida en las ONTs de retiro es la fuente.",
])
def test_frases_del_prospecto_no_son_superlativos(frase: str) -> None:
    assert ad_content_errors(frase, company=_EMPRESA) == []


# ================================================================== D-03 (NF37): primera persona sin pronombre
_DIVULGACION = " Este video usa un Avatar IA."
PRIMERA_PERSONA = [
    # casos originales del hallazgo
    ("Trabajo en RAM Electronics: mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos "
     "tienes.", "trabajo en"),
    ("Estoy aquí para ayudarte: mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos "
     "tienes.", "estoy"),
    ("Mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienes, y mi equipo te prepara "
     "la cotización.", "mi"),
    ("Mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienes; en mi laboratorio te "
     "preparamos la cotización.", "mi"),
    # variante
    ("Formo parte de RAM Electronics: mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos "
     "equipos tienes.", "formo parte"),
]


@pytest.mark.parametrize("cta,cita", PRIMERA_PERSONA, ids=["trabajo_en", "estoy", "mi_equipo", "mi_laboratorio",
                                                           "formo_parte"])
def test_primera_persona_del_singular_sin_pronombre_se_rechaza(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                               cta: str, cita: str) -> None:
    errores = _contenido(validate_script(_plantilla(kb, "ONT-02") | {"cta": cta + _DIVULGACION}, kb, guardrail))
    assert any(f"«{cita}»" in e and "primera persona del plural" in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    "Hacemos un trabajo en equipo con tu área técnica.",
    "Cada trabajo con tu autorización y por escrito.",
    "Nuestro trabajo en el laboratorio empieza con un diagnóstico.",
    "Los mismos equipos que hoy están en tu bodega.",
])
def test_trabajo_como_sustantivo_no_es_primera_persona(frase: str) -> None:
    assert ad_content_errors(frase, company=_EMPRESA) == []


def test_el_prompt_del_guionista_da_ejemplos_de_la_primera_persona_sin_pronombre() -> None:
    assert '"estoy aquí"' in SYSTEM and '"trabajo en…"' in SYSTEM and '"mi equipo"' in SYSTEM


# ================================================================== D-07 y NV3-12: "se te" y "Te saluda <empresa>"
@pytest.mark.parametrize("frase", [
    # casos originales de D-07
    "¿Se te descompuso la fuente de tu OLT? No la tires todavía.",
    "¿Se te descompuso una tarjeta de tu OLT? Es dinero detenido.",
    "¿Se te descompuso un lote de ONTs?",
    # variantes: "se le", compuestos irregulares y el saludo de la empresa (NV3-12)
    "¿Se le descompuso la OLT a tu cliente?",
    "¿Te mantuvo despierto una OLT caída?",
    "¿Te compuso alguien la tarjeta y volvió a fallar?",
    "Te saluda RAM Electronics.",
])
def test_se_te_y_el_saludo_de_la_empresa_no_son_primera_persona(frase: str) -> None:
    assert ad_content_errors(frase, company=_EMPRESA) == []


def test_se_te_descompuso_en_el_gancho_pasa_todo_el_validador(kb: KnowledgeBase, guardrail: OutputGuardrail) -> None:
    s = _plantilla(kb, "OLT-04") | {"hook": "¿Se te descompuso la fuente de tu OLT? No la tires todavía."}
    assert validate_script(s, kb, guardrail) == []


@pytest.mark.parametrize("frase,cita", [
    ("Te saluda Laura, de RAM Electronics.", "te saluda"),
    ("Te lo propongo: mándanos tu lista de equipos.", "te lo propongo"),
    ("Te cuento cómo diagnosticamos cada tarjeta.", "te cuento"),
    ("Le explico a tu técnico qué pieza falló.", "explico"),
])
def test_la_primera_persona_con_pronombre_se_sigue_rechazando(frase: str, cita: str) -> None:
    errores = ad_content_errors(frase, company=_EMPRESA)
    assert any(f"«{cita}»" in e and "primera persona del plural" in e for e in errores), errores


def test_te_saluda_seguido_de_otra_empresa_se_rechaza() -> None:
    errores = ad_content_errors("Te saluda Reparaciones del Norte.", company=_EMPRESA)
    assert any("«te saluda»" in e for e in errores), errores


# ================================================================== D-05: prompt del bot de WhatsApp
def _presentacion(prompt: str) -> str:
    """El párrafo de presentación del prompt del bot (antes de las reglas)."""
    return prompt.split("Tu trabajo es", 1)[0]


def test_el_prompt_del_bot_no_afirma_reacondicionar_olt(make_container: Callable[..., Any]) -> None:
    prompts: list[str] = []

    def responder(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        prompts.append(system)
        return agent_turn("Gracias por escribir; un asesor revisa tu caso.")
    c = make_container(llm=FakeLLM(responder))
    intro = _presentacion(c.agent.system_prompt)
    assert "reacondicionamiento de equipo de telecomunicaciones" not in intro
    assert not re.search(r"reacondicion\w*[^.]*\bOLT\b", intro), intro
    # Lo que hace la empresa con cada equipo sale de los HECHOS: la descripción y los servicios por equipo.
    assert "company.description" in intro and "equipment_types.<equipo>.services" in intro
    assert "si un equipo no tiene un servicio de reacondicionamiento, no digas que se reacondiciona" in intro
    c.agent.handle_message("5215550000000", "¿También reacondicionan tarjetas OLT o solo las reparan?")
    assert prompts and _presentacion(prompts[0]) == intro
    assert "reacondicionamiento de ONT y STB" in prompts[0]  # company.description de la KB, en los HECHOS


def test_el_prompt_del_bot_sigue_a_la_kb(kb_raw: dict[str, Any], tmp_path: Path,
                                         make_container: Callable[..., Any]) -> None:
    """Variante: con otra descripción en la KB, el prompt la lleva en los HECHOS y la presentación no la contradice."""
    def change(data: dict[str, Any]) -> None:
        data["company"]["description"] = "Laboratorio de reparación a nivel componente de ONT y STB."
    kb2 = _kb(kb_raw, tmp_path, change)
    c = make_container(llm=FakeLLM(lambda system, user, schema: agent_turn("Gracias.")), kb_path=kb2.path)
    assert "Laboratorio de reparación a nivel componente de ONT y STB." in c.agent.system_prompt
    intro = _presentacion(c.agent.system_prompt)
    assert "OLT" not in intro and "ONT" not in intro and "STB" not in intro


# ================================================================== D-06: reacondicionamiento por equipo nombrado
@pytest.mark.parametrize("frase", [
    "En RAM Electronics reparamos y reacondicionamos OLT, ONT y STB.",  # caso original
    "Reparamos tarjetas de OLT y las reacondicionamos.",
    "Reacondicionamos tarjetas de OLT y ONTs.",
    "Ofrecemos reacondicionamiento y reparación de OLT.",
], ids=["original", "las_reacondicionamos", "olt_y_onts", "sustantivo"])
def test_reacondicionar_olt_junto_a_otros_equipos_se_rechaza(kb: KnowledgeBase, frase: str) -> None:
    errores = [e for e in kb_claim_errors(frase, kb) if "reacondicionamiento" in e]
    assert errores and "para OLT" in errores[0] and "«reacondicion" in errores[0], errores


@pytest.mark.parametrize("frase", [
    "Reparamos OLT, ONT y STB, y reacondicionamos ONT y STB.",
    "Reacondicionamos ONT y STB y reparamos tarjetas de OLT.",
    "Las OLT no se reacondicionan: las reparamos a nivel componente.",
    "Reacondicionamos lotes de ONTs de retiro.",
    # el equipo excluido no está en el alcance de la afirmación
    "El reacondicionamiento es solo para ONT y STB, no para OLT.",
    "Reacondicionamos ONT y STB, pero no OLT.",
    "Reacondicionamos lotes de equipos, salvo OLT.",
])
def test_reacondicionar_solo_los_equipos_que_lo_tienen_pasa(kb: KnowledgeBase, frase: str) -> None:
    assert kb_claim_errors(frase, kb) == []


def test_el_anuncio_de_olt_con_reacondicionamiento_de_todos_se_rechaza(kb: KnowledgeBase,
                                                                       guardrail: OutputGuardrail) -> None:
    s = _plantilla(kb, "OLT-01")
    s["solution"] = s["solution"].replace("reparamos a nivel componente",
                                          "reparamos y reacondicionamos OLT, ONT y STB:")
    errores = _contenido(validate_script(s, kb, guardrail))
    assert any("«reacondicionamos»" in e and "para OLT" in e for e in errores), errores


def test_la_correccion_de_punta_a_punta_cita_el_reacondicionamiento(kb: KnowledgeBase, tmp_path: Path) -> None:
    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] == "OLT-01":
            s["solution"] = "En RAM Electronics reparamos y reacondicionamos OLT, ONT y STB. " + \
                s["solution"].split(". ", 1)[1]
    llm = FakeLLM(_respondedor(kb, cambio))
    batch = generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    [fix] = _correcciones(llm)
    assert "«reacondicionamos»" in fix and "OLT" in fix and "Cambia o quita las frases citadas" in fix
    olt01 = batch["scripts"][0]
    assert olt01["campaign_code"] == "OLT-01" and "reacondicion" not in olt01["full_text"]


# ================================================================== D-08: frases opcionales que no pasan las reglas
@pytest.mark.parametrize("area,palabra", [
    ("a dos cuadras del Metro La Raza, colonia Vallejo", "dos"),  # caso original
    ("Azcapotzalco, cerca de Plaza Cien Metros", "cien"),  # caso original
    ("a tres calles de Calzada Vallejo", "tres"),
])
def test_zona_con_numero_escrito_no_tumba_el_lote(kb_raw: dict[str, Any], tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                                  area: str, palabra: str) -> None:
    kb2 = _kb(kb_raw, tmp_path, _area(area))
    guardrail = OutputGuardrail(kb2, max_chars=10_000)
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    for s in template_scripts(kb2):
        assert validate_script(s, kb2, guardrail) == [], s["campaign_code"]
        assert not re.search(rf"\b{palabra}\b", _texto(s).lower()), s["campaign_code"]
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 0
    assert "ERROR" not in capsys.readouterr().err


@pytest.mark.parametrize("area", ["zona de Metro La Raza, colonia Vallejo", "a media cuadra del Metro Vallejo"])
def test_zona_que_pasa_las_reglas_se_sigue_mencionando(kb_raw: dict[str, Any], tmp_path: Path, area: str) -> None:
    kb2 = _kb(kb_raw, tmp_path, _area(area))
    assert area.split(", ")[0] in _plantilla(kb2, "STB-03")["solution"]


@pytest.mark.parametrize("marca", ["Telmex"])
def test_marca_que_no_pasa_las_reglas_se_omite_sin_tumbar_el_lote(kb_raw: dict[str, Any], tmp_path: Path,
                                                                  marca: str) -> None:
    def change(data: dict[str, Any]) -> None:
        data["brands"].append({"name": marca, "aliases": [marca.lower()], "frequent": True, "equipment_types": ["OLT"]})
    kb2 = _kb(kb_raw, tmp_path, change)
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    olt04 = _plantilla(kb2, "OLT-04")
    assert validate_script(olt04, kb2, OutputGuardrail(kb2, max_chars=10_000)) == []
    assert marca not in _texto(olt04)


def test_marca_agregada_a_la_kb_que_pasa_las_reglas_se_menciona(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    # Integración de la ronda 4: desde G1 una marca agregada a brands (VSOL) ya cuenta como listada en el
    # guardarraíl, así que pasa las reglas del anuncio y el guion la menciona sin dejar de validar.
    def change(data: dict[str, Any]) -> None:
        data["brands"].append({"name": "VSOL", "aliases": ["vsol"], "frequent": True, "equipment_types": ["OLT"]})
    kb2 = _kb(kb_raw, tmp_path, change)
    olt04 = _plantilla(kb2, "OLT-04")
    assert validate_script(olt04, kb2, OutputGuardrail(kb2, max_chars=10_000)) == []
    assert "VSOL" in _texto(olt04)


def test_las_marcas_de_fabrica_se_siguen_mencionando(kb: KnowledgeBase) -> None:
    assert "Trabajamos frecuentemente con Huawei, ZTE y FiberHome" in _plantilla(kb, "OLT-04")["solution"]


def test_nombre_de_empresa_con_reacondicionamiento_no_invalida_las_plantillas(kb_raw: dict[str, Any],
                                                                              tmp_path: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        data["company"]["name"] = "RAM Electronics Reparación y Reacondicionamiento"
    kb2 = _kb(kb_raw, tmp_path, change)
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    # El nombre se enmascara solo como nombre: la afirmación en el texto se sigue revisando.
    errores = kb_claim_errors("En RAM Electronics Reparación y Reacondicionamiento reacondicionamos tu OLT.", kb2)
    assert any("«reacondicionamos»" in e and "OLT" in e for e in errores), errores


# ================================================================== D-09: promesas de resultado en tercera persona
PROMESAS = [
    # casos originales del hallazgo
    ("Las reparamos a nivel componente y vuelven a operar en tu red.", "vuelven a operar"),
    ("Tus equipos regresan operativos a tu red.", "regresan operativos"),
    ("Ese inventario vuelve a tu red funcionando.", "vuelve a tu red"),
    ("Tus tarjetas vuelven a trabajar como el primer día.", "vuelven a trabajar"),
    ("Tus ONTs vuelven a operar.", "vuelven a operar"),
    # variantes
    ("Salen de nuestro laboratorio funcionando.", "salen de nuestro laboratorio funcionando"),
    ("Tus decodificadores van a volver a operar en tu red.", "van a volver a operar"),
    ("Tus tarjetas volverán a tu red.", "volveran a tu red"),
    ("Quedan operativas y listas para tu red.", "quedan operativas"),
    ("Sí, vuelven a operar.", "vuelven a operar"),
]


@pytest.mark.parametrize("frase,cita", PROMESAS, ids=[f"{i}_{c}" for i, (_, c) in enumerate(PROMESAS)])
def test_promesas_de_resultado_en_tercera_persona_se_rechazan(frase: str, cita: str) -> None:
    errores = ad_content_errors(frase, company=_EMPRESA)
    assert any(f"promesa de resultado «{cita}»" in e for e in errores), errores


@pytest.mark.parametrize("frase", [
    # modal y subjuntivo: las formas de las plantillas
    "Muchas pueden volver a operar en tu red.",
    "Las diagnosticamos para que vuelvan a tu inventario.",
    # condición, negación y pregunta
    "Si la reparación es viable, vuelven a operar en tu red.",
    "No siempre vuelven a operar: depende del diagnóstico.",
    "¿Tus ONTs vuelven a operar después de una descarga?",
    # sin estado de operación: logística y estado de falla
    "Tu técnico regresa de campo con ONTs dañadas.",
    "Te regresamos tus equipos por paquetería.",
    "Una fuente dañada deja a tu OLT fuera de servicio.",
    "La tarjeta queda en revisión hasta que autorizas la cotización.",
])
def test_lo_que_no_promete_un_resultado_pasa(frase: str) -> None:
    assert ad_content_errors(frase, company=_EMPRESA) == []


def test_la_promesa_no_llega_al_payload_de_heygen(kb: KnowledgeBase, tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    frases = {"ONT-02": "Las reparamos y vuelven a operar en tu red.",
              "STB-03": "Tus decodificadores regresan operativos a tu red.",
              "ONT-05": "Ese inventario vuelve a tu red funcionando."}

    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] in frases:
            s["solution"] = f"{s['solution']} {frases[s['campaign_code']]}"
    llm = FakeLLM(_respondedor(kb, cambio))
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, anthropic_api_key="sk-prueba"))
    monkeypatch.setattr(sg, "build_llm", lambda settings: llm)
    assert sg.main(["--modo", "llm", "--heygen", "--salida", str(tmp_path / "g")]) == 0
    fixes = _correcciones(llm)
    assert len(fixes) == 3 and all("promesa de resultado «" in f for f in fixes)
    jpath = next(p for p in (tmp_path / "g").glob("guiones_*.json") if not p.name.endswith("_heygen.json"))
    payload = jpath.with_name(jpath.stem + "_heygen.json").read_text(encoding="utf-8")
    lote = jpath.read_text(encoding="utf-8")
    for texto in (payload, lote):
        assert not any(f in texto for f in frases.values())
    assert "promesa de resultado" in SYSTEM and "«pueden volver a operar»" in SYSTEM


# ================================================================== D-10: servicios quitados de la KB
_SOLO_CHASIS = _sin_servicio("olt_control", "olt_pon", "olt_power")


@pytest.mark.parametrize("change,codes,prohibido", [
    (_SOLO_CHASIS, ["OLT-01", "OLT-04"], "tarjeta"),
    (_sin_servicio("ont_repair"), ["ONT-02", "ONT-05"], "repar"),
    (_sin_servicio("stb_repair"), ["STB-03"], "repar"),
], ids=["solo_chasis", "sin_ont_repair", "sin_stb_repair"])
def test_las_plantillas_no_afirman_el_servicio_quitado(kb_raw: dict[str, Any], tmp_path: Path,
                                                       change: Callable[[dict[str, Any]], None], codes: list[str],
                                                       prohibido: str) -> None:
    kb2 = _kb(kb_raw, tmp_path, change)
    guardrail = OutputGuardrail(kb2, max_chars=10_000)
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="plantilla")
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    for s in template_scripts(kb2):
        assert validate_script(s, kb2, guardrail) == [], s["campaign_code"]
        if s["campaign_code"] in codes:
            assert not re.search(rf"\b{prohibido}", _texto(s).lower()), (s["campaign_code"], _texto(s))


@pytest.mark.parametrize("change,code,viejo,nuevo", [
    (_SOLO_CHASIS, "OLT-01", "Diagnosticamos cada equipo", "Diagnosticamos cada tarjeta"),
    (_sin_servicio("ont_repair"), "ONT-05", "trabajamos solo con tu autorización",
     "reparamos solo con tu autorización"),
    (_sin_servicio("stb_repair"), "STB-03", None, "Recibes una cotización formal antes de cualquier reparación."),
], ids=["tarjetas_de_olt", "reparamos_ont", "reparacion_stb"])
def test_el_validador_rechaza_la_frase_fija_vieja_con_esa_kb(kb: KnowledgeBase, kb_raw: dict[str, Any],
                                                             tmp_path: Path, change: Callable[[dict[str, Any]], None],
                                                             code: str, viejo: str | None, nuevo: str) -> None:
    kb2 = _kb(kb_raw, tmp_path, change)
    s = _plantilla(kb2, code)
    s["solution"] = s["solution"].replace(viejo, nuevo) if viejo else f"{s['solution']} {nuevo}"
    texto = "\n".join(s[b] for b in WORDS_BLOCK)
    errores = kb_claim_errors(texto, kb2)
    assert errores and all("«" in e for e in errores), errores
    assert kb_claim_errors(texto, kb) == []  # con la KB de fábrica, la misma frase es cierta


def test_tarjetas_de_ont_y_stb_no_dependen_de_olt(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    kb2 = _kb(kb_raw, tmp_path, _SOLO_CHASIS)
    assert kb_claim_errors("Diagnosticamos la tarjeta de tu decodificador y la reparamos.", kb2) == []
    assert kb_claim_errors("Reparamos el chasis de tu OLT a nivel componente.", kb2) == []
    errores = kb_claim_errors("Reparamos tarjetas de control de OLT.", kb2)
    assert any("«tarjetas» de OLT" in e for e in errores), errores
    assert kb_claim_errors("Reparamos tarjetas de ONT, no de OLT.", kb2) == []


def test_la_reparacion_negada_no_es_una_afirmacion(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    kb2 = _kb(kb_raw, tmp_path, _sin_servicio("stb_repair"))
    assert kb_claim_errors("Tus decodificadores los reacondicionamos; sin reparación a nivel componente.", kb2) == []
    assert kb_claim_errors("Tus decodificadores los reacondicionamos y los reparamos.", kb2)


# ================================================================== D-11: campañas sin nombre o sin equipo
@pytest.mark.parametrize("campo", ["name", "equipment_focus"])
def test_campana_sin_nombre_o_sin_equipo_en_modo_llm(kb_raw: dict[str, Any], tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str], campo: str) -> None:
    def change(data: dict[str, Any]) -> None:
        for c in data["campaigns"]:
            if c["code"] == "ONT-02":
                del c[campo]
    kb2 = _kb(kb_raw, tmp_path, change)
    llm = FakeLLM(_respondedor(kb2))
    batch = generate(kb2, make_settings(tmp_path, kb_path=kb2.path), mode="llm", llm=llm)
    assert [s["campaign_code"] for s in batch["scripts"]] == [t["campaign_code"] for t in TEMPLATES]
    linea = next(ln for ln in llm.calls[0]["user"].splitlines() if ln.startswith("- ONT-02:"))
    assert linea.endswith("(equipo: ONT)") and ("ONT-02: ONT-02 (" in linea) is (campo == "name")
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path,
                                                                   anthropic_api_key="sk-prueba"))
    monkeypatch.setattr(sg, "build_llm", lambda settings: FakeLLM(_respondedor(kb2)))
    assert sg.main(["--modo", "llm", "--salida", str(tmp_path / "g")]) == 0
    assert "Traceback" not in capsys.readouterr().err


# ================================================================== D-12: tiempo estimado por bloque
def test_cada_bloque_lleva_su_tiempo_estimado(kb: KnowledgeBase) -> None:
    for s in template_scripts(kb):
        f = finalize(s, "plantilla")
        blocks = f["blocks"]
        assert blocks[0]["est_start_s"] == 0.0
        for a, b in zip(blocks, blocks[1:]):
            assert a["est_end_s"] == b["est_start_s"]
        for b in blocks:
            assert b["est_end_s"] == pytest.approx(b["est_start_s"] + b["words"] / WORDS_PER_SECOND, abs=0.11)
            assert b["est_end_s"] <= b["end_s"]  # dentro de la ventana máxima del formato
        assert blocks[-1]["est_end_s"] == pytest.approx(f["estimated_seconds"], abs=0.1)
        assert [(b["start_s"], b["end_s"]) for b in blocks] == [(0, 5), (5, 28), (28, 40)]  # la ventana no cambia


def test_la_tabla_muestra_el_tiempo_estimado_y_la_ventana(kb: KnowledgeBase, tmp_path: Path) -> None:
    batch = generate(kb, make_settings(tmp_path), mode="plantilla")
    md = to_markdown(batch, kb)
    assert "| Bloque | Tiempo estimado (ventana máxima) | Texto |" in md
    olt01 = batch["scripts"][0]
    b2, b3 = olt01["blocks"][1], olt01["blocks"][2]
    assert f"| 2 | ≈{b2['est_start_s']}-{b2['est_end_s']} s (máx. 5-28 s) |" in md
    assert f"| 3 | ≈{b3['est_start_s']}-{b3['est_end_s']} s (máx. 28-40 s) |" in md
    assert b3["est_start_s"] < 28 and b3["est_end_s"] == olt01["estimated_seconds"]


def test_la_tabla_de_un_lote_viejo_sin_estimado_muestra_la_ventana(kb: KnowledgeBase, tmp_path: Path) -> None:
    batch = generate(kb, make_settings(tmp_path), mode="plantilla")
    for s in batch["scripts"]:
        for b in s["blocks"]:
            del b["est_start_s"], b["est_end_s"]
    md = to_markdown(batch, kb)
    assert "| 3 | máx. 28-40 s |" in md and "≈0.0" not in md


def test_el_cli_imprime_el_tiempo_estimado(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    assert sg.main(["--modo", "plantilla", "--heygen", "--subtitulos", "--salida", str(tmp_path / "g")]) == 0
    out = capsys.readouterr().out
    assert "≈0.0-5.0 s (máx. 0-5 s)" in out
    jpath = next(p for p in (tmp_path / "g").glob("guiones_*.json") if not p.name.endswith("_heygen.json"))
    data = json.loads(jpath.read_text(encoding="utf-8"))
    assert all("est_end_s" in b for s in data["scripts"] for b in s["blocks"])
    resultados = json.loads(jpath.with_name(jpath.stem + "_heygen.json").read_text(encoding="utf-8"))
    assert len(resultados) == 5 and all(r["payload"]["caption"] == {"file_format": "srt"} for r in resultados)


# ================================================================== D-13: cada error cita la frase o el dato
@pytest.mark.parametrize("frase,error", [
    ("Diagnosticamos 3 tarjetas.", "cifras no permitidas en un anuncio: «3»"),
    ("Diagnosticamos dos tarjetas.", "números escritos no permitidos: «dos»"),
    ("Pregunta por cada tarjeta en $ y en €.", "símbolos de dinero o porcentaje no permitidos: «$», «€»"),
])
def test_errores_de_cifras_citan_el_dato(frase: str, error: str) -> None:
    assert error in ad_content_errors(frase, company=_EMPRESA)


def test_errores_de_nombres_codigo_guardarrail_y_modelos_citan_el_dato(kb: KnowledgeBase,
                                                                       guardrail: OutputGuardrail) -> None:
    errores = kb_claim_errors("Atendemos Monterrey y diagnosticamos cada tarjeta.", kb)
    assert any(e.endswith("«Monterrey»") for e in errores), errores
    s = _plantilla(kb, "OLT-01")
    s["hook"] = s["hook"] + " Pide también la campaña OLT-04."
    errores = validate_script(s, kb, guardrail)
    assert any("también trae «OLT-04»" in e for e in errores), errores
    s = _plantilla(kb, "OLT-01")
    s["solution"] = s["solution"].replace(_ORACION_OLT01, "Reparamos la Huawei MA5800 a nivel componente.")
    errores = validate_script(s, kb, guardrail)
    assert any(e.startswith("no menciones modelos") and "«" in e for e in errores), errores
    s = _plantilla(kb, "OLT-01")
    s["solution"] = s["solution"].replace(_ORACION_OLT01, "La revisión de cada tarjeta es sin costo.")
    errores = [e for e in validate_script(s, kb, guardrail) if e.startswith("guardarraíl:")]
    assert errores and re.search(r"guardarraíl: \S+ «[^»]+»", errores[0]), errores


def test_la_correccion_de_una_cifra_pide_cambiar_la_frase_citada(kb: KnowledgeBase, tmp_path: Path) -> None:
    def cambio(s: dict[str, Any]) -> None:
        if s["campaign_code"] == "STB-03":
            s["hook"] = s["hook"].rstrip(".?") + " con 3 tarjetas?"
    llm = FakeLLM(_respondedor(kb, cambio))
    generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    [fix] = _correcciones(llm)
    errores = fix.split("Guion actual")[0]
    assert "cifras no permitidas en un anuncio: «3»" in errores
    assert "Cambia o quita las frases citadas entre « » (los términos vienen sin acentos; los nombres y las cifras, " \
           "como están escritos)" in errores


# ================================================================== no cambia: plantillas de fábrica
def test_las_plantillas_de_fabrica_no_cambian(kb: KnowledgeBase, guardrail: OutputGuardrail) -> None:
    scripts = {s["campaign_code"]: s for s in template_scripts(kb)}
    assert {c: sum(len(s[b].split()) for b in WORDS_BLOCK) for c, s in scripts.items()} == {
        "OLT-01": 91, "ONT-02": 93, "STB-03": 94, "OLT-04": 92, "ONT-05": 92}
    assert scripts["OLT-01"]["hook"] == "¿Tienes tarjetas de OLT fuera de servicio en tu bodega? Es dinero detenido."
    assert "Diagnosticamos cada tarjeta, localizamos la pieza dañada" in scripts["OLT-01"]["solution"]
    assert "reparamos solo con tu autorización" in scripts["ONT-05"]["solution"]
    assert "y reparación a nivel componente cuando el equipo lo requiere" in scripts["ONT-05"]["solution"]
    assert "Metro La Raza" in scripts["STB-03"]["solution"]
    assert scripts["OLT-04"]["hook"].startswith("Una fuente o una tarjeta de control dañada")
    for s in scripts.values():
        assert validate_script(s, kb, guardrail) == [], s["campaign_code"]
