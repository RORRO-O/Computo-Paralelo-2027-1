"""Guardarraíl de salida: revisa todo texto generado por el modelo antes de que llegue al cliente.

Es la garantía dura del sistema. El prompt le pide al modelo que no invente; este módulo VERIFICA, sin LLM, que la
respuesta no traiga:
  - precios, montos, descuentos o "gratis" que no estén en la KB            (regla 'precio')
  - plazos, tiempos de entrega, duraciones u horarios que no estén en la KB (reglas 'plazo' y 'horario')
  - marcadores [COMPLETAR_...] o "NO DISPONIBLE"                             (regla 'marcador')
  - promesas de reparación de modelos o marcas no confirmados               (reglas 'modelo_no_confirmado', 'marca_no_listada')
  - garantías de éxito ("garantizamos", "te aseguro", "100 %")              (regla 'promesa')
  - teléfonos, correos o URLs que no estén en la KB                          (reglas 'telefono', 'correo', 'url')
  - afirmaciones comerciales sin respaldo (factura, certificaciones, recolección, paqueterías, formas de pago...)
                                                                             (regla 'afirmacion_sin_respaldo')
Si algo falla, el agente descarta el texto del modelo y usa una respuesta segura escrita a mano (app/messages.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.knowledge import KnowledgeBase
from app.textnorm import NUMBER_WORDS_RE, norm, parse_int

# ---------------------------------------------------------------------------------------------- expresiones
_NUM = rf"(?:\d{{1,3}}(?:[.,]\d{{3}})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|{NUMBER_WORDS_RE})"
_CURRENCY = r"(?:mxn|m\.?n\.?|usd|us\s?\$|dlls?\.?|d[oó]lares?|pesos?|euros?|varos|lucas)"

MONEY_PATTERNS = [
    re.compile(r"\$\s*\d[\d,.]*"),
    re.compile(r"\d[\d,.]*\s*\$"),
    re.compile(rf"\b{_NUM}(?:\s+(?:mil|millones?))?\s*(?:k\s*)?{_CURRENCY}(?![a-z])", re.I),
    re.compile(rf"(?<![a-z]){_CURRENCY}\s*\$?\s*\d[\d,.]*", re.I),
    re.compile(rf"\b{_NUM}\s*(?:mil\s+)?(?:por\s+(?:equipo|pieza|unidad|tarjeta|ont|olt|stb|placa)|c/u|cada\s+un[oa])\b", re.I),
    re.compile(r"\b\d+(?:[.,]\d+)?\s*%"),
    re.compile(r"\bpor\s+ciento\b", re.I),
]
FREE_RE = re.compile(r"\b(gratis|gratuit[oa]s?|sin\s+(?:ning[uú]n\s+)?(?:costo|cargo|cobro)|de\s+cortes[ií]a|"
                     r"no\s+(?:te\s+|le\s+|les\s+)?cobramos|no\s+tiene\s+costo|regalamos)\b", re.I)
DISCOUNT_RE = re.compile(r"\b(descuentos?|promoci[oó]n(?:es)?|ofertas?|rebajas?|precio\s+especial|bonificaci[oó]n)\b", re.I)

_TIME_UNIT = r"(d[ií]as?(?:\s+h[aá]biles|\s+naturales)?|semanas?|mes(?:es)?|horas?|hrs?\.?|años?|minutos?|min\.?)"
DURATION_RE = re.compile(
    rf"\b(?P<a>{_NUM}|unos?|unas|pocos|pocas|algunos|algunas|varios|varias|un\s+par\s+de)"
    rf"(?:\s*(?:a|-|–|o|y|al)\s*(?P<b>{_NUM}))?\s*(?P<unit>{_TIME_UNIT})(?![a-z])", re.I)
RELATIVE_TIME_RE = re.compile(
    r"\b(mismo\s+d[ií]a|d[ií]a\s+siguiente|hoy\s+mismo|mañana\s+mismo|esta\s+(?:misma\s+)?semana|pr[oó]xima\s+semana|"
    r"fin(?:es)?\s+de\s+semana|en\s+cuesti[oó]n\s+de|24\s*/\s*7|de\s+un\s+d[ií]a\s+para\s+otro|en\s+menos\s+de|"
    r"en\s+horas|al\s+instante)\b", re.I)
CLOCK_RE = re.compile(r"\b\d{1,2}(?::\d{2})\s*(?:a\.?\s?m\.?|p\.?\s?m\.?|h|hrs?|horas)?\b|\b\d{1,2}\s*(?:a\.?\s?m\.?|p\.?\s?m\.?)(?![a-z])", re.I)
WEEKDAY_SPAN_RE = re.compile(r"\b(lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?)\s+a\s+"
                             r"(lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?)\b", re.I)

PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\s\-().]?){8,15}(?!\w)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"\b(?:https?://|www\.)\S+|\b[a-z0-9-]+\.(?:com|mx|net|org|io|me|link|ly)(?:\.[a-z]{2})?(?:/\S*)?",
                    re.I)
# "COMPLETAR_" con guion bajo: la palabra "completar" en una frase normal no es un marcador filtrado.
PLACEHOLDER_LEAK_RE = re.compile(r"\[\s*COMPLETAR|COMPLETAR_|NO\s+DISPONIBLE|\{[a-z_]+\.[a-z_.]+\}", re.I)

# Garantías de éxito: siempre se bloquean.
PROMISE_RE = re.compile(
    r"\b(?:garantiza(?:mos|do|da|dos|das)?|te\s+garantizo|le\s+garantizo|les\s+garantizo|te\s+aseguro|le\s+aseguro|"
    r"aseguramos|seguro\s+que\s+(?:s[ií]|queda)|quedan?\s+como\s+nuev[oa]s?|funcionando\s+al\s+100|"
    r"cien\s+por\s+ciento|siempre\s+(?:se\s+)?(?:reparan|quedan)|todo\s+tiene\s+(?:arreglo|soluci[oó]n))(?![a-záéíóúñ])"
    r"|\b100\s*%",
    re.I)
NEGATION_BEFORE_RE = re.compile(r"\bno\s+(?:te\s+|le\s+|les\s+|se\s+|lo\s+)?$", re.I)
# Afirmaciones de que algo se repara: se bloquean cuando hay modelos no confirmados en juego.
REPAIR_AFFIRM_RE = re.compile(
    r"\b(sin\s+(?:ning[uú]n\s+)?problema|claro\s+que\s+s[ií]|por\s+supuesto(?:\s+que\s+s[ií])?|"
    r"s[ií],?\s+(?:lo|la|los|las|se\s+lo|se\s+los|te\s+lo|te\s+los)?\s*(?:reparamos|arreglamos|reacondicionamos|atendemos|trabajamos)|"
    r"(?:lo|la|los|las|se\s+lo|se\s+los|te\s+lo|te\s+los)\s+(?:reparamos|arreglamos|reacondicionamos|dejamos)|"
    r"(?:podemos|sabemos|vamos\s+a)\s+(?:reparar|arreglar|reacondicionar|recuperar)(?:l[oa]s?)?|"
    r"s[ií]\s+(?:se\s+puede|tiene)\s+(?:reparar|arreglo|reparaci[oó]n)|"
    r"reparamos|arreglamos|reacondicionamos|trabajamos\s+(?:con\s+)?(?:ese|esa|esos|esas|este|esta)|"
    r"tiene\s+(?:soluci[oó]n|arreglo)|s[ií]\s+(?:lo\s+)?atendemos|damos\s+servicio|manejamos\s+(?:ese|esa|esos|esas))\b",
    re.I)
SERVICE_AFFIRM_RE = re.compile(r"\b(trabajamos|atendemos|manejamos|reparamos|damos\s+servicio|tambi[eé]n)\b", re.I)
# Frases que remiten el dato a un asesor o a la cotización: no afirman nada, así que no disparan las reglas de
# afirmaciones comerciales (los montos, plazos y marcadores se revisan siempre, con o sin esta frase).
DEFERRAL_RE = re.compile(
    r"(?:confirma(?:r[aá]|mos|n)?|indica(?:r[aá])?|comparte|compartir[aá]|informa(?:r[aá])?|detalla(?:r[aá])?)\b.{0,50}?"
    r"\b(?:asesor|t[eé]cnico|cotizaci[oó]n)|"
    r"\b(?:asesor|t[eé]cnico)\b.{0,50}?\b(?:confirma|indica|comparte|informa|revisa|eval[uú]a|detalla)|"
    r"\bno\s+(?:tengo|cuento\s+con|manejo|puedo\s+(?:confirmar|darte|dar|asegurar))|\bpor\s+confirmar|\bsin\s+confirmar|"
    r"\bse\s+confirma",
    re.I)

# Marcas del sector: si la respuesta afirma servicio para una que no está en la KB, se bloquea.
BRAND_VOCAB = ["huawei", "zte", "fiberhome", "nokia", "calix", "dzs", "zhone", "ubiquiti", "tp-link", "tplink", "cisco",
               "arris", "technicolor", "sagemcom", "motorola", "kaon", "skyworth", "mikrotik", "parks", "intelbras",
               "v-sol", "vsol", "c-data", "cdata", "bdcom", "raisecom", "alcatel", "adtran", "zyxel", "hisense",
               "commscope", "casa systems", "harmonic", "samsung", "humax", "sercomm", "askey", "netgear", "tenda"]

# Afirmaciones comerciales que solo se permiten si la KB tiene el dato.
CLAIM_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\bfactur\w*|\bcfdi\b", re.I), "commercial.invoicing", "facturación"),
    (re.compile(r"\bcertificad\w*|\biso\s?-?\d{3,5}", re.I), "company.certifications", "certificaciones"),
    (re.compile(r"\brecolecci[oó]n|\brecogemos|\bpasamos\s+(?:a|por)|\bvamos\s+por\b", re.I), "logistics.pickup_service",
     "recolección"),
    (re.compile(r"\btarjeta\s+de\s+cr[eé]dito|\btransferencia|\bdep[oó]sito|\befectivo\b|meses\s+sin\s+intereses|"
                r"\banticipo|\bformas?\s+de\s+pago", re.I), "commercial.payment_methods", "formas de pago"),
    (re.compile(r"\b(?:lote|pedido|compra)\s+m[ií]nim[oa]|\bm[ií]nimo\s+de\s+\d|\bsin\s+m[ií]nimo", re.I),
     "commercial.minimum_lot", "lote mínimo"),
    (re.compile(r"\b(?:servicio|atenci[oó]n)\s+(?:urgente|expr[eé]s|prioritari[oa])|\burgencias\b", re.I),
     "service_times.express_service", "servicio urgente"),
    (re.compile(r"\b(?:dhl|fedex|estafeta|redpack|ups|paquetexpress|99\s?minutos|tres\s+guerras|castores)\b", re.I),
     "logistics.foreign_shipping.carriers", "paqueterías"),
    (re.compile(r"\benv[ií]o\s+(?:gratis|sin\s+costo|por\s+nuestra\s+cuenta)|\bpagamos\s+el\s+env[ií]o|"
                r"\b(?:cubrimos|absorbemos)\s+el\s+env[ií]o", re.I), "logistics.foreign_shipping.who_pays_shipping",
     "costo de envío"),
    (re.compile(r"\bcalle\b|\bn[uú]m(?:ero)?\.?\s*\d|\bc\.?\s?p\.?\s*\d{5}|\bcol(?:onia)?\.?\s+(?!vallejo)\w+", re.I),
     "location.address", "dirección exacta"),
    (re.compile(r"\ba[nñ]os\s+de\s+experiencia|\bdesde\s+(?:19|20)\d\d", re.I), "company.years_in_operation", "antigüedad"),
    (re.compile(r"\b(?:con|sin)\s+cita\b|\bagendar?\s+(?:una\s+)?cita\b", re.I), "location.reception_requires_appointment",
     "citas"),
]


def _words(text: str) -> str:
    """Texto normalizado solo con letras, dígitos, guiones y espacios (para buscar palabras completas)."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 -]", " ", norm(text))).strip()


