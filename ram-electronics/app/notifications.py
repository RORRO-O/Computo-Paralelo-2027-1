"""Avisos al equipo comercial cuando se registra un lead, un prospecto pide hablar con una persona, cancela su
solicitud, se da de baja o pide que lo contacten de otra forma (preferencia de contacto), o cuando un mensaje con datos
de una cotización, una preferencia de contacto o una posible cancelación llega durante la pausa del límite de mensajes.

Siempre: archivo Markdown en data/notificaciones/ (nunca se sobrescribe uno existente) y una línea en el log con el
evento, el folio y el contacto enmascarado; el detalle con datos personales queda en el archivo y en la base, no en
el log (tampoco cuando algo falla: se registra el tipo de error, no el nombre del archivo ni el mensaje).
Opcional: POST JSON a NOTIFY_WEBHOOK_URL (Slack, Make, n8n, Zapier...) y mensaje de WhatsApp a SALES_WHATSAPP_TO.
Un fallo al notificar (disco lleno, webhook caído, URL mal escrita) nunca interrumpe la conversación con el prospecto:
ningún método de Notifier lanza excepciones.

Los textos del prospecto (nombre de perfil, último mensaje, síntomas...) son datos no confiables: se reducen a una
línea, se quitan caracteres de control y de formato invisibles, el bloque de código del archivo usa una cerca más
larga que cualquier secuencia de acentos graves del texto y, hacia el webhook, se escapan &, < y > (sintaxis de
menciones y enlaces de Slack) y se neutralizan @everyone, @here y @channel.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.integrations.whatsapp_client import mask

log = logging.getLogger(__name__)

_MENTION_RE = re.compile(r"@(everyone|here|channel)\b", re.I)
_SAFE_NAME_RE = re.compile(r"[^0-9A-Za-z_.-]")
_BACKTICKS_RE = re.compile(r"`+")


def one_line(value: Any, limit: int = 300) -> str:
    """Texto de una sola línea: sin saltos ni tabuladores, sin caracteres de control (Cc) ni de formato invisibles
    (Cf, p. ej. U+200B o marcas de dirección), con espacios colapsados y recortado a `limit` caracteres."""
    text = "" if value is None else str(value)
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch
                   for ch in text if unicodedata.category(ch) != "Cf")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def code_block(text: str) -> str:
    """Bloque de código Markdown cuya cerca es más larga que cualquier secuencia de ``` dentro del texto, para que el
    contenido no pueda cerrarlo y meter encabezados o enlaces en el archivo."""
    longest = max((len(m.group(0)) for m in _BACKTICKS_RE.finditer(text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def chat_safe(text: str) -> str:
    """Texto para webhooks de chat (Slack, Discord, Teams): escapa &, < y > (en Slack, <!channel> y
    <https://url|texto> son menciones y enlaces disfrazados) y neutraliza @everyone/@here/@channel."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _MENTION_RE.sub(lambda m: "@⁠" + m.group(1), text)


def reached_person(result: Any) -> bool:
    """¿El aviso llegó a un canal que lee una persona? La línea del log no cuenta: solo lleva el contacto enmascarado
    y siempre se escribe, aunque el archivo y los demás canales hayan fallado. Un resultado que no es un dict (un
    Notifier de pruebas) se da por entregado."""
    if not isinstance(result, dict):
        return True
    return bool(result.get("file")) or bool(set(result.get("channels") or []) - {"log"})


class TextSender(Protocol):
    def send_text(self, to: str, body: str) -> dict[str, Any]: ...


class Notifier:
    def __init__(self, settings: Settings, whatsapp: TextSender | None = None, http: httpx.Client | None = None):
        self.settings = settings
        self.whatsapp = whatsapp
        self.http = http

    # ------------------------------------------------------------------------------------------ canales
    def _write_file(self, name: str, text: str, event: str, ref: str) -> Path | None:
        """Crea el archivo sin sobrescribir: si ya existe (otra base con el mismo folio, dos avisos en el mismo
        segundo), agrega un sufijo _2, _3... Devuelve None si no se pudo escribir.

        El log lleva solo el evento, la referencia enmascarada y el tipo de error: el nombre del archivo y el
        mensaje de un OSError (que repite la ruta) pueden llevar el teléfono completo del prospecto."""
        stem, _, ext = _SAFE_NAME_RE.sub("", name).rpartition(".")
        stem = stem or "aviso"
        try:
            d = self.settings.notifications_dir
            d.mkdir(parents=True, exist_ok=True)
            for i in range(1, 1000):
                path = d / (f"{stem}.{ext}" if i == 1 else f"{stem}_{i}.{ext}")
                try:
                    with path.open("x", encoding="utf-8") as fh:
                        fh.write(text + "\n")
                    return path
                except FileExistsError:
                    continue
            log.error("No se pudo crear el aviso %s (%s): ya existen demasiadas versiones", event, ref)
        except OSError as exc:
            log.error("No se pudo escribir el aviso %s (%s) en NOTIFICATIONS_DIR: %s%s", event, ref,
                      type(exc).__name__, f" errno={exc.errno}" if exc.errno is not None else "")
        return None

    def _post_webhook(self, event: str, text: str, payload: dict[str, Any]) -> None:
        body = {"text": chat_safe(text), "event": event, **payload,
                # Slack: sin formato mrkdwn; Discord: sin menciones. Los demás receptores ignoran estas claves.
                "mrkdwn": False, "allowed_mentions": {"parse": []}}
        if self.http is not None:
            self.http.post(self.settings.notify_webhook_url, json=body).raise_for_status()
            return
        with httpx.Client(timeout=10) as client:
            client.post(self.settings.notify_webhook_url, json=body).raise_for_status()

    def _fanout(self, event: str, ref: str, text: str, payload: dict[str, Any]) -> list[str]:
        sent = ["log"]
        if self.settings.notify_webhook_url:
            try:
                self._post_webhook(event, text, payload)
                sent.append("webhook")
            except Exception as exc:  # noqa: BLE001 - URL inválida, red caída, 4xx/5xx: se registra y se sigue
                log.error("No se pudo enviar el aviso %s (%s) al webhook: %s", event, ref, type(exc).__name__)
        if self.settings.sales_whatsapp_to and self.whatsapp is not None:
            try:
                # Ojo: fuera de la ventana de 24 h, WhatsApp exige plantilla; ver README.
                self.whatsapp.send_text(self.settings.sales_whatsapp_to, text[:4000])
                sent.append("whatsapp_ventas")
            except Exception as exc:  # noqa: BLE001 - notificar nunca debe tumbar el flujo
                log.error("No se pudo avisar por WhatsApp al equipo de ventas (%s, %s): %s", event, ref,
                          type(exc).__name__)
        # Solo evento, referencia y canales: el texto lleva datos personales y ya está en el archivo y en la base.
        log.info("Aviso %s · %s · canales: %s", event, ref, ", ".join(sent))
        return sent

    def _safe(self, event: str, ref: str, build: Any) -> dict[str, Any]:
        try:
            return build()
        except Exception as exc:  # noqa: BLE001 - último recurso: un aviso nunca rompe la respuesta al prospecto
            # Sin str(exc) ni traza en ERROR: pueden llevar datos del prospecto. La traza queda solo en DEBUG.
            log.error("Falló el aviso %s (%s): %s", event, ref, type(exc).__name__)
            log.debug("Detalle de la falla del aviso %s (%s)", event, ref, exc_info=True)
            return {"file": None, "channels": []}

    # ------------------------------------------------------------------------------------------ eventos
    def lead_created(self, lead: dict[str, Any], folio_txt: str, summary: str) -> dict[str, Any]:
        ref = one_line(folio_txt, 40)

        def build() -> dict[str, Any]:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            md = f"# {ref}\n\n_Registrado: {stamp}_\n\n{code_block(summary)}"
            path = self._write_file(f"lead_{ref}.md", md, "lead_created", ref)
            payload = {"folio": ref, "lead": {k: v for k, v in lead.items() if k != "summary"}}
            return {"file": str(path) if path else None,
                    "channels": self._fanout("lead_created", ref, summary, payload)}

        return self._safe("lead_created", ref, build)

    def handoff_requested(self, contact_id: str, profile_name: str | None, last_message: str) -> dict[str, Any]:
        ref = mask(one_line(contact_id, 80))

        def build() -> dict[str, Any]:
            safe_id = re.sub(r"[^0-9A-Za-z_-]", "", str(contact_id))[-20:] or "contacto"
            stamp = datetime.now(timezone.utc)
            name = one_line(profile_name, 80) or "sin nombre"
            text = (f"PROSPECTO PIDE ASESOR · {name} · {one_line(contact_id, 80)}\n"
                    f"Último mensaje: {one_line(last_message, 500)}")
            path = self._write_file(f"asesor_{safe_id}_{stamp.strftime('%Y%m%d%H%M%S')}.md",
                                    f"# Solicitud de asesor\n\n{code_block(text)}", "handoff", ref)
            return {"file": str(path) if path else None,
                    "channels": self._fanout("handoff", ref, text, {"contact_id": one_line(contact_id, 80)})}

        return self._safe("handoff", ref, build)

    def unattended_message(self, contact_id: str, profile_name: str | None, message: str, *,
                           reason: str = "datos", folios: list[str] | None = None) -> dict[str, Any]:
        """Un mensaje llegó cuando el bot ya había pausado sus respuestas a ese contacto (límite de mensajes por
        contacto): el bot no lo procesa, así que una persona debe retomarlo. `reason` dice por qué se avisa: 'datos'
        (trae datos de una cotización) o, ronda 5, 'cancelacion' (parece pedir que se cancele su solicitud activa,
        `folios`: 'Ya no la vamos a necesitar'; fuera de la pausa el bot habría preguntado si la cancela)."""
        ref = mask(one_line(contact_id, 80))
        active = [one_line(f, 40) for f in (folios or []) if f]

        def build() -> dict[str, Any]:
            safe_id = re.sub(r"[^0-9A-Za-z_-]", "", str(contact_id))[-20:] or "contacto"
            stamp = datetime.now(timezone.utc)
            name = one_line(profile_name, 80) or "sin nombre"
            if reason == "cancelacion":
                which = f" ({', '.join(active)})" if active else ""
                text = (f"MENSAJE SIN ATENDER (límite de mensajes) · POSIBLE CANCELACIÓN · {name} · "
                        f"{one_line(contact_id, 80)}\n"
                        f"Mensaje: {one_line(message, 500)}\n"
                        "El bot pausó sus respuestas a este contacto por exceso de mensajes y no procesó este, que "
                        f"parece pedir que se cancele su solicitud activa{which}. La solicitud sigue activa: confirmen "
                        "con el prospecto antes de darle seguimiento o de cancelarla. Los demás mensajes de la pausa "
                        "están en el historial de la conversación.")
            else:
                text = (f"MENSAJE SIN ATENDER (límite de mensajes) · {name} · {one_line(contact_id, 80)}\n"
                        f"Mensaje: {one_line(message, 500)}\n"
                        "El bot pausó sus respuestas a este contacto por exceso de mensajes y no procesó este, que trae "
                        "datos de una cotización. Los demás mensajes de la pausa están en el historial de la "
                        "conversación.")
            path = self._write_file(f"sin_atender_{safe_id}_{stamp.strftime('%Y%m%d%H%M%S')}.md",
                                    f"# Mensaje sin atender\n\n{code_block(text)}", "unattended", ref)
            payload: dict[str, Any] = {"contact_id": one_line(contact_id, 80)}
            if reason != "datos":
                payload.update(reason=one_line(reason, 40), folios=active)
            return {"file": str(path) if path else None,
                    "channels": self._fanout("unattended", ref, text, payload)}

        return self._safe("unattended", ref, build)

    def contact_preference(self, contact_id: str, profile_name: str | None, message: str,
                           folios: list[str] | None = None, *, handoff: bool = False,
                           paused: bool = False, asks_human: bool = False) -> dict[str, Any]:
        """Ronda 5: el prospecto pide que lo contacten de otra forma, a otro número, en otro horario o más tarde ('No
        me llamen, solo mándenme la cotización por aquí', 'No me llamen, estoy manejando'). No es una baja: tiene su
        propio archivo (preferencia_*.md) y su propio evento ('contact_preference'), con las solicitudes activas
        (`folios`) y el mensaje tal cual. `handoff`: ya había pedido un asesor. `paused`: llegó durante la pausa por
        exceso de mensajes y el bot no le respondió. `asks_human`: el mismo mensaje pide además un asesor (lo dice el
        encabezado)."""
        ref = mask(one_line(contact_id, 80))
        active = [one_line(f, 40) for f in (folios or []) if f]

        def build() -> dict[str, Any]:
            safe_id = re.sub(r"[^0-9A-Za-z_-]", "", str(contact_id))[-20:] or "contacto"
            stamp = datetime.now(timezone.utc)
            name = one_line(profile_name, 80) or "sin nombre"
            title = ["PREFERENCIA DE CONTACTO", "TAMBIÉN PIDE ASESOR"] if asks_human else ["PREFERENCIA DE CONTACTO"]
            head = " · ".join([*title, *active, name, one_line(contact_id, 80)])
            lines = [head,
                     ("No es una baja. Además pide hablar con un asesor: atiéndanlo solo como lo pide en su mensaje."
                      if asks_human else
                      "No es una baja ni una petición de asesor: contáctenlo solo como lo pide en su mensaje."),
                     f"Mensaje: {one_line(message, 500)}"]
            if active:
                lines.append("Solicitudes activas: " + ", ".join(active) + ".")
            else:
                lines.append("No tiene solicitudes activas.")
            if handoff:
                lines.append("Ya había pedido un asesor: al atenderlo, respeten esta preferencia.")
            if paused:
                lines.append("Llegó durante la pausa por exceso de mensajes: el bot no le respondió.")
            text = "\n".join(lines)
            path = self._write_file(f"preferencia_{safe_id}_{stamp.strftime('%Y%m%d%H%M%S')}.md",
                                    f"# Preferencia de contacto\n\n{code_block(text)}", "contact_preference", ref)
            payload = {"contact_id": one_line(contact_id, 80), "folios": active, "handoff": handoff,
                       "paused": paused, "asks_human": asks_human}
            return {"file": str(path) if path else None,
                    "channels": self._fanout("contact_preference", ref, text, payload)}

        return self._safe("contact_preference", ref, build)

    def opt_out(self, contact_id: str, profile_name: str | None, folios: list[str] | None = None, *,
                earlier_folios: list[str] | None = None, handoff_pending: bool = False) -> dict[str, Any]:
        """El prospecto pidió que no lo contacten ('No me contacten'): ventas no debe llamarle ni escribirle. Lleva los
        folios que la baja canceló, los que ya estaban cancelados y si había pedido un asesor (esa petición queda sin
        efecto)."""
        ref = mask(one_line(contact_id, 80))
        now_folios = [one_line(f, 40) for f in (folios or []) if f]
        old_folios = [one_line(f, 40) for f in (earlier_folios or []) if f]

        def build() -> dict[str, Any]:
            safe_id = re.sub(r"[^0-9A-Za-z_-]", "", str(contact_id))[-20:] or "contacto"
            stamp = datetime.now(timezone.utc)
            name = one_line(profile_name, 80) or "sin nombre"
            lines = [f"BAJA: NO CONTACTAR · {name} · {one_line(contact_id, 80)}",
                     "El prospecto pidió que no lo contacten: no le llamen ni le escriban por ningún medio."]
            if now_folios:
                lines.append("Solicitudes canceladas por esta baja: " + ", ".join(now_folios) + ".")
            if old_folios:
                lines.append("Otras solicitudes de este contacto, ya canceladas antes: " + ", ".join(old_folios) + ".")
            if handoff_pending:
                lines.append("Había pedido un asesor: esa petición queda sin efecto.")
            lines.append("Si vuelve a escribir para cotizar o pedir un asesor, llegará un aviso nuevo.")
            text = "\n".join(lines)
            path = self._write_file(f"baja_{safe_id}_{stamp.strftime('%Y%m%d%H%M%S')}.md",
                                    f"# Baja: no contactar\n\n{code_block(text)}", "opt_out", ref)
            payload = {"contact_id": one_line(contact_id, 80), "folios": now_folios, "earlier_folios": old_folios,
                       "handoff_cancelled": handoff_pending}
            return {"file": str(path) if path else None,
                    "channels": self._fanout("opt_out", ref, text, payload)}

        return self._safe("opt_out", ref, build)

    def lead_cancelled(self, lead: dict[str, Any], folio_txt: str, opt_out: bool = False) -> dict[str, Any]:
        """El prospecto pidió cancelar una solicitud ya registrada: avisa para que ventas no lo contacte por ella. Con
        opt_out (baja: 'No me contacten'), el aviso dice además que no lo contacten por ningún medio."""
        ref = one_line(folio_txt, 40)

        def build() -> dict[str, Any]:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            contact = one_line(lead.get("contact_id") or lead.get("phone") or "sin dato", 80)
            who = f"{ref} · {one_line(lead.get('contact_name'), 80) or 'sin nombre'} · {contact}"
            if opt_out:
                text = (f"SOLICITUD CANCELADA POR BAJA · NO CONTACTAR · {who}\n"
                        "El prospecto pidió que no lo contacten: esta solicitud queda cancelada y no deben llamarle ni "
                        "escribirle por ella ni por ningún otro medio.")
            else:
                text = (f"SOLICITUD CANCELADA POR EL PROSPECTO · {who}\n"
                        "El prospecto pidió cancelar esta solicitud: no darle seguimiento como cotización activa.")
            path = self._write_file(f"cancelado_{ref}.md",
                                    f"# {ref} cancelado\n\n_Cancelado: {stamp}_\n\n{code_block(text)}",
                                    "lead_cancelled", ref)
            payload = {"folio": ref, "lead_id": lead.get("id"), "contact_id": contact, "opt_out": opt_out}
            return {"file": str(path) if path else None,
                    "channels": self._fanout("lead_cancelled", ref, text, payload)}

        return self._safe("lead_cancelled", ref, build)
