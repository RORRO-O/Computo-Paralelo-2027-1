"""Guionista: 5 guiones de 40 s (90-110 palabras) con 3 bloques, código de campaña y divulgación "Avatar IA"."""
from __future__ import annotations

import json
from pathlib import Path

from app.agents.script_generator import (AI_LABEL, TEMPLATES, WORDS_TOTAL, ScriptBatch, ScriptDraft, generate,
                                         template_scripts, write_outputs)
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
        assert 30 <= s["estimated_seconds"] <= 45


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
    assert AI_LABEL in md and "TikTok" in md and "YouTube" in md and "| 3 | 28-40 s |" in md
