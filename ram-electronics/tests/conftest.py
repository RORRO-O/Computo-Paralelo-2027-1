"""Fixtures compartidas: KB real y KB "llenada", base y notificaciones en tmp_path, LLM falso y HTTP simulado.

Ninguna prueba llama a una API real (Anthropic, Meta o HeyGen): los transportes HTTP son httpx.MockTransport y el
modelo es FakeLLM. Las pruebas con API real están en test_live.py y solo corren con `pytest -m live`.
"""
from __future__ import annotations

import copy
import inspect
import json
import re
import sys
import types
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agents import whatsapp_qualifier  # noqa: E402
from app.config import Settings  # noqa: E402
from app.knowledge import KnowledgeBase  # noqa: E402
from app.llm import AgentTurn, FakeLLM, LeadData  # noqa: E402
from app.main import Container, build_container  # noqa: E402
from app.textnorm import _quantity_scan_cached  # noqa: E402

KB_PATH = ROOT / "data" / "knowledge_base.json"

# ================================================================================ pruebas que miden tiempo de pared
# `make test` corre en paralelo (pytest-xdist) las pruebas que no leen el reloj y después, solas y en serie, las que sí
# (marca `rendimiento`): con otros procesos compitiendo por los núcleos, un tope como 0.5 s mide la carga de la máquina
# y no el código. Es la regla del curso: compilar en paralelo sí, medir en paralelo nunca.
# La marca se pone sola a toda prueba que lee el reloj (time.perf_counter() o time.monotonic()) directamente o por
# medio de una función auxiliar de tests/ (p. ej. _segundos de test_rendimiento_ronda4). Un reloj falso
# (`reloj.monotonic()`) no cuenta.
_LEE_RELOJ = re.compile(r"(?:\btime\.|(?<![\w.]))(?:perf_counter|monotonic)(?:_ns)?\(\)")
_TESTS_DIR = Path(__file__).resolve().parent


def _nombres(code: types.CodeType) -> Iterator[str]:
    """Nombres globales y atributos que usa una función, incluidas sus funciones anidadas y lambdas."""
    yield from code.co_names
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _nombres(const)


def _lee_reloj(fn: Any, vistos: set[types.CodeType] | None = None) -> bool:
    """¿La función lee el reloj, directamente o por medio de una función auxiliar definida en tests/?"""
    vistos = set() if vistos is None else vistos
    fn = inspect.unwrap(fn)
    code = getattr(fn, "__code__", None)
    if code is None or code in vistos:
        return False
    vistos.add(code)
    try:
        if _LEE_RELOJ.search(inspect.getsource(fn)):
            return True
    except (OSError, TypeError):
        return False
    globales = getattr(fn, "__globals__", {})
    for nombre in set(_nombres(code)):
        obj = globales.get(nombre)
        if (inspect.isfunction(obj) and Path(obj.__code__.co_filename).resolve().is_relative_to(_TESTS_DIR)
                and _lee_reloj(obj, vistos)):
            return True
    return False


@pytest.hookimpl(tryfirst=True)  # antes de que `-m` filtre por marcas
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    resultado: dict[Any, bool] = {}
    for item in items:
        fn = getattr(item, "function", None)
        if fn is None:
            continue
        clave = getattr(fn, "__code__", fn)
        if clave not in resultado:
            resultado[clave] = _lee_reloj(fn)
        if resultado[clave]:
            item.add_marker(pytest.mark.rendimiento)


@pytest.fixture(autouse=True)
def _cache_de_cantidades_vacia() -> None:
    """Integrador, ronda 7: cada prueba empieza con la caché de _quantity_scan vacía. Así las pruebas de rendimiento
    miden el escaneo en frío aunque otra prueba ya haya escaneado el mismo texto."""
    _quantity_scan_cached.cache_clear()


# Integrador, ronda 8 (GB2 r7gb-hoy-09): un miércoles hábil. Con él 'hoy' y 'mañana' caen entre semana y ninguna
# prueba depende del día en que corre.
HOY_DE_PRUEBA = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def _hoy_fijo(monkeypatch: pytest.MonkeyPatch) -> None:
    """El calificador pasa al guardarraíl la fecha de la Ciudad de México (local_today); en pruebas es HOY_DE_PRUEBA.
    Una prueba que necesita otro día construye el agente con `today=` o reemplaza `container.agent._today_fn`."""
    monkeypatch.setattr(whatsapp_qualifier, "local_today", lambda: HOY_DE_PRUEBA)


