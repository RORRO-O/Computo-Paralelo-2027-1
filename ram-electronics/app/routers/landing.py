"""Landing B2B: página estática, datos públicos de la KB y formulario de contacto que guarda leads en SQLite."""
from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict, deque
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db import folio, utcnow
from app.leads import build_summary, detect_campaign, lead_model_confirmed

log = logging.getLogger(__name__)
router = APIRouter(tags=["landing"])

PHONE_RE = re.compile(r"^[0-9+()\s.-]{8,25}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")


class LandingLeadIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    contact_name: str = Field(min_length=2, max_length=120)
    company: Optional[str] = Field(default=None, max_length=160)
    phone: str = Field(min_length=8, max_length=25)
    email: Optional[str] = Field(default=None, max_length=254)
    equipment_type: Literal["OLT", "ONT", "STB"]
    brand_model: str = Field(min_length=2, max_length=200)
    quantity: int = Field(ge=1, le=1_000_000)
    symptoms: str = Field(min_length=3, max_length=1000)
    location: str = Field(min_length=3, max_length=200)
    campaign_code: Optional[str] = Field(default=None, max_length=20)
    privacy_consent: bool
    marketing_opt_in: bool = False  # finalidad secundaria: casilla opcional, nunca marcada por defecto
    website: Optional[str] = Field(default=None, max_length=200)  # trampa para bots: un humano no lo ve

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        if not PHONE_RE.match(v) or len(re.sub(r"\D", "", v)) < 10:
            raise ValueError("escribe un teléfono o WhatsApp de al menos 10 dígitos")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: Optional[str]) -> Optional[str]:
        if v in (None, ""):
            return None
        if not EMAIL_RE.match(v):
            raise ValueError("correo inválido")
        return v

    @field_validator("privacy_consent")
    @classmethod
    def _consent(cls, v: bool) -> bool:
        if not v:
            raise ValueError("es necesario aceptar el aviso de privacidad")
        return v


_form_hits: dict[str, deque[float]] = defaultdict(deque)


def _rate_limited(ip: str, limit: int, window_s: int) -> bool:
    now = time.monotonic()
    if len(_form_hits) > 5000:  # evita que el diccionario crezca sin límite con IPs que ya no vuelven
        for key in [k for k, q in _form_hits.items() if not q or now - q[-1] > window_s]:
            del _form_hits[key]
    q = _form_hits[ip]
    while q and now - q[0] > window_s:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False


@router.get("/", include_in_schema=False)
def index(request: Request) -> FileResponse:
    return FileResponse(request.app.state.container.settings.static_dir / "index.html", media_type="text/html")


@router.get("/api/public-info")
def public_info(request: Request) -> dict[str, Any]:
    kb = request.app.state.container.kb
    info = kb.public_info()
    info["whatsapp_prefill"] = "Hola, vi su página y quiero cotizar la reparación de mis equipos."
    info["campaign_codes"] = sorted(kb.campaigns())
    return info


@router.post("/api/leads")
def create_landing_lead(payload: LandingLeadIn, request: Request) -> dict[str, Any]:
    c = request.app.state.container
    ip = request.client.host if request.client else "desconocida"
    if _rate_limited(ip, c.settings.form_rate_limit, c.settings.form_rate_window_s):
        raise HTTPException(status_code=429, detail="Demasiados envíos seguidos; intenta más tarde.")
    if payload.website:  # trampa para bots: respondemos éxito sin guardar
        log.info("Formulario descartado por honeypot (ip=%s)", ip)
        return {"ok": True, "folio": None, "message": "Gracias, recibimos tu solicitud."}

    code, known = detect_campaign(payload.campaign_code or "", c.kb)
    confirmed, _ = lead_model_confirmed(payload.brand_model, c.kb)
    lead = {
        "channel": "landing", "contact_id": re.sub(r"\D", "", payload.phone), "contact_name": payload.contact_name,
        "company": payload.company, "phone": payload.phone, "email": payload.email,
        "equipment_type": payload.equipment_type, "brand_model": payload.brand_model, "model_confirmed": confirmed,
        "quantity": payload.quantity, "symptoms": payload.symptoms, "location": payload.location,
        "campaign_code": code, "campaign_known": known,
        # Evidencia del consentimiento (LFPDPPP 2025): cuándo, con qué aviso y qué casillas marcó.
        "consent_json": json.dumps({
            "aviso_privacidad_aceptado": True, "aceptado_en": utcnow(), "origen": "formulario web",
            "aviso_url": c.kb.known("privacy.notice_url"), "kb_version": c.kb.get("_meta.kb_version"),
            "contacto_whatsapp_telefono_correo": True, "informacion_comercial": payload.marketing_opt_in,
        }, ensure_ascii=False),
    }
    lead_id = c.db.insert_lead(lead)
    folio_txt = folio(lead_id)
    summary = build_summary(lead, c.kb, folio_txt)
    c.db.update_lead_summary(lead_id, summary)
    try:
        c.notifier.lead_created({**lead, "id": lead_id}, folio_txt, summary)
    except Exception:  # noqa: BLE001
        log.exception("Falló la notificación del lead %s", folio_txt)
    return {"ok": True, "folio": folio_txt,
            "message": f"Gracias, registramos tu solicitud con folio {folio_txt}. Un asesor te contactará para "
                       "continuar con la cotización."}
