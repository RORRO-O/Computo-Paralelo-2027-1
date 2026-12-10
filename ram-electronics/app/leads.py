"""Captura de leads: extracción determinista de los 5 datos, validación de lo que extrae el modelo, atribución de
campaña y construcción del registro y del resumen para el equipo comercial."""
from __future__ import annotations

import re
from typing import Any

from app.guardrails import looks_like_injection
from app.knowledge import KnowledgeBase
from app.messages import FIELD_LABELS, LEAD_FIELDS
from app.textnorm import TOKEN_RE, find_campaign_codes, find_location, find_quantity, norm, parse_int

FIELD_ORDER = [k for k, _, _ in LEAD_FIELDS]
MAX_FIELD_CHARS = 200

SYMPTOM_HINTS = re.compile(
    r"\b(no\s+(?:enciende|prende|arranca|levanta|da\s+señal|funciona|sincroniza|reconoce|lee|carga|conecta)|"
    r"se\s+(?:reinicia|apaga|calienta|traba|congela)|reinicia|quemad[oa]s?|sin\s+(?:señal|imagen|internet|enlace|luz)|"
    r"(?:luz|led|foco)\s+(?:roja|de\s+los|los)\b|\blos\s+(?:encendid|prendid|en\s+rojo|roj|parpade)\w*|"
    r"falla|fallan|dañad[oa]s?|golpead[oa]s?|mojad[oa]s?|alarma|puertos?\s+\w+\s+(?:muert|dañ)|"
    r"muert[oa]s?|intermitente|lent[oa]s?|cortocircuito|corto|humo|olor)",
    re.I)
QUOTE_INTENT_RE = re.compile(
    r"\b(cotiz\w*|presupuesto|precio|cu[aá]nto\s+(?:cuesta|cobran|sale|vale|me\s+cobr\w+)|costo|tarifa|"
    r"(?:quiero|queremos|quisiera|necesito|necesitamos)\s+(?:reparar|reacondicionar|enviar|mandar|llevar|cotizar|"
    r"que\s+(?:revisen|reparen|chequen))|(?:enviar|mandar|llevar)(?:les)?\s+(?:mis|unos|unas|los|las|nuestros|nuestras|"
    r"\d+)|tengo\s+(?:un\s+lote|\d+|varios|varias|muchos|muchas)|tenemos\s+(?:un\s+lote|\d+|varios|varias))", re.I)
PRICE_RE = re.compile(r"\b(precio|cu[aá]nto\s+(?:cuesta|cobran|sale|vale|me\s+cobr\w+)|costo|tarifa|cobran)\b", re.I)
HUMAN_RE = re.compile(r"\b(asesor|asesora|humano|persona|ejecutiv[oa]|vendedor|agente|ll[aá]m(?:ame|enme|en))\b|"
                      r"hablar\s+con\s+(?:alguien|una\s+persona)", re.I)
CANCEL_RE = re.compile(r"^\s*(cancel\w*|ya\s+no|olv[ií]dalo|no\s+gracias|mejor\s+no|det[eé]n\w*)\b", re.I)
GREETING_RE = re.compile(r"^\s*(hola|buen[oa]s|buen\s+d[ií]a|qu[eé]\s+tal|saludos|hi)\b", re.I)
LOS_ALARM_RE = re.compile(r"\bLOS\b")  # alarma LOS (pérdida de señal) en mayúsculas; "los" en minúsculas es artículo
QUESTION_MARK_RE = re.compile(r"[?¿]")
MODEL_LIKE_RE = re.compile(r"(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{3,}")


def detect_equipment_type(text: str, kb: KnowledgeBase) -> str | None:
    """OLT/ONT/STB a partir de siglas o sinónimos de la KB. Si hay más de uno, devuelve None (ambiguo)."""
    t = f" {re.sub(r'[^a-z0-9 ]', ' ', norm(text))} "
    hits = []
    for code, et in kb.data.get("equipment_types", {}).items():
        terms = [code.lower(), *[norm(s) for s in et.get("synonyms", [])]]
        if any(f" {re.sub(r'[^a-z0-9 ]', ' ', term)} " in t or f" {re.sub(r'[^a-z0-9 ]', ' ', term)}s " in t
               for term in terms):
            hits.append(code)
    return hits[0] if len(hits) == 1 else None


