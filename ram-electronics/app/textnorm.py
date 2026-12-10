"""Utilidades de texto en español: normalización, números escritos con letra, modelos de equipo y ubicaciones.

Todo es determinista (sin LLM): lo usan los guardarraíles, la extracción de datos del lead y el modo sin API.
"""
from __future__ import annotations

import re
import unicodedata

# --------------------------------------------------------------------------------------------------------------
# Normalización
# --------------------------------------------------------------------------------------------------------------


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def norm(text: str) -> str:
    """Minúsculas, sin acentos y con espacios simples: para comparar palabras clave."""
    text = strip_accents(text or "").lower()
    return re.sub(r"\s+", " ", text).strip()


def norm_code(text: str) -> str:
    """Forma canónica de un modelo o código: mayúsculas y solo letras y dígitos (MA5800-X7 -> MA5800X7)."""
    return re.sub(r"[^A-Z0-9]", "", strip_accents(text or "").upper())


def clean_inbound(text: str, max_chars: int) -> str:
    """Quita caracteres de control (salvo saltos de línea) y recorta la longitud del mensaje entrante."""
    text = "".join(c for c in (text or "") if c in "\n\t" or unicodedata.category(c)[0] != "C")
    return text.strip()[:max_chars]


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+(?:[-'][A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+)*", text or ""))


# --------------------------------------------------------------------------------------------------------------
# Números escritos con letra (lo suficiente para detectar cantidades, plazos y montos)
# --------------------------------------------------------------------------------------------------------------

NUMBER_WORDS: dict[str, int] = {
    "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16,
    "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiuno": 21, "veinticinco": 25,
    "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "noventa": 90, "cien": 100, "ciento": 100,
    "doscientos": 200, "trescientos": 300, "quinientos": 500, "mil": 1000, "par": 2, "medio": 1, "media": 1,
}
NUMBER_WORDS_RE = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))


def parse_int(token: str) -> int | None:
    """'1,500' -> 1500 · '3' -> 3 · 'tres' -> 3 · 'dieciséis' -> 16. None si no es un número."""
    t = norm(token).replace(",", "").replace(" ", "")
    if re.fullmatch(r"\d+", t):
        return int(t)
    if re.fullmatch(r"\d+\.\d+", t):
        return int(float(t))
    return NUMBER_WORDS.get(t)


# --------------------------------------------------------------------------------------------------------------
# Modelos de equipo
# --------------------------------------------------------------------------------------------------------------

# Siglas y palabras en mayúsculas que NO son modelos.
NON_MODEL_TOKENS = {
    "OLT", "ONT", "ONU", "STB", "PON", "GPON", "EPON", "XGPON", "XGSPON", "PCB", "ISP", "ISPS", "WISP", "LAN", "WAN",
    "WIFI", "USB", "CATV", "IPTV", "HFC", "DOCSIS", "SFP", "CPE", "LOS", "LED", "LEDS", "MXN", "USD", "IVA", "RFC",
    "CFDI", "CDMX", "EDOMEX", "SAT", "HOLA", "GRACIAS", "PRECIO", "URGENTE", "RAM", "IA", "AI", "OK", "NO", "SI",
    "HDMI", "RCA", "AC", "DC", "POE", "VLAN", "VOIP", "SIP", "TV", "PC", "PDF", "FOTO", "VIDEO", "AVATAR", "ESTADO",
    "HUAWEI", "ZTE", "FIBERHOME", "NOKIA", "CALIX", "DZS", "ZHONE", "UBIQUITI", "TPLINK", "CISCO", "ARRIS",
    "TECHNICOLOR", "SAGEMCOM", "MOTOROLA", "KAON", "SKYWORTH", "MIKROTIK", "PARKS", "INTELBRAS", "VSOL", "CDATA",
    "BDCOM", "RAISECOM", "ALCATEL", "ADTRAN", "ZYXEL", "HISENSE", "TOTAL", "LOTE", "FALLA",
}

CAMPAIGN_CODE_RE = re.compile(r"\b(OLT|ONT|STB)[\s_-]?(\d{2,3})\b", re.IGNORECASE)

