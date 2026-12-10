"""Avisos al equipo comercial cuando se registra un lead o un prospecto pide hablar con una persona.

Siempre: archivo Markdown en data/notificaciones/ y registro en el log.
Opcional: POST JSON a NOTIFY_WEBHOOK_URL (Slack, Make, n8n, Zapier...) y mensaje de WhatsApp a SALES_WHATSAPP_TO.
Un fallo al notificar nunca interrumpe la conversación con el prospecto.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.config import Settings

log = logging.getLogger(__name__)


class TextSender(Protocol):
    def send_text(self, to: str, body: str) -> dict[str, Any]: ...


class Notifier:
    def __init__(self, settings: Settings, whatsapp: TextSender | None = None, http: httpx.Client | None = None):
        self.settings = settings
        self.whatsapp = whatsapp
        self.http = http

    def _write_file(self, name: str, text: str) -> Path:
        d = self.settings.notifications_dir
        d.mkdir(parents=True, exist_ok=True)
        path = d / name
        path.write_text(text + "\n", encoding="utf-8")
        return path

    def _fanout(self, event: str, text: str, payload: dict[str, Any]) -> list[str]:
        sent = ["log"]
        log.info("NOTIFICACIÓN %s\n%s", event, text)
        if self.settings.notify_webhook_url:
            try:
                client = self.http or httpx.Client(timeout=10)
                r = client.post(self.settings.notify_webhook_url, json={"text": text, "event": event, **payload})
                r.raise_for_status()
                sent.append("webhook")
            except httpx.HTTPError as exc:
                log.error("No se pudo enviar la notificación al webhook: %s", exc)
        if self.settings.sales_whatsapp_to and self.whatsapp is not None:
            try:
                # Ojo: fuera de la ventana de 24 h, WhatsApp exige plantilla; ver README.
                self.whatsapp.send_text(self.settings.sales_whatsapp_to, text[:4000])
                sent.append("whatsapp_ventas")
            except Exception as exc:  # noqa: BLE001 - notificar nunca debe tumbar el flujo
                log.error("No se pudo avisar por WhatsApp al equipo de ventas: %s", exc)
        return sent

    def lead_created(self, lead: dict[str, Any], folio_txt: str, summary: str) -> dict[str, Any]:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        md = f"# {folio_txt}\n\n_Registrado: {stamp}_\n\n```\n{summary}\n```"
        path = self._write_file(f"lead_{folio_txt}.md", md)
        payload = {"folio": folio_txt, "lead": {k: v for k, v in lead.items() if k != "summary"}}
        return {"file": str(path), "channels": self._fanout("lead_created", summary, payload)}

    def handoff_requested(self, contact_id: str, profile_name: str | None, last_message: str) -> dict[str, Any]:
        safe_id = re.sub(r"[^0-9A-Za-z_-]", "", contact_id)[-20:] or "contacto"
        stamp = datetime.now(timezone.utc)
        text = (f"PROSPECTO PIDE ASESOR · {profile_name or 'sin nombre'} · {contact_id}\n"
                f"Último mensaje: {last_message[:500]}")
        path = self._write_file(f"asesor_{safe_id}_{stamp.strftime('%Y%m%d%H%M%S')}.md", f"# Solicitud de asesor\n\n```\n{text}\n```")
        return {"file": str(path), "channels": self._fanout("handoff", text, {"contact_id": contact_id})}