def _adjacent_span(text: str, wanted: list[str]) -> str | None:
    """Une tokens de modelo consecutivos tal como aparecen ('ZXV10 B860H'), separados solo por espacios."""
    toks = list(TOKEN_RE.finditer(text))
    names = set(wanted)
    for i, m in enumerate(toks):
        if m.group(0) in names:
            j = i
            while (j + 1 < len(toks) and toks[j + 1].group(0) in names
                   and not text[toks[j].end():toks[j + 1].start()].strip()):
                j += 1
            return text[m.start():toks[j].end()]
    return None


def detect_brand_model(text: str, kb: KnowledgeBase) -> str | None:
    """'Huawei HG8245H' si el texto trae marca de la KB y/o un modelo reconocible. Un modelo de la KB tiene
    prioridad; si no hay, se toman los tokens de modelo no listados consecutivos ('ZXV10 B860H')."""
    brand = kb.find_brand(text)
    found = kb.analyze_models(text)
    known = found["confirmed"] + found["unconfirmed"]
    model = known[0] if known else _adjacent_span(text, found["unlisted"])
    if not model:
        return None
    if brand and not norm(model).startswith(norm(brand)):
        return f"{brand} {model}"
    return model


def looks_like_brand_model(text: str, kb: KnowledgeBase) -> bool:
    """Marca de la KB o un token alfanumérico con letras y dígitos (HG8245H, C320, MA5800-X7)."""
    return bool(kb.find_brand(text)) or any(MODEL_LIKE_RE.fullmatch(tok) for tok in TOKEN_RE.findall(text))


def _free_text_ok(text: str, awaiting: str, consumed: set[str], kb: KnowledgeBase) -> bool:
    """¿Se puede tomar el mensaje completo como respuesta al dato pedido? Solo si no es una pregunta, ni un intento
    de manipulación, ni una petición de precio, ni trae otros datos (en ese caso no es la respuesta a lo pedido)."""
    stripped = text.strip()
    if (len(stripped) < 3 or consumed or QUESTION_MARK_RE.search(stripped) or CANCEL_RE.search(stripped)
            or looks_like_injection(stripped) or PRICE_RE.search(stripped) or HUMAN_RE.search(stripped)):
        return False
    words = len(stripped.split())
    if awaiting == "brand_model":
        return words <= 12 and looks_like_brand_model(stripped, kb)
    if awaiting == "symptoms":
        return 2 <= words <= 60
    if awaiting == "location":
        return words <= 8 and not re.search(r"\d", stripped)
    return False


def deterministic_extract(text: str, kb: KnowledgeBase, awaiting: str | None) -> dict[str, Any]:
    """Lo que se puede extraer sin modelo. `awaiting` es el dato que se le acaba de pedir al cliente."""
    out: dict[str, Any] = {}
    et = detect_equipment_type(text, kb)
    if et:
        out["equipment_type"] = et
    bm = detect_brand_model(text, kb)
    if bm:
        out["brand_model"] = bm
    qty = find_quantity(text, awaiting=(awaiting == "quantity"))
    if qty:
        out["quantity"] = qty
    loc = find_location(text)
    if loc:
        out["location"] = loc
    m = SYMPTOM_HINTS.search(text) or (LOS_ALARM_RE.search(text) if not text.isupper() else None)
    if m:
        # la oración que contiene el síntoma
        sentences = re.split(r"(?<=[.!?;])\s+|\n|,\s+(?=\D)", text)
        sentence = next((s for s in sentences if m.group(0).lower() in s.lower()), m.group(0))
        # Si la falla viene al final de una frase con otros datos ("quiero cotizar 40 decos ZTE que no encienden"),
        # se guarda desde la falla.
        start = sentence.lower().find(m.group(0).lower())
        if start > 0 and len(sentence[:start].split()) >= 4:
            sentence = sentence[start:]
        out["symptoms"] = sentence.strip(" .,;")[:MAX_FIELD_CHARS]
    # Respuesta directa al dato que se pidió y que no se reconoció por patrón.
    if awaiting and awaiting not in out:
        if awaiting in ("brand_model", "symptoms", "location"):
            if _free_text_ok(text, awaiting, set(out), kb):
                out[awaiting] = text.strip()[:MAX_FIELD_CHARS]
        elif awaiting == "equipment_type":
            t = norm(text)
            for code in ("OLT", "ONT", "STB"):
                if code.lower() in t.split():
                    out["equipment_type"] = code
    return out


