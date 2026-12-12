"""Cliente mínimo de la WhatsApp Business Cloud API (Graph API de Meta): enviar texto, marcar como leído y
verificar la firma de los webhooks.

Sin WHATSAPP_TOKEN o PHONE_NUMBER_ID funciona en modo simulado: no hace la llamada y registra en el log el
destinatario enmascarado y el tamaño del mensaje (el contenido, solo con LOG_LEVEL=DEBUG).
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
    """Valida X-Hub-Signature-256 = 'sha256=' + HMAC-SHA256(cuerpo crudo, App Secret) en hexadecimal.

    Compara bytes en tiempo constante: un encabezado ausente, mal formado o con caracteres no ASCII es simplemente
    una firma inválida (False), nunca una excepción (que se convertiría en un 500)."""
    if not app_secret or not header_value:
        return False
    try:
        received = header_value.strip().encode("ascii")
    except (UnicodeEncodeError, AttributeError):
        return False
    if not received.startswith(b"sha256="):
        return False
    expected = b"sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest().encode("ascii")
    return hmac.compare_digest(expected, received)


def tokens_equal(received: str | None, expected: str | None) -> bool:
    """Compara dos secretos de texto (p. ej. hub.verify_token) en tiempo constante, aceptando cualquier carácter:
    hmac.compare_digest con str no ASCII lanza TypeError."""
    if not received or not expected:
        return False
    return hmac.compare_digest(str(received).encode("utf-8", "surrogateescape"),
                               str(expected).encode("utf-8", "surrogateescape"))


class WhatsAppAPIError(httpx.HTTPError):
    """Respuesta de Graph API que no es un éxito utilizable (no 2xx, o 2xx sin JSON válido)."""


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
        if not r.is_success:
            # Cualquier cosa que no sea 2xx es error, también un 3xx (proxy o WHATSAPP_GRAPH_BASE con http://).
            # El cuerpo de error de Graph trae error.message y error.code; nunca incluye el token.
            log.error("WhatsApp API %s: %s", r.status_code, r.text[:500])
            raise WhatsAppAPIError(f"Graph API respondió {r.status_code}")
        try:
            data = r.json()
        except ValueError as exc:
            log.error("WhatsApp API %s con cuerpo que no es JSON: %r", r.status_code, r.text[:200])
            raise WhatsAppAPIError(f"Graph API respondió {r.status_code} sin JSON válido") from exc
        if not isinstance(data, dict):
            raise WhatsAppAPIError(f"Graph API respondió {r.status_code} con un JSON inesperado")
        return data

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
                # El contenido puede traer datos del prospecto: en INFO solo el destinatario enmascarado y el tamaño.
                log.info("[WhatsApp simulado] a %s: %d caracteres", mask(to), len(chunk))
                log.debug("[WhatsApp simulado] contenido: %s", chunk.replace("\n", " | ")[:300])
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
        except Exception as exc:  # noqa: BLE001 - no es crítico y nunca debe impedir responder al prospecto
            log.warning("No se pudo marcar como leído %s: %s", message_id, type(exc).__name__)
