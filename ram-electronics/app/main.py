"""Aplicación FastAPI: webhook de WhatsApp, landing B2B y salud del servicio.

Arranque (desde la carpeta del proyecto):
    uvicorn app.main:create_app --factory --reload --port 8000
    # o: python -m app.main
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.agents.whatsapp_qualifier import QualifierAgent
from app.agents.whatsapp_qualifier import router as whatsapp_router
from app.config import Settings, load_settings
from app.db import Database
from app.integrations.whatsapp_client import WhatsAppClient
from app.knowledge import KnowledgeBase
from app.llm import LLMClient, build_llm
from app.notifications import Notifier
from app.routers.landing import router as landing_router

_DEFAULT = object()


@dataclass
class Container:
    settings: Settings
    kb: KnowledgeBase
    db: Database
    llm: LLMClient | None
    whatsapp: WhatsAppClient
    notifier: Notifier
    agent: QualifierAgent


def build_container(settings: Settings | None = None, llm: Any = _DEFAULT, whatsapp_http: httpx.Client | None = None,
                    notify_http: httpx.Client | None = None) -> Container:
    """Arma las dependencias. En pruebas se inyecta un LLM falso y transportes HTTP simulados."""
    settings = settings or load_settings()
    kb = KnowledgeBase.load(settings.kb_path)
    db = Database(settings.db_path)
    llm_client = build_llm(settings) if llm is _DEFAULT else llm
    whatsapp = WhatsAppClient(settings, http=whatsapp_http)
    notifier = Notifier(settings, whatsapp=whatsapp, http=notify_http)
    agent = QualifierAgent(kb, db, llm_client, notifier, settings)
    return Container(settings, kb, db, llm_client, whatsapp, notifier, agent)


def create_app(container: Container | None = None) -> FastAPI:
    container = container or build_container()
    logging.basicConfig(level=container.settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = FastAPI(title="RAM Electronics · prospección y atención automatizada", version="0.1.0",
                  docs_url=None if container.settings.is_production else "/docs", redoc_url=None)
    app.state.container = container

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.get("/health", tags=["salud"])
    def health() -> dict[str, Any]:
        kb = container.kb
        return {"status": "ok", "config": container.settings.describe(),
                "kb": {"version": kb.get("_meta.kb_version"), "marcadores_pendientes": len(kb.placeholders()),
                       "modelos_confirmados": len(kb.confirmed_models())}}

    app.include_router(whatsapp_router)
    app.include_router(landing_router)
    app.mount("/static", StaticFiles(directory=container.settings.static_dir), name="static")
    return app


if __name__ == "__main__":
    import os

    import uvicorn

    # Por defecto solo escucha en localhost: en un VPS, Nginx (con TLS) publica el servicio hacia fuera.
    uvicorn.run("app.main:create_app", factory=True, host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8000")), proxy_headers=True, forwarded_allow_ips="127.0.0.1")
