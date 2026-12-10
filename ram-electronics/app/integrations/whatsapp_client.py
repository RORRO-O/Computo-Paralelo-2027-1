"""Cliente mínimo de la WhatsApp Business Cloud API (Graph API de Meta): enviar texto, marcar como leído y
verificar la firma de los webhooks.

Sin WHATSAPP_TOKEN o PHONE_NUMBER_ID funciona en modo simulado: registra el mensaje en el log y no hace la llamada.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from typing import Any

import httpx

from app.config import Settings

log = logging.getLogger(__name__)
MAX_TEXT_CHARS = 4096  # límite del cuerpo de un mensaje de texto en la Cloud API
# Business-scoped user ID (desde 2026): país ISO alfa-2, punto y hasta 128 alfanuméricos, p. ej. MX.1349120865530.
# Llega en contacts[].user_id y messages[].from_user_id; si el usuario usa nombre de usuario puede faltar el teléfono.
BSUID_RE = re.compile(r"^[A-Z]{2}\.[A-Za-z0-9]{1,128}$")


def is_bsuid(contact: str) -> bool:
    return bool(BSUID_RE.match(str(contact or "")))


def mask(contact: str) -> str:
    """Enmascara un número para el log: 5215512345678 -> *********5678."""
    s = str(contact or "")
    return "*" * max(0, len(s) - 4) + s[-4:]


def verify_signature(app_secret: str, raw_body: bytes, header_value: str | None) -> bool:
    """Valida X-Hub-Signature-256 = 'sha256=' + HMAC-SHA256(cuerpo crudo, App Secret) en hexadecimal."""
    if not app_secret or not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value.split("=", 1)[1].strip())


def split_message(body: str, limit: int = MAX_TEXT_CHARS) -> list[str]:
    """Parte un texto largo en trozos <= limit, de preferencia en saltos de línea."""
    body = body.strip()
    parts: list[str] = []
    while len(body) > limit:
        cut = body.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(body[:cut].rstrip())
        body = body[cut:].lstrip()
    if body:
        parts.append(body)
    return parts


class WhatsAppClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.settings = settings
        self.http = http or httpx.Client(timeout=15)

    @property
    def enabled(self) -> bool:
        return self.settings.whatsapp_enabled

    @property
    def messages_url(self) -> str:
        s = self.settings
        return f"{s.whatsapp_graph_base.rstrip('/')}/{s.whatsapp_api_version}/{s.phone_number_id}/messages"

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(self.messages_url, json=payload,
                           headers={"Authorization": f"Bearer {self.settings.whatsapp_token}"})
        if r.status_code >= 400:
            # El cuerpo de error de Graph trae error.message y error.code; nunca incluye el token.
            log.error("WhatsApp API %s: %s", r.status_code, r.text[:500])
            r.raise_for_status()
        return r.json()

    def send_text(self, to: str, body: str) -> dict[str, Any]:
        """Envía texto libre (solo válido dentro de la ventana de 24 h desde el último mensaje del usuario).
        `to` es el wa_id recibido (se responde al mismo, también con números 521... de México) o un BSUID."""
        if is_bsuid(to):
            address: dict[str, str] = {"recipient": to}
        else:
            address = {"to": re.sub(r"\D", "", to)}
        results = []
        for chunk in split_message(body):
            payload = {"messaging_product": "whatsapp", "recipient_type": "individual", **address, "type": "text",
                       "text": {"preview_url": False, "body": chunk}}
            if not self.enabled:
                log.info("[WhatsApp simulado] a %s: %s", mask(to), chunk.replace("\n", " | ")[:300])
                results.append({"simulated": True, "payload": payload})
                continue
            results.append(self._post(payload))
        return {"results": results}

    def mark_as_read(self, message_id: str, typing: bool = True) -> None:
        """Marca el mensaje como leído y, si typing, muestra "escribiendo…" (dura hasta responder o 25 s)."""
        if not self.enabled:
            return
        payload: dict[str, Any] = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
        if typing:
            payload["typing_indicator"] = {"type": "text"}
        try:
            self._post(payload)
        except httpx.HTTPError as exc:  # no es crítico
            log.warning("No se pudo marcar como leído %s: %s", message_id, exc)
