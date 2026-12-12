"""Landing B2B: página estática, datos públicos de la KB y formulario de contacto que guarda leads en SQLite."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.db import folio, utcnow
from app.leads import build_summary, detect_campaign, lead_model_confirmed

log = logging.getLogger(__name__)
router = APIRouter(tags=["landing"])

# Teléfono tal como lo escribe una persona: dígitos, separadores comunes (espacio, guion, punto), a lo más un par de
# paréntesis y un '+' al inicio o justo después de un '(' inicial ("(+52) 55 1234 5678"). Sin saltos de línea ni
# tabuladores. La validez se decide por la cantidad de dígitos, no por cuántos separadores hay.
PHONE_RE = re.compile(r"^\(?\+?[0-9(][0-9 ().-]*[0-9]$")
_PHONE_SEP_RUN_RE = re.compile(r"[ ().-]{4,}")  # corridas de separadores: a lo más 3 seguidos ("(55) - 1234")
_PHONE_PARENS_RE = re.compile(r"\(\s*\+?[0-9][0-9 .-]*\)")
# Correo: parte local con caracteres comunes (sin < > " ni espacios), dominio con etiquetas alfanuméricas y TLD.
EMAIL_RE = re.compile(
    r"^(?!\.)(?!.*\.\.)[A-Za-z0-9._%+-]{1,64}(?<!\.)@"
    r"(?=.{4,190}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}$")


def _phone_text(raw: str) -> str:
    """Quita los caracteres de formato invisibles (Cf: un número copiado del contacto de WhatsApp llega envuelto en
    U+202A/U+202C, otros traen U+200E) y convierte los espacios especiales (no separables) en espacios."""
    return "".join(" " if unicodedata.category(ch) == "Zs" else ch for ch in (raw or "")
                   if unicodedata.category(ch) != "Cf").strip()


def normalize_phone(raw: str) -> str | None:
    """Número en formato E.164 sin '+', listo para wa.me (p. ej. 525512345678); None si no es un teléfono válido.

    - 10 dígitos: número nacional de México (lada de 2 o 3 dígitos que no empieza con 0 ni 1) → 52 + número.
    - 52 + 10 dígitos o 521 + 10 dígitos (formato anterior de celulares) → 52 + número.
    - 01, 044 o 045 + 10 dígitos (prefijos nacionales anteriores) → 52 + número.
    - '+' o 00 seguido de 8 a 15 dígitos con código de país (E.164) → se conserva (sin el 00).
    - Sin '+' ni 00, cualquier otra cantidad de dígitos se rechaza: un número de otro país se escribe con '+' y su
      código. Así '1 55 1234 5678' (celular de México con el 1 anterior, sin el 52) no se guarda como un número de
      EE. UU. (+1 551…) ni '55 1234 56789' (un dígito de más) como uno de Brasil: el formulario pide corregirlo.
    Formatos aceptados: '55 1234 5678', '(55) 1234-5678', '+52 (55) 12 34 56 78', '(+52) 1 55 1234 5678',
    '044 (55) 12 34 56 78', '+501 555 0100'."""
    text = _phone_text(raw)
    if not PHONE_RE.fullmatch(text) or _PHONE_SEP_RUN_RE.search(text):
        return None
    if text.count("(") != text.count(")") or text.count("(") > 1:
        return None
    if "(" in text and not _PHONE_PARENS_RE.search(text):  # ')' antes de '(' o paréntesis sin dígitos
        return None
    digits = re.sub(r"\D", "", text)
    international = "+" in text or digits.startswith("00")
    if digits.startswith("00"):
        digits = digits[2:]
    if not digits or len(set(digits)) == 1:  # 0000000000, 1111111111...
        return None
    if not international:
        for prefix in ("044", "045", "01"):
            if digits.startswith(prefix) and len(digits) == len(prefix) + 10:
                digits = digits[len(prefix):]
                break
        if len(digits) == 10:
            return "52" + digits if digits[0] not in "01" else None
    if len(digits) == 13 and digits.startswith("521"):
        digits = "52" + digits[3:]
    if digits.startswith("52"):
        return digits if len(digits) == 12 and digits[2] not in "01" else None
    if international and 8 <= len(digits) <= 15 and digits[0] != "0":
        return digits
    return None


def phone_error(raw: str) -> str:
    """Mensaje para un teléfono que normalize_phone rechazó. Once dígitos que empiezan con 1, sin '+', son ambiguos:
    el celular de México con el 1 anterior ('1 55 1234 5678') y un número de EE. UU. o Canadá sin el '+' se escriben
    igual, así que se pide la forma que no deja dudas."""
    text = _phone_text(raw)
    digits = re.sub(r"\D", "", text)
    if "+" not in text and not digits.startswith("00") and len(digits) == 11 and digits.startswith("1"):
        return ("si es un celular de México, escribe solo los 10 dígitos (sin el 1 inicial); si es de EE. UU. o "
                "Canadá, empieza con +1")
    return "escribe un teléfono o WhatsApp de 10 dígitos (o con + y código de país)"


def _visible(text: str) -> int:
    """Caracteres que se ven: letras, números, signos y símbolos (no espacios, marcas combinantes ni controles)."""
    return sum(1 for ch in text if unicodedata.category(ch)[0] in "LNPS")


# Controles de dirección: pueden voltear el orden visible del texto en el resumen, el CSV o el aviso a ventas.
_BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
_ZWJ = "\u200d"


def _emoji_like(ch: str) -> bool:
    """Emoji o pieza de emoji: símbolo (So), selector de variación (U+FE00..U+FE0F) o tono de piel."""
    code = ord(ch)
    return unicodedata.category(ch) == "So" or 0xFE00 <= code <= 0xFE0F or 0x1F3FB <= code <= 0x1F3FF


def _clean_text(value: str, min_visible: int) -> str:
    """Deja el texto en una línea limpia: los datos del formulario viajan a una sola línea del resumen, del CSV y de
    los avisos a ventas, donde un salto de línea o un control podría fabricar líneas falsas o voltear el texto.

    - Rechaza los controles de dirección (U+202A..U+202E, U+2066..U+2069) y los de control (Cc) distintos de salto
      de línea, retorno y tabulador; el mensaje dice cuál es, porque no se ve.
    - Quita en silencio los demás caracteres de formato invisibles (Cf), que llegan al pegar texto: guion suave
      U+00AD, U+200B, U+200C, BOM U+FEFF, U+2060, marcas LRM/RLM... Conserva el ZWJ (U+200D) entre dos emojis,
      que forma emojis compuestos (👨‍🔧, 🏳️‍🌈); los selectores de variación no son Cf y se conservan.
    - Colapsa saltos de línea y espacios."""
    bad = next((ch for ch in value
                if ch in _BIDI_CONTROLS or (unicodedata.category(ch) == "Cc" and ch not in "\n\r\t")), None)
    if bad is not None:
        raise ValueError(f"contiene un carácter de control invisible (U+{ord(bad):04X}); bórralo o vuelve a "
                         "escribir el texto")
    kept = [ch for i, ch in enumerate(value)
            if unicodedata.category(ch) != "Cf"
            or (ch == _ZWJ and 0 < i < len(value) - 1 and _emoji_like(value[i - 1]) and _emoji_like(value[i + 1]))]
    value = " ".join("".join(kept).split())
    if _visible(value) < min_visible:
        raise ValueError(f"escribe al menos {min_visible} caracteres visibles")
    return value


class LandingLeadIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    contact_name: str = Field(min_length=2, max_length=120)
    company: Optional[str] = Field(default=None, max_length=160)
    phone: str = Field(min_length=8, max_length=25)
    email: Optional[str] = Field(default=None, max_length=254)
    equipment_type: Literal["OLT", "ONT", "STB"]
    brand_model: str = Field(min_length=2, max_length=200)
    quantity: StrictInt = Field(ge=1, le=1_000_000)  # estricto: rechaza true, "150" y 1.5
    symptoms: str = Field(min_length=3, max_length=1000)
    location: str = Field(min_length=3, max_length=200)
    campaign_code: Optional[str] = Field(default=None, max_length=20)
    privacy_consent: bool
    marketing_opt_in: bool = False  # finalidad secundaria: casilla opcional, nunca marcada por defecto
    website: Optional[str] = Field(default=None, max_length=200)  # trampa para bots: un humano no lo ve

    @field_validator("contact_name", "brand_model")
    @classmethod
    def _text2(cls, v: str) -> str:
        return _clean_text(v, 2)

    @field_validator("symptoms", "location")
    @classmethod
    def _text3(cls, v: str) -> str:
        return _clean_text(v, 3)

    @field_validator("company")
    @classmethod
    def _company(cls, v: Optional[str]) -> Optional[str]:
        if v in (None, ""):
            return None
        return _clean_text(v, 2)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        if normalize_phone(v) is None:
            raise ValueError(phone_error(v))
        return _phone_text(v)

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


# Límite de envíos por IP. El endpoint es síncrono (corre en varios hilos), así que el diccionario se protege con un
# candado. Las IPs están ordenadas por última actividad: las inactivas se quitan por la cabeza (costo amortizado
# O(1), nunca un recorrido completo por petición) y, por encima de _MAX_TRACKED_IPS, se olvida la más antigua (LRU).
_form_hits: OrderedDict[str, deque[float]] = OrderedDict()
_form_lock = threading.Lock()
_MAX_TRACKED_IPS = 20_000


def _rate_limited(ip: str, limit: int, window_s: int) -> bool:
    with _form_lock:
        now = time.monotonic()
        while _form_hits:
            head, head_q = next(iter(_form_hits.items()))
            if head_q and now - head_q[-1] <= window_s:
                break
            del _form_hits[head]
        q = _form_hits.get(ip)
        if q is None:
            q = _form_hits[ip] = deque(maxlen=max(1, limit))
            while len(_form_hits) > _MAX_TRACKED_IPS:
                _form_hits.popitem(last=False)
        else:
            _form_hits.move_to_end(ip)
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


@router.get("/", include_in_schema=False)
async def index(request: Request) -> FileResponse:
    return FileResponse(request.app.state.container.settings.static_dir / "index.html", media_type="text/html")


_bad_whatsapp_logged: set[str] = set()


def _public_whatsapp(raw: str) -> str | None:
    number = normalize_phone(raw)
    if number is None and raw not in _bad_whatsapp_logged:
        _bad_whatsapp_logged.add(raw)
        log.warning("contact.whatsapp_number de la KB no es un teléfono válido; la landing no muestra el enlace "
                    "de WhatsApp (escríbelo con código de país, p. ej. +52 y 10 dígitos)")
    return number


@router.get("/api/public-info")
async def public_info(request: Request) -> dict[str, Any]:
    kb = request.app.state.container.kb
    info = kb.public_info()
    contact = info.get("contact") or {}
    if contact.get("whatsapp_number"):
        # wa.me necesita el número con código de país: '55 1234 5678' en la KB se publica como 525512345678 (sin
        # normalizar, wa.me/5512345678 abriría un número de Brasil). Un valor inválido no se publica.
        contact["whatsapp_number"] = _public_whatsapp(str(contact["whatsapp_number"]))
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
        log.info("Formulario descartado por honeypot")
        return {"ok": True, "folio": None, "message": "Gracias, recibimos tu solicitud."}

    code, known = detect_campaign(payload.campaign_code or "", c.kb)
    confirmed, _ = lead_model_confirmed(payload.brand_model, c.kb)
    phone = normalize_phone(payload.phone)  # E.164 sin '+': el validador ya garantizó que es válido
    lead = {
        "channel": "landing", "contact_id": phone, "contact_name": payload.contact_name,
        "company": payload.company, "phone": phone, "email": payload.email,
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
    except Exception:  # noqa: BLE001 - Notifier no lanza, pero el lead ya está guardado pase lo que pase
        log.exception("Falló la notificación del lead %s", folio_txt)
    return {"ok": True, "folio": folio_txt,
            "message": f"Gracias, registramos tu solicitud con folio {folio_txt}. Un asesor te contactará para "
                       "continuar con la cotización."}
