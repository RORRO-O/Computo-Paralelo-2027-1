"""Aplicación FastAPI: webhook de WhatsApp, landing B2B y salud del servicio.

Arranque (desde la carpeta del proyecto):
    uvicorn app.main:create_app --factory --reload --port 8000
    # o: python -m app.main
"""
from __future__ import annotations

import ipaddress
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.agents.whatsapp_qualifier import InboundDispatcher, QualifierAgent, process_inbound, record_dropped
from app.agents.whatsapp_qualifier import router as whatsapp_router
from app.config import Settings, load_settings, log_level_number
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
    dispatcher: InboundDispatcher | None = None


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
    container = Container(settings, kb, db, llm_client, whatsapp, notifier, agent)
    container.dispatcher = InboundDispatcher(
        lambda ev, limited: process_inbound(container, ev, limited=limited),
        workers=settings.inbound_workers, max_pending_per_contact=settings.effective_max_pending,
        on_drop=lambda ev, reason: record_dropped(container, ev, reason))
    return container


def is_loopback(host: str | None) -> bool:
    """¿La petición viene del propio servidor (127.0.0.0/8, ::1 o ::ffff:127.0.0.1)? Detrás de Nginx, uvicorn
    reemplaza la IP del cliente por la de X-Forwarded-For (proxy_headers), así que un visitante nunca es loopback."""
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def create_app(container: Container | None = None) -> FastAPI:
    container = container or build_container()
    # load_settings ya valida LOG_LEVEL; esto cubre un Settings armado a mano: un nivel desconocido no impide arrancar.
    level = log_level_number(container.settings.log_level)
    logging.basicConfig(level=level if level is not None else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if level is None:
        logging.getLogger(__name__).warning("LOG_LEVEL=%r no es un nivel válido; se usa INFO",
                                            container.settings.log_level)
    # Falla cerrado: cualquier APP_ENV que no sea de desarrollo (también uno vacío o mal escrito) cuenta como
    # producción, la misma regla que exige la firma del webhook.
    prod = not container.settings.is_dev_env

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        if container.dispatcher is not None:  # termina los mensajes en curso antes de cerrar
            container.dispatcher.shutdown(wait=True)

    # Fuera de desarrollo no se publican /docs ni /openapi.json: describen el webhook y el formulario a cualquiera.
    app = FastAPI(title="RAM Electronics · prospección y atención automatizada", version="0.1.0",
                  docs_url=None if prod else "/docs", redoc_url=None, openapi_url=None if prod else "/openapi.json",
                  lifespan=lifespan)
    app.state.container = container

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.get("/health", tags=["salud"])
    async def health(request: Request) -> dict[str, Any]:
        # La configuración (si la firma del webhook se verifica, canales de aviso, advertencias) solo se muestra desde
        # el propio servidor (curl a 127.0.0.1), en cualquier entorno. Hacia fuera, fuera de desarrollo, basta con
        # saber que responde; en desarrollo se agrega el estado de la KB.
        local = is_loopback(request.client.host if request.client else None)
        if prod and not local:
            return {"status": "ok"}
        kb = container.kb
        body: dict[str, Any] = {"status": "ok"}
        if local:
            body["config"] = container.settings.describe()
        body["kb"] = {"version": kb.get("_meta.kb_version"), "marcadores_pendientes": len(kb.placeholders()),
                      "modelos_confirmados": len(kb.confirmed_models())}
        return body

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
