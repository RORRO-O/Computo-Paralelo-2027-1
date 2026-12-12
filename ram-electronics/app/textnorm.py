"""Utilidades de texto en español: normalización, números escritos con letra, modelos de equipo y ubicaciones.

Todo es determinista (sin LLM): lo usan los guardarraíles, la extracción de datos del lead y el modo sin API.
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterable
from functools import lru_cache
from itertools import islice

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


def _tail_start(t: str, end: int, ntok: int = 10, max_chars: int = 200) -> int:
    """Inicio de las últimas `ntok` palabras (separadas por espacios) de t[:end], sin ir más de `max_chars` atrás.

    Las expresiones que miran lo que precede a un número o a un lugar ('lote de ', 'no son ', 'los equipos están en la
    ciudad de ') terminan en $ y abarcan a lo más 9 palabras. Buscarlas en todo t[:end] prueba cada posición del
    prefijo, y eso una vez por cada número: '1 ' × 2000 tardaba más de 1 s. En la ventana el resultado es el mismo,
    salvo si esas palabras suman más de `max_chars` caracteres (una 'palabra' de cientos de letras)."""
    floor = max(0, end - max_chars)
    seg = t[floor:end]
    parts = seg.rsplit(None, ntok)  # [lo anterior, palabra 1, ..., palabra ntok] si hay más de ntok palabras
    if len(parts) < ntok:
        return floor
    if len(parts) == ntok:
        return end - len(seg.lstrip())
    i = len(parts[0])
    while seg[i].isspace():
        i += 1
    return floor + i


# --------------------------------------------------------------------------------------------------------------
# Números escritos con letra (lo suficiente para detectar cantidades, plazos y montos)
# --------------------------------------------------------------------------------------------------------------

# Claves sin acentos: quien compara (parse_int, el guardarraíl) normaliza antes ("dieciséis" -> "dieciseis").
NUMBER_WORDS: dict[str, int] = {
    "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16,
    "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiun": 21, "veintiuno": 21,
    "veintiuna": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26,
    "veintisiete": 27, "veintiocho": 28, "veintinueve": 29, "treinta": 30, "cuarenta": 40, "cincuenta": 50,
    "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90, "cien": 100, "ciento": 100, "doscientos": 200,
    "doscientas": 200, "trescientos": 300, "trescientas": 300, "cuatrocientos": 400, "cuatrocientas": 400,
    "quinientos": 500, "quinientas": 500, "seiscientos": 600, "seiscientas": 600, "setecientos": 700,
    "setecientas": 700, "ochocientos": 800, "ochocientas": 800, "novecientos": 900, "novecientas": 900,
    "mil": 1000, "millon": 1_000_000, "millones": 1_000_000, "par": 2, "medio": 1, "media": 1,
}
NUMBER_WORDS_RE = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))


def parse_int(token: str) -> int | None:
    """'1,500' -> 1500 · '3' -> 3 · 'tres' -> 3 · 'dieciséis' -> 16. None si no es un número."""
    t = norm(token).replace(",", "").replace(" ", "")
    if re.fullmatch(r"\d+", t):
        return int(t)
    if re.fullmatch(r"\d+\.\d+", t):
        return int(t.split(".", 1)[0])  # sin float(): una corrida de 310 dígitos o más lo desborda
    return NUMBER_WORDS.get(t)


# --------------------------------------------------------------------------------------------------------------
# Modelos de equipo
# --------------------------------------------------------------------------------------------------------------

# Siglas y palabras en mayúsculas que NO son modelos.
NON_MODEL_TOKENS = {
    "OLT", "ONT", "ONU", "STB", "OLTS", "ONTS", "ONUS", "STBS", "DECO", "DECOS", "CPES", "PON", "GPON", "EPON", "XGPON",
    "XGSPON", "PCB", "ISP", "ISPS", "WISP", "LAN", "WAN",
    "WIFI", "USB", "CATV", "IPTV", "HFC", "DOCSIS", "SFP", "CPE", "LOS", "LED", "LEDS", "MXN", "USD", "IVA", "RFC",
    "CFDI", "CDMX", "EDOMEX", "SAT", "HOLA", "GRACIAS", "PRECIO", "URGENTE", "RAM", "IA", "AI", "OK", "NO", "SI",
    "HDMI", "RCA", "AC", "DC", "POE", "VLAN", "VOIP", "SIP", "TV", "PC", "PDF", "FOTO", "VIDEO", "AVATAR", "ESTADO",
    "HUAWEI", "ZTE", "FIBERHOME", "NOKIA", "CALIX", "DZS", "ZHONE", "UBIQUITI", "TPLINK", "CISCO", "ARRIS",
    "TECHNICOLOR", "SAGEMCOM", "MOTOROLA", "KAON", "SKYWORTH", "MIKROTIK", "PARKS", "INTELBRAS", "VSOL", "CDATA",
    "BDCOM", "RAISECOM", "ALCATEL", "ADTRAN", "ZYXEL", "HISENSE", "TOTAL", "LOTE", "FALLA", "CHASIS", "MODELO",
    "MODELOS", "MARCA",
}

# Palabras comunes del español (sin acentos, en minúsculas). Con bloq mayús ("ZTE TODOS DAÑADOS") no son modelos, y
# como nombre de lugar no cuentan. Incluye los números escritos con letra.
COMMON_WORDS: frozenset[str] = frozenset("""
a aca acerca ademas ahi ahora ahorita al algo alguna algunas alguno algunos alla alli almacen ante antes aparato
aparatos apenas aprox aproximadamente aqui asi atentamente aun aunque aviso avisa avisar ayer ayuda ayudar bien bodega
buen buena buenas bueno buenos cada caja cajas casa casi chasis checar checo claro cliente clientes como con confirmo
confirmar contigo cotizar cotizacion cotizaciones creo cual cuales cuando cuanto cuantos cuantas cuesta cobran costo
danada danadas danado danados de deja dejame del desde despues dia dias dice dicen digo donde ellos el ella ellas en
encienden enciende entonces entre equipo equipos era eran es esa esas ese eso esos espera esperame esta estaba estamos
estan estas este esto estos estoy falla fallan fallas favor fuente fuentes funciona funcionan gracias hay hola hoy
igual jefe la las le les listo lo los luego luz mal mala malas malo malos manana mande marca mas matriz me mejor menos
mexico mi mira mis mismo misma modelo modelos mucho muchos muchas muy nada necesito necesitamos ni ninguno no nos
nosotros nuestra nuestras nuestro nuestros nueva nuevas nuevo nuevos o oficina oiga ok oye otra otras otro otros panel
para pero pieza piezas placa placas planta poco pocos por porque precio prenden prende pregunta pues que queremos
quiero quisiera quemada quemadas quemado quemados rato region reparar reparacion revisar rota rotas roto rotos saludos
se senal si sin sirven sobre solo sola son su sucursal sus tal tambien tampoco tarde tardes tarjeta tarjetas te
tenemos tengo tiene tienen toda todas todo todos total tu tus un una unas uno unos urgente usada usadas usado usados
ustedes va vale varias varios ver vez ya y yo zona
perdon perdona perdone disculpa disculpe disculpen tardanza demora retraso junta reunion manejando ocupado ocupada
foto fotos
""".split()) | frozenset(NUMBER_WORDS)

# Marcas del sector (atendidas o no). Sirven para conservar la marca que escribió el cliente en el dato del lead
# ("Nokia G-240W-A") y para aceptar como modelo una sigla que va junto a una marca ("Huawei GPBD", "Calix 844G").
# No dicen nada de qué se repara: eso solo lo dice la KB.
SECTOR_BRANDS: dict[str, str] = {
    "HUAWEI": "Huawei", "ZTE": "ZTE", "FIBERHOME": "FiberHome", "NOKIA": "Nokia", "CALIX": "Calix", "DZS": "DZS",
    "ZHONE": "Zhone", "UBIQUITI": "Ubiquiti", "TPLINK": "TP-Link", "CISCO": "Cisco", "ARRIS": "Arris",
    "TECHNICOLOR": "Technicolor", "SAGEMCOM": "Sagemcom", "MOTOROLA": "Motorola", "KAON": "Kaon",
    "SKYWORTH": "Skyworth", "MIKROTIK": "MikroTik", "PARKS": "Parks", "INTELBRAS": "Intelbras", "VSOL": "V-SOL",
    "CDATA": "C-Data", "BDCOM": "BDCOM", "RAISECOM": "Raisecom", "ALCATEL": "Alcatel", "ALCATELLUCENT": "Alcatel-Lucent",
    "ADTRAN": "Adtran", "ZYXEL": "Zyxel", "HISENSE": "Hisense", "ERICSSON": "Ericsson", "JUNIPER": "Juniper",
    "TELLABS": "Tellabs", "COMMSCOPE": "CommScope", "HUMAX": "Humax", "SAMSUNG": "Samsung", "TENDA": "Tenda",
    "NETGEAR": "Netgear", "DLINK": "D-Link", "SAGEM": "Sagem", "ASKEY": "Askey", "MITRASTAR": "MitraStar",
}

# Códigos de campaña: OLT-01, ONT_02, STB-03. El guion (o guion bajo) es obligatorio para no confundir "OLT 16
# puertos" u "ONT 100 piezas" con un código. Un código desconocido no cuenta si le sigue una unidad ("OLT-16
# puertos"); uno que está en la KB (known_codes) cuenta siempre ("vengo del video OLT-04 tarjetas de control").
_CODE_SEP = "[-_‐‑‒–—]"
_CODE_UNIT_AFTER = (r"\s*(?:puertos?|bocas?|pzs?|pzas?|piezas?|unidades?|equipos?|tarjetas?|onts?|onus?|olts?|stbs?|"
                    r"decos?)\b")
_CAMPAIGN_ANY_RE = re.compile(rf"(?<![A-Za-z0-9])(OLT|ONT|STB){_CODE_SEP}(\d{{2,3}})(?![A-Za-z0-9])", re.IGNORECASE)
# Sin separador ('OLT04') solo cuenta un código que está en la KB: no hay modelos con esa forma.
_CAMPAIGN_GLUED_RE = re.compile(r"(?<![A-Za-z0-9])(OLT|ONT|STB)(\d{2,3})(?![A-Za-z0-9])", re.IGNORECASE)
# Ronda 6 (B2-25): con un espacio ('vengo del video ont 05') solo cuenta un código de la KB cuyo número empieza con 0:
# una cantidad nunca se escribe así ('ONT 50 piezas' no es un código).
_CAMPAIGN_SPACED_RE = re.compile(r"(?<![A-Za-z0-9])(OLT|ONT|STB)[ \t]++(0\d{1,2})(?![A-Za-z0-9]|[.,]\d)",
                                 re.IGNORECASE)
_CODE_UNIT_AFTER_RE = re.compile(_CODE_UNIT_AFTER, re.IGNORECASE)
CAMPAIGN_CODE_RE = re.compile(_CAMPAIGN_ANY_RE.pattern + rf"(?!{_CODE_UNIT_AFTER})", re.IGNORECASE)
# Ronda 7 (r6v-Q2-01): con espacio, el número también puede ser la numeración de los equipos del ISP ('la OLT 01 de
# nuestro nodo', 'ONT 05 días sin servicio', 'la ONT 05:30', 'OLT 01/2020'). Solo cuenta junto a una señal de anuncio
# en las palabras previas ('vengo del video ont 05', 'el código OLT 04') o si el mensaje es solo el código con
# cortesías ('ONT 05.', 'Son ONT 05, ok').
# Ronda 8 (r7v-q2-camp-02): 'video' y 'comercial' solo como el anuncio, con artículo o tras 'vi' ('vengo del video',
# 'vi su video', 'el comercial'); no 'No hay video en la STB 03', 'el video en la STB 03' ni 'el área comercial'.
# 'clave' solo si la dice ('la clave es OLT 04'), no 'Olvidé la clave de la OLT 01'. Ronda 8 (r7v-q2-camp-03): también
# el interés y la red de donde viene ('me interesa ONT 05', 'Info ONT 05', 'vengo por ONT 05', 'vengo de Facebook').
_SPACED_AD_CUE_RE = re.compile(
    r"(?:\b(?:anuncios?|codigo|promo|promocion|campana|publicacion|publicidad|reel|post|interes[a-z]*+|info|"
    r"informacion|facebook|face|fb|instagram|insta|tiktok|youtube|vengo\s++por)\b"
    r"|\b(?P<det>del|el|un|su|sus|ese|este|tu|al|vi|vimos|ver|mira|miren)\s++(?:videos?(?!\s++en\b)|comercial)\b"
    r"|\bclave(?=\s*+(?:es\b|:)))"
    r"(?:[\s,.:;!¡\"'«»()-]++[a-z0-9]++){0,3}+[\s,.:;!¡\"'«»()-]*+$")
# Ronda 8 (r7v-q2-camp-02): 'Se congela el video, por ejemplo la STB 03': el video del que se habla es la falla.
_VIDEO_FAILURE_BEFORE_RE = re.compile(r"\b(?:no|sin|hay|sale|salen|da|dan|va|cae|se|congela\w*+|traba\w*+|pixelea\w*+|"
                                      r"corta\w*+|falla\w*+|pierde\w*+|perdi\w*+|falta\w*+)\s*+$")
_SPACED_TIME_AFTER_RE = re.compile(r"[ \t]*+[:/]\d")
_SPACED_BARE_WORDS = frozenset("""
hola buenas buenos buen dia dias tardes noches que tal son es ok okey oki va si sip gracias muchas por favor porfa
saludos info informacion
""".split())
# Ronda 8 (r7v-q2-camp-03): un saludo o una cortesía junto al código en su propia oración ('Hola, ONT 05. Quiero
# cotizar…'), o el código al inicio seguido de la intención ('ONT 05 Quiero cotizar…', 'ONT 05, me interesa').
_SPACED_GREETING_WORDS = frozenset("hola buenas buenos buen dia dias tardes noches gracias saludos porfa info "
                                   "informacion".split())
_SPACED_INTENT_AFTER_RE = re.compile(r"[\s,.:;!¡-]*+(?:quiero|quisiera|queremos|me\s++interesa|nos\s++interesa|cotiz\w*+|"
                                     r"info|informacion|precio)\b")
_SENTENCE_END_RE = re.compile(r"[.!?;\n]")


def _bare_words(words: Iterable[str]) -> bool:
    # La marca sola junto al código también ('Huawei ont 05' como respuesta a la marca y el modelo).
    return all(w in _SPACED_BARE_WORDS or w.upper() in SECTOR_BRANDS for w in words)


def _spaced_code_ok(text: str, m: re.Match[str], bare_message: bool) -> bool:
    """¿El código con espacio ('ont 05') es de verdad un código de campaña? Ronda 7 (r6v-Q2-01): solo con una señal de
    anuncio antes o con el mensaje reducido al código; nunca seguido de una hora o una fecha ('05:30', '01/2020').
    Ronda 8 (r7v-q2-camp-01): `bare_message` (el mensaje es solo este código con cortesías) se calcula una vez por
    mensaje y lo demás mira a lo más 80 caracteres alrededor: el costo ya no crece con el cuadrado del texto."""
    if _SPACED_TIME_AFTER_RE.match(text, m.end()):
        return False
    window = norm(text[max(0, m.start() - 80):m.start()])
    cue = _SPACED_AD_CUE_RE.search(window)
    if cue and not (cue.group("det") and _VIDEO_FAILURE_BEFORE_RE.search(window[:cue.start()])):
        return True
    if bare_message:
        return True
    # Ronda 8 (r7v-q2-camp-03): la oración del código, a lo más 80 caracteres a cada lado; si todo lo anterior son
    # cortesías ('Buenas tardes. ONT 05. Tengo 30 ONT…'), desde el inicio del mensaje.
    cut = list(_SENTENCE_END_RE.finditer(window))
    if not cut and m.start() > 80:
        return False
    words_before = re.findall(r"[a-z0-9]+", window[cut[-1].end():] if cut else window)
    if not _bare_words(words_before):
        return False
    if m.start() <= 80 and _bare_words(all_before := re.findall(r"[a-z0-9]+", window)):
        words_before = all_before
    after = norm(text[m.end():m.end() + 80])
    end = _SENTENCE_END_RE.search(after)
    sentence_after = after[:end.start()] if end else after
    if _SPACED_INTENT_AFTER_RE.match(after):  # 'ONT 05 Quiero cotizar…', 'Hola, ONT 05. Quiero cotizar…'
        return True
    words = words_before + re.findall(r"[a-z0-9]+", sentence_after)
    return (bool(end) or m.end() + 80 >= len(text)) and _bare_words(words) and any(
        w in _SPACED_GREETING_WORDS for w in words)

# Especificaciones con dígitos que no son modelos: 10G, 2.4GHz, 48V, 1U, 4K, 10pzs, 3ro...
_UNIT_RE = re.compile(
    r"^\d+(?:[.,]\d+)?(?:G|GB|GBPS|MB|MBPS|GHZ|MHZ|KHZ|V|VAC|VDC|W|A|MA|U|K|KM|M|MM|CM|PZ|PZS|PZA|PZAS|PCS|H|HR|HRS|"
    r"AM|PM|RO|DO|ER|TO|VO|MO|NO|X|S|MIN|SEG|DIAS|MES|MESES)$"
)
# Número con multiplicador pegado ('2mil', '1.5MIL', '3millones'): es una cantidad aunque vaya junto a una marca.
_MULTIPLIER_TOKEN_RE = re.compile(r"^\d+(?:[.,]\d+)?(?:MIL|MILES|MILLAR|MILLARES|MILLON|MILLONES)$"
                                  # Ronda 6: '3mil500', '1k-2k', '200aprox', '40uds' y los ordinales '1ra', '2da',
                                  # '1era'
                                  r"|^\d+MIL\d{1,3}$|^\d+K\d+K$|^\d+APROX(?:IMADAMENTE|IMADO)?$|^\d+(?:UDS?|UNIDS?)$"
                                  r"|^\d{1,2}(?:RA|ERA|DA|TA|NA)$"
                                  # Ronda 7 (README-05 y 06): '3x50' son 3 grupos de 50 (find_quantity lee 150) y
                                  # '2mil-3mil' es un rango
                                  r"|^\d{1,3}X\d{1,4}$|^\d+MIL\d+MIL$")
TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*")


def _known_code_set(known_codes: Iterable[str] | None) -> set[str]:
    if not known_codes:
        return set()
    if isinstance(known_codes, str):
        known_codes = (known_codes,)
    return {norm_code(c) for c in known_codes if c}


def _campaign_matches(text: str, known_codes: Iterable[str] | None = ()) -> list[re.Match[str]]:
    """Códigos de campaña del texto: los que no van seguidos de una unidad y, además, los de known_codes aunque les
    siga una unidad ('OLT-04 tarjetas' es el video OLT-04 si ese código está en la KB). Un código de la KB escrito
    sin guion ('vengo del video OLT04') también cuenta."""
    known = _known_code_set(known_codes)
    out: list[re.Match[str]] = []
    for m in _CAMPAIGN_ANY_RE.finditer(text or ""):
        if (m.group(1) + m.group(2)).upper() in known or not _CODE_UNIT_AFTER_RE.match(text, m.end()):
            out.append(m)
    if known:
        out.extend(m for m in _CAMPAIGN_GLUED_RE.finditer(text or "") if (m.group(1) + m.group(2)).upper() in known)
        spaced = list(_CAMPAIGN_SPACED_RE.finditer(text or ""))
        # Ronda 8 (r7v-q2-camp-01): '¿el mensaje es solo el código?' una vez por mensaje (con dos códigos con espacio,
        # el otro ya no es cortesía).
        bare = len(spaced) == 1 and _bare_words(re.findall(
            r"[a-z0-9]+", norm(text[:spaced[0].start()] + " " + text[spaced[0].end():])))
        out.extend(m for m in spaced
                   if (m.group(1) + m.group(2)).upper() in known and not _CODE_UNIT_AFTER_RE.match(text, m.end())
                   and _spaced_code_ok(text, m, bare))  # Ronda 7 (r6v-Q2-01)
        out.sort(key=lambda m: m.start())
    return out


def campaign_spans(text: str, known_codes: Iterable[str] = ()) -> list[tuple[int, int]]:
    return [m.span() for m in _campaign_matches(text, known_codes)]


def strip_campaign_codes(text: str, known_codes: Iterable[str] = ()) -> str:
    """Reemplaza los códigos de campaña por espacios (misma longitud): no deben decidir tipo, modelo ni cantidad.
    known_codes son los códigos de la KB (kb.campaigns()): cuentan aunque les siga una unidad."""
    text = text or ""
    for a, b in reversed(campaign_spans(text, known_codes)):
        text = text[:a] + " " * (b - a) + text[b:]
    return text


def _brand_at(tokens: list[re.Match[str]], i: int) -> bool:
    """¿El token i (o el par i-1, i) es una marca del sector? ('Huawei', 'TP-Link', 'Fiber Home', 'V SOL')."""
    if i < 0:
        return False
    if norm_code(tokens[i].group(0)) in SECTOR_BRANDS:
        return True
    return i >= 1 and norm_code(tokens[i - 1].group(0) + tokens[i].group(0)) in SECTOR_BRANDS


_CAMPAIGN_SHAPE_RE = re.compile(rf"(?:OLT|ONT|STB){_CODE_SEP}?\d{{2,3}}", re.IGNORECASE)


# Para distinguir una sigla (GTGO, ETGO, SPUA) de una palabra del español escrita en mayúsculas (MOJADAS, SIEMPRE,
# COMPLETA): grupos de consonantes con que empieza una sílaba, letras que cierran una sílaba antes de otra consonante
# y letras con que termina una palabra.
# Anglicismos y jerga de WhatsApp que se escriben en mayúsculas después de la marca ('Huawei ASAP', 'Huawei HELP').
_CHAT_WORDS = frozenset("""
asap plis pliss pls plz please help reset loop boot flash full stock model urgent sorry thanks check
brick bricked test bulk grax brother modem router dead lost back pack sold scrap junk best fast send list plus
""".split())
_SYLLABLE_ONSETS = {"pr", "pl", "br", "bl", "fr", "fl", "gr", "gl", "cr", "cl", "dr", "tr", "tl", "ch", "ll", "rr"}
_SYLLABLE_CODAS = {"", "n", "s", "r", "l", "m", "b", "c", "d", "p", "x", "g", "z", "ns", "bs", "rs", "ds"}
_WORD_FINALS = set("snrldzxjy")
# Ronda 6 (B1-02): grupos de consonantes del inglés, para no tomar como sigla de tarjeta una palabra en inglés de 5 o
# más letras ('Huawei BRICK', 'STOCKS', 'ROUTERS', 'MODEMS', 'BROTHER'). Las siglas reales no se pronuncian así
# ('GTGOG', 'GTGHG', 'PRWGS').
_EN_ONSETS = _SYLLABLE_ONSETS | {"sc", "sk", "sl", "sm", "sn", "sp", "st", "sw", "th", "sh", "wh", "tw", "qu", "kn", "wr",
                                 "str", "spr", "spl", "scr", "thr", "shr", "squ"}
_EN_CODAS = _SYLLABLE_CODAS | {"ck", "cks", "st", "sts", "sk", "nk", "nks", "nd", "nds", "nt", "nts", "ld", "lk", "lt",
                               "mp", "mps", "ng", "ngs", "rk", "rks", "rd", "rds", "rt", "rts", "ms", "ts", "ss", "ll",
                               "ff", "th", "sh", "ch", "ct", "ft", "pt", "lp", "rm", "rn", "rp", "rst", "ws", "ys", "t",
                               "k", "f", "v", "w", "h", "ks", "ps", "gs", "ls", "ns", "ds"}
# Entre dos vocales, el cierre de sílaba es más restringido ('bricked', 'brother'; no 'etgod').
_EN_MID_CODAS = _SYLLABLE_CODAS | {"ck", "st", "nd", "nt", "ng", "ct", "pt", "ft", "lt", "rt", "rk", "sk", "mp"}


def _english_like(word: str) -> bool:
    """¿La palabra (minúsculas, sin acentos) se pronuncia como una del inglés ('brick', 'stocks', 'routers',
    'brother')? Una sigla de tarjeta no ('gtgog', 'prwgs')."""
    runs = re.findall(r"[aeiouy]+|[^aeiouy]+", word)
    if not word.isalpha() or not any(r[0] in "aeiouy" for r in runs):
        return False
    for i, run in enumerate(runs):
        if run[0] in "aeiouy":
            continue
        if i == 0:
            ok = len(run) == 1 or run in _EN_ONSETS
        elif i == len(runs) - 1:
            ok = run in _EN_CODAS
        else:
            ok = any(run[:k] in _EN_MID_CODAS and (len(run) - k <= 1 or run[k:] in _EN_ONSETS)
                     for k in range(len(run) + 1))
        if not ok:
            return False
    return True


def _spanish_like(word: str) -> bool:
    """¿La palabra (minúsculas, sin acentos) se pronuncia como una del español? Vocales y consonantes alternan con
    grupos posibles ('mojadas', 'siempre', 'completa', 'nunca'); una sigla de tarjeta no ('gpbd', 'gtgo', 'etgo',
    'spua', 'eiud')."""
    runs = re.findall(r"[aeiou]+|[^aeiou]+", word)
    if not word.isalpha() or not any(r[0] in "aeiou" for r in runs):
        return False
    for i, run in enumerate(runs):
        if run[0] in "aeiou":
            if len(run) > 2:
                return False
            continue
        if i == 0:
            ok = len(run) == 1 or run in _SYLLABLE_ONSETS
        elif i == len(runs) - 1:
            ok = len(run) == 1 and run in _WORD_FINALS
        else:
            ok = any(run[:k] in _SYLLABLE_CODAS and (len(run) - k == 1 or run[k:] in _SYLLABLE_ONSETS)
                     for k in range(len(run)))
        if not ok:
            return False
    return True


def _upper_acronym_ok(raw: str) -> bool:
    """¿Una palabra en MAYÚSCULAS que sigue a una marca puede ser un modelo o tarjeta (Huawei GPBD, ZTE GTGO)? No si
    es una palabra común del español o un topónimo (TODOS, NUEVAS, ESTAN, PERO, PUEBLA, CHASIS). Además debe parecer
    sigla y no palabra, esté o no todo el mensaje en mayúsculas ('ONTs Huawei MOJADAS', 'Huawei SIEMPRE'): a lo más
    una vocal (GPBD, SCUN, GTGO, MPLA) o un grupo de letras que no se pronuncia en español (ETGO, SPUA)."""
    word = norm(raw)
    if word in COMMON_WORDS or word in _TOPONYM_WORDS or word in _CHAT_WORDS or re.search(r"(.)\1\1", word):
        return False  # 'Huawei URGEEE', 'Huawei ASAP', 'Huawei PLISSS': jerga de chat, no una tarjeta
    # Ronda 6 (B1-02): el plural de una de esas palabras tampoco ('STOCKS', 'ROUTERS', 'MODEMS'), ni una palabra en
    # inglés de 5 o más letras ('BRICK', 'BROTHER').
    if word.endswith("s") and (word[:-1] in _CHAT_WORDS or word[:-1] in COMMON_WORDS):
        return False
    if len(word) >= 5 and _english_like(word):
        return False
    return sum(c in "aeiou" for c in word) <= 1 or not _spanish_like(word)


def is_chat_jargon(raw: str) -> bool:
    """Ronda 7 (r6v-README-07): ¿la palabra es de la lista de jerga de chat ('BRICK', 'ROUTERS', 'STOCK', 'ASAP') y
    no una sigla de modelo? Solo la lista: una palabra en inglés que no está ('OPTIX', 'SCUNS') puede ser el nombre de
    una línea o de una tarjeta."""
    word = norm(raw)
    return word.isalpha() and (word in _CHAT_WORDS or (word.endswith("s") and word[:-1] in _CHAT_WORDS))


_MODEL_SUFFIX_WORDS = frozenset({"mini", "max", "pro", "plus", "ultra", "lite", "air", "q", "w"})
_TYPE_X_PAIR_RE = re.compile(r"(?<![a-z0-9])(?:onts?|onus?|olts?|stbs?|decos?|decodificador(?:es)?|equipos?|piezas?)"
                             r"[ \t]*+x\d", re.IGNORECASE)


def _x_multiplier(text: str, tokens: list[re.Match[str]], i: int) -> bool:
    """¿'x<n>' después del tipo es la cantidad de ese tipo ('ONT x20 y STB x30', 'ONT x20') y no un modelo? Ronda 7
    (r6v-Q2-09): no si le sigue un sufijo de modelo ('STB x96 mini') ni si la X va en mayúscula y la cantidad ya va
    antes del tipo ('20 STB X96') o es el único par tipo + X<n> del texto ('STB X96', 'decodificadores X96'). Con la
    x en minúscula y sin sufijo ('Tengo 30 ONT x10') se toma como cantidad: ante la duda, el bot pide el modelo."""
    if i + 1 < len(tokens) and norm(tokens[i + 1].group(0)) in _MODEL_SUFFIX_WORDS:
        return False
    if tokens[i].group(0)[0] == "x":
        return True
    if i >= 2 and re.fullmatch(r"\d[\d.,]*", tokens[i - 2].group(0)):
        return False
    return len(_TYPE_X_PAIR_RE.findall(text)) >= 2


def extract_model_tokens(text: str, known_codes: Iterable[str] = ()) -> list[str]:
    """Candidatos a modelo de equipo en un texto: tokens alfanuméricos con letras y dígitos (HG8245H, MA5800-X7,
    C320, AN5516-01) o siglas en MAYÚSCULAS de 4 a 8 letras que van justo después de una marca (Huawei GPBD). Una
    palabra en mayúsculas sola (QUIERO, PUEBLA) no es modelo, ni una palabra común o un topónimo después de la marca
    (ZTE TODOS, HUAWEI PUEBLA). Excluye códigos de campaña (los de known_codes, siempre), unidades (salvo junto a una
    marca: Calix 844G), números puros y siglas comunes del sector. Devuelve los tokens como aparecen, sin repetir."""
    found: list[str] = []
    seen: set[str] = set()
    text = text or ""
    known = _known_code_set(known_codes)
    spans = campaign_spans(text, known_codes)
    tokens = list(TOKEN_RE.finditer(text))
    for i, m in enumerate(tokens):
        if any(a <= m.start() < b for a, b in spans):
            continue
        raw = m.group(0)
        code = norm_code(raw)
        if len(code) < 3 or code in NON_MODEL_TOKENS or code in SECTOR_BRANDS:
            continue
        if code in known and _CAMPAIGN_SHAPE_RE.fullmatch(raw.replace("_", "-")):
            continue  # código de campaña de la KB escrito con otro separador
        if _MULTIPLIER_TOKEN_RE.match(code):
            continue  # '2mil', '10MIL': una cantidad (find_quantity la lee como 2000), nunca un modelo
        if (re.fullmatch(r"[xX]\d{1,6}", raw) and i > 0 and _QTY_UNIT_RE.fullmatch(norm(tokens[i - 1].group(0)))
                and _x_multiplier(text, tokens, i)):
            continue  # Ronda 6: 'ONT x20 y STB x30': la cantidad de ese tipo, no un modelo
        after_brand = _brand_at(tokens, i - 1)
        if _UNIT_RE.match(code) and not (after_brand and sum(c.isdigit() for c in code) >= 3):
            continue
        has_digit = any(c.isdigit() for c in code)
        has_alpha = any(c.isalpha() for c in code)
        is_upper_acronym = (raw.isalpha() and raw.isupper() and 4 <= len(raw) <= 8 and after_brand
                            and _upper_acronym_ok(raw))
        if (has_digit and has_alpha) or is_upper_acronym:
            if code not in seen:
                seen.add(code)
                found.append(raw)
    return found


def find_sector_brand(text: str) -> str | None:
    """Primera marca del sector mencionada (nombre como se escribe: 'V-SOL', 'TP-Link'), esté o no en la KB."""
    tokens = list(TOKEN_RE.finditer(text or ""))
    for i, m in enumerate(tokens):
        if i + 1 < len(tokens) and not (text[m.end():tokens[i + 1].start()].strip(" -")):
            pair = norm_code(m.group(0) + tokens[i + 1].group(0))
            if pair in SECTOR_BRANDS:
                return SECTOR_BRANDS[pair]
        code = norm_code(m.group(0))
        if code in SECTOR_BRANDS:
            return SECTOR_BRANDS[code]
    return None


def find_campaign_codes(text: str, known_codes: Iterable[str] = ()) -> list[str]:
    """Códigos de campaña con la forma OLT-01, ONT-02, STB-03 (acepta 'olt-01' y 'ONT_02'; no 'OLT 16'). Un código
    seguido de una unidad ('OLT-16 puertos') solo cuenta si está en known_codes (los códigos de la KB)."""
    out: list[str] = []
    for m in _campaign_matches(text, known_codes):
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
MX_CITIES.update({
    "apodaca": "Apodaca, Nuevo León", "san nicolas de los garza": "San Nicolás de los Garza, Nuevo León",
    "guadalupe nuevo leon": "Guadalupe, Nuevo León", "san pedro garza garcia": "San Pedro Garza García, Nuevo León",
    "tlaquepaque": "Tlaquepaque, Jalisco", "tonala jalisco": "Tonalá, Jalisco", "tlajomulco": "Tlajomulco, Jalisco",
    "nezahualcoyotl": "Nezahualcóyotl, Estado de México", "neza": "Nezahualcóyotl, Estado de México",
    "cuautitlan izcalli": "Cuautitlán Izcalli, Estado de México", "tecamac": "Tecámac, Estado de México",
    "chalco": "Chalco, Estado de México", "texcoco": "Texcoco, Estado de México", "metepec": "Metepec, Estado de México",
    "tehuacan": "Tehuacán, Puebla", "cholula": "Cholula, Puebla", "veracruz puerto": "Veracruz, Veracruz",
    "coatzacoalcos": "Coatzacoalcos, Veracruz", "cordoba veracruz": "Córdoba, Veracruz", "orizaba": "Orizaba, Veracruz",
    "poza rica": "Poza Rica, Veracruz", "reynosa": "Reynosa, Tamaulipas", "matamoros": "Matamoros, Tamaulipas",
    "nuevo laredo": "Nuevo Laredo, Tamaulipas", "tampico": "Tampico, Tamaulipas", "ciudad victoria": "Ciudad Victoria, Tamaulipas",
    "chihuahua capital": "Chihuahua, Chihuahua", "ciudad juarez": "Ciudad Juárez, Chihuahua",
    "ciudad obregon": "Ciudad Obregón, Sonora", "mazatlan": "Mazatlán, Sinaloa", "los mochis": "Los Mochis, Sinaloa",
    "ensenada": "Ensenada, Baja California", "la paz baja california sur": "La Paz, Baja California Sur",
    "los cabos": "Los Cabos, Baja California Sur", "playa del carmen": "Playa del Carmen, Quintana Roo",
    "chetumal": "Chetumal, Quintana Roo", "campeche capital": "Campeche, Campeche", "tepic": "Tepic, Nayarit",
    "uruapan": "Uruapan, Michoacán", "zamora": "Zamora, Michoacán", "salamanca": "Salamanca, Guanajuato",
    "tapachula": "Tapachula, Chiapas", "san cristobal de las casas": "San Cristóbal de las Casas, Chiapas",
    "puerto vallarta": "Puerto Vallarta, Jalisco", "manzanillo": "Manzanillo, Colima", "gomez palacio": "Gómez Palacio, Durango",
    "monclova": "Monclova, Coahuila", "piedras negras": "Piedras Negras, Coahuila", "tulancingo": "Tulancingo, Hidalgo",
    "san juan del rio": "San Juan del Río, Querétaro", "gdl": "Guadalajara, Jalisco", "mty": "Monterrey, Nuevo León",
})

# Alcaldías de la Ciudad de México: varias se llaman como estados o ciudades (Benito Juárez, Miguel Hidalgo,
# Venustiano Carranza) y no deben leerse como esos estados o ciudades.
CDMX_ALCALDIAS: dict[str, str] = {
    "benito juarez": "Benito Juárez", "miguel hidalgo": "Miguel Hidalgo", "venustiano carranza": "Venustiano Carranza",
    "gustavo a madero": "Gustavo A. Madero", "alvaro obregon": "Álvaro Obregón", "cuauhtemoc": "Cuauhtémoc",
    "coyoacan": "Coyoacán", "iztapalapa": "Iztapalapa", "azcapotzalco": "Azcapotzalco", "tlalpan": "Tlalpan",
    "xochimilco": "Xochimilco", "tlahuac": "Tláhuac", "iztacalco": "Iztacalco", "magdalena contreras": "Magdalena Contreras",
    "cuajimalpa": "Cuajimalpa", "milpa alta": "Milpa Alta",
}
for _k, _v in CDMX_ALCALDIAS.items():
    MX_CITIES[_k] = f"{_v}, Ciudad de México"

MX_STATES.update({"edo de mex": "Estado de México", "edo de mexico": "Estado de México", "edo mex": "Estado de México",
                  "edomex": "Estado de México", "estado de mex": "Estado de México", "mexico df": "Ciudad de México"})

# Abreviaturas de estado.
_STATE_ABBR = {"nl": "Nuevo León", "n l": "Nuevo León", "jal": "Jalisco", "qro": "Querétaro", "gto": "Guanajuato",
               "mich": "Michoacán", "slp": "San Luis Potosí", "qroo": "Quintana Roo", "q roo": "Quintana Roo",
               "yuc": "Yucatán", "chih": "Chihuahua", "coah": "Coahuila", "tamps": "Tamaulipas", "son": "Sonora",
               "sin": "Sinaloa", "ver": "Veracruz", "pue": "Puebla", "mor": "Morelos", "hgo": "Hidalgo", "gro": "Guerrero",
               "oax": "Oaxaca", "chis": "Chiapas", "tab": "Tabasco", "zac": "Zacatecas", "dgo": "Durango",
               "ags": "Aguascalientes", "bc": "Baja California", "nay": "Nayarit", "col": "Colima", "tlax": "Tlaxcala",
               "camp": "Campeche"}
# Abreviaturas que también son palabras del español ("son 30 piezas", "sin señal", "col. Roma", "a ver", "pues"):
# solo cuentan al final de la cláusula y justo después de un lugar ("Xalapa, Ver.", "Navojoa, Son", "Puebla, Pue.").
# Una coma sola no basta.
_WORD_ABBR = {"son", "sin", "col", "mor", "tab", "camp", "ver", "pue", "gro", "zac", "nay", "bc"}
# Otras abreviaturas ambiguas ("N L", "Q Roo"): cuentan después de una coma o de una ciudad.
_AMBIGUOUS_ABBR = {"n l", "q roo"}
_CLAUSE_END_RE = re.compile(r"\.?\s*(?:$|[,;:!?)\n])|\.\s")

# Calle, colonia, avenida...: el nombre que les sigue es una dirección, no un estado ("calle Morelos, Toluca").
_STREET_RE = re.compile(r"\b(?:calle|c|av|avenida|col|colonia|blvd|boulevard|bulevar|privada|priv|cerrada|andador|"
                        r"callejon|calzada|calz|fracc|fraccionamiento|barrio|bo|unidad|u hab|manzana|mz|lote|esquina|esq|"
                        r"entre|y)\s+$")
_LEAD_IN_RE = re.compile(
    r"^(?:.*[.;:!?\n])?\s*(?:(?:nosotros\s+)?(?:estamos|estoy|somos|soy|vivimos|radicamos|nos\s+ubicamos|me\s+ubico|"
    r"ubicad[oa]s?|la\s+empresa\s+esta|los\s+equipos\s+estan|estan|est[aá]n|esta|est[aá]|todo\s+esta)\s+(?:en|de)\s+|"
    r"(?:en|desde|de)\s+)?", re.I | re.S)
_PLACE_WORD = r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ][A-Za-zÁÉÍÓÚÜÑáéíóúüñ.']*"
_LETTER = "A-Za-zÁÉÍÓÚÜÑáéíóúüñ"
# Palabras que forman nombres de lugar aunque sean comunes ('Nuevo Laredo', 'Tres Valles', 'La Paz').
_PLACE_FORMING_WORDS = {"de", "del", "la", "las", "los", "el", "nuevo", "nueva", "nuevos", "nuevas", "buena", "buen"}
# Palabras que no son parte de un nombre de lugar: verbos, saludos, evasivas, deícticos ('aquí', 'por allá', 'en el
# norte'), tiempo ('mañana', 'al rato') y palabras del equipo.
NOT_PLACE_WORDS: frozenset[str] = frozenset(
    {"no", "si", "se", "creo", "pues", "bueno", "gracias", "hola", "ok", "este", "esta", "estamos", "estoy", "tenemos",
     "tengo", "quiero", "queremos", "son", "es", "las", "los", "mis", "equipos", "ont", "onts", "olt", "olts", "stb",
     "decos", "falla", "pero", "que", "y", "aqui", "alla", "aca", "ahi", "alli", "norte", "sur", "oriente", "poniente",
     "mismo", "misma", "jefe", "rato", "manana", "espera", "esperame", "confirmo", "aviso", "checo", "dejame", "deja",
     "luego", "despues", "ahorita", "digo", "sabe", "idea", "momento", "tantito", "pregunto", "reviso",
     # presentación de una persona ('Soy Luis de Telecable, Puebla'): lo que sigue es un nombre, no un lugar
     "soy", "somos", "llamo", "nombre", "habla", "escribe"}
    | (COMMON_WORDS - _PLACE_FORMING_WORDS - set(NUMBER_WORDS)))


def is_number_words(text: str) -> bool:
    """¿El texto es solo un número escrito con letra o con dígitos ('mil', 'cuarenta', 'dos mil', '300')? No es un
    nombre de lugar ni una falla."""
    words = re.findall(r"[a-z0-9]+", norm(text))
    return bool(words) and all(w.isdigit() or w in NUMBER_WORDS or w == "y" for w in words) and words[-1] != "y"


# Palabras de los nombres de estados y ciudades de la lista: no son modelos aunque vayan en mayúsculas tras una marca.
_TOPONYM_WORDS = {w for k in (*MX_STATES, *MX_CITIES) for w in k.split() if len(w) >= 4}

# 'estamos en', 'los equipos están en', 'nos ubicamos en': la ubicación del cliente. Gana sobre 'las compramos en'.
_ANCHOR_BEFORE_RE = re.compile(
    r"\b(?:estamos|estoy|vivimos|radicamos|nos\s+ubicamos|me\s+ubico|nos\s+encontramos|me\s+encuentro|ubicad[oa]s?|"
    r"estan|esta|somos|soy|trabajamos|operamos|(?:la\s+)?(?:empresa|oficina|sucursal|bodega)\s+esta)\s+"
    r"(?:en|de|desde)\s+(?:la\s+ciudad\s+de\s+|el\s+estado\s+de\s+)?$")
_PURCHASE_BEFORE_RE = re.compile(r"\b(?:compr\w*|adquiri\w*|vendieron|trajimos|traje|pedimos|importamos)\s+"
                                 r"(?:en|de|desde)\s+$")
# 'los equipos están en', 'las tenemos en': dónde están los equipos, que es lo que pregunta el bot. Gana sobre
# 'estamos en' ('Estamos en CDMX, pero los equipos están en Toluca').
_EQUIPMENT_ANCHOR_RE = re.compile(
    r"\b(?:(?:y\s+(?:los|las)\s+)?(?:equipos|aparatos|onts?|onus?|olts?|stbs?|decos|decodificadores|tarjetas|piezas|"
    r"unidades)\s+(?:estan|se\s+encuentran|se\s+ubican)|y\s+(?:los|las)\s+(?:equipos|aparatos|onts?|olts?|stbs?|decos)|"
    r"(?:los|las)\s+(?:tenemos|tengo))\s+(?:en|desde)\s+(?:la\s+ciudad\s+de\s+|el\s+estado\s+de\s+)?$")
# Presentación de una persona ('soy Juan Hidalgo', 'me llamo Laura León', 'le escribe el Ing. Morelos', 'Atte. Lic.
# Juárez'): el apellido no es una ubicación. Va seguida de hasta 3 nombres que no son palabras comunes; 'soy de
# Hidalgo' sí es una ubicación.
_PERSON_TITLE = (r"(?:ing|inge|ingeniero|ingeniera|lic|licenciado|licenciada|sr|sra|srta|senor|senora|senorita|don|dona|"
                 r"dr|dra|doctor|doctora|arq|mtro|mtra|profe|profesor|profesora|tecnico|tecnica|jefe|jefa|companero|"
                 r"companera|encargado|encargada|gerente|contador|contadora)")
_PERSON_INTRO_RE = re.compile(
    r"\b(?:soy|somos|me\s+llamo|mi\s+nombre\s+es|habla|le\s+escribe|les\s+escribe|te\s+escribe|le\s+saluda|"
    rf"les\s+saluda|atte|atentamente)\s+(?:(?:el|la)\s+)?(?:{_PERSON_TITLE}\s+)?((?:[a-z]{{2,}}\s+){{0,3}})$")
_PERSON_TITLE_RE = re.compile(rf"(?<![a-z0-9]){_PERSON_TITLE}\s+((?:[a-z]{{2,}}\s+){{0,3}})$")
# Firma al final del mensaje ('Saludos, Juan Hidalgo', 'Muchas gracias, Laura León', 'Quedo atento. Ing. Pedro
# Guerrero'): con al menos un nombre antes del apellido ('Gracias, Puebla' sigue siendo Puebla).
# Ronda 6 (B1-03): más cierres frecuentes ('Gracias de antemano', 'Espero su respuesta', 'Quedo a la espera', 'Gracias
# por su atención', 'Excelente día', 'Bendiciones'). 'Buen día' al inicio del mensaje es un saludo y no cuenta (ver
# _after_person_intro): solo como cierre, después de otra cosa.
_SIGN_OFF = (
    r"(?:saludos(?:\s+cordiales)?|un\s+saludo|(?:muchas\s+|mil\s+)?gracias(?:\s+de\s+antemano|\s+por\s+"
    r"(?:su|tu|la)\s+(?:atencion|ayuda|apoyo|tiempo|respuesta|informacion))?|"
    r"quedo\s+(?:atent[oa]|a\s+la\s+espera|en\s+espera|pendiente)(?:\s+(?:a|de)\s+(?:sus?|tus?)\s+(?:respuesta|"
    r"comentarios|ordenes|noticias))?|quedo\s+a\s+(?:sus|tus)\s+ordenes|espero\s+(?:su|tu)\s+(?:pronta\s+)?"
    r"(?:respuesta|comentarios)|(?:que\s+tengas?\s+)?(?:un\s+)?(?:excelente|bonito|lindo|feliz)\s+dia|"
    r"que\s+tengas?\s+(?:un\s+)?buen\s+dia|buen\s+dia|bendiciones|cordialmente)")
_SIGN_OFF_RE = re.compile(rf"\b{_SIGN_OFF}\s+(?:(?:el|la)\s+)?(?:{_PERSON_TITLE}\s+)?((?:[a-z]{{2,}}\s+){{1,3}})$")
# Ronda 6 (B1#17): un título de persona o un cierre justo antes de un nombre ('Lic. Ana Gómez, Puebla', 'Saludos, Ing.
# Pedro Ruiz, Jalisco', 'Saludos, Pedro Ruiz, Jalisco'): el nombre no es una ciudad no listada.
_NAME_CUE_BEFORE_RE = re.compile(rf"(?<![a-z0-9])(?:(?P<title>{_PERSON_TITLE}|atte|atentamente)|{_SIGN_OFF})\s*$")
_SALUTE_CUE_RE = re.compile(r"(?:saludos(?:\s+cordiales)?|un\s+saludo|cordialmente)\s*$")  # Ronda 7 (r6v-Q2-08)
# Ronda 7 (r6v-Q2-08): nombres de pila frecuentes. Tras un cierre, 'Gracias, Juan Pérez, Jalisco' sigue siendo una
# firma; 'Gracias, Río Bravo, Tamaulipas' no. 'Lázaro' no está: 'Lázaro Cárdenas' es, ante todo, un municipio.
_GIVEN_NAMES = frozenset("""
juan jose maria pedro luis carlos jorge miguel francisco antonio jesus alejandro fernando roberto ricardo eduardo
javier sergio manuel rafael daniel david mario raul arturo alberto hector oscar victor gerardo enrique guillermo
alfredo martin ramon ruben salvador andres pablo diego jaime ernesto rodrigo gabriel hugo adrian ivan armando cesar
marco marcos alfonso emilio felipe ignacio joaquin julio omar rogelio saul tomas laura ana patricia guadalupe rosa
carmen elena sofia lucia claudia veronica adriana monica gabriela alejandra leticia silvia teresa margarita martha
marta sandra norma karla diana paola andrea fernanda daniela mariana valeria beatriz cristina erika jessica liliana
lorena maribel miriam nancy rocio susana yolanda irma isabel josefina juana
""".split())


def _greeting_at_start(t: str, m: re.Match[str]) -> bool:
    """Ronda 6: ¿el cierre `m` (sobre el texto normalizado t) es 'Buen día' al inicio del mensaje? Entonces es un
    saludo ('Buen día, Atlixco Puebla'), no un cierre."""
    return m.group(0).startswith("buen") and not re.search(r"[a-z0-9]", re.sub(r"\bhola\b", " ", t[:m.start()]))


_SIGN_OFF_START_RE = re.compile(rf"{_SIGN_OFF}\b")


def starts_with_sign_off(text: str) -> bool:
    """Ronda 6 (B1-03): ¿el texto empieza con un cierre ('Excelente día, Pedro Guerrero', 'Espero su respuesta, Laura
    León', 'Quedo a la espera. Juan Hidalgo')? Lo que sigue es una firma, no una ciudad. 'Buen día' al inicio es un
    saludo ('Buen día, en Tehuacán')."""
    t = re.sub(r"^[^a-z0-9]+", "", norm(text or ""))
    m = _SIGN_OFF_START_RE.match(t)
    return bool(m) and not m.group(0).startswith("buen")


def _after_person_intro(t: str, start: int, text: str | None = None) -> bool:
    """¿El lugar en t[start:] es el apellido de quien se presenta ('soy Juan Hidalgo', 'me llamo Carlos Guerrero',
    'le escribe el Ing. Morelos', 'Atte. Lic. Juárez') o firma ('Saludos, Juan Hidalgo')? Entre la presentación y el
    lugar solo puede haber nombres (palabras que no son comunes ni lugares): 'soy de Hidalgo' y 'soy encargado de
    compras en León' no cuentan. Con el texto original (text, misma longitud que t), el nombre no cruza una coma, un
    punto ni un salto de línea: en 'Me llamo Pedro, Toluca' y 'Soy Juan Pérez, Monterrey' el lugar es la ubicación."""
    # Ronda 4 (R): la búsqueda anclada en $ se hace solo sobre las últimas palabras (_tail_start), con índices del
    # texto completo para que m.start(1) sirva también en `text`.
    pos = _tail_start(t, start)
    m = _PERSON_INTRO_RE.search(t, pos, start) or _PERSON_TITLE_RE.search(t, pos, start)
    if not m:
        m = _SIGN_OFF_RE.search(t, pos, start)
        # Ronda 6: con dos cierres ('Gracias, saludos. Laura León') cuenta el que va justo antes del nombre.
        while m and text is not None and re.search(r"[,.;:!?\n]", text[m.start(1):start]):
            m = _SIGN_OFF_RE.search(t, m.start(1), start)
        if m and _greeting_at_start(t, m):
            m = None
    if not m:
        return False
    if text is not None and re.search(r"[,.;:!?\n]", text[m.start(1):start]):
        return False
    return all(w not in COMMON_WORDS and w not in NOT_PLACE_WORDS and w not in _PLACE_KEYS for w in m.group(1).split())


# Nombres de lugar que en México son, ante todo, nombres de calle (próceres y fechas patrias).
_STREET_NAMES = frozenset("""
hidalgo morelos guerrero juarez zaragoza allende madero obregon carranza victoria bravo galeana matamoros aldama
abasolo iturbide comonfort escobedo zapata independencia reforma insurgentes revolucion constitucion
""".split())
_STREET_WORDS = frozenset("calle av avenida blvd bulevar boulevard calz calzada privada priv cerrada prol prolongacion "
                          "andador paseo".split())


def _house_number_after(text: str, t: str, end: int) -> bool:
    """¿Al nombre text[:end] le sigue un número de casa ('Morelos 45, Toluca', 'Morelos 45 Toluca', 'Juárez 120 col.
    Centro, Puebla', 'Hidalgo #200, Pachuca', 'Juárez No. 120, Puebla', 'Morelos Núm. 45, Toluca') y después la
    ciudad o el estado, o nada más ('Estamos en Morelos 45': una dirección sin ciudad)? Entonces es una calle, no el
    estado ni la ciudad. No cuentan un código postal (5 dígitos), un número después de una coma ('Hidalgo, 200') ni un
    número seguido de otra cosa que no sea la dirección ('Puebla 30 ONTs', 'Monterrey 50 y Puebla 30')."""
    # Ronda 6 (B1-03): también 'Nº 120' y 'N° 120'.
    m = re.match(r"[ \t]*(?:#|no\.?|n[º°]\.?|n[uú]m\.?|n[uú]mero)?[ \t]*\d{1,4}[A-Za-z]?(?![\d.,'’]?\d)", text[end:], re.I)
    if not m:
        return False
    stop = end + m.end()
    name = re.search(rf"(?:([{_LETTER}]+)\.?\s+)?([{_LETTER}]+)$", text[:end])
    if re.fullmatch(r"\s*[.!]*\s*", text[stop:]):
        # 'Estamos en Morelos 45': calle con nombre de prócer y número, sin ciudad. 'Estamos en Puebla 40' y 'Ciudad
        # Juárez 120' no.
        prev = name.group(1) if name else None
        return bool(name) and norm(name.group(2)) in _STREET_NAMES and (
            not prev or not prev[0].isupper() or norm(prev) in _STREET_WORDS)
    if re.match(r"\s*(?:[,;]|\.\s|(?:col|colonia|int|interior|depto|esq|esquina|entre|centro|fracc)\b)", text[stop:],
                re.I):
        return any(kind != "abbr" and rx.search(t, stop) for _, kind, _, rx in _LOCATION_KEYS)
    # Sin coma: 'Morelos 45 Toluca', 'Hidalgo 200 Puebla': la ciudad o el estado sigue justo después del número.
    gap = re.match(r"[ \t]+", text[stop:])
    return bool(gap) and any(kind != "abbr" and rx.match(t, stop + gap.end()) for _, kind, _, rx in _LOCATION_KEYS)


def _positional_norm(text: str) -> str:
    """Como norm(), pero conserva la longitud: cada carácter del original queda en la misma posición (minúscula, sin
    acento; lo que no es letra o dígito se vuelve espacio). Permite ubicar en el original lo que se encontró."""
    out = []
    for c in text or "":
        b = strip_accents(c).lower()
        out.append(b if len(b) == 1 and (b.isascii() and b.isalnum()) else " ")
    return "".join(out)


def _key_re(key: str) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z0-9])" + r"\s+".join(map(re.escape, key.split())) + r"(?![a-z0-9])")


_LOCATION_KEYS: list[tuple[str, str, str, re.Pattern[str]]] = []  # (clave, tipo, valor, regex)
for _k, _v in MX_STATES.items():
    _LOCATION_KEYS.append((_k, "state", _v, _key_re(_k)))
for _k, _v in MX_CITIES.items():
    _LOCATION_KEYS.append((_k, "city", _v, _key_re(_k)))
for _k, _v in _STATE_ABBR.items():
    _LOCATION_KEYS.append((_k, "abbr", _v, _key_re(_k)))


def _unlisted_place_before(text: str, end: int) -> str | None:
    """Nombre de lugar escrito por el cliente justo antes de ', <estado>' ('Tlaquepaque, Jalisco'). None si lo que
    precede no parece un topónimo (calle o colonia, verbos, saludos, deícticos, números) o si es el pedazo final de un
    token con dígitos (la 'H' de 'HG8245H, son 50')."""
    before = text[:end]
    m = re.search(rf"(?<![{_LETTER}0-9])(" + _PLACE_WORD + r"(?:\s+" + _PLACE_WORD + r"){0,4})\s*,\s*$", before)
    if not m:
        return None
    phrase = m.group(1)
    lead = _LEAD_IN_RE.match(phrase)
    if lead:
        # 'col. Centro, Puebla': el punto de 'col.' no es fin de oración; lo que sigue es una colonia.
        if _STREET_RE.search(_positional_norm(phrase[:lead.end()]).rstrip() + " "):
            return None
        phrase = phrase[lead.end():]
    words = phrase.split()
    if not words or len(words) > 4:
        return None
    # Ronda 6 (B1#17): 'Lic. Ana Gómez, Puebla' o 'Saludos, Pedro Ruiz, Jalisco': es el nombre de quien escribe. Tras
    # un cierre solo cuenta un nombre de persona (dos o más palabras con mayúscula, sin 'San', 'La', 'del'...); tras
    # un título, cualquiera.
    prefix = _positional_norm(before[:m.start(1) + (lead.end() if lead else 0)]).rstrip()
    cue = _NAME_CUE_BEFORE_RE.search(prefix, _tail_start(prefix, len(prefix)))
    # Ronda 7 (r6v-Q2-08): antes de ', <estado>', solo un saludo de despedida ('Saludos, Pedro Ruiz, Jalisco') anuncia
    # un nombre; un agradecimiento o una espera ('Gracias, Lázaro Cárdenas, Michoacán', 'Quedo atento, Río Bravo,
    # Tamaulipas') no, ni un cierre que termina su oración ('Saludos. Tierra Blanca, Veracruz'). Un nombre de pila
    # frecuente sí es firma tras cualquier cierre ('Gracias, Juan Pérez, Jalisco'). Ronda 8 (r7v-q2-ubic-03): también
    # un nombre fuera de esa lista con apellido terminado en -ez, -az, -iz u -oz ('Gracias, Gustavo Pérez, Jalisco',
    # 'Quedo atento, Leonardo Díaz, Nuevo León', 'Gracias, Karina Ruiz, Puebla').
    surname = len(words) >= 2 and bool(re.search(r"(?:ez|az|iz|oz)$", norm(words[-1])))
    if cue and not cue.group("title") and norm(words[0]) not in _GIVEN_NAMES and not surname and (
            re.search(r"[.!;\n]", before[cue.end():m.start(1) + (lead.end() if lead else 0)])
            or not _SALUTE_CUE_RE.search(cue.group(0))):
        cue = None
    if cue and (cue.group("title") or (
            len(words) >= 2 and all(w[:1].isupper() and norm(w) not in _PLACE_FORMING_WORDS
                                    and norm(w) not in ("san", "santa", "santo", "villa", "ciudad", "puerto")
                                    for w in words)
            and not _greeting_at_start(prefix, cue))):
        return None
    if _STREET_RE.search(_positional_norm(" ".join(words[:1])) + " "):
        return None
    if any(norm(w).strip(".'") in NOT_PLACE_WORDS for w in words) or is_number_words(phrase):
        return None
    return " ".join(words).strip(" .")


_Hit = tuple[int, int, str, str]  # (inicio, fin, tipo: state|city|toponym, valor)


def _word_abbr_ok(text: str, t: str, key: str, start: int, end: int, hits: list[_Hit]) -> bool:
    """¿'Ver', 'Pue', 'Son', 'Col'... es aquí la abreviatura del estado? Solo al final de la cláusula ('Xalapa, Ver.',
    no 'ver si me ayudas' ni ', son 50 piezas') y justo después de una ciudad, un estado o un lugar seguido de coma
    ('Navojoa, Son'). 'col.' seguida de un nombre es una colonia ('col. Roma')."""
    rest = text[end:]
    if not _CLAUSE_END_RE.match(rest):
        return False
    if key == "col" and re.match(rf"\.?\s+[{_LETTER}]", rest):
        return False
    if any(h[1] <= start and not t[h[1]:start].strip() for h in hits):
        return True
    return _unlisted_place_before(text, start) is not None


def _toponym_word_before(text: str, start: int, hits: list[_Hit]) -> int | None:
    """Inicio de la palabra que va justo antes de text[start:] (solo un espacio, sin coma) si puede ser parte de un
    topónimo ('Puerto' en 'Puerto Morelos', 'Ciudad' en 'Ciudad Hidalgo'): una palabra de letras que no es común
    ('en', 'estamos', 'hola'), ni marca, ni sigla del sector, ni parte de otra ubicación ('Monterrey Nuevo León')."""
    m = re.search(rf"(?<![{_LETTER}0-9])([{_LETTER}]{{2,}}) $", text[:start])
    if not m:
        return None
    word = m.group(1)
    w = norm(word)
    code = norm_code(word)
    # Ronda 6: un verbo en primera persona del plural ('Atendemos Hidalgo', 'Cubrimos Guerrero') no es un topónimo.
    if (w in COMMON_WORDS or w in NOT_PLACE_WORDS or code in SECTOR_BRANDS or code in NON_MODEL_TOKENS
            or re.search(r"(?:amos|emos|imos)$", w) or any(h[0] <= m.start(1) < h[1] for h in hits)):
        return None
    return m.start(1)


# Estados con nombre de prócer, que también forman nombres de municipios ('Puerto Morelos', 'Dolores Hidalgo',
# 'Villa Guerrero'): una palabra de lugar antes del nombre lo vuelve parte de ese otro topónimo.
_HERO_STATES = {"Hidalgo", "Morelos", "Guerrero"}
# Ronda 6 (B1#16): municipios que se llaman como un estado de prócer y el estado donde están. Sin coma ('Hidalgo
# Michoacán') solo cuentan estos pares; 'Morelos Guerrero' o 'Hidalgo Puebla' son dos estados, no un municipio.
_HERO_MUNICIPALITIES = {
    "Hidalgo": {"Coahuila", "Durango", "Michoacán", "Nuevo León", "Tamaulipas"},
    "Guerrero": {"Chihuahua", "Coahuila", "Tamaulipas"},
    "Morelos": {"Chihuahua", "Coahuila", "Estado de México", "Michoacán", "Zacatecas"},
}


def _state_toponym_span(text: str, start: int, end: int, hits: list[_Hit]) -> tuple[int, int] | None:
    """Si el estado text[start:end] es parte del nombre de otro lugar, el tramo de ese nombre: 'Hidalgo del Parral',
    'Oaxaca de Juárez' (estado + de/del + nombre) o 'Puerto Morelos', 'Ciudad Hidalgo' (palabra de lugar + Hidalgo,
    Morelos o Guerrero). Cuenta si la palabra vecina va con mayúscula o si al nombre le sigue ', <otro estado>'
    ('hidalgo del parral, chihuahua')."""
    def state_follows(pos: int) -> bool:
        m = re.match(r"\s*,\s*", text[pos:])
        return bool(m) and any(h[0] == pos + m.end() and h[2] in ("state", "abbr") for h in hits)

    after = re.match(rf"\s+(?:de|del)(?:\s+(?:la|las|los|el))?\s+([{_LETTER}]+)", text[end:])
    if after:
        stop = end + after.end()
        if after.group(1)[0].isupper() or state_follows(stop):
            return start, stop
    if MX_STATES.get(norm(text[start:end])) not in _HERO_STATES:
        return None
    before = _toponym_word_before(text, start, hits)
    if before is not None and (text[before].isupper() or state_follows(end)):
        return before, end
    return None


def _location_hits(text: str, t: str) -> list[_Hit]:
    raw: list[_Hit] = []
    for key, kind, value, rx in _LOCATION_KEYS:
        for m in rx.finditer(t):
            if _STREET_RE.search(t, _tail_start(t, m.start()), m.start()):
                continue
            if kind != "abbr" and (_house_number_after(text, t, m.end()) or _after_person_intro(t, m.start(), text)):
                continue  # 'Morelos 45, Toluca' (calle) o 'soy Juan Hidalgo' (apellido)
            if kind == "abbr" and key in _WORD_ABBR and not _word_abbr_ok(text, t, key, m.start(), m.end(), raw):
                continue
            if kind == "abbr" and key in _AMBIGUOUS_ABBR:
                prev = text[:m.start()].rstrip()
                prev_is_city = any(h[1] <= m.start() and h[2] == "city" and not t[h[1]:m.start()].strip()
                                   for h in raw)
                if not (prev.endswith(",") or prev_is_city):
                    continue
            raw.append((m.start(), m.end(), "abbr" if kind == "abbr" else kind, value))
    # La coincidencia más larga gana; las que quedan dentro de otra se descartan.
    raw.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    chosen: list[_Hit] = []
    for h in raw:
        if all(h[1] <= c[0] or h[0] >= c[1] for c in chosen):
            chosen.append(h)
    chosen.sort()
    # Un estado que es parte de otro nombre ('Hidalgo del Parral') se vuelve un topónimo escrito por el cliente; lo
    # que quede dentro de ese nombre ('Juárez' en 'Oaxaca de Juárez') tampoco cuenta por separado.
    out: list[_Hit] = []
    removed: list[tuple[int, int]] = []
    for h in chosen:
        if any(a <= h[0] < b for a, b in removed):
            continue
        span = _state_toponym_span(text, h[0], h[1], chosen) if h[2] == "state" else None
        if span:
            out = [o for o in out if not (span[0] <= o[0] < span[1])]
            removed.append(span)
            out.append((span[0], span[1], "toponym", text[span[0]:span[1]].strip()))
        else:
            out.append((h[0], h[1], "state" if h[2] == "abbr" else h[2], h[3]))
    return sorted(out)


def _primary_hit(t: str, hits: list[_Hit]) -> int:
    """La ubicación del cliente: la precedida de 'los equipos están en' (lo que pregunta el bot), luego la precedida
    de 'estamos en' (o similar); si no hay, la primera que no es donde compró los equipos ('las compramos en
    Monterrey'); si no, la primera."""
    for i, h in enumerate(hits):
        if _EQUIPMENT_ANCHOR_RE.search(t, _tail_start(t, h[0]), h[0]):
            return i
    for i, h in enumerate(hits):
        if _ANCHOR_BEFORE_RE.search(t, _tail_start(t, h[0]), h[0]):
            return i
    for i, h in enumerate(hits):
        if not _PURCHASE_BEFORE_RE.search(t, _tail_start(t, h[0]), h[0]):
            return i
    return 0


def _location_list_follows(text: str, t: str, pos: int) -> bool:
    """¿Después de text[:pos] sigue otro estado o ciudad de una lista (', Veracruz', ' y Veracruz')?"""
    m = re.match(r"\s*(?:,\s*(?:y\s+|e\s+)?|\s(?:y|e)\s+)", text[pos:], re.I)
    return bool(m) and any(kind != "abbr" and rx.match(t, pos + m.end()) for _, kind, _, rx in _LOCATION_KEYS)


def find_location(text: str) -> str | None:
    """Devuelve 'Ciudad, Estado' o 'Estado' si el texto menciona una ciudad o un estado de México.

    Da prioridad a la clave más larga ('nuevo leon' antes que 'leon', 'benito juarez' antes que 'juarez') y a la
    ubicación precedida de 'estamos en' sobre la de 'las compramos en'; ignora nombres precedidos de calle, colonia o
    avenida y abreviaturas que son palabras comunes fuera de su lugar (', son 30 piezas', 'sin señal', 'a ver').
    Combina ciudad y estado solo si la ciudad pertenece a ese estado; si el cliente escribe otro estado ('Juárez,
    Nuevo León', 'Cuauhtémoc, Chihuahua'), conserva lo que escribió. Un estado que es parte de otro nombre ('Hidalgo
    del Parral', 'Puerto Morelos') no cuenta como el estado, y se conserva el nombre de una ciudad no listada."""
    t = _positional_norm(text)
    hits = _location_hits(text, t)
    if not hits:
        return None
    idx = _primary_hit(t, hits)
    start, end, kind, value = hits[idx]
    nxt = hits[idx + 1] if idx + 1 < len(hits) and not t[end:hits[idx + 1][0]].strip() else None
    if kind == "toponym":
        return f"{value}, {nxt[3]}" if nxt and nxt[2] == "state" else value
    if kind == "city":
        city, city_state = value.split(", ", 1)
        if nxt and nxt[2] == "state" and nxt[3] != city_state:
            # Ciudad homónima en otro estado ('Juárez, Nuevo León'): lo que escribió el cliente, con su estado.
            written = _unlisted_place_before(text, nxt[0]) or text[start:end].strip()
            return f"{written}, {nxt[3]}"
        return f"{city}, {city_state}"
    state = value
    # 'Puebla, Puebla' o 'Querétaro, Qro.': ciudad capital con el mismo nombre que el estado.
    if nxt and nxt[3] == state:
        return f"{state}, {state}"
    # 'Hidalgo, Michoacán', 'Guerrero, Coahuila': municipio con nombre de estado, en el estado que escribió el cliente
    # (como con una ciudad homónima). Sin coma solo con un estado de nombre de prócer y un estado donde hay un
    # municipio con ese nombre ('Hidalgo Michoacán', 'Guerrero Coahuila'; Ronda 6: 'Morelos Guerrero' no). No si es
    # una lista de estados ('Puebla, Tlaxcala y Veracruz').
    gap = text[end:nxt[0]] if nxt else ""
    if (nxt and nxt[2] == "state" and (re.match(r"\s*,\s*$", gap) or (re.fullmatch(r"[ \t]+", gap)
                                                                       and nxt[3] in _HERO_MUNICIPALITIES.get(state, ())))
            and not _location_list_follows(text, t, nxt[1])):
        return f"{text[start:end].strip()}, {nxt[3]}"
    # ¿Menciona una ciudad de ese estado? ('Jalisco, Guadalajara' es raro, pero se respeta.)
    for i, c in enumerate(hits):
        if i != idx and c[2] == "city" and c[3].endswith(f", {state}"):
            return c[3]
    # Ronda 6 (B2-18): ¿una ciudad de ese estado con una letra de más, de menos o cambiada? ('monterey nl', 'guadalajra
    # jal', 'Monterey, Nuevo León')
    city = _misspelled_city_before(text, start, state)
    if city:
        return city
    # ¿Hay una ciudad no listada escrita justo antes del estado? ('Tlaquepaque, Jalisco')
    place = _unlisted_place_before(text, start)
    return f"{place}, {state}" if place else state


def _one_edit(a: str, b: str) -> bool:
    """¿a y b difieren en exactamente una letra (de más, de menos, cambiada o dos vecinas intercambiadas)?"""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    i = next((k for k in range(len(short)) if short[k] != long_[k]), len(short))
    return short[i:] == long_[i + 1:]


# Ciudades de una sola palabra por estado, para corregir una errata ('monterey' -> Monterrey).
_ONE_WORD_CITIES: dict[str, list[tuple[str, str]]] = {}
for _k, _v in MX_CITIES.items():
    if " " not in _k and len(_k) >= 5:
        _ONE_WORD_CITIES.setdefault(_v.split(", ", 1)[1], []).append((_k, _v))
# Ronda 7 (README-08): también las capitales que se llaman como su estado ('Pueblaa Puebla' -> 'Puebla, Puebla',
# 'Oaxacaa, Oaxaca'), que no están en MX_CITIES. 'pueblo' o 'colina' son palabras, no erratas de la capital.
for _k in ("aguascalientes", "campeche", "chihuahua", "colima", "durango", "oaxaca", "puebla", "queretaro", "tlaxcala",
           "zacatecas"):
    _ONE_WORD_CITIES.setdefault(MX_STATES[_k], []).append((_k, f"{MX_STATES[_k]}, {MX_STATES[_k]}"))
_NOT_CAPITAL_TYPOS = frozenset({"pueblo", "pueblos", "colina", "colinas", "durazno"})


def _misspelled_city_before(text: str, start: int, state: str) -> str | None:
    """Ronda 6: la ciudad de la lista, del mismo estado, que el cliente escribió con una errata justo antes del estado
    ('monterey nl' -> 'Monterrey, Nuevo León'). Solo palabras de 5 letras o más que no son comunes ni otro lugar."""
    m = re.search(rf"(?<![{_LETTER}0-9])([{_LETTER}]{{5,}})[ \t]*,?[ \t]*$", text[:start])
    if not m:
        return None
    word = norm(m.group(1))
    if word in COMMON_WORDS or word in NOT_PLACE_WORDS or word in _PLACE_KEYS or word in _NOT_CAPITAL_TYPOS:
        return None
    found = {v for k, v in _ONE_WORD_CITIES.get(state, ()) if _one_edit(word, k)}
    return found.pop() if len(found) == 1 else None


# --------------------------------------------------------------------------------------------------------------
# Cantidades
# --------------------------------------------------------------------------------------------------------------

_QTY_UNITS = (r"(?:pzs?|pzas?|pcs|piezas?|unidades?|uds?|unids?|equipos?|onts?|onus?|olts?|stbs?|tarjetas?|"
              r"decodificador(?:es)?|decos?|receptor(?:es)?|routers?|m[oó]dems?|cajas?|chasis|fuentes?|aparatos?|cpes?|"
              r"set\s+top\s+box(?:es)?)")
_QTY_UNIT_RE = re.compile(rf"{_QTY_UNITS}\b")
_GLUED_UNIT_RE = re.compile(r"(?:pzs?|pzas?|pcs|uds?|unids?|u)\b")
# Entre el número y la unidad solo se admite 'de' y adjetivos o marcas comunes ("200 ONTs", "50 equipos dañados",
# "40 Huawei HG8245H" no, "40 decodificadores", "30 de esas tarjetas" no). Así "Desde 2023 las ONTs" o "El puerto 1
# de las ONTs" no son cantidades. (El texto ya viene normalizado: 'dañadas' -> 'danadas'.)
_QTY_FILLER = (r"(?:de\s+)?(?:(?:da[nñ]ad[oa]s|usad[oa]s|viej[oa]s|descompuest[oa]s|averiad[oa]s|mal[oa]s|nuev[oa]s|"
               r"huawei|zte|fiberhome|nokia|vsol|v\s+sol|tp\s+link)\s+)?")
_LOT_RE = re.compile(r"\blotes?\s+de\s+$")
# Palabras tras las que un número no es una cantidad: puertos, ranuras, modelos, años, folios, direcciones, teléfonos...
_NOT_QTY_BEFORE_RE = re.compile(
    r"\b(?:puertos?|slots?|ranuras?|tarjetas?\s+(?:numero|no|#)?|bahias?|modelo|modelos|version|v|serie|no|numero|num|"
    r"#|folio|codigo|cp|calle|av|avenida|ext|int|tel|tels|telefono|cel|celular|movil|whatsapp|whats|wsp|desde|del|"
    r"en\s+el|ano|anos|año|años|el\s+puerto|sur|norte|oriente|poniente|ote|pte|mz|manzana|depto|departamento|piso|"
    r"km|codigo\s+postal|c\.\s?p|factura|pedido|orden|ticket|guia|rastreo|dia|a\s+las?)\s*$"
    r"|(?<![a-z0-9])(?:#|\$|n[°º]|(?:no|num|av|ext|int|tel|cel|depto|mz|ote|pte|km|c\.?\s?p)\.)\s*$")
# Lo que sigue a un número que no es una cantidad: puertos, voltaje, velocidad, direcciones ('15 sur'), fechas, plazos,
# montos ('500 pesos', '$500') y porcentajes ('el 80%').
_NOT_QTY_AFTER_RE = re.compile(
    r"\s*(?:(?:puertos?|ports?|bocas?|hilos?|v|vac|vdc|volts?|voltios?|g|gb|gbps|mb|mbps|ghz|mhz|hz|w|watts?|kva|"
    r"amperes?|sur|norte|oriente|poniente|ote|pte|de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    r"septiembre|setiembre|octubre|noviembre|diciembre)|am|pm|hrs?|horas?|minutos?|mins?|segundos?|seg|dias?|semanas?|"
    r"mes|meses|anos?|veces|megas?|gigas?|kbps|pesos?|mxn|mn|dlls?|dolares?|usd|por\s*ciento|metros?|mts?|kilos?|"
    r"kgs?|toneladas?|varos|baros|pesitos|lucas|"
    # Ronda 6: un monto que se nombra después ('tenemos 50 mil de presupuesto', 'te mando 500 de anticipo').
    r"de\s+(?:presupuesto|anticipo|enganche|inversion|credito|descuento))\b|%)")
_YEAR_PREP_RE = re.compile(r"\b(?:desde|del|en|de|ano|año|hace|antes\s+de|despues\s+de)\s*$")
# 'cerca de 2000', 'más de 2000': ahí un número de 4 cifras es una cantidad, no un año. 'Un lote de 2019' (sin unidad
# después) sí es un año: el lote es de ese año ('Es un lote de 2019, unas 300 ONTs'); 'un lote de 2000 ONTs' es una
# cantidad por la unidad.
_QTY_CONTEXT_DE_RE = re.compile(r"\b(?:cerca|alrededor|mas|menos|arriba|encima|total|cantidad)\s+de\s*$")
# 'El lote es de 2000' y la respuesta suelta 'Es de 2000', 'Como de 2000' o 'De 2000': cantidad si es una cifra
# redonda (múltiplo de 50); 'Es de 2019' sigue siendo un año.
_ANSWER_DE_RE = re.compile(
    r"\b(?:lotes?|pedido|orden|total|cantidad)\s+(?:es|era|seria|sera)\s+(?:como\s+)?de\s*$"
    r"|^\W*(?:(?:es|seria|sera|son\s+como|como|unos|unas|aprox(?:imadamente)?)\s+)*de\s*$")
# Ronda 6: el mensaje entero es la respuesta, sin otra cifra después: 'Es un lote de 2000', 'Un lote de 2000', 'Tengo
# un lote de 2000', 'Son de 2000', 'Pues es de 2000'. 'Es un lote de 2019' (no es múltiplo de 50) y 'Un lote de 2000,
# son 300 ONTs' (hay otra cifra) siguen leyendo el año.
_BARE_LOT_DE_RE = re.compile(
    r"\W*(?:(?:pues|bueno)\s+)?(?:(?:es|son|seria|serian|sera|seran|como|unos|unas|aprox(?:imadamente)?)\s+)*de\s*"
    r"|\W*(?:(?:pues|bueno|es|son|seria|serian|sera|seran|tengo|tenemos|traigo|traemos|como|"
    r"aprox(?:imadamente)?)\s+)*(?:un|el)\s+(?:lote|pedido)\s+(?:es\s+)?(?:como\s+)?de\s*")
# Lo que vuelve precio a un número que escribe el cliente ('nos cobran 350', 'en otro lado me dijeron 800', 'me dijo
# que 800', 'presupuesto de 50 mil', 'cuesta 1,500', 'nos la dejaban en 800'): no es la cantidad de equipos, salvo que
# le siga una unidad ('me cotizaron 30 ONTs').
_PRICE_BEFORE_RE = re.compile(
    r"\b(?:cobr(?:a|an|aba|aban|aron|o|e|en|aria|arian|amos)|cuesta|cuestan|costaba|costaban|costaria|costarian|"
    r"costo|costos|precio|precios|presupuesto|tarifa|pag(?:o|amos|aba|abamos|ue|aron|an)|dijeron|dijo|dicen|decian|"
    r"(?:la|lo|las|los)\s+(?:dejaban|dejan|dejaron)|"
    # Ronda 6: verbos que solo nombran dinero ('me cotizaron 800', 'me pidieron 800', 'me ofrecieron 800', 'te ofrezco
    # 500', 'te deposito 500', 'mi límite es 800', 'espero no pasar de 800'). 'Máximo' y 'hasta' no: también acotan
    # una cantidad ('Máximo 50', 'Hasta 500 equipos').
    r"cotizaron|cotizo|cotizaban|pidieron|pidio|pedian|ofrec(?:ieron|io|en|ian)|ofrezco|limite|"
    r"deposit(?:o|amos|e|aria|ariamos)|transfier(?:o|e)|transferimos|no\s+pasar(?:me|nos)?\s+de)"
    r"(?:\s+(?:que|en|de|como|unos|unas|por|a|alrededor\s+de|mas\s+o\s+menos|es|era|seria|sera))*\s*\$?\s*$")
# Precio por pieza después del número ('500 por pieza', '300 c/u', '350 por equipo', '500 la pieza'). Con un
# contenedor antes ('3 cajas de 50 c/u', 'cajas con 50 cada una') es lo que trae cada contenedor.
_PER_UNIT_AFTER_RE = re.compile(
    r"\s*(?:(?:pesos?|mxn)\s+)?(?:(?:por|x|la|el|cada)\s+(?:pieza|equipo|unidad|ont|onu|olt|stb|deco|tarjeta|aparato|"
    r"una|uno)|c\s*/\s*u)\b")
# Partitivo: '4 de ellas tienen la luz roja' cuenta una parte del lote, no el lote.
_PARTITIVE_AFTER_RE = re.compile(r"\s+de\s+(?:ellas|ellos|esas|esos|estas|estos)\b")
# Ronda 6: '5 de las 20 no encienden' (una parte menor que el todo; '200 de los 2 modelos' no).
_PARTITIVE_OF_NUM_RE = re.compile(r"\s+de\s+(?:las|los)\s+(\d{1,6})(?![\d.,'’]?\d)")
# Lo que les pasa a los equipos de una parte del lote ('4 de las ONTs tienen luz roja', 'de esas 4 ONTs no encienden').
_PART_VERBS = (r"(?:no|ya|se|si|tienen|traen|estan|fallan|presentan|prenden|encienden|marcan|muestran|dan|funcionan|"
               r"sirven|parpadean|quedaron|salieron|llegaron|vienen|tiene|trae|esta|falla|presenta|prende|enciende|marca|"
               r"muestra|da|funciona|sirve)\b")
# Ronda 6: al inicio de una cláusula y con lo que les pasa después, 'N de las ONTs (tienen la luz roja)' también es
# una parte. 'Tengo 200 de las HG8245H' (lo precede el verbo) y '200 de las ONTs' a secas no.
_PARTITIVE_UNIT_AFTER_RE = re.compile(
    rf"\s+de\s+(?P<det>las|los|mis|nuestr[oa]s)\s+{_QTY_UNITS}(?P<mid>(?:\s+[a-z0-9-]+){{0,2}}?)\s+{_PART_VERBS}")
# Ronda 7: 'N de mis ONT no encienden', '120 de los decos que instalamos no dan imagen': el posesivo o la oración que
# describe la flota del cliente no nombran un lote ya dado; los N que fallan son el lote, salvo que el mensaje traiga
# una cifra mayor ('Tengo 200 ONT, 50 de mis ONT no encienden').
_FLEET_RELATIVE_RE = re.compile(r"\s+que\s+(?:ya\s+)?(?:[a-z]+mos|tengo|traigo|instale|compre|rente|vendi|puse)\b")
_PLAIN_NUMBER_RE = re.compile(r"(?<![a-z0-9.,'’-])\d{1,7}(?![a-z0-9]|[.,'’]\d)")
_CLAUSE_START_BEFORE_RE = re.compile(r"(?:[,.;:!?\n]|\b(?:y|e|pero|aunque|solo|solamente|nomas)\b)\s*$")
# Ronda 6: 'de esas, 4 tienen luz roja', 'Tengo 40 ONTs, de las cuales 4 no encienden': la parte, no el lote.
_PARTITIVE_BEFORE_RE = re.compile(r"\bde\s+(?:ellas|ellos|esas|esos|estas|estos|(?:las|los)\s+cuales)\s*,?\s*"
                                  r"(?:(?:solo|solamente|nomas|como|unas|unos)\s+)?$")
# Ronda 7: el demostrativo pegado al número (sin coma) es un determinante y nombra el lote completo: 'la reparación de
# estas 40 ONT', 'De estos 30 equipos, 5 no prenden', 'De estas 40, 10 no encienden'. La parte es la cifra que sigue.
_DEMONSTRATIVE_NUM_RE = re.compile(r"\bde\s+(?:estas|estos|esas|esos)\s+(?:(?:unas|unos|como)\s+)?$")
# '(la reparación|el diagnóstico) de estas 40': 'de' lo rige el servicio, no hay un todo del que salga una parte.
_SERVICE_OF_RE = re.compile(r"\b(?:reparacion(?:es)?|diagnosticos?|revision(?:es)?|cotizacion(?:es)?|mantenimientos?|"
                            r"reacondicionamientos?|servicios?)\s+de\s+(?:estas|estos|esas|esos)\s+"
                            r"(?:(?:unas|unos|como)\s+)?$")
# Después de la unidad, lo que les pasa ('de esas 4 ONTs no encienden'): entonces sí es una parte. 'que no encienden'
# describe el lote completo ('de estas 40 ONT que no encienden').
_UNIT_THEN_VERB_RE = re.compile(rf"\s+{_QTY_FILLER}{_QTY_UNITS}(?:\s+(?!que\b)[a-z][a-z0-9-]*){{0,2}}?\s+{_PART_VERBS}")
_NEXT_NUMBER_RE = re.compile(rf"\s*,\s*(?:(?:solo|solamente|nomas|como|unas|unos)\s+)?(?:\d|(?:{NUMBER_WORDS_RE})\b)")
# La parte que sigue al todo: 'De estas 40 ONT, (10) no encienden', 'De estas 40, (10) no encienden'.
_AFTER_WHOLE_RE = re.compile(r"\bde\s+(?:estas|estos|esas|esos)\s+(?:(?:unas|unos|como)\s+)?(?P<n>\d{1,7})"
                             r"(?:\s++[a-z][a-z0-9-]*+){0,4}+\s*+,\s*+(?:(?:solo|solamente|nomas|como|unas|unos)\s+)?$")
# Ronda 8 (r7v-cantidad-07): sin coma, la parte va al final, después de lo que les pasa: 'De estas 40 ONT no encienden
# 10', 'De estas 40 ya no prenden 10', 'De estos 30 decos no dan imagen 5'. La cifra cierra su cláusula.
_VERB_THEN_PART_RE = re.compile(
    rf"(?:\s++{_QTY_FILLER}{_QTY_UNITS}\b)?,?+(?:\s++(?!que\b)[a-z][a-z0-9-]*+){{0,2}}?\s++{_PART_VERBS}"
    r"(?:\s++[a-z]++){0,3}?\s++(?P<n>\d{1,7})(?=\s*+(?:[,.;:!?]|$|(?:y|e|pero)\b))")
_WHOLE_NUM_RE = re.compile(r"\bde\s+(?:estas|estos|esas|esos)\s+(?:(?:unas|unos|como)\s+)?(?P<n>\d{1,7})\b")
# Nombre de una calle o avenida seguido del número de casa: 'Av. Reforma 222', 'calle 5 de Mayo 30'.
_STREET_NAME_BEFORE_RE = re.compile(
    r"\b(?:calle|av|avenida|blvd|boulevard|bulevar|calz|calzada|privada|priv|cerrada|carretera|carr|prolongacion|"
    r"prol|andador|callejon|circuito|retorno|paseo)\.?\s+((?:[a-z0-9]+\.?\s+){1,4})(?:#|no\.|num\.?|numero)?\s*$")
# Palabras del español de 1 a 3 letras que pueden ir justo antes de una cantidad ('son 40', 'de 20', 'pzs 30'). Una
# sigla corta que no es palabra ('F 660', 'MA 5800', 'GE 1') es parte de un modelo o de un puerto.
_SHORT_WORDS = frozenset("""
a al de del e el en es ha he hay la le lo me mi ni no o ok os por que q se si su te tu u un va y ya con las les los
mas mis muy nos son sus tus una uno dos par ver vez dan das era fue han soy van voy hoy dia mes ano asi aun eso esa
ese sea ser sin tal tan pos ps pz pzs pza pcs ud uds und cel tel num x
""".split())
_EQUIPMENT_WORDS = {"olt", "ont", "onu", "stb"}
_BRAND_WORDS_LOWER = {c.lower() for c in SECTOR_BRANDS}
# Teléfonos: 55 1234 5678, (55) 1234-5678, +52 1 55 1234 5678, y cualquier número tras 'tel', 'cel' o 'WhatsApp'.
_PHONE_RE = re.compile(r"(?<![\w.,'’])(?:\+\s?)?(?:52\s?)?(?:1\s)?\(?\d{2,3}\)?[\s.-]?\d{3,4}[\s.-]?\d{4}(?!\w)")
_CONTACT_NUM_RE = re.compile(
    r"\b(?:tel|tels|telefono|telefonos|cel|celular|movil|whatsapp|whats|wsp|wa|contacto|marcar|llamar)\b[.:]?\s*"
    r"(?:(?:es|al|a)\s+)?((?:\+\s?)?(?:52\s?)?(?:1\s)?(?:\(?\d{2,3}\)?[\s.-]?\d{3,4}[\s.-]?\d{4}|\d{4}[\s.-]?\d{4}|"
    r"\d{7,}))")
# Marca de lista numerada al inicio de la línea: '3. 200', '3.- 200', '3) 200', '3: 200'.
_LIST_MARKER_RE = re.compile(r"\s*\d{1,2}\s*(?:\.-|\)|°|º|[.:](?=\s))\s*")
# 'no son 20', 'ni 25', 'en vez de 20': ese número no es la cantidad ('No son 20, son 30', 'son 30, no 20').
_NEGATION_BEFORE_RE = re.compile(
    r"\b(?:no|ni|nunca|en\s+vez\s+de|en\s+lugar\s+de)\s+(?:(?:son|es|eran|era|fueron|fue|seran|serian|sera|seria|"
    r"tengo|tenemos)\s+)?(?:(?:como|unos|unas|las|los)\s+)?$")
# Respuesta sola a la pregunta de cantidad: lo que puede ir antes del número... Ninguna frase de la lista es otras dos
# seguidas ('son como' es 'son' + 'como'): con dos lecturas por frase, 'son como ' × 20 tardaba más de medio segundo.
_APPROX_PREFIX_RE = re.compile(
    r"^(?:(?:son|es|serian|seran|sera|seria|eran|era|fueron|tenemos|tengo|traigo|traemos|como|aprox(?:imadamente)?|"
    r"alrededor\s+de|cerca\s+de|mas\s+o\s+menos|maso|masomenos|unos|unas|un\s+total\s+de|en\s+total|total|"
    r"(?:la|el)\s+(?:cantidad|numero|total)(?:\s+de\s+(?:piezas|equipos|unidades|onts?|olts?|stbs?|decos?|"
    r"tarjetas?))?|cantidad|solo|solamente|nada\s+mas|nadamas|nomas|creo\s+que|pienso\s+que|quise\s+decir|"
    r"mas\s+bien|mejor|corrijo|correccion|perdon|perdona|disculpa|disculpe|me\s+equivoque|me\s+confundi|"
    r"en\s+realidad|de\s+hecho|si|ok|bueno|pues|este|igual|entre|de)\s+)*")
# ... y lo que puede ir después: aproximaciones, unidades, dudas ('no sé exacto') o una cláusula que describe el equipo
# ('200 que no encienden', '40 y ya'). 'dañadas piezas' se lee solo como adjetivo + unidad, no como dos frases.
_ANSWER_SUFFIX = (rf"aprox(?:imadamente|imado)?|mas\s+o\s+menos|y\s+pico|y\s+tantos?|o\s+mas|o\s+menos|en\s+total|"
                  rf"{_QTY_FILLER}{_QTY_UNITS}|u|(?:da[nñ]ad[oa]s|usad[oa]s)(?!\s+{_QTY_UNITS})|sol[oa]s?|solamente|"
                  r"nada\s+mas|nomas|creo|"
                  # Ronda 7: la disculpa o el recuento después de la cifra ('Son 30, ups', 'Son 30, me equivoqué', 'Son
                  # 30, las acabo de contar'): no son otro dato.
                  r"u+p+s+|o+p+s+|perdon|perdona|disculpa|disculpe|una\s+disculpa|mil\s+disculpas|lo\s+siento|"
                  r"me\s+equivoque|me\s+confundi|error\s+mio|sorry|"
                  r"(?:las|los)\s+(?:acabo|acabamos)\s+de\s+contar|(?:las|los)\s+(?:conte|contamos)(?:\s+bien)?|"
                  r"(?:las|los)\s+(?:volvi|volvimos)\s+a\s+contar|(?:las|los)\s+recont\w+|"
                  r"no\s+se(?:\s+(?:exacto|exactamente|bien|cuant[oa]s))?|no\s+estoy\s+segur[oa]|por\s+ahora|"
                  r"por\s+el\s+momento|en\s+este\s+momento|gracias|por\s+favor|porfa")
_CLAUSE_TAIL = r"(?:que|y|pero|todas?|todos?|las\s+cuales|los\s+cuales|ya|no|se|con|sin|estan|tienen|fallan)\b"
_ANSWER_TAIL_RE = re.compile(rf"^(?:\s+(?:{_ANSWER_SUFFIX}))*(?:\s*$|\s+{_CLAUSE_TAIL})")
# Rango: '3 o 4', '30 a 40', 'entre 30 y 40' -> el máximo.
_RANGE_SEP_RE = re.compile(r"\s+(?:o|u|a|al|hasta)\s+")

# Valores para componer: 'medio/media' solo valen con 'docena' ("media docena" = 6).
_COMPOSE_WORDS = {**NUMBER_WORDS, "medio": 0.5, "media": 0.5, "docena": 12, "docenas": 12, "millar": 1000,
                  "millares": 1000}
_MULTIPLIER_WORDS = {"mil", "millar", "millares", "millon", "millones"}
_TENS = {20, 30, 40, 50, 60, 70, 80, 90}  # "veinte y cinco" también se escribe
_ARTICLE_WORDS = {"un", "una", "uno", "medio", "media"}  # casi siempre artículos ("reparar una tarjeta")
_NUM_TOKEN_RE = re.compile(r"\d+(?:[.,'’]\d+)*|[a-z]+")
# Lo que puede ir pegado a un número: '2k', '50pzs', '100uds', '2mil'.
_GLUED_AFTER_DIGITS_RE = re.compile(r"(?:k|pzs?|pzas?|pcs|uds?|unids?|u|mil|millar(?:es)?|millon(?:es)?)\b")
_MULTIPLIER_AFTER_RE = re.compile(r"\s?(?:mil|millar(?:es)?|millon(?:es)?)\b|k\b")
_MAX_DIGITS = 15  # cifras de una corrida de dígitos que todavía puede ser una cantidad (el tope es 1,000,000)


def _digits_value(tok: str) -> int | None:
    """'1,500', '1.200', "1'200" y "1'200,000" (separador de miles) o dígitos solos. None si es un decimal o si tiene
    más de _MAX_DIGITS cifras: no es una cantidad (es un folio, un número de serie o basura) y float() no la
    representa (con 310 cifras o más lanza OverflowError)."""
    if sum(c.isdigit() for c in tok) > _MAX_DIGITS:
        return None
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d{3})+|\d{1,3}(?:['’]\d{3})+(?:[.,]\d{3})*", tok):
        return int(re.sub(r"\D", "", tok))
    if re.fullmatch(r"\d+", tok):
        return int(tok)
    return None  # decimal (2.4) u otro formato: no es una cantidad de piezas


def _decimal_value(tok: str) -> float | None:
    """'1,5' o '1.2': solo cuenta antes de 'mil', 'millones' o 'k' ('1,5 mil' = 1500)."""
    return float(tok.replace(",", ".")) if re.fullmatch(r"\d{1,15}[.,]\d{1,2}", tok) else None


def _skip_multiplier(toks: list[re.Match[str]], text_norm: str, i: int) -> int:
    """Índice siguiente a toks[i], saltando un 'mil' o 'millones' pegado: si el número no cuenta ('F660 mil', '2.4.1
    mil'), 'mil' tampoco cuenta solo como 1000."""
    k = i + 1
    if (k < len(toks) and toks[k].group(0) in _MULTIPLIER_WORDS
            and not text_norm[toks[i].end():toks[k].start()].strip()):
        k += 1
    return k


def _hundreds_group_after_y(toks: list[re.Match[str]], text_norm: str, j: int) -> bool:
    """¿Después de la 'y' de toks[j] ('mil y ...') viene un grupo menor que mil ('quinientas', '500', 'treinta y
    cinco') que no es otra cantidad con 'mil' ('entre mil y dos mil', '2 mil y 3 mil') ni un artículo ('mil y una')?"""
    k = j + 1
    if k >= len(toks) or text_norm[toks[j].end():toks[k].start()].strip():
        return False
    first = toks[k].group(0)
    if first[0].isdigit():
        after = text_norm[toks[k].end():]
        if not re.fullmatch(r"\d{1,3}", first) or (after[:1].isalpha() and not _GLUED_AFTER_DIGITS_RE.match(after)):
            return False
    elif first in _ARTICLE_WORDS or first == "par" or not 1 <= NUMBER_WORDS.get(first, 0) <= 999:
        return False
    while k < len(toks) and (k == j + 1 or not text_norm[toks[k - 1].end():toks[k].start()].strip()):
        tok = toks[k].group(0)
        if tok in _MULTIPLIER_WORDS or tok in ("docena", "docenas", "k"):
            return False
        if not (tok[0].isdigit() or tok in _COMPOSE_WORDS or tok in ("y", "i")):
            break
        k += 1
    return True


def number_phrases(text_norm: str) -> list[tuple[int, int, int, bool]]:
    """Frases numéricas en un texto ya normalizado (norm): (inicio, fin, valor, es_articulo).

    Compone 'dos mil', '2 mil', '2mil', '2 mil 500', '1,5 mil', 'treinta y cinco', 'doscientas cincuenta', 'tres mil
    quinientos', 'mil y quinientas', '2 mil y 500', 'un millón doscientos mil', 'dos docenas', 'un millar', 'un
    ciento', '1,500', '1.200', "1'200", '1 500' y '2k'. Ignora números pegados a letras o guiones (F660, AN5516-01,
    OLT-04) y el 'mil' que les sigue. 'entre mil y dos mil' son dos frases."""
    toks = list(_NUM_TOKEN_RE.finditer(text_norm))
    out: list[tuple[int, int, int, bool]] = []
    i = 0
    while i < len(toks):
        m = toks[i]
        tok = m.group(0)
        is_digit = tok[0].isdigit()
        if not is_digit and tok not in _COMPOSE_WORDS:
            i += 1
            continue
        if tok in ("docena", "docenas"):
            i += 1
            continue
        # Pegado a letras o guion: parte de un modelo o código.
        prev_ch = text_norm[m.start() - 1] if m.start() > 0 else " "
        if is_digit and (prev_ch.isalnum() or prev_ch in "-/_"):
            i = _skip_multiplier(toks, text_norm, i)
            continue
        total = 0.0
        current = 0.0
        last = float("inf")  # magnitud del último sumando: 'ciento veinte' sí, 'cinco seis' no
        j = i
        end = m.end()
        words_used: list[str] = []
        valid = True
        while j < len(toks):
            t = toks[j].group(0)
            gap = text_norm[end:toks[j].start()] if j > i else ""
            if j > i and gap.strip():
                break  # puntuación u otro carácter entre tokens
            after = text_norm[toks[j].end():]
            if t[0].isdigit():
                glued_alpha = after[:1].isalpha() and not _GLUED_AFTER_DIGITS_RE.match(after)
                if j > i:
                    if glued_alpha:
                        break
                    if (words_used and words_used[-1] in _MULTIPLIER_WORDS and current == 0
                            and re.fullmatch(r"\d{1,3}", t)):
                        # '2 mil 500', 'dos mil 500', '1 millón 200 mil': grupo de dígitos después de 'mil'.
                        current, last = float(t), 0.0
                        words_used.append(t)
                        end = toks[j].end()
                        j += 1
                        continue
                    # '1 500' (grupo de miles con espacio) continúa una frase de dígitos.
                    if words_used or not re.fullmatch(r"\d{3}", t) or not re.fullmatch(r"\d{1,3}", toks[j - 1].group(0)):
                        break
                    current = current * 1000 + int(t)
                    end = toks[j].end()
                    j += 1
                    continue
                v = _digits_value(t)
                if v is None:
                    dv = _decimal_value(t)
                    if dv is None or not _MULTIPLIER_AFTER_RE.match(after):
                        valid = False
                        break
                    current, last = dv, 1.0
                elif glued_alpha:
                    valid = False
                    break
                else:
                    current = float(v)
                    last = 1.0 if v < 10 else float(v)
                end = toks[j].end()
                if re.match(r"k\b", after):
                    current *= 1000
                    end += 1
                j += 1
                continue
            if t in ("y", "i") and words_used:
                # 'treinta y cinco' (o 'treinta i cinco'): solo entre decenas y unidades.
                if j + 1 < len(toks) and (current % 100) in _TENS and toks[j + 1].group(0) in _COMPOSE_WORDS \
                        and 1 <= _COMPOSE_WORDS[toks[j + 1].group(0)] <= 9:
                    end = toks[j].end()
                    j += 1
                    continue
                # 'mil y quinientas', '2 mil y 500' (la 'y' coloquial después de 'mil').
                if words_used[-1] == "mil" and current == 0 and _hundreds_group_after_y(toks, text_norm, j):
                    end = toks[j].end()
                    j += 1
                    continue
                break
            if t not in _COMPOSE_WORDS:
                break
            v = _COMPOSE_WORDS[t]
            if t in ("mil", "millar", "millares"):
                current = (current or 1) * 1000
                total += current
                current, last = 0.0, float("inf")
            elif t in ("millon", "millones"):
                total = ((total + current) or 1) * 1_000_000
                current, last = 0.0, float("inf")
            elif t in ("docena", "docenas"):
                current = (current or 1) * 12
                last = 0.0
            elif t == "par":
                current = (current or 1) * 2
                last = 0.0
            elif t == "ciento" and words_used in (["un"], ["uno"]):
                current, last = 100.0, 100.0  # 'un ciento' = 100
            else:
                if v >= last or (current and v >= 100 and current % 1000 >= 100):
                    break
                current += v
                last = v
            words_used.append(t)
            end = toks[j].end()
            j += 1
        if not valid:
            i = _skip_multiplier(toks, text_norm, i)
            continue
        value = total + current
        if value >= 1 and float(value).is_integer() and j > i:
            article = (not is_digit) and len(words_used) == 1 and words_used[0] in _ARTICLE_WORDS
            out.append((m.start(), end, int(value), article))
        i = max(j, i + 1)
    return out


def _code_before(t: str, start: int, end: int) -> bool:
    """¿El número t[start:end] es parte de un modelo, código o puerto escrito con espacio? 'F 660', 'MA 5800' y
    'GE 1' (sigla de 1 a 3 letras que no es palabra del español); después de un modelo o de OLT/ONT/STB, un número con
    cero a la izquierda ('AN5516 01', 'ONT 02') o de un dígito sin unidad ('HG8245H 5'). 'ONT 20 equipos', 'F660 20
    piezas' y 'C300 2 tarjetas' sí son cantidades."""
    if not t[start:start + 1].isdigit():
        return False
    m = re.search(r"(?:^|[^a-z0-9\-/_.#])([a-z0-9]+(?:[-/_][a-z0-9]+)*) $", t[_tail_start(t, start):start])
    if not m:
        return False
    prev = m.group(1)
    raw = t[start:end]
    short = raw.startswith("0") or (len(raw) == 1 and not re.match(rf"\s+{_QTY_FILLER}{_QTY_UNITS}\b", t[end:]))
    if prev.isalpha():
        if prev in _EQUIPMENT_WORDS:
            return short
        return (len(prev) <= 3 and prev not in _SHORT_WORDS and prev not in NUMBER_WORDS
                and prev not in _BRAND_WORDS_LOWER)
    if any(c.isalpha() for c in prev) and any(c.isdigit() for c in prev):
        return short and not _UNIT_RE.match(prev.upper())
    return False


def _street_number(before: str) -> bool:
    """¿El número que sigue a `before` es el de una casa: 'Av. Reforma 222', 'calle 5 de Mayo 30', 'Blvd. Díaz Ordaz
    #120'? Entre la calle y el número solo va el nombre (palabras que no son comunes, salvo 'de', 'la'...): 'en la
    calle tenemos 30' no es una dirección."""
    m = _STREET_NAME_BEFORE_RE.search(before)
    if not m:
        return False
    words = [w.rstrip(".") for w in m.group(1).split()]
    return all(w.isdigit() or w in _PLACE_FORMING_WORDS or w not in COMMON_WORDS for w in words)


_PLACE_KEYS = frozenset(MX_STATES) | frozenset(MX_CITIES)
# Palabras de aproximación o de cantidad que van antes del número ('serían 30', 'traigo 30'): no son nombres de calle.
_APPROX_WORDS = frozenset("""
serian seran sera seria eran fueron traigo traemos aprox aproximadamente alrededor maso masomenos nomas nadamas
solamente unos unas como cantidad total
""".split())


def _place_name_before(before: str) -> bool:
    """¿`before` termina en el nombre de un estado o una ciudad, sin coma ('estamos en Morelos ', 'Juárez #')? El
    número que sigue es el de la casa ('Morelos 45'), no una cantidad."""
    m = re.search(r"((?:[a-z]+\s+){1,4})(?:#|no\.?|num\.?|numero)?\s*$", before)
    if not m:
        return False
    words = m.group(1).split()
    return any(" ".join(words[-k:]) in _PLACE_KEYS for k in range(1, len(words) + 1))


def _street_before_place(t: str, before: str, end: int) -> bool:
    """¿El número t[..end] es el de una casa en una calle sin 'Av.' ni 'calle': un nombre (no una palabra común, ni
    una marca, unidad o verbo en primera persona del plural) seguido del número, una coma y una ciudad o un estado
    ('Reforma 222, CDMX', 'Insurgentes 1500, Puebla')? 'Tenemos 30, Puebla' y 'ONTs 30, Puebla' no."""
    m = re.search(r"(?<![a-z0-9])([a-z]{4,})\s+(?:#\s*)?$", before)
    if not m:
        return False
    word = m.group(1)
    if (word in COMMON_WORDS or word in _BRAND_WORDS_LOWER or word.endswith("mos") or _QTY_UNIT_RE.fullmatch(word)
            or word in _APPROX_WORDS):
        return False
    comma = re.match(r"\s*,\s*", t[end:])
    if not comma and re.search(r"\b(?:en|direccion|domicilio)\s*:?\s+$", before[:m.start(1)]):
        # Ronda 6: sin coma solo si la calle sigue a 'en' o 'dirección' ('estamos en Reforma 222 CDMX').
        comma = re.match(r"\s+", t[end:])
    return bool(comma) and any(kind != "abbr" and rx.match(t, end + comma.end()) for _, kind, _, rx in _LOCATION_KEYS)


def _container_before(t: str, start: int) -> bool:
    """¿Antes de `start` hay un contenedor sin otra cifra de por medio ('3 cajas de 50 c/u', '3 cajas de ONT Huawei
    HG8245H con 50 cada una')? Los dígitos dentro de un modelo no cuentan como cifra."""
    seg = t[max(0, start - 80):start]
    last = None
    for last in re.finditer(rf"\b{_CONTAINER}\b", seg):
        pass
    return last is not None and not re.search(r"(?<![a-z0-9])\d", seg[last.end():])


def _bare_lot_answer(t: str, start: int, end: int) -> bool:
    """Ronda 6: ¿todo el mensaje es 'Es un lote de N', 'Un lote de N' o 'Son de N', sin otra cifra después?"""
    return start <= 80 and bool(_BARE_LOT_DE_RE.fullmatch(t, 0, start)) and not re.search(r"\d", t[end:])


# Ronda 6: lo que vuelve resolución un '4K' u '8K' pegado: va después de un decodificador, una pantalla o un modelo
# ('decos 4K', 'STB 4K', 'EC6108V9 4K'), después de 'en' ('transmiten en 4K') o antes de UHD/HDR ('4K UHD'). Antes del
# equipo ('tengo 4k decos') o sola ('son 4k') es una cantidad, y '2k' o '10k' siempre lo son.
_VIDEO_WORDS = frozenset("""
deco decos decodificador decodificadores stb stbs tv tvs tele teles television televisiones pantalla pantallas
receptor receptores box boxes iptv android smart uhd hd video videos resolucion senal canal canales
""".split())
_RESOLUTION_AFTER_RE = re.compile(r"\s*(?:uhd|hdr|ultra\s*hd|full\s*hd|hd|resolucion|hz|fps)\b")
_COUNT_UNIT_AFTER_RE = re.compile(r"\s*(?:pzs?|pzas?|pcs|piezas?|unidades?|unids?|uds?|equipos?|aparatos?)\b")


def _resolution_k(t: str, start: int, end: int) -> bool:
    if _RESOLUTION_AFTER_RE.match(t, end):
        return True
    words = re.findall(r"[a-z0-9]+", t[max(0, start - 60):start])[-2:]
    if not words:
        return False
    prev = words[-1]
    if prev == "en" or prev in _VIDEO_WORDS:
        return True
    if prev in ("de", "con") and len(words) == 2:
        return words[0] in _VIDEO_WORDS  # 'decos de 4K', 'decos con 4K'
    return len(prev) >= 3 and any(c.isdigit() for c in prev) and any(c.isalpha() for c in prev)  # 'EC6108V9 4K'


def _partitive_whole(t: str, start: int, end: int) -> bool:
    """Ronda 7: ¿el número que sigue a 'de estas/estos/esas/esos' es el lote completo y no una parte? Lo es si el
    demostrativo va pegado al número y le sigue la unidad ('la reparación de estas 40 ONT', 'De estas 40 ONT, 10 no
    encienden') o, tras una coma, otra cifra ('De estas 40, 10 no encienden'). No lo es si a la unidad le sigue lo que
    les pasa ('Son 40, de esas 4 ONTs no encienden') ni si antes hay otra cifra ('Son 40, de esas 4 ONTs, 2 no
    encienden'), salvo que 'de' lo rija un servicio ('la reparación de estas 40 ONT')."""
    before = t[_tail_start(t, start):start]
    if not _DEMONSTRATIVE_NUM_RE.search(before):
        return False
    service = bool(_SERVICE_OF_RE.search(before))
    if re.match(rf"\s+{_QTY_FILLER}{_QTY_UNITS}\b", t[end:end + 80]):
        if _UNIT_THEN_VERB_RE.match(t, end) and not service and not _verb_then_part(t, start, end):
            return False
    elif not service and not _NEXT_NUMBER_RE.match(t, end) and not _verb_then_part(t, start, end):
        return False  # 'Son 40, de esas 4 tienen luz roja': la parte
    return service or not _PLAIN_NUMBER_RE.search(t, 0, start)


def _verb_then_part(t: str, start: int, end: int) -> re.Match[str] | None:
    """Ronda 8 (r7v-cantidad-07): tras el todo t[start:end] ('De estas 40'), lo que les pasa y la parte al final, menor
    que el todo ('… ONT no encienden 10'). None si no la hay."""
    m = _VERB_THEN_PART_RE.match(t, end)
    whole = t[start:end]
    return m if m and whole.isdigit() and int(m.group("n")) < int(whole) else None


def _fleet_lot(t: str, end: int) -> bool:
    """Ronda 8 (r7v-cantidad-13, r7v-readme-09): '50 de mis ONT no encienden', '200 de nuestras ONT Huawei…', '120 de
    los decos que instalamos no dan imagen': la unidad va tras el posesivo o la oración de la flota. Si la frase llegó
    hasta aquí, _quantity_ok ya descartó que fuera una parte (_fleet_part): es el lote."""
    m = _PARTITIVE_UNIT_AFTER_RE.match(t, end)
    return bool(m) and (m.group("det") not in ("las", "los") or bool(_FLEET_RELATIVE_RE.match(m.group("mid"))))


def _trailing_part(t: str, before: str, start: int) -> bool:
    """Ronda 8 (r7v-cantidad-07): ¿la cifra que empieza en `start` es la parte que cierra 'De estas 40 ONT no encienden
    10'? Busca el todo ('de estas 40') en lo que precede y comprueba que de él salga justo esta cifra."""
    if "de es" not in before:
        return False
    offset = start - len(before)
    for m in reversed(list(_WHOLE_NUM_RE.finditer(before))):
        a, b = offset + m.start("n"), offset + m.end("n")
        part = _verb_then_part(t, a, b)
        if part and part.start("n") == start and _partitive_whole(t, a, b):
            return True
    return False


def _fleet_part(t: str, value: int, m: re.Match[str]) -> bool:
    """Ronda 7: para 'N de mis ONT no encienden' o 'N de los decos que instalamos…' (la flota del cliente), ¿N es una
    parte del lote? Solo si el mensaje trae una cifra mayor ('Tengo 200 ONT, 50 de mis ONT no encienden')."""
    if m.group("det") in ("las", "los") and not _FLEET_RELATIVE_RE.match(m.group("mid")):
        return True
    return any(int(x) > value for x in _PLAIN_NUMBER_RE.findall(t))


def _quantity_ok(t: str, start: int, end: int, value: int) -> bool:
    """¿La frase numérica t[start:end] puede ser una cantidad? Descarta años ('desde 2023'), puertos ('16 puertos',
    'el puerto 1'), modelos con espacio ('F 660', 'AN5516 01'), voltajes ('48 V'), direcciones ('15 sur 304', 'C.P.
    72000', 'Av. Reforma 222', '#45'), montos ('500 pesos', '$500'), porcentajes, fechas, horas, plazos y 'mil
    gracias'. Un año es un número de 4 cifras sin separador después de 'desde', 'en' o 'de'; no lo es '2,000' ni '2
    mil', ni '2000' en 'un lote de 2000', 'cerca de 2000' o 'de 2000 ONTs'."""
    before = t[_tail_start(t, start):start]
    if _NOT_QTY_BEFORE_RE.search(before) or _street_number(before):
        return False
    if re.fullmatch(r"\d{1,4}", t[start:end]) and _place_name_before(before) and not _with_unit(t, end):
        return False  # 'Morelos 45', 'Juárez 120': número de casa
    if (1900 <= value <= 2099 and re.fullmatch(r"\d{4}", t[start:end]) and _YEAR_PREP_RE.search(before)
            and not _QTY_CONTEXT_DE_RE.search(before)
            and not (value % 50 == 0 and (_ANSWER_DE_RE.search(before) or _bare_lot_answer(t, start, end)))
            and not (re.search(r"\bde\s*$", before) and _with_unit(t, end))):
        return False
    if _NOT_QTY_AFTER_RE.match(t, end) or _code_before(t, start, end) or _PARTITIVE_AFTER_RE.match(t, end):
        return False
    of_num = _PARTITIVE_OF_NUM_RE.match(t, end)
    of_units = _PARTITIVE_UNIT_AFTER_RE.match(t, end)
    whole = _AFTER_WHOLE_RE.search(before)
    if ((_PARTITIVE_BEFORE_RE.search(before) and not _partitive_whole(t, start, end))
            or (of_num and int(of_num.group(1)) > value)
            or (of_units and (start == 0 or _CLAUSE_START_BEFORE_RE.search(t, max(0, start - 16), start))
                and _fleet_part(t, value, of_units))
            or (whole and _partitive_whole(t, start - len(before) + whole.start("n"),
                                           start - len(before) + whole.end("n")))):
        # Ronda 6: 'de esas, 4 tienen luz roja', '4 de las ONTs tienen luz roja': una parte del lote. Ronda 7: 'De
        # estas 40 ONT, 10 no encienden': el 10 es la parte; el 40, el lote.
        return False
    if _trailing_part(t, before, start):
        return False  # Ronda 8 (r7v-cantidad-07): 'De estas 40 ONT no encienden 10': el 10 es la parte
    # Ronda 6: 'decos 4K', 'STB 4K', 'EC6108V9 4K': la resolución, no 4,000 piezas. Ronda 7: con una unidad de conteo
    # después ('Huawei HG8245H 4k pzs', 'decos 4k piezas') sí son 4,000.
    if (re.fullmatch(r"[48]k", t[start:end]) and not _COUNT_UNIT_AFTER_RE.match(t, end)
            and _resolution_k(t, start, end)):
        return False
    if _PRICE_BEFORE_RE.search(before) and not _with_unit(t, end):
        return False  # 'en otro lado me dijeron 800', 'nos cobran 350': un precio, no la cantidad
    if _PER_UNIT_AFTER_RE.match(t, end) and not _container_before(t, start):
        return False  # '300 c/u', '500 por pieza'
    if re.fullmatch(r"\d{1,4}", t[start:end]) and _street_before_place(t, before, end):
        return False  # 'Reforma 222, CDMX': número de casa
    if re.match(r":\d{2}\b", t[end:]) or re.search(r"\d:$", before):  # hora: '3:30'
        return False
    if t[start:end] == "mil" and re.match(r"\s+(?:gracias|disculpas|perdones|veces)\b", t[end:]):
        return False
    if t[start:end] in ("ciento", "cien") and re.search(r"\bpor\s*$", before):  # 'el 30 por ciento'
        return False
    return 0 < value <= 1_000_000


_BRAND_WORDS_RE = "|".join(sorted({re.sub(r"[-\s]+", r"[-\\s]?", norm(v)) for v in SECTOR_BRANDS.values()},
                                  key=len, reverse=True))
# 'Son 40 Huawei HG8245H', '40 HG8245H', '200 ZTE': número seguido de una marca o de un modelo (con letras y dígitos).
_BRAND_OR_MODEL_AFTER_RE = re.compile(
    rf"\s+(?:de\s+)?(?:(?:{_BRAND_WORDS_RE})\b|(?=[a-z0-9-]*[a-z])(?=[a-z0-9-]*\d)[a-z0-9][a-z0-9-]{{2,}}\b)")


def _with_unit(t: str, end: int) -> bool:
    rest = t[end:]
    if re.match(r"(?:pzs?|pzas?|pcs|uds?|unids?)\b", rest):  # '50pzs', '100uds'
        return True
    if re.match(rf"(?:\s+y\s+(?:pico|tantos?|algo))?\s+{_QTY_FILLER}{_QTY_UNITS}\b", rest):  # '2 mil y pico de ONTs'
        return True
    m = _BRAND_OR_MODEL_AFTER_RE.match(rest)
    return bool(m) and not _UNIT_RE.match(norm_code(m.group(0)))


def _blank(s: str, a: int, b: int) -> str:
    return s[:a] + " " * (b - a) + s[b:]


_COURTESY_ONLY_RE = re.compile(r"(?:\s*(?:muchas\s+gracias|gracias|por\s+favor|porfa|saludos|ok|sale|va)\b[\s.,!]*+)+")


def _mask_list_markers(text: str) -> str:
    """Quita la marca de lista ('3. ', '3.- ', '3) ') al inicio de las líneas de una lista numerada: el número de la
    lista no es la cantidad. En una sola línea, se quita si le sigue un número ('3. 200') o si es de un dígito y le
    sigue otro dato ('4. No encienden', '1. ONT'); '30. Gracias' y '5. Gracias' no se tocan."""
    lines = text.split("\n")
    marks = [_LIST_MARKER_RE.match(line) for line in lines]
    multi = sum(1 for mk in marks if mk) >= 2
    out = []
    for line, mk in zip(lines, marks):
        if mk:
            rest = line[mk.end():]
            first = re.match(r"\s*(\d|[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)", rest)
            numeric = bool(first) and (first.group(1).isdigit() or norm(first.group(1)) in _COMPOSE_WORDS)
            item = (bool(first) and len(re.sub(r"\D", "", mk.group(0))) == 1
                    and not _COURTESY_ONLY_RE.fullmatch(norm(rest)))
            if multi or numeric or item:
                line = _blank(line, 0, mk.end())
        out.append(line)
    return "\n".join(out)


def _mask_contact_numbers(t: str) -> str:
    """Borra (con espacios) los teléfonos y los números que siguen a 'tel', 'cel' o 'WhatsApp': no son cantidades."""
    for m in list(_CONTACT_NUM_RE.finditer(t)):
        t = _blank(t, m.start(1), m.end(1))
    for m in list(_PHONE_RE.finditer(t)):
        t = _blank(t, m.start(), m.end())
    return t


# Ronda 7 (README-05 y README-06): las cantidades pegadas se despegan antes de buscar números, para leerlas igual que
# separadas: '200aprox' y '40u' (la cifra y su marca), '3mil500' ('3 mil 500'), '2-3mil' y '1k-2k' (un rango: '2mil a
# 3mil', '1k a 2k') y '3x50' ('3 x 50', que _container_products multiplica). Nunca dentro de un modelo o código: antes
# de la cifra no puede ir una letra, otro dígito, un separador ni un guion ('F660', 'AN5516-01', 'HG8245Hx2').
_GLUED_BOUNDARY = r"(?<![a-z0-9.,'’/_-])"
_GLUED_MARK_RE = re.compile(rf"{_GLUED_BOUNDARY}(\d{{1,7}})(aprox(?:imadamente|imado|imada)?|u)\b")
_GLUED_THOUSANDS_RE = re.compile(rf"{_GLUED_BOUNDARY}(\d{{1,3}})mil(\d{{1,3}})\b")
_GLUED_RANGE_RE = re.compile(rf"{_GLUED_BOUNDARY}(\d{{1,3}})(mil|k)?+\s?+-\s?+(\d{{1,3}})\s?+(mil|k)\b")
_GLUED_TIMES_RE = re.compile(rf"{_GLUED_BOUNDARY}(\d{{1,3}})[x×](\d{{1,4}})(?![a-z0-9]|[.,'’]\d)")


def _unglue_mark(m: re.Match[str]) -> str:
    """'40u' -> '40 u'. Ronda 8 (r7v-cantidad-11): tras 'de' ('Una de 2U', 'Son de 2U') la 'u' es la altura en el rack,
    no unidades; 'un lote de 40u' sí son 40."""
    if m.group(2) == "u":
        before = m.string[max(0, m.start() - 12):m.start()]
        if re.search(r"\bde\s$", before) and not re.search(r"\blotes?\s+de\s$", before):
            return m.group(0)
    return f"{m.group(1)} {m.group(2)}"


def _unglue_quantities(t: str) -> str:
    """Ronda 7: '200aprox' -> '200 aprox', '40u' -> '40 u', '3mil500' -> '3 mil 500', '2-3mil' -> '2mil a 3mil',
    '1k-2k' -> '1k a 2k', '3x50' -> '3 x 50'. t ya viene normalizado."""
    if not re.search(r"\d[a-z×-]", t):
        return t
    t = _GLUED_MARK_RE.sub(_unglue_mark, t)
    t = _GLUED_THOUSANDS_RE.sub(r"\1 mil \2", t)
    t = _GLUED_RANGE_RE.sub(lambda m: f"{m.group(1)}{m.group(2) or m.group(4)} a {m.group(3)}{m.group(4)}", t)
    if sum(1 for _ in islice(_GLUED_TIMES_RE.finditer(t), 4)) > 3:
        return t  # Ronda 8 (r7v-cantidad-08): más de tres 'NxM' son una lista de especificaciones, no una cantidad
    return _GLUED_TIMES_RE.sub(r"\1 x \2", t)


def _quantity_scan(text: str) -> tuple[str, str, list[tuple[int, int, int, bool]]]:
    """(texto normalizado, el mismo texto con los números negados en blanco, frases que pueden ser la cantidad). Una
    frase negada ('no son 20') o que no puede ser cantidad (año, puerto, modelo, teléfono) no se devuelve. Ronda 7: las
    cantidades pegadas ('200aprox', '3x50') se despegan antes (_unglue_quantities).

    Integrador, ronda 7: el resultado solo depende del texto y un mismo mensaje se escanea varias veces
    (restated_quantity, quantity_candidates, find_quantity…); se guarda en una caché pequeña y se devuelve una copia
    de la lista."""
    t, clean, kept = _quantity_scan_cached(text or "")
    return t, clean, list(kept)


@lru_cache(maxsize=64)
def _quantity_scan_cached(text: str) -> tuple[str, str, tuple[tuple[int, int, int, bool], ...]]:
    t = _unglue_quantities(_mask_contact_numbers(norm(_mask_list_markers(strip_campaign_codes(text)))))
    clean = t
    kept: list[tuple[int, int, int, bool]] = []
    for start, end, value, article in number_phrases(t):
        neg = _NEGATION_BEFORE_RE.search(t, _tail_start(t, start), start)
        if neg:
            stop = end
            unit = re.match(rf"\s+{_QTY_FILLER}{_QTY_UNITS}\b", t[end:])
            if unit:
                stop += unit.end()
            clean = _blank(clean, neg.start(), stop)
            continue
        if _quantity_ok(t, start, end, value):
            kept.append((start, end, value, article))
    return t, clean, tuple(_without_times_specs(t, kept))


# Ronda 8 (r7v-cantidad-09, r7v-cantidad-10): 'N x M' (o 'N x M x K') que no multiplica (_times_product) es una
# especificación ('MIMO 2x2', 'Son 40 de 2x2', 'de las 4x4') o una medida ('2 cajas de 40x30 cm'): ninguno de sus
# factores es la cantidad. '3x50 ONTs', '3 x 50 equipos' y la respuesta sola '3x50' sí multiplican.
_TIMES_SPAN_RE = re.compile(r"(?<![a-z0-9.,'’/_-])\d{1,4}(?:\s*+[x×*]\s*+\d{1,4}){1,2}+(?![a-z0-9]|[.,'’]\d)")
_LENGTH_AFTER_RE = re.compile(r"\s*+(?:cm|cms|mm|mts?|metros?|m|pulgadas?|pulg|plg)\b")
# Lo que acompaña a la especificación en la respuesta ('Son 40 de 2x2', '40, MIMO 2x2', 'Son 40, son 2x2'): con ella
# se quita de la cola de la respuesta (_bare_quantity).
_TIMES_SPEC_RE = re.compile(rf"(?:\b(?:de|con|en|son|es|mimo|doble\s+banda|banda\s+dual)\s++(?:(?:las|los)\s++)?)?"
                            rf"{_TIMES_SPAN_RE.pattern}(?:\s*+(?:cm|cms|mm|mts?|metros?|m|pulgadas?|pulg|plg|mimo)\b)?")


def _without_times_specs(t: str, kept: list[tuple[int, int, int, bool]]) -> list[tuple[int, int, int, bool]]:
    """Ronda 8 (r7v-cantidad-09, r7v-cantidad-10): quita de `kept` los factores de un 'N x M' que no multiplica."""
    if not kept or not re.search(r"\d\s*+[x×*]\s*+\d", t):
        return kept
    spans = []
    for m in _TIMES_SPAN_RE.finditer(t):
        two = len(re.findall(r"[x×*]", m.group())) == 1
        if not (two and not _LENGTH_AFTER_RE.match(t, m.end()) and _times_product(t, m.start(), m.end())):
            spans.append((m.start(), m.end()))
    if not spans:
        return kept
    starts = [a for a, _ in spans]  # ordenados y sin traslape: el tramo que puede contener la frase es el anterior
    out = []
    for p in kept:
        k = bisect_right(starts, p[0]) - 1
        if not (k >= 0 and p[1] <= spans[k][1]):
            out.append(p)
    return out


# Contenedores: 'son 3 cajas con 50 cada una', '2 tarimas de 200 decodificadores cada una', '4 cajas de 25 ONT'. La
# cantidad del lote es N x M, no N (las cajas) ni M (lo que trae cada una).
_CONTAINER = (r"(?:cajas?|cajitas?|tarimas?|pallets?|palets?|bolsas?|paquetes?|racks?|costales?|lotes?|bultos?|"
              r"contenedores?|charolas?|huacales?|rejas?|cajones?)")
_EACH = r"(?:una|uno|caja|tarima|bolsa|paquete|rack|lote|bulto|costal)"
# Ronda 6: el número cuenta contenedores ('2 cajas', '3 tarimas de'), no equipos. Si entre ellos y la cifra de equipos
# hay una suma ('2 cajas y 3 ONTs sueltas'), esa cifra no es lo que traen.
_CONTAINER_AFTER_RE = re.compile(rf"\s+{_QTY_FILLER}{_CONTAINER}\b")
_ADDED_BETWEEN_RE = re.compile(r"\b(?:y|e|mas|ademas|aparte|tambien|otr[oa]s?)\b")
# Entre N y M: 'cajas de|con M', 'cajas de ONTs con M', 'cajas, cada una con M', 'cajas. Cada una tiene M', 'cajas
# que traen M', 'cajas x M', 'cajas de a M'. Revisión final: el equipo puede llevar marca y modelo ('3 cajas de ONT Huawei
# HG8245H. Cada una tiene 50').
_CONTAINER_LINK_RE = re.compile(
    rf"\s+{_CONTAINER}(?:\s+(?:de|con)\s+(?:(?:las|los)\s+)?[a-z]+(?:\s+[a-z][a-z0-9-]*){{0,2}})??\s*[,.;:]?\s*"
    rf"(?:(?:(?:y\s+)?(?:en\s+)?cada\s+{_EACH}\s+)?"
    r"(?:de(?:\s+a)?|con|x|\*|por|trae|traen|tiene|tienen|lleva|llevan|que\s+(?:trae|traen|tiene|tienen|lleva|llevan))"
    # Ronda 6: con 'cada' también 'vienen', 'hay', 'van' o 'caben' ('3 cajas, en cada una vienen 50', 'Tengo 3 cajas.
    # En cada caja hay 50'); '*' y 'por' multiplican tras el contenedor ('3 cajas * 50', '3 cajas por 50').
    rf"|(?:y\s+)?(?:en\s+)?cada\s+{_EACH}\s+(?:vienen|viene|hay|van|va|caben|cabe|contiene|contienen|son))\s*"
    r"(?<=\s|\*)(?:(?:unos|unas|como|aprox(?:imadamente)?)\s+)?$")
# M ya es el total del lote ('2 cajas con 100 ONTs en total', '3 cajas con 150 entre todas', '3 cajas, en total
# 150'): no se multiplica y es la cantidad.
_TOTAL_AFTER_RE = re.compile(rf"\s+(?:{_QTY_FILLER}{_QTY_UNITS}\s+)?(?:en\s+total|entre\s+tod[oa]s|en\s+tod[oa]s|"
                             r"de\s+total|total)\b")
# Ronda 6: después de los contenedores, 'entre las dos', 'entre ambas', 'en las dos', 'todas juntas' o 'repartidas'
# también dicen que M es el total ('2 cajas con 100 ONTs entre las dos'). Solo ahí: 'Las dos juntas' no es una cifra.
_SHARED_TOTAL_AFTER_RE = re.compile(
    rf"\s+(?:{_QTY_FILLER}{_QTY_UNITS}\s+)?(?:(?P<explicit>(?:entre|en)\s+(?:(?:las|los)\s+(?:dos|tres|cuatro|cinco|"
    r"\d{1,2})|ambas|ambos))|tod[oa]s\s+junt[oa]s|junt[oa]s|repartid[oa]s|distribuid[oa]s)\b")
# Ronda 7: '3 cajas de 50' es 'de 50 cada una': ahí 'juntas', 'repartidas' o 'distribuidas' no vuelven total el 50 (solo
# 'entre las tres', 'en las tres'…), y 'repartidas en 2 tarimas' dice cómo están acomodadas, nunca que sea el total.
_EACH_DE_LINK_RE = re.compile(rf"\s+{_CONTAINER}\s+de(?:\s+a)?\s+(?:(?:unos|unas|como|aprox(?:imadamente)?)\s+)?")
_ARRANGED_IN_RE = re.compile(r"\s+en\s+(?:\d{1,3}|dos|tres|cuatro|cinco|seis|varias|varios|distintas|distintos)\s")


def _shared_total(t: str, link: str, end: int) -> re.Match[str] | None:
    """¿Lo que sigue a M (t[end:]) dice que M es el total de los contenedores ('2 cajas con 100 entre las dos', '2
    cajas con 100 ONTs repartidas')? Ronda 7: con 'de' entre los contenedores y M ('3 cajas de 50 repartidas en 2
    tarimas') solo un total explícito ('entre las tres') cuenta."""
    m = _SHARED_TOTAL_AFTER_RE.match(t, end)
    if not m or m.group("explicit"):
        return m
    if _EACH_DE_LINK_RE.fullmatch(link) or _ARRANGED_IN_RE.match(t, m.end()):
        return None
    return m


_TOTAL_BEFORE_RE = re.compile(r"\b(?:en\s+total|un\s+total\s+de|total\s+de|el\s+total\s+es(?:\s+de)?)\s*[:=]?\s*"
                              r"(?:(?:son|serian|seria|es\s+de)\s+)?(?:(?:unos|unas|como)\s+)?$")
# 'N cajas, una de A y otra de B': lo que trae cada contenedor, uno por uno (la cantidad es A + B).
_ENUM_FIRST_RE = re.compile(
    rf"\s+{_CONTAINER}\s*[,:;.]?\s*(?:una|uno|la\s+primera|el\s+primero)\s+(?:{_CONTAINER}\s+)?"
    r"(?:de|con|trae|tiene|lleva|que\s+(?:trae|tiene|lleva))\s+(?:(?:unos|unas|como)\s+)?")
_ENUM_NEXT_RE = re.compile(
    r"\s*[,;]?\s*(?:y\s+|e\s+)?(?:(?:la|el)\s+)?(?:otra|otro|segunda|segundo|tercera|tercero|ultima|ultimo|una|uno)\s+"
    rf"(?:{_CONTAINER}\s+)?(?:de|con|trae|tiene|lleva|que\s+(?:trae|tiene|lleva))\s+(?:(?:unos|unas|como)\s+)?")
# 'cajas, 50 en cada una', '3 cajas de 50 c/u': entre N y M solo el contenedor, y después de M 'cada una' o 'c/u'.
_CONTAINER_BARE_LINK_RE = re.compile(rf"\s+{_CONTAINER}(?:\s+de\s+(?:(?:las|los)\s+)?[a-z]+(?:\s+[a-z][a-z0-9-]*){{0,2}})?"
                                     # Ronda 6: '3 cajas, como 50 en cada una'
                                     r"\s*,?\s*(?:(?:unos|unas|como|aprox(?:imadamente)?)\s+)?$")
_EACH_AFTER_RE = re.compile(
    rf"\s+(?:{_QTY_FILLER}{_QTY_UNITS}\s+)?(?:(?:en|por)\s+cada\s+{_EACH}|cada\s+{_EACH}|c\s*/\s*u|"
    rf"por\s+{_EACH})\b")
_Phrase = tuple[int, int, int, bool]
# Ronda 7 (README-05): 'N x M' sin contenedor ('3x50 ONTs', '3 x 50 equipos', o la respuesta sola '3x50') son N
# grupos de M: 150. Sin la unidad y con otras palabras ('MIMO 2x2', 'antena 4x4') no se multiplica.
_TIMES_LINK_RE = re.compile(r"\s*+[x×*]\s*+")


def _times_product(t: str, start: int, end: int) -> bool:
    """¿'N x M' (de t[start] a t[end]) multiplica? Con la unidad después ('3 x 50 ONTs') o como respuesta sola, a lo
    más con un prefijo de aproximación ('3x50', 'son como 3x50')."""
    if _with_unit(t, end):
        return True
    if start > 120:
        return False  # Ronda 8 (r7v-cantidad-08): no es una respuesta sola; armar la cabeza costaba O(n) por par
    head = " ".join(re.findall(r"[a-z0-9]+", t[:start]))
    return (_APPROX_PREFIX_RE.fullmatch(head + " " if head else "") is not None
            and not _symbols_to_spaces(t[end:]).strip())


def _is_total(t: str, start: int, end: int) -> bool:
    """¿La frase t[start:end] se presenta como el total del lote ('en total 150', '100 ONTs en total')? Ronda 7:
    también el todo de un partitivo ('De estas 40, 10 no encienden' -> 40)."""
    return bool(_TOTAL_BEFORE_RE.search(t[:start]) or _TOTAL_AFTER_RE.match(t, end)
                or (_NEXT_NUMBER_RE.match(t, end) and _partitive_whole(t, start, end)))


def _enumerated_lot(t: str, phrases: list[_Phrase], i: int) -> tuple[_Phrase, int] | None:
    """'2 cajas, una de 30 y otra de 20' -> ((inicio, fin, 50, False), índice siguiente): N contenedores y lo que trae
    cada uno, uno por uno. Solo si se enumeran exactamente N."""
    s1, e1, n, art = phrases[i]
    if art or not 2 <= n <= 10:
        return None
    pos, end, items, k = e1, e1, [], i + 1
    while k < len(phrases) and len(items) < n:
        s, e, v, a = phrases[k]
        if a:  # el 'una' de 'una de 30'
            k += 1
            continue
        if not (_ENUM_NEXT_RE if items else _ENUM_FIRST_RE).fullmatch(t[pos:s]):
            break
        items.append(v)
        pos = end = e
        k += 1
    return ((s1, end, sum(items), False), k) if len(items) == n else None


def _container_products(t: str, phrases: list[_Phrase]) -> tuple[list[_Phrase], list[_Phrase]]:
    """(frases sin las que forman un producto, productos). '3 cajas con 50 cada una' -> producto 150 en lugar de las
    frases 3 y 50. Un artículo cuenta como 1 ('una caja de 50' -> 50). El 'una' de 'cada una' no es un número. Si M
    ya es el total ('2 cajas con 100 ONTs en total') no se multiplica. '2 cajas, una de 30 y otra de 20' -> 50."""
    phrases = [p for p in phrases if not (p[3] and re.search(r"\bcada\s+$", t[:p[0]]))]
    rest: list[_Phrase] = []
    products: list[_Phrase] = []
    i = 0
    while i < len(phrases):
        enum = _enumerated_lot(t, phrases, i)
        if enum:
            products.append(enum[0])
            i = enum[1]
            continue
        shared = i + 1 < len(phrases) and _shared_total(t, t[phrases[i][1]:phrases[i + 1][0]], phrases[i + 1][1])
        if shared and not phrases[i + 1][3] and _CONTAINER_LINK_RE.fullmatch(t[phrases[i][1]:phrases[i + 1][0]]):
            # Ronda 6 (integrador): '2 cajas con 100 entre las dos' -> 100, el total; ni el 2 de las cajas ni el 'dos'
            # de 'las dos' son candidatos (sin la unidad, antes ganaba el 2).
            products.append((phrases[i][0], shared.end(), phrases[i + 1][2], False))
            i += 2
            while i < len(phrases) and phrases[i][0] < shared.end():
                i += 1
            continue
        if (i + 1 < len(phrases) and not _TOTAL_AFTER_RE.match(t, phrases[i + 1][1])
                and not _shared_total(t, t[phrases[i][1]:phrases[i + 1][0]], phrases[i + 1][1])):
            (s1, e1, v1, _), (s2, e2, v2, art2) = phrases[i], phrases[i + 1]
            link = t[e1:s2]
            # '3 cajas de 50 y una de 20': después de un producto, 'y una (caja) de 20' es otro contenedor.
            follows = bool(products) and bool(re.fullmatch(
                rf"\s*+(?:{_QTY_FILLER}{_QTY_UNITS}\s*+)?,?\s*+(?:y|e|mas)?\s*", t[products[-1][1]:s1]))
            if not art2 and (_CONTAINER_LINK_RE.fullmatch(link)
                             or (follows and re.fullmatch(rf"\s+(?:{_CONTAINER}\s+)?(?:de|con)\s+", link))
                             or (_CONTAINER_BARE_LINK_RE.fullmatch(link) and _EACH_AFTER_RE.match(t, e2))
                             or (_TIMES_LINK_RE.fullmatch(link) and _times_product(t, s1, e2))):
                each = _EACH_AFTER_RE.match(t, e2)
                products.append((s1, each.end() if each else e2, v1 * v2, False))
                i += 2
                continue
        rest.append(phrases[i])
        i += 1
    return rest, products


def quantity_candidates(text: str) -> set[int]:
    """Todos los números de un texto que podrían ser la cantidad de equipos (para validar lo que extrajo el modelo).
    Aplica los mismos filtros que find_quantity: no cuentan artículos ('una'), años ('desde 2023'), puertos ('16
    puertos'), partes de un modelo o código (F660, 'F 660', 'MA 5800', OLT-04), voltajes, direcciones, códigos
    postales, montos, teléfonos, números de una lista ('3. 200') ni números negados ('no son 20'). En '3 cajas con 50
    cada una' el candidato es 150, no 3 ni 50. Un número de 5 cifras o más sin separador ni unidad ('72000') no cuenta:
    es un código postal, un folio o un teléfono incompleto, no un lote."""
    t, _, phrases = _quantity_scan(text)
    phrases, products = _container_products(t, phrases)
    out = {value for start, end, value, article in phrases
           if not article and not (re.fullmatch(r"\d{5,}", t[start:end]) and not _with_unit(t, end))}
    out |= {value for _, _, value, _ in products}
    if len(products) > 1:
        out.add(sum(value for _, _, value, _ in products))
    return out


# Lo que puede ir después del número en la regla general: un vocativo ('son 50 jefe') o un acuse ('50 te digo').
_LOOSE_TAIL_WORDS = (r"jefe|jefa|amigo|amiga|joven|inge|ingeniero|ingeniera|lic|licenciado|licenciada|compa|carnal|bro|"
                     r"senor|senora|senorita|don|dona|estimado|estimada|mano|ok|va|sale|vale|listo|"
                     r"(?:te|le|les)\s+digo|ya\s+(?:te|le)\s+dije|"
                     # Colas coloquiales: '40 jaja', 'son 40 la neta', 'Tenemos 40 en bodega', 'Son unas 40, luego te
                     # mando más', 'Unas 40, ahí te encargo'.
                     # Ronda 8: una sola alternativa para la risa; con 'j[aj]{3,}|j[ej]{3,}', 'jjjj' cabía en las dos y
                     # 'jjjj jjjj …' tardaba más de 2 s en _LOOSE_TAIL_RE (retroceso exponencial).
                     r"la\s+neta|neta|j[aej]{3,}+|"
                     # Ronda 6: 'Tengo 40 aquí en el taller', '40, saludos', 'Son 40, quedo atento', 'como 40 o así',
                     # '40 de momento', 'son 40 we'.
                     r"(?:(?:aqui|aca)\s+)?(?:en|de)\s+(?:la\s+|el\s+|mi\s+|nuestr[oa]\s+)?(?:bodega|almacen|stock|"
                     r"existencia|oficina|taller|negocio|local|sucursal)|en\s+(?:este|el)\s+lote|"
                     r"(?:luego|despues|al\s+rato|ahorita)\s+te\s+(?:mando|paso|envio|confirmo)(?:\s+mas)?|"
                     r"ahi\s+te\s+encargo|quedo\s+atent[oa]|quedamos\s+atent[oa]s|saludos|o\s+asi|de\s+momento|"
                     # Ronda 8 (r7v-q2-sint-01): 'Son 30 en realidad y no encienden'.
                     r"en\s+realidad|de\s+hecho|"
                     r"we|wey|guey|eh")
_LOOSE_TAIL_RE = re.compile(rf"^(?:\s+(?:{_ANSWER_SUFFIX}|{_LOOSE_TAIL_WORDS}))*(?:\s*$|\s+{_CLAUSE_TAIL})")
# Palabra justo antes del número que lo vuelve una referencia y no una cantidad: 'el 3', 'la 2', 'en 10', 'dame 5',
# 'opción 2', 'hace 3'.
_REFERENCE_BEFORE = frozenset("""
el la los las al del en a por para opcion numero paso punto dame deme denme espera esperame espereme aguanta
aguantame hace dentro cada tipo version modelo
""".split())


# Ronda 8 (r7v-int-01): la disculpa justo después de un artículo ('una disculpa', 'un error mío', 'una, perdón').
_APOLOGY_AFTER_RE = re.compile(r"\s*+(?:disculpa|disculpas|disculpe|disculpen|perdon\w*+|lo\s+siento|me\s+equivoque|"
                               r"me\s+confundi|error\s+mio|sorry|u++p++s++|o++p++s++)\b")


def _symbols_to_spaces(s: str) -> str:
    """Emojis, puntuación y símbolos a espacios ('40 👍' -> '40  ')."""
    return re.sub(r"[^a-z0-9ñ\s]+", " ", s)


def _bare_quantity(t: str, phrases: list[_Phrase], text: str | None = None) -> int | None:
    """Respuesta sola a la pregunta de cantidad: un número (o un rango: el máximo) con prefijos y sufijos de
    aproximación o de corrección ('solo una', 'creo que 40', 'perdón, son 30', 'como 40, no sé exacto', '3 o 4',
    'entre 30 y 40', '200 que no encienden'). t ya trae los números negados en blanco.

    Si eso no basta y se tiene el texto original, aplica la regla general: una sola frase numérica (o un rango, también
    '40-50'), en un mensaje corto, sin pregunta, sin modelo ni ubicación, que no sea una referencia ('el 3', 'en 10',
    'dame 5') y sin un sustantivo después ('3 sucursales'): 'Ahorita tengo 40', 'Yo creo que unas 40', 'Casi 40', 'más
    de 100', 'Son 50 jefe', '40 👍'."""
    if len(phrases) == 1:
        start, end, value = phrases[0][:3]
    elif len(phrases) == 2:
        (s1, e1, v1, _), (s2, e2, v2, _) = phrases
        sep = t[e1:s2]
        if not (_RANGE_SEP_RE.fullmatch(sep) or (sep.strip() == "y" and re.search(r"\bentre\s+$", t[:s1]))):
            return None
        start, end, value = s1, e2, max(v1, v2)
    else:
        return None
    dash = re.match(r"\s*[-–]\s*(\d{1,6})(?![\d.,'’]?\d)", t[end:]) if len(phrases) == 1 else None
    if dash and int(dash.group(1)) > value:  # '40-50': rango con guion
        end, value = end + dash.end(), int(dash.group(1))
    head = re.sub(r"\bno\s*[,.;:!]+", " ", t[:start])  # 'No, son 30'
    head = " ".join(re.findall(r"[a-z0-9]+", head))
    tail = t[end:]
    if len(tail) <= 80 and _TIMES_SPAN_RE.search(tail):
        tail = _TIMES_SPEC_RE.sub(" ", tail)  # Ronda 8 (r7v-cantidad-09): 'Son 40 de 2x2', '40, MIMO 2x2' -> 40
    tail = _symbols_to_spaces(tail)
    if not 0 < value <= 1_000_000:
        return None
    if len(phrases) == 1 and phrases[0][3] and _APOLOGY_AFTER_RE.match(tail):
        return None  # Ronda 8 (r7v-int-01): 'Una disculpa', 'Un error mío', 'Una, perdón': el artículo no es la cifra
    if _APPROX_PREFIX_RE.fullmatch(head + " " if head else "") is not None and _ANSWER_TAIL_RE.match(tail):
        return value
    if text is None or re.search(r"[?¿]", text) or len(head.split()) > 8 or len(tail.split()) > 6:
        return None
    words = head.split()
    if words and (words[-1] in _REFERENCE_BEFORE or (words[-1] == "de" and words[-2:-1] and words[-2] in
                                                     _REFERENCE_BEFORE)):  # 'la 2', 'dame 5', 'dentro de 5'
        return None
    if not _LOOSE_TAIL_RE.match(tail) or find_location(text) or extract_model_tokens(text):
        return None
    return value


def find_quantity(text: str, awaiting: bool = False) -> int | None:
    """Cantidad de equipos mencionada ('200 ONTs', 'lote de 50', 'tres tarjetas', 'dos mil ONTs', '1.200 equipos',
    '2 mil 500 ONTs', 'mil y quinientas ONTs', '3 cajas con 50 cada una' = 150). Un número negado ('no son 20 ONTs,
    son 30 ONTs') no cuenta. Si awaiting=True también acepta la respuesta sola a la pregunta de cantidad ('300',
    'cuarenta', 'unas 40 aprox', 'dos docenas', 'una tarjeta', 'solo una', 'perdón, son 30 no 20', '3 o 4', '3. 200',
    '200 que no encienden', 'Ahorita tengo 40', 'casi 40', '40-50', '40 👍')."""
    t, clean, phrases = _quantity_scan(text)
    phrases, products = _container_products(t, phrases)
    totals = [p for p in phrases if not p[3] and _is_total(t, p[0], p[1])]
    if len(totals) == 1:
        return totals[0][2]  # 'son 3 cajas, en total 150 ONTs' -> 150
    ordered = sorted(phrases + products)
    for i, (start, end, value, article) in enumerate(ordered):
        if (start, end, value, article) in products:
            return sum(v for _, _, v, _ in products)  # 'son 3 cajas con 50 cada una' -> 150
        if _LOT_RE.search(t, _tail_start(t, start), start) and not article:
            return value
        if (_with_unit(t, end) or (not article and _fleet_lot(t, end))) and (not article or awaiting):
            if _CONTAINER_AFTER_RE.match(t, end) and any(
                    p in products or (not p[3] and _with_unit(t, p[1]) and not _CONTAINER_AFTER_RE.match(t, p[1])
                                      and not _ADDED_BETWEEN_RE.search(t, end, p[0]))
                    for p in ordered[i + 1:]):
                continue  # Ronda 6: 'En 2 cajas tengo 100 ONTs', '2 cajas, son 100 ONTs': cuentan los equipos
            return value
    if not awaiting:
        return None
    value = _bare_quantity(clean, phrases, text)
    plain = [p for p in phrases if not p[3]]
    if value is None and len(plain) == 1 < len(phrases) and not any(_with_unit(t, p[1]) for p in phrases if p[3]):
        value = _bare_quantity(clean, plain, text)  # 'Es un lote de 2018, son 40': 'un lote' no es otra cifra
    return value


# Ronda 7 (Q1-09): a la pregunta de cantidad, 'Me pidieron 40', 'Mi jefe dijo que es 40', 'El cliente pidió 40', 'Me
# dijeron que serían 40' o 'Cotizo 40' dicen cuántas piezas. find_quantity no las toma (para el guardarraíl 'Me
# pidieron 800' es un monto citado y debe seguir siéndolo); solo el calificador, con la cantidad pendiente y sin
# ninguna marca de dinero, las acepta.
_REPORTED_LEAD_RE = re.compile(
    r"\W*+(?:(?:mi|el|la|nuestr[oa])\s++(?:jef[ea]|cliente|clienta|gerente|supervisor|supervisora|encargad[oa]|patron|"
    r"patrona|soci[oa]|ingenier[oa]|ing|lic|director|directora|coordinador|coordinadora)\s++)?"
    r"(?:(?:ya|nada\s+mas|solo)\s++)?(?:(?:me|nos|le|les)\s++)?"
    r"(?:pidieron|pidio|piden|pide|dijo|dijeron|dice|dicen|encargo|encargaron|cotizo|cotizamos)\s++"
    r"(?:que\s++)?(?:(?:es|son|era|eran|seria|serian|sera|seran)\s++)?")
_MONEY_MARK_RE = re.compile(r"\$|\b(?:pesos?|mxn|usd|dolares|dlls|iva|presupuesto|precio|costo|cobr\w*+|pag\w*+|"
                            r"c\s*/\s*u|por\s+(?:equipo|pieza|unidad|ont|stb|olt|deco)|cada\s+un[oa])\b")


def reported_quantity(text: str) -> int | None:
    """Ronda 7 (Q1-09): la cantidad de una respuesta que cita a otro o al pedido ('Me pidieron 40', 'Mi jefe dijo que
    es 40', 'Cotizo 40') -> 40. Solo para la respuesta a la pregunta de cantidad: None si el mensaje es largo, pregunta
    o trae una marca de dinero ('$', 'pesos', 'por equipo', 'c/u', 'presupuesto')."""
    if not text or len(text) > 120 or re.search(r"[?¿]", text):
        return None
    t = norm(text)
    if _MONEY_MARK_RE.search(t):
        return None
    m = _REPORTED_LEAD_RE.match(t)
    return find_quantity(t[m.end():], awaiting=True) if m and m.end() < len(t) else None


# Lo que hace de un mensaje con solo la cantidad una corrección de la que ya se dio: un 'no' inicial ('No, son 30'),
# el condicional ('serían 30') o un marcador de corrección ('más bien 30', 'perdón, 30'). El valor viejo negado ('no
# tengo 20, tengo 30', 'en vez de 20 son 30') también cuenta. 'Son 30 ONTs' a secas no: ahí el bot pide confirmar.
# Ronda 6: una interjección al inicio ('Uy, son 30', 'Ups, son 30', 'Ay no, son 30', 'Ah, son 30'). Ronda 7: alargadas
# ('Ay nooo', 'Ayyy', 'Uyy', 'Upss') y otras ('Chale', 'Ah caray', 'Ay wey', 'Nop').
_INTERJECTION_HEAD = (r"^\W*(?:(?:a++y++|u++y++|u++p++s*+|o++p++s++|a++h++|o++h++|oye|este|nel|nop|chin|chale|caray|"
                      r"hijole|sorry|wey|guey|rayos)\b[\s,.!]*+){1,3}(?:no++\b[\s,.!]*+)?")
_RESTATE_CUE_RE = re.compile(
    # Ronda 7: también alargado ('Nooo, son 30'). Ronda 8 (r7v-cantidad-01): 'Nop' va con las interjecciones: 'Nop,
    # son 30' corrige y 'Nop, 5 no encienden' no.
    r"^\W*(?:no++|ni)\b|\b(?:serian|seria|seran|sera|en\s+realidad|mas\s+bien|mejor|perdon|perdona|perdone|"
    r"disculpa|disculpe|corrijo|correccion|me\s+equivoque|me\s+confundi|quise\s+decir|espera|esperame|ah\s+no|fueron|"
    # Ronda 6: los mismos marcadores que is_correction ('Rectifico, son 30', 'Error mío, son 30', 'Una disculpa, son
    # 30') y el recuento ('Ya las conté, son 30', 'Acabo de contarlas, son 30', 'Son 30, ya bien contadas').
    r"rectifico|error\s+mio|ya\s+(?:las|los)\s+conte|ya\s+conte|acabo\s+de\s+contar\w*|bien\s+contad[oa]s|"
    # Ronda 7: más disculpas y recuentos ('Mil disculpas, son 30', 'Lo siento, son 30', 'Las volví a contar y son
    # 30', 'Ya las contamos, son 30', 'Son 30, las recontamos').
    r"disculpas|lo\s+siento|volv\w*\s+a\s+contar\w*|(?:las|los)\s+contamos|recont\w+|"
    # Ronda 8 (r7v-cantidad-06, r7v-readme-01): el total declarado ('Suman 30', 'En total suman 30', 'Entre todas son
    # 30') corrige; 'Son 30 en total' a secas sigue pidiendo confirmar, como 'Son 30 ONTs'.
    r"suman|sumaban|sumad[oa]s|entre\s+tod[oa]s)\b"
    r"|\bme\s+fallo\s+(?:la\s+cuenta|el\s+conteo)\b"
    # Ronda 7: la interjección al final, tras la cifra y una coma ('Son 30, ups. No encienden').
    r"|[,.;!]\s*+(?:u++p++s++|o++p++s++|u++y++)\b"
    rf"|{_INTERJECTION_HEAD}(?:son|serian|seran|eran|fueron|es|era|tengo|tenemos)\b")
# Ronda 8 (r7v-cantidad-01, r7v-cantidad-03, r7v-q2-sint-01): pistas DÉBILES de corrección. La interjección seguida de
# la cifra sola ('Ay no, 30', 'Ups! 30'), 'Me falló, son 30' y 'Eran 30' corrigen solo si la cifra cierra su cláusula
# (_CLOSES_QTY_CLAUSE_RE): 'Ay, 5 no encienden', 'La ONT me falló, 3 no encienden' o 'Eran 3 que no encienden' cuentan
# una parte del lote y no cambian la cantidad.
_WEAK_RESTATE_CUE_RE = re.compile(
    rf"{_INTERJECTION_HEAD}(?=(?:(?:como|unos|unas)\s+)?(?:\d|(?:{NUMBER_WORDS_RE})\b))"
    r"|\bme\s+fallo(?=\s*+(?:[,.;:!]|$))|^\W*eran\b")
# Otro lote ('Perdón, también tengo otras 30', 'Ah perdón, otras 30 ONTs', 'Perdón, igual tengo 50 STB'): no corrige
# la cantidad del lote en curso, salvo con un marcador explícito de reemplazo ('me equivoqué', 'en vez de 20').
# Ronda 7: el verbo que pide sumar ('súmale 30', 'suma 30', 'agrega 30', 'añade 30', 'aumenta 30'). 'Suman 30',
# 'sumaban 30', 'sumadas son 30' o 'sumando las dos cajas son 30' declaran el total: corrigen, no suman otro lote.
_ADD_VERB = r"(?:sum(?:a|ale|ales|ar|arle|arles|en|enle|enles)|agreg\w*+|anad\w*+|aument\w*+)\b"
_ADDITIVE_QTY_RE = re.compile(r"\b(?:tambien|ademas|aparte|otr[oa]s|otro\s+lote|extra|igual\s+(?:tengo|tenemos|hay|"
                              r"traigo|traemos))\b|^\W*y\s+(?:\d|otr|unas?\b|unos\b)"
                              # Ronda 6: 'tengo 30 más', 'súmale 30', 'agrega 30', 'me faltaron 30'
                              rf"|\b{_ADD_VERB}\s+(?:(?:otr[oa]s|unos|unas|como)\s+)?\d"
                              r"|\bfaltaron\s+(?:(?:otr[oa]s|unos|unas|como)\s+)?\d"
                              rf"|(?:\d|\b(?:{NUMBER_WORDS_RE}))\s+mas\b(?!\s*/|\s+(?:o\s+menos|bien|que|de|del|adelante|"
                              r"tarde|\d))")
_REPLACE_CUE_RE = re.compile(r"\b(?:en\s+vez\s+de|en\s+lugar\s+de|corrijo|correccion|rectifico|me\s+equivoque|"
                             r"me\s+confundi|quise\s+decir|error\s+mio)\b")
# Ronda 6: dónde empieza la cifra de un lote adicional: 'también (tengo) 30', 'otras 30', 'súmale 30', 'agrega 30', 'me
# faltaron 30'. 'N más' se busca aparte (_MORE_AFTER_RE).
_ADD_NUM = rf"(?:\d|(?:{NUMBER_WORDS_RE})\b)"
_ADDITIVE_VALUE_RE = re.compile(
    r"\b(?:tambien|ademas|aparte|igual)\s+(?:de\s+(?:esas|esos|estas|estos|ellas|ellos)\s*+,?\s*+)?"
    r"(?:(?:tengo|tenemos|hay|traigo|traemos|son|serian|van|tenia|teniamos)\s+)?"
    rf"(?:(?:otr[oa]s|unos|unas|como)\s+){{0,2}}(?={_ADD_NUM})"
    rf"|\botr[oa]s\s+(?:(?:unos|unas|como)\s+)?(?={_ADD_NUM})"
    rf"|\b{_ADD_VERB}\s+(?:(?:otr[oa]s|unos|unas|como)\s+)?(?={_ADD_NUM})"
    rf"|\bfaltaron\s+(?:(?:otr[oa]s|unos|unas|como)\s+)?(?={_ADD_NUM})"
    r"|\bmas\s+(?=\d)")
# '30 más' suma; '30 más o menos', '30 más/menos', '30 más bien', '30 más de lo que dije', '30 más adelante' y '20 más
# otras 30' no.
_MORE_AFTER_RE = re.compile(r"\s+mas\b(?!\s*/|\s+(?:o\s+menos|bien|que|de|del|adelante|tarde|otr[oa]s?\b|\d))")
# Ronda 7: el mensaje declara el total ('Perdón, en total suman 30', 'entre todas son 30', 'Son 40 entre las dos
# sucursales'): no es un lote que se suma.
# Ronda 8 (r7v-cantidad-02): sin 'entre las dos' ni 'entre ambas', que solo dicen dónde está el lote. Sin una marca
# aditiva ('Son 40 entre las dos sucursales') no hay otro lote de todos modos; con ella sí lo hay ('Tengo 30 más entre
# las dos bodegas', 'Ah, y entre las dos sucursales tengo otras 30').
_TOTAL_CUE_RE = re.compile(r"\b(?:en\s+total|un\s+total|el\s+total|entre\s+tod[oa]s|en\s+tod[oa]s|"
                           r"tod[oa]s\s+junt[oa]s)\b")
# Ronda 7: lo que sigue a 'N más' para que sume: la unidad, el fin de la cláusula, 'que…', 'al pedido', o el lugar
# donde están ('tengo 30 más en Toluca'). '5 más tienen luz roja', 'unas 10 más se reinician', 'las 20 más viejas' o
# '10 más con luz roja' describen una parte del mismo lote.
# Ronda 8 (r7v-cantidad-02): también '… (repartidas) entre las dos bodegas', '… en los dos almacenes'.
_MORE_PLACE_RE = re.compile(r"\s++(?:en\s+(?:(?:otr[oa]|la\s+otra|el\s+otro|mi|nuestr[oa])\s+)?(?:sucursal|bodega|almacen|"
                            r"oficina|taller|planta|nodo|cedis)\b"
                            r"|(?:repartid[oa]s\s+)?(?:entre|en)\s+(?:ambos|ambas|(?:las|los|mis|nuestr[oa]s)\s+"
                            r"(?:dos|tres|cuatro|cinco|\d{1,2})\s+(?:sucursales|bodegas|almacenes|oficinas|talleres|"
                            r"plantas|nodos|cedis|tiendas|sitios|sedes)\b))")
# Después de la cifra adicional: una unidad, 'más', el fin de la cláusula, 'al pedido' o 'de otro modelo'. '2
# sucursales' no.
_ADDITIVE_TAIL_RE = re.compile(r"\s*+(?:[,.;:!]|$|y\b|que\b|pero\b|(?:al|a\s+l[oa]s?)\s+(?:pedido|lote|total)\b"
                               r"|de\s+otr[oa]s?\s+(?:modelos?|marcas?)\b)")


def additive_quantity(text: str) -> int | None:
    """Ronda 6: cifra de un lote que se SUMA al que se está capturando ('Perdón, tengo 30 más', 'Ah perdón, son 30
    más', 'Perdón, súmale 30', 'agrega 30', 'me faltaron 30', 'también tengo 30', 'otras 30 ONTs') -> 30. None si no la
    hay, si es una pregunta, si hay más de una cifra así o si el mensaje reemplaza la cantidad ('Me equivoqué, también
    son 30'). '30 más o menos' y 'más de 100' son una sola cantidad, no una suma."""
    if not text or re.search(r"[?¿]", text):
        return None
    t = norm(text)
    if _REPLACE_CUE_RE.search(t) or _TOTAL_CUE_RE.search(t):
        return None  # Ronda 7: 'Perdón, en total suman 30', 'entre todas son 30': el total, no otro lote
    scanned, clean, _ = _quantity_scan(text)
    if clean != scanned:
        return None  # Ronda 7: 'Además son 30, no 20': niega la cifra anterior, así que la corrige
    starts = {m.end() for m in _ADDITIVE_VALUE_RE.finditer(t)}
    candidates = quantity_candidates(text)
    values = {value for start, end, value, article in number_phrases(t)
              if not article and value in candidates and (
                  _more_adds(t, end) or (start in starts and (
                      _with_unit(t, end) or _ADDITIVE_TAIL_RE.match(t, end) or _MORE_PLACE_RE.match(t, end))))}
    return values.pop() if len(values) == 1 else None


def _more_adds(t: str, end: int) -> bool:
    """Ronda 7: ¿'N más' (t[end:] empieza con ' más') suma otro lote? Solo si después viene el fin de la cláusula, la
    unidad, 'que…', 'al pedido', 'de otro modelo' o el lugar donde están ('tengo 30 más en Toluca', '… en la otra
    sucursal'). '5 más tienen luz roja', 'unas 10 más se reinician', 'las 20 más viejas' no."""
    m = _MORE_AFTER_RE.match(t, end)
    if not m:
        return False
    rest = t[m.end():m.end() + 80]
    return bool(_ADDITIVE_TAIL_RE.match(rest) or _with_unit(rest, 0) or _MORE_PLACE_RE.match(rest)
                or (re.match(r"\s+en\s", rest) and find_location(rest)))
# Duda entre dos cantidades ('no sé si 20 o 30', '20 o 30, no recuerdo'): no corrige la cantidad.
_UNSURE_QTY_RE = re.compile(r"\b\d++\s*+(?:o|u|o\s+bien)\s++(?:unos?\s+|unas\s+)?\d"
                            r"|\bno\s+(?:se|sabemos|recuerdo|me\s+acuerdo|estoy\s+segur[oa]|estamos\s+segur[oa]s)\s+si\b")
# Separador de cláusulas: punto, punto y coma, signo de admiración, salto de línea o coma (no los de '1.200' o '1,500').
_CLAUSE_SEP_RE = re.compile(r"(?:[.;!](?!\d)|\n|,(?!\d))+\s*")


def clause_windows(text: str, max_clauses: int = 6) -> list[str]:
    """Tramos de cláusulas seguidas de un mensaje corto, sin el mensaje completo: 'Perdón, son 30. Estamos en Puebla'
    -> 'Perdón', 'Perdón, son 30', 'son 30', 'son 30. Estamos en Puebla', 'Estamos en Puebla'. Vacío si el mensaje
    tiene una sola cláusula, más de max_clauses o más de 300 caracteres."""
    if not text or len(text) > 300:
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in _CLAUSE_SEP_RE.finditer(text):
        if text[pos:m.start()].strip():
            spans.append((pos, m.start()))
        pos = m.end()
    if text[pos:].strip():
        spans.append((pos, len(text)))
    if not 2 <= len(spans) <= max_clauses:
        return []
    return [text[spans[i][0]:spans[j][1]] for i in range(len(spans)) for j in range(i, len(spans))
            if (i, j) != (0, len(spans) - 1)]


# Ronda 8 (r7v-cantidad-01): la cifra cierra su cláusula: después solo van su unidad, una aproximación o una cola
# coloquial, y luego el fin, un signo o un emoji, o 'y'/'pero' con otra cláusula ('Ay no, 30. No encienden', 'Ay no, 30
# ONTs', 'Eran 30 y no encienden'). En 'Ay, 5 no encienden' o 'Eran 3 que no encienden' le sigue lo que les pasa.
_CLOSES_QTY_CLAUSE_RE = re.compile(rf"(?:\s++(?:{_ANSWER_SUFFIX}|{_LOOSE_TAIL_WORDS}))*\s*+(?:[^\sa-z0-9ñ]|$|(?:y|e|pero)\b)")


def _restated_in(text: str) -> int | None:
    t, clean, phrases = _quantity_scan(text)
    strong = clean != t or bool(_RESTATE_CUE_RE.search(t))  # valor viejo negado o marcador de corrección
    if not strong and not _WEAK_RESTATE_CUE_RE.search(t):
        return None
    if clean == t and _ADDITIVE_QTY_RE.search(t) and not _REPLACE_CUE_RE.search(t):
        return None  # 'Perdón, también tengo otras 30': otro lote, no una corrección
    # Solo la respuesta suelta: 'no, son 30 ONTs, estamos en Monterrey' trae otro dato y no es una corrección.
    used = phrases
    value = _bare_quantity(clean, phrases, text)
    plain = [p for p in phrases if not p[3]]
    if value is None and len(plain) == 1 < len(phrases) and not any(_with_unit(t, p[1]) for p in phrases if p[3]):
        used = plain
        value = _bare_quantity(clean, plain, text)  # Ronda 6: 'Una disculpa, son 30': el artículo no es otra cifra
    # Ronda 8 (r7v-cantidad-01, r7v-int-01): con una pista débil, o si la cifra es un artículo ('Mil disculpas, una no
    # enciende'), la cifra tiene que cerrar su cláusula; si le sigue lo que les pasa, es una parte del lote.
    if (value is not None and used and (not strong or all(p[3] for p in used))
            and not _CLOSES_QTY_CLAUSE_RE.match(clean, max(p[1] for p in used))):
        return None
    return value


def restated_quantity(text: str) -> int | None:
    """Cantidad de un mensaje que solo corrige la cantidad: 'serían 30', 'No, son 30', 'no tengo 20, tengo 30', 'en
    vez de 20 son 30', 'perdón, son 30 no 20', 'Más bien 30', 'Espera, son 30', 'Fueron 30' -> 30. Sirve para
    corregir la cantidad ya guardada aunque el bot esté pidiendo otro dato: quien llama compara con el valor guardado.
    None si el mensaje trae otra cosa (una pregunta, un modelo, una ubicación, otro número), si no la presenta como
    corrección ('40', 'como 40', 'son 30 ONTs': ahí el bot pide confirmar el cambio), si habla de otro lote ('Perdón,
    también tengo otras 30') o si no es la cantidad. Si la corrección va en una cláusula y otro dato en otra ('Perdón,
    son 30. Estamos en Puebla'), vale la cláusula que corrige (el otro dato lo toma la extracción normal)."""
    if not text or re.search(r"[?¿]", text) or _UNSURE_QTY_RE.search(norm(text)):
        return None  # 'no sé si 20 o 30': el cliente no decidió la cantidad
    value = _restated_in(text)
    if value is None:
        # Ronda 6: la cifra de la cláusula tiene que ser cantidad también en el mensaje completo: en 'Perdón, estamos
        # en Reforma 30, Puebla' la cláusula 'Perdón, estamos en Reforma 30' pierde la ciudad que hace del 30 un número
        # de casa.
        candidates = quantity_candidates(text)
        values = {v for w in clause_windows(text) if (v := _restated_in(w)) is not None and v in candidates}
        value = values.pop() if len(values) == 1 else None
    return value
