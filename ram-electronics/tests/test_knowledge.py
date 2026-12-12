"""Base de conocimiento: estructura, marcadores [COMPLETAR_...], FAQ y lo que se expone al modelo y a la landing."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.knowledge import UNKNOWN, KnowledgeBase, faqs_markdown, has_placeholder
from tests.conftest import KB_PATH, ROOT


def test_kb_entregada_es_valida(kb: KnowledgeBase) -> None:
    assert kb.validate() == []


def test_kb_invalida_se_rechaza_al_cargar(kb_raw: dict, tmp_path: Path) -> None:
    data = json.loads(json.dumps(kb_raw))
    data["models"][0]["status"] = "casi_seguro"
    p = tmp_path / "kb.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        KnowledgeBase.load(p)


def test_contenido_minimo_pedido(kb: KnowledgeBase) -> None:
    assert set(kb.data["equipment_types"]) == {"OLT", "ONT", "STB"}
    olt_services = " ".join(s["name"].lower() for s in kb.data["equipment_types"]["OLT"]["services"])
    for parte in ("chasis", "control", "pon", "fuente"):
        assert parte in olt_services
    frecuentes = {b["name"] for b in kb.brands() if b.get("frequent")}
    assert {"Huawei", "ZTE", "FiberHome"} <= frecuentes
    assert {"OLT-01", "ONT-02", "STB-03"} <= set(kb.campaigns())
    assert "La Raza" in kb.known("location.area")
    assert kb.get("logistics.foreign_shipping.available") is True
    # Tiempos y garantía quedan como marcadores explícitos hasta que el negocio los llene.
    assert has_placeholder(kb.get("warranty.months"))
    assert has_placeholder(kb.get("service_times.diagnosis_days"))


def test_marcadores_son_desconocidos(kb: KnowledgeBase) -> None:
    pendientes = kb.placeholders()
    assert pendientes, "la KB de ejemplo debe traer marcadores [COMPLETAR_...]"
    for path, _value in pendientes:
        assert kb.known(path) is None, path


def test_ningun_modelo_confirmado_de_fabrica(kb: KnowledgeBase) -> None:
    # Hasta que el laboratorio confirme modelos, el agente no puede prometer ninguno.
    assert kb.confirmed_models() == []
    assert kb.analyze_models("Tengo una Huawei MA5800-X7")["unconfirmed"] == ["Huawei MA5800-X7"]


def test_analyze_models_une_tokens_y_separa_estados(filled_kb: KnowledgeBase) -> None:
    r = filled_kb.analyze_models("Tenemos HG8245H, una MA5800 X7, ZTE C320 y unas HG8247Q")
    assert r["confirmed"] == ["Huawei HG8245H"]
    assert set(r["unconfirmed"]) == {"Huawei MA5800-X7", "ZTE C320"}
    assert r["unlisted"] == ["HG8247Q"]


def test_prompt_y_landing_sin_marcadores(kb: KnowledgeBase) -> None:
    facts = kb.facts_for_prompt()
    assert "[COMPLETAR_" not in facts
    assert UNKNOWN in facts
    assert "[COMPLETAR_" not in json.dumps(kb.public_info(), ensure_ascii=False)


def test_diez_faqs_completas(kb: KnowledgeBase) -> None:
    faqs = kb.faqs()
    assert len(faqs) == 10
    assert len({f["id"] for f in faqs}) == 10
    for f in faqs:
        assert f["question"] and f["answer"] and f["answer_if_missing"] and f["keywords"]
        answer = kb.faq_answer(f)
        assert "[COMPLETAR_" not in answer and "{" not in answer, f["id"]


def test_render_usa_dato_conocido_o_cae_a_la_alterna(kb: KnowledgeBase, filled_kb: KnowledgeBase) -> None:
    assert kb.render("Garantía de {warranty.months} meses") is None
    assert filled_kb.render("Garantía de {warranty.months} meses") == "Garantía de 3 meses"
    garantia = next(f for f in kb.faqs() if f["id"] == "faq_garantia")
    assert kb.faq_answer(garantia) == garantia["answer_if_missing"]
    assert "3" in filled_kb.faq_answer(garantia)


def test_faqs_md_sincronizado_con_la_kb(kb: KnowledgeBase) -> None:
    md = (ROOT / "data" / "faqs.md").read_text(encoding="utf-8")
    assert md == faqs_markdown(kb), "data/faqs.md está desactualizado: corre python -m app.knowledge --exportar-faqs"


def test_kb_carga_desde_disco() -> None:
    assert KnowledgeBase.load(KB_PATH).company_name == "RAM Electronics"