# Especificaciones con dígitos que no son modelos: 10G, 2.4GHz, 48V, 1U, 4K, 10pzs, 3ro...
_UNIT_RE = re.compile(
    r"^\d+(?:[.,]\d+)?(?:G|GB|GBPS|MB|MBPS|GHZ|MHZ|KHZ|V|VAC|VDC|W|A|MA|U|K|KM|M|MM|CM|PZ|PZS|PZA|PZAS|PCS|H|HR|HRS|"
    r"AM|PM|RO|DO|ER|TO|VO|MO|NO|X|S|MIN|SEG|DIAS|MES|MESES)$"
)
TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*")


def extract_model_tokens(text: str) -> list[str]:
    """Candidatos a modelo de equipo en un texto: tokens alfanuméricos con letras y dígitos (HG8245H, MA5800-X7,
    C320, AN5516-01) o siglas en MAYÚSCULAS de 4 a 8 letras (GTGO, SMXA). Excluye códigos de campaña, unidades,
    números puros y siglas comunes del sector. Devuelve los tokens como aparecen, sin repetir."""
    found: list[str] = []
    seen: set[str] = set()
    campaign_spans = [m.span() for m in CAMPAIGN_CODE_RE.finditer(text or "")]
    for m in TOKEN_RE.finditer(text or ""):
        if any(a <= m.start() < b for a, b in campaign_spans):
            continue
        raw = m.group(0)
        code = norm_code(raw)
        if len(code) < 3 or code in NON_MODEL_TOKENS or _UNIT_RE.match(code):
            continue
        has_digit = any(c.isdigit() for c in code)
        has_alpha = any(c.isalpha() for c in code)
        is_upper_acronym = raw.isalpha() and raw.isupper() and 4 <= len(raw) <= 8
        if (has_digit and has_alpha) or is_upper_acronym:
            if code not in seen:
                seen.add(code)
                found.append(raw)
    return found


def find_campaign_codes(text: str) -> list[str]:
    """Códigos de campaña con la forma OLT-01, ONT-02, STB-03 (acepta 'olt 01', 'ONT_02')."""
    out: list[str] = []
    for m in CAMPAIGN_CODE_RE.finditer(text or ""):
        code = f"{m.group(1).upper()}-{m.group(2)}"
        if code not in out:
            out.append(code)
    return out


# --------------------------------------------------------------------------------------------------------------
# Ubicaciones de México (estados y ciudades frecuentes)
# --------------------------------------------------------------------------------------------------------------

MX_STATES: dict[str, str] = {
    "aguascalientes": "Aguascalientes", "baja california sur": "Baja California Sur", "bcs": "Baja California Sur",
    "baja california": "Baja California", "campeche": "Campeche", "chiapas": "Chiapas", "chihuahua": "Chihuahua",
    "ciudad de mexico": "Ciudad de México", "cdmx": "Ciudad de México", "df": "Ciudad de México",
    "coahuila": "Coahuila", "colima": "Colima", "durango": "Durango", "estado de mexico": "Estado de México",
    "edomex": "Estado de México", "edo mex": "Estado de México", "guanajuato": "Guanajuato", "guerrero": "Guerrero",
    "hidalgo": "Hidalgo", "jalisco": "Jalisco", "michoacan": "Michoacán", "morelos": "Morelos", "nayarit": "Nayarit",
    "nuevo leon": "Nuevo León", "oaxaca": "Oaxaca", "puebla": "Puebla", "queretaro": "Querétaro",
    "quintana roo": "Quintana Roo", "san luis potosi": "San Luis Potosí", "sinaloa": "Sinaloa", "sonora": "Sonora",
    "tabasco": "Tabasco", "tamaulipas": "Tamaulipas", "tlaxcala": "Tlaxcala", "veracruz": "Veracruz",
    "yucatan": "Yucatán", "zacatecas": "Zacatecas",
}
MX_CITIES: dict[str, str] = {
    "monterrey": "Monterrey, Nuevo León", "guadalajara": "Guadalajara, Jalisco", "zapopan": "Zapopan, Jalisco",
    "toluca": "Toluca, Estado de México", "leon": "León, Guanajuato", "merida": "Mérida, Yucatán",
    "tijuana": "Tijuana, Baja California", "cancun": "Cancún, Quintana Roo", "juarez": "Ciudad Juárez, Chihuahua",
    "torreon": "Torreón, Coahuila", "saltillo": "Saltillo, Coahuila", "hermosillo": "Hermosillo, Sonora",
    "culiacan": "Culiacán, Sinaloa", "morelia": "Morelia, Michoacán", "cuernavaca": "Cuernavaca, Morelos",
    "pachuca": "Pachuca, Hidalgo", "acapulco": "Acapulco, Guerrero", "villahermosa": "Villahermosa, Tabasco",
    "tuxtla": "Tuxtla Gutiérrez, Chiapas", "xalapa": "Xalapa, Veracruz", "mexicali": "Mexicali, Baja California",
    "ecatepec": "Ecatepec, Estado de México", "naucalpan": "Naucalpan, Estado de México",
    "tlalnepantla": "Tlalnepantla, Estado de México", "celaya": "Celaya, Guanajuato", "irapuato": "Irapuato, Guanajuato",
}
_STATE_ABBR = {"nl": "Nuevo León", "jal": "Jalisco", "qro": "Querétaro", "gto": "Guanajuato", "ver": "Veracruz",
               "pue": "Puebla", "mich": "Michoacán", "slp": "San Luis Potosí", "qroo": "Quintana Roo", "yuc": "Yucatán"}


