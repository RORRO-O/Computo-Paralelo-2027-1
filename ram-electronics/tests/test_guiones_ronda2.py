"""Guionista y envío a HeyGen, ronda 2 de correcciones.

Cubre: reglas de anuncio por raíces (precio, plazo, garantía, promesa, acreditación, clientes), "medio/media/par" como
número solo antes de una unidad, el avatar que no se presenta como persona y la divulgación de IA al final del CTA,
afirmaciones de servicio, cobertura y nombres propios contra la KB, prompt y esquema generados con las constantes del
validador, plantillas con margen ante datos largos de la KB, opciones de envío a HeyGen guardadas (misma
Idempotency-Key al reenviar) y plazo total del guionista. Ninguna prueba llama a una API real.
"""
from __future__ import annotations

import copy
import json
import re
import types
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

from app.agents import script_generator as sg
from app.agents.script_generator import (AI_DISCLOSURES, MAX_SECONDS, SYSTEM, TEMPLATE_MARGIN, TEMPLATES, WORDS_BLOCK,
                                         WORDS_PER_SECOND, WORDS_TOTAL, ScriptBatch, ScriptDraft, ad_content_errors,
                                         generate, kb_claim_errors, llm_scripts, template_scripts, validate_script)
from app.guardrails import OutputGuardrail
from app.integrations import heygen_client
from app.integrations.heygen_client import HeyGenClient
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM, LLMDeadlineExceeded
from app.textnorm import word_count
from tests.conftest import make_settings

NOMBRE_6 = "RAM Electronics Reparación Industrial de México"
NOMBRE_10 = "RAM Electronics Laboratorio de Reparación Industrial de Equipos de Telecomunicaciones Mexicanos"
NOMBRE_ENORME = " ".join(["RAM Electronics"] + ["Laboratorio Industrial"] * 14 + ["México"])  # 31 palabras
_CONTEO = re.compile(r"^(?:hook|solution|cta|total): \d+ palabras|^dura ")
_FROM_SETTINGS = HeyGenClient.from_settings.__func__  # type: ignore[attr-defined]  # el original, sin parches


@pytest.fixture
def guardrail(kb: KnowledgeBase) -> OutputGuardrail:
    return OutputGuardrail(kb, max_chars=10_000)


def _kb(kb_raw: dict[str, Any], tmp_path: Path, change: Callable[[dict[str, Any]], None]) -> KnowledgeBase:
    data = copy.deepcopy(kb_raw)
    change(data)
    path = tmp_path / "kb.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return KnowledgeBase(data, path)