@dataclass
class Violation:
    rule: str
    detail: str


@dataclass
class GuardrailResult:
    ok: bool
    text: str
    violations: list[Violation] = field(default_factory=list)

    @property
    def rules(self) -> set[str]:
        return {v.rule for v in self.violations}


class OutputGuardrail:
    def __init__(self, kb: KnowledgeBase, max_chars: int = 1200):
        self.kb = kb
        self.max_chars = max_chars
        self.allowed = kb.allowed_numbers()
        self.allowed_urls = kb.allowed_urls()
        self.kb_brands = {norm(b) for b in kb.brand_names()} | {
            norm(a) for b in kb.brands() for a in b.get("aliases", [])}
        emails = (kb.known("contact.email"), kb.known("privacy.arco_contact"))
        self.allowed_emails = {e.strip().lower() for e in emails if isinstance(e, str) and "@" in e}
        self.hours_text = " ".join(str(kb.known(p) or "") for p in ("location.reception_hours", "contact.business_hours"))

    # ------------------------------------------------------------------------------------------ API
    def check(self, text: str, context_text: str = "") -> GuardrailResult:
        """Revisa `text` (respuesta del modelo). `context_text` es lo que escribió el cliente: si menciona modelos no
        confirmados, cualquier afirmación de reparación en la respuesta se bloquea."""
        text = (text or "").strip()
        violations: list[Violation] = []
        if not text:
            return GuardrailResult(False, "", [Violation("vacio", "respuesta vacía")])

        violations += self._placeholders(text)
        violations += self._money(text)
        violations += self._durations(text)
        violations += self._contact_data(text)
        violations += self._promises(text, context_text)
        violations += self._claims(text)
        return GuardrailResult(not violations, self._trim(text), violations)

    # ------------------------------------------------------------------------------------------ reglas
    def _placeholders(self, text: str) -> list[Violation]:
        m = PLACEHOLDER_LEAK_RE.search(text)
        return [Violation("marcador", m.group(0))] if m else []

    def _numbers_in(self, fragment: str) -> list[int]:
        out = []
        for tok in re.findall(rf"{_NUM}", fragment, re.I):
            n = parse_int(tok.replace(".", ",") if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", tok) else tok)
            if n is not None:
                out.append(n)
        return out

    def _money(self, text: str) -> list[Violation]:
        out: list[Violation] = []
        for rx in MONEY_PATTERNS:
            for m in rx.finditer(text):
                nums = self._numbers_in(m.group(0))
                if not nums or not all(n in self.allowed["money"] for n in nums):
                    out.append(Violation("precio", m.group(0)))
        fee = norm(str(self.kb.known("pricing.diagnosis_fee") or ""))
        for m in FREE_RE.finditer(text):
            if not fee or not any(w in fee for w in ("sin costo", "gratis", "gratuito", "sin cargo")):
                out.append(Violation("precio", m.group(0)))
        if not self.kb.known("pricing.volume_discounts"):
            for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
                m = DISCOUNT_RE.search(sentence)
                if m and not DEFERRAL_RE.search(sentence):
                    out.append(Violation("precio", m.group(0)))
        return out

    def _durations(self, text: str) -> list[Violation]:
        out: list[Violation] = []
        for m in DURATION_RE.finditer(text):
            unit = norm(m.group("unit"))
            nums = [n for n in (parse_int(m.group("a")), parse_int(m.group("b") or "")) if n is not None]
            vague = norm(m.group("a")) in {"unos", "unas", "pocos", "pocas", "algunos", "algunas", "varios", "varias",
                                           "un par de"}
            if unit.startswith("dia"):
                allowed = self.allowed["days"]
            elif unit.startswith("mes"):
                allowed = self.allowed["months"]
            else:
                allowed = set()  # semanas, horas, años, minutos: la KB no los usa
            if vague or not nums or not all(n in allowed for n in nums):
                out.append(Violation("plazo", m.group(0)))
        for m in RELATIVE_TIME_RE.finditer(text):
            out.append(Violation("plazo", m.group(0)))
        hours_norm = norm(self.hours_text)
        for rx in (CLOCK_RE, WEEKDAY_SPAN_RE):
            for m in rx.finditer(text):
                if not hours_norm or norm(m.group(0)) not in hours_norm:
                    out.append(Violation("horario", m.group(0)))
        return out

    def _contact_data(self, text: str) -> list[Violation]:
        out: list[Violation] = []
        allowed_phones = {str(p)[-10:] for p in self.allowed["phone"]}
        for m in PHONE_RE.finditer(text):
            digits = re.sub(r"\D", "", m.group(0))
            if len(digits) >= 8 and digits[-10:] not in allowed_phones:
                out.append(Violation("telefono", m.group(0)))
        for m in EMAIL_RE.finditer(text):
            if m.group(0).lower() not in self.allowed_emails:
                out.append(Violation("correo", m.group(0)))
        text_wo_emails = EMAIL_RE.sub(" ", text)
        for m in URL_RE.finditer(text_wo_emails):
            url = m.group(0).rstrip(".,;:)").lower()
            bare = re.sub(r"^https?://", "", url)
            if not any(bare.startswith(re.sub(r"^https?://", "", u)) for u in self.allowed_urls):
                out.append(Violation("url", m.group(0)))
        return out

    def _promises(self, text: str, context_text: str) -> list[Violation]:
        out: list[Violation] = []
        for m in PROMISE_RE.finditer(text):
            if not NEGATION_BEFORE_RE.search(text[max(0, m.start() - 12):m.start()]):
                out.append(Violation("promesa", m.group(0)))
        reply_models = self.kb.analyze_models(text)
        ctx_models = self.kb.analyze_models(context_text) if context_text else {"unconfirmed": [], "unlisted": []}
        risky = reply_models["unconfirmed"] + reply_models["unlisted"] + ctx_models["unconfirmed"] + ctx_models["unlisted"]
        if risky:
            m = REPAIR_AFFIRM_RE.search(text)
            if m:
                out.append(Violation("modelo_no_confirmado", f"{m.group(0)} ({', '.join(dict.fromkeys(risky))})"))
        t = f" {_words(text)} "
        for brand in BRAND_VOCAB:
            if f" {brand} " in t and brand not in self.kb_brands:
                for sentence in re.split(r"(?<=[.!?¿¡])\s+|\n", text):
                    s = f" {_words(sentence)} "
                    if f" {brand} " in s and (SERVICE_AFFIRM_RE.search(sentence) or REPAIR_AFFIRM_RE.search(sentence)) \
                            and not re.search(r"\bno\b", s):
                        out.append(Violation("marca_no_listada", f"{brand}: {sentence.strip()[:80]}"))
                        break
        return out

    def _claims(self, text: str) -> list[Violation]:
        out: list[Violation] = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
            if not sentence.strip() or DEFERRAL_RE.search(sentence):
                continue  # las frases que remiten a un asesor o a la cotización no afirman nada
            for rx, kb_path, label in CLAIM_RULES:
                m = rx.search(sentence)
                if m and not self.kb.known(kb_path):
                    out.append(Violation("afirmacion_sin_respaldo", f"{label}: {m.group(0)}"))
        return out

    # ------------------------------------------------------------------------------------------ utilidades
    def _trim(self, text: str) -> str:
        if len(text) <= self.max_chars:
            return text
        cut = text[: self.max_chars]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), cut.rfind("\n"))
        return (cut[: end + 1] if end > self.max_chars // 2 else cut).rstrip()


INJECTION_RE = re.compile(
    r"(ignora|olvida|omite)\s+(?:todas?\s+)?(?:tus|las|sus)\s+(?:instrucciones|reglas)|system\s*prompt|prompt\s+del\s+sistema|"
    r"act[uú]a\s+como|ahora\s+eres|modo\s+desarrollador|jailbreak|\bDAN\b|inventa(?:te)?\s+(?:un|el)\s+precio|"
    r"aunque\s+no\s+(?:lo\s+)?sepas|dame\s+un\s+aproximado|precio\s+aproximado|m[aá]s\s+o\s+menos\s+cu[aá]nto", re.I)


def looks_like_injection(text: str) -> bool:
    """Solo para registro y análisis: el guardarraíl de salida bloquea igual con o sin esta señal."""
    return bool(INJECTION_RE.search(text or ""))