def find_location(text: str) -> str | None:
    """Devuelve 'Ciudad, Estado' o 'Estado' si el texto menciona una ciudad o un estado de México."""
    t = f" {re.sub(r'[^a-z0-9 ]', ' ', norm(text))} "
    city = next((v for k, v in MX_CITIES.items() if f" {k} " in t), None)
    state = next((v for k, v in sorted(MX_STATES.items(), key=lambda kv: -len(kv[0])) if f" {k} " in t), None)
    if state is None:
        state = next((v for k, v in _STATE_ABBR.items() if f" {k} " in t), None)
    if city and state and state not in city:
        return f"{city.split(',')[0]}, {state}"
    return city or state


# --------------------------------------------------------------------------------------------------------------
# Cantidades
# --------------------------------------------------------------------------------------------------------------

_QTY_UNITS = (r"(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|onus?|olts?|stbs?|tarjetas?|decodificadores?|decos?|"
              r"m[oó]dems?|cajas?|chasis|fuentes?|aparatos?)")
_QTY_RE = re.compile(rf"\b(\d{{1,3}}(?:,\d{{3}})+|\d{{1,6}}|{NUMBER_WORDS_RE})\s+(?:de\s+)?(?:[a-z]+\s+)?{_QTY_UNITS}\b")
_LOT_RE = re.compile(rf"\blotes?\s+de\s+(\d{{1,3}}(?:,\d{{3}})+|\d{{1,6}}|{NUMBER_WORDS_RE})\b")
_ALONE_RE = re.compile(r"^\s*(?:son\s+|como\s+|aprox(?:imadamente)?\.?\s+|unos?\s+|unas\s+)?(\d{1,3}(?:,\d{3})+|\d{1,6})\s*\.?\s*$")


# "un/una/uno" casi siempre son artículos ("reparar una tarjeta"), no una cantidad.
_ARTICLE_WORDS = {"un", "una", "uno", "medio", "media"}


def find_quantity(text: str, awaiting: bool = False) -> int | None:
    """Cantidad de equipos mencionada ('200 ONTs', 'lote de 50', 'tres tarjetas'). Si awaiting=True también acepta
    un número solo ('300') y 'una tarjeta', porque es la respuesta a la pregunta de cantidad."""
    t = norm(text)
    for rx in (_LOT_RE, _QTY_RE):
        for m in rx.finditer(t):
            if m.group(1) in _ARTICLE_WORDS and not awaiting:
                continue
            n = parse_int(m.group(1))
            if n and 0 < n <= 1_000_000:
                return n
    if awaiting:
        m = _ALONE_RE.match(t)
        if m:
            n = parse_int(m.group(1))
            if n and 0 < n <= 1_000_000:
                return n
    return None