@pytest.fixture(scope="session")
def kb_raw() -> dict[str, Any]:
    return json.loads(KB_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def kb(kb_raw: dict[str, Any]) -> KnowledgeBase:
    """La KB tal como se entrega: con marcadores [COMPLETAR_...] y ningún modelo confirmado."""
    return KnowledgeBase(copy.deepcopy(kb_raw), KB_PATH)


def filled_kb_data(kb_raw: dict[str, Any]) -> dict[str, Any]:
    """Una KB como la tendría el negocio después de llenarla: garantía de 3 meses, diagnóstico de 2 a 3 días y dos
    modelos confirmados (Huawei HG8245H y ZTE F660). El resto sigue pendiente."""
    data = copy.deepcopy(kb_raw)
    data["warranty"]["months"] = "3"
    data["warranty"]["coverage"] = "la falla reparada y los componentes reemplazados"
    data["service_times"]["diagnosis_days"] = "2 a 3"
    for m in data["models"]:
        if m.get("model") in {"HG8245H", "F660"}:
            m["status"] = "confirmado"
    return data


@pytest.fixture
def filled_kb_path(kb_raw: dict[str, Any], tmp_path: Path) -> Path:
    p = tmp_path / "kb_llena.json"
    p.write_text(json.dumps(filled_kb_data(kb_raw), ensure_ascii=False), encoding="utf-8")
    return p


@pytest.fixture
def filled_kb(filled_kb_path: Path) -> KnowledgeBase:
    return KnowledgeBase.load(filled_kb_path)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = dict(
        app_env="test", anthropic_api_key="", whatsapp_token="", whatsapp_verify_token="", whatsapp_app_secret="",
        phone_number_id="", heygen_api_key="", heygen_avatar_id="", heygen_voice_id="", notify_webhook_url="",
        sales_whatsapp_to="", kb_path=KB_PATH, db_path=tmp_path / "leads.db",
        notifications_dir=tmp_path / "notificaciones", scripts_output_dir=tmp_path / "guiones",
        inbound_workers=0,  # en pruebas los mensajes del webhook se procesan en línea, sin hilos
    )
    base.update(overrides)
    return Settings(**base)


class Recorder:
    """Transporte HTTP simulado que guarda cada petición y responde con `handler` (por defecto 200 de Graph API)."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response] | None = None):
        self.requests: list[httpx.Request] = []
        self.handler = handler or (lambda req: httpx.Response(
            200, json={"messaging_product": "whatsapp", "messages": [{"id": "wamid.salida"}]}))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def json_bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content or b"{}") for r in self.requests]

    def sent_texts(self) -> list[str]:
        return [b["text"]["body"] for b in self.json_bodies() if b.get("type") == "text"]


@pytest.fixture
def make_container(tmp_path: Path) -> Callable[..., Container]:
    def _make(llm: Any = None, kb_path: Path | None = None, whatsapp: Recorder | None = None,
              notify: Recorder | None = None, **overrides: Any) -> Container:
        settings = make_settings(tmp_path, kb_path=kb_path or KB_PATH, **overrides)
        return build_container(settings, llm=llm,
                               whatsapp_http=(whatsapp or Recorder()).client(),
                               notify_http=(notify or Recorder()).client())
    return _make


def agent_turn(reply: str, intent: str = "otro", wants_quote: bool = False, wants_human: bool = False,
               facts: list[str] | None = None, **extracted: Any) -> AgentTurn:
    lead = {k: extracted.get(k) for k in ("equipment_type", "brand_model", "quantity", "symptoms", "location")}
    return AgentTurn(reply=reply, intent=intent, wants_quote=wants_quote, wants_human=wants_human,
                     extracted=LeadData(**lead), kb_facts_used=facts or [])


def fixed_llm(turn: AgentTurn | Exception) -> FakeLLM:
    return FakeLLM(lambda system, user, schema: turn)