def _grounded(value: str, user_text: str) -> bool:
    """¿El valor que extrajo el modelo aparece (al menos en la mitad de sus palabras) en lo que escribió el cliente?
    Evita guardar datos alucinados."""
    words = [w for w in re.findall(r"[a-z0-9]+", norm(value)) if len(w) >= 3]
    if not words:
        return False
    haystack = re.sub(r"[^a-z0-9]", "", norm(user_text))
    hits = sum(1 for w in words if w in haystack)
    return hits >= max(1, (len(words) + 1) // 2)


def validate_llm_extraction(extracted: dict[str, Any], user_text: str,
                            kb: KnowledgeBase | None = None) -> dict[str, Any]:
    """Acepta del modelo solo valores bien formados y presentes en el texto del cliente."""
    out: dict[str, Any] = {}
    et = extracted.get("equipment_type")
    if et in ("OLT", "ONT", "STB"):
        out["equipment_type"] = et
    q = extracted.get("quantity")
    if isinstance(q, int) and 0 < q <= 1_000_000:
        nums = {parse_int(tok) for tok in re.findall(r"\d{1,3}(?:,\d{3})+|\d+|[a-záéíóú]+", norm(user_text))}
        if q in nums:
            out["quantity"] = q
    for key in ("brand_model", "symptoms", "location"):
        v = extracted.get(key)
        if not isinstance(v, str) or not v.strip() or not _grounded(v, user_text):
            continue
        if looks_like_injection(v) or QUESTION_MARK_RE.search(v):
            continue
        if key == "brand_model" and kb is not None and not looks_like_brand_model(v, kb):
            continue
        out[key] = v.strip()[:MAX_FIELD_CHARS]
    return out


def merge_slots(current: dict[str, Any], *updates: dict[str, Any]) -> dict[str, Any]:
    merged = dict(current)
    for upd in updates:
        for k, v in upd.items():
            if k in FIELD_ORDER and v not in (None, ""):
                merged[k] = v
    return merged


def missing_fields(slots: dict[str, Any]) -> list[str]:
    return [k for k in FIELD_ORDER if slots.get(k) in (None, "")]


# ------------------------------------------------------------------------------------------- campañas
def detect_campaign(text: str, kb: KnowledgeBase) -> tuple[str | None, bool]:
    """(código, existe_en_kb). Prefiere un código que exista en la KB."""
    codes = find_campaign_codes(text)
    if not codes:
        return None, False
    known = kb.campaigns()
    for c in codes:
        if c in known:
            return c, True
    return codes[0], False


# ------------------------------------------------------------------------------------------- lead
def lead_model_confirmed(brand_model: str, kb: KnowledgeBase) -> tuple[bool, list[str]]:
    """(confirmado, modelos_no_confirmados) para el texto de marca y modelo."""
    found = kb.analyze_models(brand_model or "")
    not_confirmed = found["unconfirmed"] + found["unlisted"]
    return (bool(found["confirmed"]) and not not_confirmed), not_confirmed


def build_summary(lead: dict[str, Any], kb: KnowledgeBase, folio_txt: str) -> str:
    """Resumen en texto para que un humano cierre la venta."""
    campaign = lead.get("campaign_code")
    camp_txt = "sin código de campaña"
    if campaign:
        info = kb.campaigns().get(campaign)
        camp_txt = f"{campaign} · {info['name']}" if info else f"{campaign} (código no registrado en la KB)"
    contact = lead.get("contact_id") or lead.get("phone") or "sin dato"
    wa_link = ""
    digits = re.sub(r"\D", "", str(lead.get("phone") or lead.get("contact_id") or ""))
    if len(digits) >= 10:
        wa_link = f" · https://wa.me/{digits}"
    lines = [
        f"NUEVO LEAD {folio_txt} · canal: {lead.get('channel')} · campaña: {camp_txt}",
        f"Contacto: {lead.get('contact_name') or 'sin nombre'} · {contact}{wa_link}",
    ]
    if lead.get("company"):
        lines.append(f"Empresa: {lead['company']}")
    if lead.get("email"):
        lines.append(f"Correo: {lead['email']}")
    for key in FIELD_ORDER:
        lines.append(f"{FIELD_LABELS[key]}: {lead.get(key)}")
    confirmed, pending = lead_model_confirmed(str(lead.get("brand_model") or ""), kb)
    lines.append("Modelo: CONFIRMADO en la base de conocimiento" if confirmed
                 else f"Modelo: NO confirmado en la base de conocimiento ({', '.join(pending) or 'sin modelo reconocible'}); "
                      "requiere evaluación técnica antes de comprometer la reparación")
    if lead.get("referral_json"):
        lines.append(f"Anuncio de origen (Click-to-WhatsApp): {lead['referral_json']}")
    lines.append("Siguiente paso sugerido: contactar al prospecto, pedir fotos de etiquetas y placas, confirmar logística "
                 "(recepción en CDMX o envío) y preparar la cotización formal.")
    return "\n".join(lines)
