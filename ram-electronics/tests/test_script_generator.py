"""Guionista: 5 guiones de 40 s (90-103 palabras) con 3 bloques, código de campaña y divulgación "Avatar IA"."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.script_generator import (AI_LABEL, TEMPLATES, WORDS_TOTAL, ScriptBatch, ScriptDraft,
                                         ad_content_errors, generate, template_scripts, validate_script,
                                         write_outputs)
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from tests.conftest import make_settings


def _revisa(batch: dict) -> None:
    assert len(batch["scripts"]) == 5
    codigos = [s["campaign_code"] for s in batch["scripts"]]
    assert len(set(codigos)) == 5 and {"OLT-01", "ONT-02", "STB-03"} <= set(codigos)
    for s in batch["scripts"]:
        assert WORDS_TOTAL[0] <= s["word_count"] <= WORDS_TOTAL[1]
        assert [b["start_s"] for b in s["blocks"]] == [0, 5, 28] and s["blocks"][-1]["end_s"] == 40
        cta = s["blocks"][2]["text"]
        assert "WhatsApp" in cta and s["campaign_code"] in cta and AI_LABEL in cta
        assert "$" not in s["full_text"] and "[COMPLETAR_" not in s["full_text"]
        assert 30 <= s["estimated_seconds"] <= 40
        for b, (lo, hi) in zip(s["blocks"], [(0, 5), (5, 28), (28, 40)]):  # cada bloque cabe en su ventana
            assert b["words"] / 2.6 <= hi - lo + 0.5


def test_plantillas_cumplen_el_formato(kb: KnowledgeBase, tmp_path: Path) -> None:
    batch = generate(kb, make_settings(tmp_path), mode="plantilla")
    _revisa(batch)
    assert all(s["source"] == "plantilla" for s in batch["scripts"])


def test_auto_sin_llave_usa_plantillas(kb: KnowledgeBase, tmp_path: Path) -> None:
    assert generate(kb, make_settings(tmp_path), mode="auto")["mode"] == "plantilla"


def test_guiones_del_modelo_validos_se_usan(kb: KnowledgeBase, tmp_path: Path) -> None:
    buenos = ScriptBatch(scripts=[ScriptDraft(**s) for s in template_scripts(kb)])
    llm = FakeLLM(lambda system, user, schema: buenos)
    batch = generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    _revisa(batch)
    assert all(s["source"] == "llm" for s in batch["scripts"])
    assert "HECHOS" in llm.calls[0]["system"] and "[COMPLETAR_" not in llm.calls[0]["system"]


def test_guion_del_modelo_con_precio_se_corrige_o_se_reemplaza(kb: KnowledgeBase, tmp_path: Path) -> None:
    malos = []
    for s in template_scripts(kb):
        s = dict(s)
        s["solution"] = s["solution"] + " Desde $499 por equipo y listo en 3 días."
        malos.append(ScriptDraft(**s))
    llm = FakeLLM(lambda system, user, schema: ScriptBatch(scripts=malos))  # tampoco corrige
    batch = generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    _revisa(batch)
    assert all(s["source"] == "plantilla" for s in batch["scripts"])
    assert len(llm.calls) == 1 + len(TEMPLATES)  # una petición y un intento de corrección por guion


def test_salidas_json_y_markdown(kb: KnowledgeBase, tmp_path: Path) -> None:
    batch = generate(kb, make_settings(tmp_path), mode="plantilla")
    jpath, mpath = write_outputs(batch, kb, tmp_path / "out")
    data = json.loads(jpath.read_text(encoding="utf-8"))
    assert len(data["scripts"]) == 5
    md = mpath.read_text(encoding="utf-8")
    # Ronda 4 (D-12): la tabla da el tiempo estimado de locución y, entre paréntesis, la ventana máxima del formato.
    assert AI_LABEL in md and "TikTok" in md and "YouTube" in md
    assert "| 3 | ≈" in md and " s (máx. 28-40 s) |" in md


def test_falla_inesperada_del_cliente_cae_a_plantillas(kb: KnowledgeBase, tmp_path: Path) -> None:
    # Una respuesta 200 malformada del SDK puede lanzar TypeError o JSONDecodeError; nunca debe tumbar el guionista.
    llm = FakeLLM(lambda system, user, schema: TypeError("'str' object has no attribute 'content'"))
    batch = generate(kb, make_settings(tmp_path), mode="llm", llm=llm)
    _revisa(batch)
    assert all(s["source"] == "plantilla" for s in batch["scripts"])


def test_guionista_usa_streaming_timeout_largo_y_un_reintento(kb: KnowledgeBase, tmp_path: Path) -> None:
    buenos = ScriptBatch(scripts=[ScriptDraft(**s) for s in template_scripts(kb)])
    llm = FakeLLM(lambda system, user, schema: buenos)
    generate(kb, make_settings(tmp_path, anthropic_script_timeout_s=600.0), mode="llm", llm=llm)
    assert llm.calls[0]["stream"] is True and llm.calls[0]["timeout"] == 600.0 and llm.calls[0]["max_retries"] == 1


@pytest.mark.parametrize("extra", [
    "Lo dejamos listo en tres días.",            # número escrito y plazo
    "Reparamos cien equipos al mes.",           # cien, mes
    "Con garantía por escrito.",                # garantía sin duración
    "Tus equipos quedan como nuevos.",          # promesa
    "Servicio rápido para tu operación.",       # rápido
    "Diagnóstico gratis en tu primer lote.",    # gratis
    "Pregunta por el descuento por volumen.",   # descuento
    "Atendemos más de 2 mil operadores.",       # cifra
    "Precio especial para integradores.",       # precio
    "Te aseguramos el mejor resultado.",        # asegurar
    "Envío exprés desde cualquier estado.",     # exprés
])
def test_validacion_estricta_de_anuncios(kb: KnowledgeBase, extra: str) -> None:
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    s = dict(template_scripts(kb)[0])
    s["solution"] = s["solution"].rsplit(" ", len(extra.split()))[0] + " " + extra  # mismo largo aproximado
    errors = validate_script(s, kb, guardrail)
    assert any("no permitid" in e or "guardarraíl" in e for e in errors), errors


def test_validacion_estricta_permite_articulos_codigo_y_desde(kb: KnowledgeBase) -> None:
    assert ad_content_errors("Escríbenos con el código ONT-02: un asesor te atiende desde nuestro laboratorio, "
                             "una tarjeta o uno de tus equipos.") == []


@pytest.mark.parametrize("extra", [
    "Garantía de por vida en cada tarjeta.",
    "Te las devolvemos en tiempo récord.",
    "Cuesta la mitad que un equipo nuevo.",
    "Ahorras en cada lote de equipos.",
    "Somos distribuidores autorizados de la marca.",
    "Ya confían en nosotros Telmex e Izzi.",
    "Recibimos equipos de Estados Unidos.",
    "Somos los mejores del país.",
])
def test_validacion_de_afirmaciones_comerciales_inventadas(kb: KnowledgeBase, extra: str) -> None:
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    s = dict(template_scripts(kb)[1])
    s["solution"] = s["solution"].rsplit(" ", len(extra.split()))[0] + " " + extra
    assert any("no permitid" in e for e in validate_script(s, kb, guardrail))


@pytest.mark.parametrize("cta", [
    "Escríbenos por WhatsApp con el código OLT-01 y un asesor revisa tu caso de inmediato. Este video no usa un Avatar IA.",
    "Escríbenos por WhatsApp con el código OLT-01 u ONT-02 y cuéntanos tu caso; un asesor te responde. Este video usa un Avatar IA.",
    "Soy Laura, ingeniera de soporte. Escríbenos por WhatsApp con el código OLT-01 y te respondo. Este video usa un Avatar IA.",
])
def test_divulgacion_exacta_y_un_solo_codigo(kb: KnowledgeBase, cta: str) -> None:
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    s = dict(template_scripts(kb)[0]) | {"cta": cta}
    assert validate_script(s, kb, guardrail)


def test_plantillas_siguen_la_kb_modificada(kb_raw: dict, tmp_path: Path) -> None:
    import copy
    data = copy.deepcopy(kb_raw)
    data["logistics"]["foreign_shipping"]["available"] = False
    data["location"]["area"] = "[COMPLETAR_AREA]"
    data["equipment_types"]["OLT"]["services"] = [s for s in data["equipment_types"]["OLT"]["services"]
                                                  if s["id"] != "olt_chasis"]
    kb2 = KnowledgeBase(data, tmp_path / "kb.json")
    batch = generate(kb2, make_settings(tmp_path), mode="plantilla")  # no lanza: todas siguen siendo válidas
    _revisa(batch)
    texto = " ".join(s["full_text"] for s in batch["scripts"]).lower()
    assert "otros estados" not in texto and "chasis" not in texto and "la raza" not in texto


def test_kb_claim_errors_detecta_afirmaciones_sin_respaldo(kb_raw: dict, tmp_path: Path) -> None:
    import copy
    from app.agents.script_generator import kb_claim_errors
    data = copy.deepcopy(kb_raw)
    data["logistics"]["foreign_shipping"]["available"] = False
    kb2 = KnowledgeBase(data, tmp_path / "kb.json")
    assert kb_claim_errors("Recibimos por paquetería desde otros estados.", kb2)


def test_markdown_no_se_rompe_con_saltos_o_barras(kb: KnowledgeBase, tmp_path: Path) -> None:
    from app.agents.script_generator import finalize, to_markdown
    s = dict(template_scripts(kb)[0])
    s["solution"] = s["solution"].replace(". ", ".\n\n", 1)
    out = finalize(s, "llm")
    assert "\n" not in out["blocks"][1]["text"]
    batch = {"generated_at": "x", "mode": "llm", "kb_version": "1", "scripts": [out | {"angle": "a | b"}]}
    out["blocks"][1]["text"] += " a | b"
    md = to_markdown(batch, kb)
    assert "a \\| b" in md


def test_enviar_heygen_sin_llaves_falla_antes_de_generar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    from app.agents import script_generator
    monkeypatch.setattr(script_generator, "load_settings", lambda: make_settings(tmp_path))
    monkeypatch.setattr(script_generator, "generate", lambda *a, **k: pytest.fail("no debe generar"))
    assert script_generator.main(["--enviar-heygen", "--si"]) == 2  # --enviar-heygen implica --heygen
    assert "HEYGEN_API_KEY" in capsys.readouterr().err


def test_resultados_de_heygen_se_guardan_aunque_falle_el_envio(kb: KnowledgeBase, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    from app.agents import script_generator
    monkeypatch.setattr(script_generator, "load_settings", lambda: make_settings(tmp_path))

    def boom(*a: object, **k: object) -> list:
        raise RuntimeError("falla de red inesperada")
    monkeypatch.setattr(script_generator, "send_scripts", boom)
    assert script_generator.main(["--modo", "plantilla", "--heygen", "--salida", str(tmp_path / "g")]) == 2
    assert list((tmp_path / "g").glob("*_heygen.json"))