def _nombre(name: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        data["company"]["name"] = name
    return change


def _sin_servicios(*ids: str) -> Callable[[dict[str, Any]], None]:
    def change(data: dict[str, Any]) -> None:
        for et in data["equipment_types"].values():
            et["services"] = [s for s in et["services"] if s["id"] not in ids]
    return change


def _contenido(errores: list[str]) -> list[str]:
    """Errores que no son de conteo de palabras ni de duración."""
    return [e for e in errores if not _CONTEO.match(e)]


def _plantilla(kb: KnowledgeBase, code: str) -> dict[str, Any]:
    return dict(next(s for s in template_scripts(kb) if s["campaign_code"] == code))


# ------------------------------------------------------------ guardrail-14 y docs-3: afirmaciones comerciales
AFIRMACIONES = [
    # casos originales
    "Las reparamos desde ochocientos pesos, listas en cuarenta y ocho horas.",
    "Tus ONTs dañadas quedan reparadas en una quincena, con garantía de por vida.",
    "Tus decodificadores los dejamos como nuevos, te lo prometemos.",
    "Reacondicionamos ONTs a partir de trescientos cincuenta más IVA cada una, garantía anual.",
    "Tus tarjetas regresan con garantía por escrito de un semestre.",
    "Lo hacemos de inmediato y en tiempo récord.",
    "Cuesta la mitad que un equipo nuevo, así que ahorras miles de pesos.",
    "Precios muy accesibles para tu empresa.",
    "Somos distribuidores autorizados de Huawei, ZTE y FiberHome en México.",
    "Ya reparamos más de diez mil tarjetas para Telmex, Totalplay e Izzi.",
    # variantes cercanas (raíces y sinónimos, no la frase exacta)
    "Te las regresamos funcionando, sin falla.",
    "Las dejamos nuevecitas, tenlo por seguro.",
    "Por una fracción de lo que costaría una nueva.",
    "Las sacamos al toque, con respaldo total.",
    "Si no quedan, te regresamos lo que pagaste.",
    "Reparamos lo que sea, sin letras chiquitas.",
    "Sin duda quedan, y el envío corre por nosotros.",
    "Respaldamos cada reparación para siempre.",
    "Tus tarjetas quedan cubiertas de por siempre contra la misma falla.",
    "Te devolvemos tus tarjetas a la brevedad, sin esperas.",
    "Las regresamos hoy mismo, listas para operar.",
    "Pagas menos que por un equipo nuevo, con tarifas competitivas.",
    "Somos centro de servicio avalado por Huawei.",
    "Somos representantes exclusivos de FiberHome.",
    "Reparamos tarjetas desde hace una década.",
    "Somos el taller más grande en reparación de OLT.",
    "Every board ships with a lifetime warranty.",
    "GARANTÍA DE POR VIDA Y ENTREGA INMEDIATA.",
]


@pytest.mark.parametrize("frase", AFIRMACIONES)
def test_afirmaciones_comerciales_se_rechazan_por_reglas(kb: KnowledgeBase, frase: str) -> None:
    # Las reglas del guionista las rechazan por sí mismas, sin depender del guardarraíl del chat.
    assert ad_content_errors(frase) + kb_claim_errors(frase, kb), frase


@pytest.mark.parametrize("frase", AFIRMACIONES[:10])
def test_guion_con_afirmacion_no_se_acepta(kb: KnowledgeBase, guardrail: OutputGuardrail, frase: str) -> None:
    s = _plantilla(kb, "ONT-02")
    s["solution"] = s["solution"].rsplit(" ", len(frase.split()))[0] + " " + frase
    assert _contenido(validate_script(s, kb, guardrail)), frase


# ------------------------------------------------------------ H31: "medio", "media" y "par"
@pytest.mark.parametrize("frase", [
    "Te contactamos por medio de WhatsApp.",
    "Trabajamos a la par de tu equipo técnico.",
    "Atendemos a operadores de media y gran escala.",
    "Un asesor te responde por medio de un mensaje.",
    "Reacondicionamos lotes para cableras y operadores de TV de paga.",
    "Escríbenos con el código ONT-02: un asesor te atiende desde nuestro laboratorio, una tarjeta o uno de tus equipos.",
])
def test_frases_legitimas_no_son_numeros_ni_terminos(frase: str) -> None:
    assert ad_content_errors(frase) == []


@pytest.mark.parametrize("frase", ["Las tienes listas en medio año.", "Te respondemos en un par de días.",
                                   "Reparamos media docena por lote.", "En un par de semanas quedan.",
                                   "Medio mes y listo."])
def test_medio_media_par_antes_de_una_unidad_son_numeros(frase: str) -> None:
    assert any(e.startswith("números escritos") for e in ad_content_errors(frase)), ad_content_errors(frase)


# ------------------------------------------------------------ docs-10: persona y divulgación de IA
CTA_BASE = "Escríbenos por WhatsApp con el código OLT-01, cuéntanos marca, modelo, cantidad y falla, y un asesor revisa "


@pytest.mark.parametrize("cta", [
    "Les habla Laura, de RAM Electronics: escríbenos por WhatsApp con el código OLT-01. Este video usa un Avatar IA.",
    "TE HABLA el equipo de soporte: escríbenos por WhatsApp con el código OLT-01. Este video usa un Avatar IA.",
    CTA_BASE + "tu caso; te atiendo yo. Este video usa un Avatar IA.",
    "Soy el ingeniero de soporte. " + CTA_BASE + "tu caso. Este video usa un Avatar IA.",
    "Soy técnico del laboratorio. " + CTA_BASE + "tu caso. Este video usa un Avatar IA.",
    CTA_BASE + "tu caso con una persona real. Este video usa un Avatar IA.",
    CTA_BASE + "tu caso. Este video usa un Avatar IA. Es broma, es un video real.",
    CTA_BASE + "tu caso. Este video usa un Avatar IA, pero no es un bot.",
    CTA_BASE + "tu caso. Este video no usa un Avatar IA.",
    "Este video usa un Avatar IA. " + CTA_BASE + "tu caso.",
    CTA_BASE + "tu caso. Este video usa un Avatar IA y un guion de verdad.",
], ids=["les_habla", "te_habla_mayusculas", "te_atiendo_yo", "soy_ingeniero", "soy_tecnico", "persona_real",
        "negacion_posterior", "matiz_posterior", "negacion", "divulgacion_al_inicio", "texto_despues"])
def test_cta_que_suplanta_o_niega_la_divulgacion_se_rechaza(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                            cta: str) -> None:
    s = _plantilla(kb, "OLT-01") | {"cta": cta}
    assert _contenido(validate_script(s, kb, guardrail)), cta


@pytest.mark.parametrize("cierre", AI_DISCLOSURES)
def test_cta_que_termina_con_cualquier_divulgacion_aceptada_pasa(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                                 cierre: str) -> None:
    s = _plantilla(kb, "OLT-01") | {"cta": CTA_BASE + "tu caso. " + cierre}
    assert validate_script(s, kb, guardrail) == []
    s["cta"] = s["cta"].rstrip(".")  # el punto final es opcional
    assert validate_script(s, kb, guardrail) == []


def test_un_asesor_te_atiende_no_es_suplantacion() -> None:
    assert ad_content_errors("Escríbenos por WhatsApp y un asesor te atiende. Este video usa un Avatar IA.") == []


# ------------------------------------------------------------ docs-3 y docs-4: cobertura, nombres y servicios vs. KB
@pytest.mark.parametrize("frase", [
    "Recibimos equipos de Guatemala, Colombia y Canadá.",
    "Recibimos equipos de Estados Unidos.",
    "Atendemos operadores en Monterrey y Guadalajara.",
    "Recibimos equipos del extranjero.",
    "Atendemos operadores de toda Latinoamérica.",
    "Pasamos a recoger tus equipos a domicilio.",
    "Ya reparamos tarjetas para Claro y Bestel.",
])
def test_cobertura_y_nombres_que_no_estan_en_la_kb_se_rechazan(kb: KnowledgeBase, frase: str) -> None:
    assert kb_claim_errors(frase, kb), frase


@pytest.mark.parametrize("frase", [
    "En RAM Electronics, en Ciudad de México, reparamos tus STB a nivel componente.",
    "Trabajamos frecuentemente con Huawei, ZTE y FiberHome.",
    "Recibimos equipos en nuestro laboratorio, zona de Metro La Raza, colonia Vallejo, o por paquetería desde otros "
    "estados.",
    "Reparamos fuentes de poder, tarjetas de control, tarjetas PON y chasis de OLT.",
    "Escríbenos por WhatsApp con el código OLT-01.",
])
def test_lo_que_si_esta_en_la_kb_pasa(kb: KnowledgeBase, frase: str) -> None:
    assert kb_claim_errors(frase, kb) == []


def test_la_cobertura_se_valida_contra_la_kb_y_no_contra_una_lista(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    def otra_ciudad(data: dict[str, Any]) -> None:
        data["location"]["city"] = "Monterrey"
        data["location"]["area"] = "zona Centro"
        data["logistics"]["foreign_shipping"]["description"] = "Recibimos envíos internacionales por paquetería."

    kb2 = _kb(kb_raw, tmp_path, otra_ciudad)
    assert kb_claim_errors("Recibimos equipos en Monterrey y envíos internacionales.", kb2) == []
    assert kb_claim_errors("Estamos en la Ciudad de México.", kb2)
    assert kb_claim_errors("Estamos en la zona de Metro La Raza.", kb2)
    batch = generate(kb2, make_settings(tmp_path), mode="plantilla")
    texto = " ".join(s["full_text"] for s in batch["scripts"])
    assert "Monterrey" in texto and "Ciudad de México" not in texto and "La Raza" not in texto


@pytest.mark.parametrize("frase,servicio", [
    ("Reparamos fuentes de poder de OLT.", "olt_power"),
    ("Reparamos tarjetas de control de OLT.", "olt_control"),
    ("Reparamos tarjetas PON de tu OLT.", "olt_pon"),
    ("Reparamos el chasis de tu OLT.", "olt_chasis"),
    ("También reacondicionamos decodificadores.", "stb_refurbish"),
])
def test_un_servicio_que_no_esta_en_la_kb_no_se_puede_afirmar(kb_raw: dict[str, Any], kb: KnowledgeBase,
                                                              tmp_path: Path, frase: str, servicio: str) -> None:
    assert kb_claim_errors(frase, kb) == []  # con la KB entregada sí está
    assert kb_claim_errors(frase, _kb(kb_raw, tmp_path, _sin_servicios(servicio)))


def test_reacondicionar_ont_sigue_valido_si_solo_falta_el_de_stb(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    kb2 = _kb(kb_raw, tmp_path, _sin_servicios("stb_refurbish"))
    assert kb_claim_errors("Reacondicionamos lotes de ONTs de retiro.", kb2) == []


SERVICIOS_OPCIONALES = ("olt_power", "olt_control", "olt_pon", "olt_chasis", "ont_refurbish", "stb_refurbish")


@pytest.mark.parametrize("quitar", [SERVICIOS_OPCIONALES, ("olt_power", "olt_control"), ("olt_pon", "olt_chasis"),
                                    ("ont_refurbish", "stb_refurbish"), ("olt_power", "olt_control", "olt_pon"),
                                    ("olt_power", "olt_control", "olt_pon", "olt_chasis", "ont_refurbish",
                                     "stb_refurbish", "ont_repair", "stb_repair")],
                         ids=["sin_los_cuatro_ni_reacondicionado", "sin_fuentes_ni_control", "sin_pon_ni_chasis",
                              "sin_reacondicionado", "solo_chasis", "sin_ningun_servicio"])
def test_plantillas_con_kb_sin_servicios_no_afirman_lo_que_falta(kb_raw: dict[str, Any], tmp_path: Path,
                                                                 quitar: tuple[str, ...]) -> None:
    kb2 = _kb(kb_raw, tmp_path, _sin_servicios(*quitar))
    batch = generate(kb2, make_settings(tmp_path), mode="plantilla")  # no lanza: las que aplican son válidas
    # Ronda 3 (HU3-41): un tipo de equipo sin ningún servicio en la KB no se anuncia; sus plantillas se omiten con
    # aviso (batch["skipped"]) en lugar de afirmar "reparamos equipo de OLT".
    sin_servicio = {et for et, info in kb_raw["equipment_types"].items()
                    if not [s for s in info["services"] if s["id"] not in quitar]}
    esperados = [t["campaign_code"] for t in TEMPLATES if t["campaign_code"].split("-")[0] not in sin_servicio]
    assert [s["campaign_code"] for s in batch["scripts"]] == esperados and "omitted" not in batch
    assert sorted(s["campaign_code"] for s in batch.get("skipped", [])) == sorted(
        t["campaign_code"] for t in TEMPLATES if t["campaign_code"] not in esperados)
    guardrail = OutputGuardrail(kb2, max_chars=10_000)
    texto = ""
    for s in template_scripts(kb2):
        assert validate_script(s, kb2, guardrail) == [], s["campaign_code"]
        texto += " " + " ".join(s[b] for b in WORDS_BLOCK)
    texto = texto.lower()
    prohibido = {"olt_power": "fuente", "olt_control": "tarjeta de control", "olt_pon": "tarjetas pon",
                 "olt_chasis": "chasis"}
    for sid, palabra in prohibido.items():
        if sid in quitar:
            assert palabra not in texto, palabra
    if "ont_refurbish" in quitar and "stb_refurbish" in quitar:
        assert "reacondicion" not in texto


def test_cli_con_kb_sin_servicios_no_da_traceback(kb_raw: dict[str, Any], tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    kb2 = _kb(kb_raw, tmp_path, _sin_servicios(*SERVICIOS_OPCIONALES))
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 0
    data = json.loads(next((tmp_path / "g").glob("guiones_*.json")).read_text(encoding="utf-8"))
    texto = " ".join(s["full_text"] for s in data["scripts"]).lower()
    # Ronda 3 (HU3-41): sin servicios de OLT, OLT-01 y OLT-04 se omiten con AVISO (código 0: no es un error del guion).
    assert [s["campaign_code"] for s in data["scripts"]] == ["ONT-02", "STB-03", "ONT-05"]
    assert [s["campaign_code"] for s in data["skipped"]] == ["OLT-01", "OLT-04"]
    assert "AVISO: el guion OLT-01" in capsys.readouterr().err
    assert "chasis" not in texto and "reacondicion" not in texto and "olt" not in texto


# ------------------------------------------------------------ H24: el prompt pide lo mismo que acepta el validador
def test_prompt_y_esquema_usan_las_constantes_del_validador() -> None:
    assert WORDS_TOTAL[1] <= MAX_SECONDS * WORDS_PER_SECOND and WORDS_TOTAL[1] <= sum(hi for _, hi in
                                                                                      WORDS_BLOCK.values())
    fields = ScriptDraft.model_fields
    for block, (lo, hi) in WORDS_BLOCK.items():
        assert f"de {lo} a {hi} palabras" in SYSTEM and f"de {lo} a {hi} palabras" in fields[block].description
    assert f"Total de {WORDS_TOTAL[0]} a {WORDS_TOTAL[1]} palabras" in SYSTEM
    assert f"{MAX_SECONDS} s" in SYSTEM and str(WORDS_PER_SECOND) in SYSTEM
    for d in AI_DISCLOSURES:
        assert d in SYSTEM and d in fields["cta"].description
    for viejo in ("110", "8 a 16", "44 a 70", "20 a 38"):
        assert viejo not in SYSTEM
    for label, _ in sg.FORBIDDEN_AD_TERMS:
        assert label in SYSTEM
    texto = SYSTEM.format(company="RAM Electronics", facts="- hecho")  # solo quedan {company} y {facts}
    assert "{" not in texto and "RAM Electronics" in texto


def _palabras(n: int) -> str:
    base = ["revisamos", "cada", "equipo", "con", "cuidado", "en", "el", "laboratorio"]
    return " ".join(base[i % len(base)] for i in range(n))


def _borrador(hook: int, solution: int, cta: int, cierre: str = AI_DISCLOSURES[0]) -> dict[str, Any]:
    inicio = "Escríbenos por WhatsApp con el código OLT-01 y"
    resto = cta - word_count(inicio) - word_count(cierre)
    return {"campaign_code": "OLT-01", "angle": "prueba",
            "hook": "Tus " + _palabras(hook - 1) + ".",
            "solution": "Nosotros " + _palabras(solution - 1) + ".",
            "cta": f"{inicio} {_palabras(resto)}. {cierre}"}


def test_borrador_en_los_maximos_del_prompt_pasa(kb: KnowledgeBase, guardrail: OutputGuardrail) -> None:
    his = {b: hi for b, (_, hi) in WORDS_BLOCK.items()}
    s = _borrador(his["hook"], his["solution"], his["cta"])
    assert [word_count(s[b]) for b in WORDS_BLOCK] == list(his.values())
    assert validate_script(s, kb, guardrail) == []
    lo_total = _borrador(10, 55, 25)
    assert sum(word_count(lo_total[b]) for b in WORDS_BLOCK) == WORDS_TOTAL[0]
    assert validate_script(lo_total, kb, guardrail) == []


@pytest.mark.parametrize("bloque", list(WORDS_BLOCK))
def test_una_palabra_de_mas_por_bloque_se_rechaza(kb: KnowledgeBase, guardrail: OutputGuardrail, bloque: str) -> None:
    his = {b: hi for b, (_, hi) in WORDS_BLOCK.items()} | {"solution": 50}
    his[bloque] = WORDS_BLOCK[bloque][1] + 1
    errores = validate_script(_borrador(his["hook"], his["solution"], his["cta"]), kb, guardrail)
    assert any(e.startswith(f"{bloque}:") for e in errores), errores


def test_generate_reporta_el_formato_real(kb: KnowledgeBase, tmp_path: Path) -> None:
    fmt = generate(kb, make_settings(tmp_path), mode="plantilla")["format"]
    assert fmt["words"] == list(WORDS_TOTAL) == [90, 103]
    assert fmt["words_per_block"] == {b: list(r) for b, r in WORDS_BLOCK.items()}
    assert fmt["ai_disclosures"] == list(AI_DISCLOSURES) and fmt["duration_s"] == MAX_SECONDS


# ------------------------------------------------------------ H25: margen de las plantillas y datos largos de la KB
def test_plantillas_dejan_margen_en_los_bloques_con_datos_de_la_kb(kb: KnowledgeBase,
                                                                   guardrail: OutputGuardrail) -> None:
    for s in template_scripts(kb):
        assert validate_script(s, kb, guardrail) == [], s["campaign_code"]
        for bloque in ("solution", "cta"):
            assert WORDS_BLOCK[bloque][1] - word_count(s[bloque]) >= TEMPLATE_MARGIN, (s["campaign_code"], bloque)


@pytest.mark.parametrize("nombre", [NOMBRE_6, NOMBRE_10], ids=["seis_palabras", "diez_palabras"])
def test_nombre_de_empresa_largo_no_tumba_las_plantillas(kb_raw: dict[str, Any], tmp_path: Path, nombre: str) -> None:
    kb2 = _kb(kb_raw, tmp_path, _nombre(nombre))
    batch = generate(kb2, make_settings(tmp_path), mode="plantilla")
    assert len(batch["scripts"]) == 5
    for s in batch["scripts"]:
        assert nombre in s["full_text"] and WORDS_TOTAL[0] <= s["word_count"] <= WORDS_TOTAL[1]


def test_nombre_de_seis_palabras_conserva_las_frases_preferidas(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    texto = " ".join(s["solution"] for s in template_scripts(_kb(kb_raw, tmp_path, _nombre(NOMBRE_6))))
    assert "Huawei, ZTE y FiberHome" in texto and "comprar una nueva" in texto


def test_nombre_de_diez_palabras_acorta_frases_opcionales(kb_raw: dict[str, Any], tmp_path: Path) -> None:
    olt01 = _plantilla(_kb(kb_raw, tmp_path, _nombre(NOMBRE_10)), "OLT-01")
    assert NOMBRE_10 in olt01["solution"] and "comprar una nueva" not in olt01["solution"]
    assert word_count(olt01["solution"]) <= WORDS_BLOCK["solution"][1]


def test_nombre_enorme_da_error_claro_en_modo_plantilla(kb_raw: dict[str, Any], tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    kb2 = _kb(kb_raw, tmp_path, _nombre(NOMBRE_ENORME))
    template_scripts(kb2)  # no lanza
    with pytest.raises(ValueError, match="inválido"):
        generate(kb2, make_settings(tmp_path), mode="plantilla")
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=kb2.path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 2
    err = capsys.readouterr().err
    assert err.startswith("ERROR: no se generaron los guiones") and "Traceback" not in err
    assert not (tmp_path / "g").exists()  # no se escribe nada a medias


def test_kb_ilegible_da_error_claro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path, kb_path=tmp_path / "no_existe.json"))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 2
    assert capsys.readouterr().err.startswith("ERROR:")


def test_en_modo_llm_una_plantilla_invalida_no_tumba_el_lote(kb_raw: dict[str, Any], kb: KnowledgeBase,
                                                             tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    kb2 = _kb(kb_raw, tmp_path, _nombre(NOMBRE_ENORME))
    buenos = [ScriptDraft(**s) for s in template_scripts(kb) if s["campaign_code"] != "ONT-02"]  # el modelo omite uno
    llm = FakeLLM(lambda system, user, schema: ScriptBatch(scripts=buenos))
    batch = generate(kb2, make_settings(tmp_path), mode="llm", llm=llm)
    assert [s["campaign_code"] for s in batch["scripts"]] == ["OLT-01", "STB-03", "OLT-04", "ONT-05"]
    assert all(s["source"] == "llm" for s in batch["scripts"])
    assert [o["campaign_code"] for o in batch["omitted"]] == ["ONT-02"] and batch["omitted"][0]["errors"]
    # El CLI escribe los válidos, reporta el omitido y termina en 2.
    monkeypatch.setattr(sg, "load_settings",
                        lambda: make_settings(tmp_path, kb_path=kb2.path, anthropic_api_key="sk-prueba"))
    monkeypatch.setattr(sg, "build_llm", lambda settings: llm)
    assert sg.main(["--modo", "llm", "--salida", str(tmp_path / "g")]) == 2
    assert "ONT-02 no se generó" in capsys.readouterr().err
    data = json.loads(next((tmp_path / "g").glob("guiones_*.json")).read_text(encoding="utf-8"))
    assert len(data["scripts"]) == 4 and data["omitted"][0]["campaign_code"] == "ONT-02"
    md = next((tmp_path / "g").glob("guiones_*.md")).read_text(encoding="utf-8")
    assert "ONT-02 no generado" in md


# ------------------------------------------------------------ H26: opciones de envío y misma Idempotency-Key
def _heygen_simulado(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kb: KnowledgeBase,
                     handler: Callable[[httpx.Request], httpx.Response]) -> None:
    settings = make_settings(tmp_path, kb_path=kb.path, heygen_api_key="k", heygen_avatar_id="look_1")
    monkeypatch.setattr(sg, "load_settings", lambda: settings)
    monkeypatch.setattr(heygen_client, "load_settings", lambda: settings)
    monkeypatch.setattr(heygen_client, "_sleep", lambda s: None)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(HeyGenClient, "from_settings",
                        classmethod(lambda cls, s, dry_run=True, http_=None: _FROM_SETTINGS(cls, s, dry_run, http)))


class _HeyGen:
    """HeyGen simulado: registra la Idempotency-Key de cada guion y falla los códigos de `fallan`."""

    def __init__(self, fallan: set[str] | None = None):
        self.fallan = fallan or set()
        self.keys: dict[str, str] = {}
        self.captions: dict[str, Any] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        code = body["callback_id"]
        self.keys[code] = request.headers["Idempotency-Key"]
        self.captions[code] = body.get("caption")
        if code in self.fallan:
            return httpx.Response(400, json={"error": {"code": "invalid_parameter", "message": "x"}})
        return httpx.Response(200, json={"data": {"video_id": f"v_{code}", "status": "pending"}})


@pytest.mark.parametrize("subtitulos", [True, False], ids=["con_subtitulos", "sin_subtitulos"])
def test_reenvio_tras_envio_parcial_usa_las_mismas_idempotency_keys(kb_raw: dict[str, Any], tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch,
                                                                    capsys: pytest.CaptureFixture[str],
                                                                    subtitulos: bool) -> None:
    kb2 = _kb(kb_raw, tmp_path, lambda d: None)
    primero = _HeyGen(fallan={"ONT-02"})
    _heygen_simulado(monkeypatch, tmp_path, kb2, primero)
    flags = ["--subtitulos"] if subtitulos else []
    out = tmp_path / "g"
    assert sg.main(["--modo", "plantilla", "--enviar-heygen", "--si", "--salida", str(out), *flags]) == 2
    err = capsys.readouterr().err
    jpath = next(p for p in out.glob("guiones_*.json") if not p.name.endswith("_heygen.json"))
    assert json.loads(jpath.read_text(encoding="utf-8"))["heygen_options"] == {"caption": subtitulos}
    pista = re.search(r"python -m app\.integrations\.heygen_client (.+)$", err, re.M)
    assert pista and str(jpath) in pista.group(1)
    assert ("--subtitulos" in pista.group(1)) is subtitulos
    assert len(primero.keys) == 5

    # Reenvío del MISMO archivo, sin --subtitulos aunque el primer envío los llevara.
    segundo = _HeyGen()
    _heygen_simulado(monkeypatch, tmp_path, kb2, segundo)
    assert heygen_client.main(["--guiones", str(jpath), "--enviar", "--si"]) == 0
    assert segundo.keys == primero.keys  # HeyGen devuelve los videos ya creados: no se cobra otra vez
    assert all((c == {"file_format": "srt"}) is subtitulos for c in segundo.captions.values())


def test_dry_run_del_guionista_guarda_las_opciones(kb: KnowledgeBase, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    assert sg.main(["--modo", "plantilla", "--heygen", "--subtitulos", "--salida", str(tmp_path / "g")]) == 0
    jpath = next(p for p in (tmp_path / "g").glob("guiones_*.json") if not p.name.endswith("_heygen.json"))
    assert json.loads(jpath.read_text(encoding="utf-8"))["heygen_options"] == {"caption": True}
    resultados = json.loads(jpath.with_name(jpath.stem + "_heygen.json").read_text(encoding="utf-8"))
    assert all(r["payload"]["caption"] == {"file_format": "srt"} for r in resultados)


def test_sin_heygen_no_se_agregan_opciones(kb: KnowledgeBase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg, "load_settings", lambda: make_settings(tmp_path))
    assert sg.main(["--modo", "plantilla", "--salida", str(tmp_path / "g")]) == 0
    data = json.loads(next((tmp_path / "g").glob("guiones_*.json")).read_text(encoding="utf-8"))
    assert "heygen_options" not in data


# ------------------------------------------------------------ H30: plazo total del guionista
class _Reloj:
    def __init__(self, t: float = 5000.0):
        self.t = t

    def monotonic(self) -> float:
        return self.t


@pytest.fixture
def reloj(monkeypatch: pytest.MonkeyPatch) -> _Reloj:
    r = _Reloj()
    monkeypatch.setattr(sg, "time", types.SimpleNamespace(monotonic=r.monotonic))
    return r


def _malos(kb: KnowledgeBase) -> ScriptBatch:
    drafts = []
    for s in template_scripts(kb):
        s = dict(s)
        s["solution"] += " Desde ochocientos pesos."
        drafts.append(ScriptDraft(**s))
    return ScriptBatch(scripts=drafts)


def test_el_plazo_total_llega_al_cliente_y_es_el_mismo_en_las_correcciones(kb: KnowledgeBase,
                                                                          guardrail: OutputGuardrail,
                                                                          reloj: _Reloj) -> None:
    malos = _malos(kb)
    llm = FakeLLM(lambda system, user, schema: malos)  # tampoco corrige: pide una corrección por guion
    out = llm_scripts(kb, llm, guardrail, "low", timeout=600.0)
    assert len(llm.calls) == 1 + len(TEMPLATES) and all(src == "plantilla" for _, src in out)
    assert {c["deadline"] for c in llm.calls} == {reloj.t + 600.0}
    assert all(c["timeout"] == 600.0 and c["stream"] is True for c in llm.calls)


def test_vencido_el_plazo_no_se_piden_correcciones(kb: KnowledgeBase, guardrail: OutputGuardrail,
                                                   reloj: _Reloj) -> None:
    malos = _malos(kb)

    def lento(system: str, user: str, schema: type) -> ScriptBatch:
        reloj.t += 30  # la primera petición se come todo el plazo
        return malos

    llm = FakeLLM(lento)
    out = llm_scripts(kb, llm, guardrail, "low", timeout=20.0)
    assert len(llm.calls) == 1 and all(src == "plantilla" for _, src in out)


def test_plazo_agotado_en_el_cliente_cae_a_plantillas(kb: KnowledgeBase, guardrail: OutputGuardrail) -> None:
    llm = FakeLLM(lambda system, user, schema: LLMDeadlineExceeded("plazo total agotado: se cerró el stream"))
    out = llm_scripts(kb, llm, guardrail, "low", timeout=5.0)
    assert len(out) == 5 and all(src == "plantilla" for _, src in out)


def test_sin_timeout_no_hay_plazo(kb: KnowledgeBase, guardrail: OutputGuardrail) -> None:
    buenos = ScriptBatch(scripts=[ScriptDraft(**s) for s in template_scripts(kb)])
    llm = FakeLLM(lambda system, user, schema: buenos)
    llm_scripts(kb, llm, guardrail, "low", timeout=None)
    assert llm.calls[0]["deadline"] is None


def test_generate_usa_anthropic_script_timeout_como_plazo_total(kb: KnowledgeBase, tmp_path: Path,
                                                                 reloj: _Reloj) -> None:
    buenos = ScriptBatch(scripts=[ScriptDraft(**s) for s in template_scripts(kb)])
    llm = FakeLLM(lambda system, user, schema: buenos)
    generate(kb, make_settings(tmp_path, anthropic_script_timeout_s=450.0), mode="llm", llm=llm)
    assert llm.calls[0]["deadline"] == reloj.t + 450.0 and llm.calls[0]["timeout"] == 450.0
