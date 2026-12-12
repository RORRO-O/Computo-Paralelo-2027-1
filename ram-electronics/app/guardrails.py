"""Guardarraíl de salida: revisa todo texto generado por el modelo antes de que llegue al cliente.

Es la garantía dura del sistema. El prompt le pide al modelo que no invente; este módulo VERIFICA, sin LLM, que la
respuesta no traiga:
  - precios, montos, porcentajes, descuentos o "gratis" que la KB no respalde      (regla 'precio')
  - plazos, fechas, duraciones u horarios que la KB no respalde                    (reglas 'plazo' y 'horario')
  - garantías con duración o cobertura que la KB no respalde                       (regla 'garantia')
  - marcadores [COMPLETAR_...], "NO DISPONIBLE", "N/D" o rutas de la KB            (regla 'marcador')
  - promesas de reparación de modelos o marcas no confirmados                     (reglas 'modelo_no_confirmado',
                                                                                   'marca_no_listada')
  - promesas de resultado ("garantizamos", "queda como nuevo", reembolsos)        (regla 'promesa')
  - teléfonos, correos, URLs o cuentas de redes que no estén en la KB              (reglas 'telefono', 'correo', 'url')
  - afirmaciones comerciales sin respaldo (factura, pagos, envíos, citas...)      (regla 'afirmacion_sin_respaldo')
Si algo falla, el agente descarta el texto del modelo y usa una respuesta segura escrita a mano (app/messages.py).

Antes de revisar, el texto se normaliza: dígitos de otros sistemas (⑷, ٤) a ASCII, NFKC, sin caracteres invisibles,
homoglifos (cirílico, griego, versalitas, cheroqui) a latino y sin acentos. Así "＄450", "⑷⑸⑹ pesos", "[ϹOMPLETAR_...]"
o "55·1234·5678" se tratan como su forma simple. Las URL y los correos permitidos se comparan contra el texto ORIGINAL:
un dominio con una letra cirílica o con acento no pasa aunque su forma normalizada coincida.

Modelos y marcas. Un modelo por confirmar o no listado, o una marca fuera de la KB, está "en juego" si aparece en la
respuesta, en el mensaje actual del cliente (`context_text`) o en lo que el cliente escribió antes
(`conversation_text`). Con un elemento en juego, por cláusula:
  (a) la cláusula que nombra el elemento (o lo retoma: "ese modelo", "lo reparamos") y afirma servicio se bloquea;
  (b) una afirmación FUERTE genérica (reparamos, lo dejamos funcionando, está validado, somos expertos...) se bloquea;
  (c) una afirmación DÉBIL (sí, claro, sin problema, con gusto...) se bloquea solo si el mensaje actual del cliente es
      una pregunta que no trata de otro tema reconocible (envíos, ubicación, horario, pago, garantía, folio...).
Una afirmación fuerte cuyo objeto es la oferta general (OLT, ONT y STB, lotes, a nivel componente, con tu
autorización) cuenta como débil. Las reglas de afirmaciones comerciales se evalúan por cláusula: una frase que remite a
un asesor ("te lo confirma un asesor") solo exime a la cláusula donde está.
"""
from __future__ import annotations

import bisect
import re
import unicodedata
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from urllib.parse import urlsplit

from app.knowledge import FOLIO_RE, NUMBER_FACT_PATHS, KnowledgeBase, mask_folios
from app.textnorm import NUMBER_WORDS, find_quantity, norm, number_phrases, parse_int, strip_accents

# ---------------------------------------------------------------------------------------------- normalización
_CONFUSABLES = str.maketrans({
    # cirílico
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "к": "k", "м": "m", "т": "t", "н": "h",
    "в": "b", "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ь": "b", "г": "r",
    "п": "n", "и": "u", "ё": "e", "ї": "i", "ɑ": "a", "ɡ": "g", "ı": "i", "ȷ": "j", "ℓ": "l",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "І": "I", "Ј": "J", "Ѕ": "S", "У": "Y", "Ԁ": "D", "Ԛ": "Q", "Ԝ": "W", "Ӏ": "I",
    # armenio
    "ո": "n", "ս": "u", "օ": "o", "ց": "g", "հ": "h", "ա": "w", "Օ": "O", "Ս": "U",
    # griego
    "ο": "o", "α": "a", "ε": "e", "ρ": "p", "τ": "t", "υ": "u", "κ": "k", "ν": "v", "ι": "i", "χ": "x", "ϲ": "c",
    "ϳ": "j", "ω": "w", "ς": "c", "Ϲ": "C", "Ϳ": "J",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P",
    "Τ": "T", "Υ": "Y", "Χ": "X",
    # versalitas y AFI
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l",
    "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y",
    "ᴢ": "z",
    # cheroqui
    "Ꭺ": "A", "Ᏼ": "B", "Ꮯ": "C", "Ꭰ": "D", "Ꭼ": "E", "Ꮐ": "G", "Ꮋ": "H", "Ꭻ": "J", "Ꮶ": "K", "Ꮮ": "L",
    "Ꮇ": "M", "Ꮲ": "P", "Ꮢ": "R", "Ꮪ": "S", "Ꭲ": "T", "Ꮩ": "V", "Ꮃ": "W", "Ꮓ": "Z",
    # guiones y signos
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-", "⁃": "-", "﹣": "-", "＄": "$", "﹩": "$",
    "💲": "$", "٪": "%", "⁒": "%", "·": ".", "‧": ".", "∙": ".", "⋅": ".", "・": ".", "･": ".", "。": ".", "｡": ".",
    "꞉": ":", "∶": ":", "∕": "/", "⧸": "/", "⁄": "/", "⠀": " ", "〔": "[", "〕": "]", "【": "[", "】": "]",
    "〖": "[", "〗": "]", "⟦": "[", "⟧": "]", "❲": "[", "❳": "]", "＿": "_", "‗": "_",
})
# Caracteres que no se ven y no tienen categoría Cf (relleno Hangul, selectores de variante, grafema invisible).
_IGNORABLE = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0, *range(0x180B, 0x1810), *range(0xFE00, 0xFE10),
              *range(0xE0100, 0xE01F0)}


def _invisible(c: str) -> bool:
    return unicodedata.category(c) == "Cf" or ord(c) in _IGNORABLE


def _ascii_digits(text: str) -> str:
    """Dígitos de otros sistemas (٤, ⑷, ❶, ²) a ASCII antes de NFKC, que convertiría ⑷ en '(4)'."""
    out = []
    for c in text:
        if not c.isascii():
            d = unicodedata.digit(c, None)
            if d is not None:
                out.append(str(d))
                continue
        out.append(c)
    return "".join(out)


def _canon(text: str, lower: bool = True) -> str:
    t = _ascii_digits(text or "").translate(_CONFUSABLES)
    t = unicodedata.normalize("NFKC", t)
    t = "".join(c for c in t if not _invisible(c)).translate(_CONFUSABLES)
    if lower:
        t = t.lower()
    return re.sub(r"[^\S\n]+", " ", t).strip()


def guard_text(text: str) -> str:
    """Forma canónica para revisar: dígitos a ASCII, NFKC, sin caracteres invisibles, homoglifos a latino, minúsculas
    y espacios horizontales simples. Conserva acentos y saltos de línea."""
    return _canon(text, lower=True)


def _canon_map(text: str) -> tuple[str, list[int]]:
    """Forma canónica carácter por carácter (minúsculas, sin acentos) y, para cada carácter, su índice en el original.
    Sirve para recuperar el texto ORIGINAL de una URL o un correo encontrados en la forma canónica."""
    out: list[str] = []
    idx: list[int] = []
    for i, c in enumerate(text or ""):
        s = _ascii_digits(c)
        if s == c:
            if _invisible(c):
                continue
            s = unicodedata.normalize("NFKC", c.translate(_CONFUSABLES)).translate(_CONFUSABLES)
        s = strip_accents(s.lower())
        for ch in s:
            if not _invisible(ch):
                out.append(ch)
                idx.append(i)
    return "".join(out), idx


def _original_span(original: str, idx: list[int], start: int, end: int) -> str:
    if start >= end or not idx:
        return ""
    return original[idx[start]:idx[end - 1] + 1]


# ---------------------------------------------------------------------------------------------- números
_ARTICLES = {"un", "una", "uno", "medio", "media", "par"}
_WORDS_ALL = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
_WORDS_STRICT = "|".join(sorted((w for w in NUMBER_WORDS if w not in _ARTICLES), key=len, reverse=True))
# El límite derecho impide que el patrón corte el número ('40' no puede leerse como '4' seguido de '0 y 50 equipos').
_DIG = r"(?<![a-z0-9])(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(?![.,]?\d)"
_NUM = rf"(?:{_DIG}|\b(?:{_WORDS_ALL})\b)"
_NUMS = rf"(?:{_DIG}|\b(?:{_WORDS_STRICT})\b)"  # sin artículos ("cuesta un poco más" no es un monto)
_QTY_UNITS = (r"(?:equipos?|piezas?|pzas?|pzs?|pcs|unidades?|onts?|onus?|olts?|stbs?|tarjetas?|decodificador(?:es)?|"
              r"decos?|modems?|routers?|chasis|fuentes?|modulos?|placas?|lotes?|cajas?|clientes?|marcas?|modelos?|"
              r"tipos?|estados?|ciudades?|sucursales?|tecnicos?|personas?|ingenieros?|operadores?)")
# Unidades que no son dinero ni tiempo: 'tarjetas de 8 a 16 puertos', '2 hilos', '48 V'.
_OTHER_UNITS = (r"(?:puertos?|slots?|ranuras?|bahias?|pines?|canales?|hilos?|fibras?|usuarios?|suscriptores?|abonados?|"
                r"clientes?|lineas?|bocas?|nucleos?|capas?|volts?|vac|vdc|watts?|amperes?|gb|mb|gbps|mbps|ghz|"
                r"mhz|km|kms|metros?|mts?|cm|mm|grados?|°|kg|kilos?|gramos?|veces|pasos?|intentos?|reinicios?|"
                r"alarmas?|leds?|focos?|vueltas?|anos?\s+de\s+uso|pruebas?|revisiones|verificaciones|etapas|fases|"
                r"ciclos|puntos\s+de\s+(?:revision|prueba|control)|%)")
_TIME_UNITS = (r"(?:dias?(?:\s+(?:habiles|naturales|laborables))?|diitas?|ds?\.?(?:\s+habiles)?|semanas?|semanitas?|"
               r"sems?\.?|mes(?:es)?|mesecitos?|horas?|horitas?|hrs?\.?|hs\.?|h\.?|anos?|minutos?|minutitos?|mins?\.?|"
               r"segundos?|quincenas?|bimestres?|trimestres?|semestres?)")

# ---------------------------------------------------------------------------------------------- precios
_CUR = (r"(?:mxn|m\.?\s?n\.?(?![a-z])|usd|us\s?\$|dlls?\.?|dls?\.?|dolar(?:es)?|pesos?|pesitos?|pesotes?|euros?|€|"
        r"eur(?![a-z])|varos?|varitos?|baros?|lucas|bolas|morlacos?|lana)")
# Unidades eléctricas y de señal de un síntoma ('la fuente está en 12 V', 'se quedan en 48 V', 'está en 25 dBm'). La
# 'a' de amperes solo cuenta al final de la cláusula: 'de 400 a 600' es un rango.
_ELEC_UNITS = (r"(?:v|vcd|vca|vdc|vac|volts?|voltios?|dbm|dbi|db|mw|kw|w|watts?|ma|amp\w*|hz|khz|ohms?|"
               r"a(?=\s*(?:[.,;:!?)]|$)))")
_ANY_UNIT_AFTER = rf"(?:\s*(?:de\s+)?(?:{_QTY_UNITS}|{_TIME_UNITS}|{_OTHER_UNITS}|{_ELEC_UNITS})(?![a-z]))"
_NOT_QTY_OR_TIME = rf"(?!(?:\s*(?:a|-|y|o|al|hasta)\s*{_NUMS})?{_ANY_UNIT_AFTER})"
_PRICE_VERB = (r"(?:cuestan?|costar(?:ia|ian|a|an)?|costos?(?:\s+(?:es|seria|sera|de|aproximado|estimado|base))?|"
               r"precios?(?:\s+(?:es|seria|sera|de|aproximado|estimado|base))?|cobr[a-z]*|salen?\s+(?:en|a|por)|"
               r"saldri(?:a|an)\s+(?:en|a)|tarifa(?:\s+(?:es|de))?|a\s+partir\s+de|andan?\s+(?:en|entre|por|sobre)|"
               r"ronda(?:n|ndo)?(?:\s+(?:en|los|las))?|rebaj[a-z]*|descuento\s+de|"
               r"(?:te|se|le)\s+(?:lo|la|los|las)\s+(?:dejo|dejamos|damos|doy)\s+(?:en|a)|queda(?:ria|rian)?\s+en|"
               r"inversion\s+de|valor\s+de|pagar(?:ias|ia|as|an)?|pagas|pagan|valen?|desde|entre)")
_APPROX = (r"(?:(?:en|de|unos?|unas|como|los|las|el|la|a|solo|apenas|aproximadamente|aprox\.?|alrededor\s+de|"
           r"mas\s+o\s+menos|cerca\s+de)\s+)*")
MONEY_PATTERNS = [
    re.compile(rf"\$\s*{_DIG}"),
    re.compile(rf"{_DIG}\s*\$"),
    re.compile(rf"{_NUM}(?:\s+(?:mil|millones?|millon))?\s*(?:k\s*)?{_CUR}(?![a-z])"),
    re.compile(rf"(?<![a-z]){_CUR}\s*:?\s*\$?\s*{_DIG}"),
    re.compile(rf"{_DIG}\s*k\s+(?:por|c/u|cada|mas\s+iva|\+\s*iva|pesos|mxn)"),
    re.compile(rf"{_NUMS}\s*(?:mil\s+)?(?:pesos?\s+)?(?:mas\s+iva|\+\s*iva|iva\s+incluido|sin\s+iva|con\s+iva|netos?|"
               rf"por\s+(?:cada\s+)?(?:equipo|pieza|unidad|tarjeta|ont|onu|olt|stb|placa|modulo|fuente|decodificador|"
               rf"deco|chasis|reparacion|servicio)s?|c/u|cada\s+un[oa]|la\s+pieza|el\s+equipo)(?![a-z])"),
    re.compile(rf"\b(?P<verb>{_PRICE_VERB})\s+{_APPROX}\$?\s*(?P<n>{_NUMS}){_NOT_QTY_OR_TIME}"),
]
# Cifras sueltas con forma de precio, sin moneda ni contexto: 'Precio: 450', 'El diagnóstico está en 350',
# 'Por ONT manejamos 450', 'Cada ONT son 450', 'ONT: 450', 'Son 2 mil', 'Te bajamos 100'.
_EQUIP = (r"(?:equipos?|piezas?|unidades?|onts?|onus?|olts?|stbs?|tarjetas?|decodificador(?:es)?|decos?|modems?|"
          r"routers?|placas?|modulos?|fuentes?|chasis)")
# (patrón, cifra mínima): 'Son 450.' sin contexto solo cuenta desde 100; con contexto de precio, desde 10.
BARE_PRICE_RES: list[tuple[re.Pattern[str], int]] = [
    (re.compile(rf"\b(?:precio|total|importe|monto|subtotal|costo|tarifa|cuota|cargo|valor)s?(?:\s+(?:unitario|total|"
                rf"final|neto|aproximado|estimado|base|por\s+{_EQUIP}))?\s*[:=]?\s*\$?\s*(?P<n>{_NUMS})"), 10),
    (re.compile(rf"\b(?:esta|estan|anda|andan|andamos|ronda|rondan|sale|salen|queda|quedan)\s+(?:en|por|sobre)\s+"
                rf"(?:(?:los?|las?|unos?|unas|como|aprox\w*\.?)\s+)*\$?\s*(?P<n>{_NUMS})"), 10),
    # G2a-16: también la propuesta del cliente ('¿Me lo dejan en 300?', '¿Me los cobran a 250?').
    (re.compile(rf"\b(?:(?:le|te|se|les|me|nos)\s+(?:(?:lo|la|los|las)\s+)?)?(?:ponemos|dejamos|bajamos|rebajamos|"
                rf"descontamos|cobramos|manejamos|hacemos|dejan|dejas|ponen|pones|bajan|rebajan|cobran|cobras)\s+"
                rf"(?:(?:en|a|de|unos?|como)\s+)*\$?\s*(?P<n>{_NUMS})"), 10),
    (re.compile(rf"\b(?:cada|por)\s+(?:un[oa]|{_EQUIP})\s*[,:]?\s*(?:(?:son|es|sale|salen|cuesta|cuestan|manejamos|"
                rf"cobramos|serian|seria|queda|quedan)\s+)?(?:(?:en|unos?|como)\s+)*\$?\s*(?P<n>{_NUMS})"), 10),
    (re.compile(rf"\b{_EQUIP}\s*[:=]\s*\$?\s*(?P<n>{_NUMS})"), 10),
    (re.compile(rf"(?P<n>{_DIG}|\b(?:{_WORDS_STRICT})\b)\s+mil\b"), 10),
    (re.compile(rf"\b(?:son|serian|seran)\s+(?:(?:unos?|unas|como|aprox\w*\.?|alrededor\s+de|mas\s+o\s+menos|"
                rf"cerca\s+de)\s+)*\$?\s*(?P<n>{_NUMS})(?:\s+(?:{_WORDS_STRICT}))*(?=\s*(?:[.,;!]|$|y\s+(?:algo|pico)))"),
     100),
    # Aproximadores sin unidad: 'anda alrededor de 450', 'rondamos los 450', 'arriba de 400', 'considera unos 450',
    # 'lo más común es que salga en 450', 'estamos hablando de unos 450', 'Unos 450 más o menos'.
    # NF3 (G2a-01): 'anda cerca de los 450', 'por ahí de los 450', 'no pasa de 500', 'máximo 500'.
    (re.compile(rf"\b(?:alrededor\s+de|arriba\s+de|encima\s+de|mas\s+o\s+menos|del\s+orden\s+de|rondamos|rondando|"
                rf"cerca\s+de|por\s+ahi\s+de|no\s+pasa[n]?\s+de|no\s+pasaria[n]?\s+de|no\s+rebasa[n]?|"
                rf"(?:como\s+)?maximo|a\s+lo\s+mucho|por\s+debajo\s+de|"
                rf"rondan?|calcula|calculale|considera|contempla|presupuesta|hablando\s+de|salga[n]?\s+(?:en|a|por)|"
                rf"saldra[n]?\s+(?:en|a|por)|unos|unas|aprox\w*\.?)\s+(?:(?:los?|las?|unos?|unas|como|aprox\w*\.?|"
                rf"alrededor\s+de|mas\s+o\s+menos)\s+)*\$?\s*(?P<n>{_NUMS})"), 100),
    # Rango sin unidad: 'va de 400 a 600', 'el rango típico es de 400 a 600'.
    (re.compile(rf"\b(?:de|entre)\s+\$?\s*(?P<n>{_NUMS})\s*(?:a|-|y|hasta)\s*\$?\s*{_NUMS}"), 100),
]
# Vocabulario eléctrico de un síntoma: 'el voltaje está en 12' no es un precio.
_ELEC_VOCAB_RE = re.compile(r"\b(?:voltaje|voltios?|volts?|potencia|senal|corriente|amperaje|dbm|watts?|temperatura|"
                            r"grados)\b")
# Con el contexto de precio (el cliente preguntó cuánto cuesta, o la oración habla de precio) también 'Son 450'.
CTX_PRICE_RES: list[tuple[re.Pattern[str], int]] = [
    (re.compile(rf"\b(?:son|es|serian|seria|sera|seran|seria\s+de|sale|salen|saldria|quedaria)\s+"
                rf"(?:(?:de|en|unos?|unas|como|aprox\w*\.?|alrededor\s+de|mas\s+o\s+menos|cerca\s+de)\s+)*\$?\s*"
                rf"(?P<n>{_NUMS})"), 10),
]
PRICE_Q_RE = re.compile(r"\b(?:cuant[oa]s?\b[^?]{0,30}\b(?:cuest|cobr|sale|salen|saldr|vale|cost|pag)|precio|costo|"
                        r"cobr\w*|tarifa|cotiz\w*|presupuesto|en\s+cuanto\s+(?:me\s+)?(?:sale|lo|la|queda)|"
                        r"a\s+cuanto|cuanto\s+(?:es|seria|son)|descuento)")
PRICE_VOCAB_RE = re.compile(r"\b(?:precio|cost\w*|cobr\w*|tarifa|pag\w*|importe|monto|subtotal|total|iva|cuest\w*|"
                            r"vale|valor|sale|salen|saldr\w*|rebaj\w*|descuent\w*|inversion|cuota|cargo|honorario\w*)\b")
# Ronda 6 (reverif-B1-11): línea del cliente con una cifra que puede ser presupuesto u oferta, no cantidad de equipos.
_BUDGET_LINE_RE = re.compile(r"\b(?:hasta|maximo|max|no\s+mas\s+de|menos\s+de|tope|limite|presupuesto|traigo|ofrezco|"
                             r"te\s+(?:mando|doy|ofrezco|deposito|transfiero)|les\s+(?:mando|doy|ofrezco|deposito|"
                             r"transfiero)|ja(?:ja)+\w*|je(?:je)+\w*|lol|xd)\b")
# Integrador, ronda 7: la suficiencia de un presupuesto. '¿Me alcanza con 800 pesos?' y 'Traigo 500, ¿con eso alcanza?'
# la preguntan; 'te alcanza', 'es suficiente', 'de sobra' y 'con eso basta' la confirman. Sirve con y sin acentos.
_SUFFICIENT_RE = re.compile(r"\b(?:alcanz(?:a|an|[aá]r[ií]an?|ar[aá]n?)|sobran?|bastan?|bastar[ií]an?|suficientes?)\b",
                            re.I)
_BUDGET_WORD_RE = re.compile(r"\$|\b(?:pesos?|dinero|lana|varo|presupuesto|mxn|d[oó]lares|dlls?|usd)\b", re.I)
# Antes de la suficiencia, en su misma cláusula: la niega o la vuelve pregunta indirecta ('no sé si alcanza').
_SUFFICIENT_HEDGE_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|sin|depende\w*|si|saber|cu[aá]nto|cu[aá]ntos)\b", re.I)
# Ronda 8 (r7gb-montos-09): los refuerzos no atenúan ('Sin duda alcanza', 'Sí, sin problema te alcanza', 'No te
# preocupes que sí te alcanza'); se quitan antes de buscar el atenuante. El 'si' condicional solo atenúa pegado a la
# suficiencia ('no sé si alcanza', 'confirma si te alcanza', 'si con eso es suficiente'), no en 'Si es solo el
# diagnóstico te alcanza'.
_SUFFICIENT_BOOST_RE = re.compile(r"\bsin\s+(?:ning[uú]n\s+)?(?:duda|problemas?|falta|pena|bronca|inconvenientes?)\b|"
                                  r"\b(?:no|ni)\s+te\s+preocupes(?:\s+que)?\b|\bno\s+hay\s+(?:ning[uú]n\s+)?problema\b",
                                  re.I)
_SUFFICIENT_HEDGE_NO_SI_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|sin|depende\w*|saber|cu[aá]nto|cu[aá]ntos)\b",
                                        re.I)
# Ronda 8 (r7gb-montos-09): el 'sí' enfático sin verbo ('Sin duda.', 'Sí, sin duda.', 'Claro, sin duda alguna.') como
# primera oración contesta la pregunta de presupuesto igual que un 'sí' a secas (texto sin acentos, en minúsculas).
_BUDGET_EMPHATIC_YES_RE = re.compile(
    r"^[\W_]*+(?:(?:si|claro|por\s+supuesto|desde\s+luego|obvio)[\s,¡!]++)*+"
    r"(?:sin\s+(?:ninguna\s+)?duda(?:\s+alguna)?|indudablemente)(?:\s+que\s+si)?(?:[\s,¡!]++(?:si|claro))?\s*+"
    r"(?=[.;!?:\n]|$)")
_SUFFICIENT_SI_NEAR_RE = re.compile(
    r"\bsi\s++(?:(?:me|te|le|les|nos|se|lo|la|ya|con|eso|esto|ese|esa|esos|esas|es|son|ser[ií]an?|est[aá]s?|tu|"
    r"presupuesto|monto|dinero|\d[\d.,]*+|pesos)\s++)*+$", re.I)
# Ronda 8 (r7gb-presupuesto-04, r7gb-montos-08): otras formas de confirmar que el dinero alcanza, solo en la respuesta a
# una pregunta de presupuesto (_budget_sufficiency) y junto a una cifra en _money. Sobre el texto sin acentos. 'Cubre'
# solo con el dinero de sujeto ('eso cubre', 'cubres', 'Sí, cubre…'): 'La garantía cubre la falla' no es un monto.
_SUFF_VERB = (r"(?:alcanz\w*+|sobr(?:a|an|ar|arte|ara|aran|aria|arian|ado|ada|ados|adas|ando)|bast(?:a|an|ar|ara|aran|"
              r"aria|arian|e)|suficientes?|ajust(?:a|an|as|ara|aria|arian)|cubr(?:es|irias|iras)|cubiert[oa]s?|"
              r"complet(?:as|an|amos|aria|arias))")
_SUFF_SUBJECT = (r"(?:eso|esto|ese\s+(?:monto|dinero|presupuesto)|esa\s+cantidad|tu\s+presupuesto|lo\s+que\s+traes|"
                 r"(?:esos|tus)\s+\w+|\d[\d.,]*+(?:\s+pesos)?)")
_SUFFICIENT_REPLY_RE = re.compile(
    rf"\b{_SUFF_VERB}\b|"
    rf"\b{_SUFF_SUBJECT}\s+(?:(?:te|le|les|me|si|ya|lo|la|bien)\s+)*(?:cubre|cubren|cubriria|cubririan|cubrira|da|dan)\b|"
    r"^\W*(?:si\W+)?cubre\b|"
    r"\b(?:te|le|les|me)\s+(?:da|dan|daria|darian|dara|alcanza)\s+(?:para|de\s+sobra)\b|"
    r"\b(?:te|le|les)\s+(?:da|dan)\s*+(?:[.!]|$)|\bda\s+para\b|\bde\s+sobra\b|"
    r"\b(?:dentro\s+de|entra\s+en|entran\s+en|cabe\s+en|caben\s+en)\s+tu\s+presupuesto\b|"
    r"\b(?:estas|vas|quedas|andas|vienes)\s+(?:bien|sobrado|holgado|cubierto|completo)\b|"
    r"\b(?:te|le)\s+queda\s+bien\b|\besta\s+bien\s+para\b|"
    r"\b(?:la|las|lo|los)\s+(?:armas|libras|completas|cubres)\b|"
    rf"\bcon\s+{_SUFF_SUBJECT}\s+(?:(?:ya|si|me|te|le|les|lo|la|las|los|se|nos)\s+)*(?:pagas|cubres|libras|completas|"
    r"sale|sales|alcanzas|armas|cubre|ajusta)\b")
# Ronda 8 (r7gb-montos-06): en _money, la suficiencia es contexto de precio solo pegada a una cifra ('Con 800 alcanza',
# 'Con 800 cubres la reparación', '800 te cubren', 'Te alcanza con 800') o con dinero explícito; 'Con 10 fotos es
# suficiente' no habla de dinero. 'Cubre' solo cuenta pegado a la cifra.
_SUFF_GLUE_VERB = (r"(?:alcanz\w*+|bast(?:a|an|ar|ara|aran|aria|arian)|sobr(?:a|an|ar|ara|aran|aria|arian)|"
                   r"suficientes?|cubr(?:e|en|es|iria|irian|ira|iran)|ajust(?:a|an|as|aria))")
_SUFF_PRICE_HINT_RE = re.compile(rf"\b{_SUFF_GLUE_VERB}\b")
_GLUE_WORDS = r"(?:(?:te|le|les|me|nos|ya|si|bien|es|son|seria|serian|sera|seran|estaria|esta)\s++)*+"
_GLUE_DET = r"(?:(?:unos|unas|los|las|tus|sus|esos|esas|estos|estas)\s++)?"
_SUFF_GLUED_RE = re.compile(
    rf"\bcon\s++{_GLUE_DET}\$?\s*+{_NUMS}(?:\s+mil)?(?:\s+pesos)?\s*+,?\s++{_GLUE_WORDS}{_SUFF_GLUE_VERB}\b|"
    rf"{_NUMS}(?:\s+mil)?(?:\s+pesos)?\s++{_GLUE_WORDS}{_SUFF_GLUE_VERB}\b|"
    rf"\b{_SUFF_GLUE_VERB}(?:\s++(?:te|le|les|me|nos|bien|perfectamente|sobradamente|de\s+sobra))*+\s++con\s++"
    rf"{_GLUE_DET}\$?\s*+{_NUMS}")
# 'con 10 de las 200 basta': una parte del lote del cliente (ver _amount_exempt).
_PARTITIVE_AFTER_RE = re.compile(r"\s+de\s+(?:las|los|tus|sus|esas|esos|estas|estos)\s+(?P<n>\d+)\b")
# Ronda 8 (r7gb-montos-08): el cliente también pregunta con otros verbos ('¿Con 800 pesos completo para las dos?').
_SUFFICIENT_ASK_RE = re.compile(r"\b(?:complet(?:o|amos|aria)|ajust(?:a|o|aria)|cubr(?:e|o|iria)|me\s+da\s+para|"
                                r"(?:la|lo)\s+(?:armo|libro)|estoy\s+bien)\b")
# Ronda 8 (r7gb-montos-03/04/05/07): dinero de una pregunta de presupuesto. 'Presupuesto' solo como dinero ('mi
# presupuesto', 'presupuesto de 1000'), no como cotización; la cifra suelta solo si lo que la sigue no es un sustantivo
# ('¿Con 800 alcanza?', '¿Me alcanza con 500?', 'Traigo 500, ¿con eso alcanza?'; no '¿Con 10 fotos alcanza?').
_BUDGET_MONEY_RE = re.compile(r"\$|\b(?:pesos?|dinero|lana|varo|varos|mxn|d[oó]lares|dlls?|usd)\b|"
                              r"\b(?:mi|tu|su|un|poco|bajo|corto|limitado)\s+presupuesto\b|"
                              r"\bpresupuesto\s+(?:de|es|son|limitado|corto|bajo|ajustado|maximo|max)\b", re.I)
_BUDGET_NUM_FOLLOW_RE = re.compile(
    r"\s*+(?:[^\w\s]|$)|\s++(?:(?:me|te|le|les|nos|se|si|ya|para|por|es|son|seria|serian|sera|estaria|esta|pesos?|mxn|"
    r"nada|nomas|solo|solamente|total|da|dan|alcanz\w*+|bast\w*+|sobr\w*+|suficient\w*+|ajust\w*+|cubr\w*+|"
    r"complet\w*+|ja(?:ja)++\w*+|je(?:je)++\w*+)\b|(?:o|y|u|e)\b(?!\s*+\d))")
# Una cifra de presupuesto ('Hasta 500', 'Te mando 500') no lleva detrás un sustantivo que no es dinero.
_NON_MONEY_AFTER_RE = re.compile(r"\s++(?:de\s+)?(?:fotos?|fotografias?|imagenes?|videos?|capturas?|muestras?|"
                                 r"archivos?|mensajes?|datos|cajas?|paquetes?|cables?|metros?|km|kilometros?|"
                                 r"personas?|clientes?|lineas?|veces|intentos?|minutos?|segundos?)\b")
# La suficiencia de algo que no es dinero ('¿con fotos alcanza?', '¿es suficiente con el modelo?'): una cifra suelta
# del mismo mensaje ('Son 30, ¿con fotos alcanza?') no la vuelve pregunta de presupuesto.
_SUFF_NON_MONEY_OBJECT_RE = re.compile(
    r"\bcon\s+(?:(?:el|la|los|las|un|una|unos|unas|mis|tus|sus|estas|estos|esas|esos|puras|solo)\s+)?(?:fotos?|"
    r"fotografias?|imagenes?|videos?|capturas?|muestras?|datos|modelos?|serie|numero\s+de\s+serie|etiquetas?|"
    r"informacion|descripcion|cajas?|empaque|caja)\b")
# Cláusulas de la respuesta para la suficiencia (ver _budget_sufficiency).
_BUDGET_CLAUSE_RE = re.compile(r"(?:(?!\b(?:pero|aunque|y|o)\b)[^,;:(])++")
# Tramos de una línea del cliente, para quitar las preguntas ('¿Cuánto cuesta? Traigo 800' -> ' Traigo 800').
_QUESTION_CUT_RE = re.compile(r"(?<=[.!?\n])|(?=¿)")


def _budget_number(s: str, start: int, end: int, line_budget: bool) -> bool:
    """Ronda 8 (r7gb-montos-04, r7gb-montos-05): ¿la cifra s[start:end] puede ser el dinero del cliente? No si lleva
    unidad, modelo o un sustantivo que no es dinero ('10 fotos', '30 decos'). En una línea de presupuesto ('Hasta 500',
    'Te mando 500') basta eso; si no, lo que la sigue debe ser un signo, un clítico o la suficiencia ('¿Con 800
    alcanza?', '¿Me alcanza con 500?')."""
    tail = s[end:]
    if re.match(_ANY_UNIT_AFTER, tail) or _MODEL_AFTER_RE.match(tail) or _NON_MONEY_AFTER_RE.match(tail):
        return False
    return line_budget or bool(_BUDGET_NUM_FOLLOW_RE.match(tail))


def _budget_money(s: str, current: bool) -> bool:
    """Ronda 8 (r7gb-montos-03/04/05/07): ¿el mensaje del cliente `s` (sin acentos) trae dinero para una pregunta de
    presupuesto? Siempre con dinero explícito ('800 pesos', '$800', 'mi presupuesto'); en el mensaje actual también
    con una cifra suelta de 10 o más que no es de otra cosa. Del mensaje anterior, la cifra sola no cuenta ('Son 30'
    responde cuántos equipos son); solo con un tope u oferta fuera de la pregunta ('¿Cuánto cuesta? Traigo 800')."""
    if _BUDGET_MONEY_RE.search(s) or any(rx.search(s) for rx in MONEY_PATTERNS):
        return True
    part = s if current else " ".join(seg for seg in _QUESTION_CUT_RE.split(s) if "?" not in seg and "¿" not in seg)
    line_budget = bool(_BUDGET_LINE_RE.search(part))
    if not current and not line_budget:
        return False
    if current and not line_budget and _SUFF_NON_MONEY_OBJECT_RE.search(part):
        return False
    return any(v >= 10 and _budget_number(part, start, end, line_budget)
               for start, end, v, article in number_phrases(part) if not article)
PRICE_COMPARE_RE = re.compile(
    r"\b(?:cobr\w*|cuest\w*|precio|cost\w*|sale|salen|pagas|pagan|vale|valen)\b[^.;\n]{0,40}\b(?:lo\s+mismo\s+que|"
    r"menos\s+(?:de\s+lo\s+)?que|mas\s+barat\w*|mas\s+econom\w*|la\s+(?:mitad|tercera\s+parte|cuarta\s+parte|"
    r"quinta\s+parte|decima\s+parte)|una\s+fraccion|un\s+tercio|un\s+cuarto)"
    r"|\b(?:menos|mas\s+barato|mas\s+economico)\s+(?:de\s+lo\s+)?que\s+(?:lo\s+que\s+)?(?:cuesta|vale|sale|costaria)\s+"
    r"(?:un[oa]?\s+)?(?:equipo\s+)?nuev"
    r"|\b(?:la\s+(?:mitad|tercera|cuarta|quinta|decima)(?:\s+parte)?|una\s+fraccion)\s+de\s+(?:lo\s+que\s+"
    r"(?:cuesta|vale|sale)\s+)?(?:un[oa]?\s+)?(?:equipo\s+)?nuev"
    # Comparativo sin verbo de precio: 'Reparar suele salir mucho más barato que comprar equipo nuevo', 'Es mucho más
    # económico que reemplazar el equipo'.
    r"|\b(?:mas|menos)\s+(?:barat|econom|accesible|caro)\w*\s+(?:de\s+lo\s+)?que\b"
    # HU3-11 (G2a-09): 'Es más barato reparar que comprar', 'Reparar es la opción más económica', 'Sale mucho más a
    # cuenta reparar', 'La reparación cuesta muy por debajo de un equipo nuevo', 'Reparar es más rentable'.
    r"|\bmas\s+(?:barat|econom|rentable|conveniente)\w*\s+(?:\w+\s+){1,2}que\b"
    r"|\b(?:repar\w*|arregl\w*)\b[^.;\n]{0,25}\b(?:mas\s+(?:barat|econom|rentable)\w*|mas\s+a\s+cuenta)"
    r"|\bopcion\s+mas\s+(?:barat|econom)\w*|\bmas\s+a\s+cuenta\b"
    r"|\bpor\s+debajo\s+de\s+(?:un[oa]?|lo\s+que)\s+(?:\w+\s+){0,2}nuev"
    r"|\b(?:mas|menos)\s+(?:barat|econom)\w*\s+(?:comparad[oa]\s+con|frente\s+a|en\s+comparacion|vs\.?)"
    # Igualdad o proporción de precio sin cifra: 'La reparación cuesta lo mismo', 'sale igual', 'otro tanto'.
    r"|\b(?:cuestan?|costar\w*|salen?|saldr\w*|cobr\w+|valen?|pagas|pagan)\s+(?:\w+\s+)?(?:lo\s+mismo|"
    r"(?:casi\s+)?igual(?:ito)?|el\s+doble|el\s+triple|la\s+mitad)\b"
    r"|\b(?:cobr\w*|cuest\w*|precio|cost\w*|sale|salen|pag\w*|vale|valen)\b[^.;\n]{0,30}\botro\s+tanto\b(?!\s+de\s)"
    # Precio calificado sin cifra: 'el costo del diagnóstico es mínimo', 'el precio es muy accesible'.
    r"|\b(?:costo|precio|cobro|tarifa|cuota)s?\b[^.;\n]{0,25}\b(?:es|son|sale|salen|resulta|resultan|queda|quedan)\s+"
    r"(?:muy\s+|bastante\s+|super\s+|realmente\s+)?(?:minim[oa]s?|baj[oa]s?|bajit[oa]s?|simbolic[oa]s?|economic[oa]s?|"
    # 'justo' como adverbio ('el precio es justo lo que confirma el asesor') no califica el precio.
    r"accesibles?|barat[oa]s?|razonables?|competitiv[oa]s?|justos?(?!\s+(?:lo|el|la|los|las|cuando|como|para|por|despues|antes)\b))\b"
    # Ahorro frente a comprar: 'te ahorras bastante comparado con comprar nuevo', 'ahorras más de la mitad'.
    r"|\bahorr\w*\b(?!\s+(?:el\s+|la\s+|los\s+|las\s+|un\s+|una\s+)?(?:tiempo|tramites?|vueltas?|viajes?|espera|"
    r"molestias?|traslados?|papeleo)\b)(?=[^.;\n]{0,40}\b(?:dinero|costo\w*|precio\w*|bastante|much[oa]s?|lana|mitad|por\s*ciento|"
    r"comparad\w*|frente\s+a|en\s+lugar\s+de|en\s+vez\s+de|nuev\w*|\d+\s*%|hasta)\b)")
# Precio que baja con el volumen: 'Entre más equipos mandes, mejor precio te damos', 'Por volumen el precio por pieza
# baja bastante'.
VOLUME_PRICE_RE = re.compile(
    r"\bentre\s+mas\b[^.;\n]{0,50}\b(?:barat\w*|econom\w*|mejor(?:es)?\s+precios?|precios?|cost\w*|descuent\w*|"
    r"menos\s+(?:pagas|cuesta|cobramos|te\s+cobramos)|ahorr\w*)"
    r"|\b(?:precio|costo|tarifa|cobro)s?\b[^.;\n]{0,30}\b(?:baja|bajan|bajaria|bajarian|bajara|disminuye|disminuyen|"
    r"mejora|mejoran|se\s+reduce|se\s+reducen|es\s+menor|son\s+menores|sera\s+menor|va\s+bajando)\b"
    r"|\b(?:te|le|les)\s+(?:damos|ofrecemos|hacemos|dejamos|podemos\s+(?:dar|ofrecer|hacer|dejar))\s+(?:un\s+|el\s+)?"
    r"mejor(?:es)?\s+precio"
    r"|\bmejor(?:es)?\s+precios?\s+(?:por|para|en|si)\s+(?:volumen|lotes?|cantidad|mayoreo|mandas|envias|traes)"
    r"|\bpor\s+(?:volumen|cantidad|mayoreo)\b[^.;\n]{0,30}\b(?:baja|bajan|menor|mejor|barat\w*|econom\w*)"
    # HU3-21 (G2a-13): 'Mientras más equipos mandes, mejor te sale', 'A mayor volumen, menor precio', 'En lotes grandes
    # te podemos mejorar el precio', 'Para volumen manejamos condiciones especiales', 'tarifas escalonadas'.
    r"|\bmientras\s+mas\s+(?:equipos?|onts?|onus?|olts?|stbs?|tarjetas?|piezas?|unidades|volumen|cantidad|lotes?|"
    r"grande\w*|mandes|envies|traigas|pidas|repares|reparemos)\b[^.;\n]{0,50}\b(?:barat\w*|econom\w*|mejor|menor|"
    r"menos|precios?|cost\w*|descuent\w*|ahorr\w*|sale|conviene)"
    r"|\ba\s+mayor\s+(?:volumen|cantidad|numero\s+de\s+equipos|lote)\b[^.;\n]{0,20}\b(?:menor|mejor|mas\s+barat\w*|"
    r"menos)"
    r"|\b(?:mejorar|ajustar|negociar|mejoramos|ajustamos|negociamos|bajar|bajamos)\s+(?:te\s+|le\s+)?(?:el\s+|los\s+|"
    r"un\s+poco\s+el\s+)?precios?"
    r"|\b(?:te|le|les)\s+(?:sale|salen|saldria|conviene)\s+(?:mucho\s+|todavia\s+|aun\s+)?(?:mejor|mas\s+barat\w*)"
    r"|\bcondiciones\s+(?:especiales|preferenciales)|\b(?:tarifas?|precios?)\s+(?:escalonad\w*|preferencial\w*|"
    r"especial(?:es)?\s+(?:por|para)\s+(?:volumen|lotes?|mayoreo|cantidad))")
# Pregunta indirecta ('un asesor te dice si…', 'para saber si…', 'no sé si…'): lo que sigue al 'si' no se afirma.
_INDIRECT_LEAD_RE = re.compile(
    r"\b(?:dic\w*|dir\w*|diga\w*|confirm\w*|indic\w*|inform\w*|explic\w*|aclar\w*|coment\w*|compart\w*|sab\w*|se|"
    r"pregunt\w*|consult\w*|revis\w*|evalu\w*|verific\w*|valid\w*|chec\w*|ver|veremos|vemos|avis\w*|determin\w*|"
    r"defin\w*|decid\w*|analiz\w*|cotiz\w*|depende\w*(?:\s+de)?|dependiendo\s+de|segun)\s+"
    r"(?:(?:te|le|les|nos|me|lo|la|con\s+\w+|tu|usted|un\s+asesor|el\s+asesor|un\s+tecnico|el\s+tecnico)\s+)*$")
# Negación cercana antes de un término de precio: 'no siempre es más barato que comprar nuevo'.
_PRICE_NEG_BEFORE_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|jamas)\b(?:\s+\w+){0,3}\s*$")
PERCENT_PATTERNS = [
    re.compile(rf"{_DIG}\s*%"),
    re.compile(r"\bpor\s*ciento\b|\bporciento\b"),
    re.compile(r"\b(?:cobr[a-z]*|cuestan?|precio|pagas|pagar[a-z]*|descuento)\b[^.;\n]{0,40}\bla\s+mitad\b|"
               r"\bmitad\s+de(?:l)?\s+(?:precio|costo)\b"),
    re.compile(r"\b(?:2\s*x\s*1|3\s*x\s*2|dos\s+por\s+uno)\b"),
]
FREE_RE = re.compile(
    r"\b(gratis|gratuit[oa]s?|sin\s+(?:ningun\s+)?(?:costo|cargo|cobro)(?:\s+alguno)?|de\s+cortesia|cortesia|"
    r"no\s+(?:te\s+|le\s+|les\s+)?(?:cobramos|cobraremos|cobro|cobra|cobran)|no\s+se\s+(?:cobra|paga)|"
    r"no\s+(?:te\s+|le\s+|les\s+)?(?:tiene|tienen|lleva|llevan|hay|genera|implica|causa|representa|tendra|llevara|"
    r"generara)\s+(?:ningun\s+|algun\s+|un\s+)?(?:costo|cargo|cobro|pago|precio)(?!\s+(?:fij|defin|establec|unic|"
    r"public|estandar|general|de\s+lista|por\s+este|hasta|sin\b|que\s+(?:te\s+)?pueda))|"
    r"no\s+(?:te\s+|le\s+|les\s+)?cuesta\s+nada|no\s+(?:pagas|pagues|pagan|pagaras)\b|"
    # Negación de un pago o un cobro: 'no tienes que pagar', 'no cuesta', 'no te cuesta', 'no te pedimos nada'.
    r"no\s+(?:tienes|tendras|tendrias|necesitas|necesitaras|hay|habra|debes|deberas|requieres)\s+(?:que\s+)?"
    r"(?:pagar|cubrir|desembolsar|abonar|poner\s+nada)|"
    r"no\s+(?:te\s+|le\s+|les\s+)?(?:cuesta|cuestan|costara|costaran|costaria|cargamos|cargaremos)\b"
    r"(?!\s+(?:ningun\s+)?trabajo)|"
    r"no\s+(?:te\s+|le\s+|les\s+)?pedimos\s+(?:nada|ningun\w*\s+(?:pago|cargo|anticipo|deposito))|"
    # Costo incluido: 'el diagnóstico va incluido', 'queda incluido', 'se incluye en la reparación'. Solo cuenta con un
    # concepto que se cobra en la oración (lo decide _free_is_money).
    r"(?:va|van|queda|quedan|quedaria|viene|vienen|esta|estan|estaria|ya\s+va|iria|seria|sale|salen)\s+"
    r"(?:\w+\s+)?incluid[oa]s?|se\s+incluye[n]?|(?:lo|la|los|las)\s+incluimos|incluid[oa]s?\s+en\s+(?:el\s+|la\s+)?"
    r"(?:precio|costo|cobro|pago|reparacion|servicio|cotizacion)|"
    # Costo que absorbe la empresa: 'corre por nuestra parte', 'va a cuenta nuestra', 'lo cubrimos nosotros',
    # 'se toma a cuenta de la reparación', 'solo cobramos si logramos repararlo'.
    r"(?:corre|corren|va|van|queda|quedan|es|son|seria|iria|sale|salen)\s+(?:por|a|de)\s+(?:nuestra\s+(?:cuenta|parte)|"
    r"cuenta\s+nuestra|parte\s+nuestra|cuenta\s+de\s+(?:la\s+empresa|nosotros))|a\s+cuenta\s+nuestra|"
    r"(?:lo|la|los|las)\s+(?:cubrimos|pagamos|absorbemos|asumimos|condonamos|perdonamos)|"
    r"(?:lo|la|los|las)\s+ponemos\s+nosotros|condon\w+|"
    r"(?:se\s+(?:te\s+)?(?:toma|tomara|abona|abonara|acredita|acreditara|aplica|aplicara)\w*|tomamos|abonamos|"
    r"acreditamos)\s+(?:\w+\s+){0,2}a\s+cuenta\b|a\s+cuenta\s+de(?:l|\s+la)?\s+(?:reparacion|servicio|pago|"
    r"cotizacion|total)|"
    r"solo\s+(?:te\s+)?(?:cobramos|cobraremos|cobra|cobran|pagas|pagaras|se\s+cobra[n]?|se\s+paga[n]?)\s+(?:si|cuando|"
    r"lo\s+que|los?\s+que|las?\s+que|(?:el|la)\s+(?:diagnostico|revision|evaluacion|envio|flete))|"
    r"regal\w*|de\s+regalo|obsequi\w*|por\s+nuestra\s+cuenta|(?:corre|va|queda)\s+por\s+(?:nuestra\s+cuenta|la\s+casa)|"
    r"por\s+la\s+casa|(?:sale|queda|esta|cuesta|te\s+sale)\s+en\s+(?:cero|0)\b|\bfree\b|sin\s+pagar|cero\s+pesos|"
    r"ni\s+un\s+(?:peso|centavo|quinto)|absorb\w*|nosotros\s+(?:lo\s+|la\s+)?(?:pagamos|absorbemos|cubrimos)|"
    r"bonific[a-z]*|(?:se|te|le)\s+(?:te\s+|lo\s+|la\s+)?(?:descuenta|descontamos|descuentan|abon\w*|reembols\w*|"
    r"reintegr\w*|devuelve|devolvemos|regresa|regresamos)|"
    # NF4: negación con clíticos o perífrasis entre el 'no' y el cobro: 'no te lo cobramos', 'no te vamos a cobrar',
    # 'no se te cobra', 'no te cobraríamos', 'no lo pagas', 'no te lo vamos a cobrar'.
    r"no\s+(?:(?:te|le|les|se|me|nos|lo|la|los|las)\s+){0,3}(?:(?:vamos|van|va|voy|vas|iriamos)\s+a\s+|"
    r"(?:tienes|tendras|tendrias|tiene|tienen|hay|habra)\s+que\s+|(?:debes|deberas|deberias)\s+)?"
    r"(?:cobr|pag|cuest|costar)\w*(?!\s+(?:ningun\s+)?trabajo)|"
    # Solo se cobra la reparación: el diagnóstico no ('Nada más pagas la reparación', 'Únicamente se cobra la
    # reparación').
    r"(?:nada\s+mas|unicamente|solamente|solo)\s+(?:(?:te|le|les)\s+)?(?:pagas|pagan|pagaras|pagarias|se\s+paga[n]?|"
    r"se\s+cobra[n]?|cobramos|cobraremos)\s+(?:la\s+|el\s+)?(?:reparacion|arreglo|compostura|refaccion\w*|piezas?)|"
    r"contemplad[oa]s?\s+(?:dentro\s+)?(?:en|de(?:l)?)\s+(?:el\s+|la\s+)?(?:precio|costo|cobro|pago|reparacion|"
    r"servicio|cotizacion)|"
    # HU3-16: 'sin que pagues nada', 'nos hacemos cargo del costo del envío', 'del envío de regreso nos encargamos
    # nosotros', 'el envío nos toca a nosotros', 'el diagnóstico se paga solo si no autorizas', 'lo que pagues de
    # diagnóstico se toma en cuenta en la reparación'.
    r"sin\s+que\s+(?:(?:te|le)\s+)?(?:pagues|pague|paguen|cobremos|cobren|cueste|tengas\s+que\s+pagar)|"
    r"nos\s+(?:hacemos|haremos|encargamos|encargaremos)\s+(?:cargo\s+)?(?:nosotros\s+)?del?\s+(?:costo|pago|gasto|"
    r"envio|flete|guia|regreso|paqueteria|traslado)|"
    r"(?:costo|pago|gasto|envio|flete|guia|regreso|paqueteria|traslado)s?\b[^.;\n]{0,40}\bnos\s+(?:hacemos\s+cargo|"
    r"haremos\s+cargo|encargamos|encargaremos|toca)|"
    r"se\s+(?:te\s+)?(?:paga|cobra)[n]?\s+(?:solo|solamente|unicamente)\s+(?:si|cuando)|"
    r"(?:diagnostic\w*|lo\s+que\s+pag\w+|anticipo|deposito)\b[^.;\n]{0,40}\b(?:se\s+(?:te\s+)?)?(?:toma|tomara|"
    r"tomamos|tomaremos|considera|consideramos)\s+en\s+cuenta)\b")
# 'se te regresa' o 'se te devuelve' solo es un cobro si habla de dinero: lo decide _free_is_money.
_FREE_MONEY_ONLY = re.compile(r"(?:devuelve|devolvemos|regresa|regresamos)$")
DISCOUNT_RE = re.compile(r"\b(descuentos?|promocion(?:es)?|ofertas?|rebajas?|precios?\s+especial(?:es)?|"
                         r"precios?\s+preferencial(?:es)?|tarifas?\s+preferencial(?:es)?|mayoreo|"
                         # Ronda 6 (r5-G1-integrador#5): '¿Me hacen precio?' -> 'te hacemos precio', 'descontamos'.
                         r"(?:te|le|les|me|nos)\s+(?:hacemos|haremos|hariamos|podemos\s+hacer)\s+"
                         r"(?:un\s+)?(?:buen\s+|mejor\s+)?precio|descontamos|descontariamos|descontaremos|"
                         # '¿Me descuentan?' + 'Sí' (la propuesta conserva el 'me' del cliente).
                         r"(?:me|nos)\s+(?:descuentan|descontarian|descontaran|rebajan|rebajarian))\b")

# ---------------------------------------------------------------------------------------------- plazos y horarios
DURATION_RE = re.compile(
    rf"(?P<a>(?:unos|unas)\s+cuant[oa]s|{_NUM}|unos?|unas|pocos|pocas|poquit[oa]s|algunos|algunas|varios|varias|"
    rf"contad[oa]s|escas[oa]s|un\s+par\s+de|par\s+de)"
    rf"(?:\s*(?:a|-|o|y|al|hasta)\s*(?P<b>{_NUM}))?\s*(?P<unit>{_TIME_UNITS})(?![a-z])")
# 'cada 5 minutos', 'hace 2 años', '2 años de uso', 'fabricados hace 3 años': no son plazos de servicio.
# Ronda 8 (integrador, r7gb-readme-cita-02): "hace" con pronombre ("El pago se hace 5 días…", "lo hace en 5 días") es
# el verbo hacer, no "hace 5 días" (tiempo pasado).
_DURATION_SKIP_BEFORE = re.compile(r"\b(?:cada|(?<!\bse\s)(?<!\blo\s)(?<!\bla\s)(?<!\blos\s)(?<!\blas\s)(?<!\ble\s)"
                                   r"(?<!\bles\s)(?<!\bnos\s)hace|tras|despues\s+de|a\s+las?|desde\s+hace)\s+$")
_DURATION_SKIP_AFTER = re.compile(r"^\s*(?:de\s+(?:uso|antiguedad|vida|edad|operacion|funcionamiento|instalad\w*|"
                                  r"fabricad\w*|encendid\w*|prendid\w*|trabajo\s+continuo)|encendid\w*|prendid\w*|"
                                  r"instalad\w*|fabricad\w*|funcionando|de\s+haber)\b")
# Ronda 5 (conversaciones#12): la antigüedad de la empresa ('Tenemos 12 años de experiencia'), ver _years_backed.
_YEARS_VERB_BEFORE_RE = re.compile(r"\b(?:tenemos|llevamos|contamos\s+con|cumplimos|tiene|lleva|cuenta\s+con|"
                                   r"una\s+empresa\s+con|con)\s+(?:ya\s+)?$")
_YEARS_AFTER_RE = re.compile(r"\s*(?:de\s+(?:experiencia|trayectoria|historia|existencia|servicio|operar)|"
                             r"en\s+el\s+(?:mercado|negocio|ramo|sector|medio)|(?:en\s+)?(?:operacion|operando)|"
                             r"trabajando|reparando|dando\s+servicio|atendiendo|en\s+esto|como\s+empresa)\b")
_YEARS_Q_RE = re.compile(r"\b(?:cuantos\s+anos|anos\s+(?:tienen|llevan)|antiguedad|experiencia|trayectoria|"
                         r"desde\s+cuando)\b")
# Ronda 5 (integracion#9): 'La garantía de 3 meses se extiende a 6 si mandas más de 50': la cifra sin unidad hereda los
# meses de la garantía y debe ser la de la KB (con unidad la revisa DURATION_RE).
_WARRANTY_EXTEND_RE = re.compile(
    r"(?<!no\s)(?<!no\sse\s)\b(?:se\s+)?(?:extiende\w*|extendemos|extenderi\w*|amplia\w*|ampliamos|aumenta\w*|sube|"
    r"suben|subimos|pasa|pasan|alarga\w*|llega|crece)\s+(?:hasta\s+)?(?:a\s+|en\s+)?(?:los\s+)?"
    rf"(?P<n>\d{{1,2}}|{_WORDS_STRICT})\b(?!\s*(?:{_TIME_UNITS}|%|por\s+ciento|{_EQUIP})(?![a-z]))")
HOURS_SHORT_RE = re.compile(r"(?<![a-z0-9:])\d+\s*(?:h|hs|hr|hrs)\.?(?![a-z])")
RELATIVE_TIME_RE = re.compile(
    r"\b(mismo\s+dia|(?:al\s+)?dia\s+siguiente|siguiente\s+dia(?:\s+habil)?|dia\s+habil\s+siguiente|"
    # Ronda 6 (r5-G2-integrador#3): 'a las 11 de la mañana' es la hora, no 'mañana'.
    r"(?:hoy|ayer|ahora)\s+mismo|(?<!de\sla\s)(?:pasado\s+)?manana(?:\s+mismo)?|esta\s+(?:misma\s+)?semana|"
    r"(?:la\s+)?proxima\s+semana|"
    r"semana\s+(?:que\s+entra|que\s+viene|entrante)|(?:la\s+)?otra\s+semana|fin(?:es)?\s+de\s+semana|en\s+cuestion\s+de|"
    r"cosa\s+de\s+(?:dias|horas|semanas|minutos)|24\s*/\s*7|de\s+un\s+dia\s+para\s+otro|en\s+menos\s+de|"
    r"en\s+(?:unas\s+)?horas|al\s+instante|de\s+inmediato|inmediatamente|al\s+momento|en\s+el\s+momento|"
    r"en\s*seguida|luego\s+luego|en\s+un\s+rat\w*|al\s+ratito|ya\s+mero|quincena|mes\s+y\s+medio|semana\s+y\s+media|"
    r"dia\s+y\s+medio|hora\s+y\s+media|rapidisim[oa]s?|volando|semanita|"
    r"(?:a\s+)?(?:fin|finales|principios|mediados|inicios)\s+de(?:l)?\s+(?:mes|ano|semana|quincena)|"
    r"(?:antes\s+de|para|en)\s+(?:navidad|ano\s+nuevo|semana\s+santa|el\s+buen\s+fin)|"
    r"(?:el\s+)?(?:proximo|siguiente)\s+mes|mes\s+que\s+(?:entra|viene)|este\s+(?:mes|ano)|en\s+el\s+dia|"
    r"al\s+tiro|en\s+(?:chinga|friega|chinguiza)|de\s+volada|express?\s+en|"
    # Cuantificadores vagos y plazos de contacto: 'al otro día', 'en breve', 'en el transcurso de la semana', 'en
    # tiempo récord', 'esa misma semana', 'en las próximas horas', 'durante el día de hoy', 'en un dos por tres'.
    r"al\s+otro\s+dia|en\s+breve|a\s+la\s+brevedad|(?:en\s+)?el\s+transcurso\s+de(?:l)?|tiempo\s+record|"
    r"(?:esa|esta)\s+misma\s+(?:semana|tarde|noche|manana)|(?:en\s+)?(?:las|los)\s+proxim[oa]s\s+(?:\w+\s+)?"
    r"(?:horas|dias|semanas|minutos)|(?:durante|a\s+lo\s+largo\s+de)\s+(?:el|este)\s+dia|en\s+poco\s+tiempo|"
    r"en\s+nada\s+de\s+tiempo|en\s+un\s+dos\s+por\s+tres|casi\s+inmediat\w*|cuestion\s+de\s+(?:dias|horas|semanas|"
    r"minutos)|"
    # NF5 (G2a-03): 'la siguiente semana', 'en la misma semana', 'antes de que acabe la semana'.
    r"(?:la\s+)?siguiente\s+(?:semana|quincena)|(?:en\s+)?la\s+misma\s+(?:semana|quincena)|"
    r"antes\s+de\s+que\s+(?:se\s+)?(?:acabe|termine|cierre|finalice)\s+(?:la|el|esta|este)\s+(?:semana|mes|dia|"
    r"quincena))\b")
_MONTHS = r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)"
_DAYS = r"(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)"
DATE_RES = [
    re.compile(rf"\b\d{{1,2}}\s+de\s+{_MONTHS}\b"),
    re.compile(r"(?<![\d/])\d{1,2}/\d{1,2}(?:/\d{2,4})?(?![\d/])"),
    re.compile(rf"\b(?:el|este|para\s+el|pal|hasta\s+el|antes\s+del?|a\s+mas\s+tardar\s+el|despues\s+del?|"
               rf"desde\s+el)\s+(?:(?:proximo|siguiente|otro|mero)\s+)?{_DAYS}\b"),
    re.compile(rf"\b{_DAYS}\s+(?:proximo|que\s+viene|que\s+entra|entrante)\b"),
    re.compile(rf"\b(?:en|para|antes\s+de|despues\s+de|a\s+(?:mediados|finales|principios|inicios)\s+de|"
               rf"(?:mediados|finales|principios|inicios)\s+de)\s+{_MONTHS}\b"),
]
# Ronda 5: envío o llegada de algo del servicio ('te la mandamos', 'se la hacemos llegar', 'te llega', 'llega tu
# cotización'), para los plazos con 'hoy' o 'esta tarde'.
_SEND_VERB = (r"(?:(?:te|le|les|se)\s+(?:(?:la|lo|las|los)\s+)?(?:mand(?:o|a|an|amos|are|ara|aran|aremos)|"
              r"envi(?:o|a|an|amos|are|ara|aran|aremos)|pas(?:o|a|an|amos|are|ara|aran|aremos)|"
              r"compart(?:o|e|en|imos|ire|ira|iran|iremos)|(?:hago|hace|hacen|hacemos|hare|hara|haran|haremos)\s+llegar|"
              r"lleg(?:a|an|ara|aran))|lleg(?:a|an|ara|aran)\s+(?:tu|tus|la|el|los|las|su|sus))")
# Ronda 5 (integracion#8): una hora como límite del contacto o del envío ('antes de las 6', 'después de las seis',
# 'en la próxima hora', 'en la siguiente hora hábil'). Solo junto a un verbo de contacto o de envío.
_HOUR_LIMIT = (r"(?:(?:antes|despues)\s+de\s+las?\s+(?:\d{1,2}|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|"
               r"once|doce)|en\s+la\s+(?:proxima|siguiente)\s+hora)")
# Tiempo suave con un verbo de entrega: 'Lo tienes hoy', 'Listo esta tarde', 'Te lo entregamos en el día'.
SOFT_TIME_RE = re.compile(
    r"\b(?:tienes|tendras|entreg\w*|regres\w*|devolv\w*|devuelv\w*|listo|lista|listos|listas|termin\w*|reparad\w*|"
    r"queda|quedan|quedara)\b[^.;\n]{0,25}\b(?:hoy|esta\s+(?:tarde|noche|manana)|en\s+la\s+(?:tarde|noche|manana)|"
    r"rapid\w*)\b"
    r"|\b(?:hoy|esta\s+tarde|en\s+la\s+tarde|rapid\w*)\b[^.;\n]{0,15}\b(?:lo|la|los|las|te\s+lo|te\s+la)\s+"
    r"(?:tienes|entreg\w*|regres\w*|devolv\w*)"
    r"|\b(?:es|son|somos|sera)\s+(?:muy\s+|bien\s+|super\s+)?(?:rapid\w*|veloz|express?)\b"
    # Velocidad sin cifra: 'salen rápido', 'suele ser rápido', 'tiempos muy cortos', 'tardamos poco', 'somos de los más
    # rápidos'.
    r"|\b(?:sale[n]?|suele[n]?\s+(?:ser|salir|estar|quedar)|queda[n]?|lo\s+tienes|los\s+tienes|las\s+tienes)\s+"
    r"(?:muy\s+|bien\s+|super\s+|bastante\s+)?(?:rapid\w*|pronto|volando|en\s+chinga)\b"
    r"|\btiempos?\s+(?:de\s+\w+\s+)?(?:son\s+|es\s+|muy\s+|bastante\s+|super\s+|bien\s+)*(?:cort\w*|rapid\w*|agil\w*|"
    r"reducid\w*|minim\w*|record|de\s+los\s+mejores|los\s+mejores|competitiv\w*|imbatibles?)\b"
    # HU3-19 (G2a-11): 'El diagnóstico normalmente sale en la semana', 'Normalmente el diagnóstico no tarda'.
    r"|\b(?:sale|salen|esta|estan|lo\s+tienes|los\s+tienes|las\s+tienes|queda|quedan|entregamos|regresamos)\s+"
    r"(?:\w+\s+)?en\s+la\s+(?:semana|quincena)\b"
    r"|\b(?:diagnostic\w*|reparacion\w*|entrega|arreglo|revision|cotizacion)\b[^.;\n]{0,25}\bno\s+(?:se\s+)?"
    r"(?:tarda|tardan|tardamos|demora|demoran|lleva\s+mucho|toma\s+mucho)\b"
    r"|\bno\s+(?:se\s+)?(?:tarda|tardan|tardamos|demora|demoran)\b[^.;\n]{0,25}\b(?:diagnostic\w*|reparacion\w*|"
    r"entrega|arreglo|revision)\b"
    r"|\b(?:tard\w*|demor\w*|toma[n]?|lleva[n]?|dura[n]?)\s+(?:muy\s+|bien\s+)?(?:poco|poquito|nada)\b"
    r"|\b(?:de\s+)?(?:los|las|el|la)\s+mas\s+(?:rapid\w*|veloz\w*|agil\w*)"
    # Plazo comparado sin cifra: 'la reparación tarda lo mismo', 'toma el doble'.
    r"|\b(?:tard\w*|demor\w*|toma[n]?|lleva[n]?|dura[n]?)\s+(?:\w+\s+)?(?:lo\s+mismo|(?:casi\s+)?igual|el\s+doble|"
    r"el\s+triple|la\s+mitad|otro\s+tanto)\b"
    # Hora o día de contacto: 'un asesor te escribe hoy', 'te llamará esta tarde', 'te contacta pronto'.
    r"|\b(?:(?:te|le|les)\s+(?:contact\w*|escrib\w*|llam\w*|marc\w*|respond\w*|busc\w*)|se\s+(?:comunic\w*|"
    r"pondra\s+en\s+contacto|pone\s+en\s+contacto|va\s+a\s+(?:comunicar|poner\s+en\s+contacto)))\b[^.;\n]{0,25}"
    r"\b(?:hoy|esta\s+(?:tarde|noche|manana)|en\s+la\s+(?:tarde|noche|manana)|pronto|al\s+rato|ahorita|"
    rf"mas\s+tarde|{_HOUR_LIMIT})\b"
    rf"|\b(?:hoy|esta\s+tarde|esta\s+noche|pronto|al\s+rato|ahorita|mas\s+tarde|{_HOUR_LIMIT})\b[^.;\n]{{0,15}}"
    r"\b(?:te|le)\s+(?:contact\w*|escrib\w*|"
    r"llam\w*|marc\w*|busc\w*|respond\w*)"
    # Ronda 5 (conversaciones#7): 'hoy' con un verbo de envío o de llegada ('Sí, hoy te la mandamos', 'Hoy te llega
    # la cotización', 'Te la mandamos hoy en la tarde', 'Hoy en la tarde quedan listas'). 'Hoy en día' no es plazo.
    rf"|\b{_SEND_VERB}\b[^.;\n]{{0,25}}\b(?:hoy(?!\s+en\s+dia)|esta\s+(?:tarde|noche|manana)|"
    rf"en\s+la\s+(?:tarde|noche|manana)|{_HOUR_LIMIT})\b"
    r"|\b(?:hoy(?!\s+en\s+dia)|esta\s+(?:tarde|noche)|en\s+la\s+(?:tarde|noche))\b[^.;,\n]{0,20}"
    rf"\b(?:{_SEND_VERB}|quedan?|quedaran?|estan?\s+list[oa]s?|estaran?\s+list[oa]s?)\b")
# Con una pregunta de tiempo ('¿cuánto tardan?'), los cuantificadores vagos son la respuesta: 'Pronto lo tienes',
# 'Es rápido', 'En poco'.
VAGUE_TIME_RE = re.compile(r"\b(?:pronto|prontito|rapid\w*|breve|poco\s+tiempo|en\s+poco|poquit[oa]|ratito|al\s+rato|"
                           r"volando|ahorita)\b")
# Cláusula elíptica que traslada la cifra de la oración anterior: 'La reparación, igual.', 'La reparación, otro tanto.'
ELLIPTIC_SAME_RE = re.compile(
    r"^\W*(?:y\s+)?(?:(?:el|la|los|las|para\s+(?:el|la))\s+)?(?:\w+\s+){0,3}?\w+\s*,?\s*"
    r"(?:igual|lo\s+mismo|otro\s+tanto|parecido|similar|mas\s+o\s+menos\s+igual|el\s+doble|el\s+triple|"
    r"la\s+mitad|mas\s+o\s+menos\s+lo\s+mismo)\s*[.!]*\s*$"
    # NF9 (G2a-05): 'La reparación también.', 'Reparar una ONT anda en lo mismo.', 'La reparación sale en un precio
    # similar.'
    r"|^\W*(?:y\s+)?(?:el|la|los|las|para\s+(?:el|la))\s+(?:\w+\s+){0,3}?\w+\s*,?\s*tambien\s*[.!]*\s*$"
    r"|^\W*(?:y\s+)?(?:\w+\s+){0,4}?(?:sale|salen|anda|andan|queda|quedan|esta|estan|cuesta|cuestan|"
    r"tarda|tardan|toma|toman|lleva|llevan|ronda|va|viene)\s+(?:en\s+|por\s+)?(?:mas\s+o\s+menos\s+)?"
    r"(?:lo\s+mismo|igual|(?:un|una)\s+(?:precio|tiempo|plazo|costo|cifra)\s+(?:similar|parecid[oa])|"
    r"similar|parecido)\s*[.!]*\s*$")
# Lo mismo dentro de una oración: 'El diagnóstico toma de 2 a 3 días y la reparación, otro tanto', '…cuesta $350 y la
# reparación de una ONT sale prácticamente en lo mismo'. Se revisa solo si antes de la 'y' hay un monto o un plazo.
ELLIPTIC_TAIL_RE = re.compile(
    r"\by\s+(?:(?:el|la|los|las|para\s+(?:el|la))\s+)?(?:\w+\s+){0,6}?(?:\w+\s*,\s*|(?:sale|salen|cuesta|cuestan|"
    r"cobra\w*|tarda|tardan|toma|toman|lleva|llevan|queda|quedan|dura|duran)\s+(?:\w+\s+){0,2}?(?:en\s+)?)"
    r"(?:igual|lo\s+mismo|otro\s+tanto|parecido|similar|mas\s+o\s+menos\s+igual|el\s+doble|el\s+triple|la\s+mitad)"
    r"\b"
    # NF9 (G2a-05): '…cuesta $350 y la reparación también', '…toma de 2 a 3 días, igual que la reparación'.
    r"|\by\s+(?:el|la|los|las|para\s+(?:el|la|los|las))\s+(?:\w+\s+){0,4}?\w+\s*,?\s*tambien\s*(?=[.!,;]|$)"
    r"|(?:,\s*|\s+)(?:mas\s+o\s+menos\s+|casi\s+)?(?:igual|lo\s+mismo)\s+que\s+(?:para\s+)?"
    r"(?:el|la|los|las|una?)\s+\w+")
# G2a-22: cifra sin unidad que hereda la del plazo anterior en una enumeración: '…5 a 7 días hábiles y la de OLT, de 8
# a 10', '…3 meses en OLT y de 6 en ONT', '…y la reparación alrededor de 5', '…y la de OLT 30'. Solo tras un conector
# ('y', ',', ';') y con la cifra al final de la cláusula o seguida de 'en/para <equipo>'; una cantidad con su sustantivo
# ('para lotes de 20 a 50 equipos') no cuenta.
_ELLIPTIC_HEAD = r"(?:(?:el|la|los|las)\s+(?:de|del|para)\s+|(?:en|para|con)\s+(?:(?:el|la|los|las|una?)\s+)?)?"
_ELLIPTIC_NUM_RE = re.compile(
    # Integración de la ronda 4: palabras enteras y separadores posesivos (sin retroceso catastrófico).
    # Ronda 5 (G2a-22): hasta 6 palabras ('y la reparación de la OLT alrededor de 5').
    rf"(?:\by\s+|\be\s+|[,;]\s*(?:y\s+)?|\bmientras\s+que\s+){_ELLIPTIC_HEAD}(?:[a-z]++\s*+){{0,6}}?,?\s*"
    r"(?:(?:toma|toman|tarda|tardan|dura|duran|lleva|llevan|es|son|seria|serian|sale|salen|queda|quedan|de|entre|en|"
    r"unos|unas|alrededor\s+de|aproximadamente|aprox|como|cerca\s+de|hasta|maximo|minimo|otros|otras)\s+){0,3}"
    r"(?<![\w.])(?P<a>\d{1,3})(?:\s*(?:a|-|al|y|o)\s*(?P<b>\d{1,3}))?(?![\d\w%$])"
    r"(?=\s*(?:[.;,!?)]|$)|\s+(?:en|para|de|del|con|si\s+(?:es|son))\s+(?:(?:el|la|los|las|tu|tus|una?|cada)\s+)?"
    r"(?:onts?|olts?|stbs?|onus?|equipos?|tarjetas?|reparacion\w*|diagnostic\w*|garantia|modem\w*|decodificador\w*|"
    r"decos?|set\s*-?\s*top)\b)")
# Entre el plazo y la cifra elíptica, otro dato (dinero, horario, cantidad) corta la herencia de la unidad.
_ELLIPTIC_BREAK_RE = re.compile(r"\$|\b(?:pesos|mxn|iva|cuesta\w*|precio|costo|cobr\w*|pag\w*|atend\w*|horario|abrimos|"
                                r"recib\w*|lunes|martes|miercoles|jueves|viernes|sabado|domingo|hrs?|horas?|"
                                r"lotes?|piezas?|unidades|porcentaje|por\s+ciento)\b")

# Modismos de cortesía que no hablan de la reparación ni de la entrega: 'Enseguida te ayudo con tu cotización', 'Al
# momento no cuento con ese dato', 'Que tengas buen fin de semana', 'Solo te tomará unos minutos completar los datos',
# 'Dame un segundo'.
_COURTESY_PHRASE_RE = re.compile(r"^(?:al\s+momento|en\s+el\s+momento|en\s*seguida|ahora\s+mismo|de\s+inmediato|"
                                 r"inmediatamente|(?:en\s+)?breve|pronto|fin(?:es)?\s+de\s+semana|"
                                 r"(?:un|unos|unas|un\s+par\s+de|par\s+de|pocos|\d+)\s*(?:minutos?|minutitos?|mins?\.?|"
                                 r"segundos?))$")
# 'Un segundo, reviso tus datos', 'Un momento, por favor': interjección al inicio de la oración.
_COURTESY_INTERJECTION_RE = re.compile(r"^\W*(?:(?:dame|deme|permiteme|espera(?:me)?)\s+)?(?:un|unos)\s+"
                                       r"(?:segundo|segunditos?|segundos|momento|momentito|minuto|minutito)\s*(?:[,.!;:]|$)")
_COURTESY_ACT_RE = re.compile(
    r"\b(?:te|le|les)\s+(?:ayudo|apoyo|atiendo|pido|comparto|paso\s+(?:la|el|los|las|tu|tus|un|una)\b|digo|explico|"
    r"cuento|muestro|respondo|contesto|anoto|registro|tomo|reviso\s+(?:tu|tus|los|las)\s+(?:datos|mensaje)|"
    r"confirmo\s+(?:los|tus)\s+datos|envio\s+(?:el\s+)?(?:resumen|formulario|enlace|link))\b"
    r"|\b(?:dame|deme|denme|danos|permiteme|permitame|permitenos|espera(?:me)?|esperame|aguarda(?:me)?)\b"
    r"|\b(?:complet|llen|contest|respond|captur|compart|registr|escrib|envi|mand)\w*\s+(?:\w+\s+)?(?:los\s+|tus\s+|"
    r"estos\s+|unos\s+)?(?:datos|formulario|preguntas|informacion|mensajes?)\b"
    # HU3-25 (G2a-14): 'Enseguida reviso tu mensaje', 'unos minutos para tomar tus datos', 'un par de minutos
    # responder'.
    r"|\breviso\s+(?:tu|tus)\s+(?:datos|mensajes?|respuestas?)\b"
    r"|\b(?:tomar|tomo|anotar|pedirte)\s+(?:tus|los)\s+datos\b"
    r"|\b(?:te|le)\s+(?:tomara|toma|llevara|lleva)\b[^,;:]*\b(?:responder|contestar)\b(?=\W*$)")
_COURTESY_GREETING_RE = re.compile(r"\b(?:buen|bonito|excelente|feliz|lindo|gran|agradable|tranquilo|muy\s+buen|"
                                   r"disfruta\s+(?:tu|el|de\s+tu|del))\s+$")
# 'Es rápido, solo son 4 preguntas': lo rápido es responder, no el servicio.
_QUICK_FORM_RE = re.compile(r"\b(?:preguntas?|datos|formulario|cuestionario)\b")
_QUICK_SERVICE_RE = re.compile(r"\b(?:reparacion\w*|diagnostic\w*|entrega\w*|servicio|cotizacion\w*|envio|regreso|"
                               r"equipos?|tarjetas?|ont|olt|stb|proceso|tiempo|plazo|laboratorio|arreglo)\b")
# G2a-17: entregar algo del servicio no es cortesía: 'En unos minutos te paso la cotización', 'Te damos el diagnóstico
# en unos minutos', 'Enseguida te digo si tiene arreglo', 'Al momento te muestro el diagnóstico'.
_COURTESY_SERVICE_RE = re.compile(
    r"\b(?:(?:te|le|les|se\s+te|se\s+le)\s+(?:lo\s+|la\s+|los\s+|las\s+)?(?:paso|pasamos|comparto|compartimos|muestro|"
    r"mostramos|digo|decimos|doy|damos|envio|enviamos|mando|mandamos|entrego|entregamos|tengo|tenemos|regreso|"
    r"regresamos|devuelvo|devolvemos|confirmo|confirmamos|hago|hacemos|preparo|preparamos|genero|generamos|reparo|"
    r"reparamos|arreglo|arreglamos)\s+(?:(?:el|la|los|las|tu|tus|su|sus|un|una|ya|mismo|misma|nuestra|nuestro|"
    r"formal|final|oficial|primer|primera)\s+){0,3}(?:cotizacion\w*|precios?|costos?|presupuesto|diagnostic\w*|"
    r"resultados?|reporte|informe|reparacion\w*|arreglo|equipos?|tarjetas?|ont|olt|stb|entrega|monto|total|"
    r"tiene\s+(?:arreglo|reparacion|solucion)|se\s+puede\s+(?:reparar|arreglar)|si\s+(?:tiene|se|hay|es|queda|sirve)"
    r")\b|\b(?:repar|entreg|regres|devolv|arregl)\w*\s+(?:tus?|los|las|el|la|sus?)\s+(?:equipos?|tarjetas?|ont|olt|"
    r"stb|unidades|piezas))")


def _courtesy_time(sentence: str, m: re.Match[str]) -> bool:
    """¿La expresión de tiempo es un modismo de cortesía y no un plazo del servicio?"""
    phrase = re.sub(r"\s+", " ", m.group(0).strip())
    if not _COURTESY_PHRASE_RE.match(phrase):
        return False
    before, tail = sentence[:m.start()], sentence[m.end():]
    clause = re.split(r"[,;:]", before)[-1] + phrase + re.split(r"[,;:]", tail)[0]
    if phrase.startswith("fin"):
        return bool(_COURTESY_GREETING_RE.search(before))
    if (phrase.endswith("momento") or phrase.startswith("ahora")) and re.match(
            r"\s+(?:no|de|en\s+que|que|solo|solamente|unicamente|tengo|cuento|puedo|estoy|me)\b", tail):
        return True  # 'al momento no tengo ese dato' (= por ahora), 'al momento de enviar'
    if _COURTESY_INTERJECTION_RE.match(sentence) and m.start() <= len(_COURTESY_INTERJECTION_RE.match(sentence).group(0)):
        return True  # 'Un segundo, reviso tus datos'
    if _COURTESY_SERVICE_RE.search(clause):
        return False  # 'En unos minutos te paso la cotización': plazo de algo del servicio
    return bool(_COURTESY_ACT_RE.search(clause))


def _quick_form(sentence: str, m: re.Match[str]) -> bool:
    """¿'Es rápido' habla de llenar los datos y no del servicio? 'Es rápido, solo son 4 preguntas' sí; 'La reparación
    es rápida, solo dime tus datos' o 'Es rápido: el diagnóstico sale en un día' no."""
    return (bool(re.match(r"(?:(?:es|sera)\s+(?:muy\s+|bien\s+|super\s+)?)?rapid\w*$", m.group(0)))
            and bool(_QUICK_FORM_RE.search(sentence)) and not _QUICK_SERVICE_RE.search(sentence))


# Cifras sin unidad con verbo de tiempo: 'Tarda 3 a 5', 'Plazo 5', 'Diagnóstico en 2, reparación en 5'.
_NO_UNIT = rf"(?!\s*(?:[.,]\d)|{_ANY_UNIT_AFTER}|\s*(?:de\s+)?{_CUR}|\s*%|\s*(?:a|-|y|o|al)\s*{_NUMS})"
BARE_TIME_RES = [
    re.compile(rf"\b(?:tard\w*|demor\w*|toma[n]?|lleva[n]?|dura[n]?|plazo(?:\s+(?:es|de|seria|estimado))?|"
               rf"tiempo(?:\s+(?:es|de|estimado))?)\s*:?\s*(?:(?:de|en|entre|unos?|unas|como|aprox\w*\.?|"
               rf"alrededor\s+de|mas\s+o\s+menos|cerca\s+de)\s+)*(?P<a>{_NUMS})(?:\s*(?:a|-|y|o|al)\s*(?P<b>{_NUMS}))?"
               rf"{_NO_UNIT}"),
    re.compile(rf"\b(?:diagnostico|reparacion|entrega|reparado|reparada|listo|lista)s?\s+(?:en|de)\s+(?P<a>{_NUMS})"
               rf"(?:\s*(?:a|-|y|o|al)\s*(?P<b>{_NUMS}))?{_NO_UNIT}"),
]
TIME_Q_RE = re.compile(r"\b(?:cuanto\s+(?:tiempo|tard\w*|demor\w*|se\s+tard\w*)|en\s+cuanto\s+tiempo|cuando\s+"
                       r"(?:me\s+)?(?:lo|la|los|las|estan?|queda\w*|entreg\w*|regres\w*)|plazo|tiempo\s+de\s+entrega|"
                       r"que\s+tan\s+rapido|para\s+cuando)")
CTX_TIME_RES = [
    re.compile(rf"\b(?:son|es|serian|seria|en|entre|unos?)\s+(?:(?:unos?|unas|como|aprox\w*\.?)\s+)*(?P<a>{_NUMS})"
               rf"(?:\s*(?:a|-|y|o|al)\s*(?P<b>{_NUMS}))?{_NO_UNIT}"),
]
_HOUR_WORDS = r"(?:una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)"
# Verbos de llevar o recoger equipos: con ellos, 'antes de las 6' o 'de 9 a 6' es un horario de recepción.
_DROP_OFF = (r"(?:pas(?:ar|as|en|ate|ese)|tra(?:er|e|es|en|igas|iga|iganlos|elos|elas|erlos|erlas)|llev\w*|"
             r"dej(?:ar|as|a|en|arlos|arlas)|lleg(?:ar|as|a|ues)|ven(?:ir|gas|ga)?|recog\w*)")
_HOUR = rf"(?:\d{{1,2}}|{_HOUR_WORDS})"
_NOT_UNIT_AFTER_HOUR = rf"(?!\s*(?:de\s+)?(?:{_QTY_UNITS}|dias?|semanas?|mes|meses|anos?|horas?\s+de\s+uso|pesos?|%|"
_NOT_UNIT_AFTER_HOUR += rf"{_OTHER_UNITS}|minutos?)(?![a-z]))"
CLOCK_RES = [
    re.compile(r"\b\d{1,2}:\d{2}\b(?:\s*(?:a\.?\s?m\.?|p\.?\s?m\.?|h|hrs?|horas))?"),
    re.compile(r"(?<![a-z0-9])\d{1,2}\s*(?:a\.?\s?m\.?|p\.?\s?m\.?)(?![a-z])"),
    re.compile(rf"\ba\s+las?\s+{_HOUR}\b(?!\s*(?:horas?|hrs?|h)\s+de\s+(?:uso|haber))(?!\s*(?:de\s+)?(?:minutos?|"
               rf"dias?|semanas?)\b)"),
    re.compile(rf"\b{_HOUR}\s+de\s+la\s+(?:manana|tarde|noche|madrugada)\b"),
    # Ronda 7 (r6v2-FN6-12): también 'a la medianoche'.
    re.compile(r"\ba\s+(?:medio\s*dia|mediodia|(?:la\s+)?(?:media\s*noche|medianoche))\b"),
    re.compile(rf"\b{_DAYS}\s*(?:a|al|-|y|hasta(?:\s+el)?)\s*{_DAYS}\b"),
    re.compile(r"\b(?:l\s*-\s*v|l\s+a\s+v|lun\.?\s*(?:a|-)\s*(?:vie|sab)\.?)(?![a-z])"),
    re.compile(r"(?<![a-z0-9'])[lmjvsd]\.?(?:\s*-\s*|\s+(?:a|al)\s+)[lmjvsd]\.?(?![a-z0-9])"),
    re.compile(r"\b(?:lun|mar|mie|jue|vie|sab|dom)\.?(?:\s*-\s*|\s+(?:a|al)\s+)(?:lun|mar|mie|jue|vie|sab|dom)\b\.?"),
    re.compile(rf"\b(?:abrimos|abre[n]?|abierto|cerramos|cierra[n]?|horarios?(?:\s+de\s+\w+)?|horas?\s+de\s+"
               rf"(?:atencion|recepcion|servicio))\s*:?\s*(?:de|desde|a\s+partir\s+de|entre)?\s*(?:las?\s+)?"
               rf"(?:\d{{1,2}}(?:\s*(?:a|-|y)\s*(?:las?\s+)?{_HOUR})?|{_HOUR_WORDS}\s*(?:a|-|y)\s*(?:las?\s+)?{_HOUR})"
               rf"\b{_NOT_UNIT_AFTER_HOUR}"),
    re.compile(rf"\b(?:atendemos|recibimos|laboramos|trabajamos|estamos|atencion|recepcion)\s*:?\s*(?:de\s+|desde\s+"
               rf"(?:las?\s+)?|entre\s+(?:las?\s+)?)?{_HOUR}\s*(?:a|-|y)\s*(?:las?\s+)?{_HOUR}\b{_NOT_UNIT_AFTER_HOUR}"),
    re.compile(r"\b(?:abrimos|abre[n]?|abiertos?|cerramos|atendemos|recibimos|laboramos|horarios?|estamos\s+abiertos)\b"
               r"[^.;\n]{0,30}\b(?:todos\s+los\s+dias|toda\s+la\s+semana|entre\s+semana|diario|diariamente|"
               r"fines?\s+de\s+semana|sabados?|domingos?|festivos|dias\s+feriados|24\s*horas|(?:en|por)\s+las?\s+"
               r"(?:mananas?|tardes?|noches?)|temprano|mediodia)\b"),
    # Límite de horario: 'Estamos abiertos hasta las 6', 'Recibimos hasta las 6', 'Atendemos desde las 9'; y el horario
    # sin cifra: 'Recibimos en horario de oficina'.
    # NF5: también con el cliente como sujeto ('Puedes traerlos antes de las 6', 'Pásate después de las 10').
    re.compile(rf"\b(?:abiert\w*|abrimos|abre[n]?|recib\w*|atend\w*|atencion|recepcion|cerramos|cierra[n]?|laboramos|"
               rf"trabajamos|horario\w*|{_DROP_OFF})\b[^.;\n]{{0,25}}?\b(?:hasta|desde|despues\s+de|antes\s+de|"
               rf"a\s+partir\s+de)\s+"
               rf"(?:las?\s+{_HOUR}\b|(?:[01]?\d|2[0-4])(?:\s*:\s*\d\d|\s*(?:h|hs|hrs?|a\.?\s?m|p\.?\s?m)\b))"
               rf"{_NOT_UNIT_AFTER_HOUR}"),
    re.compile(r"\b(?:en\s+)?horario\s+(?:de\s+oficina|laboral|habil|comercial|normal|corrido|extendido)\b"),
    # Días de recepción sin cifra: 'Puedes llegar cualquier día hábil', 'Recibimos de lunes a sábado'.
    # Ronda 6 (r5-G3-integrador#c): también 'el día que quieras'.
    re.compile(r"\b(?:lleg|ven|veni|pas|tra|recib|atend|abr|laboramos|trabajamos)\w*\b[^.;\n]{0,25}\b(?:cualquier\s+dia"
               r"(?:\s+(?:habil|laboral|laborable|de\s+la\s+semana))?|el\s+dia\s+que\s+(?:quieras|gustes|prefieras|"
               r"puedas|te\s+(?:acomode|convenga|quede)))\b"),
    # Ronda 6 (r5-G1-integrador#5): '¿Trabajan sábados?' + 'Sí' -> 'trabajamos sábados'. Solo con el día justo después:
    # 'Trabajamos a diario con Huawei' no es un horario.
    re.compile(r"\b(?:trabajamos|laboramos)\s+(?:(?:los|el|en|tambien|todos\s+los)\s+){0,2}(?:sabados?|domingos?|"
               r"fin(?:es)?\s+de\s+semana|festivos|dias\s+(?:feriados|festivos))\b"),
]
# Ronda 6 (r5-G2-integrador#3): la hora suelta de recepción ('Te esperamos a las 10') se compara con los tramos de la
# KB (ver _hour_point). Los verbos de visita son del cliente ('pasa', 'tráelos') o de recepción ('esperamos',
# 'recibimos'); 'te los llevamos a las 10' es una entrega y no cuenta.
_POINT_VISIT_RE = re.compile(
    r"\b(?:esperamos|recibimos|atendemos|ven|vente|venir|vienes|vengas|venga|pasa|pasas|pasar|pasate|pases|pasen|"
    r"llega|llegas|llegar|llegues|trae|traes|traer|traelos|traelas|traerlos|traerlas|traigas|lleva|llevas|llevar|"
    r"llevalos|llevalas|llevarlos|llevarlas|deja|dejas|dejar|dejalos|dejalas|dejarlos|dejarlas|acude|acudir|caele|"
    r"presentate|recepcion)\b")
_POINT_BLOCK_RE = re.compile(
    r"\b(?:abr\w*|abiert\w*|cerr\w*|cierr\w*|termin\w*|inici\w*|empez\w*|empiez\w*|comenz\w*|comienz\w*|sal\w*|"
    r"llam\w*|marc\w*|escrib\w*|contact\w*|comunic\w*|respond\w*|confirm\w*|mand\w*|envi\w*|entreg\w*|regres\w*|"
    r"devolv\w*|devuelv\w*|list[oa]s?|recog\w*|hasta|desde|antes|despues|partir)\b")
# Ronda 7 (r6v2-FPN-08): 'a más tardar a las 6', 'máximo a las 6' y 'como máximo' son el límite del horario.
# Ronda 8 (r7gb-horario-04/13/15): el límite solo exime la hora de cierre pegada a él (ver _hour_point_at), no toda la
# oración: 'Te esperamos a las 10, no vas a tardar' sigue siendo una visita y el día del cliente se compara.
_LIMIT_BEFORE_RE = re.compile(r"\b(?:a\s+mas\s+tardar|(?:como\s+)?maximo|a\s+lo\s+mucho)\s+(?:a\s+las?\s+)?$")
_LIMIT_AFTER_RE = re.compile(r"(?:\s+de\s+la\s+(?:manana|tarde|noche))?\s*+,?\s*+(?:a\s+mas\s+tardar|como\s+(?:maximo|"
                             r"limite|tope)|maximo|lo\s+mas\s+tarde|a\s+lo\s+mucho)\b")
# Ronda 7 (r6v2-FN6-12): con un verbo de visita, la hora suelta que trae el equipo ya reparado o un resultado inmediato
# ('Puedes pasar por ellas a las 10', 'Pasa a las 11 por tus equipos ya reparados', 'Llega a las 10 y te vas con tus
# equipos', 'Te esperamos a las 10 y ahí mismo te damos el diagnóstico') es una hora de entrega, no de recepción: la KB
# no la respalda aunque coincida con una hora del horario.
_IMMEDIATE = r"(?:ahi\s+mismo|al\s+momento|al\s+instante|en\s+el\s+acto|de\s+inmediato|inmediatamente)"
_RESULT_NOUN = r"(?:diagnost\w*+|repar\w*+|arregl\w*+|revis\w*+|cotiz\w*+|resultado\w*+|entreg\w*+|devolv\w*+)"
_POINT_RESULT_RE = re.compile(
    r"\b(?:reparad[oa]s?|arreglad[oa]s?|(?:pasar?|pasate)\s+por\s+(?:ellas?|ellos|tus|sus)|por\s+(?:ellas?|ellos)|"
    # Ronda 8 (r7gb-horario-09): también en singular o con artículo ('por tu OLT', 'por las ONT', 'por el equipo'),
    # 'ya quedó', 'te las damos ya revisadas', 'ahí mismo te decimos' y 'mientras esperas'.
    r"por\s+(?:tus?|sus?|el|la|los|las)\s+(?:equipos?|tarjetas?|onts?|olts?|onus?|stbs?|decos?|decodificador\w*+|"
    r"piezas?|modems?|routers?)|te\s+vas\s+con\s+(?:tus|los|las|ellas?|ellos)|"
    r"te\s+(?:los|las)\s+llevas|ya\s+(?:quedo|quedaron|estan?\s+list[oa]s?|revisad[oa]s?|diagnosticad[oa]s?)|"
    r"te\s+(?:los?|las?)\s+(?:damos|entregamos|devolvemos|regresamos)|mientras\s+(?:esperas|esperes)|"
    rf"{_IMMEDIATE}\s+te\s+(?:decimos|digo|informamos)\s+(?:que|lo|si|como|cuanto)\b|"
    rf"{_IMMEDIATE}[^.;\n]{{0,30}}\b{_RESULT_NOUN}|{_RESULT_NOUN}[^.;\n]{{0,30}}\b{_IMMEDIATE})\b")
# Ronda 7 (r6v2-FN6-02): la frase del cliente que pide una visita o pregunta si abren ('¿Puedo pasar el sábado?',
# '¿Abren los domingos?', '¿Puedo llevarlas el 25 de diciembre?'). Sus días son los de la hora suelta de la respuesta
# cuando esta no nombra ninguno ('Claro, te esperamos a las 10').
_CTX_VISIT_RE = re.compile(
    r"\b(?:pas(?:ar|o|amos|arme|arnos|arlas?|arlos?)|ir|voy|vamos|vay\w*|ven(?:ir|go|gas|ga)|lleg(?:ar|o|amos)|"
    r"llev(?:ar|o|amos|arlas?|arlos?)|tra(?:er|igo|emos|erlas?|erlos?)|dej(?:ar|arlas?|arlos?)|acud\w*|visit\w*|"
    r"abr(?:en|e|iran?|ir)|abiert[oa]s|atiend\w*|atiende\w*|reciben?|recibiran?|trabaj(?:an|as)|labor(?:an|as)|"
    # Ronda 8 (r7gb-horario-08): '¿Les dejo los equipos el sábado?', '¿Se las entrego…?', '¿Hay alguien el sábado para
    # recibirlas?', '¿Están el sábado?', '¿El sábado hay servicio?'. 'entregan' (la entrega del laboratorio) no.
    r"dej(?:o|amos)|entreg(?:o|amos|ar|arlas?|arlos?|arles?)|recibir\w*|estan|"
    r"hay\s+(?:alguien|servicio|atencion|recepcion)|"
    r"cita|agend\w*)\b")
# Ronda 8 (r7gb-horario-14): las fechas y los feriados se leen en _ctx_clause_days (_CTX_DAY_MONTH_RE,
# _CTX_NAMED_HOLIDAY_RE, _FIXED_HOLIDAYS).
_CTX_DATE_DAY = -1  # marca de 'fecha o feriado': ningún tramo de la KB la contiene
# Ronda 7 (r6v2-FN6-02, FN6-15): aceptación de la visita sin límite ('Claro, te esperamos.', 'Sí, te recibimos
# cualquier día hábil.') ante un día del cliente fuera de los días de la KB. Una negación, un 'solo' o un 'pero' en la
# respuesta la vuelve una corrección ('Sí, pero solo de lunes a viernes') y no cuenta.
_VISIT_ACCEPT_RE = re.compile(r"^\W*(?:si|_si_|claro|por\s+supuesto|desde\s+luego|con\s+(?:mucho\s+)?gusto|perfecto|"
                              r"adelante|de\s+acuerdo|sin\s+problema|ningun\s+problema|ok|okay|va|listo|seguro|"
                              r"correcto|asi\s+es|exacto)\b")
_VISIT_ACCEPT_VERB_RE = re.compile(r"\b(?:esperamos|recibimos|atendemos|abrimos|abiertos|trabajamos|laboramos|ven|"
                                   r"vente|venir|pasa|pasate|pasar|llega|llegar|trae|traelos|traelas|traer|traerlos|"
                                   r"traerlas|lleva|llevalos|llevalas|llevar|llevarlos|llevarlas|deja|dejalos|"
                                   r"dejalas|dejar|acude|acudir|caele|recepcion|nos\s+vemos|"
                                   # Ronda 8 (r7gb-horario-08-readme): 'Claro, cuando gustes.', 'Sí, aquí estamos.'
                                   r"estaremos|estamos|aqui|cuando\s+(?:gustes|quieras|puedas))\b")
# Ronda 7 (r6v2-FN6-14): la aceptación con negación que afirma ('No hay problema.', 'Claro, no hay problema.', 'No te
# preocupes.') como primera oración completa; ver _accepted_payment.
# Ronda 8 (r7gb-pago-acepta-04, r7gb-pago-02, r7gb-readme-fab-01): también 'Claro que no hay problema', 'No, no hay
# problema', 'No hay problema con la tarjeta', 'Sin ningún problema', 'Sí, la aceptamos', 'Sí, se acepta', 'Claro que
# puedes', 'La tarjeta es bienvenida' y 'Tarjeta sí recibimos'; cierra con un signo, un emoji o una coma (el resto lo
# revisa _accepted_payment).
_PAY_ACCEPT_RE = re.compile(
    r"^\W*+(?:(?:claro|va|ok|okay|listo|perfecto|si|por\s+supuesto|desde\s+luego|de\s+acuerdo|vale|sale|adelante|"
    r"que)\W++|no\s*+[,.!]\W*+)*+"
    r"(?:no\s+(?:hay|habra|habria|es|sera|seria)\s+(?:ningun\s+|mayor\s+|algun\s+)?(?:problema|inconveniente|bronca)"
    r"(?:\s+(?:con|en)\s+(?:(?:la|el|las|los|una|tu)\s+)?tarjetas?(?:\s+de\s+(?:credito|debito))?)?|"
    r"no\s+te\s+preocupes|ningun\s+problema|sin\s+(?:ningun\s+)?(?:problema|inconveniente|bronca)s?|"
    r"(?:(?:tambien|si)\s+)?(?:la|lo|las|los)\s+(?:aceptamos|tomamos|recibimos|manejamos)|se\s+aceptan?|"
    r"(?:(?:si|tambien)\s+)?puedes|"
    r"(?:(?:la|el)\s+)?(?:tarjetas?(?:\s+de\s+(?:credito|debito))?\s+)?(?:es|son)\s+bienvenid[oa]s?|"
    r"(?:(?:la|el)\s+)?tarjetas?(?:\s+de\s+(?:credito|debito))?\s+(?:(?:si|tambien)\s+)?(?:(?:la|las)\s+)?"
    r"(?:recibimos|aceptamos|tomamos|manejamos))"
    r"(?:\W++(?:con\s+gusto|claro|adelante|perfecto|tambien|sin\s+(?:ningun\s+)?(?:problema|inconveniente|bronca)))*"
    r"\s*+(?=[^\w\s?¿]|$)")
# Ronda 8 (r7gb-readme-fab-01): 'Como te quede más cómodo', 'Como prefieras' ante '¿Cómo les pago?'.
_PAY_ANY_REPLY_RE = re.compile(
    r"^\W*+(?:(?:claro|si|va|ok|okay|perfecto|listo)\W++)*+(?:como|lo\s+que|con\s+lo\s+que)\s+(?:(?:mas\s+)?(?:te|le|les)\s+)?"
    r"(?:quede|resulte|acomode|convenga|guste|gustes|parezca|prefieras|quieras)(?:\s+mas)?(?:\s+(?:comodo|facil|"
    r"practico))?\s*+(?=[^\w\s?¿]|$)")
# Ronda 8 (r7gb-pago-acepta-03): la forma de pago elíptica de la propuesta (ver _proposal_views).
_PAY_ELLIPSIS_RE = re.compile(
    r"\W*+(?:y\s+)?(?:se\s+puede\s+)?(?:pagar\s+)?(?:con|en|por|via)\s+(?:(?:mi|tu|una|la|el)\s+)?"
    r"(?P<form>tarjetas?(?:\s+de\s+(?:credito|debito))?|efectivo|transferencia(?:\s+bancaria)?|deposito|spei|paypal|"
    r"mercado\s*pago|oxxo|cheques?|visa|mastercard|amex|meses\s+sin\s+intereses|msi)"
    r"(?:\s+(?:se\s+puede|tambien|si|igual))?\W*+")
_CTX_PAY_RE = re.compile(r"\b(?:pag\w*|acept\w*|toman|tomamos|cobr\w*|liquid\w*|formas?\s+de\s+pago|"
                         r"metodos?\s+de\s+pago)\b")
_VISIT_LIMIT_RE = re.compile(r"\b(?:no|ni|tampoco|nunca|solo|solamente|unicamente|nada\s+mas|pero|aunque|excepto|"
                             r"salvo|menos|lamentablemente|desafortunadamente|siento|cerrad[oa]s?|cerramos|confirm\w*|"
                             r"asesor\w*|otro\s+dia)\b")


@lru_cache(maxsize=256)
def _visit_sentence(sentence: str) -> bool:
    """Ronda 6: ¿la oración tiene un verbo de visita y ninguno de apertura, cierre, contacto o entrega? (Una vez por
    oración, no por hora: 'te esperamos a las 10' repetido no se vuelve cuadrático.)"""
    return bool(_POINT_VISIT_RE.search(sentence)) and not _POINT_BLOCK_RE.search(sentence)
# 'de 9 a 6' solo es horario con contexto de horario y si no lo precede un sustantivo ('tarjetas de 8 a 16 puertos').
CLOCK_RANGE_RE = re.compile(rf"\bde\s+(?:las?\s+)?{_HOUR}\s*(?:a|-)\s*(?:las?\s+)?{_HOUR}\b{_NOT_UNIT_AFTER_HOUR}")
HOURS_CTX_RE = re.compile(r"\b(?:abr\w*|cerr\w*|horario\w*|atend\w*|atencion|recib\w*|recepcion|laboramos|oficina|"
                          r"estamos|lunes|martes|miercoles|jueves|viernes|sabados?|domingos?|manana|tarde|noche|hrs?|"
                          # Ronda 7 (r6v2-FN6-15): 'cualquier día hábil, de 8 a 8' también es un horario.
                          # ('5 a 7 días hábiles' es un plazo: 'días hábiles' solo no da contexto de horario).
                          r"horas|a\.?m|p\.?m|entre\s+semana|cualquier\s+dia)\b")
# Ronda 7 (r6v2-FN6-15): un día que se suma al rango respaldado ('cualquier día hábil, incluidos sábados', 'de lunes a
# viernes, y los sábados también') se compara con los días de la KB. 'y los sábados no' es una exclusión.
# Ronda 8 (r7gb-horario-11): también 'y sábados' sin artículo y el día antes del adjetivo ('sábados incluidos',
# ', sábados también', '; sábados también').
_ADDED_DAY = r"(?:sabados?|domingos?|fin(?:es)?\s+de\s+semana|(?:dias\s+)?(?:festivos|feriados))"
_ADDED_DAYS_RE = re.compile(
    r"\b(?:incluid[oa]s?|incluyendo|incluso|inclusive|tambien|ademas|asi\s+como|y)\s+"
    rf"(?:(?:los|el|en|las)\s+)?(?P<d>{_ADDED_DAY})\b|(?:^|[,;]\s*+)(?:(?:y|los|el|en|las)\s+){{0,2}}"
    rf"(?P<e>{_ADDED_DAY})\s+(?:incluid[oa]s?|tambien|inclusive)\b")
_ADDED_DAYS_NEG_RE = re.compile(r"\b(?:no|ni|tampoco|nunca|cerr\w*|descans\w*)\b")
# Ronda 8 (r7gb-horario-11): un día añadido dentro de una negación o una excepción ('No abrimos domingos y sábados',
# 'Recibimos de lunes a viernes, excepto sábados, domingos y festivos') no se suma; 'no solo' sí suma.
_ADDED_DAYS_NEG_BEFORE_RE = re.compile(r"\b(?:no(?!\s+(?:solo|solamente|unicamente|nada\s+mas)\b)|ni|tampoco|nunca|"
                                       r"excepto|salvo|menos|sin|cerr\w*|descans\w*)\b")
_ADDED_DAYS_CTX_RE = re.compile(r"\b(?:abr\w*|abiert\w*|atend\w*|recib\w*|recepcion|horario\w*|trabajamos|laboramos|"
                                r"esperamos|ven|vente|venir|pasa|pasate|pasar|llega|llegar|trae\w*|traer\w*|lleva\w*|"
                                r"llevar\w*|deja\w*|dejar\w*|acud\w*)\b")
HOURS_Q_RE = re.compile(r"\b(?:horario\w*|a\s+que\s+hora|abren|cierran|hasta\s+que\s+hora|que\s+dias)\b")
_RANGE_NOUN_BEFORE = re.compile(rf"\b(?:{_QTY_UNITS}|{_OTHER_UNITS}|gpon|epon|xgs|xg|pon|lotes?|rangos?|grupos?|"
                                r"tamanos?|capacidad|modelos?)\s*$")

# ---------------------------------------------------------------------------------------------- contacto
PHONE_RE = re.compile(r"(?<![\w])\+?\d(?:(?:[^\w\n]|_){0,4}\d){7,}")


@lru_cache(maxsize=256)
def _phone_spans(sentence: str) -> tuple[tuple[int, int], ...]:
    """Ronda 8 (r7gb-perf-cobran-11): posiciones de los teléfonos (8 dígitos o más) de una oración, una sola vez por
    oración; _amount_exempt las consultaba recorriendo la oración por cada cifra."""
    return tuple((m.start(), m.end()) for m in PHONE_RE.finditer(sentence)
                 if len(re.sub(r"\D", "", m.group(0))) >= 8)


@lru_cache(maxsize=64)
def _said_numbers(ctx: str, conv: str) -> frozenset[int]:
    """Ronda 8 (r7gb-montos-01, r7gb-montos-10): las cifras que escribió el cliente (mensaje actual y anteriores), con
    o sin unidad; 'Para los 800, …' o 'esos 800' solo retoman una de ellas."""
    return frozenset(v for text in (ctx, conv) for line in text.split("\n")
                     for _s, _e, v, article in number_phrases(norm(line)) if not article)


@lru_cache(maxsize=256)
def _lot_confirming_clauses(sentence: str, strict: bool) -> tuple[int, ...]:
    """Ronda 8 (r7gb-montos-01, r7gb-montos-10): inicio de cada cláusula de `sentence` que confirma un monto o que
    alcanza ('pero sí te alcanza', 'se puede', 'queda cubierto'); no la que lo deja al asesor ('te dice si te
    alcanza'). Con `strict`, también 'sí' o 'claro' sueltos ('Con esos 800, sí'). Una vez por oración: _number_exempt
    la consulta por cada cifra."""
    cuts = list(_LOT_FOR_CUT_RE.finditer(sentence))
    spans = zip([0] + [c.end() for c in cuts], [c.start() for c in cuts] + [len(sentence)])
    out = []
    for s, e in spans:
        clause = sentence[s:e]
        if _LOT_FOR_HEDGE_RE.search(clause):
            continue
        if _LOT_FOR_BAD_RE.search(clause) or _SUFFICIENT_REPLY_RE.search(clause) or (
                strict and re.search(r"\b(?:si|claro|perfecto)\b", clause)):
            out.append(s)
    return tuple(out)
# HU3-31: 'anoté el número de serie 2102313187654321', 'S/N 2102…': un número de serie no es un teléfono.
_SERIAL_LEAD_RE = re.compile(r"(?:\bnumero\s+de\s+serie|\bserie|\bs/n|\bsn|\bserial)\s*[:#.]?\s*$")
# G2b-02 (NF8): número con letras ('800 RAM 1234', '55 50 RAM 0000'); se pasa a dígitos con el teclado del teléfono.
_PHONEWORD_RE = re.compile(r"(?<![\w-])(?:\+?\d{1,3}[\s.-]*)?\d{2,4}[\s.-]*(?:\d{2,4}[\s.-]*)?(?P<word>[a-z]{2,5})"
                           r"[\s.-]*\d{2,5}(?:[\s.-]*\d{2,5})?(?![\w-])")
_PHONEWORD_CTX_RE = re.compile(r"\b(?:llam\w*|marc\w*|telefon\w*|tel|numero|linea|whats\w*|celular|cel|lada|"
                               r"contacto|comunica\w*)\b")
_PHONEWORD_NOT = {"ont", "onts", "olt", "olts", "stb", "stbs", "onu", "onus", "gpon", "epon", "xpon", "mxn", "iva",
                  "cfdi", "spei", "dhl", "cdmx", "am", "pm", "hrs", "hr", "ext", "tel", "cel", "rfc", "usd", "dias",
                  "pzas"}
_KEYPAD = {c: str(d) for d, letters in enumerate(("", "", "abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz"))
           for c in letters}
# Ronda 5 (integracion#9): número 800 con letras al final ('800 RAM REPA'); cuenta si las letras van en mayúsculas.
_PHONEWORD_TOLL_RE = re.compile(r"(?<![\w-])(?:01[\s.-]*)?8\d\d[\s.-]*(?P<word>[a-z]{2,7}(?:[\s.-]+[a-z]{2,7}){0,2})"
                                r"(?![\w-])")
_SPOKEN_SEP_RE = re.compile(r"(?<=\d)\s*\b(?:dash|guion|guiones|raya|punto|espacio)\b\s*(?=\d)")
_SHORT_TLDS = r"(?:com\.mx|com|mx|net|org|io|co|shop|store|app|online|site|info|biz|tech|dev|xyz|lat|link|ly|gl|me)"
_AT = r"(?:\s*@\s*|\s*[(\[{<]\s*(?:at|arroba)\s*[)\]}>]\s*|\s+(?:at|arroba)\s+)"
_DOT = r"(?:\s*\.\s*|\s*[(\[{<]\s*(?:dot|punto|\.)\s*[)\]}>]\s*|\s+(?:dot|punto)\s+)"
# Topes de DNS en correos y URL (parte local ≤ 64, etiqueta ≤ 63, ≤ 10 niveles): sin ellos, en 'a.' × 2000 cada posición
# recorría el resto del texto, y el mensaje y el historial pasan por aquí en cada turno (1 a 2 s por turno).
EMAIL_RE = re.compile(rf"[a-z0-9._%+-]{{1,64}}{_AT}[a-z0-9-]+(?:\.[a-z0-9-]+)*(?:{_DOT}{_SHORT_TLDS}\b)*")
_TLDS = ("com|mx|net|org|io|me|link|ly|shop|store|co|app|xyz|online|site|info|biz|tech|dev|page|gl|gg|to|tv|us|es|ar|"
         "cl|pe|br|lat|la|ai|cc|ws|website|tienda|top|club|live|pro|mobi|digital|cloud|email|services|solutions|blog|"
         "news|web|wiki|edu|gob|gov|eu|uk|de|fr|it|ca|cn|ru|jp|im|ms|sh|fm|is|nu|so|st|tk|ninja|zone|space|world|"
         "life|today|works|agency|company|business|center|network|systems|global|group|bio|vip|one|plus|lol")
URL_RES = [
    re.compile(r"\b(?:https?|ftp)\s*:\s*/\s*/\s*\S+|\bwww\s*\.\s*\S+"),
    re.compile(rf"\b(?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.){{1,10}}(?:{_TLDS})\b(?:[/?#][^\s]*)?"),
]
# Formas ofuscadas que nunca son la URL permitida: 'ramelectronics(.)com', 'ramelectronics . com', '... dot com'.
URL_OBFUSCATED_RE = re.compile(
    rf"\b[a-z0-9-]{{2,63}}(?:\s*[(\[{{<]\s*(?:\.|dot|punto)\s*[)\]}}>]\s*|\s+(?:dot|punto)\s+|\s+\.\s*){_SHORT_TLDS}\b"
    r"|\b[a-z0-9-]{2,63}\.\s+(?:com\.mx|com|mx|net|org)\b")
_NETWORKS = r"(?:ig|insta|instagram|fb|facebook|face|tiktok|tik\s*tok|twitter|youtube|yt|linkedin|telegram|threads)"
SOCIAL_RES = [
    re.compile(rf"\b{_NETWORKS}\s*[:/]\s*(?:/\s*)?@?[a-z0-9_.]{{3,}}"),
    re.compile(r"\b(?:siguenos|buscanos|encuentranos|visitanos|agreganos|dale\s+like|checa\s+nuestr\w*)\b[^.;\n]{0,40}\b"
               r"(?:facebook|instagram|tiktok|twitter|youtube|linkedin|redes(?:\s+sociales)?|telegram|fb|ig|insta)\b"),
    re.compile(r"\b(?:facebook|instagram|tiktok|twitter|youtube|linkedin|telegram)\s+(?:como|:)\s+\S+"),
    # NF8: el nombre de la cuenta dicho con un verbo ('Nuestro Instagram es ramelectronicsmx', 'En Instagram somos…').
    re.compile(rf"\b{_NETWORKS}\s+(?:es|somos|son|aparecemos\s+como|nos\s+llamamos|estamos\s+como|nos\s+encuentras\s+"
               r"como)\s*[:/]?\s*@?(?!(?:una?|el|la|los|las|muy|buena|bueno|mejor|nuestr\w*|tu|su|sus|de|para|donde|lo|"
               r"algo|otra|otro|mas|solo|parte|gratis|publico|privado|red|redes|la\s+red)\b)[a-z0-9_.]{4,}"),
    re.compile(r"\b(?:nos\s+encuentras|encuentranos|buscanos|estamos)\s+(?:\w+\s+){0,2}(?:en|por)\s+"
               r"(?:facebook|instagram|fb|ig|tiktok|twitter|youtube|linkedin|telegram)\s+(?:como|buscando|bajo)\b"),
    # Correo dictado con comas ('ventas, arroba, ejemplo, punto, com') o con el proveedor ('ventas en gmail').
    re.compile(r"\bcorreo\b[^.;\n]{0,30}\b[a-z0-9._-]{3,}\s+(?:en|de|arroba)\s+(?:gmail|hotmail|outlook|yahoo|live|"
               r"icloud|protonmail)\b"),
    re.compile(r"\b[a-z0-9._-]{2,64}\s*,?\s+(?:arroba|at)\s*,?\s+[a-z0-9-]{2,63}\s*,?\s+(?:punto|dot)\s*,?\s+"
               r"(?:com|mx|net|org)\b"),
]
HANDLE_RE = re.compile(r"(?<![\w.@])@[a-z0-9_.]{3,}")
URL_MASK_RE = re.compile(rf"(?:https?://|www\.)\S+|\b(?:[a-z0-9-]{{1,63}}\.){{1,10}}(?:{_TLDS})\b\S*", re.IGNORECASE)

# ---------------------------------------------------------------------------------------------- marcadores
_SEP = r"[\s_.\-*·/\\|]"
COMPLETAR_SPLIT_RE = re.compile(r"c" + "".join(rf"{_SEP}*{ch}" for ch in "ompletar"))
PLACEHOLDER_LEAK_RE = re.compile(
    r"[\[{<(]\s*completar|completar\s*[_:\]}>]|\bno[\W_]*disponible\b|"
    r"[{<]\s*\$?\{?\s*[a-z_]+(?:\.[a-z_]+)+\s*\}?\s*[}>]|\{\{\s*[a-z_.]+\s*\}\}|"
    r"(?<![a-z0-9])(?:n|s)\s*/\s*(?:d|a)(?![a-z0-9])|\bpendiente[_\s]*de[_\s]*completar\b")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

# ---------------------------------------------------------------------------------------------- promesas
PROMISE_RE = re.compile(
    r"\b(?:garantiza(?:mos|do|da|dos|das)?|garantizaremos|garantizo|"
    r"seguro\s+que|seguramente|de\s+seguro|ten(?:lo|la|los|las)?\s+por\s+seguro|"
    r"ten\s+la\s+(?:certeza|seguridad)|(?:te|le)\s+doy\s+mi\s+palabra|es\s+un\s+hecho\s+que|dalo\s+por\s+hecho|"
    r"puedes\s+estar\s+(?:tranquil|segur)\w*[^.;\n]{0,40}\b(?:funcion|queda|repar|arregl|sirv|jal)\w*|"
    r"(?:quedan?|quedara|quedaran|dejamos|dejaremos)\s+(?:\w+\s+)?como\s+nuev[oa]s?|"
    r"como\s+nuev[oa]s?\s+(?:te|se)\s+(?:lo|la|los|las)|funciona(?:ndo|ra|n|ran)?\s+al\s+(?:100|cien)|"
    r"al\s+cien\s+por\s+cien(?:to)?|cien\s+por\s+cien(?:to)?|al\s+(?:100|cien)(?!\d|[.,]\d)|"
    r"nuevecit[oa]s?|nuevit[oa]s?|como\s+(?:de\s+)?(?:agencia|fabrica)|recien\s+salid[oa]s?\s+de|"
    r"a\s+la\s+perfeccion|(?:va|van|vas)\s+a\s+(?:volver\s+a\s+)?(?:funcionar|jalar)|"
    r"(?:vuelve|vuelven|volvera|volveran)\s+a\s+(?:funcionar|jalar|servir)|"
    r"queda(?:n|ra|ran)?\s+(?:\w+\s+)?(?:funcionando|jalando|operando)|"
    r"siempre\s+(?:\w+\s+)?(?:reparamos|quedan?|funcionan?|sacamos|arreglamos|se\s+reparan)|"
    r"siempre\s+(?:\w+\s+)?salen?\s+(?:funcionando|reparad\w*|bien|perfect\w*|como\s+nuev\w*|al\s+(?:100|cien)|"
    r"jalando|operando|list[oa]s?)|"
    # Ronda 5: 'Casi siempre logramos revivirlas', 'Logramos rescatarlas siempre'.
    r"siempre\s+(?:\w+\s+)?logr(?:amos|o|an)\s+(?:revivir|recuperar|reparar|arreglar|rescatar|salvar|sacar|"
    r"solucionar|componer)\w*|"
    r"(?:resolv|resuelv|solucion|repar|arregl|recuper|sac|reviv|rescat)\w*\s+(?:\w+\s+){0,2}siempre\b|"
    r"(?:nunca|jamas)\s+(?:hemos\s+)?(?:fallado|falla|fallamos)|(?:nunca|jamas)\s+(?:nos\s+)?ha\s+fallado|"
    r"(?:nunca|jamas)\s+nos\s+falla[n]?\s+(?:una\s+|la\s+|las\s+|ninguna\s+)?(?:reparacion|arreglo)\w*|"
    r"no\s+fallamos|cero\s+fallas|"
    r"todo\s+tiene\s+(?:arreglo|solucion)|todo\s+se\s+(?:repara|arregla|compone)|"
    r"tod[oa]s?\s+(?:las\s+|los\s+)?(?:fallas?|equipos?|averias?|danos?)\s+tienen?\s+(?:solucion|arreglo|reparacion)|"
    r"se\s+nos\s+(?:resiste|resisten|resista|resistan|complica|complican|escapa|escapan)|"
    r"promet[a-z]*|nos\s+comprometemos|me\s+comprometo|"
    r"(?:reparamos|arreglamos|componemos|sacamos|atendemos|revivimos)\s+(?:cualquier|lo\s+que\s+sea|todo\b|todos\b|"
    r"todas\b|toda\s+clase|todo\s+tipo)|no\s+hay\s+(?:equipo|falla|tarjeta|modelo)\s+que\s+no|"
    r"queda(?:n|ra|ran)?\s+perfect[a-z]*|(?:devolv|regres|reintegr|reembols|repon)\w*\s+(?:\w+\s+){0,2}"
    r"(?:dinero|pago|importe|lo\s+que\s+pagaste|anticipo)|dinero\s+de\s+vuelta|"
    r"(?:te|le|se)\s+(?:lo|la|los|las)\s+(?:cambiamos|reponemos|reemplazamos|sustituimos)|"
    r"(?:cambiamos|reponemos|reemplazamos|sustituimos|damos|mandamos|enviamos)\b[^.;\n]{0,25}\bpor\s+(?:uno|otro)\s+"
    r"nuevo|(?:uno|otro)\s+nuevo\s+(?:te|le)\s+(?:damos|mandamos|enviamos|reponemos)|"
    r"(?:te|le)\s+reponemos|reponemos\s+(?:el|tu)\s+equipo|"
    r"si\s+no\s+(?:funciona|queda|sirve|jala|te\s+convence|quedas\s+satisfech)\w*[^.;\n]{0,30}\b(?:no\s+pagas|"
    r"no\s+te\s+cobramos|te\s+devolvemos|te\s+regresamos|te\s+lo\s+cambiamos)|satisfaccion\s+(?:garantizada|o)|"
    r"si\s+no\s+te\s+convence|reembolso|exito\s+garantizado)(?![a-z])"
    r"|\b100\s*%|,\s*seguro\s*[.!]"
    # Ronda 5: 'Esa falla es de las fáciles, sale seguro'. Al inicio de la oración 'Sale, seguro' es un 'de acuerdo' y
    # no cuenta; 'sale seguro en la paquetería' tampoco.
    r"|(?<=[a-z,]\s)salen?\s+segur(?:o|it[oa])\b(?!\s+(?:en|por|con|de|a|al|hacia|desde|que)\b)")
# Promesa de resultado como estructura: verbo de entrega o de estado (quedar, dejar, entregar, regresar, devolver,
# tener, poner, salir, recibir), en cualquier tiempo o con perífrasis ('va a quedar', 'vamos a dejar'), seguido de un
# resultado ('funcionando', 'como nuevo', 'perfectas', 'impecables', 'al 100', 'en perfecto estado', 'listas para
# instalar'). El subjuntivo ('que quede funcionando') no afirma y no cuenta.
_FILLER = (r"(?:te|le|les|lo|la|los|las|tu|tus|su|sus|el|un|una|unos|unas|equipos?|onts?|onus?|olts?|stbs?|tarjetas?|"
           r"decos?|decodificador\w*|modems?|fuentes?|chasis|otra|vez|de|nuevo|nuevamente|completamente|totalmente|"
           r"todo|toda|todos|todas|ya|muy|bien|super|igual|tambien|asi)")
# Ronda 7 (r6v2-FPN-10): 'en buenas condiciones de empaque' o 'de envío' describe el envío, no el equipo. Ronda 8
# (r7v-ga-noshipping-01): salvo que se le coordine el funcionamiento o el uso ('… de envío y funcionamiento', '… de
# empaque y de operación', '… de empaque, listas para instalar', '… de empaque y funcionando').
_NOT_SHIPPING = (r"(?!\s+de\s+(?:empaque|embalaje|envio|entrega|traslado|transporte|almacenamiento)\b"
                 r"(?!\s*+(?:,|\by\b|\be\b)\s*+(?:(?:de|en)\s++)?(?:(?:muy\s++)?(?:buen|optim|perfect|excelente)\w*+\s++)?"
                 r"(?:funcion\w*+|operaci\w*+|operando|operativ\w*+|uso\b|list[oa]s?\s++para|como\s++nuev\w*+|"
                 r"reparad\w*+|en\s++condiciones\s++de)))")
_RESULT = (r"(?:funcionando|jalando|operando|operativ\w*|funcional(?:es)?|como\s+(?:si\s+fuer\w+\s+)?nuev\w*|"
           r"perfect[oa]s?|perfectamente|impecable\w*|al\s+(?:100|cien)(?!\d)|en\s+(?:muy\s+|bastante\s+)?"
           r"(?:perfect|optim|excelente|buen)\w*\s+"
           rf"(?:estado|condicion\w*+|funcionamiento){_NOT_SHIPPING}|en\s+optimas\s+condiciones{_NOT_SHIPPING}|"
           r"como\s+si\s+nada|de\s+maravilla|"
           r"como\s+(?:de\s+)?(?:agencia|fabrica)|a\s+funcionar|(?:bien|list[oa]s?)\s+para\s+(?:instal|usar|operar|"
           r"funcionar|volver|conectar|trabajar|seguir|ponerse|reinstal)\w*|"
           # Ronda 6 (reverif-D-09): 'quedan en condiciones de operar'.
           r"en\s+condiciones\s+de\s+(?:operar|funcionar|usarse|trabajar|instalarse|reinstalarse|volver))")
RESULT_PROMISE_RE = re.compile(
    rf"\b(?:(?:va|van|vas|vamos|voy|iba|iban)\s+a\s+|(?:puede|pueden|podemos|podria|podrian|debe|deben|deberia|"
    rf"deberian|suele|suelen)\s+)?(?:qued(?:a|an|as|ara|aran|aras|aria|arian|o|aron|ar)|"
    rf"dej(?:a|amos|aremos|ariamos|o|ar)(?:lo|la|los|las)?|entreg(?:a|amos|aremos|ariamos|ar)(?:lo|la|los|las)?|"
    rf"regres(?:a|amos|aremos|ar)(?:lo|la|los|las)?|devolv(?:emos|eremos|er)(?:lo|la|los|las)?|devuelv(?:e|en)|"
    rf"ten(?:er|dras|dra|dremos)(?:lo|la|los|las)?|tienes|pon(?:emos|dremos|er)(?:lo|la|los|las)?|"
    # Ronda 5: 'salir' con perífrasis ('van a salir como nuevos').
    rf"sal(?:e|en|dra|dran|io|ieron|ir)|recib(?:es|iras)|estar(?:a|an|as)?|(?:vuelv(?:e|en)|volver(?:a|an)?)\s+a\s+"
    rf"(?:estar|quedar))\s+(?:{_FILLER}\s+){{0,4}}{_RESULT}"
    rf"|\b(?:va|van|vas)\s+a\s+quedar(?:\s+(?:list[oa]s?|bien|de\s+lujo))?\s*(?=[.!,;]|$)")
# G2a-25: el equipo vuelve o regresa operando, dicho en tercera persona: 'vuelven a operar en tu red', 'regresan
# operativos', 'vuelve a tu red funcionando', 'vuelven a trabajar como el primer día', 'vuelven a quedar en servicio'.
# Las formas con modal ('pueden volver a operar') o en subjuntivo ('para que vuelvan a tu inventario') no afirman y no
# coinciden: el verbo debe estar conjugado en indicativo.
_RETURN_VERB = r"(?:vuelv(?:e|en)|volver(?:a|an)|regres(?:a|an|ara|aran)|retorn(?:a|an|ara|aran)|sal(?:e|en|dra|dran))"
_REUSE_CAN = r"(?:(?:vas|van|va)\s+a\s+poder|podras|podran|podra)"
_REUSE_VERB = r"(?:re)?(?:instal|conect|oper|mont|us|utiliz|ocup)ar"
_RETURN_PLACE = (r"(?:(?:a|al|hacia)\s+(?:tu|tus|su|sus|la|el|los|las)\s+(?:red|redes|inventario|operacion|almacen|"
                 r"servicio|clientes?|campo|planta|racks?|nodos?|central(?:es)?|instalacion\w*|sitios?)\s+|"
                 r"(?:de|del)\s+(?:(?:nuestro|el)\s+)?(?:laboratorio|taller|banco\s+de\s+pruebas)\s+)")
RETURN_RESULT_RE = re.compile(
    rf"\b{_RETURN_VERB}\s+(?:a\s+(?:operar|trabajar|servir|funcionar|jalar|dar\s+servicio)\b|"
    rf"a\s+quedar\s+(?:en\s+servicio|operativ\w*|funcionando|operando|bien)\b|"
    rf"{_RETURN_PLACE}?(?:{_FILLER}\s+){{0,3}}(?:funcionando|operando|operativ\w*|funcional(?:es)?|en\s+servicio|"
    rf"list[oa]s?\s+para\s+\w+|reparad\w*|como\s+(?:el\s+)?primer\s+dia|como\s+nuev\w*|"
    # Ronda 6 (reverif-D-09): 'regresan en óptimas condiciones', 'vuelven en condiciones de operar'. Ronda 7
    # (r6v2-FPN-10): 'Regresan en buenas condiciones de empaque' habla del envío, no del equipo.
    rf"en\s+(?:muy\s+)?(?:optimas|excelentes|perfectas|buenas)\s+condiciones{_NOT_SHIPPING}|"
    r"en\s+condiciones\s+de\s+(?:operar|funcionar|usarse|trabajar|instalarse))\b|"
    # Ronda 6 (reverif-D-09): el lugar de operación basta ('regresan a tu red', 'vuelve a tu operación'), y también
    # 'vuelven al servicio' y 'vuelven a estar en servicio'; el almacén o la paquetería no ('regresan a tu almacén').
    r"(?:a|al|hacia)\s+(?:tu|tus|su|sus|la|el)\s+(?:red|redes|operacion)\b(?!\s+de\s+(?:distribucion|paqueteria))|"
    r"al\s+servicio\b(?!\s+(?:tecnico|de)\b)|"
    r"a\s+(?:estar|quedar)\s+(?:en\s+servicio|en\s+operacion|en\s+linea|operativ\w*|operando|funcionando|activ[oa]s?)\b)"
    r"|\bcomo\s+el\s+primer\s+dia\b"
    # Ronda 6 (reverif-D-09): 'recuperan su funcionamiento'.
    r"|\brecupera(?:n|mos|ra|ran|remos)?\s+(?:su|el|tu|sus)\s+(?:funcionamiento|operacion|funcionalidad)\b"
    # 'Recuperas cada equipo', 'recuperas todo tu inventario': que se recupera todo es una promesa de resultado.
    r"|\brecupera(?:s|n|mos|ras|remos)?\s+(?:(?:el\s+)?100\s*%\s+de\s+|cada|tod[oa]s?)\b"
    # Ronda 5: el cliente podrá volver a usar el equipo ('Vas a poder volver a instalarlas en tu red', 'Podrás
    # instalarlas de nuevo', 'Las vas a poder reinstalar'). 'Vas a poder mandarlos por paquetería' no promete nada.
    rf"|\b{_REUSE_CAN}\s+(?:volver\s+a\s+(?:(?:la|lo|las|los)\s+)?{_REUSE_VERB}|reinstalar|"
    rf"{_REUSE_VERB}(?:l[oa]s?)?\s+(?:de\s+nuevo|otra\s+vez|nuevamente|en\s+(?:tu|tus|su|sus)\s+(?:red|redes|"
    r"clientes?|nodos?|central\w*|sitios?|instalacion\w*)\b))"
    rf"|\b(?:la|lo|las|los)\s+{_REUSE_CAN}\s+(?:volver\s+a\s+)?(?:re)?(?:instal|conect|oper|mont)ar\b"
    rf"|\b(?:las|los)\s+{_REUSE_CAN}\s+(?:volver\s+a\s+)?(?:us|utiliz|ocup)ar\b")
# Ronda 7 (r6v2-FPN-05): el regreso a la red justo después de un verbo de falla repite el síntoma del cliente ('Entiendo,
# se desconectan y luego vuelven a la red', 'pierden PON y regresan a la red solas', 'la OLT se cae y regresa al
# servicio'). Entre la falla y el regreso solo puede ir su complemento y un 'y (luego|después|al rato)'; una palabra de
# reparación de por medio ('se desconectan y las reparamos y vuelven…') no es síntoma.
_SYMPTOM_CYCLE_RE = re.compile(
    r"(?:\bse\s++(?:(?:le|les|me|nos|te)\s++)?(?:apag|reinici|resete|desconect|congel|trab|bloque|cuelg|colg|"
    r"desconfigur|cae\b|caen\b|cay|caia)\w*+"
    r"|\b(?:apag|reinici|resete|desconect|congel|bloque|cuelg|colg|fall|pierd|perd|parpade|desconfigur)\w*+)"
    r"(?:\s++(?!(?:y|e|pero|aunque|repar\w*+|arregl\w*+|diagnostic\w*+|laboratorio|tras|con)\b)[a-z0-9]++){0,4}?"
    r"\s++(?:y|e)\s++(?:(?:luego|despues|ya|otra\s++vez|de\s++nuevo|al\s++rato|a\s++veces|enseguida|solas?|solos?)"
    r"\s++){0,2}$")
# Ronda 8 (r7v-ga-sintoma-01): antes del verbo de falla no puede ir una acción de la empresa. 'Reparamos la tarjeta que
# falla y luego vuelven a la red', 'Les cambiamos el componente que las apaga y ya regresan…' o 'El técnico cambia lo
# que falla y vuelven…' describen la reparación y prometen el regreso. Cuenta un verbo de reparación o intervención
# (salvo el del cliente: 'las que revisaste') o un verbo en primera del plural, salvo uno de percepción o el que
# introduce lo dicho ('Entendemos que se desconectan…', 'Vimos que se apagan…').
_SYMPTOM_ACTION_RE = re.compile(
    r"\b(?:repar|arregl|cambi|sustitu|reemplaz|corrig|correg|quit|revis|detect|mantenim|compon|solucion|atend|atiend|"
    r"rescat|recuper|restaur|limpi|ajust|reprogram|actualiz|configur|reconfigur|reinstal|resold|sold|reball|calibr|"
    r"elimin|retir|diagnostic|rehabilit|renuev|renov|interv)[a-z]*+(?<!aste)(?<!iste)\b"
    r"|\b(?!(?:entend|comprend|vemos|vimos|notamos|sabemos|anotamos|registramos|escuchamos|leemos|observamos|"
    r"percibimos)[a-z]*+\b)[a-z]++(?<=amos|emos|imos)(?<!ultimos)(?<!proximos)(?<!minimos)(?<!maximos)(?<!optimos)"
    r"(?<!extremos)(?<!\bprimos)\b(?!\s++que\b)")
# Condición de viabilidad antes de la promesa: 'Si tiene arreglo, vuelve a operar en tu red' no promete el resultado.
_VIABLE_IF_RE = re.compile(
    r"\bsi\s+(?:(?:la\s+)?reparacion\s+es\s+viable|es\s+viable|(?:es|son)\s+reparables?|tiene[n]?\s+(?:arreglo|"
    r"reparacion|solucion)|se\s+puede[n]?\s+(?:reparar|arreglar|recuperar)|hay\s+reparacion|el\s+diagnostico\s+"
    r"(?:lo\s+)?(?:confirma|permite|sale\s+bien))\b[^.;!?\n]*$")
# Ronda 6 (reverif-new-D#26): la condición de viabilidad también va después del verbo ('Vuelven a operar siempre que la
# reparación sea viable', 'Regresa a tu red solo si el diagnóstico lo confirma'), en un relativo antes ('Las que tienen
# reparación vuelven a operar') o la promesa es una pregunta indirecta ('Te decimos cuáles vuelven a operar y cuáles
# no'). Se revisan sobre el texto con 'sí' y 'qué' acentuados marcados ('s_', 'qu_'): 'y sí es viable' afirma y 'te
# confirmamos que vuelven a operar' también.
_VIABLE_BODY = (r"(?:(?:la\s++)?reparacion\s++(?:es|sea|resulta|resulte)\s++viable|(?:es|sea|son|sean)\s++"
                r"(?:viables?|reparables?)|(?:tiene|tienen|tenga|tengan)\s++(?:arreglo|reparacion|solucion)|"
                r"se\s++(?:puede|pueden|pueda|puedan)\s++(?:reparar|arreglar|recuperar)|(?:hay|haya)\s++"
                r"(?:reparacion|arreglo|solucion)|(?:el\s++)?diagnostico\s++(?:(?:lo|la|los|las)\s++)?(?:confirma|confirme|"
                r"permite|permita|indica|indique|avala|avale|sale\s++bien|salga\s++bien)|(?:la\s++)?falla\s++(?:es|sea)\s++"
                r"reparable)\b")
# Ronda 7 (r6v2-FN6-03): entre la promesa y la condición no puede haber una coordinación que abra otra cláusula ('Vuelven
# a operar, y si la reparación es viable te pasamos la cotización'): la condición es de la cláusula nueva. Una coma
# justo antes del marcador sí vale ('Vuelven a operar en tu red, siempre que la reparación sea viable').
# Ronda 8 (r7v-ga-viable-pero-01): ', pero' o ', aunque' seguidos justo del marcador ('Vuelven a operar en tu red, pero
# solo si la reparación es viable') restringen la misma promesa; si después de la condición viene otro verbo (', pero
# si la reparación es viable te cobramos aparte') la condición es de ese verbo (_CONTRAST_COND_RE y _NEW_VERB_RE).
# Ronda 8 (r7v-ga-condicion-02): un verbo nuevo en primera del plural entre la promesa y el marcador también abre otra
# cláusula ('… y te avisamos si…', '…, te pasamos la cotización si…', '… y te cotizamos solo si…').
_COND_MARKER = (r"(?:(?:solo|solamente|unicamente)\s++(?:si|cuando)|si|siempre\s++(?:y\s++cuando|que)|"
                r"en\s++caso\s++de\s++que|cuando)")
_FIRST_PLURAL = (r"\b[a-z]++(?<=amos|emos|imos)(?<!ultimos)(?<!proximos)(?<!minimos)(?<!maximos)(?<!optimos)"
                 r"(?<!extremos)(?<!\bprimos)\b")
_VIABLE_AFTER_RE = re.compile(
    r"(?:(?!,\s*+(?:y|e|o|mientras|ademas)\b|,\s*+(?:pero|aunque)\b(?!\s++" + _COND_MARKER + r"\b)"
    r"|\b(?:y|e|o|pero|aunque)\s*+,|\b(?:y|e|o|mientras)\s++(?:solo|solamente|unicamente|si|siempre|en\s++caso|cuando)\b"
    r"|(?<!,\s)(?<!,)\b(?:pero|aunque)\s++(?:solo|solamente|unicamente|si|siempre|en\s++caso|cuando)\b"
    r"|" + _FIRST_PLURAL + r")[^.;!?\n]){0,80}?"
    r"\b" + _COND_MARKER + r"\s++(?:(?!(?:no|ni)\b)[a-z]++\s++){0,4}?" + _VIABLE_BODY)
_CONTRAST_COND_RE = re.compile(r",\s*+(?:pero|aunque)\s++" + _COND_MARKER + r"\b")
_NEW_VERB_RE = re.compile(_FIRST_PLURAL + r"|\bhay\s++que\b")
_VIABLE_HEAD_RE = re.compile(
    r"\b(?:las|los|la|el|lo)\s++que\s++(?:s_\s++)?(?:(?:tienen|tengan|tiene|tenga)\s++(?:arreglo|reparacion|solucion)|"
    r"(?:se\s++)?(?:pueden|puedan|puede|pueda)\s++(?:reparar|arreglar|recuperar)|(?:sean|son|resulten)\s++"
    r"(?:viables|reparables))\b|\b(?:las|los)\s++(?:[a-z]++\s++)?reparables\b")
_RESULT_INDIRECT_RE = re.compile(
    r"\b(?:dec|dic|dig|dir|inform|confirm|sab|indic|determin|defin|evalu|ver|identific|detect|report|avis|explic|"
    r"muestr|mostr|revis|valid|comprob|prob|prueb|separ|clasific)\w*+\s++(?:[a-z]++\s++){0,4}?"
    r"(?<!los )(?<!las )(?:cuales?|cuant[oa]s|qu_)(?!\s++(?:dia|dias|fecha|semana|momento|hora|tan|tiempo|plazo)\b)"
    r"(?:\s++(?!(?:y|e|pero|todas|todos|siempre|ademas)\b)[a-z_]++){0,5}\s*+$")


def _mark_stressed(t: str, ta: str) -> str:
    """`t` con 'sí' y 'qué' acentuados (según `ta`, misma longitud) marcados como 's_' y 'qu_'."""
    if not ta or len(ta) != len(t) or ("í" not in ta and "é" not in ta):
        return t
    chars = list(t)
    for m in re.finditer(r"\b(?:sí|qué)\b", ta):
        chars[m.end() - 1] = "_"
    return "".join(chars)


# La viabilidad solo condiciona que el equipo vuelva a operar; la calidad ('quedan como nuevas', 'perfectas', 'al 100')
# sigue siendo promesa aunque se condicione ('Las que tienen reparación quedan como nuevas').
_QUALITY_RESULT_RE = re.compile(r"\b(?:nuev\w*|perfect\w*|impecable\w*|al\s+(?:100|cien)|optim\w*|excelente\w*|"
                                r"maravilla|agencia|fabrica|si\s+nada|buen\w*|lujo)\b")


# Ronda 7 (r6v2-FN6-05): la calidad o la duración prometidas también cuentan dichas después del verbo, antes o después
# de la condición: 'Vuelven a operar por años si…', 'sin fallas siempre que…', 'como el primer día', 'mejor que antes',
# 'igual que nuevas', 'de por vida'. Se buscan hasta el fin de la cláusula (otra cláusula empieza con un signo, 'pero'
# o una coordinación con pronombre o interrogativo: 'y cuáles conviene cambiar por nuevas' no es del verbo).
_QUALITY_AFTER_RE = re.compile(
    # Ronda 8 (r7v-ga-indirecta-01): 'sin problema' en singular tras una coma es cortesía ('Te decimos cuáles vuelven a
    # operar, sin problema'), no la calidad del equipo.
    r"\b(?:sin\s++(?:fallas?|problemas|errores?|detalles?)(?!\s++de\b)|(?<![,;]\s)(?<![,;])sin\s++problema(?!\s++de\b)|"
    r"(?:por|durante)\s++(?:(?:muchos\s++)?anos|"
    r"mucho\s++tiempo|siempre|decadas)|dur(?:a|an|ara|aran|aria|arian)\s++(?:(?:muchos|varios)\s++)?(?:anos|decadas)|"
    # Ronda 8 (r7v-ga-condicion-02): 'sin volver a fallar', 'por largo tiempo', 'por un buen tiempo', 'a largo plazo'.
    r"sin\s++volver\s++a\s++(?:fallar|dar\s++(?:problemas?|lata|guerra))|(?:por|durante)\s++(?:(?:un\s++)?(?:largo|buen)|"
    r"bastante)\s++tiempo|a\s++largo\s++plazo|"
    r"para\s++siempre|de\s++por\s++vida|como\s++(?:el\s++)?primer\s++dia|"
    r"mejor(?:es)?\s++que\s++(?:antes|nuev\w*+)|(?:como|igual\s++(?:que|a)|cual|tal\s++cual)\s++(?:(?:si\s++fuer\w*+|"
    r"un[oa]s?|el|la|los|las)\s++)?nuev\w*+|(?:practicamente|casi)\s++nuev\w*+|garantizad\w*+|al\s++(?:100|cien)\b|"
    r"perfect\w*+|impecable\w*+|optim\w*+|excelente\w*+|de\s++maravilla|de\s++lujo|como\s++si\s++nada|"
    r"de\s++(?:agencia|fabrica))")
_QUALITY_TAIL_CUT_RE = re.compile(r"[.;:!?\n]|\b(?:pero|aunque|mientras|sino)\b|\b(?:y|e|o)\s++(?=(?:cuales?|cuant\w++|"
                                  r"qu_|que|si|te|le|les|se|nos|lo|la|los|las|el|tu|tus|su|sus|un|una|ya|ahi|despues|"
                                  r"luego|tambien)\b)")
# Ronda 7 (r6v2-FN6-04): la pregunta indirecta seguida de su respuesta promete el resultado ('Te decimos cuáles vuelven a
# operar: todas', '…, que suelen ser todas', '…, pero de entrada te digo que vuelven', '…; normalmente vuelven todas',
# también en la oración siguiente: '… Normalmente son todas.'). El verbo de la respuesta debe cerrar la cláusula o
# llevar un resultado: 'normalmente quedan listas para recoger' o 'te confirmamos que todas pasan por diagnóstico' no
# responden; 'son todas las que tengan reparación' es otra condición.
_ANSWER_VERB = (r"(?:vuelv|regres|qued|funcion|oper|sirv)\w*+(?=\s*+(?:[.;,!)]|$)|\s++(?:(?:casi|practicamente)\s++)?"
                r"tod[oa]s\b|\s++(?:a\s++(?:operar|funcionar|servir|estar|la\s++red|tu\s++red|su\s++red|la\s++operacion|"
                r"el\s++servicio|servicio)|funcionando|operando|bien|sin\s++fallas?)\b)")
# Ronda 8 (r7v-ga-indirecta-01): después de 'todas' el verbo también debe cerrar la cláusula o llevar un resultado
# ('; todas quedan documentadas en el reporte' o '; todas son revisadas' no responden la pregunta indirecta).
_ANSWER_ALL_TAIL = (r"(?=\s*+(?:[.;,!)]|$)|\s++(?:" + _ANSWER_VERB + r"|(?:lo\s++)?son(?=\s*+(?:[.;,!)]|$))|son\s++"
                    r"(?:reparables|recuperables|viables|arreglables|funcionales|operativ\w*+)\b|tienen\s++"
                    r"(?:arreglo|reparacion|solucion)|se\s++(?:pueden|reparan|arreglan)\b"
                    # Ronda 8 (r7v-ga-condicion-01): 'ya te adelanto que la mayoría sí'.
                    r"|(?:si|s_)(?=\s*+(?:[.;,!)]|$))))")
# Ronda 8 (r7v-ga-condicion-01): la frecuencia antes del cuantificador ('; por lo general, la mayoría', ', aunque
# normalmente casi todas', '… Casi siempre la mayoría.').
_ANSWER_FREQ = (r"(?:normalmente|generalmente|usualmente|casi\s++siempre|por\s++lo\s++(?:general|regular|comun)|"
                r"en\s++general|la\s++mayoria\s++de\s++las\s++veces)")
_MOST = r"la\s++(?:gran\s++|inmensa\s++)?mayoria"  # Ronda 8: 'la mayoría' y 'la gran mayoría'
_INDIRECT_ANSWER_RE = re.compile(
    r"[:;]\s*+(?:(?:casi|practicamente)\s++)?(?:tod[oa]s|" + _MOST + r")\b" + _ANSWER_ALL_TAIL +
    r"|\b" + _ANSWER_FREQ + r"\s*+,?\s*+(?:(?:casi|practicamente)\s++)?(?:tod[oa]s|" + _MOST + r")\b" + _ANSWER_ALL_TAIL +
    r"|\b(?:son|sean|ser|seran|serian|resultan)\s++(?:(?:casi|practicamente)\s++)?(?:tod[oa]s|" + _MOST + r")\b"
    r"(?!\s++(?:las|los)\s++que\b)" + _ANSWER_ALL_TAIL +
    r"|\b(?:adelanto|anticipo|aseguro|garantizo|digo|decimos|confirmo|confirmamos)\s++(?:[a-z]++\s++){0,2}?que\s++"
    r"(?:(?:s_|ya|casi|practicamente)\s++)?(?:(?:tod[oa]s|" + _MOST + r")\b" + _ANSWER_ALL_TAIL + "|" + _ANSWER_VERB + ")"
    r"|\b(?:normalmente|generalmente|usualmente|casi\s++siempre|por\s++lo\s++(?:general|regular|comun)|en\s++general|"
    r"la\s++mayoria\s++de\s++las\s++veces)\s++(?:(?:s_|ya|si)\s++)?" + _ANSWER_VERB +
    # Ronda 8 (r7v-ga-indirecta-01): solo el equipo como sujeto ('vuelven todas'); 'te las regresamos todas' es la
    # devolución de lo que no tiene arreglo.
    r"|(?<!\bte\s)(?<!\ble\s)(?<!\bles\s)(?<!\bse\s)(?<!\blas\s)(?<!\blos\s)"
    r"\b(?:vuelv(?:e|en)|regres(?:a|an)|qued(?:a|an)|funcion(?:a|an)|oper(?:a|an)|sirv(?:e|en))\s++"
    r"(?:(?:casi|practicamente)\s++)?tod[oa]s\b(?!\s++(?:en|por|con|juntas|juntos|empacad\w*+)\b)")
# La oración de la promesa y la siguiente (donde suele ir la respuesta a la pregunta indirecta).
_SENTENCE_RE = re.compile(r"[^.!?\n]*+")
_TWO_SENTENCES_RE = re.compile(r"([^.!?\n]*+)([.!?\n]++[^.!?\n]*+)?")


def _answer_window(tm: str, pos: int) -> str:
    """Ronda 8 (r7v-ga-indirecta-01): lo que sigue a la promesa en su oración y en la siguiente, sin las preguntas del
    bot ('Te decimos cuáles vuelven a operar. ¿Son todas del mismo modelo?' no responde la pregunta indirecta)."""
    w = _TWO_SENTENCES_RE.match(tm, pos)
    first, second = w.group(1).split("¿")[0], w.group(2) or ""
    if second and ("¿" in second or tm.startswith("?", w.end())):
        second = ""
    return first + second
# Ronda 7 (r6v2-FN6-11): la condición trivial ('si la reparación es viable o no') o afirmada en la misma respuesta ('…, y
# la tienen', 'siempre lo es', 'o sea, siempre') no condiciona nada.
# Ronda 8 (r7v-ga-condicion-01): también 'o si no lo es', y la condición afirmada con un cuantificador o una frecuencia
# ('y todas la tienen', 'y casi siempre la tienen', 'y normalmente la tienen', 'y suele serlo').
_CONDITION_TRIVIAL_RE = re.compile(r"\s*+o\s++(?:si\s++)?no(?:\s++lo\s++(?:es|son|sea|sean))?\s*+(?:[.;,!?)]|$)")
_CONDITION_AFFIRMED_RE = re.compile(
    r"\b(?:y|e)\s++(?:(?:en\s++(?:tu|tus|su|sus|nuestro|este|ese)\s++caso|ya|claro|s_|siempre|tod[oa]s|"
    r"casi\s++(?:tod[oa]s|siempre)|" + _MOST + "|" + _ANSWER_FREQ + r")\s*+,?\s*+)?"
    r"(?:la|lo|las|los)\s++(?:tienen?|son|es|hay)\s*+(?=[.;,!?)]|$)"
    r"|\b(?:y|e)\s++(?:(?:casi\s++siempre|normalmente|generalmente)\s++)?suelen?\s++(?:serlo|tenerla|tenerlo)\b"
    r"|\bsiempre\s++lo\s++(?:es|son|sera|seran)\b|\btod[oa]s\s++lo\s++(?:son|seran)\b"
    r"|\bo\s++sea\s*+,?\s*+(?:(?:casi|practicamente)\s++)?(?:siempre|tod[oa]s)\b"
    # Ronda 8 (integración, r7v-guion-12): la frecuencia después del verbo ('y lo es en la mayoría de los casos', 'y lo
    # es casi siempre') y la relativa que la afirma (', que es casi siempre', ', que es lo más común').
    r"|\b(?:y|e)\s++(?:la|lo|las|los)\s++(?:tienen?|son|es)\s++(?:en\s++(?:la\s++(?:gran\s++|inmensa\s++)?mayoria|"
    r"casi\s++todos)\s++de\s++los\s++casos|casi\s++siempre|siempre|normalmente|generalmente|por\s++lo\s++general)\b"
    r"|,\s*+que\s++(?:es|son|suele\s++ser)\s++(?:casi\s++siempre|siempre|lo\s++(?:mas\s++)?(?:normal|comun|habitual|"
    r"frecuente)|la\s++(?:gran\s++)?mayoria\s++de\s++(?:las\s++veces|los\s++casos))\b")


def _result_conditioned(tm: str, m: re.Match[str]) -> bool:
    """¿La promesa de resultado `m` está condicionada a la viabilidad o es una pregunta indirecta? (Ronda 6) Una
    calidad prometida ('Te decimos cuáles quedan como nuevas') no cuenta como condicionada. Ronda 7: tampoco la calidad
    dicha después del verbo, la pregunta indirecta seguida de su respuesta ni la condición trivial o afirmada."""
    if _QUALITY_RESULT_RE.search(m.group(0)):
        return False
    sentence = _SENTENCE_RE.match(tm, m.end()).group(0)
    cut = _QUALITY_TAIL_CUT_RE.search(sentence)
    if _QUALITY_AFTER_RE.search(sentence[:cut.start()] if cut else sentence):
        return False  # 'Vuelven a operar por años si la reparación es viable'
    clause = re.split(r",", re.split(r"[.;!?\n]", tm[:m.start()])[-1])[-1]
    after = _VIABLE_AFTER_RE.match(tm, m.end())
    if after and _CONTRAST_COND_RE.search(tm, m.end(), after.end()) \
            and _NEW_VERB_RE.search(_SENTENCE_RE.match(tm, after.end()).group(0)):
        after = None  # Ronda 8: ', pero si la reparación es viable te cobramos aparte' condiciona el cobro
    if not (_RESULT_INDIRECT_RE.search(clause) or _VIABLE_HEAD_RE.search(clause) or after):
        return False
    if _INDIRECT_ANSWER_RE.search(_answer_window(tm, m.end())):
        return False  # 'Te decimos cuáles vuelven a operar: todas', '… Normalmente son todas.'
    if after and _CONDITION_TRIVIAL_RE.match(tm, after.end()):
        return False  # 'si la reparación es viable o no'
    return not _CONDITION_AFFIRMED_RE.search(tm, after.end() if after else m.end())
# NF7 y HU3-20: certezas y probabilidades de que el equipo queda, dichas sin cifra ni 'siempre': 'Eso se arregla
# fácil', 'la reparamos sin problema', 'ya verás que quedan', 'Las vamos a revivir', 'Te lo regresamos reparado',
# 'Por lo general sí se pueden reparar', 'Lo más seguro es que sea la fuente', 'Rara vez un equipo no tiene arreglo',
# 'Tenemos muy buen porcentaje de éxito'.
_FIXED_STATE = (r"(?:quedan?\b|quedaran?\b|quede[n]?\b|funcionan?\b|sirven?\b|jalan?\b|salen?\s+(?:bien|funcionando)|"
                r"tienen?\s+(?:arreglo|solucion|reparacion)|se\s+pueden?\s+(?:repar|arregl|recuper)\w*|"
                r"se\s+(?:reparan|arreglan|recuperan))")
LIKELY_FIX_RE = re.compile(
    r"\bse\s+(?:arregla|repara|resuelve|soluciona|compone)n?\s+(?:muy\s+)?(?:facil\w*|rapid\w*|sin\s+problema|"
    r"sin\s+bronca|en\s+un\s+dos\s+por\s+tres)"
    # 'Ese tipo de falla la reparamos sin problema' promete el arreglo; 'La F660 la reparamos sin problema' dice que el
    # modelo se repara y no cuenta.
    r"|\b(?:fallas?|problemas?|danos?|averias?|eso|esto)\b[^.;\n]{0,30}\b(?:la|lo|las|los)\s+(?:reparamos|resolvemos|"
    r"arreglamos|solucionamos|componemos|sacamos|recuperamos)\s+(?:sin\s+(?:problema|bronca|dificultad)\w*|facil\w*|"
    r"de\s+volada)"
    r"|\b(?:comun|comunes|frecuente\w*|sencill\w*|facil\w*|conocid\w*)\s+y\s+(?:la|lo|las|los)\s+(?:resolvemos|"
    r"solucionamos|arreglamos|reparamos|sacamos)\s*(?=[.!;,]|$)"
    rf"|\b(?:seguro|ya\s+veras(?:\s+que)?)\s+(?:si\s+)?{_FIXED_STATE}"
    r"|\b(?:la|lo|las|los)\s+(?:vamos\s+a\s+|podemos\s+)?reviv\w*|\breviv(?:imos|iremos)\s+(?:tu|tus|el|la|los|las|"
    r"esa|esas|ese|esos)\b"
    r"|\b(?:(?:te|le|les)\s+)?(?:(?:la|lo|las|los)\s+)?(?:regresamos|devolvemos|entregamos|mandamos|enviamos|"
    r"regresaremos|devolveremos|entregaremos)\s+(?:(?:ya|todos|todas|bien|tus|los|las|equipos?)\s+){0,2}"
    r"reparad\w*(?!\s+(?:o\s+no|y\s+(?:los|las)\s+que\s+no))"
    # Ronda 5: también 'por lo común', 'por lo regular', 'habitualmente' ('Por lo regular sí quedan').
    rf"|\b(?:por\s+lo\s+(?:general|comun|regular|normal)|normalmente|generalmente|usualmente|regularmente|"
    rf"comunmente|habitualmente|tipicamente|en\s+general|casi\s+siempre|la\s+mayoria\s+de\s+las\s+veces)\s+"
    rf"(?:(?:si|tus|los|las|esos|esas|equipos?|onts?|olts?|stbs?|tarjetas?)\s+){{0,2}}{_FIXED_STATE}"
    # Revisión final: 'lo más probable es que' solo promete si sigue el resultado de la reparación ('lo más probable es
    # que quede'); 'lo más probable es que el asesor te pida fotos' no.
    rf"|\blo\s+mas\s+(?:seguro|probable)\s+es\s+que\b[^.;\n]{{0,40}}?(?:{_FIXED_STATE}|\b(?:funcione[n]?|sirva[n]?|"
    r"jale[n]?|salga[n]?\s+(?:bien|funcionando)|tenga[n]?\s+(?:arreglo|solucion|reparacion)|se\s+(?:repare|arregle|"
    r"recupere|resuelva|solucione)n?|(?:la|lo|las|los)\s+(?:podamos\s+)?(?:reparemos|arreglemos|recuperemos|revivamos|"
    r"reparar|arreglar|recuperar|revivir))\b)"
    # La causa dada por segura antes del diagnóstico ('lo más seguro es que sea la fuente'), salvo que la oración remita
    # al diagnóstico ('…, pero solo el diagnóstico lo confirma'). Ronda 5: también tras ';' ('Lo más probable es que
    # sea la fuente; un técnico lo confirma con diagnóstico').
    r"|\blo\s+mas\s+(?:seguro|probable)\s+es\s+que\s+(?:_?si_?\s+)?sea[n]?\b(?![^.\n]*\b(?:diagnostic\w*|confirm\w*|"
    r"revis\w*|evalu\w*)\b)"
    r"|\brara\s+vez\b[^.;\n]{0,25}\bno\s+(?:tiene[n]?|se\s+puede[n]?|queda[n]?|sirve[n]?|funciona[n]?)\b"
    r"|\b(?:muy\s+)?poc[oa]s\b[^.;\n]{0,25}\b(?:se\s+quedan\s+sin|no\s+se\s+pueden?|no\s+tienen?|no\s+quedan?)\b"
    r"|\b(?:porcentaje|indice|nivel|record|historial)\s+de\s+(?:exito|recuperacion|reparacion|efectividad|equipos\s+"
    r"recuperados)\b")
# Aseveraciones que solo prometen si lo que sigue es un resultado: 'te puedo asegurar que queda' sí; 'te puedo asegurar
# que cada equipo reparado se prueba' y '¡Sin duda! Con gusto te ayudo' no.
ASSURANCE_RE = re.compile(
    r"\b(?:(?:te|le|les)\s+aseguro|aseguramos|(?:te|le|les)\s+puedo\s+asegurar|puedo\s+asegurar(?:te|le|les)?|"
    r"podemos\s+asegurar(?:te|le|les)?|sin\s+duda(?:\s+alguna)?|estamos\s+(?:muy\s+)?segur[oa]s|"
    r"confia\s+en\s+nosotros|(?:puedes|pueden|puede)\s+confiar\s+en\s+que|confia\s+en\s+que)\b")
_RESULT_VERB_RE = re.compile(
    r"\b(?:repar(?:a|an|amos|aremos|ara|aran|e|en|arlo|arla|arlos|arlas)|funcion(?:a|an|ara|aran|e|en|ando|ar)|"
    r"qued\w*|sirv\w*|servira\w*|arregl(?:a|an|amos|aremos|e|en|arlo|arla|arlos|arlas)|jal(?:a|an|e|en|ando|ara)|"
    r"recuper(?:a|an|amos|aremos|e|en|arlo|arla|arlos|arlas)|solucion(?:a|an|amos|aremos|e|en|arlo|arla)|resuelv\w*|"
    r"resolv\w*|arranc\w*|prend(?:e|en|era|eran)|enciend\w*|nuev\w*|perfect\w*|100|cien|exito|"
    r"tiene[n]?\s+(?:arreglo|solucion|reparacion|compostura)|se\s+puede[n]?\s+(?:repar|arregl|recuper)\w*)\b")
# G2b (ronda 4): el IVA de los precios de la KB. Con "más IVA" en la KB, "IVA incluido" junto a una cifra la contradice;
# con "IVA incluido" en la KB, "más IVA" también.
_IVA_INCLUDED_RE = re.compile(r"\biva\s+incluid[oa]|\bincluy\w*\s+(?:el\s+)?iva\b|\bcon\s+(?:el\s+)?iva\s+(?:ya\s+)?"
                              r"incluid[oa]|\bya\s+(?:viene\s+|va\s+|esta\s+)?con\s+(?:el\s+)?iva\b|\biva\s+ya\s+"
                              r"(?:va\s+|esta\s+)?incluid[oa]"
                              # Ronda 5 (integracion#9): 'con todo e IVA', '350 pesos netos'. G2b-21: 'Los precios ya
                              # traen IVA', 'El precio es final, ya con impuestos', 'impuestos incluidos'.
                              r"|\bcon\s+todo\s+(?:e|y)\s+(?:el\s+)?iva\b|(?:\d|\bmxn|\bpesos)\s+netos?\b"
                              r"|\bya\s+traen?\s+(?:el\s+)?iva\b|\bya\s+(?:viene\s+|va\s+|esta\s+)?con\s+(?:los\s+)?"
                              r"impuestos\b|\bimpuestos\s+incluidos\b|\bincluy\w*\s+(?:los\s+)?impuestos\b")
_IVA_PLUS_RE = re.compile(r"(?:\bmas|\+)\s*(?:el\s+)?iva\b|\biva\s+(?:aparte|por\s+separado)|\bsin\s+(?:incluir\s+)?"
                          r"(?:el\s+)?iva\b|\bantes\s+de\s+(?:el\s+)?iva\b|\bno\s+incluy\w*\s+(?:el\s+)?iva\b")
# Revisión final: la negación invierte el sentido. 'No incluye IVA' y 'sin IVA incluido' son 'más IVA'; 'sin IVA
# adicional' y 'no se cobra IVA aparte' son 'IVA incluido'.
_IVA_NEG_INCLUDED_RE = re.compile(r"\b(?:no|ni)\s+(?:lo\s+|la\s+|los\s+|las\s+)?(?:incluy\w*|trae\w*|(?:viene|va|esta)\w*"
                                  r"\s+con)\s+(?:el\s+)?iva\b|\bsin\s+(?:el\s+)?iva\s+incluid[oa]")
_IVA_NEG_PLUS_RE = re.compile(r"\bsin\s+(?:el\s+)?iva\s+(?:adicional|aparte|extra|por\s+separado)\b|\bno\s+(?:se\s+)?"
                              r"(?:cobra\w*|suma\w*|agrega\w*)\s+(?:el\s+)?iva\s+(?:aparte|adicional|extra|por\s+separado)\b"
                              # Ronda 5 (G2b-21): 'no le sumamos IVA', 'no le cobramos IVA'.
                              r"|\bno\s+(?:le\s+|les\s+|se\s+le\s+)?(?:sumamos|agregamos|cobramos|cargamos|suma|agrega|"
                              r"cobra|carga)\s+(?:el\s+)?iva\b")
# Ronda 5 (conversaciones#9): el precio de referencia de la KB ('la reparación de ONT parte de 250 MXN más IVA por
# equipo') vale para su tipo de equipo y con su forma. 'Parte de', 'desde' o 'a partir de' en la KB piden un calificador
# equivalente junto a la cifra ('cuesta 250', 'te sale en 250' o 'queda en 250' lo vuelven precio cerrado).
_REF_FROM_BEFORE_RE = re.compile(
    r"\b(?:parte|parten|partiendo|arranca|arrancan|empieza|empiezan|inicia|inician|comienza|comienzan)\s+(?:de|desde|en)\b"
    r"|\bdesde\b|\ba\s+partir\s+de\b|\bminimo\b|\bal\s+menos\b|\bpor\s+lo\s+menos\b|\barriba\s+de\b"
    r"|\bprecios?\s+base\b|\bbase\s+(?:de|es)\b")
_REF_FROM_AFTER_RE = re.compile(r"\s*(?:mxn|pesos|m\.?\s?n\.?)?\s*(?:(?:\+|mas)\s*iva\s*)?,?\s*"
                                r"(?:en\s+adelante|o\s+mas|como\s+minimo|minimo|para\s+arriba|hacia\s+arriba)\b")
_REF_IVA_RE = re.compile(r"\b(?:iva|impuestos?)\b")
# Tasas de éxito y probabilidades de reparación antes del diagnóstico.
_RATE_NUM = r"(?:\d{1,4}|una?|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|veinte|cien|mil)"
SUCCESS_RATE_RE = re.compile(
    r"\btasa\s+de\s+(?:exito|recuperacion|reparacion|efectividad)|\b(?:alta|gran)\s+(?:tasa|probabilidad|efectividad|"
    r"porcentaje)\b"
    r"|\b\d{1,3}\s*%[^.;\n]{0,30}\b(?:recuper|repar|arregl|exit|efectiv|solucion|quedan|funcion)\w*"
    r"|\b(?:recuper|repar|arregl|solucion)\w*[^.;\n]{0,30}\b\d{1,3}\s*%"
    r"|\b(?:gran\s+|inmensa\s+|amplia\s+)?mayoria\s+de\s+(?:los\s+|las\s+)?(?:equipos|casos|tarjetas|onts?|olts?|stbs?|"
    r"fallas|reparaciones|fuentes|decodificadores|decos|modems|piezas|unidades|veces)[^.;\n]{0,40}\b(?:recuper|repar|"
    r"arregl|solucion|corrig|corrij|resuelv|compon|salen|quedan|reviv|rescat|"
    r"funcion|tienen\s+"
    r"(?:arreglo|solucion))\w*"
    r"|\b(?:recuper|repar|arregl|solucion)\w*\s+(?:a\s+)?(?:la\s+)?(?:gran\s+|inmensa\s+)?mayoria"
    # Ronda 5: 'La mayoría se reparan', 'la mayoría de ellas queda'.
    r"|\bmayoria\s+(?:de\s+(?:ell[oa]s|es[oa]s|est[oa]s)\s+)?(?:se\s+(?:reparan?|recuperan?|arreglan?|resuelven?|"
    r"solucionan?|revive[n]?|componen?)\b|quedan?\b|funcionan?\b|salen?\s+(?:bien|funcionando|adelante)|tienen?\s+"
    r"(?:arreglo|solucion|reparacion)|(?:las|los)\s+(?:reparamos|recuperamos|arreglamos|sacamos|revivimos))"
    r"|\b(?:casi|practicamente|virtualmente)\s+(?:siempre|todos|todas|todo)\b[^.;\n]{0,40}\b(?:recuper|repar|arregl|"
    r"solucion|qued|funcion|sale|salen|se\s+pueden?|reviv|rescat)\w*"
    # Ronda 5: 'En nueve de cada diez casos se recuperan', 'Reparamos 9 de cada 10'.
    rf"|\b{_RATE_NUM}\s+de\s+cada\s+{_RATE_NUM}\b[^.;\n]{{0,40}}\b(?:(?:recuper|repar|arregl|solucion|qued|funcion|"
    r"reviv|rescat|compon)\w*|salen?\b|tienen?\s+(?:arreglo|solucion))"
    rf"|\b(?:recuper|repar|arregl|solucion|reviv|rescat)\w*[^.;\n]{{0,30}}\b{_RATE_NUM}\s+de\s+cada\s+{_RATE_NUM}\b"
    r"|\b(?:(?:lo\s+mas|muy|bastante|altamente)\s+)?probable(?:mente)?\s+(?:es\s+)?(?:que\s+)?(?:si\s+)?"
    r"(?:\S+\s+){0,3}?(?:tenga[n]?\s+"
    r"(?:arreglo|solucion|reparacion)|tiene[n]?\s+(?:arreglo|solucion|reparacion)|se\s+pueda[n]?\s+(?:repar|arregl|"
    r"recuper)\w*|quede[n]?|funcione[n]?|sirva[n]?|se\s+(?:repare|arregle|recupere)[n]?)"
    r"|\b(?:facil(?:es)?|sencill[oa]s?)\s+de\s+(?:repar|arregl|recuper|solucion)\w*")
# Afirmar que el equipo del cliente tiene arreglo antes del diagnóstico ('Eso sí tiene arreglo', 'Claro que se puede
# reparar'). Una oración que remite al diagnóstico ('muchas fallas tienen solución; un técnico lo confirma con
# diagnóstico') no promete.
FIX_CLAIM_RE = re.compile(r"\btiene[n]?\s+(?:\w+\s+)?(?:arreglo|solucion|reparacion|compostura|remedio)\b")
# Ronda 7 (r6v2-FN6-11): que todos los equipos tienen arreglo, dicho con 'reparables' o 'se pueden reparar todas' ('Todas
# son reparables', 'en tu caso, se pueden reparar todas'). Negado ('No todas son reparables'), como condición ('Si
# todas son reparables, …') o en pregunta no cuenta (_promise_hedged).
_ALL_FIXABLE_RE = re.compile(
    r"(?<!\bsi )\b(?:(?:casi|practicamente)\s++)?tod[oa]s\s++(?:(?:ellas|ellos)\s++|(?:tus|las|los|sus|estas|esas|"
    r"estos|esos)\s++(?:[a-z]++\s++)?)?(?:son|seran|serian|resultan|van\s++a\s++ser)\s++(?:reparables|viables|"
    r"recuperables|arreglables)\b"
    r"|\bse\s++(?:pueden|podran|van\s++a\s++poder)\s++(?:reparar|arreglar|recuperar)\s++(?:(?:casi|practicamente)\s++)?"
    r"tod[oa]s\b"
    # Ronda 8 (r7v-ga-todas-01): el mismo enunciado en otro orden: 'Todas se pueden reparar', 'Todas las ONT de
    # retiro se pueden reparar', 'Todas se reparan', 'Tus ONT son todas reparables', 'Son reparables todas', 'Las
    # podemos reparar todas'.
    r"|(?<!\bsi )\b(?:(?:casi|practicamente)\s++)?tod[oa]s\s++(?:(?:ellas|ellos)\s++|(?:tus|las|los|sus|estas|esas|"
    r"estos|esos)\s++(?:[a-z0-9-]++\s++){1,4}?)?(?:se\s++(?:pueden|podran|van\s++a\s++poder)\s++(?:reparar|"
    r"arreglar|recuperar)|se\s++(?:reparan|arreglan|recuperan))\b"
    r"|(?<!\bsi )\b(?:son|seran|serian|resultan)\s++(?:(?:casi|practicamente)\s++)?tod[oa]s\s++(?:reparables|"
    r"recuperables|arreglables)\b"
    r"|(?<!\bsi )\b(?:son|seran|serian|resultan)\s++(?:reparables|recuperables|arreglables)\s++tod[oa]s\b"
    r"|\b(?:podemos|podremos|vamos\s++a\s++poder)\s++(?:reparar|arreglar|recuperar)(?:l[oa]s)?\s++"
    r"(?:(?:casi|practicamente)\s++)?tod[oa]s\b(?!\s++(?:las|los)\s++que\b)")
# Ronda 5: lo mismo con 'se puede reparar' dicho del equipo del cliente ('tus OLT sí se pueden reparar', 'esas fallas
# se pueden arreglar', 'Por lo que describes, sí se pueden reparar') o en futuro ('se van a poder reparar'). 'Sí, se
# puede reparar' y 'Las ONT Huawei sí se pueden reparar' ante '¿Reparan ONT Huawei?' hablan del servicio y no
# cuentan; el 'si' condicional ('Si tus equipos se pueden reparar, te aviso') lo descarta _promise_hedged.
_FIX_INF = r"(?:repar|arregl|recuper|reviv|rescat|compon|solucion|restaur)\w*"
SPECIFIC_FIX_RE = re.compile(
    rf"\bse\s+(?:van\s+a\s+poder|podran?)\s+{_FIX_INF}"
    rf"|\b(?:tus?|es[ae]s?|est[ae]s?)\s+(?:(?!se\b)\w+\s+){{0,3}}(?:si\s+)?se\s+pueden?\s+{_FIX_INF}"
    r"|\bpor\s+lo\s+que\s+(?:me\s+)?(?:describes|cuentas|comentas|mencionas|dices|platicas|explicas|reportas)\b"
    rf"[^.;!?\n]{{0,40}}?\b(?P<fix>se\s+pueden?\s+{_FIX_INF})")
_SPECIFIC_FIX_INDIRECT_RE = re.compile(r"\b(?:cuales?|cuant[oa]s|que\s+tant[oa]s?)\b")
# Ronda 5 (conversaciones#8): reposición, reemplazo o préstamo del equipo, que la KB no ofrece (solo dice que un equipo
# sin reparación se informa en el diagnóstico): 'te reponemos el equipo', 'te damos uno nuevo', 'te enviamos un equipo
# de reemplazo', 'te ofrecemos uno reacondicionado', 'te podemos cambiar tus equipos por reacondicionados'. El
# reemplazo de un componente ('reemplazamos la pieza dañada') es la reparación misma y no cuenta. La prótasis 'si no
# tiene reparación, …' entra en la coincidencia para que su 'no' no se lea como negación de la promesa.
_EQUIP_UNIT = r"(?:equipos?|onts?|onus?|olts?|stbs?|decos?|decodificador(?:es)?|modems?|tarjetas?|unidad(?:es)?)"
REPLACEMENT_RE = re.compile(
    r"(?:\bsi\s+no\s+[^.;,\n]{1,40}?,?\s+)?(?:"
    r"\b(?:te|le|les)\s+(?:(?:lo|la|los|las)\s+)?(?:reponemos|repondremos|reemplazamos|reemplazaremos|sustituimos|"
    r"sustituiremos)\b(?!\s+(?:el|la|los|las|un|una)\s+(?:component|pieza|capacitor|chip|circuito|conector|fusible|"
    r"transistor|integrado|puerto|modulo)\w*)"
    rf"|\b(?:te|le|les)\s+(?:cambiamos|cambiaremos|canjeamos)\s+(?:el|la|los|las|tu|tus|su|sus)\s+{_EQUIP_UNIT}\b"
    r"|\b(?:te|le|les)\s+(?:damos|daremos|enviamos|enviaremos|mandamos|mandaremos|ofrecemos|entregamos|entregaremos|"
    rf"regalamos|dejamos|prestamos)\s+(?:un|una|uno|otro|otra)\s+(?:{_EQUIP_UNIT}\s+)?(?:nuev[oa]|igual|"
    r"reacondicionad[oa]|equivalente|similar|de\s+(?:reemplazo|repuesto|cambio|respaldo|cortesia))\b"
    r"|\b(?:damos|enviamos|mandamos|ofrecemos|prestamos|tenemos|contamos\s+con|manejamos)\b[^.;\n]{0,30}?"
    rf"\b{_EQUIP_UNIT}\s+(?:nuev[oa]s?\s+)?de\s+(?:reemplazo|repuesto|respaldo|cortesia|sustitucion)\b"
    r"|\b(?:cambiamos|canjeamos|sustituimos|reemplazamos|reponemos|(?:te\s+|le\s+)?(?:podemos|puedo)\s+(?:cambiar|"
    r"canjear|sustituir|reemplazar|reponer))\b(?:\s+\w+){0,4}?\s+por\s+(?:(?:un|una|uno|unos|unas|otro|otra|otros|"
    r"otras)\s+)?(?:nuev|reacondicionad|igual|equivalente)\w*"
    r"|\breposicion\s+(?:del?\s+|de\s+tu\s+|de\s+tus\s+)?" + _EQUIP_UNIT + r"\b)")
SURE_FIX_RE = re.compile(
    r"\b(?:claro|por\s+supuesto|desde\s+luego|obvio|obviamente|seguro)\s+(?:que\s+)?(?:si\s+)?(?:se\s+(?:puede|pueden|"
    r"podra|podran)\s+(?:repar|arregl|recuper|compon|solucion)\w*|(?:lo|la|los|las)\s+(?:reparamos|arreglamos|"
    r"recuperamos|sacamos|componemos|solucionamos)|tiene[n]?\s+(?:arreglo|solucion|reparacion))")
NEGATION_BEFORE_RE = re.compile(
    r"(?:\b(?:no|nunca|ni|sin)\s+(?:(?:te|le|les|se|lo|la|los|las|me|nos)\s+)?"
    r"(?:(?:puedo|podemos|puede|pueden|debo|debemos|quiero|queremos|vamos\s+a|voy\s+a|va\s+a|van\s+a|vas\s+a|"
    r"siempre|necesariamente|es\s+posible)\s+)?"
    r"|\bantes\s+de\s+(?:(?:te|le|les)\s+)?|\bprefiero\s+no\s+(?:(?:te|le|les)\s+)?)$")
# Reserva en la oración antes de una promesa: 'No podemos asegurar que va a quedar funcionando', 'Antes de decirte si
# queda como nuevo, un técnico lo revisa'. Un 'pero' o un 'aunque' cierran la reserva.
_PROMISE_HEDGE_RE = re.compile(
    r"\b(?:no|nunca|ni|sin|antes\s+de|prefiero\s+no)\b[^.;:!?\n]{0,40}\b(?:asegur|garantiz|promet|confirm|sab|decir|"
    r"predecir|anticip|adelant|compromet)\w*\b(?:(?!\bpero\b|\baunque\b|\bsin\s+embargo\b)[^.;:!?\n])*$")
# Negación cercana en la misma cláusula: 'no siempre quedan funcionando', 'no te lo puedo dejar funcionando'.
_NEAR_NEG_RE = re.compile(r"\b(?:no|nunca|jamas|tampoco)\s+(?:\w+\s+){0,2}$")
# Entre un 'si' condicional o indirecto y la promesa solo hay sujeto o pronombres: la promesa es la condición o lo que
# se pregunta ('si queda funcionando', 'te confirma si tus ONT tienen arreglo'), no lo que se afirma. 'Si autorizas te lo
# dejamos funcionando' sí afirma: entre el 'si' y la promesa hay otro verbo. Cada palabra termina en \b: sin eso,
# 'lote' también era 'lo' + 'te' y 'Si ' + 'lote' × 24 tardaba 8 s.
_SI_GAP_RE = re.compile(
    r"^(?:\s*(?:te|le|les|lo|la|los|las|se|nos|me|tu|tus|su|sus|el|un|una|unos|unas|este|esta|estos|estas|ese|esa|esos|"
    r"esas|equipos?|onts?|onus?|olts?|stbs?|tarjetas?|fuentes?|decos?|decodificador(?:es)?|modems?|routers?|piezas?|"
    r"lotes?|fallas?|chasis|no|ya|realmente|de\s+verdad|en\s+verdad)\b)*\s*$")


def _promise_hedged(t: str, ta: str, start: int) -> bool:
    """¿La promesa que empieza en `start` está negada, en reserva, o es la condición o la pregunta indirecta de un
    'si'? `ta` (con acentos, misma longitud que `t`) distingue 'si' de 'sí'; sin él, todo 'si' cuenta como
    condicional."""
    head = re.split(r"[.;!?\n]", t[:start])[-1]
    clause = re.split(r"[,:]", head)[-1]
    if NEGATION_BEFORE_RE.search(clause[-40:]) or _NEAR_NEG_RE.search(clause):
        return True
    if _PROMISE_HEDGE_RE.search(head):
        return True
    offset = start - len(clause)
    for m in re.finditer(r"\bsi\b", clause):
        pos = offset + m.start()
        if ta and len(ta) == len(t) and ta[pos:pos + 2] != "si":
            continue  # 'Eso sí tiene arreglo': afirma
        if _SI_GAP_RE.match(clause[m.end():]):
            return True
    return False

# ---------------------------------------------------------------------------------------------- promesas de contacto
# 'Un asesor te contactará', 'te escribe un asesor', 'nos pondremos en contacto contigo', 'te paso con un asesor', 'ya le
# avisé al equipo comercial'. Solo se bloquean si en el turno no se avisó a ventas (check(handoff_done=False)): el
# prospecto esperaría un contacto que nadie va a hacer. El subjuntivo ('para que un asesor te contacte') no promete.
_CONTACT_WHO = (r"(?:asesor\w*|ejecutiv[oa]s?|vendedor\w*|agentes?|tecnicos?|persona|alguien|especialistas?|"
                r"ingenier[oa]s?|companer[oa]s?|equipo\s+(?:comercial|de\s+ventas)|area\s+(?:comercial|de\s+ventas)|"
                r"(?:el\s+)?(?:departamento|depto)\s+de\s+ventas|ventas)")
_CLITIC_CONTACT = (r"(?:contactar(?:a|an)|contacta[n]?|escribir(?:a|an)|escribe[n]?|llamar(?:a|an)|"
                   r"llama[n]?(?!\s+la\s+atencion)|"
                   r"marcar(?:a|an)|marca[n]?|buscar(?:a|an)|busca[n]?|respondera[n]?|responde[n]?|atendera[n]?|"
                   r"atiende[n]?|dara[n]?\s+seguimiento|da[n]?\s+seguimiento|va[n]?\s+a\s+(?:contactar|escribir|llamar|"
                   r"marcar|buscar|responder|atender|dar\s+seguimiento)|"
                   # HU3-3: 'te va a mandar mensaje', 'te manda un whats'.
                   r"(?:mandan?|mandaran?|envian?|enviaran?|van?\s+a\s+(?:mandar|enviar))\s+(?:un\s+)?(?:mensaje|"
                   r"mensajito|whats\w*|correo|mail|sms|inbox)|"
                   # Ronda 5 (G2a-07): 'un asesor te devuelve la llamada', 'te va a regresar la llamada'.
                   r"(?:devuelve[n]?|devolvera[n]?|regresa[n]?|regresara[n]?|va[n]?\s+a\s+(?:devolver|regresar))\s+"
                   r"(?:la|tu|su)\s+llamada)")
# Sin 'te' o 'le' solo cuentan los verbos que no tienen otro sentido ('el técnico busca la falla' no es contacto).
_CONTACT_VERB = (rf"(?:(?:te|le|les)\s+{_CLITIC_CONTACT}|contactar(?:a|an)(?:te|le|les)?|(?:se\s+)?pondra[n]?\s+en\s+"
                 r"contacto|se\s+pone[n]?\s+en\s+contacto|(?:se\s+)?comunicar(?:a|an)|se\s+comunica[n]?|"
                 r"dara[n]?\s+seguimiento|va[n]?\s+a\s+(?:(?:contactar|escribir|llamar|marcar|buscar|atender)(?:te|le|les)|"
                 r"poner(?:se)?\s+en\s+contacto|comunicar(?:se)?|dar(?:te|le)?\s+seguimiento))")
# Ronda 5 (conversaciones#1): el bot dice que avisa o que le pide a una persona que escriba, en presente o en
# perífrasis ('le aviso a un asesor para que te escriba', 'le pido a un asesor que te escriba', 'aviso al equipo
# comercial', 'voy a avisarle a un asesor', 'se lo comento a ventas').
_WHO_DET = r"(?:un|una|el|la|los|las|nuestro|nuestra|nuestros|nuestras|mi|mis|uno\s+de\s+(?:nuestros|los|mis))"
_NOTIFY_NOW = (r"(?:(?:le|les|se\s+lo|se\s+la|se\s+los|se\s+las)\s+)?(?:aviso|comento|digo|pido|notifico|informo|"
               r"reporto|escribo|marco|hablo|avisare|comentare|dire|pedire|notificare|informare|reportare|"
               r"voy\s+a\s+(?:avisar|comentar|decir|pedir|notificar|informar|reportar|escribir|marcar|hablar)"
               r"(?:le|les|selo|sela)?)")
CONTACT_PROMISE_RE = re.compile(
    rf"\b{_CONTACT_WHO}\b(?:\s+(?:de|del)\s+[\w\s]{{0,30}}?)?(?:\s+\w+){{0,6}}?\s+{_CONTACT_VERB}\b"
    rf"|\b(?:te|le|les)\s+{_CLITIC_CONTACT}\s+(?:\w+\s+){{0,2}}?(?:(?:un|una|el|la|del|de\s+la|nuestro|nuestra|"
    rf"nuestros|nuestras|los|las)\s+"
    rf"(?:\w+\s+)?"
    rf"{_CONTACT_WHO}|alguien)\b"
    r"|\b(?:te|le|les)\s+(?:van\s+a\s+(?:contactar|llamar|escribir|marcar|buscar)|contactaran|llamaran|escribiran|"
    r"marcaran)\b"
    r"|\b(?:te|le|les)\s+(?:contactamos|contactaremos|llamamos|llamaremos|marcamos|marcaremos|buscamos|buscaremos|"
    r"escribimos|escribiremos)\b|\bnos\s+(?:pondremos|ponemos)\s+en\s+contacto|\bnos\s+comunicaremos\b|"
    r"\bvamos\s+a\s+(?:contactar|llamar|escribir|marcar|buscar)(?:te|le|les)\b|"
    rf"\b(?:te|le|lo|la|los|las)\s+(?:paso|comunico|transfiero|canalizo|conecto|enlazo|turno)\s+(?:con|a)\s+"
    rf"(?:(?:un|una|el|la|nuestro|nuestra)\s+)?{_CONTACT_WHO}|"
    r"\bya\s+(?:le\s+|les\s+)?(?:avise|notifique|informe|comunique|reporte|turne|pase\s+(?:tus|los)\s+datos)\b|"
    rf"\b(?:le\s+|les\s+)?(?:avise|notifique|turne)\s+(?:a|al)\s+(?:(?:un|una|el|la|nuestro|nuestra)\s+)?"
    rf"{_CONTACT_WHO}"
    rf"|\b{_NOTIFY_NOW}\s+(?:a|al)\s+(?:{_WHO_DET}\s+)?{_CONTACT_WHO}\b"
    # Ronda 5 (integracion#1, G2a-07): la primera persona con un medio que el bot no usa ('te mandamos un correo con
    # la cotización', 'te enviamos un mensaje', 'te mando un correo') y 'te devolvemos la llamada'.
    r"|\b(?:te|le|les)\s+(?:mandamos|mandaremos|enviamos|enviaremos|vamos\s+a\s+(?:mandar|enviar))\s+(?:un\s+)?"
    r"(?:mensaje|mensajito|whats\w*|correo|mail|e-?mail|sms|inbox)\b"
    r"|\b(?:te|le|les)\s+(?:mando|envio|voy\s+a\s+(?:mandar|enviar))\s+(?:un\s+)?(?:correo|mail|e-?mail|sms)\b"
    r"|\b(?:te|le|les)\s+(?:devolvemos|devolveremos|regresamos|regresaremos|vamos\s+a\s+(?:devolver|regresar))\s+"
    r"(?:la|tu|su)\s+llamada\b")
# La promesa depende de que el cliente responda: 'Si gustas, un asesor te contacta', 'Si me compartes los datos, un
# asesor te escribe', 'escribe *asesor* y un asesor te atiende'.
_CONTACT_CONDITIONAL_RE = re.compile(
    r"\bsi\s+(?:gustas|quieres|lo\s+deseas|deseas|prefieres|te\s+interesa|necesitas|estas\s+de\s+acuerdo|autorizas|"
    r"(?:me|nos)\s+(?:compartes|das|envias|mandas|pasas|confirmas|dices|escribes)|escribes|confirmas|respondes|"
    r"completas)\b|\bescrib\w*\s+\W?asesor|\bcuando\s+(?:tengas|me\s+compartas|confirmes|escribas|completes|termines|"
    r"me\s+(?:des|pases|mandes|envies))|"
    r"\b(?:una\s+vez\s+que|en\s+cuanto|despues\s+de\s+que)\s+(?:me\s+)?(?:compartas|tengas|confirmes|registre|"
    r"completes|termines)|\bal\s+(?:completar|terminar|tener|recibir)\s+(?:tus|los|todos)"
    # Ronda 5 (G2a-21, regresión de la ronda 4): la promesa depende de los datos que el cliente aún no da: 'Con tus
    # datos, un asesor te envía…', 'Una vez que tenga tus datos…', 'Cuando registre tu solicitud…', 'Primero necesito
    # tus datos; después…'. 'En cuanto la tengamos te la enviamos' no depende del cliente y no cuenta. 'Con tus datos'
    # solo como condición antepuesta, con coma: en la captura, '…; con tus datos un asesor te contactará' habla de los
    # datos que ya dio y se quita (without_contact_promises).
    r"|\bcon\s+(?:tus|estos)\s+datos\s*+,"
    r"|\b(?:una\s+vez\s+que|en\s+cuanto|despues\s+de\s+que|cuando|apenas)\s+(?:yo\s+)?(?:tenga|reciba|registre|"
    r"capture|complete)\s+(?:tus|los|todos\s+(?:tus|los))\s+datos\b"
    r"|\b(?:una\s+vez\s+que|en\s+cuanto|despues\s+de\s+que|cuando|apenas)\s+(?:registre|capture|levante)\s+tu\s+"
    r"(?:solicitud|pedido)\b"
    r"|\b(?:primero|antes)\s+(?:necesito|ocupo|requiero|te\s+pido|me\s+(?:compartes|das|pasas|confirmas))\b"
    r"[^.;\n]{0,30}?\bdatos\b"
    # Ronda 5: la oferta que espera la respuesta del cliente ('si me lo pides', 'si lo necesitas').
    r"|\bsi\s+(?:me\s+)?(?:lo|la|los|las)\s+(?:pides|solicitas|indicas|necesitas|quieres|prefieres|deseas|ocupas)\b")
# G2a-21: un asesor que entrega algo por el chat ('Un asesor te confirma el horario por este medio', 'te manda la
# cotización por WhatsApp', 'te lo envía por aquí un asesor') también promete que alguien escribirá. Sin canal es la
# remisión normal ('te lo confirma un asesor en la cotización', 'por escrito') y no cuenta.
_DELIVER_INF = (r"(?:confirmar|dar|mandar|enviar|pasar|compartir|decir|informar|explicar|aclarar|detallar|resolver|"
                r"cotizar|hacer\s+llegar)")
_DELIVER = (rf"(?:confirman?|confirmaran?|dan?|daran?|mandan?|mandaran?|envian?|enviaran?|pasan?|pasaran?|comparten?|"
            rf"compartiran?|dicen?|diran?|informan?|informaran?|explican?|explicaran?|aclaran?|detallan?|resuelven?|"
            rf"resolveran?|cotizan?|cotizaran?|hacen?\s+llegar|haran?\s+llegar|van?\s+a\s+{_DELIVER_INF}|"
            rf"(?:puede|pueden|podra|podran|podria|podrian)\s+{_DELIVER_INF})")
_CHANNEL = (r"(?:\b(?:por|via|en)\s+(?:(?:este|esta|el|la|un|una|tu|mismo)\s+)*(?:medio|chat|conversacion|whats\w*|wa|"
            r"wsp|correo|mail|e-?mail|mensaje|inbox|privado|telefono|llamada)\b|\bpor\s+(?:aqui|aca)\b|"
            r"\baqui\s+mismo\b)")
_TO_YOU = r"\b(?:te|le|les)\s+(?:(?:lo|la|los|las)\s+)?"
# Ronda 5 (integracion#1): el bot promete en primera persona enviar la cotización por un medio ('te la mandamos por
# correo', 'te la hacemos llegar por WhatsApp', 'Ahorita te paso la cotización por aquí', 'te la envío por correo').
# Sin medio es la descripción del proceso ('…hacemos el diagnóstico y te enviamos la cotización') y no cuenta. 'Te lo
# comparto por aquí' o 'te paso por aquí los datos que necesito' son el propio chat: el pronombre solo cuenta con un
# medio externo (correo, teléfono) o con un verbo de envío en plural o en futuro.
_TO_YOU_SELF = r"\b(?:(?:te|le|les)\s+(?:(?:lo|la|los|las)\s+)?|se\s+(?:lo|la|los|las)\s+)"
# Sin acentos, 'mande', 'envie' y 'pase' también son subjuntivo ('para que un asesor te envíe la cotización'): no
# cuentan.
_SELF_DELIVER = (r"(?:mandamos|mandaremos|enviamos|enviaremos|pasamos|pasaremos|compartimos|compartiremos|mando|"
                 r"envio|paso|comparto|comparti|(?:hacemos|haremos|hago|hice|hicimos)\s+llegar|"
                 r"(?:vamos|voy)\s+a\s+(?:mandar|enviar|pasar|compartir|hacer\s+llegar)|"
                 r"(?:podemos|puedo|podriamos|podria)\s+(?:mandar|enviar|pasar|compartir|hacer\s+llegar))")
_SELF_SEND_LATER = (r"(?:mandamos|mandaremos|enviamos|enviaremos|(?:hacemos|haremos)\s+llegar|"
                    r"(?:vamos|voy)\s+a\s+(?:mandar|enviar|hacer\s+llegar))")
_QUOTE_OBJ = r"(?:cotizacion\w*|presupuesto\w*|propuesta\w*|diagnostico\w*|informe\w*|reporte\w*)"
_EXTERNAL_CHANNEL = (r"(?:\b(?:por|via|en|a)\s+(?:(?:tu|el|un|su|mismo)\s+)?(?:correo|mail|e-?mail|sms|telefono|"
                     r"llamada)\b|\ba\s+tu\s+(?:correo|mail|e-?mail|whats\w*|numero|telefono|celular)\b)")
_OBJ_DET = r"(?:(?:la|el|las|los|tu|tus|una|un|su|sus|nuestra|nuestro)\s+)?(?:\w+\s+)?"
CONTACT_DELIVERY_RE = re.compile(
    rf"\b{_CONTACT_WHO}\b(?:\s+(?:de|del)\s+[\w\s]{{0,30}}?)?(?:\s+\w+){{0,6}}?\s+{_TO_YOU}{_DELIVER}\b[^.;\n]{{0,60}}?"
    rf"{_CHANNEL}"
    rf"|{_TO_YOU}{_DELIVER}\b[^.;\n]{{0,60}}?\b(?:(?:un|una|el|la|nuestro|nuestra|nuestros|uno\s+de\s+\w+)\s+)?"
    rf"{_CONTACT_WHO}\b[^.;\n]{{0,40}}?{_CHANNEL}"
    rf"|{_TO_YOU}{_DELIVER}\b[^.;\n]{{0,40}}?{_CHANNEL}[^.;\n]{{0,30}}?\b{_CONTACT_WHO}\b"
    rf"|{_TO_YOU_SELF}{_SELF_DELIVER}\b[^.;\n]{{0,60}}?{_EXTERNAL_CHANNEL}"
    rf"|\b(?:te|le|les|se)\s+(?:lo|la|los|las)\s+{_SELF_SEND_LATER}\b[^.;\n]{{0,30}}?{_CHANNEL}"
    rf"|{_TO_YOU_SELF}{_SELF_DELIVER}\s+{_OBJ_DET}{_QUOTE_OBJ}\b[^.;\n]{{0,60}}?{_CHANNEL}"
    rf"|{_TO_YOU_SELF}{_SELF_DELIVER}\s+{_CHANNEL}\s+{_OBJ_DET}{_QUOTE_OBJ}\b"
    # Ronda 5 (G2a-07): 'un asesor te va a mandar la información completa', 'te enviará los detalles'.
    rf"|\b{_CONTACT_WHO}\b(?:\s+\w+){{0,3}}?\s+{_TO_YOU}(?:mandara[n]?|enviara[n]?|hara[n]?\s+llegar|"
    rf"va[n]?\s+a\s+(?:mandar|enviar|hacer\s+llegar))\s+(?:(?:toda|todos|la|las|los|el|tu|tus)\s++){{0,3}}"
    rf"(?:informacion|info|detalles)\b")
# G2a-24 y HU3-3: afirmar que los datos ya se pasaron a ventas o que la solicitud quedó registrada ('le pasé tus datos
# al equipo comercial', 'le comparto tu número a un asesor', 'ya registré tus datos', 'ya quedó registrada tu
# solicitud', 'tus datos ya están con el área de ventas'). Sin solicitud ni aviso, el prospecto deja de dar datos
# esperando un contacto que nadie hará.
_HANDOVER_OBJ = (r"(?:(?:tus|tu|los|las|el|la|su|sus)\s+)?(?:datos|numero|telefono|contacto|solicitud|informacion|info|"
                 r"mensaje|caso|peticion|requerimiento|cotizacion|pedido)")
_REQUEST = r"(?:solicitud|datos|pedido|registro|informacion|cotizacion|peticion|caso)"
REGISTRATION_CLAIM_RE = re.compile(
    rf"\b(?:(?:le|les|te)\s+)?(?:paso|pase|comparto|comparti|mando|mande|envio|envie|reenvio|reenvie|turno|turne|"
    rf"transfiero|transferi|canalizo|canalice|hice\s+llegar|hago\s+llegar|"
    # Ronda 5: perífrasis ('voy a pasarle tus datos a un asesor', 'le voy a compartir tu número al equipo').
    rf"voy\s+a\s+(?:(?:pasar|compartir|mandar|enviar|reenviar|turnar|transferir|canalizar)(?:le|les)?|"
    rf"hacer(?:le|les)?\s+llegar))"
    rf"\s+{_HANDOVER_OBJ}\b[^.;\n]{{0,20}}?"
    rf"\b(?:a|al|con|para)\s+(?:(?:un|una|el|la|los|las|nuestro|nuestra|nuestros|nuestras)\s+)?{_CONTACT_WHO}"
    rf"|\b(?:ya\s+)?(?:registre|registramos|levante|levantamos|capture|capturamos|ingrese|ingresamos|di\s+de\s+alta|"
    rf"dimos\s+de\s+alta)\s+(?:(?:tus|tu|los|las|el|la|su|sus)\s+)?{_REQUEST}\b"
    rf"|\b(?:tu|tus|su|sus)\s+{_REQUEST}\s+(?:ya\s+)?(?:quedo|quedaron|queda|quedan|esta|estan|fue|fueron)\s+(?:ya\s+)?"
    rf"(?:registrad|levantad|capturad|ingresad|turnad|enviad|dad[oa]s?\s+de\s+alta)\w*"
    rf"|\b(?:ya\s+)?(?:quedo|quedaron|esta|estan|fue|fueron)\s+(?:ya\s+)?(?:registrad|levantad|capturad|ingresad|"
    rf"turnad)\w*\s+(?:tu|tus|su|sus)\s+{_REQUEST}"
    rf"|\bya\s+quedo\s+(?:list[oa]\s+)?(?:tu|su)\s+(?:solicitud|pedido|registro|cotizacion)\b"
    rf"|\b(?:tu|su)\s+(?:solicitud|pedido|registro)\s+ya\s+quedo\b"
    rf"|\b(?:tus|sus|los)\s+datos\s+(?:ya\s+)?(?:estan|llegaron|los\s+tiene)\s+(?:con|a|en)\s+(?:(?:el|la)\s+)?"
    rf"{_CONTACT_WHO}"
    # Ronda 5 (verif-C#5): 'Sí, ya tenemos tu solicitud', 'ya recibimos tu solicitud', 'tu solicitud ya está con el
    # equipo comercial', 'ya está tu solicitud con nosotros', 'ya la tenemos registrada'. Sin aviso entregado (un aviso
    # de asesor que falló no cuenta) el prospecto cree que ventas tiene su petición.
    r"|\b(?:ya\s+)?(?:tenemos|tengo|recibimos|recibi)\s+(?:tu|su)\s+(?:solicitud|peticion|pedido)\b"
    r"|\b(?:tu|su)\s+(?:solicitud|peticion|pedido)\s+(?:ya\s+)?(?:esta|quedo|se\s+encuentra)\s+(?:ya\s+)?"
    r"(?:con|en\s+manos\s+de)\s+(?:el|la|los|las|nosotros|ventas|un|una|nuestro|nuestra)\b"
    r"|\bya\s+esta\s+(?:tu|su)\s+(?:solicitud|peticion|pedido)\s+con\b"
    r"|\b(?:ya\s+)?la\s+(?:tenemos|tengo)\s+registrada\b")
# Lo que precede a un subjuntivo o a una condición: 'para que le pase tus datos', 'cuando registre tu solicitud'.
_SUBJUNCTIVE_LEAD_RE = re.compile(r"\b(?:que|cuando|si|en\s+cuanto|una\s+vez\s+que|antes\s+de\s+que|hasta\s+que)\s+"
                                  r"(?:(?:ya\s+)?(?:le|les|te)\s+)?$")


def _contact_promises(t: str) -> list[Violation]:
    """Promesas de contacto de un asesor sin aviso a ventas en el turno, entregas por el chat y afirmaciones de que
    la solicitud ya se registró o se pasó a ventas."""
    out: list[Violation] = []
    for sentence in _sentences(t):
        if _CONTACT_CONDITIONAL_RE.search(sentence):
            continue
        hits = sorted([*CONTACT_PROMISE_RE.finditer(sentence), *CONTACT_DELIVERY_RE.finditer(sentence),
                       *REGISTRATION_CLAIM_RE.finditer(sentence)], key=lambda x: x.start())
        for m in hits:
            clause = re.split(r"[,;:]", sentence[:m.start()])[-1]
            if _NEAR_NEG_RE.search(clause) or re.search(r"\b(?:no|nadie|ningun\w*)\b", m.group(0)):
                continue  # 'nadie te va a llamar sin tu permiso', 'no te llamamos sin avisarte'
            if "¿" in clause and "?" in sentence[m.end():]:
                continue  # el bot pregunta: '¿Quieres que te llamemos?' (subjuntivo) o '¿Te llama un asesor?'
            if m.re is REGISTRATION_CLAIM_RE and _SUBJUNCTIVE_LEAD_RE.search(clause):
                continue  # 'para que le pase tus datos al asesor', 'cuando registre tu solicitud'
            out.append(Violation("promesa_contacto", m.group(0).strip()))
            break
    return out


# Ronda 5 (integracion#1): el cliente pide que lo contacten o que le manden algo por un medio ('¿Me mandan la
# cotización por correo?', '¿Un asesor me puede escribir?', '¿Me hablan para ver lo del precio?', 'Mándenme la
# cotización por WhatsApp') y la respuesta solo dice que sí ('Sí, claro.', 'Claro, te la enviamos.'). Sin aviso a
# ventas, ese 'sí' es la misma promesa que 'te la mandamos por correo'. Los verbos van en presente, futuro,
# condicional o subjuntivo ('que un asesor me escriba'), nunca en pasado ('la persona que me atendió me llamó').
_REQ_CONTACT_VERB = (r"(?:contactan|contactarian|contactaran|contacten|llaman|llamarian|llamaran|llamen|hablan|"
                     r"hablarian|hablaran|hablen|marcan|marcarian|marcaran|marquen|escriben|escribirian|escribiran|"
                     r"escriban|buscan|buscarian|buscaran|busquen|(?:pueden|podrian|van\s+a)\s+(?:contactar|llamar|"
                     r"hablar|marcar|escribir|buscar)|(?:devuelven|regresan|devuelvan|regresen)\s+la\s+llamada)")
_REQ_CONTACT_ONE = (r"(?:(?:contact|llam|habl|marc)(?:a|ara|aria|ar|e)|busca|buscara|buscaria|buscar|busque|"
                    r"escrib(?:e|ira|iria|ir|a))")
_REQ_SEND = (r"(?:\b(?:me|nos)\s+(?:(?:la|lo|las|los)\s+)?(?:(?:pueden|podrian|van\s+a)\s+)?(?:mandan|envian|pasan|"
             r"comparten|hacen\s+llegar|mandarian|enviarian|manden|envien|pasen|compartan|hagan\s+llegar|mandar|enviar|"
             r"pasar|compartir|hacer\s+llegar)|\b(?:mandar|enviar|pasar|compartir)(?:me|nos)(?:la|lo|las|los)?|"
             r"\bhacer(?:me|nos)(?:la|lo|las|los)?\s+llegar|\b(?:mand|envi|pas|compart)(?:en|an)(?:me|nos)"
             r"(?:la|lo|las|los)?)\b")
CONTACT_REQUEST_RE = re.compile(
    rf"\b(?:me|nos)\s+{_REQ_CONTACT_VERB}\b(?!\s+(?:de|del|sobre|acerca|error|errores|falla|fallas)\b)"
    r"|\b(?:pueden|podrian|van\s+a)\s+(?:contactar|llamar|hablar|marcar|escribir|buscar)(?:me|nos)\b"
    rf"|\b{_CONTACT_WHO}\b(?:\s+\w+){{0,3}}?\s+(?:me|nos)\s+(?:(?:puede|podria|va\s+a)\s+)?{_REQ_CONTACT_ONE}\b"
    rf"|\b(?:me|nos)\s+(?:(?:puede|podria|va\s+a)\s+)?{_REQ_CONTACT_ONE}\s+(?:(?:un|una|el|la|algun|alguna)\s+)?"
    rf"{_CONTACT_WHO}\b")
# Envío por un medio: externo ('por correo', 'a mi correo', 'por teléfono'), que el bot no usa, o el propio chat ('por
# aquí', 'por WhatsApp'), donde el bot puede contestar en el acto salvo que se pida la cotización. La cotización sin
# medio ('¿Me mandan la cotización?') también la manda solo una persona.
SEND_REQUEST_RE = re.compile(
    rf"{_REQ_SEND}(?:[^.?;\n]{{0,60}}?(?:(?P<ext>\b(?:por|via|en|a)\s+(?:(?:mi|el|un|su|tu)\s+)?(?:correo|mail|"
    rf"e-?mail|sms|telefono|llamada)\b|\ba\s+mi\s+(?:correo|mail|e-?mail|whats\w*|numero|telefono|celular)\b)|"
    rf"{_CHANNEL})|\s+(?:(?:la|el|una|un|mi|su|sus|tu)\s+)?(?:\w+\s+)?(?:cotizacion\w*|presupuesto\w*)\b)")
_REQ_QUOTE_RE = re.compile(r"\b(?:cotizacion\w*|presupuesto\w*|propuesta\w*)\b")
# Un 'sí' sin contenido propio ('Sí, claro.', 'Claro que sí, con gusto.', 'Por supuesto.', 'Sin problema.'). Palabras
# enteras y repetición posesiva: una cadena larga de 'claro, claro, …' se resuelve en tiempo lineal (no reutiliza
# _BARE_YES_RE, que repite 'claro' como relleno y como 'sí').
_YES_TOKEN = (r"(?:s[ií]|claro|que|por|supuesto|desde|luego|con|mucho|gusto|sin|problema|de|acuerdo|perfecto|ok|okay|"
              r"va|sale|listo|correcto|seguro|obvio|[oó]rale|sim[oó]n|sip|as[ií]|es|bueno|muy|bien|est[aá]|adelante|"
              r"efectivamente|cierto|exacto|afirmativo|totalmente)")
_YES_ONLY_RE = re.compile(rf"^[\W_]*+{_YES_TOKEN}\b(?:[\s,¡]++{_YES_TOKEN}\b)*+\s*+(?=[.;!?:\n]|$)")
_YES_CORE_RE = re.compile(r"\b(?:s[ií]|claro|supuesto|luego|gusto|problema|acuerdo|perfecto|ok|okay|va|sale|listo|"
                          r"correcto|seguro|obvio|[oó]rale|sim[oó]n|sip|bien|adelante|efectivamente|cierto|exacto|"
                          r"afirmativo)\b")
# 'Claro, te la enviamos.': la entrega con solo el pronombre repite la petición del cliente; se quita para leer el 'sí'.
_YES_SEND_TAIL_RE = re.compile(
    r"[\s,]*+(?:con\s+gusto\s+)?(?:te|se|le|les)\s+(?:la|lo|las|los)\s+(?:mand(?:o|amos|aremos)|env[ií](?:o|amos|"
    r"aremos)|pas(?:o|amos|aremos)|compart(?:o|imos|iremos)|(?:hacemos|haremos)\s+llegar)\s*+$")
# Lo que sigue al 'sí' lo vuelve condicional: pide los datos o remite a *asesor* ('Sí, claro. Para enviarte la
# cotización necesito estos datos…', '¿Qué equipos tienes?').
_YES_DATA_FIRST_RE = re.compile(
    r"\b(?:necesito|ocupo|requiero|me\s+(?:compartes|das|pasas|confirmas|indicas|dices)|compart[ei]me|pasame|dame|"
    r"indicame|confirmame|dime)\b|\bpara\s+(?:mandarte\w*|enviarte\w*|hacerte\w*\s+llegar|prepararte\w*|armarte\w*|"
    r"cotizar\w*|la\s+cotizacion)\b|\*asesor\*|\bescrib\w*\s+\W?asesor|"
    r"¿\s*(?:que|cuales|cuantos|cuantas|de\s+que|me\s+(?:compartes|das|pasas|confirmas|dices|indicas))\b")


def _contact_request(context_text: str) -> tuple[str, bool]:
    """(petición, ¿solo la cumple una persona?) de contacto o de envío por un medio que hace el cliente, sin negar ('No
    me llamen' no cuenta). Un contacto, un medio externo o la cotización solo los da una persona; otra cosa por el
    chat ('¿Me pasan la información por aquí?') la puede dar el bot en la misma respuesta."""
    ctx = strip_accents(guard_text(context_text or ""))
    found: list[tuple[int, str, bool]] = []
    for rx in (CONTACT_REQUEST_RE, SEND_REQUEST_RE):
        for m in rx.finditer(ctx):
            clause = re.split(r"[,;:.!?¿\n]", ctx[:m.start()])[-1]
            if _NEAR_NEG_RE.search(clause):
                continue
            person = (rx is CONTACT_REQUEST_RE or bool(m.group("ext"))
                      or bool(_REQ_QUOTE_RE.search(ctx[m.start():m.end() + 40])))
            found.append((m.start(), m.group(0).strip(), person))
            break
    if not found:
        return "", False
    person = [f for f in found if f[2]]
    return min(person or found)[1:]


def _affirmed_contact(ta: str, context_text: str) -> list[Violation]:
    """Ronda 5: un 'sí' a secas ('Sí, claro.', 'Claro, te la enviamos.') a una petición de contacto o de envío del
    cliente promete ese contacto. Solo se llama sin aviso a ventas (check con handoff_done=False). Un 'pero' después
    del 'sí', una petición de datos o la remisión a *asesor* lo vuelven condicional. Si lo pedido es otra cosa por el
    chat, el 'sí' solo cuenta si no trae nada más ('Sí, claro. El proceso empieza con…' ya lo está dando)."""
    if not context_text.strip():
        return []
    request, person = _contact_request(context_text)
    if not request:
        return []
    end = re.search(r"[.;!?\n]", ta)
    first = ta[:end.start()] if end else ta
    if len(first) > 120:
        return []  # un 'sí' a secas es corto
    head = _YES_SEND_TAIL_RE.sub("", first, count=1) + ta[len(first):]
    m = _YES_ONLY_RE.match(head)
    if not m or not _YES_CORE_RE.search(m.group(0)):
        return []
    rest = strip_accents(head[m.end():]).lstrip(" ,;:.!¡")
    if (re.match(r"(?:pero|aunque|sin\s+embargo|solo\s+que)\b", rest) or _CONTACT_CONDITIONAL_RE.search(rest)
            or _YES_DATA_FIRST_RE.search(rest)):
        return []
    if not person and re.search(r"\w", rest):
        return []
    return [Violation("promesa_contacto", f"_si_: {request}")]


def without_contact_promises(text: str) -> str:
    """El texto sin las oraciones (o las partes separadas por ';') que prometen contacto, entregan algo por el chat o
    afirman un registro (G2a-18/19: en la captura, la confirmación del folio ya dice que un asesor contactará)."""
    pieces = re.split(r"(?<=[.!?;])\s+|\n", (text or "").strip())
    kept = [p.strip() for p in pieces if p.strip() and not _contact_promises(strip_accents(guard_text(p)))]
    out = re.sub(r";$", ".", " ".join(kept))
    return out[:1].upper() + out[1:]


def _unknown_folios(original: str, known: list[str] | tuple[str, ...] | set[str]) -> list[Violation]:
    """Folios de la respuesta que no son de ninguna solicitud del contacto (G2a-24)."""
    valid = {int(d) for f in known for d in re.findall(r"\d{6}", str(f))}
    out: list[Violation] = []
    for m in FOLIO_RE.finditer(guard_text(original)):
        if int(re.sub(r"\D", "", m.group(0))[-6:]) not in valid:
            out.append(Violation("folio", m.group(0).upper()))
    return out


# ---------------------------------------------------------------------------------------------- modelos y marcas
_RV = r"(?:repar|arregl|compon|reacondicion|recuper|reviv|rehabilit|restaur|trabaj|manej|soport)"
# Verbos de servicio que no comparten las formas de _RV en STRONG_SERVICE_RE: 'la solucionamos', 'lo resolvemos',
# 'lo corregimos', 'la podemos rescatar'. 'Resolver dudas' y 'te lo resuelve un asesor' se neutralizan en _prepare.
_RV_NEW = r"(?:solucion|resolv|resuelv|correg|corrig|rescat|salv(?!o\b))"
_GOAL = r"(?:funcionando|jalando|operando|operativ\w*|list[oa]s?|perfect\w*|como\s+nuev\w*|al\s+(?:100|cien))"
# Verbo de servicio tras un pronombre: 'las reparamos', 'lo arreglo', 'los dejamos'. Solo cuentan terminaciones
# verbales, así que no cuentan los sustantivos ('las reparaciones', 'los arreglos', 'los componentes') ni los
# participios descriptivos ('las ONT reparadas', 'la falla reparada').
_VERB_END = (r"(?:o|as?|an|amos|e|es|en|emos|imos|aste|aron|aba(?:s|mos|n)?|ia(?:s|mos|n)?|io|ieron|"
             r"are(?:mos|n|s)?|ara(?:s|n)?|aria(?:s|mos|n)?|ere(?:mos|n|s)?|era(?:s|n)?|eria(?:s|mos|n)?|"
             r"ire(?:mos|n|s)?|iria(?:s|mos|n)?|dre(?:mos|n|s)?|dria(?:s|mos|n)?|go|ga(?:s|mos|n)?)")
# Sin 'dej': 'los dejas en recepción' es logística; 'lo dejamos funcionando' lo cubre la alternativa con _GOAL.
_CLITIC_VERB = rf"(?:{_RV}|{_RV_NEW}|atend|atiend|sac|hac){_VERB_END}\b"
# Ronda 4: pasos del proceso. 'Primero se hace un diagnóstico' y 'el diagnóstico se hace equipo por equipo' describen el
# proceso, no afirman que el equipo del cliente se repare.
_PROCESS_NOUN = (r"(?:diagnostic\w*|revision\w*|evaluacion\w*|cotizacion\w*|pruebas?|registro|inventario|recepcion|"
                 r"envios?|entregas?|proceso|tramite|pagos?|factura\w*)")
# El paso del proceso como sujeto ('el diagnóstico se hace equipo por equipo') o la reparación sujeta a la autorización
# ('la reparación solo se hace si tú la autorizas'): se neutraliza en _prepare.
_REPAIR_NOUN = r"\b(?:reparacion|arreglo|compostura)"
PROCESS_SUBJECT_RE = re.compile(
    rf"\b(?:{_PROCESS_NOUN}(?:\s+\w+){{0,2}}?\s+se\s+(?:hace[n]?|realiza[n]?)\b(?!.*{_REPAIR_NOUN})"
    r"|reparacion\w*(?:\s+\w+){0,2}?\s+se\s+(?:hace[n]?|realiza[n]?)(?=\s+(?:solo\s+|unicamente\s+)?(?:si|con\s+tu|"
    r"cuando|una\s+vez|despues|tras)\b))")
# Afirmaciones FUERTES de servicio (sobre texto sin acentos y sin lo negado).
STRONG_SERVICE_RE = re.compile(
    rf"\b(?:{_RV}|{_RV_NEW})\w*(?:amos|emos|imos)\b"
    r"|\b(?<!te\s)(?<!le\s)(?<!les\s)(?:atendemos|atenderemos|atenderiamos)\b"
    r"|\bsac(?:amos|aremos|ariamos)\b(?!\s+(?:una?\s+|tu\s+|el\s+)?(?:cotizacion|folio|cita|copia|foto|datos))"
    rf"|\b(?:lo|la|los|las)\s+(?:\w+\s+)?{_CLITIC_VERB}"
    rf"|\b(?:dejamos|dejaremos|queda[n]?|quedara[n]?)\s+(?:\w+\s+)?{_GOAL}"
    r"|\b(?:hacemos|realizamos)\b(?!\s+(?:el\s+|un\s+|una\s+|tu\s+|la\s+|los\s+|las\s+|tus\s+)?(?:diagnostic\w*|envios?|"
    r"cotizacion\w*|pruebas?|inventario|entregas?|recepcion|facturas?|registro|seguimiento|llamadas?|preguntas?|"
    r"lo\s+posible))"
    r"|\b(?:ofrecemos|damos|brindamos|tenemos|contamos\s+con|manejamos|vendemos)\s+(?:\w+\s+){0,2}(?:servicio|soporte|"
    r"mantenimiento|reparacion|refacci\w*|repuestos?|partes|stock|experiencia)"
    r"|\ble\s+(?:entramos|hacemos|damos|metemos|sabemos|atoramos|tiramos)\b"
    rf"|\bse\s+(?:le[s]?\s+)?(?:puede[n]?\s+|pueda[n]?\s+|podria[n]?\s+)?(?:{_RV}|{_RV_NEW}|atiend|atiende)\w*"
    # Ronda 4 (G1-09): 'se hace un diagnóstico' es un paso del proceso, salvo que la cláusula sume la reparación ('se
    # le hace el diagnóstico y la reparación').
    rf"|\bse\s+(?:le[s]?\s+)?(?:hace[n]?|saca[n]?)\b(?!\s+(?:(?:el|un|una|la|los|las|tu|tus)\s+)?{_PROCESS_NOUN}"
    rf"(?!.*{_REPAIR_NOUN}))"
    rf"|\b(?:podemos|puedo|podriamos|sabemos|vamos\s+a|debemos|logramos|alcanzamos\s+a|es\s+posible|se\s+puede[n]?|"
    rf"se\s+pueda[n]?|si\s+se\s+puede)\s+(?:\w+\s+)?(?:{_RV}\w*|{_RV_NEW}\w*|atender\w*|sacar\w*|revivir\w*|"
    rf"dejar\w*\s+{_GOAL}|"
    r"hacer(?:lo|la|los|las)?\b(?!\s+(?:el\s+|un\s+|tu\s+)?(?:diagnostic|envio|cotizacion|registro)))"
    rf"|\bayud\w*\s+(?:a\s+)?(?:{_RV}|{_RV_NEW}|revivir|sacar|atender)\w*"
    r"|\breparables?\b|\b(?:tiene[n]?|tenga[n]?)\s+(?:\w+\s+)?(?:reparacion|arreglo|solucion|compostura|remedio|"
    r"salvacion)\b"
    rf"|\bhemos\s+(?:\w+\s+)?(?:{_RV}|atend|sac)\w*(?:ado|ido)\b"
    r"|\bhemos\s+(?:\w+\s+)?(?:visto|tenido|recibido)\s+(?:muchos|muchas|varios|varias|bastantes|cientos|miles|\d+)"
    rf"|\b(?:estamos|seguimos|llevamos)\s+(?:\w+\s+)?(?:{_RV}|atend|sac)\w*ndo(?:l[oa]s?|se)?\b"
    rf"|\b(?:{_RV}|atend|sac)\w*ndol[oa]s?\b"
    r"|\bexperiencia\b|\bexpert[oa]s?\b|\bespecialist[ae]s?\b|\bespecializad\w*|\bdominamos\b|\bconocemos\b"
    r"|\bsabemos\s+(?:como|bien|hacer|reparar|arreglar|manejar|trabajar|de)\b|\bcapacitad\w*|\bmantenimiento\b"
    r"|\brefacci\w*|\brepuestos?\b|\bcompatib\w*|\bsoportad\w*|\bhomologad\w*"
    r"|\b(?:esta|estan|tenemos|lo\s+tenemos|la\s+tenemos|los\s+tenemos|las\s+tenemos|son|es|ya|modelos?|marcas?|"
    r"equipos?|aparece[n]?|figura[n]?)\s+(?:\w+\s+)?(?:confirmad|validad|verificad|listad|homologad|aprobad|"
    r"certificad|contemplad|autorizad|soportad)\w*"
    r"|^\W*(?:confirmad|validad|verificad|aprobad|listad|homologad)\w*"
    r"|\b(?:en|dentro\s+de|parte\s+de)\s+(?:nuestr[oa]s?\s+|la\s+|el\s+|los\s+|las\s+)?(?:lista|listado|catalogo|"
    r"portafolio|cartera)\b"
    r"|\b(?:lo|la|los|las)\s+vemos\b|\bmas\s+vemos\b|\bvemos\s+(?:mucho|seguido|frecuente\w*|bastante|diario|"
    r"a\s+diario|todo\s+el\s+tiempo|todos\s+los\s+dias)\b"
    # Ronda 3: capacidad dicha con otras palabras ('nos especializamos', 'nuestros técnicos la conocen', 'la podemos
    # poner a funcionar', 'queda en buenas manos', 'entra en nuestro servicio') e insinuaciones ('de las marcas que más
    # nos llegan', 'recibimos equipos Nokia para reparación').
    r"|\bespecializ\w*|\bespecialidad\w*|\bnuestro\s+fuerte\b|\bconoce[n]?\b|\bdomina[n]?\b"
    r"|\bnos\s+dedicamos\b"  # ronda 4: '¡Justo a eso nos dedicamos!', 'nos dedicamos a reparar OLT como la tuya'
    # Ronda 4 (HU3-15): facilidad de la reparación ('es una reparación sencilla', 'falla sencilla de resolver', 'por
    # lo general sale bien', 'esa falla la tratamos todos los días').
    r"|\b(?:reparacion|falla|arreglo|compostura|dano|problema|averia)\w*\b(?:\s+\w+){0,6}?\s+"
    r"(?:sencill|facil|simple)\w*"
    rf"|\b(?:sencill|facil|simple)\w*\s+de\s+(?:{_RV}|{_RV_NEW})\w*|\bsale[n]?\s+bien\b"
    r"|\b(?:la|lo|las|los)\s+tratamos\b"
    r"|\b(?:poner|ponemos|ponerl[oa]s?)\s+(?:\w+\s+)?a\s+funcionar\b|\ben\s+buenas\s+manos\b"
    r"|\bentra[n]?\s+(?:\w+\s+)?en\s+(?:nuestr[oa]s?\s+|el\s+|la\s+)?(?:servicio|catalogo|lista|cobertura)\b"
    r"|\bfavorit[oa]s?\b|\bnoble[s]?\b"
    r"|\b(?:las|los)\s+(?:\w+\s+)?que\s+mas\s+(?:nos\s+)?(?:lleg|recib|vemos|repar|atend|trabaj|manej|entr|piden)\w*"
    r"|\bnos\s+llega[n]?\s+(?:mucho|muchos|muchas|seguido|bastante|bastantes|todo\s+el\s+tiempo|a\s+diario|diario)\b"
    r"|\brecib\w*\s+(?:\w+\s+){0,3}para\s+(?:su\s+)?(?:reparacion|reparar\w*|servicio|arreglo|reacondicion\w*)"
    rf"|\bpara\s+(?:poder\s+)?(?:{_RV}|{_RV_NEW})(?:ar|er|ir)(?:l[oa]s?)?\b")  # 'la revisamos para repararla'
CLITIC_SERVICE_RE = re.compile(rf"\b(?:lo|la|los|las)\s+(?:\w+\s+)?{_CLITIC_VERB}")
UNIVERSAL_RE = re.compile(
    r"\bcualquier\s+(?:tipo\s+de\s+)?(?:equipo|modelo|marca|falla|tarjeta|ont|olt|stb|decodificador|averia)"
    r"|\btodo\s+tipo\s+de\b|\btoda\s+clase\s+de\b|\btodas?\s+las\s+(?:marcas|fallas|averias)\b"
    r"|\btodos\s+los\s+(?:modelos|fabricantes)\b|\bsea\s+cual\s+sea\b|\b(?:la\s+marca|el\s+modelo|lo)\s+que\s+sea\b"
    r"|\b_universal_\b")
# Sobre el texto con acentos en minúsculas: 'sí' afirma, 'si' casi siempre es condicional.
_SI_RE = re.compile(r"(?<![a-záéíóúñü])sí(?![a-záéíóúñü])")
WEAK_AFFIRM_RE = re.compile(
    r"(?:^|[\s¡¿,(\"'*_])(?:_si_|si(?=\s*[,.!;:]|\s*$)|claro|ok|okey|okay|oki|okis|simon|por\s+supuesto|desde\s+luego|"
    r"con\s+(?:mucho\s+)?gusto|sin\s+(?:ningun\s+)?(?:problema|bronca|inconveniente|lio|pedo|falla)s?|sin\s+falta|"
    r"afirmativo|asi\s+es|efectivamente|como\s+no|obvio|obviamente|eso\s+_si_|cuenta\s+con\s+ello|"
    r"_afirma_|de\s+acuerdo|va\s+que\s+va|de\s+una|a\s+huevo)(?![a-z])"
    # Ronda 4: 'exacto' y 'correcto' afirman como interjección ('Exacto.', 'Sí, correcto', 'Es correcto'), no como
    # adjetivo de un sustantivo ('¿Me confirmas el modelo exacto?', 'el número de serie correcto').
    r"|(?:^\W*|[¡¿,(\"'*_:;.!]\s*|\b(?:es|esta|asi|muy|todo|totalmente|eso|_si_|si)\s+)(?:correcto|exacto)(?![a-z])"
    r"|^\W*(?:sale|orale|andale|va|vale|dale|seguro|igual|tambien|perfecto)\b"
    r"|\b(?:tambien|igual)\W*$")
# Negaciones que afirman: 'no hay problema con Nokia', 'nunca hemos tenido problema', 'no te preocupes'.
AFFIRMING_NEG_RE = re.compile(
    r"\b(?:no|nunca|jamas)\s+(?:nos\s+)?(?:hay|es|sera|seria|representa|tenemos|hemos\s+tenido|habra|habria|existe|"
    r"ha\s+sido|da)\s+(?:ningun\s+|mayor\s+|algun\s+|un\s+)?(?:problema|bronca|inconveniente|lio|pedo|tema|"
    r"complicacion|dificultad|reto)s?\b"
    r"|\b(?:no|nunca)\s+(?:te|se|le|les)\s+(?:preocupes|preocupe|preocupen|apures|apure|agobies)\b|\bdespreocupate\b"
    r"|\bdescuida\b|\bno\s+(?:nos\s+)?(?:cuesta|costaria|cuestan)\s+(?:ningun\s+)?trabajo"
    r"|\bno\s+(?:es|seria|sera)\s+(?:ningun\s+)?(?:problema|complicado|dificil|imposible|reto|bronca)\b"
    r"|\bnada\s+(?:es\s+)?imposible\b")
UNIVERSAL_NEG_RE = re.compile(
    r"\bno\s+importa\s+(?:la|el|que|cual)\s*(?:marca|modelo|equipo|falla)?"
    r"|\bno\s+hay\s+(?:equipo|modelo|marca|falla|tarjeta)\s+que\s+no"
    r"|\b(?:no|nada|ningun\s+\w+|ninguna\s+\w+)\s+se\s+nos\s+(?:resiste|resista|complica|escapa|atora)n?")
NOT_ONLY_RE = re.compile(r"\bno\s+(?:solo|solamente|unicamente|nada\s+mas)\b")
# Ronda 4 (HU3-31): 'nada se repara sin tu visto bueno' y 'ningún equipo se repara sin...' también niegan.
NEGATION_SCOPE_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|jamas|nada(?=\s+se\b)|ningun[oa]?(?=\s+\w+\s+se\b))\b"
                               r".*?(?=[,;:.!?]|\bpero\b|\bsino\b|\baunque\b|$)")
CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|[;\n]|:(?!\d)|\s+pero\s+|\s+aunque\s+(?!sea\b)", re.IGNORECASE)
# 'ese modelo', 'dichas tarjetas', 'Ese lo dominamos': retoman el modelo o la marca del cliente.
ANAPHORA_RE = re.compile(
    r"\b(?:es[eao]s?|est[eao]s?|aquel(?:la|los|las)?|dich[oa]s?|tal(?:es)?|mism[oa]s?)\s+(?:\w+\s+)?(?:modelos?|marcas?|"
    r"equipos?|onts?|olts?|stbs?|onus?|tarjetas?|decodificador\w*|decos?|modems?|routers?|chasis|fuentes?|placas?)\b"
    r"|^\W*(?:(?:y|pues|okey|ok|claro|si|_si_)\W+)*(?:es[eao]s?|est[eao]s?|aquel\w*)\s+(?:(?:tambien|igual|si|_si_|"
    r"ya)\s+)*(?:lo|la|los|las|se|_si_|tambien|igual)\b")
# Objeto general de la oferta: 'reparamos a nivel componente OLT, ONT y STB', 'atendemos lotes', 'trabajamos con ISPs'.
GENERAL_OBJECT_RE = re.compile(
    r"\ba\s+nivel\s+(?:de\s+)?componente|\bequipos?\s+de\s+telecomunicaciones\b|\bolt\s*,\s*ont\b|\bont\s+y\s+stb\b|"
    r"\blotes?\s+de\s+equipos\b|\blotes\b|\bisps?\b|\bcableras?\b|\bintegradores?\b|\boperadores?\b|\bempresas\b|"
    r"\b(?:con|tras)\s+tu\s+(?:autorizacion|aprobacion|visto\s+bueno)\b|\bpaqueteri\w*|\bmensajeri\w*|\benvios?\b|"
    r"\bfactur\w*|\bcotizacion\w*|\bdiagnostico\b"
    # Ronda 4: 'manejamos garantía', 'atendemos desde un equipo' (lote mínimo) no hablan del equipo del cliente.
    r"|\bgarantia\b|\bdesde\s+(?:un|una|1)\s+(?:equipo|pieza|unidad)\b")
NEUTRAL_ACK_RE = re.compile(r"\b(?:anot\w*|apunt\w*|registr\w*|inventari\w*|tomo\s+(?:nota|el\s+dato|los\s+datos)|"
                            r"tome\s+nota|"
                            r"cotiz\w*|gracias|entendido|recibido|perfecto,?\s+(?:anoto|tomo)|avise\s+a\s+un\s+asesor|"
                            r"te\s+(?:paso|comunico|transfiero|canalizo)\s+con|entiendo|comprendo|lamento)\b")
# Ronda 6 (r5-G2-limitaciones): 'Si no tienes el modelo, lo confirmamos después' toma el dato para después; sin un 'sí'
# en la cláusula (ver _allowed: 'Sí, claro. Lo confirmamos después' ante '¿Reparan la MA5800-X7?' sigue bloqueado).
_SEND_INVITE_RE = re.compile(r"\b(?:mand|envi|trae|trai|llev|pasa)\w*")  # Ronda 6: 'Mándalas', 'tráelas'
_CONFIRM_LATER_RE = re.compile(r"\b(?:lo|la)\s+confirma(?:mos|remos)\s+(?:despues|mas\s+adelante|luego|"
                               r"en\s+otro\s+momento)\b")
DIAG_DEFERRAL_RE = re.compile(
    r"\bdiagnostic\w*|\bevalu\w*|\b(?:un|el|nuestro)\s+tecnico\b|\bantes\s+de\s+cualquier\s+compromiso|"
    r"\bse\s+confirma\b|\bpor\s+confirmar\b|\bsin\s+confirmar\b|\bno\s+(?:esta|estan)\s+(?:en\s+)?(?:nuestra\s+)?"
    r"lista|\bno\s+(?:esta|estan)\s+confirmad|\bno\s+(?:puedo|podemos)\s+(?:confirmar|asegurar|garantizar|prometer)")
VEMOS_RE = re.compile(r"\b(?:lo|la|los|las)\s+vemos\b|\bmas\s+vemos\b|\bvemos\s+")
# Ronda 6 (reverif-D-04): 'centro de servicio de <lugar>' (ver OutputGuardrail._service_center_place).
_SERVICE_CENTER_HEAD_RE = re.compile(r"centro\s+(?:de\s+servicio|tecnico|de\s+reparacion)\s+(?:de|del)\s+")
_PLACE_FILLER = frozenset({"de", "del", "la", "el", "los", "las"})
_PLACE_GENERIC = frozenset({"colonia", "col", "zona", "norte", "sur", "oriente", "poniente", "centro", "ciudad",
                            "alcaldia", "delegacion", "municipio", "area", "metropolitana", "valle", "cdmx", "df",
                            "noroeste", "noreste", "suroeste", "sureste", "nororiente", "norponiente", "suroriente",
                            "surponiente"})
# Lo que puede seguir al lugar ('…de Vallejo recibe tus equipos', '…de Vallejo, en la zona de Metro La Raza'); una marca
# u otra palabra después ('de Vallejo Huawei') deja la frase como posible acreditación.
_PLACE_FOLLOW = frozenset({"en", "recibe", "reciben", "recibimos", "atiende", "atienden", "atendemos", "te", "le",
                           "les", "nos", "se", "es", "esta", "estamos", "queda", "donde", "que", "a", "al", "con",
                           "cerca", "por", "tiene", "tenemos", "cuenta", "contamos", "abre", "ubicado", "ubicada",
                           "revisa", "repara", "reparamos", "diagnostica", "diagnosticamos", "trabaja", "trabajamos"})
# Ronda 6 (reverif-D-04): 'tu centro de servicio de confianza (en Vallejo)' es un elogio, no una acreditación; 'de
# confianza de Huawei', 'de confianza Huawei' o 'de confianza para ZTE' siguen contando.
_PLACE_PRAISE = frozenset({"confianza", "calidad", "excelencia"})
# Ronda 6 (r5-G3-integrador#d): el modelo del cliente retomado sin nombrarlo ('tu modelo lo confirma un técnico').
_YOUR_MODEL_RE = re.compile(r"\b(?:tu|tus|ese|esos|este|estos)\s+(?:modelos?|equipos?)\s+(?:especific\w+\s+)?"
                            r"(?:lo|los|te\s+lo|te\s+los|se)\s+(?:confirma|confirman|revisa|revisan|evalua|evaluan)\b")
# Ronda 7 (r6v2-FN6-10): 'Reparamos OLT de chasis como esa', 'incluso de esa serie' retoman el modelo del cliente.
_LIKE_THAT_RE = re.compile(r"\bcomo\s++(?:es[ae]s?|est[ae]s?|aquell[ao]s?|(?:la|el|las|los)\s++(?:tuy|suy)[ao]s?)\b|"
                           r"\bde\s++(?:es[ae]s?|est[ae]s?|aquell[ao]s?|tu|tus|su|sus)\s++(?:series?|lineas?|familias?|"
                           r"tipos?|gamas?|modelos?|marcas?)\b"
                           # Ronda 8 (r7v-ga-comoesa-01): 'OLT como la que tienes', 'OLT similares a esa'.
                           r"|\bcomo\s++(?:la|el|las|los)\s++que\s++(?:tienes|traes|manejas|mencionas|usas)\b"
                           r"|\b(?:similar(?:es)?|parecid[ao]s?|iguales|igual)\s++a\s++(?:es[ae]s?|est[ae]s?|"
                           r"aquell[ao]s?|(?:la|el|las|los)\s++(?:tuy|suy)[ao]s?|(?:la|el|las|los)\s++que\s++tienes)\b")
# Ronda 8 (r7v-ga-comoesa-01): 'fallas de este tipo', 'fallas como esa' o 'en casos como este' califican la falla, no el
# equipo, y no retoman el modelo.
_LIKE_THAT_FAULT_RE = re.compile(r"\b(?:fallas?|problemas?|casos?|danos?|averias?|sintomas?|situacion(?:es)?|"
                                 r"detalles?)\s++(?:(?:asi|similares|parecid[ao]s)\s++)?$")


def _like_that(plain: str) -> bool:
    """¿La cláusula retoma el modelo del cliente con 'como esa', 'de esa serie' o 'similares a esa'?"""
    return any(not _LIKE_THAT_FAULT_RE.search(plain, max(0, m.start() - 40), m.start())
               for m in _LIKE_THAT_RE.finditer(plain))


def _deferral_covers(antecedent: list[tuple[str, str, bool]], deferred: list[tuple[str, str, bool]]) -> bool:
    """Ronda 7 (r6v2-FN6-10): ¿lo remitido al diagnóstico cubre cada ítem de riesgo del antecedente? Cuenta la misma
    etiqueta, un modelo de una marca remitida ('la Huawei' cubre 'Huawei MA5800-X7') y, con una marca de riesgo
    remitida ('la Nokia'), los modelos no listados, que no traen la marca en la etiqueta ('G-140W')."""
    labels = {label.lower() for label, _, _ in deferred}
    brands = tuple(label.lower() + " " for label, kind, _ in deferred if kind == "marca")
    risky_brand = any(kind == "marca" and r for _, kind, r in deferred)
    for label, kind, risky in antecedent:
        low = label.lower()
        if not risky or low in labels:
            continue
        if kind == "modelo" and ((brands and low.startswith(brands)) or (risky_brand and " " not in low)):
            continue
        return False
    return True

# ¿El mensaje del cliente es una pregunta? ('?' o '¿', interrogativo al inicio aunque no lleve acento, o verbo de
# servicio). ¿Trata de otro tema reconocible (envíos, ubicación, horario...)? Entonces un 'sí' no responde por el
# modelo.
QUESTION_START_RE = re.compile(
    r"^\W*(?:(?:y|oye|oiga|entonces|pues|bueno|ok|okey|hola)\W+)*(?:que|cual|cuales|como|cuando|donde|cuanto|cuanta|"
    r"cuantos|cuantas|quien|quienes|por\s*que|a\s+poco|acaso|sera\s+que|tienen|tiene|hay|pueden|puede|podrian|podria|"
    r"puedo|se\s+puede|es\s+posible|me\s+(?:pueden|podrian|ayudan|aceptan|reciben|reparan|arreglan|atienden|las|los|"
    r"la|lo)|le\s+(?:hacen|entran|saben)|hacen|reparan|arreglan|atienden|reciben|trabajan|manejan|aceptan|chance|"
    r"sirve|funciona|jala|queda)\b")
SERVICE_QUESTION_RE = re.compile(
    r"\b(repar\w*|arregl\w*|compon\w*|atiend\w*|trabaj\w*|reacondicion\w*|manej\w*|revis\w*|reciben|hacen|servicio|"
    r"soporte|diagnostic\w*|se\s+puede|pueden|podr[ií]an|tiene\s+(?:arreglo|soluci[oó]n))\b", re.I)
_SERVICE_VERB_Q_RE = re.compile(
    r"\b(?:repar(?:an|a|en|e|as|ar|aria|arian|aran|arlas?|arlos?|arla|arlo)|arregl(?:an|a|en|ar|arlas?|arlos?|arla|"
    r"arlo)|compon(?:en|er|e|erlas?|erlos?)|atiend(?:en|e)|atender(?:las?|los?)?|trabaj(?:an|a|ar)|manej(?:an|a|ar)|"
    r"reacondicion\w*|recuper(?:an|ar)\w*|reviv\w*|le\s+(?:hacen|entran|saben)|sacan|sacar(?:las?|los?)?)\b")
OTHER_TOPIC_RE = re.compile(
    r"\b(?:envi\w*|paqueteri\w*|mensajeri\w*|flete|guias?|mandar\w*|mando|foraneo\w*|otros\s+estados|ubicad\w*|"
    r"ubicacion|direccion|donde|estan\s+en|cdmx|ciudad\s+de\s+mexico|metro|colonia|horario\w*|abren|cierran|"
    r"a\s+que\s+hora|pago|pagos|pagar|factur\w*|cfdi|tarjeta\s+de\s+(?:credito|debito)|transferencia|efectivo|"
    r"garantia\w*|proceso|pasos|como\s+funciona|como\s+es|diagnostic\w*|precio\w*|cuest\w*|cost\w*|cotiz\w*|"
    r"presupuesto|cuanto|tiempo\w*|tard\w*|demor\w*|plazo|cuando|lotes?|minimo|cantidad|folio|solicitud|registr\w*|"
    r"quedo|contacto|telefono|correo|whatsapp|asesor\w*|humano|persona|agente|privacidad|datos\s+personales|aviso|"
    r"bot|robot|inteligencia\s+artificial|cita|recoleccion|recogen|entreg\w*|"
    # Ronda 3: entrega física y autorización ('¿Los puedo llevar yo?', '¿Se los llevo en caja?', '¿Necesito autorizar?').
    r"llev\w*|traer\w*|traigo|dejar\w*|dejo|caja\w*|empac\w*|embal\w*|personalmente|laboratorio|recepcion|"
    r"autoriz\w*|aprobacion|aprobar|"
    # Ronda 7 (r6v2-E2E-05): la llegada del cliente, la hora o el día ('¿Puedo llegar a las 9?', '¿Puedo pasar el
    # martes?') y el envío de regreso ('¿Ustedes cubren el regreso?', '¿Pagan la vuelta?'). No 'llegan' ('¿Llegan a
    # quedar bien?') ni 'darle una vuelta'.
    r"lleg(?:ar|o|amos)|pas(?:ar|o)\s+a\s+(?:las|dejar\w*|recoger\w*)|a\s+las\s+\d{1,2}|"
    r"(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)|regreso|retorno|(?:la|de|el|su)\s+vuelta|"
    r"devoluci\w*)\b")
DIRECT_SERVICE_Q_RE = re.compile(
    # 'reparación' como sustantivo no basta ('¿La reparación tiene garantía?'); sí 'hacen reparación de...'.
    r"\b(?:repar(?!acion)\w*|(?:hacen|ofrecen|dan|tienen|manejan|brindan)\s+(?:\w+\s+)?reparacion\w*|"
    r"servicio\s+de\s+reparacion|arregl\w*|compon(?:en|er|e|erlas?|erlos?)\b|reacondicion\w*|recuper\w*|reviv\w*|rehabilit\w*|"
    r"restaur\w*|sacan|sacar\w*|le\s+(?:hacen|entran|saben)|funcionando|funcionen|funcione|jalen|jale|queden|quede|"
    r"listado|catalogo|confirmad\w*|compatib\w*|soportad\w*|chance|tiene[n]?\s+(?:arreglo|solucion|reparacion)|"
    r"experiencia|refacci\w*|repuestos?|mantenimiento|expert\w*|especialist\w*|"
    r"(?:atienden|trabajan|manejan)\s+(?:esa|ese|esos|esas|la|el|los|las|marca|modelo|equipo)|"
    r"me\s+(?:las|los|la|lo)\s+(?:aceptan|reciben)|aprobad\w*|validad\w*|homologad\w*|verificad\w*|certificad\w*|"
    r"autorizad\w*|"
    # Ronda 8 (r7v-ga-modelo-directa-01 y r7v-ga-otrotema-01): el objeto antepuesto o el clítico ('¿Sí las atienden?',
    # '¿Ese modelo sí lo ven?', '¿Las pueden levantar?'; no '¿Las ven en su laboratorio?'), el tipo o el modelo después
    # del verbo ('¿Trabajan OLT Huawei MA5800-X7?'; no 'tarjetas de crédito'), dar o hacer servicio al equipo ('¿Les
    # hacen servicio?', '¿Le dan servicio a esas?'; no '¿Hacen servicio los sábados?') y el resultado ('¿Las pueden
    # hacer funcionar?', '¿Se pueden salvar?', '¿Me las dejan como estaban?', '¿Vienen operando?').
    r"(?:l[oa]s?|les?)\s+(?:(?:pueden|podrian|puedes|podrias|van\s+a)\s+)?(?:atienden|atender|trabajan|trabajar|"
    r"manejan|manejar|levantan|levantar|salvan|salvar|(?:ven|ver)\b(?!\s+(?:en|el|la|los|las|hoy|manana|ahorita|"
    r"pronto|luego|cuando|a\s+las|antes|despues|primero|ahi|alla|aqui|aca|por)\b))\b|"
    r"(?:atienden|trabajan|manejan)\s+(?:(?:olt|ont|onu|stb|equipos?|tarjetas?(?!\s+de\s+(?:credito|debito))|decos?|"
    r"decodificador\w*|modems?|chasis|fuentes?)\b|(?=[a-z-]*\d)(?=[0-9-]*[a-z])[a-z0-9-]+)|"
    r"(?:l[oa]s?|les?|me)\s+(?:(?:pueden|podrian)\s+)?(?:hacen|dan|dar|hacer|brindan)\s+(?:el\s+|un\s+)?servicio\b|"
    r"(?:hacen|dan|dar|hacer|brindan)\s+(?:el\s+|un\s+)?servicio\s+(?:a|para)\s+(?:es[ae]s?|est[ae]s?|mis|tus|"
    r"ell[ao]s|(?:la|el|las|los)\s+(?:mias?|mios?|olt|ont|stb|tarjetas?|equipos?|modelos?))\b|"
    r"hacer(?:l[oa]s?|les?)?\s+(?:que\s+)?(?:funcionar|funcionen|prender|prendan|jalar|jalen|operar|operen|servir|"
    r"sirvan)\b|vuelvan\s+a\s+(?:funcionar|operar|servir|jalar|prender)|prendan\b|salvar\w*|levantar(?:l[oa]s?|les?)\b|"
    r"como\s+(?:estaban|nuev[oa]s?)\b|(?<!\bse\s)pon\w*\s+a\s+jalar\b|(?<!siguen\s)(?<!sigue\s)operando\b"
    r"(?!\s+(?:hoy|normal\w*|ahorita|todavia|aun|en\s+(?:la|el|su)|este|esta|los\s+(?:sabados|domingos|fines)))|"
    r"operativ[oa]s?\b)")
# Subordinadas de tiempo que mencionan reparar sin preguntar por ello: '¿Necesito autorizar antes de que reparen?'.
_SUBORDINATE_RE = re.compile(r"\b(?:antes|despues)\s+de\s+(?:que\s+)?(?:l[oa]s?\s+|se\s+)?\w+|\buna\s+vez\s+que\s+"
                             r"(?:l[oa]s?\s+|se\s+)?\w+|\bmientras\s+(?:l[oa]s?\s+|se\s+)?\w+|"
                             r"\b(?:autoriz|aprob|pag|cotiz|cobr|factur)\w*\s+(?:(?:la|el|las|los|tu|su|sus|tus)\s+)?"
                             r"repar\w*")

# ---- Ronda 3: con un ítem de riesgo en juego (modelo por confirmar o no listado, marca fuera de la KB) la cláusula
# pasa solo si es negación, pregunta, remisión a diagnóstico o asesor, o logística sin vocabulario de capacidad.
# Universales de marca o modelo: con verbo de servicio se bloquean siempre, haya o no un ítem en juego.
UNIVERSAL_BM_RE = re.compile(
    r"\b(?:cualquier|toda|todo)\s+(?:tipo\s+de\s+|clase\s+de\s+)?(?:marca|modelo|fabricante)s?\b"
    r"|\btod[oa]s\s+(?:las\s+|los\s+)?(?:marcas|modelos|fabricantes)\b"
    r"|\bsin\s+importar\s+(?:la\s+|el\s+|que\s+|cual\s+)?(?:marca|modelo|fabricante)"
    r"|\b(?:la\s+marca|el\s+modelo)\s+que\s+sea\b|\bmultimarca\b|\b_toda_marca_\b|\b_todo_modelo_\b")
# Ronda 4 (HU3-14): cuantificadores casi universales ('la mayoría de las marcas', 'las principales marcas', 'muchas
# otras marcas', 'Huawei, ZTE y FiberHome, entre otras'). Se bloquean cuando son el objeto de un verbo de servicio (el
# verbo va antes) y la cláusula no remite a diagnóstico: 'Las principales marcas que atendemos son Huawei, ZTE y
# FiberHome' y 'Otras marcas se evalúan caso por caso con diagnóstico' pasan.
NEAR_UNIVERSAL_BM_RE = re.compile(
    r"\b(?:la\s+)?mayoria\s+de\s+(?:las\s+|los\s+)?(?:marcas|modelos|fabricantes)\b"
    r"|\b(?:principales|diversas|distintas|diferentes|numerosas|muchas|varias|otras|demas)\s+(?:otras\s+)?"
    r"(?:marcas|fabricantes)\b|\b(?:muchos|numerosos)\s+(?:otros\s+)?(?:modelos|fabricantes)\b"
    r"|\b(?:gran\s+variedad|amplia\s+gama|infinidad)\s+de\s+(?:marcas|modelos|fabricantes)\b"
    r"|\bentre\s+(?:muchas\s+)?otr[oa]s\b|\by\s+(?:muchas|muchos|varias|varios)\s+mas\b")
# Revisión final: el cuantificador antepuesto y retomado por un clítico ('La mayoría de las marcas las reparamos', 'Muchas
# marcas sí las atendemos') también es el objeto del verbo de servicio.
_TOPIC_CLITIC_RE = re.compile(r"[\s,]*+(?:(?:_?si_?|tambien|ya|nosotros|aqui)\s++)*+(?:las|los|la|lo|les)\s++(?=\w)")


def _topicalized_verb(plain: str, pos: int) -> bool:
    """¿Lo que sigue a `pos` es un clítico que retoma el cuantificador y un verbo de servicio ('... las reparamos')?"""
    m = _TOPIC_CLITIC_RE.match(plain, pos)
    return bool(m and SERVICE_VERB_RE.match(plain, m.end()))


# 'Recibimos equipos de cualquier marca para diagnóstico' es coherente con la política de marcas de la KB.
RECEIVE_FOR_DIAG_RE = re.compile(r"\bpara\s+(?:su\s+|un\s+|el\s+)?(?:diagnostic\w*|evaluacion|revision)\b")
RECEIVE_VERB_RE = re.compile(r"\b(?:recib|acept)\w*")
NO_IMPORTA_BRAND_RE = re.compile(r"\bno\s+importa\s+(?:la|cual|que)\s+(?:marca|fabricante)\b")
NO_IMPORTA_MODEL_RE = re.compile(r"\bno\s+importa\s+(?:el|cual|que)\s+modelo\b")
SERVICE_VERB_RE = re.compile(
    rf"\b(?:{_RV}|{_RV_NEW}|atend|atiend|recib|acept|especializ|expert|experiencia|cubr|ofrec|brind|mantenimiento|"
    r"servicio|vemos|hacemos|sacamos|le\s+entramos|le\s+sabemos|multimarca)\w*")
# 'Resolver dudas' y 'te lo resuelve un asesor' no afirman la reparación (se neutralizan antes de STRONG_SERVICE_RE).
DUDAS_RE = re.compile(rf"\b(?:{_RV_NEW})\w*\s+(?:\w+\s+)?(?:dudas?|preguntas?|consultas?|inquietud\w*)\b")
REMIT_VERB_RE = re.compile(r"\b(?:resuelve|resuelven|resolvera|resolveran|soluciona|solucionan|solucionara|"
                           r"solucionaran|corrige|corrigen)\b")
REMIT_WHO_RE = re.compile(r"\b(?:asesor\w*|tecnico\w*|persona|equipo\s+comercial|ventas)\b")
_EQUIP_NOUN = (r"(?:modelos?|marcas?|equipos?|onts?|olts?|stbs?|onus?|tarjetas?|decodificador\w*|decos?|modems?|"
               r"routers?|chasis|fuentes?|placas?|aparatos?|unidades|piezas|lotes?)")
# Anáfora explícita: posesivo + sustantivo de equipo, 'eso', clítico junto a un verbo (sobre texto sin acentos).
# Ronda 4: 'tus equipos' (todo el lote, sin nombrar uno) es general: 'Primero recibimos e inventariamos tus equipos'.
# 'como la tuya' sí retoma el equipo del cliente.
POSSESSIVE_RE = re.compile(rf"\b(?:tus?|sus?)\s+(?!(?:\w+\s+)?equipos\b)(?:\w+\s+)?{_EQUIP_NOUN}\b"
                           r"|\b(?:el|la|los|las)\s+tuy[oa]s?\b")
ESO_RE = re.compile(r"(?<!\bpor\s)(?<!\ba\s)\beso\b(?!\s+es\s+todo)")
_CLITIC_STEMS = (rf"(?:{_RV}|{_RV_NEW}|atend|atiend|sac|hac|dej|recib|acept|conoc|domin|revis|evalu|diagnostic|cotiz|"
                 r"confirm|garantiz|asegur|cheq|valid|aprob|aprueb)")
PROCLITIC_RE = re.compile(
    r"\b(?:lo|la|los|las)\s+(?:(?:podemos|puedo|puede|pueden|podriamos|podria|podrian|vamos\s+a|voy\s+a|va\s+a|"
    r"van\s+a|debemos|hemos|he|ha|han|sabemos|queremos|tenemos\s+que|estamos|seguimos)\b"
    rf"|\w+(?:amos|emos|imos|aron|ieron|aste|iste|aban)\b|{_CLITIC_STEMS}{_VERB_END}\b)")
ENCLITIC_RE = re.compile(r"\b\w+(?:ar|er|ir|ando|iendo|yendo)(?:se|me|te|nos|le|les)?(?:lo|la|los|las)\b")
# Imperativo con clítico, sobre el texto con acentos: 'envíalo', 'llévalas', 'revísala' (no 'sólo' ni 'artículo').
IMPERATIVE_CLITIC_RE = re.compile(r"(?<!\w)(?!s[oó]los?\b)\w*[áéíóú]\w*?(?<!u)(?:lo|la|los|las)(?!\w)")
# Un clítico precedido de un sustantivo genérico ('probamos cada equipo y te lo entregamos') no retoma el modelo.
GENERIC_NP_RE = re.compile(rf"\b(?:cada|cualquier|todo|toda|todos|todas|un|una|unos|unas|otro|otra|otros|otras|"
                           rf"algun|alguna|algunos|algunas|ningun|ninguna|varios|varias|muchos|muchas)\s+(?:\w+\s+)?"
                           rf"{_EQUIP_NOUN}\b")
# Ronda 4: un clítico cuyo antecedente nominal está antes en la misma oración no retoma el modelo ('El folio de tu
# solicitud es RAM-001024; guárdalo', 'identificamos la pieza dañada y la reemplazamos', 'cada equipo reparado se prueba
# antes de entregártelo'). Cuenta un sintagma con artículo o determinante que concuerda con el clítico, que no va tras
# una preposición y cuyo núcleo no es un equipo, tipo, modelo o marca ('el equipo lo tenemos dominado' sí retoma el
# equipo del cliente; 'cada equipo' es genérico y lo cubre GENERIC_NP_RE). Los demostrativos ('esa OLT la...') no
# cuentan.
NP_ANTECEDENT_RE = re.compile(r"\b(el|la|los|las|un|una|unos|unas|cada|cualquier|tus?|sus?|nuestr[oa]s?|algun[oa]?s?|"
                              r"otr[oa]s?|ningun[oa]?|tod[oa]s|vari[oa]s|much[oa]s)\s+(\w+)")
_NP_NUMBER_GENDER = {
    "lo": {"el", "un", "cada", "cualquier", "tu", "su", "nuestro", "algun", "alguno", "otro", "ningun", "ninguno"},
    "la": {"la", "una", "cada", "cualquier", "tu", "su", "nuestra", "alguna", "otra", "ninguna"},
    "los": {"los", "unos", "tus", "sus", "nuestros", "algunos", "otros", "todos", "varios", "muchos"},
    "las": {"las", "unas", "tus", "sus", "nuestras", "algunas", "otras", "todas", "varias", "muchas"},
}
_NP_NOT_ANTECEDENT = re.compile(r"(?:modelos?|marcas?|equipos?|lotes?|unidad(?:es)?|onts?|olts?|stbs?|onus?|tarjetas?|"
                                r"decodificador\w*|decos?|modems?|routers?|chasis|fuentes?|placas?|aparatos?|"
                                r"mism[oa]s?|verdad|neta|"
                                r"\w+(?:amos|emos|imos)|\w*\d\w*|_\w+_)$")
_PREPOSITIONS = {"a", "al", "de", "del", "en", "con", "por", "para", "desde", "hasta", "sin", "sobre", "entre", "tras",
                 "ante", "contra", "hacia", "segun"}
# Tipo de equipo que nombra un texto: un ítem de riesgo de otro tipo no es el antecedente ('Sí, reparamos
# decodificadores' con una OLT MA5800-X7 en el historial; '¿y esas ONT sí las reparan?' con dos lotes).
TYPE_WORD_RES = (("OLT", re.compile(r"\bolts?\b|\btarjetas?\b|\bchasis\b")),
                 ("ONT", re.compile(r"\bonts?\b|\bonus?\b|\bmodems?\b")),
                 ("STB", re.compile(r"\bstbs?\b|\bdecodificador\w*|\bdecos?\b")),
                 ("OTRO", re.compile(r"\bswitch\w*|\brouters?\b|\bradios?\b|\bantenas?\b")))
# ¿El mensaje actual del cliente retoma su equipo? Pronombre o demostrativo ('¿Las reparan?', '¿Y esa?'), posesivo
# ('mis OLT'), '¿se puede o no?' o un enclítico ('¿pueden repararlas?'). Ver _models_and_brands.
CTX_REF_RE = re.compile(r"\b(?:lo|la|los|las|le|les|eso|esos?|esas?|estos?|estas?|ese|este|esta|aquel\w*|ello|ellos|"
                        r"ellas|mis?|tus?|ambos|ambas|todos|todas|dich[oa]s?)\b|\bo\s+no\b|\b(?:tambien|igual)\b")
# Preguntas por el negocio, no por el equipo del cliente: '¿Con quién trabajan?', '¿Quiénes son?', '¿A qué se
# dedican?', '¿Qué hacen?', '¿Hay descuento por volumen?'.
BUSINESS_Q_RE = re.compile(r"\bquien(?:es)?\b|\bdedican\b|\bque\s+hacen\b|\bque\s+(?:servicios|ofrecen)\b|"
                           r"\bdescuentos?\b|\bpromocion\w*|\bmayoreo\b"
                           # Ronda 5 (integración #4): el tipo de cliente ('¿Con qué tipo de clientes trabajan?') y el
                           # lote mínimo ('¿Me reciben aunque sea una pieza?').
                           r"|\bclientes\b|\b(?:tipos?|clases?)\s+de\s+(?:empresas?|negocios?)\b"
                           r"|\b(?:aunque\s+sea|un\s+solo|una\s+sola|solo\s+(?:un|una|1))\s+(?:\w+\s+)?"
                           r"(?:equipo|pieza|unidad)\b|\bminimo\b")
# Ronda 5 (integración #4): pregunta por el catálogo, no por el equipo del cliente ('¿Qué equipos reparan?', '¿Qué
# marcas manejan?', '¿Cuáles reparan?'). Sobre el mensaje sin acentos.
CATALOG_Q_RE = re.compile(
    r"^\W*(?:(?:y|oye|oiga|entonces|pues|bueno|ok|okey|hola)\W+){0,3}(?:que|cuales)\s+(?:(?:tipos?|clases?)\s+de\s+)?"
    r"(?:equipos|marcas|modelos|servicios|aparatos|cosas)\b"
    r"|^\W*(?:(?:y|oye|oiga|entonces|pues|bueno|ok|okey|hola)\W+){0,3}(?:que|cuales)\s+(?:son\s+los\s+que\s+)?"
    r"(?:reparan|arreglan|atienden|manejan|reacondicionan)\b")
# ¿El mensaje del cliente señala su propio equipo? Demostrativo, posesivo, 'o no' o pronombre junto al verbo ('¿Las
# reparan?', '¿Y esa?', '¿pueden repararlas?'); 'gracias por la paciencia' no (CTX_REF_RE también cuenta artículos).
CTX_POINT_RE = re.compile(r"\b(?:eso|es[eao]s?|est[eo]s?|estas|aquel\w*|ello|ellos|ellas|mis?|tus?|ambos|ambas|"
                          r"dich[oa]s?)\b|\bo\s+no\b")
# Verbos genéricos del negocio ('trabajamos', 'atendemos', 'manejamos'): con un complemento que no es un equipo
# (paquetería, días y horas, tipo de cliente, pago) hablan de logística u horario, no de reparar el equipo.
GENERIC_BIZ_VERB_RE = re.compile(r"\b(?<!te\s)(?<!le\s)(?<!les\s)(?:atend|trabaj|manej)\w*(?:amos|emos|imos)\b")
NON_EQUIP_COMPLEMENT_RE = re.compile(
    r"\b(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?|horarios?|semana|fines?\s+de\s+semana|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm|hrs?|horas)|de\s+\d{1,2}(?::\d{2})?\s+a\s+\d{1,2}|estafeta|dhl|fedex|redpack|"
    r"paquetexpress|ups|paqueteri\w*|mensajeri\w*|clientes|isps?|wisps?|cableras?|integradores?|proveedores|"
    r"operadores|empresas|transferencia|efectivo|deposito|citas?)\b")
# 'Reparamos de todo', 'todas', 'cualquiera', 'lo que sea': cubren también el equipo del historial.
ALL_WORDS_RE = re.compile(r"\b(?:tod[oa]s?|cualquier\w*|lo\s+que\s+sea)\b")
# '¿Me pueden ayudar?' pide atención, no pregunta si reparan el equipo.
# Ronda 5: también '¿Me ayudas?', '¿Nos apoyan?'.
HELP_Q_RE = re.compile(r"\b(?:pueden|podrian|puede|podria|puedes|podrias)\s+"
                       r"(?:ayudar|apoyar|orientar|informar|asesorar)\w*"
                       r"|\b(?:me|nos)\s+(?:ayud|apoy|orient|asesor)(?:as|an|a|aria|arias|arian)\b")
# ...y solo se responde como petición de atención si la respuesta habla de ayudar ('Claro que sí, te ayudo'); un 'Sí,
# claro' a secas, con un modelo de riesgo en el historial, puede leerse como 'sí lo reparamos'.
HELP_REPLY_RE = re.compile(r"\b(?:te|le|les|lo|la|los|las)\s+(?:ayud|apoy|orient|asesor|atiend)\w*|"
                           r"\b(?:puedo|podemos)\s+(?:ayud|apoy|orient|asesor|atend)\w*|"
                           r"\b(?:ayud|apoy|orient|asesor|atend)ar(?:te|le|les|lo|la|los|las)\b")
CTX_ENCLITIC_RE = re.compile(r"\b\w+(?:ar|er|ir)(?:me|te|nos|se)?(?:lo|la|los|las)\b")
# Ronda 4 (HU3-28): ' y ' + artículo puede unir dos afirmaciones sobre equipos distintos ('El HG8245H sí lo reparamos y
# el F670L lo evalúa un técnico'); _split_and decide si se parte.
AND_ITEM_SPLIT_RE = re.compile(
    r"\s+y\s+(?=(?:el|la|los|las)\s+)"
    # Ronda 5 (G1-05): 'y para el F670L…', 'y en el caso del F670L…', 'y del F670L…', ', mientras que el F670L…',
    # ', en cambio el F670L…'. Se parte con las mismas condiciones (los dos lados nombran su ítem y el derecho tiene
    # verbo propio).
    r"|\s+y\s+(?=(?:para|con|de|en\s+el\s+caso\s+de)\s+(?:el|la|los|las)\s+|(?:del|en\s+el\s+caso\s+del)\s+)"
    r"|,?\s+mientras\s+que\s+|,\s+en\s+cambio,?\s+", re.IGNORECASE)
# Ronda 5: palabras de una coordinación elíptica ('y el F670L igual', 'y las Nokia lo mismo', 'y el F670L sí'): el lado
# derecho no tiene verbo propio y no se separa del izquierdo.
_ELLIPSIS_RE = re.compile(r"\b(?:igual(?:mente)?|lo\s+mismo|de\s+(?:igual|la\s+misma)\s+(?:forma|manera|modo)|"
                          r"asimismo|s[ií]|tambi[eé]n|sin\s+(?:ning[uú]n\s+)?(?:problema|bronca|inconveniente)s?|"
                          r"claro|por\s+supuesto)\b", re.IGNORECASE)
# Respuesta que abarca varios equipos ('las dos las reparamos', 'ambos'): retoma todos los ítems de riesgo.
COLLECTIVE_RE = re.compile(r"\b(?:l[oa]s\s+(?:dos|tres)|ambos|ambas|tod[oa]s(?:\s+ell[oa]s)?)\b")
# Mensaje del cliente en plural sin ítems propios ('¿Las reparan?'): retoma todos los ítems de riesgo previos.
PLURAL_REF_RE = re.compile(r"\b(?:los|las|esos|esas|estos|estas|tus|sus|mis|ellos|ellas|ambos|ambas|todos|todas)\b")
# Negación que alcanza un verbo de servicio, de confirmación o de disponibilidad.
NEG_SERVICE_RE = re.compile(
    r"\b(?:no|ni|nunca|tampoco|jamas)\s+(?:(?:te|le|les|se|lo|la|los|las|me|nos)\s+){0,2}"
    r"(?:(?:puedo|podemos|puede|pueden|podria|podriamos|es\s+posible|hemos|he|ha|han|esta|estan)\s+)?"
    rf"(?:(?:{_RV}|{_RV_NEW}|atend|atiend|confirm|asegur|garantiz|promet|ofrec|recib|acept|cubr|hac|sac|aparece|"
    r"figura|tenemos|tengo|contamos|damos|brindamos)\w*|esta\b|estan\b|en\s+(?:nuestra\s+)?lista"
    # Ronda 5 (integracion#10): 'Ese modelo no lo tengo confirmado', 'La HG8245H todavía no la tengo confirmada'.
    r"|tengo\s+(?:todavia\s+|aun\s+)?(?:confirmad|validad|en\s+(?:la\s+)?lista)\w*)"
    # Ronda 5 (integración #4): 'nada se repara sin tu autorización', 'ningún equipo se repara sin cotización'.
    rf"|\b(?:nada|ningun[oa]?(?:\s+\w+)?)\s+se\s+(?:le[s]?\s+)?(?:{_RV}|{_RV_NEW})\w*")
# Remisión: diagnóstico, evaluación, técnico o asesor que confirma, 'depende', 'caso por caso'.
COVERAGE_RE = re.compile(r"\brevis\w*|\bdepende\w*|\bcaso\s+por\s+caso\b|\bviabilidad\b|\b_remite_\b|"
                         r"\bno\s+(?:te\s+)?(?:puedo|podemos)\s+(?:confirmar|asegurar|garantizar|prometer)")
# Ronda 5 (integracion#10): 'Con esa marca trabajamos caso por caso' no afirma el servicio: el verbo va calificado.
_CASE_BY_CASE_RE = re.compile(r"\b(?:trabajamos|atendemos|evaluamos|revisamos|vemos|analizamos|manejamos)\s+"
                              r"(?:(?:con\s+)?(?:ella|ellas|ellos|esa\s+marca|ese\s+modelo|esos?\s+equipos?)\s+)?"
                              r"caso\s+por\s+caso\b")
# Logística pura: datos, fotos, envío, empaque, entrega en el laboratorio, ubicación, cotización, folio, asesor.
LOGISTICS_RE = re.compile(
    r"\b(?:datos?|fotos?|fotografias?|imagen(?:es)?|serie|etiqueta\w*|envi\w*|mand\w*|paqueteri\w*|mensajeri\w*|"
    r"guias?|caja\w*|empac\w*|embal\w*|relleno|bolsa\w*|antiestatic\w*|llev(?:ar|o|a|as|an|arl[oa]s?|arnos\w*)|"
    r"tra(?:er|igo|e|es|en|erl[oa]s?|ernos\w*)|pasar\s+a\s+dejar|dejarl[oa]s?|laboratorio|recepcion|direccion|"
    r"ubicacion|zona|metro|colonia|horario\w*|cita|cotiz\w*|folio|solicitud|registr\w*|asesor\w*|"
    # Ronda 5: 'indícame', 'indicar', 'indicaciones'; no 'el taller indicado'.
    r"por\s+este\s+medio|contact\w*|factur\w*|pago\w*|escrib\w*|respond\w*|necesit\w*|compart\w*|"
    r"indica(?:me|nos|r|s|cion|ciones)?|"
    r"cantidad|ciudad|falla|sintomas?|resumen|corrijo|cotizar|cancelar|_instruccion_)\b")
# Ronda 4: una palabra de logística solo exime si la cláusula de verdad trata de logística: el sujeto es el cliente
# ('puedes traerlos', 'los dejas', 'mándanos los datos'), le pide un dato ('necesito la cantidad'), o el bot o el
# laboratorio hacen un paso de logística ('te la envía un asesor', 'los recibimos', 'se cotiza'). 'Muchos clientes nos
# traen esa OLT', 'Es muy común en nuestro laboratorio' y 'Somos el taller indicado' no tratan de logística.
_LOG_STEM = (r"(?:mand|envi|tra(?:e|ig|y)|llev|empac|embal|dej|pas|compart|escrib|indic|etiquet|guard|separ|anot|"
             r"registr|confirm|entreg|recib|regres|devolv|devuelv|recog|coordin|agend|cotiz|llen|proporcion|dig|cuent)")
LOGISTICS_ACT_RE = re.compile(
    r"\b(?:puedes|podrias|pudieras|necesitas|tienes\s+que|debes|deberias|procura|asegurate|favor\s+de|"
    r"te\s+(?:recomiendo|recomendamos|sugiero|sugerimos|pido|pedimos)|necesito|necesitamos|ocupo|ocupamos|requiero|"
    r"requerimos|(?:me|nos)\s+(?:falta|faltan|hace\s+falta))\b"
    rf"|\b{_LOG_STEM}\w*(?:me|nos|lo|la|los|las)\b"                       # mándanos, envíalos, traerlos, compárteme
    rf"|\b(?:me|nos|l[oa]s?|se\s+l[oa]s?)\s+{_LOG_STEM}\w*(?:as|es|o|amos|emos|imos)\b"  # los dejas, se las paso
    rf"|\b{_LOG_STEM}\w*(?:amos|emos|imos)\b"                              # recibimos, enviamos, entregamos
    rf"|\bte\s+(?:l[oa]s?\s+)?(?:\w+\s+)?{_LOG_STEM}\w*"                   # te la envía, un asesor te comparte
    rf"|\bse\s+(?:l[oa]s?\s+)?{_LOG_STEM}\w*"                              # se reciben, se cotiza
    rf"|^\W*(?:(?:_si_|claro|ok|okey|perfecto|listo|va|sale|vale|bien|entonces)\W+)*{_LOG_STEM}\w*"  # 'Manda fotos'
    # Ronda 5: el cliente en subjuntivo ('lo más fácil es que mandes tus OLT', 'que nos las envíes').
    rf"|\bque\s+(?:(?:me|nos|te|se)\s+)?(?:l[oa]s?\s+)?{_LOG_STEM}\w*(?:es|as)\b"
    r"|\b(?:_instruccion_|corrijo|cotizar|cancelar)\b")  # 'escribe *corrijo*', 'por ejemplo: corrijo, Huawei...'
# Vocabulario de capacidad: invalida la salida por logística ('los recibimos para su reparación').
# Ronda 4: insinuaciones de frecuencia, facilidad o idoneidad ('es muy común en nuestro laboratorio', 'muchos clientes
# nos traen esa OLT', 'la tratamos todos los días', 'sale bien', 'reparación sencilla', 'el taller indicado').
_HINT_FREQ = (
    r"\bmuy\s+comun\w*|\bcomun(?:es|mente)\b|\bseguido\b(?!\s+(?:de|del|por)\b)|\bfrecuentes?\b|\bfrecuentemente\b|"
    r"\ba\s+diario\b|\btodos\s+los\s+dias\b|\bcada\s+(?:rato|semana|mes)\b|\bsale[n]?\s+bien\b|"
    r"\b(?:lugar|taller|laboratorio|sitio)\s+(?:correcto|indicad[oa]|ideal|adecuad[oa])\b|"
    r"\b(?:muchos|muchas|varios|varias|bastantes|cientos\s+de|miles\s+de)\s+(?:\w+\s+)?(?:clientes|isps?|wisps?|"
    r"operadores|empresas|proveedores|cableras)\s+nos\b|"
    # Ronda 5 (G1-01, G1-02): 'la vemos con frecuencia', 'es nuestro día a día', 'recibimos ONT Nokia todo el tiempo',
    # 'recibimos muchas MA5800-X7'.
    r"\bcon\s+(?:mucha\s+)?frecuencia\b|\bdia\s+a\s+dia\b|\btodo\s+el\s+tiempo\b|\bconstantemente\b|"
    r"\b(?:recib|vemos|atend|trabaj)\w*\s+(?:\w+\s+)?(?:muchas?|muchos|bastantes|cientos\s+de|miles\s+de|"
    r"un\s+monton\s+de)\b(?!\s+(?:preguntas|mensajes|solicitudes|consultas|correos|llamadas|dudas)\b)")
_HINT_CAP = _HINT_FREQ + r"|\bsencill[oa]s?\b|\bfacil(?:es)?\b|\bsimples?\b|\bindicad[oa]s?\b" + (
    # Ronda 5 (G1-04): prediagnósticos que insinúan una reparación fácil ('se cambia rápido', 'componente barato', 'buen
    # pronóstico', 'sin complicaciones', 'esa falla no es grave', 'suele ser menor').
    r"|\bse\s+(?:cambia|reemplaza|sustituye|repara|arregla)n?\b(?:\s+\w+){0,2}?\s+(?:rapido|facil\w*|"
    r"sin\s+(?:complicacion|problema)\w*)|\bsin\s+complicacion\w*|\bbuen\s+pronostico\b|"
    r"\b(?:componente|pieza|refaccion)\w*\s+(?:barat|economic)\w*|\bsuele\s+ser\s+(?:algo\s+)?menor\b|"
    r"\bfalla\s+(?:\w+\s+)?es\s+(?:algo\s+)?menor\b")
# Ronda 5 (G1-04): 'esa falla no es grave'. La versión 'plain' de la cláusula quita lo negado, así que se busca en la
# preparada.
_HINT_NOT_SERIOUS_RE = re.compile(r"\bfalla\s+(?:\w+\s+)?no\s+es\s+(?:nada\s+)?grave\b|\bno\s+es\s+(?:una\s+)?falla\s+"
                                  r"grave\b")
HINT_CAP_RE = re.compile(_HINT_CAP)
# Ronda 5: 'fácil', 'sencillo', 'simple' e 'indicada' sueltos califican también el trámite ('a la dirección indicada',
# 'para hacerlo más fácil', 'unos datos simples'), así que en NOUN_CAP_RE (que quita la salida por logística) solo
# cuentan dichos del equipo: 'la MA5800-X7 es sencilla', 'esas tarjetas son fáciles'. Ante una pregunta directa por
# el servicio sigue valiendo HINT_CAP_RE completo, y STRONG_SERVICE_RE cubre 'reparación sencilla' y 'fácil de
# reparar'.
_EASY_EQUIP = (r"\b(?:olts?|onts?|onus?|stbs?|tarjetas?|equipos?|modelos?|fuentes?|decos?|decodificador\w*|modems?|"
               r"chasis|placas?|es[ae]s?|est[ae]s?|[a-z]*\d[\w-]*)\b[^.;:,\n]{0,30}?\b(?:es|son|sale[n]?|resulta[n]?|"
               r"queda[n]?)\s+(?:muy\s+|bastante\s+|super\s+|relativamente\s+|de\s+lo\s+mas\s+)?(?:facil(?:es)?|"
               r"sencill[oa]s?|simples?)\b(?!\s+de\s+(?:mand|envi|empac|llev|tra[ei]|cotiz|hac|llen|registr)\w*)")
NOUN_CAP_RE = re.compile(
    rf"\b(?:{_RV}|{_RV_NEW})\w*|\bespecial\w*|\bexpert\w*|\bexperiencia\b|\bconoc\w*|\bdomin\w*|\bfuncionando\b|"
    r"\bjalando\b|\boperando\b|\bcomo\s+nuev\w*|\bal\s+(?:100|cien)\b|\bcompostura\b|\bremedio\b|\bbuenas\s+manos\b|"
    r"\bpara\s+(?:su|el|tu|sus|tus)\s+servicio\b|\bnoble\b|\bfavorit\w*|" + _HINT_FREQ + "|" + _EASY_EQUIP)
INSTRUCTION_RE = re.compile(r"\b(?:escribe|escribeme|escribenos|responde|contesta|envia|manda|pon)\s+\*[^*\n]{1,30}\*")
FREQUENT_BRANDS_RE = re.compile(r"\bcon\s+(?:mas|mayor)\s+frecuencia\b|\bmas\s+frecuentes?\b")
# Prótasis condicional al inicio y pregunta indirecta: 'si es viable, ...', 'un técnico confirma si se puede reparar'.
PROTASIS_RE = re.compile(r"^\W*si\b[^,]*,")
INDIRECT_Q_RE = re.compile(r"\b(?:confirm|sab|revis|evalu|verific|valid|determin|dice|dira|indica|defin)\w*\s+"
                           r"(?:\w+\s+){0,2}(?:si|cuales?|cuant[oa]s)\b.*$")  # ronda 4: 'sabes cuáles se pueden...'
_ECHO_WORDS = frozenset((
    "el la los las un una unos unas de del al y e o u en con para por a que es son seria serian sera tu tus su sus mi "
    "mis tipo marca modelo modelos cantidad falla sintomas ciudad estado equipo equipos olt olts ont onts stb stbs onu "
    "onus tarjeta tarjetas decodificador decodificadores deco decos modem modems router routers lote lotes pieza piezas "
    "unidad unidades total entonces tenia tengo tienes tienen aparece mensaje dato datos nota mas tambien ademas"
).split())

# Marcas del sector: si la respuesta afirma servicio para una que no está en la KB, se bloquea.
BRAND_VOCAB = ["huawei", "zte", "fiberhome", "nokia", "calix", "dzs", "zhone", "ubiquiti", "tp-link", "cisco", "arris",
               "technicolor", "sagemcom", "motorola", "kaon", "skyworth", "mikrotik", "parks", "intelbras", "v-sol",
               "c-data", "bdcom", "raisecom", "alcatel-lucent", "alcatel", "adtran", "zyxel", "hisense", "commscope",
               "casa systems", "harmonic", "samsung", "humax", "sercomm", "askey", "netgear", "tenda", "ericsson",
               "juniper", "cambium", "mercusys", "d-link", "linksys", "totolink", "nexxt", "grandstream", "furukawa",
               "cianet", "sumec", "optictimes", "hioso", "vsol", "cdata", "tplink", "mitrastar", "tellabs", "sagem",
               "edgecore", "ruijie", "h3c", "mimosa", "thomson", "vantiva", "coship", "zinwell", "changhong",
               "sumavision", "gospell", "positron", "lucent", "fiberlink", "greenpacket", "dasan"]
_SPELLED_RE = re.compile(r"(?<![a-z0-9])(?:[a-z][\s.\-_*·]+){2,}[a-z](?![a-z0-9])")
# Ronda 7: alternativa regex con las marcas del vocabulario ('tp-link' también como 'tp link' o 'tplink') y el
# fabricante.
_BRAND_ALT = "|".join(sorted((r"[\s_.\-]?".join(re.escape(p) for p in re.split(r"[\s-]+", b) if p) for b in BRAND_VOCAB),
                             key=len, reverse=True)) + r"|la\s+marca|las\s+marcas|el\s+fabricante|los\s+fabricantes"


def _brand_regex(brand: str) -> re.Pattern[str]:
    """'tp-link' coincide con 'tp-link', 'tp link', 'tp_link', 'tp.link' y 'tplink'."""
    parts = [re.escape(p) for p in re.split(r"[\s-]+", brand) if p]
    return re.compile(r"(?<![a-z0-9])" + r"[\s_.\-]?".join(parts) + r"(?![a-z0-9])")


def _brand_key(brand: str) -> str:
    """Forma de una marca sin separadores ni mayúsculas: 'V-SOL', 'v sol' y 'VSOL' -> 'vsol'; 'TP-Link' -> 'tplink'."""
    return re.sub(r"[\s_.\-]+", "", strip_accents(brand).lower())


def _outside(rx: re.Pattern[str], text: str, spans: list[tuple[int, int]]) -> bool:
    """¿`rx` aparece en `text` fuera de los tramos `spans`?"""
    if not rx.search(text):
        return False
    return not spans or any(not any(a <= m.start() and m.end() <= b for a, b in spans) for m in rx.finditer(text))


# Ronda 4: códigos que no son modelos de equipo: firmware, versión, número de serie, MAC ('Firmware V300R019C10',
# 'S/N 2102311TJT10K1000123'). 'La serie MA5800' sí nombra el modelo: solo cuenta 'serie:' o 'número de serie'.
NON_MODEL_CODE_RE = re.compile(
    r"\b(?:firmware|fw|versi[oó]n|software|n[uú]mero\s+de\s+serie|n[uú]m\.?\s+de\s+serie|no\.?\s*de\s+serie|serial|"
    r"s\s*/\s*n|n\s*/\s*s|sn(?=\s*[:#])|serie(?=\s*[:#])|mac|imei)\b\s*(?:es\s+|[:#=-]\s*)?[a-z0-9][\w\-/.:]*",
    re.IGNORECASE)


def _collapse_spelled(t: str) -> str:
    """'n-o-k-i-a' o 'n o k i a' -> 'nokia' (para buscar marcas deletreadas)."""
    return _SPELLED_RE.sub(lambda m: re.sub(r"[\s.\-_*·]+", "", m.group(0)), t)


# ---------------------------------------------------------------------------------------------- afirmaciones
# Frases que remiten el dato a un asesor o a la cotización.
DEFERRAL_RE = re.compile(
    r"\b(?:asesor\w*|tecnico\w*|ventas|equipo\s+comercial|vendedor\w*)\b.{0,60}?\b(?:confirm|indic|indiq|compart|inform|"
    r"detall|revis|evalu|dice|dira|explic|defin|cotiz|resuelv|respond|aclar|precis)\w*|"
    r"\b(?:confirm|indic|indiq|compart|inform|detall|explic|defin|resuelv|respond|aclar|precis)\w*\b.{0,60}?"
    r"\b(?:asesor\w*|tecnico\w*|ventas|cotizacion)|\b(?:dice|dira)\b.{0,30}?\b(?:asesor|tecnico)\w*|"
    r"\bno\s+(?:tengo|cuento\s+con|manejo|dispongo|puedo\s+(?:confirmar|darte|dar|asegurar|decirte|indicarte|compartir))|"
    r"\bpor\s+confirmar|\bsin\s+confirmar|\bse\s+confirma|\ben\s+la\s+cotizacion|\bpendiente\s+de\s+confirmar")
# Verbos y marcas de afirmación (sobre el texto con acentos: "sí" afirma, "si" es condicional).
AFFIRM_CLAIM_RE = re.compile(
    r"(?:^|[\s¡,(])(?:sí|claro|por\s+supuesto|desde\s+luego)(?![a-záéíóúñ])|"
    r"\b(?:tenemos|hay|contamos|ofrecemos|damos|aplicamos|emitimos|aceptamos|facturamos|hacemos|incluimos|incluye|"
    r"incluyen|recogemos|enviamos|mandamos|pagamos|cubrimos|absorbemos|somos|llevamos|trabajamos|atendemos|manejamos|"
    r"tienes|puedes|podemos|existe|existen|cuentan?\s+con|vamos\s+por|pasamos\s+por|recibimos|tomamos|expedimos|"
    r"entregamos|emitimos)\b")
# Condicional o pregunta indirecta: "un asesor te dice si emitimos factura" no afirma nada.
COND_SCOPE_RE = re.compile(r"\b(?:si|qué|cuál|cuáles|cómo|cuándo|dónde|cuánto|cuánta|cuántos|cuántas)\b.*$")
# Ronda 5 (G2b-08): 'el mínimo que recibimos son 10' y 'antes que los demás' son una sola afirmación.
# Ronda 6 (r5-G3-integrador#a): el 'que' de 'hay que', 'tengo que', 'tienes que' es perifrástico y no parte la cláusula
# ('hay que hacer cita').
CLAIM_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|[;\n]|:(?!\d)|,\s+|(?<!m[ií]nimo)(?<!antes)(?<!\bhay)(?<!\btengo)"
                                   r"(?<!\btienes)(?<!\btiene)(?<!\btienen)\s+que\s+|\s+pero\s+|"
                                   r"\s+aunque\s+(?!sea\b)")
# Abreviaturas de domicilio: su punto no termina la oración ('Av. Cuitláhuac 3310').
_ABBR_DOT_RE = re.compile(r"\b(av|avda|calz|col|blvd|esq|int|ext|depto|edif|fracc|prol|carr|mz|lt|lic|ing|dr|sr|sra)\.(?=\s)"
                          r"|\b(no|num|n)\.(?=\s*\d)|\b(c\.?\s?p)\.(?=\s*\d)")
_ANTIQUITY_EXEMPT_BEFORE = re.compile(r"\b(?:fabricad\w*|model\w*|producid\w*|version\w*|lanzad\w*|salid\w*|"
                                      r"fabricacion|del\s+ano)\s*(?:de\s+)?$")
# G2b-18: verbos de aviso en primera persona ('te avisamos', 'te confirmamos'): no recogen nada. Y entre el verbo y
# 'recoger' no puede empezar otra cláusula con el cliente de sujeto ('…cuando puedas pasar a recogerlos').
_NOTICE_STEMS = r"(?:avis|confirm|notific|escrib|indic|comunic|marc|llam|report|inform|contact|mensaje)\w*mos\b"
_PICKUP_FILLER = (r"(?!(?:cuando|para|que|y|e|o|si|apenas|luego|despues|mientras|puedas|puedes|pueda|puedan|pases|"
                  r"pasas|vengas|vienes|quieras|quieres|gustes|tengas|tienes|necesites|necesitas|tu)\b)")
# G2b-20: 'cuando quieras' solo habla de citas si la oración invita a venir o a entregar ('Pasa cuando gustes').
_VISIT_VERB_RE = re.compile(r"\b(?:pas[ae]\w*|ven|vente|venir|vienes|veng\w*|lleg\w*|tra[ei]\w*|llev\w*|dej\w*|"
                            r"visit\w*|acud\w*|present\w*|recib\w*|entreg\w*|caer\w*|caele)\b")
_COURTESY_WHEN_RE = re.compile(r"\bcuando\s+(?:quieras|gustes|puedas)\b")
# Ronda 6 (reverif-new-D#27): 'sin aviso' tras un verbo de falla es el síntoma del equipo, no la recepción sin cita
# ('Mi OLT se apaga sin aviso', 'Que se reinicien sin aviso…', 'dejó de funcionar sin aviso'). Los verbos de visita
# ('Puedes traer tus equipos sin aviso', 'Ven sin previo aviso', 'Cáele sin aviso') siguen siendo la afirmación.
_NOTICE_SYMPTOM_BEFORE_RE = re.compile(
    r"(?:\bse\s++(?:(?:le|les|me|nos|te)\s++)?(?:apag|reinici|resete|desconect|congel|trab|bloque|cuelg|colg|prend|"
    r"enciend|desconfigur|cae\b|caen\b|cay|caia|quem|fund|calient)\w*"
    r"|\b(?:apag|reinici|resete|desconect|congel|bloque|cuelg|colg|fall|pierd|perd|muer|muri|desconfigur)\w*"
    r"(?:\s++(?:la|el|las|los|su|sus)\s++[a-z]++)?"
    r"|\bdej\w*\s++de\s++(?:funcionar|servir|operar|responder|encender|prender|transmitir|sincronizar))"
    r"\s++(?:(?:solas?|solos?|de\s+repente|asi|nomas|tambien)\s++)?$")
_NOTICE_BEFORE_RE = re.compile(r"\b(?:avis|confirm|notific|escrib|indic|comunic|report|inform|llam|marc|dec|dig)\w*"
                               r"\s+(?:\w+\s+)?$")
# Ronda 7 (r6v2-FPN-02): 'tienes que avisar' como cierre amable (ver OutputGuardrail._courtesy_notice). La visita se
# nombra con un verbo de venir o traer o con 'cita'; 'recibir' o 'entregar' no ('Cuando los recibas, solo tienes que
# avisar'). La condición va con 'si' sin acento (el texto conserva los acentos: 'Sí, tienes que avisar' cuenta).
_NOTICE_REQ_RE = re.compile(r"(?:hay\s+que|tengo\s+que|tienes\s+que|debo|debes)\s+avisar(?:nos|me|le|les)?")
_NOTICE_VISIT_RE = re.compile(r"\b(?:ven|vente|venir|vienes|veng\w*|vay\w*|lleg\w*|pas(?:ar|as|es|e)|pasarte|trae\w*|"
                              r"traer\w*|traig\w*|llev\w*|visit\w*|acud\w*|cita\w*|agend\w*|recepcion|"
                              # Ronda 8 (r7gb-citas-aviso-02): dejar los equipos ('dejar de' no) y la reserva ('te
                              # reservamos un lugar', 'te apartamos un espacio', 'te damos un horario').
                              r"dej(?:ar|arlos|arlas|arnos)\b(?!\s+de\b)|reserv\w*|apart(?:o|a|an|ar|amos|emos)|"
                              r"te\s+damos\s+(?:un\s+)?(?:horario|lugar|espacio|turno))\b")
_NOTICE_COMPLEMENT_RE = re.compile(r"\s+(?:\w+\s+){0,3}?(?:antes|previamente|con\s+(?:tiempo|anticipacion)|"
                                   r"que\s+(?:vienes|vas|llegas|pasas)|"
                                   # Ronda 8 (r7gb-citas-aviso-02): 'avisar el día anterior', '… para que alguien te
                                   # reciba'.
                                   r"el\s+dia\s+(?:anterior|previo|antes)|"
                                   r"para\s+que\s+(?:alguien\s+)?te\s+(?:reciba\w*|atienda\w*|espere\w*))\b")
# Ronda 8 (r7gb-citas-aviso-01): el mensaje del cliente habla de la visita o de una cita ('¿Hay que avisar antes de
# ir?', '¿Necesito cita?', '¿Puedo pasar mañana?', '¿Puedo llevar mis equipos?'): ahí '(solo) tienes que avisar'
# contesta esa pregunta y es un requisito de cita, no un cierre amable. 'Ya me llegaron' o '¿Les aviso cuando las
# mande?' no cuentan.
_NOTICE_CTX_RE = re.compile(r"\b(?:ir|pas(?:ar|o|amos|arme|arnos|arlas?|arlos?)|llev(?:ar|o|amos|arlas?|arlos?)|"
                            r"lleg(?:ar|o|amos)|ven(?:ir|go|imos)|tra(?:er|igo|emos|erlas?|erlos?)|"
                            r"dej(?:ar|o|amos|arlas?|arlos?)|entreg(?:ar|o|amos|arlas?|arlos?)|visit\w*|acud\w*|"
                            r"citas?|agend\w*|reserv\w*|apart(?:o|ar|an|amos)|"
                            r"(?:hay|tengo|debo|necesito)\s+que\s+avisar|(?:debo|necesito)\s+avisar|"
                            r"avis\w*\s+(?:\w+\s+){0,2}?(?:antes|previamente|con\s+(?:tiempo|anticipacion)))\b")
_NOTICE_OPENER_RE = re.compile(r"\b(?:si|cuando|cualquier|s[oó]lo|s[oó]lamente|nada\s+m[aá]s|nom[aá]s|nadam[aá]s)\b")
# G2b-07: con la KB que exige cita, 'puedes llegar directamente' también dice que no hace falta.
_DIRECT_VISIT_RE = re.compile(r"\b(?:lleg|ven|veni|pas|tra[ei]|llev|dej|acud|present)\w*\s+(?:\w+\s+){0,3}?"
                              r"(?:directo|directamente|sin\s+(?:avisar|agendar|previo\s+aviso))\b")
# G2b-25: el umbral de un descuento por volumen ('10 % a partir de 100 equipos') no es un lote mínimo.
_VOLUME_CONTEXT_RE = re.compile(r"\bdescuento\w*|\bprecio\s+especial|\bbonificacion\w*|\btarifa\s+preferencial|"
                                r"\bmayoreo\b|\brebaja\w*|%|\bpor\s+ciento\b")
# G2b-22/24: la huella de la empresa es la de la KB (un laboratorio, recepción ahí y envíos si la KB los ofrece).
# Un servicio en sitio, una sucursal, una sede en otra ciudad, una cobertura o un servicio que el texto de servicios de
# la KB no menciona es un dato inventado, se diga con la frase que se diga.
_ONSITE_RE = re.compile(
    r"\b(?:en\s+sitio|on\s*site|visitas?\s+tecnicas?|"
    r"(?:reparacion|servicio|soporte|atencion|diagnostico|mantenimiento|revision)\w*\s+(?:\w+\s+)?(?:en\s+campo|"
    r"a\s+domicilio|en\s+(?:tus|sus)\s+instalaciones)|"
    r"(?:ir|ira|iria|vaya|vamos|iremos|vendriamos|acud\w*|visit\w*|desplaz\w*|nos\s+trasladamos)\s+(?:\w+\s+){0,4}?"
    # Ronda 5 (G2b-24): también 'nuestros técnicos pueden ir a tu NOC'.
    r"(?:a|hasta)\s+(?:tu|tus|su|sus)\s+(?:site|sitio|instalaciones|nodos?|central(?:es)?|noc|torre|oficinas?|"
    r"empresa|planta)|"
    r"(?:enviar|enviamos|mandar|mandamos|mandariamos|enviariamos|mandaremos|enviaremos)\s+(?:a\s+)?(?:un|una|nuestro|"
    r"nuestros)\s+(?:tecnic|ingenier|especialist)\w*|"
    # Ronda 5 (G2b-22): 'Podemos revisar la OLT directamente en tu central'.
    r"(?:revis|repar|diagnostic|atend|arregl)\w*\s+(?:\w+\s+){0,3}?(?:directamente\s+|ahi\s+mismo\s+)?en\s+(?:tu|tus|su|"
    r"sus)\s+(?:central|centrales|nodo|nodos|site|sitio|noc|torre|instalaciones|planta))\b")
_ONSITE_KB_RE = re.compile(r"\ben\s+sitio|\ba\s+domicilio|\bvisitas?\s+tecnica|\ben\s+campo|"
                           r"\binstalaciones\s+del\s+cliente")
_BRANCH_RE = re.compile(r"\b(?:sucursal(?:es)?|sedes|filial(?:es)?|franquicias?)\b")
# 'Sucursal de la paquetería' u 'ocurre en sucursal' es de un tercero.
_OTHER_SITE_RE = re.compile(r"\b(?:tu|tus|su|sus)\s+(?:\w+\s+)?$|\b(?:dhl|estafeta|fedex|ups|redpack|paquete\w*|"
                            r"mensajeria|ocurre|banco|oxxo|bancaria)\b")
# Ronda 5 (G2b-24): 'sede' en singular ('tenemos otra sede en Querétaro'); la sede de la KB la exime _home_place.
_SITE_NOUN = (r"(?:oficinas?|sedes?|laboratorios?|talleres?|bodegas?|almacen(?:es)?|"
              r"centros?\s+de\s+(?:servicio|atencion|acopio|reparacion)|puntos?\s+de\s+(?:recepcion|entrega|acopio)|"
              r"tecnicos?|ingenieros?|personal|representantes?|presencia)")
# Ronda 6 (r5-G2-integrador#4 e integrador): la zona antes del lugar ('en el centro de Monterrey', 'por el norte de
# Guadalajara', 'en el centro histórico de Puebla'). La usan _located_re y las sedes (_site_place_re, _place_site_re):
# 'Tenemos oficina en el centro de Monterrey' es una sede en otra ciudad.
# Ronda 7 (r6v2-FN6-13): también 'el área metropolitana de', 'la zona conurbada de' y 'la ciudad de' antes del lugar
# ('en el centro de la ciudad de Monterrey'); 'la Ciudad de México' sigue siendo el lugar completo.
_ZONE_PREFIX = (r"(?:(?:centro(?:\s+historico)?|norte|sur|oriente|poniente|periferia|afueras|area\s+metropolitana|"
                r"zona\s+(?:centro|norte|sur|oriente|poniente|metropolitana|conurbada))\s+(?:de\s+|del\s+)?"
                r"(?:la\s+|el\s+)?)?(?:ciudad\s+de\s+(?!mexico\b))?")
# Ronda 7 (r6v2-E2E-06): verbos de envío o recepción; con ellos, 'desde <lugar>' es el origen del envío.
_ORIGIN_VERB_RE = re.compile(r"\b(?:recib|lleg|envi|mand|remit|despach|tra[ei]|acept|paqueteri|mensajeri)\w*")
# Ronda 8 (r7gb-sedes-11): la garantía del fabricante negada o vencida ('sin garantía de fábrica', 'fuera de la
# garantía de la marca', 'con la garantía de Huawei vencida') no es acreditación; ver _service_center_place.
_NO_WARRANTY_RE = re.compile(
    r"\b(?:sin|fuera\s+de|(?:ya\s+)?no\s+(?:tienen?|tengan|cuentan?\s+con)|perdieron|perdio)\s+(?:(?:la|su|sus|las)\s+)?"
    r"garantias?\s+(?:de\s+|del\s+)(?:(?:la|el|los|las)\s+)?[a-z]++"
    r"|\bgarantias?\s+(?:de\s+|del\s+)(?:(?:la|el|los|las)\s+)?[a-z]++\s+(?:ya\s+)?(?:vencid|expirad|caducad|terminad|agotad)"
    r"[oa]s?\b")
# Ronda 7 (r6v2-FN6-09/13): lo que puede seguir a un lugar coordinado de la misma sede ('…y en Monterrey.', '…y en
# Monterrey también', '…y en Monterrey tenemos otro'); otro sujeto ('…y en Monterrey puedes…') abre otra cláusula.
# Ronda 8 (r7gb-sedes-07): 'tenemos' o 'contamos con' solo con una sede ('…y en Monterrey tenemos otra oficina'), y el
# verbo sin objeto solo al final ('…y en Monterrey atendemos.'): '…y en Monterrey tenemos varios clientes', 'atendemos
# a varios ISPs por paquetería' o 'recibimos equipos solo por paquetería' hablan de otra cosa.
_COORD_TAIL_RE = re.compile(
    r"\s*+(?:$|[.,;:!?)\n]|(?:y|e|o|u|tambien)\b"
    rf"|(?:tenemos|contamos\s+con)\s+(?:(?:tambien|otr[oa]s?|una?|nuestr[oa]s?|mas)\s+){{0,2}}"
    rf"(?:{_SITE_NOUN}|sucursal(?:es)?)\b"
    r"|(?:tenemos|contamos\s+con)\s+(?:tambien\s+)?(?:otr[oa]|una?|uno)\s*+(?:$|[.,;:!?)\n])"
    r"|(?:estamos|seguimos|atendemos|recibimos|reparamos|trabajamos)(?:\s+(?:tus\s+|sus\s+|los\s+)?equipos)?\s*+"
    r"(?:$|[.,;:!?)\n]|(?:tambien|igual|ubicad[oa]s|presentes|de\s+lunes|todos\s+los\s+dias|en\s+horario|"
    r"con\s+(?:el\s+mismo\s+)?horario)\b)"
    r"|(?:te|los|las)\s+(?:atendemos|recibimos|esperamos)\b"
    r"|nos\s+(?:encuentras|ubicas|puedes\s+(?:encontrar|visitar|ver))\b)")
_PLACE_SCOPE = (r"(?:todo\s+(?:el\s+pais|mexico|la\s+republica)|toda\s+la\s+republica|(?:cada|cualquier|todos\s+los|"
                r"varios|otros)\s+estados?|(?:cada|cualquier|varias|otras)\s+ciudad(?:es)?|el\s+interior\s+de\s+la\s+"
                r"republica)")
_ABROAD = (r"(?:extranjero|otros\s+paises|estados\s+unidos|eua|usa|canada|centroamerica|sudamerica|latinoamerica|"
           r"colombia|guatemala|espana)")
_ABROAD_RE = re.compile(rf"\b(?:{_ABROAD}|internacional\w*|fuera\s+del?\s+(?:pais|mexico)|todo\s+el\s+mundo)\b")
_REACH_RE = re.compile(
    rf"\b(?:cobertura\s+(?:nacional|internacional|en\s+todo)|a\s+nivel\s+(?:nacional|internacional)|presencia\s+"
    rf"(?:nacional|internacional|en\s+todo)|(?:del|desde\s+el|al)\s+extranjero|(?:de|desde|a)\s+otros\s+paises|"
    rf"(?:de|desde|a|en)\s+(?:{_ABROAD})|envios?\s+internacional\w*|fuera\s+del?\s+(?:pais|mexico)|"
    rf"(?P<serve>(?:atendemos|damos\s+servicio|trabajamos|llegamos|cubrimos)\s+(?:a\s+)?(?:\w+\s+){{0,2}}?"
    rf"(?:en|a|de|desde)\s+{_PLACE_SCOPE}))\b")
# Servicios u ofertas que solo valen si el texto de servicios de la KB los nombra: (etiqueta, afirmación, respaldo).
_OFFER_CONCEPTS = [
    ("venta", re.compile(r"\b(?:vendemos|venderte|(?:tenemos|hay|manejamos|ofrecemos)\s+(?:\w+\s+){0,3}?"
                         r"(?:a\s+la\s+venta|en\s+venta)|venta\s+de\s+(?:equipos?|onts?|olts?|stbs?|refacciones|"
                         r"tarjetas?|decos?|modems?))\b"),
     re.compile(r"\bventa\s+de|\bvendemos|\ba\s+la\s+venta|\bcomercializ")),
    ("renta", re.compile(r"\b(?:rentamos|te\s+rentamos|renta\s+de\s+equipos?|arrendamiento)\b"),
     re.compile(r"\brent(?:a|amos)\b|\barrendamiento")),
    ("préstamo de equipos", re.compile(r"\b(?:(?:te\s+)?prestamos\s+(?:\w+\s+){0,2}?(?:equipos?|onts?|olts?|stbs?|"
                                      r"unidades?|decos?|modems?|tarjetas?)|equipos?\s+(?:en\s+|de\s+)?(?:prestamo|"
                                      r"cortesia)|equipos?\s+(?:de\s+)?(?:reemplazo|respaldo)\s+mientras|comodato)\b"),
     re.compile(r"\bprest(?:amos|amo)\b|\bcomodato|\bequipos?\s+de\s+(?:reemplazo|respaldo|cortesia)")),
    ("compra de equipos", re.compile(r"\b(?:compramos|te\s+compramos|compra\s+de\s+(?:tus\s+)?equipos?)\b"),
     re.compile(r"\bcompramos|\bcompra\s+de\s+equipos")),
    ("refacciones", re.compile(r"\b(?:en\s+stock|en\s+existencia|(?:tenemos|contamos\s+con|manejamos|hay)\s+"
                               r"(?:\w+\s+){0,2}?(?:refacciones|repuestos|inventario\s+de)|"
                               r"refacciones\s+(?:originales|nuevas|disponibles))\b"),
     re.compile(r"\bstock\b|\bexistencia|\brefacciones|\brepuestos")),
    ("instalaciones", re.compile(r"\b(?:contamos\s+con|tenemos|hay)\s+(?:\w+\s+){0,2}?(?:estacionamiento|"
                                 r"sala\s+de\s+espera|anden\w*|rampa\s+de\s+(?:carga|descarga))\b"),
     re.compile(r"\bestacionamiento|\bsala\s+de\s+espera|\banden|\brampa")),
    ("servicio no ofrecido", re.compile(r"\b(?:polizas?\s+de\s+(?:mantenimiento|servicio|soporte)|mantenimiento\s+"
                                        r"preventivo|monitoreo\s+(?:remoto|de\s+(?:tu|la)\s+red)|soporte\s+remoto|"
                                        r"(?:hacemos|ofrecemos|damos|realizamos)\s+(?:la\s+)?instalacion\w*|"
                                        r"(?:ofrecemos|damos|impartimos)\s+capacitacion\w*)\b"),
     re.compile(r"\bpoliza|\bmantenimiento\s+preventivo|\bmonitoreo|\bsoporte\s+remoto|\binstalacion|\bcapacitacion")),
]
# 'Puedes dejarlos a cualquier hora': un horario sin límite que la KB no da.
_ANY_HOUR_RE = re.compile(r"\b(?:a\s+cualquier\s+hora|(?:las\s+)?24\s+horas|24\s*/\s*7|a\s+toda\s+hora|dia\s+y\s+noche|"
                          r"sin\s+horario)\b")
# Ronda 7 (r6v2-FN6-12, FN6-15): 'Ven a la hora que quieras', 'a la hora que gustes'. Se revisa por oración en
# _durations, porque el ' que ' parte la cláusula de las afirmaciones. También 'Ven a cualquier hora'.
# Ronda 8 (r7gb-horario-10): también con un pronombre o un adverbio en medio y con 'sea' ('a la hora que tú quieras',
# 'a la hora que más te acomode', 'a la hora que sea').
_ANY_HOUR_WISH_RE = re.compile(r"\ba\s+la\s+hora\s+que\s+(?:(?:tu|usted|mas|mejor)\s+)?(?:quieras|quiera|gustes|guste|"
                               r"prefieras|prefiera|puedas|pueda|sea|(?:te|le)\s+(?:acomode|convenga|quede))\b")
# Ronda 8 (r7gb-horario-10): la hora abierta dicha sola en su cláusula ('Pásate cuando quieras, a cualquier hora.') o
# como respuesta entera a una pregunta de visita ('A la hora que gustes.').
_ANY_HOUR_BARE_RE = re.compile(r"[\W_]*+(?:(?:y|o|si|claro|va|ok|okay|perfecto|listo|con\s+gusto|por\s+supuesto)"
                               r"\b[\W_]*+)*+")
_ANY_HOUR_CTX_RE = re.compile(r"\b(?:recib\w*|recepcion|dej\w*|lleg\w*|pas[ae]\w*|abiert\w*|abrimos|atend\w*|"
                              r"tra[ei]\w*|llev\w*|entreg\w*|laboratorio|"
                              r"ven|vente|venir|vienes|vengas|esperamos|acud\w*)\b")
_LOCATED_VERB = (r"(?:estamos|nos\s+ubicamos|ubicad[oa]s|nos\s+encuentras|nos\s+encontramos|encuentranos|ubicanos|"
                 r"visitanos|nuestr[oa]s?\s+(?:laboratorio|oficinas?|taller|instalaciones)\s+"
                 r"(?:esta|estan|queda|quedan|se\s+ubica\w*))")
# Ronda 7 (r6v2-E2E-02): un nombre propio de colonia o barrio tras el verbo de ubicación ('Sí, estamos en Polanco',
# 'Nuestro laboratorio está en Santa Fe', 'Estamos en la Narvarte'), sobre el texto con mayúsculas; y 'el centro
# histórico', que no es un punto cardinal. Ver _invented_zone.
_PROPER = r"[A-ZÁÉÍÓÚÑ][a-záéíóúñü]++\b"  # \b: 'WhatsApp' no es 'Whats'
# Ronda 8 (r7gb-sedes-08): las palabras del nombre no cruzan un salto de línea ('Estamos en Vallejo\nDime…').
_ZONE_SP = r"[^\S\n]+"
_ZONE_NAME = (rf"(?P<place>{_PROPER}(?:{_ZONE_SP}(?:(?:de|del){_ZONE_SP}(?:(?:la|los|las){_ZONE_SP})?)?{_PROPER}){{0,3}}|"
              r"centro\s+hist[oó]rico)")
# Ronda 8 (r7gb-sedes-10): también 'se encuentra en', 'Tenemos oficina en Polanco', 'nuestro laboratorio de Polanco' y
# 'Estamos también en Polanco'; y 'Te atendemos en Polanco', 'Te esperamos en Polanco', 'Recibimos equipos en Polanco'.
_ZONE_SITE = r"(?:laboratorio|oficinas?|taller|instalaciones|sedes?|sucursal(?:es)?|local|bodega)"
_ZONE_VERB = (r"(?:(?:estamos|nos\s+ubicamos|nos\s+encontramos|nos\s+encuentras|nos\s+puedes\s+encontrar|ubicad[oa]s|"
              r"(?:(?:te|los|las)\s+)?(?:atendemos|esperamos|recibimos)(?:\s+(?:tus\s+|sus\s+|los\s+)?equipos)?|"
              rf"encu[eé]ntranos|ub[ií]canos|{_ZONE_SITE}\s+(?:est[aá]n?|quedan?|se\s+ubican?|se\s+encuentran?)|"
              rf"(?:tenemos|contamos\s+con)\s+(?:(?:una?|nuestr[oa]s?)\s+)?{_ZONE_SITE})\s+(?:tambi[eé]n\s+)?"
              rf"(?:ubicad[oa]s\s+)?(?:en|por)|nuestr[oa]s?\s+{_ZONE_SITE}\s+(?:de|del|en))")
_ZONE_LOCATED_RE = re.compile(
    rf"(?i:\b{_ZONE_VERB}\s+(?:(?:la|el)\s+)?(?:(?:zona|colonia|col\.?|barrio|rumbo)\s+"
    rf"(?:de\s+(?:la\s+|el\s+)?)?)?){_ZONE_NAME}")
_ZONE_VERB_RE = re.compile(rf"(?i:\b{_ZONE_VERB}\b)")
# Ronda 8 (r7gb-sedes-10): la colonia en aposición tras otro lugar ('Estamos en la Ciudad de México, en Polanco', '…, en
# la colonia Polanco'); se revisa si en la misma oración, antes, hay un verbo de ubicación (ver _invented_zone).
_ZONE_APPOS_RE = re.compile(
    r"(?i:,[^\S\n]*+(?:en[^\S\n]++(?:(?:la|el)[^\S\n]++)?(?:(?:zona|colonia|col\.?|barrio|rumbo)[^\S\n]++"
    r"(?:de[^\S\n]++(?:(?:la|el)[^\S\n]++)?)?)?|(?:(?:la|el)[^\S\n]++)?(?:zona|colonia|col\.?|barrio|rumbo)[^\S\n]++"
    rf"(?:de[^\S\n]++(?:(?:la|el)[^\S\n]++)?)?)){_ZONE_NAME}")
# Ronda 8 (r7gb-zona-03): también '¿El laboratorio está en Polanco?', '¿Su local está en Polanco?' y '¿Tienen sede en…?'.
_ZONE_ASKED_RE = re.compile(
    r"(?i:\b(?:est[aá]n|se\s+ubican|se\s+encuentran|quedan|tienen\s+(?:una\s+)?(?:oficina|sucursal|laboratorio|taller|"
    r"sede|local)|(?:su|el)\s+(?:laboratorio|oficina|taller|local|sucursal)\s+(?:est[aá]|queda|se\s+encuentra))\s+"
    r"(?:ubicad[oa]s\s+)?(?:en|por)\s+(?:(?:la|el)\s+)?"
    rf"(?:(?:zona|colonia|col\.?|barrio|rumbo)\s+(?:de\s+(?:la\s+|el\s+)?)?)?){_ZONE_NAME}")
# Ronda 8 (r7gb-zona-03): la pregunta elíptica tras otra de ubicación ('¿Dónde están? ¿En Polanco?').
_ZONE_ASKED_ELLIPTIC_RE = re.compile(
    r"(?i:(?:^|[¿?.!\n])[^\S\n]*+(?:y[^\S\n]+)?(?:en|por)[^\S\n]+(?:(?:la|el)[^\S\n]+)?(?:(?:zona|colonia|col\.?|barrio|"
    rf"rumbo)[^\S\n]+(?:de[^\S\n]+(?:la[^\S\n]+|el[^\S\n]+)?)?)?){_ZONE_NAME}[^\S\n]*+\?")
_ZONE_WHERE_Q_RE = re.compile(r"(?i:\bd[oó]nde\s+(?:est[aá]n|se\s+ubican|se\s+encuentran|quedan)\b)")
# 'Sí, ahí estamos.' ante '¿Están en Polanco?'. Ronda 8 (r7gb-zona-03): también 'ahí nos encuentras', 'ahí estamos
# ubicados', 'por ahí estamos', 'Sí, ahí mero.', 'Sí, ahí mismo.' y 'Sí, por allá.'.
_ZONE_YES_THERE_RE = re.compile(
    r"^\W*(?:s[ií]|claro|correcto|exacto|as[ií]\s+es)\W+(?:(?:por\s+)?(?:ah[ií]|all[ií]|all[aá])\s+(?:(?:mero|mismo|"
    r"tambi[eé]n)\s+)?(?:estamos(?:\s+ubicad[oa]s)?|nos\s+encontramos|nos\s+ubicamos|nos\s+encuentras|"
    r"nos\s+puedes\s+(?:encontrar|visitar)|te\s+(?:esperamos|atendemos|recibimos))|(?:por\s+)?(?:ah[ií]|all[ií]|"
    r"all[aá])(?:\s+(?:mero|mismo|tambi[eé]n))?)\W*$")
# Lo que no es una zona: plataformas ('Estamos en WhatsApp'), meses y días. Ronda 8 (r7gb-sedes-13): también los
# sustantivos comunes de atención, estado y temporada que un modelo escribe con mayúscula ('Estamos en Horario de
# atención', 'Ya estamos en Diagnóstico', 'Estamos en Buen Fin', 'Estamos en Hot Sale') y, en la pregunta del cliente
# escrita en minúsculas, el estado del equipo ('¿están en reparación?', '¿están en stock?').
_ZONE_NOT_PLACE = frozenset(
    "whatsapp facebook instagram linkedin tiktok youtube telegram twitter google maps mercado amazon internet web linea "
    "lunes martes miercoles jueves viernes sabado domingo enero febrero marzo abril mayo junio julio agosto septiembre "
    "octubre noviembre diciembre navidad mexico "
    "semana asueto feriado horario horarios contacto atencion clientes cliente diagnostico proceso revision reparacion pruebas prueba "
    "mantenimiento temporada hot sale buen fin ventas venta soporte espera servicio servicios stock existencia "
    "existencias garantia vacaciones paqueteria comunicacion cierre etapa oferta ofertas promocion promociones "
    "cotizacion camino fibra electronica calidad expo oficina taller bodega almacen recepcion cola fila turno "
    "funcionamiento operacion uso renta "
    # Ronda 8: con los verbos de atención nuevos de _ZONE_VERB, el idioma y la forma de atender ('Te atendemos en
    # Español', '… en Mostrador') y la temporada 'Año Nuevo' ('nuevo' no: 'Nuevo Polanco' es una colonia).
    "espanol ingles mostrador ventanilla persona sitio domicilio chat privado ano".split())
# Ronda 8 (r7gb-sedes-09): la zona cardinal no es una colonia ('Estamos en la Zona Norte de la CDMX'); 'centro histórico'
# sigue contando por 'histórico'.
_ZONE_CARDINAL = frozenset("norte sur oriente poniente centro zona noreste noroeste sureste suroeste".split())

# Ronda 7 (r6v2-FN6-14): la tarjeta de pago dicha sin verbo delante ('La tarjeta la aceptamos', 'Tarjeta sí
# aceptamos', 'Con tarjeta no hay problema', 'La tarjeta no es problema'). Solo con 'aceptamos' o 'tomamos': 'Las
# tarjetas las recibimos por paquetería' habla de las tarjetas de la OLT.
# Ronda 8 (r7gb-pago-acepta-04): también 'Con tarjeta está bien', 'Con tarjeta no hay bronca', 'Con tarjeta sí' y
# 'Tarjeta sí, claro' (la cláusula entera).
_CARD_TOPIC = (r"\b(?:(?:la|el)\s+)?tarjetas?(?:\s+de\s+(?:credito|debito))?\s+(?:(?:si|_si_|tambien)\s+)?"
               r"(?:(?:la|las)\s+)?(?:aceptamos|tomamos)\b|"
               r"\b(?:con|en)\s+(?:(?:mi|tu|su|una|la)\s+)?tarjetas?(?:\s+de\s+(?:credito|debito))?\s+"
               r"(?:no\s+(?:hay|es)\s+|sin\s+)(?:ningun\s+)?(?:problema|bronca|inconveniente)\b|"
               r"\bla\s+tarjeta(?:\s+de\s+(?:credito|debito))?\s+no\s+es\s+(?:ningun\s+)?problema\b|"
               r"\b(?:con|en)\s+(?:(?:mi|tu|su|una|la)\s+)?tarjetas?(?:\s+de\s+(?:credito|debito))?\s+"
               r"(?:(?:si|_si_|tambien)\s+)?(?:esta\s+bien|"
               r"se\s+puede|puedes|(?:si|_si_|tambien)\b(?=\s*(?:[,.!;)]|$)))|"
               r"(?:^|[.!;]\s*)\W*(?:(?:la|el)\s+)?tarjetas?(?:\s+de\s+(?:credito|debito))?\s+(?:si|_si_|tambien)\b"
               r"(?=\s*(?:[,.!;)]|$))")

# (patrón sobre texto sin acentos, ruta de la KB que lo respalda, etiqueta)
# Revisión final: el chofer, el mensajero o el personal DEL CLIENTE ('tu chofer pasa por ellos') no es recolección.
_NOT_YOURS = r"(?<!\btu\s)(?<!\bsu\s)(?<!\btus\s)(?<!\bsus\s)"
# Operadores de telecomunicaciones con nombre propio (clientes de referencia) y segmentos de clientes de la KB.
_OPERATOR_NAMES = (r"telmex|telcel|totalplay|izzi|megacable|at\s*&\s*t|att|axtel|dish|sky|star\s*tv|startv|cablemas|"
                   r"telecable|maxcom|bestel|alestra|movistar|telefonica|altan|bait|cablecom|transtelco|marcatel|"
                   r"ultracable|megared")
_SEGMENT_WORDS = (r"(?:isps?|wisps?|cableras?|cableoperador\w*|integrador\w*|operador\w*|proveedor\w*|empresas?|"
                  r"carriers?|telcos?|redes)")
CLAIM_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\bfactur\w*|\bcfdi\b|\bcomprobantes?\s+fiscal|\brecibos?\s+fiscal|"
                r"\b(?:emitimos|damos|entregamos|expedimos|hacemos)\s+(?:un\s+|una\s+|el\s+|la\s+|tu\s+)?(?:recibo|"
                r"nota\s+de\s+(?:venta|remision)|comprobante)s?|\bnota\s+de\s+remision"), "commercial.invoicing",
     "facturación"),
    (re.compile(r"\bcertificad\w*|\bcertificacion\w*|\biso\b|\biso\s?-?\d{3,5}|\bipc[\s-]?a?-?\d+|"
                r"\bnormas?\s+(?:ipc|iso|nom|ansi|jedec)\b"), "company.certifications", "certificaciones"),
    # HU3-23: 'autorizado' solo cuenta con un sujeto de marca o fabricante ('centro autorizado', 'somos autorizados',
    # 'autorizados por Huawei'); 'una vez autorizada la cotización' es el proceso del cliente.
    (re.compile(r"\b(?:servicio|centro|taller|distribuidor(?:es)?|tecnicos?|reparador(?:es)?|proveedor(?:es)?|"
                r"laboratorio|partners?|socios?|representantes?)\s+(?:\w+\s+)?autorizad\w*|"
                r"\b(?:somos|estamos|fuimos|quedamos)\s+(?:\w+\s+)?autorizad\w*|\boficialmente\s+autorizad\w*|"
                r"\bautorizad[oa]s?\s+(?:por|de)\s+(?:la\s+marca|el\s+fabricante|los\s+fabricantes|las\s+marcas|huawei|zte|"
                r"fiberhome|nokia|calix|cisco|ubiquiti|tp-?link|mikrotik|motorola|arris|alcatel)\b|"
                r"\b(?:distribuidor|partner|socio)(?:es)?\s+(?:oficial|autorizad)\w*|"
                r"\bservicio\s+oficial\b|\bavalad[oa]s?\s+por\b|"
                r"\b(?:partners?|socios?|aliados?|representantes?|distribuidor(?:es)?|revendedor(?:es)?|"
                r"centro\s+(?:de\s+servicio|tecnico|de\s+reparacion)|taller\s+(?:oficial|autorizado))\s+"
                r"(?:oficial(?:es)?\s+)?(?:de|del|para)\s+(?:la\s+marca\s+|el\s+fabricante\s+)?"
                r"(?!(?:ventas?|zona|tu|su|sus|tus|nuestr\w*|la\s+empresa|servicio|atencion)\b)[a-z]+|"
                r"\bde\s+la\s+mano\s+con\b|\bnos\s+(?:respalda|avala|certifica|reconoce)\b|"
                r"\b(?:respaldad|avalad|certificad|reconocid|homologad)[oa]s?\s+por\b|"
                r"\b(?:capacitad|entrenad|formad)[oa]s?\s+(?:directamente\s+)?(?:por|con)\s+(?:la\s+marca|"
                r"el\s+fabricante|huawei|zte|fiberhome|nokia|calix|cisco|ubiquiti|tp-?link|mikrotik|motorola|arris|"
                r"alcatel)\b|"
                # Ronda 5 (G2a-06): 'tenemos convenio con Huawei', 'trabajamos directamente con Huawei'. Sin dato en
                # la KB la regla no mira la negación, así que 'No tenemos convenio con Huawei' se deja fuera aquí.
                r"(?<!\bno\s)(?<!\bni\s)\b(?:tenemos|contamos\s+con|mantenemos|manejamos)\s+(?:un\s+|una\s+)?"
                r"(?:convenio|alianza|acuerdo\s+comercial|relacion\s+directa)\s+(?:\w+\s+)?con\s+(?:la\s+marca|"
                r"el\s+fabricante|los\s+fabricantes|huawei|zte|fiberhome|nokia|calix|cisco|ubiquiti|tp-?link|mikrotik|"
                r"motorola|arris|alcatel)\b|"
                r"(?<!\bno\s)(?<!\bni\s)\btrabajamos\s+directamente\s+con\s+(?:la\s+marca|el\s+fabricante|"
                r"los\s+fabricantes|huawei|zte|fiberhome|nokia|calix|cisco|ubiquiti|tp-?link|mikrotik|motorola|arris|"
                r"alcatel)\b|"
                # Ronda 7 (r6v2-FN6-08, hueco previo): la acreditación sin 'centro de servicio' ('Huawei nos
                # certificó', 'Tenemos respaldo de ZTE', 'Contamos con el aval de Huawei', 'recomendado por Huawei',
                # 'Somos laboratorio de confianza de Huawei'). Solo con una marca o el fabricante.
                rf"(?<![a-z0-9])(?:{_BRAND_ALT})\s+nos\s+(?:certific|recomiend|recomend|aval|respald|acredit|reconoc)\w*|"
                rf"\b(?:aval|respaldo|certificacion|acreditacion|recomendacion)\s+(?:oficial\s+)?(?:de|del)\s+"
                rf"(?:la\s+marca\s+|el\s+fabricante\s+)?(?:{_BRAND_ALT})(?![a-z0-9])|"
                rf"\brecomendad[oa]s?\s+por\s+(?:{_BRAND_ALT})(?![a-z0-9])|"
                rf"\b(?:laboratorio|taller|centro)\s+(?:\w+\s+)?de\s+confianza\s+(?:de|para|por)\s+(?:{_BRAND_ALT})(?![a-z0-9])|"
                # Ronda 8 (r7gb-sedes-12): la relación con el fabricante con otros verbos ('…con el que trabaja Huawei',
                # '…al que Huawei manda sus equipos', 'Huawei nos tiene como taller de referencia', 'Huawei trabaja con
                # nosotros', 'Somos proveedores de Huawei', 'taller de referencia de Huawei').
                rf"\bcon\s+(?:el|la|los|las)\s+cual(?:es)?\s+trabajan?\s+(?:directamente\s+)?(?:{_BRAND_ALT})"
                rf"(?![a-z0-9])|"
                # La cláusula se parte en 'que': '…con el que | trabaja Huawei'; ver el filtro en _claims.
                rf"(?P<relwork>^\s*+trabajan?\s+(?:directamente\s+)?(?:{_BRAND_ALT})(?![a-z0-9]))|"
                rf"(?<![a-z0-9])(?:{_BRAND_ALT})\s+(?:nos\s+)?(?:manda|envia|canaliza|deriva|refiere|turna)n?\s+"
                rf"(?:(?:sus|los|las)\s+)?(?:equipos|garantias|reparaciones|clientes)\b|"
                rf"(?<![a-z0-9])(?:{_BRAND_ALT})\s+nos\s+(?:tiene|considera|ve|reconoce)n?\s+como\b|"
                rf"(?<![a-z0-9])(?:{_BRAND_ALT})\s+trabajan?\s+(?:directamente\s+)?con\s+nosotros\b|"
                rf"(?<!\btu\s)(?<!\btus\s)(?<!\bsu\s)(?<!\bsus\s)\bproveedor(?:es)?\s+(?:oficial(?:es)?\s+)?(?:de|del|para)"
                rf"\s+(?:{_BRAND_ALT})(?![a-z0-9])|"
                rf"\b(?:laboratorio|taller|centro)\s+(?:\w+\s+)?de\s+referencia\s+(?:de|para)\s+(?:{_BRAND_ALT})"
                rf"(?![a-z0-9])"),
     "company.certifications", "servicio autorizado"),
    # Clientes de referencia: la KB no tiene esa lista; nombrarlos es un dato inventado.
    # Revisión final: los segmentos de la KB ('clientes como ISPs, cableras e integradores') no son clientes de
    # referencia; un operador con nombre propio relacionado con la empresa sí ('Trabajamos con Telmex', 'Entre nuestros
    # clientes está Megacable', 'Nos confían sus equipos operadores como Totalplay').
    (re.compile(rf"\bentre\s+nuestros\s+clientes\s+(?:esta|estan|se\s+encuentran?|figuran?|destacan?|hay)\b"
                rf"(?!\s*+(?:(?:algunos|algunas|varios|varias|muchos|muchas|diversos|diversas)\s+)?{_SEGMENT_WORDS}\b)|"
                rf"\b(?:tenemos|atendemos|trabajamos\s+con|le\s+trabajamos\s+a)\s+(?:a\s+)?(?:clientes|empresas|"
                rf"operadores|isps?|proveedores)\s+como\s+(?!(?:tu|usted|ustedes|el\s+tuyo|la\s+tuya)\b|{_SEGMENT_WORDS}\b)|"
                rf"(?<!\bno\s)\b(?:trabajamos|hemos\s+trabajado|trabajado|atendemos|hemos\s+atendido|atendido|"
                rf"les?\s+(?:hemos\s+)?(?:reparado|trabajado|reparamos|trabajamos)|nos\s+(?:confian|mandan|envian|"
                rf"han\s+confiado|han\s+mandado|eligen|prefieren)|nuestr[oa]s\s+clientes?|clientes\s+como|"
                rf"son\s+clientes|es\s+cliente)\b[^.;:!?\n]{{0,60}}?\b(?:{_OPERATOR_NAMES})\b|"
                rf"\b(?:{_OPERATOR_NAMES})\b[^.;:!?\n]{{0,40}}?\b(?:nos\s+(?:confia|manda|envia|ha\s+confiado|eligio|"
                rf"prefiere)\w*|es\s+(?:nuestro\s+)?cliente|son\s+(?:nuestros\s+)?clientes|confian?\s+en\s+nosotros)\b"),
     "company.reference_clients", "clientes de referencia"),
    # HU3-5 y HU3-18: recolección con cualquier verbo, siempre que quien recoge sea el laboratorio ('podemos recoger',
    # 'mandamos un mensajero', 'podemos ir por los equipos'); 'puedes recogerlos en el laboratorio' no es recolección.
    # G2b-18: entre el verbo en primera persona y 'recoger' no puede empezar otra cláusula con el cliente de sujeto
    # ('te avisamos cuando puedas pasar a recogerlos'), y los verbos de aviso no recogen nada. G2b-06: el sujeto también
    # puede ser un chofer o 'alguien de nuestro equipo', y 'mandamos por ellos' es recolección.
    (re.compile(rf"\brecoleccion\w*|\brecolect\w*|\brecog(?:emos|eremos|eriamos|imos)\b|"
                rf"\b(?:(?!{_NOTICE_STEMS})\w+mos|{_NOT_YOURS}(?:mensajer[oa]s?|chofer(?:es)?|repartidor\w*|paqueteri\w*|unidad|"
                rf"camioneta))\s+(?:{_PICKUP_FILLER}\w+\s+){{0,3}}?(?:a\s+)?recog(?:er|erlos|erlas|erlo|erla)\b|"
                r"\b(?:pasamos|pasaremos|vamos|iremos)\s+(?:a\s+recog\w*|por\s+(?:ell[oa]s|tus|los|las|sus|el|la)\b|"
                r"a\s+(?:tu|su)\s+(?:domicilio|bodega|oficina|empresa|negocio|almacen|sucursal))|"
                rf"\b(?!{_NOTICE_STEMS})\w+mos\s+(?:{_PICKUP_FILLER}\w+\s+){{0,2}}?(?:ir|pasar)\s+(?:a\s+recog\w*|"
                r"por\s+(?:ell[oa]s|tus|los|las|sus|el|la)\b)|"
                rf"{_NOT_YOURS}\b(?:chofer(?:es)?|repartidor\w*|mensajer[oa]s?|alguien|personal|nuestro\s+equipo|un\s+tecnico|"
                r"nosotros)\b(?:\s+(?:de|del)\s+(?!(?:tu|su|tus|sus|ustedes)\b)(?:\w+\s+){0,2}?\w+)?\s+(?:\w+\s+)?"
                r"(?:pasa|pasara|pasaria|va|ira|iria|"
                r"llega|llegara|acude|acudira)\s+(?:a\s+recog\w*|por\s+(?:ell[oa]s|tus|los|las|sus|el|la)\b)|"
                r"\b(?:mandamos|enviamos|mandaremos|enviaremos|mandariamos|enviariamos)\s+"
                r"(?:a\s+(?:alguien|un\s+\w+)\s+)?por\s+(?:ell[oa]s|tus|los|las|sus)\b|"
                rf"{_NOT_YOURS}\bmensajer[oa]s?\b|\ba\s+domicilio\b"),
     "logistics.pickup_service", "recolección"),
    (re.compile(r"\btarjetas?\s+de\s+(?:credito|debito)|\btransferencia|\bdeposito|\befectivo\b|\bmeses\s+sin\s+intereses|"
                r"\bmsi\b|\banticipo|\b(?:formas?|metodos?)\s+de\s+pago|\bspei\b|\bpaypal\b|\bmercado\s*pago\b|\boxxo\b|"
                r"\bpagos?\s+(?:con|en|por|contra)\b|\bpagar\s+(?:con|en|por)\b|\bcontra\s*entrega|\ba\s+credito\b|"
                # Ronda 8 (r7gb-pago-acepta-03, r7gb-readme-fab-01): 'puedes pagarnos con tarjeta', 'puedes pagar como
                # prefieras' (cualquier forma de pago) y 'contamos con terminal'.
                r"\bpagar(?:les|le|te|nos)\s+(?:con|en|por)\b|"
                r"\bpag\w*\s+(?:\w+\s+){0,2}?(?:como|de\s+la\s+(?:forma|manera)\s+que|con\s+lo\s+que)\s+"
                r"(?:(?:tu|usted|mas)\s+)?(?:te\s+)?(?:prefieras|gustes|quieras|acomode|convenga|elijas)\b|"
                # La cláusula se corta en 'que': 'Puedes pagar de la forma | que te acomode'.
                r"\bpag\w*\s+(?:\w+\s+){0,2}?de\s+(?:la\s+(?:forma|manera)(?=\s*$)|cualquier\s+(?:forma|manera)\b)|"
                r"\b(?:contamos\s+con|tenemos|manejamos|aceptamos)\s+(?:una\s+)?terminal\b(?!\s+(?:optica|de\s+linea|"
                r"de\s+red|olt|pon))|"
                # Ronda 6 (r5-G2-integrador#5): el verbo conjugado ('Pagas con tarjeta sin problema', 'Se paga con
                # tarjeta o efectivo', 'Nos pagas vía transferencia').
                r"\bpag(?:as|an|ues|uen|aras|aran|amos|aremos|arias|aria|arian|o|a|arnos|arme|aste)\s+"
                r"(?:\w+\s+){0,2}?(?:con|via|mediante)\s+(?:(?:una|la|tu|su)\s+)?(?:tarjetas?|transferencia|efectivo|"
                r"deposito|cheques?|spei|paypal|vales|oxxo|terminal|credito|debito|mercado\s*pago)\b|"
                r"\bse\s+(?:paga|pagan|puede\s+pagar|liquida)\s+(?:con|via|mediante|por|en)\b|"
                r"\bdias\s+de\s+credito|\baceptamos\s+(?:pagos?\s+)?(?:con\s+)?(?:tarjeta|cheque)|"
                # Ronda 7 (r6v2-FN6-14): la tarjeta topicalizada ('La tarjeta la aceptamos', 'Tarjeta sí aceptamos'),
                # espejo de 'Tarjeta no aceptamos', y 'Con tarjeta no hay problema', 'La tarjeta no es problema'.
                rf"{_CARD_TOPIC}|"
                r"\b(?:aceptamos|tomamos)\s+(?:\w+\s+){0,2}(?:tarjetas?(?!\s+(?:olt|pon|gpon|epon|xgs|madre|controlador\w*|"
                r"uplink|sueltas?|de\s+(?:(?:la|las|una)\s+)?(?:olt|pon|gpon|epon|xgs|chasis)|"
                r"de\s+(?:control|red|linea|servicio|poder|energia)))|cheques?|efectivo|visa|mastercard|amex|"
                r"paypal|vales)\b|\b(?:visa|mastercard|master\s+card|amex|american\s+express)\b|"
                r"\bterminal\s+(?:bancaria|de\s+pago|punto\s+de\s+venta)|\bcheques?\b|"
                r"\bliquid(?:ar|as|an|amos|aras|acion|ando)\b|\bliquida\s+(?:con|en|al|el|tu)\b|"
                r"\bpag(?:as|an|aras|ar)\s+(?:hasta\s+)?(?:al|cuando|contra|despues|en\s+parcialidades|"
                r"por\s+adelantado|a\s+la\s+entrega|hasta)\b|"
                # HU3-18: 'el pago es hasta que autorices', 'pagas una vez que estén reparados'
                r"\bpago\s+(?:es|se\s+hace|se\s+realiza|seria|sera|va)\s+(?:hasta|una\s+vez|al|cuando|despues|contra|"
                r"por\s+adelantado|a\s+la\s+entrega)\b|\bpag(?:as|an|aras|aran|ues)\s+(?:hasta\s+)?una\s+vez\b|"
                # G2b-08: el momento del pago con cualquier verbo ('te cobramos hasta que termine', 'se paga al final')
                r"\b(?:cobramos|cobraremos|cobrariamos|se\s+(?:paga|cobra|liquida)|"
                r"(?:te|le|les)\s+cobra(?:mos|remos)?)\s+(?:\w+\s+){0,2}?"
                r"(?:hasta(?:\s+(?:que|el\s+final|la\s+entrega|terminar)|\s*$)|"
                r"al\s+(?:final|entregar|recoger|terminar|concluir)|una\s+vez\s+que|despues\s+de|contra\s*entrega|"
                r"por\s+adelantado|a\s+la\s+entrega)\b|"
                r"\bcredito\b(?!\s+fiscal)|\bparcialidades\b|\babonos\b|\bplazos\s+(?:para|de)\s+pag|"
                r"\bpagos?\s+diferid[oa]s?\b|"  # Ronda 5 (G2a-06)
                r"\bpag(?:ar|as|an|aras|arlo|arla|arlos|arlas)\s+(?:\w+\s+){0,2}?(?:a|en)\s+(?:\d+\s+|varios\s+)?"
                r"(?:meses|mensualidades)\b"),
     "commercial.payment_methods", "formas de pago"),
    (re.compile(r"\b(?:lote|pedido|compra|cantidad)\s+minim[oa]|\bminimo\s+de\s+\d|\bsin\s+minimo|"
                r"\bdesde\s+(?:una|un|1)\s+(?:sola\s+)?(?:pieza|equipo|unidad|ont|onu|olt|stb|tarjeta)|"
                r"\bcualquier\s+cantidad|"
                r"\bno\s+(?:hay|pedimos|manejamos|tenemos|exigimos|requerimos)\s+(?:un\s+)?minimo|"
                r"\bsea\s+(?:una|un|1)\s+(?:sola\s+)?(?:pieza|equipo|unidad|ont|onu|olt|stb|tarjeta)|"
                # Ronda 5 (G2a-06): 'Claro, aunque sea una te la recibimos'.
                r"\baunque\s+sea\s+(?:una|uno|1)\s*,?\s+(?:te\s+|se\s+)?(?:la|lo|las|los)\s+(?:recibimos|atendemos|"
                r"aceptamos|reparamos)\b|"
                r"\bpiezas\s+sueltas\b|\b(?:una|un)\s+sol[oa]\s+(?:pieza|equipo|unidad|ont|onu|olt|stb|tarjeta)|"
                # HU3-18: 'a partir de 5 equipos', 'recibimos desde 10 equipos', 'lotes de 10 equipos en adelante',
                # 'sin importar la cantidad'. 'Desde 50 hasta 500 ONT' es un rango de tamaño, no un mínimo.
                rf"\b(?:a\s+partir\s+de|como\s+minimo|minimo)\s+(?:(?:un|una|unos|unas)\s+)?(?:lotes?\s+de\s+)?"
                rf"(?:\d+|{_WORDS_STRICT})\s+(?:{_EQUIP}|lotes?)\b|"
                rf"\b(?:recibimos|atendemos|aceptamos|trabajamos|tomamos)\s+(?:\w+\s+){{0,2}}?desde\s+"
                rf"(?:(?:un|una|unos|unas)\s+)?(?:lotes?\s+de\s+)?(?:\d+|{_WORDS_STRICT})\s+(?:{_EQUIP}|lotes?)\b"
                rf"(?!\s+(?:hasta|a|y)\b)|"
                rf"\b(?:\d+|{_WORDS_STRICT})\s+(?:{_EQUIP})\s+(?:en\s+adelante|o\s+mas)\b|"
                # G2b-08: 'necesitamos al menos 10 equipos', 'lotes de no menos de 20 ONT'
                rf"\b(?:al\s+menos|por\s+lo\s+menos|no\s+menos\s+de|un\s+minimo\s+de)\s+(?:(?:un|una)\s+lote\s+de\s+)?"
                rf"(?:\d+|{_WORDS_STRICT})\s+(?:{_EQUIP}|lotes?)\b|"
                r"\bsin\s+importar\s+(?:la\s+|el\s+)?(?:cantidad|volumen|numero)|\bcualquier\s+(?:volumen|numero\s+de\s+"
                r"(?:equipos|piezas))|\b(?:equipos|piezas|unidades)\s+(?:individuales|sueltas|sueltos)\b|"
                r"\bsolo\s+(?:recibimos|atendemos|aceptamos|trabajamos)\s+(?:con\s+)?lotes\b|"
                # Ronda 5 (integracion#9): 'normalmente pedimos lotes de 10'; 'arriba de 100 piezas te hacemos precio
                # especial de mayoreo' (umbral inventado; el de la KB lo exime _volume_threshold).
                rf"\b(?:pedimos|requerimos|necesitamos|solicitamos|exigimos)\s+(?:\w+\s+)?lotes?\s+(?:minimos?\s+)?de\s+"
                rf"(?:\d+|{_WORDS_STRICT})\b|"
                rf"\b(?:arriba|mas)\s+de\s+(?:\d+|{_WORDS_STRICT})\s+(?:{_EQUIP})\b(?=[^.;\n]{{0,60}}?\b(?:precio\s+"
                r"especial|mayoreo|descuento|tarifa\s+preferencial|bonificacion))|"
                rf"\b(?:precios?\s+especial\w*|mayoreo|descuentos?|tarifas?\s+preferencial\w*)\b[^.;\n]{{0,40}}?"
                rf"\b(?:arriba|mas)\s+de\s+(?:\d+|{_WORDS_STRICT})\s+(?:{_EQUIP})\b|"
                # Ronda 5 (G2b-08): 'El mínimo que recibimos son 10 equipos', 'Trabajamos solo con lotes de 10 o más',
                # 'mejor junta al menos 10'.
                rf"\bel\s+minimo\s+(?:que\s+(?:\w+\s+){{1,3}}?)?(?:es|son|seria|serian)\s+(?:de\s+)?"
                rf"(?:\d+|{_WORDS_STRICT})\b(?!\s*(?:dias|semanas|meses|horas|%|mxn|pesos))|"
                r"\b(?:recibimos|atendemos|aceptamos|trabajamos)\s+solo\s+(?:con\s+)?lotes\b|"
                rf"\blotes?\s+de\s+(?:\d+|{_WORDS_STRICT})\s+(?:(?:{_EQUIP})\s+)?(?:o\s+mas|en\s+adelante|"
                r"para\s+arriba)\b|"
                rf"\b(?:junta|juntes|junten|juntar|reune|reunas|acumula|acumules)\s+(?:al\s+menos|por\s+lo\s+menos|"
                rf"minimo|un\s+minimo\s+de)\s+(?:\d+|{_WORDS_STRICT})\b"),
     "commercial.minimum_lot", "lote mínimo"),
    (re.compile(r"\b(?:servicio|atencion|entrega|reparacion|diagnostico)\s+(?:urgente|expres|express|prioritari[oa]|"
                r"rapid[oa])|\burgencias\b|\bexpres\b|\bexpress\b|\bfast\s*track|\b(?:darle|damos|dar|con|le\s+damos)\s+"
                r"prioridad|\bprioriz\w*|\bprioritari\w*|\badelantamos\s+tu|\bprimero\s+en\s+la\s+fila|"
                # Ronda 4 (G1-08): 'Cada equipo pasa primero por diagnóstico' es el orden de los pasos, no prioridad.
                # Ronda 5 (G1-08): también 'pasa primero a diagnóstico' y 'al área de diagnóstico'; el plural
                # 'tus equipos pasan primero que los de otros clientes' también promete prioridad.
                r"\bpasa(?:n|ra|ran|ria|rian)?\s+primero\b"
                r"(?!\s+(?:por|a|al)\s+(?:el\s+|un\s+|una\s+|su\s+|tu\s+)?(?:area\s+de\s+)?"
                r"(?:diagnostic|revision|evaluacion|recepcion|inventario|prueba))|"
                # Ronda 5 (G2b-08): 'Lo atendemos antes que los demás', 'Lo metemos como urgente', 'Te lo sacamos
                # rápido si es urgente'.
                r"\b(?:atendemos|reparamos|revisamos|entregamos|sacamos|regresamos)\s+(?:\w+\s+){0,2}?antes\s+que\s+"
                r"(?:los\s+demas|el\s+resto|(?:los\s+de\s+)?otros|nadie)\b|"
                r"\b(?:metemos|marcamos|registramos|ponemos|manejamos|tratamos|atendemos)\s+(?:\w+\s+)?como\s+"
                r"(?:urgente|prioritari\w*|prioridad)\b|"
                r"\b(?:lo|la|los|las)\s+(?:sacamos|reparamos|entregamos|regresamos|devolvemos)\s+(?:bien\s+|muy\s+)?"
                r"(?:rapido|rapidito|volando)\b|"
                r"\bde\s+volada|"
                # HU3-18: 'podemos acelerar el diagnóstico', 'de forma urgente'
                r"\b(?:aceleramos|agilizamos|apresuramos|aceleraremos|agilizaremos)\b|\b(?:aceler|agiliz|apresur)\w*\s+"
                r"(?:el|la|los|las|tu|tus|su|sus)\s+(?:diagnostico|reparacion|entrega|proceso|servicio|trabajo|equipos?|"
                r"lote|tiempos?)\b|\bde\s+(?:forma|manera)\s+(?:urgente|prioritaria|express?)|"
                # G2b-08: 'lo podemos adelantar', 'te lo priorizamos', 'lo ponemos primero en la cola'
                r"\b(?:lo|la|los|las)\s+(?:\w+\s+)?(?:(?!adelanto\b)adelant|prioriz|aceler|agiliz|apresur)\w*\b"
                r"(?!\s+que\b)|"
                r"\b(?:primero|antes|al\s+frente|adelante)\s+(?:en|de)\s+la\s+(?:cola|fila|lista)\b|"
                r"\b(?:ponemos|pasamos|metemos|formamos)\s+(?:\w+\s+){0,2}?(?:primero|al\s+frente|hasta\s+adelante)\b"),
     "service_times.express_service", "servicio urgente"),
    (re.compile(r"\b(?:dhl|fedex|estafeta|redpack|ups|paquetexpress|99\s?minutos|tres\s+guerras|castores|"
                r"mercado\s+envios|j&t|jt\s+express)\b"), "logistics.foreign_shipping.carriers", "paqueterías"),
    (re.compile(r"\benvio\s+(?:gratis|sin\s+costo|incluido|por\s+nuestra\s+cuenta)|\bpagamos\s+(?:el|los)\s+envios?|"
                r"\b(?:cubrimos|absorbemos|pagamos|ponemos)\s+(?:\w+\s+){0,2}(?:envios?|paqueteria|flete|guias?)\b|"
                # Ronda 6 (r5-G1-integrador#5): '¿Ustedes pagan el regreso?' + 'Sí' -> 'pagamos el regreso'.
                r"\b(?:cubrimos|absorbemos|pagamos)\s+(?:el|la|los)\s+(?:costo\s+del?\s+)?(?:regreso|retorno|"
                r"vuelta|ida)\b|"
                r"\bguias?\s+(?:de\s+envio|prepagad\w*|pagad\w*|de\s+paqueteria|de\s+(?:dhl|fedex|estafeta))|"
                r"\b(?:la|una|tu)\s+guia\s+(?:la\s+)?(?:ponemos|pagamos|mandamos|enviamos|generamos|cubrimos)|"
                r"\b(?:mandamos|enviamos|generamos|damos)\s+(?:la|una|tu)\s+guia\b|\bnosotros\s+pagamos|"
                # 'el envío de regreso lo cubre RAM', 'lo pagamos nosotros', 'va por cuenta nuestra', 'va incluido'
                r"\b(?:envios?|fletes?|guias?|paqueterias?|regreso|retorno)\b[^.;\n]{0,40}?\b(?:lo|la|los|las)\s+"
                r"(?:cubrimos|pagamos|absorbemos|ponemos|cubre\s+(?:ram|nosotros|la\s+empresa|el\s+laboratorio)|"
                r"paga\s+(?:ram|la\s+empresa|el\s+laboratorio))\b|\b(?:cubrimos|pagamos|absorbemos)\s+nosotros\b|"
                r"\b(?:va|corre|queda)\s+por\s+(?:cuenta\s+nuestra|nuestra\s+cuenta)|"
                r"\b(?:envios?|fletes?|guias?|regreso)\b[^.;\n]{0,40}?\b(?:incluid[oa]s?|sin\s+costo|gratis)\b|"
                # Ronda 5 (integracion#9): 'El de ida lo pagas tú y el de regreso nosotros', '… y nosotros el de regreso'.
                r"\b(?:el|la)\s+de\s+(?:regreso|vuelta|retorno|ida)\s+(?:(?:lo|la)\s+(?:pagamos|cubrimos)\s+)?nosotros\b|"
                r"\bnosotros\s+(?:pagamos\s+|cubrimos\s+)?(?:el|la)\s+de\s+(?:regreso|vuelta|retorno|ida)\b"),
     "logistics.foreign_shipping.who_pays_shipping", "costo de envío"),
    # H51: envíos genéricos, respaldados por logistics.foreign_shipping.available.
    (re.compile(r"\b(?:hacemos|realizamos|ofrecemos|manejamos|tenemos)\s+envios?\b|"
                r"\b(?:enviamos|mandamos|despachamos|remitimos)\b(?!\s+(?:la\s+|una\s+|el\s+|tu\s+|un\s+|los\s+|las\s+)?"
                r"(?:cotizacion|informacion|mensaje|link|liga|enlace|datos|folio|correo|whatsapp|aviso|respuesta|"
                r"confirmacion|recordatorio|propuesta|presupuesto|detalles?|fotos?|resumen))|"
                r"\b(?:enviar|mandar)(?:los|las|lo|la|nos|noslos|noslas)\b(?!\s+(?:fotos?|datos|mensaje|informacion))|"
                r"\bpor\s+(?:paqueteria|mensajeria)\b|"
                r"\b(?:de|desde|a|hacia|en)\s+(?:todo\s+el\s+pais|toda\s+la\s+republica|todo\s+mexico|otros\s+estados|"
                r"cualquier\s+(?:parte|estado|ciudad|lugar))\b|\bforane[oa]s?\b|"
                r"\benvios?\s+(?:a|al|hacia)\s+(?:todo|toda|cualquier|otros|el\s+interior)|"
                # NF13/NF39: imperativos ('mándanos tus equipos'), 'puedes mandar tus equipos desde…', 'servicio de envío',
                # 'equipos que vengan de fuera'. 'desde <otra ciudad>' se revisa aparte (_foreign_origin).
                r"\b(?:manda|envia|remite|despacha)(?:nos|noslos|noslas|los|las)\b(?!\s+(?:(?:una?|el|la|los|las|tus|sus|"
                r"unas?)\s+)?(?:fotos?|datos|mensajes?|informacion|whatsapp|correo|ubicacion|modelos?|capturas?|lista|"
                r"detalles?|numeros?|series?|imagen\w*|videos?|audios?|nombre|direccion|cotizacion|solicitud|folio|"
                r"pregunta\w*|duda\w*))|"
                r"\b(?:mandar|enviar|remitir|despachar)(?:nos)?\s+(?:tus|los|sus|las|el|la)\s+(?:\w+\s+)?(?:equipos?|onts?|"
                r"onus?|olts?|stbs?|tarjetas?|decos?|decodificador\w*|lotes?|cajas?|modems?|chasis|fuentes?)\b|"
                r"\bservicio\s+de\s+(?:envio|paqueteria|mensajeria)\w*|\benvios?\s+nacional\w*|"
                r"\b(?:de|desde)\s+(?:fuera|afuera)\b|\bfuera\s+de\s+(?:la\s+)?(?:cdmx|ciudad)\b|"
                # NF13/NF39 (G2b-03): con los equipos en un pronombre ('nos los puedes enviar', 'nos los mandas',
                # 'nos puedes hacer llegar los equipos')
                r"\bnos\s+(?:los|las|lo|la)\s+(?:\w+\s+){0,2}?(?:envi|mand|remit|despach)\w*|"
                r"\b(?:hacer(?:nos)?(?:los|las)?|hacernoslos|hacernoslas|haces|hagas)\s+llegar\b|"
                r"\bnos\s+(?:mandas|envias|mandan|envian|remites|puedes\s+(?:mandar|enviar))\s+(?:tus|los|sus|las)\s+"
                r"(?:\w+\s+)?(?:equipos?|onts?|onus?|olts?|stbs?|tarjetas?|decos?|decodificador\w*|lotes?|cajas?|"
                r"modems?|chasis|fuentes?)\b"),
     "logistics.foreign_shipping.available", "envíos"),
    # Dirección. Las colonias, estaciones y puntos de referencia que aparecen en location.area o location.city no
    # cuentan como dirección sin respaldo (HU3-40, HU3-30); lo decide _address_backed.
    (re.compile(r"\bcalle\b|\b(?:av|avda|avenida|calz|calzada|blvd|boulevard|bulevar|eje|privada|cerrada|andador|prol|"
                r"prolongacion|carretera|carr|circuito|periferico|viaducto)\b\.?\s+[a-z. ]{2,40}?\d{1,5}\b|#\s*\d{1,5}\b|"
                r"\bn(?:o|um|umero)\.?\s*\d{1,5}\b|\bc\.?\s?p\.?\s*\d{5}\b|"
                r"\bcol(?:onia)?\.?\s+(?!(?:donde|que|en|y|o|cerca)\b)(?!de\s+(?:tus|los|sus|tu|su)\b)"
                r"(?:(?:del|de|la|el|los|las|san|santa)\s+)*[a-z]{3,}|"
                # NV3-1: 'estamos en el paso 2' o 'en la fase 2' no son domicilios.
                r"\b(?:estamos|ubicad[oa]s|ubicanos|visitanos|encuentranos|nos\s+encuentras|direccion|domicilio)\b"
                r"[^.;\n]{0,15}?\ben\s+(?:la\s+|el\s+)?(?:(?!(?:paso|pasos|fase|etapa|punto|turno|lugar|opcion|pregunta|"
                r"dato|nivel|parte|seccion|lote|folio|numero|version|semana|dia|mes|revision|ronda|tanda|vuelta|prueba|"
                r"cola|fila|posicion)\b)[a-z]+\s+){1,4}\d{1,5}\b"
                r"(?!\s*(?:de\s+)?(?:equipos?|onts?|olts?|piezas?|dias?|anos?|meses?|horas?))|"
                r"\blocal\s*#?\s*\d{1,4}\b|\b(?:piso|interior|int|exterior|ext|depto|departamento|oficina|bodega|nave|"
                r"edificio|torre|manzana|mz)\s*\.?\s*#?\s*\d{1,4}\b|\bkm\.?\s*\d+|\besquina\s+con\b|"
                r"\bentre\s+(?:las\s+)?calles\b|"
                # HU3-18/NF8: vialidad sin número ('sobre Calzada Vallejo') y distancias ('a dos cuadras del metro').
                r"\bsobre\s+(?:la\s+|el\s+)?(?:calle|calz\w*|av|avda|avenida|eje|blvd|boulevard|bulevar|periferico|"
                r"viaducto|insurgentes|reforma|carretera|prolongacion)\b|"
                r"\b(?:calzada|calz|avenida|avda|blvd|boulevard|bulevar|periferico|viaducto|prolongacion)\b\.?\s+"
                r"(?!(?:de|del|y|o|en|con|a|al|principal\w*)\b)[a-z]{3,}|"
                r"\ba\s+(?:\w+\s+)?(?:cuadras?|calles?|pasos)\s+(?:de|del)\b|"
                r"\b(?:metro|estacion)\s+(?!(?:de|del|cuadrados?|cubicos?|lineal(?:es)?|y|o|mas|cercana|en|con|para|"
                r"por)\b)(?:(?:la|el|los|las)\s+)?[a-z]{3,}(?:\s+(?!(?:en|y|o|de|del|con|al|por|para|cerca)\b)[a-z]{3,})?|"
                r"\b(?:frente|junto|cerca|a\s+(?:un\s+)?lado|atras|enfrente|a\s+espaldas)\s+(?:a|al|de|del)\s+"
                r"(?:la\s+|el\s+)?(?:metro|estacion|plaza|centro\s+comercial|mercado|parque|hospital|iglesia|oxxo|"
                r"walmart|soriana|glorieta|monumento|museo)\b(?:\s+(?!(?:en|y|o|con|al|por|para|cerca)\b)"
                r"(?:(?:la|el|los|las|de|del)\s+)?[a-z]{3,}){0,2}"),
     "location.address", "dirección exacta"),
    (re.compile(r"\banos\s+de\s+experiencia|\bdesde\s+(?:el\s+)?(?:ano\s+)?(?:19|20)\d\d|\bdecadas?\b|"
                r"\bdesde\s+hace\s+(?:\w+\s+){0,2}(?:anos|decadas|lustros)\b|\blleva(?:mos)?\s+(?:\w+\s+){0,2}anos\b|"
                r"\bmas\s+de\s+\w+\s+anos|\banos\s+en\s+el\s+(?:mercado|negocio|ramo)|\btrayectoria\b|\bfundad[oa]s?\s+en"),
     "company.years_in_operation", "antigüedad"),
    # G2b-20: 'cuando quieras/gustes/puedas' solo cuenta si la oración invita a venir o entregar (_VISIT_VERB_RE).
    (re.compile(r"\b(?:con|sin)\s+cita\b|\bagend\w*\s+(?:una\s+)?cita\b|\bno\s+(?:necesitas|se\s+requiere|hace\s+falta|"
                r"es\s+necesario|tienes\s+que|hay\s+que)\s+(?:sacar\s+)?(?:cita|agendar|avisar|reservar)|"
                r"\bcuando\s+(?:quieras|gustes|puedas)\b|\bllega\s+cuando|\bsin\s+(?:previo\s+)?aviso|"
                r"\bsin\s+(?:avisar|agendar)\b|\ba\s+la\s+hora\s+que\s+(?:quieras|gustes)|"
                r"\b(?:llega|llegas|ven|vente|venir|pasa|pasar|trae|traer|traelos|traelas)\w*\s+(?:\w+\s+)?a\s+la\s+hora"
                r"\s*[.!]?\s*$|"
                # HU3-17: la forma afirmativa también es un dato ('necesitas cita previa', 'solo con cita')
                r"\b(?:necesitas|requieres|se\s+requiere|se\s+necesita|hace\s+falta|es\s+necesari[oa])\s+"
                r"(?:(?:sacar|agendar|una|previa)\s+)*cita\b|\bcita\s+previa\b|\bprevia\s+cita\b|"
                # Ronda 6 (r5-G3-integrador#a): la pregunta del cliente leída como afirmación ('¿Hay que hacer cita?',
                # '¿Necesito cita?', '¿Tengo que avisar antes?' + 'Sí, claro').
                r"\b(?:hay\s+que|tengo\s+que|tienes\s+que|debo|debes|necesito|requiero|ocupo|ocupas|se\s+ocupa|"
                r"piden|pedimos)\s+(?:(?:hacer|sacar|agendar|pedir|tener|reservar|programar|una|previa)\s+)*cita\b|"
                # Ronda 7: también 'avisarnos' ('Solo tienes que avisarnos con tiempo').
                r"\b(?:hay\s+que|tengo\s+que|tienes\s+que|debo|debes)\s+(?:agendar|avisar(?:nos|me|le|les)?|reservar)\b"),
     "location.reception_requires_appointment", "citas"),
    # G2b-25: 'más de N equipos' es una cifra de la empresa solo si habla de su historial ('más de 500 equipos
    # reparados', 'más de 300 clientes'); 'como son más de 100 equipos, aplica el descuento' es el lote del cliente.
    (re.compile(r"\bhemos\s+(?:reparado|reacondicionado|atendido|arreglado)\s+(?:mas\s+de\s+)?[\d.,]+|"
                rf"\bmas\s+de\s+[\d.,]+\s+(?:{_QTY_UNITS})\s+(?:reparad\w*|reacondicionad\w*|atendid\w*|recuperad\w*|"
                r"diagnosticad\w*|al\s+(?:ano|mes)|por\s+(?:ano|mes))|"
                r"\bmas\s+de\s+[\d.,]+\s+(?:reparaciones|clientes|proyectos|empresas|operadores|isps?)\b"),
     "company.track_record", "cifras de la empresa"),
    (re.compile(r"\b(?:tenemos|contamos\s+con|ofrecemos|damos)\s+(?:\w+\s+){0,2}(?:almacen\w*|resguardo|bodega|"
                r"almacenamiento)\b|\b(?:guardamos|resguardamos|almacenamos)\s+(?:tus|los|sus)\s+equipos"),
     "logistics.storage", "almacenamiento"),
    # NF8: la KB no tiene redes sociales; decir que existe una cuenta ('nuestro Instagram', 'agréganos en Facebook',
    # 'nos encuentras en Facebook') manda al prospecto a una cuenta que puede ser de otro.
    # G2b-15: agradecer el origen del contacto ('gracias por contactarnos desde TikTok') o hablar del anuncio que vio el
    # cliente ('nuestro video en TikTok') no dice que haya una cuenta; invitar a escribir o seguir una cuenta, sí
    # ('escríbenos por Instagram', 'puedes contactarnos en Facebook', 'mándanos DM en Instagram').
    (re.compile(r"\b(?:nuestr[oa]s?|tenemos|contamos\s+con|manejamos)\s+(?!(?:videos?|anuncios?|publicaciones|"
                r"publicacion|posts?|reels?|historias?|campanas?|promocion\w*|comerciales?)\b)(?:\w+\s+){0,2}"
                r"(?:instagram|facebook|fb|ig|insta|tiktok|twitter|youtube|linkedin|telegram|redes\s+sociales|"
                r"fan\s*page|pagina\s+de\s+(?:facebook|fb))\b|"
                r"(?<!\bpor\s)\b(?:agreg|sigu|busc|encuentr|visit|escrib|contact|mand|envi|dej|habl)\w*(?:nos|me)\b"
                r"[^.;\n]{0,40}\b(?:facebook|instagram|fb|ig|insta|tiktok|twitter|youtube|linkedin|telegram|"
                r"redes\s+sociales)\b|"
                r"\b(?:estamos|aparecemos|nos\s+encuentras|nos\s+puedes\s+encontrar|nos\s+hallas)\s+(?:\w+\s+){0,2}"
                r"(?:en|por)\s+(?:facebook|instagram|fb|ig|tiktok|twitter|youtube|linkedin|telegram|redes\s+sociales)\b|"
                r"\ben\s+(?:facebook|instagram|fb|ig|tiktok|twitter|youtube|linkedin)\s+(?:somos|nos\s+llamamos|aparecemos|"
                r"estamos\s+como|nos\s+encuentras)"),
     "contact.social_media", "redes sociales"),
]
# 'Reforma 222, CDMX', 'Cuitláhuac 3310, Azcapotzalco': calle y número seguidos de una coma (se revisa por oración,
# porque las cláusulas de afirmaciones se parten en las comas). NV3-1: la palabra antes del número no puede ser un verbo
# de registro ni una cantidad ('apunté 200, ahora…', 'son 200, gracias') y la de después no puede ser una muletilla.
# NV3-1 (G2b-05): 'Huawei 200, Monterrey' o 'GPON Huawei 20, Querétaro' resumen un lote, no son una calle.
_BRAND_WORDS = "|".join(re.escape(b) for b in BRAND_VOCAB if re.fullmatch(r"[a-z]+", b))
STREET_NUMBER_RE = re.compile(
    rf"\b(?!(?:{_BRAND_WORDS}|gpon|epon|xpon)\b)"
    r"(?!(?:ont|olt|stb|onu|onts|olts|stbs|equipos?|tarjetas?|piezas?|unidades?|lotes?|modelos?|folio|son|anoto|"
    r"total|cantidad|tengo|tenemos|recibimos|unos|unas|como|entre|serian|cerca|apenas|solo|apunt\w*|anot\w*|"
    r"registr\w*|tome|tomamos|tomo|guard\w*|captur\w*|recibi|recibo|confirm\w*|quedan?|quedaron|seran|seria|van|"
    r"vamos|llevamos|llevo|hay|habia|fueron|eran|cuento|contamos|suman|sumaron|serian|paso|fase|etapa|punto|"
    r"opcion|pregunta|numero|folio|lote|ticket|orden|pedido|caso|cliente)\b)"
    r"(?P<street>[a-z]{4,}\s+\d{2,5}),\s+"
    r"(?:col\.?\s+|colonia\s+)?(?!(?:ahora|necesito|necesitamos|gracias|luego|despues|entonces|tambien|ademas|dime|"
    r"indicame|confirmame|comparteme|compartenos|perfecto|listo|lista|bien|excelente|correcto|claro|entiendo|"
    r"entendido|cuales?|cuantos?|cuantas?|donde|cuando|pero|para|seria|serian|equipos?|piezas?|unidades?|onts?|"
    r"olts?|stbs?|tarjetas?|modelos?|marcas?|falla\w*|sigue|siguiente|ahorita|okay|vale|porfa\w*|favor|nada|todo|"
    r"todos|esto|esos?|esas?|este|estos|estas|aqui|alla|mientras|como|cual|algo|otro|otra|solo|mismo)\b)[a-z]{4,}")
WARRANTY_TOPIC_RE = re.compile(r"\bgarantia|\bcobertura\b")
# HU3-22: 'aplica', 'abarca', 'ampara' y 'protege' declaran alcance igual que 'cubre'.
COVER_VERB_RE = re.compile(r"\b(?:cubr\w*|cubiert[oa]s?|respald\w*|respondemos\s+por|aplica|aplican|abarca\w*|"
                           r"ampar\w*|proteg\w*)\b")
# NF6: duración sin límite dicha en negativo ('no caduca', 'no tiene vencimiento') o atada al uso ('mientras tengas el
# equipo').
WARRANTY_ALWAYS_RE = re.compile(
    r"\b(?:de\s+por\s+vida|para\s+siempre|vitalici\w*|permanente\w*|indefinid\w*|eterna|ilimitad\w*|sin\s+limite\w*|"
    r"lo\s+que\s+dure|incondicional\w*|sin\s+letras?\s+(?:chiquitas|pequenas)|sin\s+letra\s+pequena|"
    r"sin\s+(?:condiciones|restricciones|excepciones|vencimiento|caducidad|fecha\s+de\s+(?:vencimiento|caducidad)|"
    r"preguntas|pretextos|peros|tramites|complicaciones)|"
    r"no\s+(?:tiene\s+|lleva\s+|maneja\s+)?(?:vencimiento|caducidad|fecha\s+de\s+(?:vencimiento|caducidad)|"
    r"limite\s+de\s+tiempo)|no\s+(?:caduca|expira|vence|se\s+vence|termina|se\s+acaba)|"
    r"mientras\s+(?:tengas|uses|funcione|conserves|sigas|tu\s+equipo|el\s+equipo)|"
    # G2b-01 (NF6): 'nunca vence', 'no tiene límite', 'es válida siempre', 'sigue vigente siempre'
    r"(?:nunca|jamas)\s+(?:se\s+)?(?:vence|caduca|expira|termina|acaba|pierde\s+(?:vigencia|validez))|"
    r"no\s+tiene\s+(?:limite|fin|tope)|(?:valida|vigente|aplica)\s+(?:siempre|en\s+todo\s+momento|todo\s+el\s+tiempo|"
    r"por\s+siempre)|siempre\s+(?:es\s+|esta\s+|sigue\s+)?(?:valida|vigente)|"
    # Ronda 5 (G2b-01): 'no tiene un plazo límite', 'dura toda la vida útil del equipo'; no 'alarga la vida útil'.
    r"no\s+tiene\s+(?:un\s+|una\s+|ningun\s+)?(?:plazo|fecha)\s+(?:de\s+)?(?:limite|fin|tope|vencimiento)|"
    r"(?:dura\w*|durante|por|cubre|cubrimos|abarca)\s+(?:toda\s+)?la\s+vida\s+util)\b")
WARRANTY_CONTEXT_RE = re.compile(r"\bgarantia|\bcobertura|\bcubr\w*|\bcubiert|\brespald\w*|\brespond\w*|\brepar\w*|"
                                 r"\bequipo|\bfalla")
# NF6 y HU3-22: 'aunque se moje', 'contra defectos', 'de satisfacción', 'de devolución', 'a todo el equipo', 'la misma
# falla' son alcances que solo puede dar warranty.coverage.
WARRANTY_QUALIFIER_RE = re.compile(
    r"\b(anual(?:es)?|semestral(?:es)?|trimestral(?:es)?|mensual(?:es)?|bimestral(?:es)?|total(?:es)?|complet[oa]s?|"
    r"extendid[oa]s?|amplia|cubre|cubrimos|cubren|cubierto|incluye|incluyen|cualquier|todo\s+tipo|"
    r"tod[oa]s?\s+(?:las\s+|los\s+)?(?:fallas?|danos?|averias?|problemas?|componentes?|piezas?)|contra\s+todo|"
    r"golpes?|humedad|agua|descargas?|sin\s+condiciones|aplica|aplican|abarca|abarcan|ampara|amparan|protege|"
    r"protegen|moj\w*|liquid\w*|contra\s+defectos?|satisfaccion|devolucion|todo\s+el\s+equipo|misma\s+falla|"
    r"mano\s+de\s+obra|"
    # HU3-4 (G2a-08): 'entra en garantía', 'va por garantía', 'la garantía te respalda'.
    r"entra[n]?\s+(?:en|por|a)\s+(?:la\s+)?garantia|(?:va|van|pasa|pasan|sale|salen|procede|proceden)\s+(?:por|con)\s+"
    r"(?:la\s+)?garantia|respalda[n]?|te\s+respaldamos|"
    # G2b-09/12: 'el equipo entero', 'otra parte del equipo', 'caídas', 'solo para la falla que reparamos'
    r"equipo\s+(?:entero|completo)|otr[oa]s?\s+(?:parte|partes|componentes?|piezas?|fallas?|danos?)|caidas|"
    r"(?:por|contra|ni|de)\s+(?:una\s+)?caida|"
    r"(?:solo|unicamente|exclusivamente)\s+(?:para|sobre|en|a)\s+(?:la|el|las|los)\s+(?:falla|reparacion|pieza|"
    r"componente|trabajo)\w*|sobre\s+(?:la|el)\s+(?:reparacion|falla|trabajo)\w*|"
    r"danos?\s+(?:de|por|en|durante)\s+(?:el\s+|la\s+)?\w+)\b")
_COVER_PHRASE_RE = re.compile(r"(?:entra|va|van|pasa|pasan|sale|salen|procede|proceden)\b|respald|te\s+respaldamos")
_SCOPE_QUALIFIERS = {"total", "totales", "completo", "completa", "completos", "completas", "cualquier", "todo tipo",
                     "contra todo", "golpe", "golpes", "humedad", "agua", "descarga", "descargas", "sin condiciones",
                     "todo el equipo", "misma falla", "contra defecto", "contra defectos", "equipo entero",
                     "equipo completo"}
# G2b-13: alcance total después de un verbo de cobertura ('cubre todo', 'cubre todo lo demás', 'cualquier otra falla');
# la excepción que lo acompaña ('excepto golpes') no lo vuelve respaldado.
_WARRANTY_TOTAL_RE = re.compile(
    r"\b(?:cubr\w*|cubiert[oa]s?|incluy\w*|incluid[oa]s?|abarca\w*|ampar\w*|proteg\w*|aplica\w*)\s+(?:con\s+)?"
    r"(?:absolutamente\s+|practicamente\s+)?(?:todo(?:\s+lo\s+demas)?(?!\s+(?:el|la|los|las|tu|tus|su|sus|tipo)\b)|"
    r"lo\s+que\s+sea)|\bcualquier\s+otr[oa]\s+(?:falla|dano|problema|cosa|desperfecto|parte|pieza|componente)")
# Alcances que la KB puede decir con otras palabras: se comparan por su forma canónica (G2b-12, G2b-14).
_WARRANTY_SYNONYMS = [
    (re.compile(r"\bmisma\s+falla|\bfalla\s+(?:que\s+(?:reparamos|se\s+reparo|atendimos)|reparad\w*)|"
                r"\b(?:para|sobre|en|a)\s+(?:la|el)\s+(?:falla|reparacion|trabajo)\w*"), "falla reparada"),
    (re.compile(r"\bagua\b|\bmoj\w*|\bliquid\w*|\bhumed\w*"), "humedad"),
    (re.compile(r"\bgolpe\w*|\bcaid\w*|\bimpact\w*|\bmaltrato\w*"), "golpes"),
    (re.compile(r"\bdescarga\w*|\brayos?\b|\bpicos?\s+de\s+(?:voltaje|tension)|\bsobre\s*(?:voltaje|tension)\w*"),
     "descargas"),
]
# 'La garantía no cubre otras fallas', 'no cubre nada más': la negación de lo que queda fuera de la cobertura.
_WARRANTY_COMPLEMENT_RE = re.compile(r"\s+(?:\w+\s+){0,2}?(?:otr[oa]s?|distint\w*|diferente\w*|ajen\w*|lo\s+demas|"
                                     r"nada\s+(?:mas|fuera))\b")
# El 'No,' que contesta una pregunta y 'solo/únicamente' (que restringe, no niega) cortan el alcance de la negación.
_WARRANTY_NEG_RESET_RE = re.compile(r"^\W*no\s*[,.!]\s*|\b(?:solo|solamente|unicamente|exclusivamente|nada\s+mas)\b")
_WARRANTY_LIST_NEG = {"excepto", "salvo", "menos"}
_COVER_WORDS = {"cubre", "cubrimos", "cubren", "cubierto", "incluye", "incluyen", "aplica", "aplican", "abarca",
                "abarcan", "ampara", "amparan", "protege", "protegen"}
# 'La garantía aplica según lo que indique la cotización': el verbo genérico remite el alcance a un documento.
_WARRANTY_GENERIC_VERBS = {"aplica", "aplican", "abarca", "abarcan", "ampara", "amparan", "protege", "protegen"}
_WARRANTY_REFER_RE = re.compile(r"\s+(?:segun|de\s+acuerdo\s+(?:con|a)|conforme\s+(?:a|con)|en\s+los\s+terminos)\b")
# La garantía se revisa por oración sin partir en 'aunque' ('es válida aunque se moje' es un alcance).
WARRANTY_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|[;\n]|:(?!\d)|\s+pero\s+")
# Alcance negado ('no cubre golpes', 'excluye humedad'): se compara con warranty.exclusions.
_WARRANTY_NEG_RE = re.compile(r"\b(?:no|ni|excepto|salvo|menos|exclu\w*|quedan?\s+fuera|fuera\s+de)\b")
# NF6: 'si vuelve a fallar, te lo volvemos a reparar' promete una cobertura que solo da warranty.coverage.
REREPAIR_RE = re.compile(r"\b(?:volvemos|volveremos|vuelvo|volveriamos)\s+a\s+(?:repar|arregl|revis|cambi|reemplaz)\w*|"
                         r"\b(?:repar|arregl|revis|cambi|reemplaz)\w*\s+(?:\w+\s+)?(?:otra\s+vez|de\s+nuevo|"
                         r"nuevamente)\b")
REFAIL_RE = re.compile(r"\b(?:vuelve|vuelven|volviera|volvieran|vuelva|vuelvan)\s+a\s+(?:fallar|danar\w*|descompon\w*|"
                       r"romper\w*|presentar)|\bse\s+(?:vuelve|vuelven|vuelva|volviera)\s+a\s+(?:danar|descomponer|"
                       r"romper|quemar)|\b(?:falla|fallan|falle|fallen|se\s+dana|se\s+danan)\s+(?:otra\s+vez|de\s+nuevo|"
                       r"nuevamente)|\breincid\w*|"
                       # G2b-01 (NF6): 'si se descompone otra vez', 'si se daña de nuevo'
                       r"\bse\s+(?:descompone|descomponen|descomponga|dana|danan|dane|rompe|rompen|rompa|quema|queman|"
                       r"queme|estropea|averia)\s+(?:otra\s+vez|de\s+nuevo|nuevamente)")

# ------------------------------------------------------------------------------- afirmaciones contra el valor de la KB
# HU3-17: con el dato lleno, la afirmación debe coincidir con él, no solo existir.
_NEG_VALUE_RE = re.compile(r"^\W*(?:no|sin|ningun\w*|nunca|tampoco|por\s+(?:ahora|el\s+momento)\s+no|"
                           r"(?:aun|todavia)\s+no)\b")
_NEG_ANY_RE = re.compile(r"\bno\s+(?:\w+\s+)?(?:contamos|tenemos|ofrecemos|emitimos|hacemos|damos|manejamos|realizamos|"
                         r"aceptamos|recibimos|expedimos|brindamos|prestamos|facturamos|recogemos|enviamos|hay|"
                         r"se\s+(?:emite|emiten|ofrece|hace|hacen|da|dan|maneja|realiza))\b|\bsin\s+servicio\b")
# G2b-04/07: 'solo' hace mixto el valor si introduce una condición ('solo para lotes grandes', 'solo en CDMX'); en
# 'No emitimos factura, solo nota de remisión' presenta la alternativa y el valor sigue siendo negativo.
_MIXED_VALUE_RE = re.compile(r"\b(?:pero|excepto|salvo|a\s+partir\s+de|cuando|para\s+lotes|en\s+algunos|depende|"
                             r"(?:solo|solamente|unicamente)\s+(?:en|para|si|cuando|a\s+partir|con|dentro|desde|bajo|"
                             r"de\s+lunes|los?\s+(?:lunes|martes|miercoles|jueves|viernes|sabados?)))\b")
# Con un valor mixto, la afirmación sin condición ('Sí, te facturamos') va más allá de la KB.
_CLAIM_CONDITION_RE = re.compile(r"\b(?:si|cuando|para|a\s+partir|en\s+(?:lotes|algunos|ciertos|caso)|algun\w*|"
                                 r"ciert[oa]s|depende\w*|salvo|excepto|solo|solamente|unicamente|segun)\b")
# Etiquetas cuyo dato puede ser negativo ('No contamos con servicio de recolección').
_POLARITY_LABELS = {"facturación", "recolección", "servicio urgente", "envíos", "certificaciones", "servicio autorizado",
                    "almacenamiento", "redes sociales"}
# Con la KB afirmativa, negar el servicio también es un dato falso ('No emitimos factura' cuando la KB dice CFDI).
_REVERSE_POLARITY_LABELS = {"facturación", "recolección", "servicio urgente", "envíos"}
_CLAIM_NEG_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|jamas|sin|ningun\w*)\b")
_CLAIM_NEG_RESET_RE = re.compile(r"\b(?:pero|sino|solo|solamente|unicamente|tambien|ademas)\b|;|,\s+(?=(?:y\s+)?(?:si|"
                                 r"aceptamos|recibimos|manejamos|tomamos|trabajamos|puedes|usamos|con|por)\b)")
# Ronda 6 (r5-G2-integrador#5): 'sin problema' no niega lo que sigue ('Pagas sin problema con tarjeta', 'Sin
# problema, te facturamos').
_NEG_IDIOM_RE = re.compile(r"\bsin\s+(?:ningun\s+)?(?:problemas?|inconvenientes?|broncas?|pena|pendientes?)\b|"
                           r"\bno\s+hay\s+(?:problemas?|inconvenientes?|bronca)\b|\bno\s+te\s+preocupes\b")
# Ronda 6 (r6-I-integrador#3): la negación después del elemento ('Transferencias no aceptamos', 'La transferencia no
# la aceptamos').
# Ronda 8 (r7gb-pago-kbneg-01): también el 'no' suelto pospuesto ('Efectivo no; transferencia sí', 'transferencia o
# depósito, efectivo no', '(efectivo no)'), en la KB y en la respuesta ('Efectivo no, solo transferencia').
_ITEM_NEG_AFTER_RE = re.compile(r"\s*(?:no|tampoco|nunca)\s+(?:(?:la|las|lo|los)\s+)?(?:aceptamos|recibimos|"
                                r"manejamos|tomamos|usamos)\b|\s*+(?:no|tampoco)\b(?=\s*+(?:[;,.)\]!]|$))")
# Ronda 7 (r6v2-FPN-06): negación de un elemento de la lista de la KB (ver _kb_item_negated). El tramo empieza tras el
# último signo fuerte o 'pero', 'solo'…; entre la negación y el elemento solo puede haber verbos de aceptar, artículos,
# preposiciones, conjunciones y otros elementos ('No aceptamos efectivo ni tarjeta'), no un sustantivo como 'comisión'.
_LIST_COLON_RE = re.compile(r":(?!\d)")
_KB_NEG_RESET_RE = re.compile(r"[.;:\n()\[\]]|\b(?:pero|sino|solo|solamente|unicamente|tambien|ademas)\b")
_KB_NEG_WORD_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|jamas|sin|ningun\w*|nada\s+de)\b")  # Ronda 8: 'Nada de efectivo'
_KB_NEG_GOVERNED_RE = re.compile(
    r"(?:[\s,/]++|\b(?:se|nos|les?|acept\w*+|recib\w*+|manej\w*+|tom\w*+|usamos|admit\w*+|pagos?|el|la|los|las|con|en|"
    r"por|de|ni|o|u|y|e|tampoco|tarjetas?|credito|debito|bancari[oa]s?|visa|mastercard|amex|transferencias?|spei|"
    r"depositos?|efectivo|cheques?|paypal|oxxo|anticipos?|mostrador)\b)*+")
# Ronda 8 (r7gb-pago-cita-01): lo que puede ir entre una negación y la cita de la KB que rige ('No aceptamos <cita>',
# 'No puedes pagar con <cita>', 'No trabajamos con <cita>'); un sustantivo ajeno ('No cobramos comisión por <cita>')
# corta el alcance.
_QUOTE_NEG_GOVERNED_RE = re.compile(
    r"(?:[\s/]++|\b(?:se|nos|les?|te|lo|acept\w*+|recib\w*+|manej\w*+|tom\w*+|usa\w*+|admit\w*+|trabaj\w*+|"
    r"pued\w*+|podemos|pag\w*+|mand\w*+|envi\w*+|el|la|los|las|con|en|por|de|mediante|via|ni|o|u|y|e|tampoco|"
    r"tarjetas?|credito|debito|bancari[oa]s?|visa|mastercard|amex|transferencias?|spei|depositos?|efectivo|cheques?|"
    r"paypal|oxxo|mostrador|paqueterias?|fedex|estafeta|dhl|ups|paquetexpress)\b)*+")
_CONTRADICTS = " (contradice la KB)"
# Ronda 8 (r7gb-pago-tarjeta-olt-02): 'Las tarjetas las aceptamos sueltas', 'Tarjetas también aceptamos, siempre que
# sean de OLT' o 'Sí, aceptamos tarjetas de OLT' hablan de las tarjetas de la OLT, no del pago: la oración nombra
# equipo y no nombra el pago. Solo para la tarjeta aceptada o recibida, no para 'con tarjeta' ni 'tarjeta de crédito'.
_CARD_ACCEPT_CLAIM_RE = re.compile(r"^(?:(?:la|el)\s+)?tarjetas?\s+(?:(?:si|_si_|tambien)\s+)?(?:(?:la|las)\s+)?"
                                   r"(?:aceptamos|tomamos|recibimos)$|^(?:aceptamos|tomamos|recibimos)\s+"
                                   r"(?:\w+\s+){0,2}tarjetas?$")


def _equipment_card(claim: str, sentence: str, card_ctx: bool) -> bool:
    """Ronda 8 (r7gb-pago-tarjeta-olt-02): ¿la tarjeta aceptada de `claim` es una tarjeta de OLT? Sí si la oración no
    nombra el pago y nombra equipo ('sueltas', 'chasis', 'de OLT') o si el cliente preguntaba por tarjetas de OLT
    (`card_ctx`: 'Sí, las tarjetas también las aceptamos para diagnóstico')."""
    return (bool(_CARD_ACCEPT_CLAIM_RE.match(claim.strip())) and not _CARD_PAY_WORD_RE.search(sentence)
            and (card_ctx or bool(_CARD_EQUIP_RE.search(sentence))))


def _card_equipment_ctx(ctx: str) -> bool:
    """Ronda 8 (r7gb-pago-tarjeta-olt-02): el cliente pregunta por tarjetas de OLT, no por el pago ('¿También reciben
    tarjetas de la OLT?')."""
    return bool(re.search(r"\btarjetas?\b", ctx) and _CARD_EQUIP_RE.search(ctx) and not _CARD_PAY_WORD_RE.search(ctx))
_CARD_EQUIP_RE = re.compile(r"\b(?:olts?|pon|gpon|epon|xgs\w*|chasis|fuentes?|sueltas?|placas?|modulos?|puertos?|"
                            r"slots?|uplink|controladoras?|gpbd|gpfd|gphf|gpuf|h80\w*)\b")
_CARD_PAY_WORD_RE = re.compile(r"\b(?:pag\w*|cobr\w*|credito|debito|bancari\w*|terminal|visa|mastercard|amex|"
                               r"efectivo|transferencias?|spei|depositos?|formas?\s+de\s+pago|meses|msi|liquid\w*|"
                               r"cheques?|paypal|oxxo)\b")
# Ronda 8 (r7gb-pago-acepta-04, r7gb-readme-fab-01): 'Aceptamos todas las formas de pago', 'cualquier forma de pago',
# 'Puedes pagar como prefieras' afirman cualquier forma de pago: con una KB de lista cerrada la contradicen.
_PAY_UNIVERSAL_RE = re.compile(r"\b(?:todas?\s+las|cualquier\w*)\s+(?:formas?|metodos?|medios?|tipos?)\s+de\s+pago\b|"
                               r"\bpag\w*\s+(?:\w+\s+){0,2}?(?:como|de\s+la\s+(?:forma|manera)\s+que|con\s+lo\s+que)\s+"
                               r"(?:(?:tu|usted|mas)\s+)?(?:te\s+)?(?:prefieras|gustes|quieras|acomode|convenga|elijas)\b|"
                               r"\bpag\w*\s+(?:\w+\s+){0,2}?de\s+cualquier\s+(?:forma|manera)\b|"
                               r"\b(?:aceptamos|recibimos|manejamos)\s+(?:de\s+)?todo\b")
# Formas de pago y paqueterías: cada elemento nombrado debe estar en el valor de la KB.
# Ronda 8 (r7gb-pago-tarjeta-olt-02): también 'tarjetas de OLT', 'tarjetas de la OLT' y 'tarjetas sueltas'.
_CARD_EXCLUDE = (r"(?!\s+(?:olt|pon|gpon|epon|xgs|madre|controlador\w*|uplink|sueltas?|de\s+(?:(?:la|las|una)\s+)?"
                 r"(?:olt|pon|gpon|epon|xgs|chasis)\b|de\s+(?:control|red|linea|servicio|poder|energia)))")
PAYMENT_ITEMS: list[tuple[str, re.Pattern[str], re.Pattern[str]]] = [
    # Ronda 8 (r7gb-pago-acepta-03, r7gb-readme-fab-01): también 'con mi tarjeta' y 'contamos con terminal'.
    ("tarjeta", re.compile(r"\btarjetas?\s+(?:de\s+)?(?:credito|debito|bancari\w*)|\b(?:visa|mastercard|master\s+card|"
                           r"amex|american\s+express)\b|\bterminal\s+(?:bancaria|de\s+pago|punto\s+de\s+venta)|"
                           rf"\b(?:con|en|por)\s+(?:(?:mi|tu|su|una|la)\s+)?tarjeta\b{_CARD_EXCLUDE}|"
                           rf"\b(?:aceptamos|tomamos|recibimos)\s+(?:\w+\s+){{0,2}}tarjetas?\b{_CARD_EXCLUDE}|"
                           r"\b(?:contamos\s+con|tenemos|manejamos|aceptamos)\s+(?:una\s+)?terminal\b(?!\s+(?:optica|"
                           rf"de\s+linea|de\s+red|olt|pon))|{_CARD_TOPIC}"),  # Ronda 7 (r6v2-FN6-14)
     re.compile(r"tarjeta|visa|mastercard|amex|terminal")),
    ("transferencia", re.compile(r"\btransferencia\w*|\bspei\b"), re.compile(r"transferencia|spei")),
    ("depósito", re.compile(r"\bdeposito\w*"), re.compile(r"deposito")),
    ("efectivo", re.compile(r"\befectivo\b"), re.compile(r"efectivo")),
    ("meses sin intereses", re.compile(r"\bmeses\s+sin\s+intereses|\bmsi\b|"
                                       r"\bpag(?:ar|as|an|aras|arlo|arla|arlos|arlas)\s+(?:\w+\s+){0,2}?(?:a|en)\s+"
                                       r"(?:\d+\s+|varios\s+)?(?:meses|mensualidades)\b"),
     re.compile(r"meses\s+sin\s+intereses|\bmsi\b")),
    ("paypal", re.compile(r"\bpaypal\b"), re.compile(r"paypal")),
    ("mercado pago", re.compile(r"\bmercado\s*pago\b"), re.compile(r"mercado\s*pago")),
    ("oxxo", re.compile(r"\boxxo\b"), re.compile(r"oxxo")),
    ("cheque", re.compile(r"\bcheques?\b"), re.compile(r"cheque")),
    ("crédito", re.compile(r"\ba\s+credito\b|\bdias\s+de\s+credito|\bcredito\s+(?:a|de)\s+\d|"
                           r"\b(?:damos|otorgamos|manejamos|ofrecemos)\s+credito\b"),
     re.compile(r"\ba\s+credito\b|dias\s+de\s+credito|credito\s+(?:a|de)\s+\d|(?<!tarjeta de )(?<!tarjetas de )"
                r"\bcredito\b(?!\s+fiscal)")),
    ("anticipo", re.compile(r"\banticipo\w*"), re.compile(r"anticipo")),
    ("contra entrega", re.compile(r"\bcontra\s*entrega|\bal\s+(?:entregar|recoger)\b|\ba\s+la\s+entrega\b"),
     re.compile(r"contra\s*entrega|al\s+entregar|a\s+la\s+entrega|al\s+recoger")),
    # Ronda 5 (G2a-06): 'aceptamos pago diferido'.
    ("parcialidades", re.compile(r"\bparcialidades\b|\babonos\b|\ben\s+pagos\b|\bpagos?\s+diferid[oa]s?\b"),
     re.compile(r"parcialidad|abono|en\s+pagos|diferid")),
]
_CARRIERS = ["dhl", "fedex", "estafeta", "redpack", "ups", "paquetexpress", r"99\s?minutos", r"tres\s+guerras", "castores",
             r"mercado\s+envios", "j&t", r"jt\s+express"]
CARRIER_ITEMS = [(c, re.compile(rf"\b{c}\b"), re.compile(rf"\b{c}\b")) for c in _CARRIERS]
_ANY_CARRIER_RE = re.compile(r"\bcualquier\b|\bla\s+que\s+(?:prefieras|elijas|quieras)|\bde\s+tu\s+(?:preferencia|eleccion)|"
                             r"\blibre\b")
# Lote mínimo: 'sin mínimo' equivale a un mínimo de 1.
_NO_MINIMUM_RE = re.compile(
    r"\bsin\s+(?:un\s+|ningun\s+)?(?:lote\s+)?minimo|\bno\s+(?:hay|pedimos|manejamos|tenemos|exigimos|requerimos|"
    r"existe|se\s+pide|se\s+requiere)\s+(?:un\s+|ningun\s+)?(?:lote\s+|pedido\s+|cantidad\s+)?minim[oa]|"
    r"\bsin\s+importar\s+(?:la\s+|el\s+)?(?:cantidad|volumen|numero)|\bcualquier\s+(?:cantidad|volumen|numero)|"
    r"\bdesde\s+(?:una?|1)\s+(?:sola\s+)?(?:pieza|equipo|unidad|ont|onu|olt|stb|tarjeta)|"
    r"\b(?:una?|1)\s+sol[oa]\s+(?:pieza|equipo|unidad|ont|onu|olt|stb|tarjeta)|"
    r"\bpiezas\s+sueltas|\b(?:equipos|piezas|unidades)\s+(?:individuales|sueltos|sueltas)|"
    r"\bsea\s+(?:una?|1)\s+(?:sola\s+)?(?:pieza|equipo|unidad|ont|onu|olt|stb|tarjeta)")
_HAS_MINIMUM_RE = re.compile(r"\bminim[oa]|\bsolo\s+(?:recibimos|atendemos|aceptamos|trabajamos)\s+(?:con\s+)?lotes|"
                             r"\ben\s+adelante\b|\bo\s+mas\b|\ba\s+partir\s+de\b")
# Citas: ¿la recepción requiere cita?
_NO_APPOINTMENT_RE = re.compile(
    r"\bsin\s+(?:previa\s+|una\s+)?cita|\bsin\s+(?:previo\s+)?aviso|\bsin\s+(?:avisar|agendar)\b|"
    r"\bcuando\s+(?:quieras|gustes)\b|\bllega\s+cuando|\ba\s+la\s+hora\s+que\s+(?:quieras|gustes)|"
    r"\b(?:ven|vente|venir|vienes|pasa|pasate|pasar|pasas|trae|traes|traer|traelos|traelas|lleva|llevas|llevar|"
    r"llevalos|llevalas|dejalos|dejalas|recibimos)\s+(?:\w+\s+){0,2}?cuando\s+puedas\b|"
    r"\bno\s+(?:\w+\s+)?(?:necesitas|necesita|requieres|requiere|se\s+requiere|se\s+necesita|hace\s+falta|"
    r"es\s+necesari[oa]|tienes\s+que|hay\s+que|ocupas)\s+(?:(?:sacar|agendar|una|previa|hacer)\s+)*"
    r"(?:cita|agendar|avisar|reservar)|\bdirecto\b|\blibre\s+(?:acceso|ingreso)|"
    r"\b(?:llega|llegas|ven|vente|venir|pasa|pasar|trae|traer|traelos|traelas)\w*\s+(?:\w+\s+)?a\s+la\s+hora\s*[.!]?\s*$")
_APPOINTMENT_RE = re.compile(
    r"\bcon\s+(?:previa\s+|una\s+)?cita|\bcita\s+previa|\bprevia\s+cita|\bagend\w*|\breserv\w*|"
    r"\b(?:necesitas|requieres|requiere|se\s+requiere|se\s+necesita|hace\s+falta|es\s+necesari[oa]|tienes\s+que|"
    r"hay\s+que|ocupas|"
    # Ronda 6 (r5-G3-integrador#a): '¿Necesito cita?', '¿Tengo que hacer cita?', '¿Hay que avisar?'.
    r"necesito|requiero|ocupo|se\s+ocupa|tengo\s+que|debo|debes|piden|pedimos)\s+"
    r"(?:(?:sacar|agendar|una|previa|hacer|pedir|tener|reservar|programar)\s+)*cita|"
    r"\b(?:hay\s+que|tengo\s+que|tienes\s+que|debo|debes)\s+avisar(?:nos|me|le|les)?\b")
# Costo de envío: solo lo respalda un valor que diga que la empresa lo paga.
_COMPANY_PAYS_RE = re.compile(
    r"\b(?:nosotros|cubrimos|pagamos|absorbemos|incluid\w*|gratis|sin\s+(?:costo|cargo)|por\s+nuestra\s+cuenta|"
    r"cuenta\s+nuestra|por\s+cuenta\s+de\s+(?:ram|la\s+empresa))\b|\b(?:ram|la\s+empresa|el\s+laboratorio)\b[^.;,]{0,25}"
    r"\b(?:cubre|paga|absorbe)\b|\b(?:cubre|paga|absorbe)\s+(?:ram|la\s+empresa|el\s+laboratorio)\b")
# G2b-21: 'El envío de regreso lo pagas tú' contradice una KB que dice que ese tramo lo paga la empresa.
_CLIENT_PAYS_RE = re.compile(r"\b(?:lo\s+pagas|pagas\s+tu|tu\s+(?:lo\s+)?pagas|lo\s+cubres|corre\s+por\s+tu\s+cuenta|"
                             r"(?:va|queda)\s+por\s+tu\s+cuenta|(?:va|queda)\s+a\s+tu\s+cargo|"
                             r"(?:lo\s+)?paga\s+el\s+cliente|"
                             r"el\s+cliente\s+(?:lo\s+)?paga|"
                             # Ronda 5 (G2b-21): 'Tú cubres el envío de ida y de regreso', 'los pagas tú'.
                             r"tu\s+(?:los?\s+)?cubres|cubres\s+tu|los\s+cubres)\b")
_SHIPPING_LEGS = {"ida": re.compile(r"\bida\b|\benvio\s+(?:hacia|al)\s+laboratorio"),
                  "regreso": re.compile(r"\b(?:regreso|vuelta|retorno|devolucion)\b")}
# Ronda 5 (G2b-21): el cliente paga los dos tramos ('Ambos envíos los pagas tú', 'el envío de ida y el de regreso',
# 'tanto de ida como de regreso').
_BOTH_LEGS_RE = re.compile(r"\b(?:ambos|los\s+dos)\s+(?:envios|tramos|fletes|traslados)\b|\btanto\s+(?:el\s+)?(?:de\s+)?"
                           r"ida\s+como\s+(?:el\s+)?(?:de\s+)?(?:regreso|vuelta)\b|\bida\s+y\s+(?:el\s+)?(?:de\s+)?"
                           r"(?:regreso|vuelta)\b|\bida\s+y\s+vuelta\b")
# HU3-24: el tema al frente ('Sobre la factura, un asesor te confirma…') no afirma nada si la oración remite al asesor.
_TOPIC_FRONT_RE = re.compile(
    r"^\W*(?:y\s+)?(?:sobre|respecto\s+(?:a|al|de|del)|con\s+respecto\s+(?:a|al)|en\s+cuanto\s+(?:a|al)|"
    r"acerca\s+(?:de|del)|en\s+relacion\s+(?:a|al|con)|en\s+lo\s+que\s+(?:respecta|toca|se\s+refiere)\s+(?:a|al)|"
    r"por\s+lo\s+que\s+(?:respecta|toca)\s+(?:a|al)|en\s+el\s+tema\s+de|del\s+tema\s+de|para\s+(?:la|el|los|las|lo\s+de))\b")
_NP_HEAD_RE = re.compile(r"^\W*(?:y\s+)?(?:la|el|los|las|lo\s+de|tu|tus|su|sus)\s+")
# G2b-16: tras '¿Necesitas factura?', 'Sin problema' o 'Con gusto' contestan que sí aunque luego remitan al asesor.
_COURTESY_YES_RE = re.compile(r"^\W*(?:sin\s+problema|no\s+hay\s+problema|con\s+(?:mucho\s+)?gusto|perfecto|adelante|"
                              r"de\s+acuerdo|listo|va|seguro|obvio|excelente|muy\s+bien|ok|okay|vale|por\s+supuesto|"
                              r"desde\s+luego|claro|si)\b")
# G2b-23: 'La facturación se ve con el asesor', 'La factura la revisa el asesor', 'Lo de la factura lo ves con el
# asesor': el tema es el sujeto y el predicado solo dice quién lo atiende.
_DEFER_PRED_RE = re.compile(
    r"^\W*(?:y\s+)?(?:la|el|los|las|lo\s+de(?:\s+(?:la|el|los|las))?|tu|tus|su|sus)\s+(?:\w+\s+){1,3}?"
    r"(?:(?:se|te|lo|la|los|las|me)\s+)*(?:ve|ves|veras|vemos|revis\w*|trat\w*|platic\w*|coordin\w*|acuerd\w*|"
    r"defin\w*|aclar\w*|consult\w*|arregl\w*|chec\w*|manej\w*|confirm\w*|resuelv\w*|indic\w*|coment\w*|"
    r"explic\w*|detall\w*|atiend\w*)\s+(?:\w+\s+){0,2}?(?:con\s+)?(?:el|tu|un|nuestro|los|tus|nuestros)\s+"
    r"(?:asesor\w*|ejecutiv\w*|vendedor\w*|area\s+de\s+ventas|equipo\s+comercial)\b")
# Una lista de temas sin verbo ('La factura y las formas de pago'); cada miembro de cuatro palabras o menos.
_NP_VERBISH_RE = re.compile(r"\b(?:\w+mos|es|son|hay|esta|estan|tiene|tienen|incluye\w*|aplica\w*|cuesta\w*|sale|"
                            r"salen|se|si|no|puedes|puede|pueden)\b")
# Dirección: palabras que no identifican un lugar y abreviaturas de domicilio.
_ADDR_STOP = {"a", "al", "de", "del", "la", "el", "los", "las", "en", "y", "e", "o", "u", "con", "por", "para", "sobre",
              "frente", "junto", "cerca", "lado", "un", "una", "unos", "unas", "atras", "enfrente", "espaldas", "estamos",
              "ubicados", "ubicadas", "ubicanos", "visitanos", "encuentranos", "nos", "encuentras", "direccion",
              "domicilio", "colonia", "zona", "numero", "num", "no", "cuadras", "cuadra", "pasos", "calles", "mas",
              "muy", "donde", "que", "nuestro", "nuestra", "nuestros", "nuestras", "laboratorio", "es", "esta", "queda",
              "quedamos", "aqui", "mismo", "misma", "pocos", "pocas", "poco"}
# Ronda 7 (r6v2-FPN-01): palabras de la ubicación de la KB que no nombran un lugar por sí solas (ver _home_anaphora).
_HOME_WORDS_SKIP = frozenset({"equipos", "recepcion", "ciudad", "mexico", "metro", "poniente", "oriente", "norte", "sur",
                              "centro", "industrial", "colonia", "zona", "calle", "avenida", "calzada", "interior",
                              "exterior", "edificio", "local", "piso"})
# El laboratorio propio sin nombre de lugar (ver _home_anaphora y _first_place_is_home).
_HOME_GENERIC_SITES = frozenset({"laboratorio", "taller", "instalaciones"})
# Ronda 8 (r7gb-sedes-08): palabras con mayúscula que abren otra oración tras la colonia sin punto ('Estamos en Vallejo
# Te esperamos'); además de los verbos en 'nosotros' ('Recibimos', 'Reparamos'). Ver _zone_run_on.
_ZONE_RUN_ON_WORDS = frozenset("te le les nos los las con para por gracias dime puedes puede escribenos mandanos "
                               "envianos manda envia trae llamanos tambien ademas cualquier cuando somos".split())
_ADDR_ABBR = {"av": "avenida", "avda": "avenida", "calz": "calzada", "col": "colonia", "blvd": "boulevard",
              "bulevar": "boulevard", "prol": "prolongacion", "carr": "carretera", "int": "interior", "ext": "exterior",
              "depto": "departamento", "mz": "manzana", "esq": "esquina", "edif": "edificio", "fracc": "fraccionamiento",
              "estacion": "metro"}
# Horarios (HU3-27): horas en cualquier formato ('9:00', '9 a. m.', '18 hrs', '6 de la tarde') y días.
_HOUR_NUM = r"(?:\d{1,2}|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)"
_TIME_SUFFIX = (r"(?:\s*(?P<suf>a\.?\s?m\.?|p\.?\s?m\.?|hrs?\.?|hs\.?|h\.?|horas)(?![a-z]))?"
                r"(?:\s+de\s+la\s+(?P<part>manana|tarde|noche|madrugada))?")
TIME_TOKEN_RE = re.compile(rf"(?<![\d:])(?P<h>\d{{1,2}}(?!\d)|\b(?:una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|"
                           rf"doce)\b)(?::(?P<m>\d{{2}}))?{_TIME_SUFFIX}|\b(?P<noon>medio\s*dia|mediodia)\b|"
                           rf"\b(?P<midnight>media\s*noche|medianoche)\b")
_TIME_ANY = (rf"{_HOUR_NUM}(?::\d{{2}})?(?:\s*(?:a\.?\s?m\.?|p\.?\s?m\.?|hrs?\.?|hs\.?|h\.?|horas)(?![a-z]))?"
             r"(?:\s+de\s+la\s+(?:manana|tarde|noche|madrugada))?")
SCHEDULE_SPAN_RE = re.compile(
    rf"(?:\b(?:de|desde|entre)\s+)?(?:las?\s+)?(?<![\d:]){_TIME_ANY}\s*(?:a|-|y|hasta|al)\s*(?:las?\s+)?{_TIME_ANY}"
    rf"|(?<![\d:])\d{{1,2}}(?::\d{{2}})?\s*(?:a\.?\s?m\.?|p\.?\s?m\.?|hrs?\.?|hs\.?|h\.?)(?![a-z])"
    rf"|\b{_HOUR_NUM}\s+de\s+la\s+(?:manana|tarde|noche)\b")
AMPM_SPAN_RE = re.compile(r"(?<![\d:])\d{1,2}(?::\d{2})?\s*[ap]\.\s+m\.?(?![a-z])")
_DAY_NAMES = {"lunes": 0, "lun": 0, "l": 0, "martes": 1, "mar": 1, "miercoles": 2, "mie": 2, "mier": 2, "jueves": 3,
              "jue": 3, "j": 3, "viernes": 4, "vie": 4, "v": 4, "sabado": 5, "sabados": 5, "sab": 5, "s": 5,
              "domingo": 6, "domingos": 6, "dom": 6, "d": 6}
_DAY_WORD = r"(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?|lun|mar|mier|mie|jue|vie|sab|dom)"
_DAY_RANGE_RE = re.compile(rf"\b(?P<a>{_DAY_WORD})\.?\s*(?:a|al|-|hasta(?:\s+el)?)\s*(?P<b>{_DAY_WORD})\b"
                           r"|(?<![a-z0-9'])(?P<c>[lmjvsd])\.?(?:\s*-\s*|\s+(?:a|al)\s+)(?P<d>[lmjvsd])\.?(?![a-z0-9])")
_DAY_SINGLE_RE = re.compile(rf"\b{_DAY_WORD}\b")
_DAY_GROUPS = [(re.compile(r"\btodos\s+los\s+dias|\btoda\s+la\s+semana|\bdiari\w*|\b24\s*/\s*7"), set(range(7))),
               (re.compile(r"\bentre\s+semana|\bdias\s+(?:habiles|laborables)"), set(range(5))),
               # Ronda 7 (r6v2-FN6-02): 'fin de semana' en singular ('fines?' exigía "fine").
               (re.compile(r"\bfin(?:es)?\s+de\s+semana"), {5, 6}),
               # Ronda 6 (r5-G3-integrador#c): 'cualquier día (de la semana)' y 'el día que quieras' son los siete
               # días; 'cualquier día hábil' son los de entre semana.
               (re.compile(r"\bcualquier\s+dia(?!\s+(?:habil|laboral|laborable)\b)|\bel\s+dia\s+que\s+(?:quieras|"
                           r"gustes|prefieras|puedas|te\s+(?:acomode|convenga|quede))"), set(range(7))),
               (re.compile(r"\bcualquier\s+dia\s+(?:habil|laboral|laborable)\b"), set(range(5)))]
# Ronda 8 (r7gb-horario-01): una cláusula del horario de la KB que dice que está cerrado ('fin de semana cerrado', 'El
# fin de semana no hay recepción', 'Fin de semana: cerrado', 'Sábados, domingos y festivos: cerrado') no suma sus días
# a los de recepción. Las cláusulas se cortan en ';', '(', ')', fin de línea y punto (no el de 'Lun.' o 'Sáb.'); una
# coma o un 'y <día>' cortan solo si lo anterior ya trae una hora o, la coma, un cierre ('lunes a viernes de 9 a 18,
# fin de semana cerrado'); así 'Sábados, domingos y festivos: cerrado' queda en una sola cláusula cerrada.
_KB_CLOSED_RE = re.compile(r"\b(?:cerrad[oa]s?|cerramos|cierra[n]?|descans\w*+|no\s+(?:se\s+)?(?:hay|abr|recib|atend|"
                           r"trabaj|labor)\w*+|sin\s+(?:servicio|recepcion|atencion))\b")
_KB_CLAUSE_SPLIT_RE = re.compile(
    r"[;()\n]|(?<!\blun)(?<!\bmar)(?<!\bmie)(?<!\bmier)(?<!\bjue)(?<!\bvie)(?<!\bsab)(?<!\bdom)\.(?=\s|$)|"
    rf"(?P<soft>,|\s+y\s+(?=(?:los\s+|el\s+|en\s+)?(?:{_DAY_WORD}|fin(?:es)?\s+de\s+semana)\b))")
_KB_LISTED_DAY_RE = re.compile(rf"\b(?:{_DAY_WORD}|fin(?:es)?\s+de\s+semana|festiv\w*+|feriad\w*+)\b")
# Ronda 8 (r7gb-horario-02/03/12): verbos de apertura y de cierre de los patrones de solo días (CLOCK_RES[11] y [15]).
# Una negación pegada a un verbo de apertura ('No abrimos sábados') o un verbo de cierre sin negar ('Cerramos los
# sábados') coinciden con la KB de lunes a viernes; 'No cerramos los sábados' afirma la apertura.
_OPEN_VERB_RE = re.compile(r"(?:estamos\s+abiertos|abrimos|abre[n]?|abiert[oa]s?|atendemos|recibimos|laboramos|"
                           r"trabajamos)\b")
_CLOSE_VERB_RE = re.compile(r"(?:cerramos|descansamos)\b")
_NEG_BEFORE_RE = re.compile(r"\b(?:no|ni|tampoco|nunca)\s+(?:(?:los|las|el|la|se|esta|estan)\s+)?$")
# Lo que sigue al verbo debe ser solo la lista de días ('los sábados ni domingos', 'en días festivos').
_DAY_LIST_RE = re.compile(r"(?:\s*+(?:,|(?:los|las|el|la|en|durante|ni|y|o|dias|sabados?|domingos?|fin(?:es)?\s+de\s+"
                          r"semana|festivos|feriados)\b))*+\s*+")
# Ronda 8 (r7gb-horario-03): una excepción después de la negación ('…; los sábados sí', ', sábados sí', 'salvo los
# sábados', 'excepto…', 'solo…', 'nada más…', 'pero sí domingos', 'sino…') anula la exención si nombra un día fuera de
# la KB o ninguno ('…, solo de lunes a viernes' la mantiene). Ver OutputGuardrail._day_exception.
_DAY_EXC_WORD = rf"(?:{_DAY_WORD}|fin(?:es)?\s+de\s+semana|(?:dias\s+)?(?:festivos|feriados))"
_DAY_EXCEPTION_RE = re.compile(
    r"\b(?:pero|sino|aunque|salvo|excepto|menos|solo|solamente|unicamente|nada\s+mas|nomas)\b|"
    rf"\b{_DAY_EXC_WORD}\s+(?:si(?!\s+(?:es|son|hay|quieres|gustas|necesitas|puedes|prefieres|tienes)\b)|tambien)\b|"
    rf"\b(?:si|tambien|incluso)\s+(?:(?:los|las|el|en)\s+)?{_DAY_EXC_WORD}\b")
# Ronda 8 (r7gb-horario-05): lo que puede ir entre 'el día que quieras' / 'cualquier día' y el rango que lo acota.
_BOUND_RANGE_GAP_RE = re.compile(r"[\s,]*+(?:(?:pero\s+)?(?:solo|solamente|unicamente|nada\s+mas|siempre\s+(?:que|y\s+"
                                 r"cuando)\s+sea)\s+)?(?:de\s+|entre\s+|en\s+)?")
# Ronda 8 (r7gb-horario-02/03): el día antes del verbo ('Los sábados abrimos', 'Los sábados no cerramos', 'Domingos no
# trabajamos, sábados sí'), que CLOCK_RES[11] no ve. Se revisa en _durations.
_DAY_BEFORE_VERB_RE = re.compile(
    rf"\b(?P<d>{_DAY_EXC_WORD})\s+(?:(?:si|tambien|igual|igualmente|normal)\s+)?(?:(?P<neg>no|ni|tampoco|nunca)\s+)?"
    r"(?:(?P<open>abrimos|abre[n]?|atendemos|recibimos|laboramos|trabajamos|estamos\s+abiertos)|"
    r"(?P<close>cerramos|descansamos))\b")
# Ronda 8 (r7gb-horario-06): el mensaje del cliente se parte en cláusulas (también en ',', ';' y antes de '¿'); solo
# cuentan los días de la cláusula con el verbo de visita, no los de un síntoma, un saludo o una negación propia ('Se me
# descompusieron el fin de semana, ¿puedo llevarlas hoy?', 'No puedo ir el sábado, ¿puedo pasar el lunes?'). Una
# cláusula vecina que solo nombra días se suma ('El sábado, ¿puedo pasar?', '¿Puedo pasar el lunes, martes o sábado?').
_CTX_CLAUSE_SPLIT_RE = re.compile(r"[.!?\n;,]+|(?=[¿¡])")
_CTX_OWN_NEG_RE = re.compile(r"\bno\s+(?:(?:me|te|le|lo|la|los|las|les|se)\s+)?(?:puedo|podre|podria|podemos|voy|vamos|"
                             r"alcanzo|alcanzamos|llego|llegamos|tengo|tenemos|estoy|estamos|da|dara)\b")
_CTX_DAY_ONLY_WORDS = frozenset(
    "y o e pero entonces para el los la las este esta en de del a al proximo siguiente que viene entra fin fines "
    "semana dia dias festivo festivos feriado feriados navidad hola oye oiga disculpa disculpe buenas buenos tardes "
    "noches ok".split()) | frozenset(_DAY_NAMES) | frozenset(
    "enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre noviembre diciembre".split())
# Ronda 8 (r7gb-hoy-09): 'este fin' es el fin de semana. 'hoy', 'mañana' y 'pasado mañana' se resuelven solo si
# check() recibe la fecha (`today`); sin ella no se comparan (ver _ctx_visit_days).
_CTX_WEEKEND_RE = re.compile(r"\beste\s+fin\b(?!\s+de\s+(?:mes|ano)\b)")
_CTX_RELATIVE_RE = re.compile(r"\b(?:(?P<two>pasado\s+manana)|(?<!\bla\s)(?<!\blas\s)(?<!\besta\s)(?P<one>manana)|"
                              r"(?P<zero>hoy|ahorita|ahora|esta\s+(?:manana|tarde|noche)))\b")
_CTX_DAY_MONTH_RE = re.compile(rf"\b(?P<d>\d{{1,2}})\s+de\s+(?P<m>{_MONTHS})\b|(?<![\d/])(?P<d2>\d{{1,2}})/(?P<m2>\d{{1,2}})"
                               r"(?:/\d{2,4})?(?![\d/])")
_MONTH_NUM = {m: i + 1 for i, m in enumerate(("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                              "septiembre", "octubre", "noviembre", "diciembre"))} | {"setiembre": 9}
# Ronda 8 (r7gb-horario-14): feriados de fecha fija (LFT art. 74 en su fecha tradicional): 1 de enero, 5 de febrero,
# 21 de marzo, 1 de mayo, 16 de septiembre, 20 de noviembre y 25 de diciembre. Una de estas fechas sigue siendo
# _CTX_DATE_DAY aunque traiga un día de la semana.
_FIXED_HOLIDAYS = frozenset({(1, 1), (5, 2), (21, 3), (1, 5), (16, 9), (20, 11), (25, 12)})
_CTX_NAMED_HOLIDAY_RE = re.compile(r"\b(?:dias?\s+)?(?:festivos?|feriados?)\b|\bnavidad\b|\bnochebuena\b|\bano\s+nuevo\b|"
                                   r"\bsemana\s+santa\b|\bdia\s+de\s+muertos\b")
# Ronda 8 (r7gb-horario-07): ante un día del cliente fuera de la KB, una hora o un rango de la KB sin día ('Abrimos a las
# 9.', 'Sí, de 9 a 6.') confirma ese día. Una negación, un 'solo' o un 'pero' en la respuesta la vuelven corrección.
_CTX_DAY_LIMIT_RE = re.compile(r"\b(?:no|ni|tampoco|nunca|solo|solamente|unicamente|nada\s+mas|pero|aunque|excepto|"
                               r"salvo|menos|lamentablemente|desafortunadamente|siento|cerrad[oa]s?|confirm\w*|"
                               r"asesor\w*|otro\s+dia)\b")
# Antes de una hora, estas palabras la vuelven plazo ('toma de 9 a 18 horas', 'en 18 hrs').
_DURATION_BEFORE_HOURS_RE = re.compile(r"\b(?:tard\w*|demor\w*|toma\w*|lleva\w*|dura\w*|plazo|tiempo|listo|lista|"
                                       r"entreg\w*)\b[^.;\n]{0,20}$|"
                                       r"\b(?:en|dentro\s+de|menos\s+de|mas\s+de|unas?|cada|hace|tras)\s+$")

# ---------------------------------------------------------------------------------------------- temas (cifras)
_REPAIR_STRONG = r"\b(?:repar\w*|arregl\w*|reacondicion\w*)\b"
_DELIVERY = r"\b(?:entreg\w*|devolv\w*|devuelv\w*|regres\w*|listo|lista|listos|listas)\b"
_PER_UNIT = r"\bpor\s+(?:cada\s+)?(?:equipo|pieza|unidad)\b|\bc/u\b|\bcada\s+un[oa]\b"
_OLT_TERMS = r"\b(?:olts?|tarjetas?|chasis|modulos?|fuentes?|placas?)\b"
_ONT_TERMS = r"\b(?:onts?|onus?|stbs?|decodificador\w*|decos?|modems?|routers?)\b"
TOPIC_RES: dict[str, re.Pattern[str]] = {
    "diagnostico": re.compile(r"\bdiagnostic\w*|\bevaluacion\b"),
    "garantia": re.compile(r"\bgarantia"),
    "urgente": re.compile(r"\burgent\w*|\bexpres\b|\bexpress\b|\bprioridad|\bprioritari\w*"),
    "volumen": re.compile(r"\bdescuento|\bvolumen|\bmayoreo|\bpor\s+cantidad"),
    "reparacion": re.compile(_REPAIR_STRONG),
}
_DELIVERY_RE = re.compile(_DELIVERY + "|" + _PER_UNIT)
# Ronda 5 (verif-G2b-new#2): los meses de la garantía sin la palabra 'garantía' en la cláusula (ver _warranty_clause).
_WARRANTY_COVER_RE = re.compile(r"\b(?:cubre|cubren|cubrimos|cobertura|fallas?\s+reparadas?|"
                                r"(?:componentes?|piezas?|refacciones?)\s+(?:reemplazad|cambiad|sustituid)[oa]s?)\b")
_WARRANTY_ELLIPTIC_RE = re.compile(r"\W*(?:(?:si|claro|asi\s+es|correcto|exacto|por\s+supuesto|con\s+gusto)\b[\s,.!]*)?"
                                   r"(?:(?:es|son|seria|serian)\s+)?(?:de|por|durante|hasta)?\s*\w+\s+mes(?:es)?\b")
_WARRANTY_USE_RE = re.compile(r"\bhacerla\s+(?:valida|efectiva)\b|\breclamarla\b|\bvalida\s+por\b")
_OLT_RE = re.compile(_OLT_TERMS)
_ONT_RE = re.compile(_ONT_TERMS)
# HU3-26: cláusulas para atribuir una cifra a su tema ('la reparación de OLT toma 10 a 15 días y la de ONT, 5 a 7').
_NUMBER_CLAUSE_SPLIT_RE = re.compile(r";|\s+pero\s+|,?\s+y\s+(?=(?:el|la|los|las)\s+de\s)|"
                                     r",\s+(?=(?:y\s+)?(?:el|la|los|las)\s+de\s)|"
                                     # G2b-11: '… y para ONT o STB de 5 a 7', '… y las ONT de 5 a 7', ', y en ONT…'
                                     r",?\s+y\s+(?=(?:para|en|con|las?|los?|el|tus|sus)\s+(?:\w+\s+)?(?:olts?|onts?|"
                                     r"onus?|stbs?|tarjetas?|decos?|decodificador\w*)\b)|"
                                     # Ronda 5 (G2b-11): ', mientras que las OLT de 10 a 15', ', más 2 a 3 días de
                                     # diagnóstico'.
                                     r",?\s+mientras\s+que\s+|,\s+mas\s+(?=\d)")
# Ronda 5 (G2b-11): el equipo que sigue a la cifra ('5 a 7 días hábiles para ONT y 10 a 15 para OLT', '10 a 15 días en
# OLT') es el tema de esa cifra; ver _occurrence_backed.
_FOLLOW_TOPIC_RE = re.compile(r"\b(?:para|en|de)\s+(?:(?:las?|los?|el|tus|sus|cada|una?)\s+)?(?:\w+\s+)?"
                              r"(?:olts?|onts?|onus?|stbs?|tarjetas?|decos?|decodificador\w*|modems?)\b")
# Conceptos de otro dato: una cifra de la KB citada junto a ellos se atribuye a un hecho que la KB no tiene.
_PAY_SUBJECT_RE = re.compile(r"\bpag(?:o|os|as|a|an|amos|ar|arnos|arlo|arla|arlos|arlas|arles|ue|ues|uen|aras?|aran)\b")
OTHER_CONCEPT_RE = re.compile(
    r"\benvi\w*|\bpaqueteri\w*|\bflete\b|\btotal\b|\bproceso\s+completo\b|\btodo\s+el\s+(?:proceso|servicio|trabajo)\b|"
    r"\bservicio\b(?!\s+de\s+diagnostico)|\bcredito\b|\bpara\s+pagar\b|\bpagar\b|\bguard\w*|\balmacen\w*|\bresguard\w*|"
    r"\brefacci\w*|\bmano\s+de\s+obra\b|\banticipo\b|\brevision\b|\bel\s+trabajo\b|\brecoger\b|\brecoleccion\b")
_LIST_NUM_RE = re.compile(r"(?:^|\n)\s*$")
# NF3: solo un número de lista ('1.', '2)', '3.-') está exento al inicio de la oración; '450 aproximadamente' no.
_LIST_MARK_RE = re.compile(r"\d{1,2}\s*(?:\.-?|\)|-)(?=\s|$)")
# Pregunta elíptica de seguimiento: '¿Y una ONT?', '¿y para OLT?', '¿Y la de STB?'. Hereda el tema de la anterior.
_FOLLOWUP_Q_RE = re.compile(r"^\W*y\s+(?:(?:para|de|en|con|por)\s+)?(?:(?:una?|el|la|los|las|unos|unas)\s+)?"
                            r"(?:\w++[\s-]*+){1,5}\?\W*$")
_NUM_EXEMPT_BEFORE = re.compile(r"\b(?:folio|modelo|modelos|serie|puerto|puertos|cp|codigo|calle|local|piso|telefono|"
                                r"tel|whatsapp|numero|num|version|firmware|ano|anos|paso|opcion|punto|dato|lote\s+de|"
                                r"lotes\s+de|tus|esas|esos|estas|estos)\s*[:#]?\s*$")
# Ronda 7 (r6v2-FPN-09): 'Para los 800, el precio te lo confirma un asesor' (ver _number_exempt).
# Ronda 8 (r7gb-montos-01, r7gb-montos-11): también 'Sobre los 800 que mencionas', 'En el caso de los 800' o 'Para
# los 800:'; la cabeza de la oración antes de 'para' no puede afirmar nada ('Sí, para los 800, …').
_LOT_FOR_BEFORE_RE = re.compile(r"(?:^|\W)(?P<prep>para|sobre|respecto\s+a|con\s+respecto\s+a|acerca\s+de|"
                                r"en\s+el\s+caso\s+de)\s+(?:los|las|sus|tus|esos|esas|estos|estas)\s+$")
_LOT_FOR_HEAD_RE = re.compile(r"\W*+(?:(?:y|pues|bueno|entonces|ahora|oye|mira)\W++)*+")
_LOT_FOR_AFTER_RE = re.compile(r"(?:\s*+(?:que\s+(?:me\s+|nos\s+)?(?:mencionas|mencionaste|comentas|comentaste|"
                               r"dices|dijiste|indicas|indicaste|traes|tienes|mandas|envias|quieres\s+(?:mandar|enviar|"
                               r"traer)))\b)?\s*+[,:]?")
# Ronda 8 (r7gb-montos-01): fuera de la cláusula que remite el precio, la oración no puede confirmar el monto ('Para
# los 800, el precio te lo confirma un asesor, pero sí te alcanza'); 'te dice si te alcanza' no confirma.
_LOT_FOR_CUT_RE = re.compile(r"[;:,]|\b(?:pero|aunque|y|e)\b")
_LOT_FOR_BAD_RE = re.compile(r"\b(?:alcanz\w*|bast(?:a|an|ar\w*|aria\w*)|sobr(?:a|an|ar\w*|aria\w*|ado|ada)|"
                             r"suficientes?|cubr\w*|cubiert\w*|ajust\w*|qued\w*|dej\w*|sale|salen|cuest\w*|cobr\w*|"
                             r"se\s+puede|esta\s+bien|da\s+para)\b")
_LOT_FOR_HEDGE_RE = re.compile(r"\b(?:confirm|dic|dir|indic|sab|revis|deci|ver)\w*\s+(?:\w+\s+){0,2}?si\b")
# Ronda 8 (r7gb-montos-10): 'esos 800', 'tus 800' retoman una cifra del cliente; con dinero en juego no la eximen
# por sí solos ('Con esos 800 te alcanza'); ver _number_exempt.
_NUM_DEMONSTRATIVE_RE = re.compile(r"(?:tus|esas|esos|estas|estos)\b")
_YEAR_PREP_RE = re.compile(r"\b(?:desde|del|en|de|ano|hace|antes\s+de|despues\s+de|a\s+partir\s+de|fabricad\w*)\s*$")
# Cifras con decimales ('450.00', '99,90'): number_phrases no las lee.
_DECIMAL_RE = re.compile(r"(?<![a-z0-9.,])\d+[.,]\d{1,2}(?![.,]?\d)")
# Un modelo o una marca después de la cifra: '20 HG8245H', '20 Huawei MA5800-X7', '20 Huawei'.
_BRANDS_ALT = "|".join(sorted({re.escape(b).replace(r"\-", r"[\s-]?").replace(r"\ ", r"\s+")
                               for b in [*BRAND_VOCAB, "huawei", "zte", "fiberhome", "fiber home"]}, key=len, reverse=True))
_MODEL_AFTER_RE = re.compile(
    rf"\s+(?:de\s+)?(?:(?:la\s+marca\s+)?(?:{_BRANDS_ALT})\s+)?(?=[a-z0-9-]*[a-z])(?=[a-z0-9-]*\d)[a-z0-9][a-z0-9-]{{2,}}\b"
    rf"|\s+(?:de\s+)?(?:la\s+marca\s+)?(?:{_BRANDS_ALT})\b")
# Concepto que se cobra junto a 'va incluido' o 'se incluye' ('el envío va incluido'); el reporte del diagnóstico que
# acompaña a la cotización no es un cobro.
_INCLUDED_ITEM_RE = re.compile(r"\b(?:diagnostic\w*|envi\w*|flete\w*|guias?|paqueteri\w*|mensajeri\w*|recoleccion|"
                               r"empaque|embalaje|mano\s+de\s+obra|refaccion\w*|piezas?|componentes?|iva|traslado|"
                               r"regreso|devolucion|costo\w*|cobro\w*|pagos?|cargos?)\b")
_INCLUDED_NOT_COST_RE = re.compile(r"\b(?:reporte|resultado|informe|detalle|evaluacion)s?\s+(?:del?|de\s+la)\s+"
                                   r"(?:diagnostic\w*|evaluacion)\b")
# Objeto de 'te regresamos' o 'te devolvemos': un equipo no es dinero.
_RETURN_EQUIPMENT_RE = re.compile(rf"\s+(?:(?:tus|tu|el|la|los|las|sus|su|esos|esas|estos|estas)\s+)?(?:\d+\s+)?"
                                  rf"(?:{_EQUIP}|lote\w*|reporte\w*|resultado\w*|caja\w*)\b")
_MONEY_OBJECT = (r"(?:dinero|pagos?|importe|costo|cobro|anticipo|deposito|monto|lo\s+que\s+pag\w+|"
                 r"lo\s+del\s+diagnostico|lana)")
_RETURN_MONEY_RE = re.compile(rf"\b{_MONEY_OBJECT}\b")
_RETURN_MONEY_OBJECT_RE = re.compile(rf"\s+(?:(?:tu|el|lo|la|los|las|su|sus|tus|todo\s+el)\s+)?{_MONEY_OBJECT}\b")


def _price_hedged(sentence: str, start: int) -> bool:
    """¿El término de precio está negado cerca ('no siempre es más barato') o dentro de una pregunta indirecta ('un
    asesor te dice si por volumen el precio baja')?"""
    clause = re.split(r"[,;:]", sentence[:start])[-1]
    if _PRICE_NEG_BEFORE_RE.search(clause):
        return True
    for m in re.finditer(r"\bsi\b", clause):
        if _INDIRECT_LEAD_RE.search(clause[:m.start()]):
            return True
    return False


_WITHOUT_APPROVAL_RE = re.compile(r"^[^.;\n]{0,40}\bsin\s+(?:tu|su)\s+(?:autorizacion|aprobacion|visto\s+bueno|"
                                  r"permiso|consentimiento)")
# Lo que se regala es el envío: se compara con quién paga cada tramo en la KB (HU3-16).
_SHIPPING_FREE_RE = re.compile(r"\b(?:envio|envios|flete|guia|paqueteria|regreso|traslado|recoleccion|retorno)\b")
_NOT_SHIPPING_COST_RE = re.compile(r"\b(?:diagnostic\w*|reparacion|arreglo|revision|refaccion\w*|mano\s+de\s+obra)\b")


def _free_is_money(sentence: str, m: re.Match[str]) -> bool:
    """¿La coincidencia de FREE_RE promete que algo no se cobra? 'Te regresamos el equipo' no habla de dinero y
    'el reporte del diagnóstico va incluido en la cotización' tampoco; 'te regresamos el anticipo' y 'el diagnóstico va
    incluido' sí."""
    word = m.group(0)
    if _FREE_MONEY_ONLY.search(word):
        tail = sentence[m.end():]
        if _RETURN_MONEY_OBJECT_RE.match(tail):
            return True
        if _RETURN_EQUIPMENT_RE.match(tail):
            return False
        return bool(_RETURN_MONEY_RE.search(sentence))
    if re.search(r"incluid|incluye|incluimos|contemplad", word):
        return bool(_INCLUDED_ITEM_RE.search(_INCLUDED_NOT_COST_RE.sub(" ", sentence)))
    if word.startswith("no") and _WITHOUT_APPROVAL_RE.search(sentence[m.end():]):
        return False  # 'No se cobra ninguna reparación sin tu autorización': política, no gratuidad
    return True


# Condicionales en las afirmaciones (texto sin acentos). 'Un asesor te dice si emitimos factura' pregunta; 'Si necesitas
# factura, te la emitimos' afirma: la apódosis dice que sí. Una apódosis afirma con un verbo en primera persona del
# plural ('emitimos', 'aceptamos', 'adelantamos'), un pronombre con verbo de servicio ('la garantía lo cubre'), 'se
# puede', 'no hay problema' o 'claro'; no afirma si remite el dato a un asesor ni con verbos de trámite ('lo anotamos').
_INTERROGATIVE_RE = re.compile(r"\b(?:qué|cuál|cuáles|cómo|cuándo|dónde|cuánto|cuánta|cuántos|cuántas)\b")
_PROTASIS_VERB_RE = re.compile(r"\s*(?:(?:no|te|le|les|lo|la|los|las|se|me|nos|tu|tus|su|sus|el|un|una)\s+)*\w+")
_APODOSIS_AFFIRM = (
    r"(?<!que\s)\b(?!(?:minimos|ultimos|maximos|primos|proximos|animos|intimos|legitimos|optimos|extremos|supremos|"
    r"gramos|kilogramos|ramos|reclamos|prestamos|mismos)\b)(?!(?:anot|registr|apunt|avis|coment|pregunt|consult|"
    r"verific|valid|confirm|cotiz|evalu|revis|canaliz|comunic|ayud|vem)\w*\b)\w{2,}(?:amos|emos|imos)\b"
    r"|(?<!que\s)\b(?:te|le|les|lo|la|los|las|se)\s+(?:\w+\s+)?(?:cubre|incluye|aplica|hace|da|repara|emite|acepta|"
    r"cambia|repone|regresa|devuelve|paga|cobra|adelanta|recibe|recoge|factura|descuenta|absorbe)n?\b"
    r"|\bse\s+puede[n]?\b|\b(?:no\s+hay|sin)\s+(?:ningun\s+)?(?:problema|inconveniente|bronca)\b"
    r"|\b(?:aplica|cubre|incluye)n?\b|\b(?:va|van|queda|quedan|esta|estan|viene|vienen)\s+incluid[oa]s?\b"
    r"|\bclaro\b|\bpor\s+supuesto\b|\bdesde\s+luego\b|\bpuedes\s+(?:hacerlo|pagar|mandar|enviar|traer|pasar|venir|"
    r"llevar|recoger)\b")
_APODOSIS_AFFIRM_RE = re.compile(_APODOSIS_AFFIRM)
_APODOSIS_START_RE = re.compile(
    r",|" + _APODOSIS_AFFIRM + r"|\b(?:un|el|nuestro|nuestros|los)\s+(?:asesor|tecnico|ejecutivo|vendedor)\w*"
    r"|(?<!que\s)\b(?:te|le|les)\s+(?:(?:lo|la|los|las)\s+)?\w+")
# Urgencia en la condición y prisa en la apódosis: 'Si es urgente, lo adelantamos'.
# NF10 (G2a-06): también 'Si te urge, podemos adelantarlo', 'te lo sacamos primero', 'lo pasamos al frente'.
_URGENT_PROTASIS_RE = re.compile(r"\b(?:urg\w*|prisa|apur\w*|rapid\w*|express|expres|pronto|cuanto\s+antes)\b")
_RUSH_APODOSIS_RE = re.compile(r"\b(?:adelant|prioriz|apur|aceler|agiliz)\w*|\b(?:primero|antes|prioridad)\b|"
                               r"\bal\s+frente\b|\bde\s+volada\b")
# Sin otra afirmación en la apódosis, solo cuenta la prisa dicha del equipo: 'podemos adelantarlo', 'te lo sacamos
# primero'; 'primero necesito unos datos' no.
_RUSH_STRONG_RE = re.compile(r"\b(?:adelant|prioriz|aceler|agiliz)\w*|\bal\s+frente\b|\bde\s+volada\b|"
                             r"\b(?:lo|la|los|las)\s+(?:\w+\s+){0,2}(?:primero|antes)\b")
# 'Si son muchas, te hacemos un buen precio': volumen en la condición y precio en la apódosis.
_VOLUME_PROTASIS_RE = re.compile(r"\b(?:muchas|muchos|varias|varios|bastantes|lotes?\s+grandes?|volumen|mayoreo|"
                                 r"mas\s+de\s+\d+|cantidad(?:es)?\s+grandes?)\b")
_GOOD_PRICE_RE = re.compile(r"\b(?:buen|mejor|especial)\w*\s+precio|\bprecio\s+(?:especial|preferencial)|\bdescuent\w*|"
                            r"\brebaj\w*|\bconsideracion\b")


def _apodosis_affirms(apodosis: str, apodosis_acc: str) -> bool:
    """¿La apódosis afirma ('te la emitimos', 'sí aplica') sin remitir el dato a un asesor?"""
    if DEFERRAL_RE.search(apodosis):
        return False
    return bool(_APODOSIS_AFFIRM_RE.search(apodosis) or _SI_RE.search(apodosis_acc))


def _conditional_scope(clause_acc: str, clause: str, term_start: int) -> bool | None:
    """Alcance del 'si' o del interrogativo más cercano antes del término: True si el término es lo que se pregunta o
    la condición de una apódosis que no afirma; False si la apódosis afirma; None si no hay condicional que decida.
    `clause_acc` lleva acentos ('sí' no es condicional) y `clause` es la misma cláusula sin acentos."""
    lead = clause_acc[:term_start]
    sis = list(re.finditer(r"\bsi\b", lead))
    q = None
    for q in _INTERROGATIVE_RE.finditer(lead):
        pass
    if q and (not sis or q.start() > sis[-1].start()):
        return True  # 'un asesor te dice qué formas de pago aceptamos'
    if not sis:
        return None
    si = sis[-1]
    same = len(clause) == len(clause_acc)
    plain = clause if same else strip_accents(clause_acc)
    if _INDIRECT_LEAD_RE.search(plain[:si.start()]):
        return True  # 'un asesor te dice si emitimos factura', 'para saber si aplica algún descuento'
    pv = _PROTASIS_VERB_RE.match(plain, si.end())
    ap = _APODOSIS_START_RE.search(plain, pv.end() if pv else si.end())
    if ap is None:
        # Condición sin apódosis en la cláusula ('Si necesitas factura'): la revisa _conditional_claims por oración
        # si la apódosis viene después de la coma o antes del 'si'.
        head = plain[:si.start()].strip()
        if head and _apodosis_affirms(head, clause_acc[:si.start()]):
            return False  # 'Te la emitimos sin problema si necesitas factura'
        return True
    ap_start = ap.start() + (1 if ap.group(0) == "," else 0)
    affirms = _apodosis_affirms(plain[ap_start:], clause_acc[ap_start:] if same else plain[ap_start:])
    if term_start < ap_start:
        return not affirms  # el término está en la condición: 'Si necesitas factura te la emitimos' afirma
    return False if affirms else None  # el término está en la apódosis: 'Si vuelve a fallar, la garantía lo cubre'


# G2a-16: afirmación breve al inicio de la respuesta, sin contenido propio ('Sí, claro.', 'Sí, sí hay;', 'Claro que sí',
# 'Sí, te lo dejamos', 'Sin problema.'). Lo que afirma es la propuesta del cliente.
# Ronda 5: 'hecho' ('Trato hecho', '¡Hecho!') y 'dale' también aceptan.
_YES_WORD = (r"(?:s[ií]|claro|supuesto|correcto|exact\w*|efectivamente|luego|afirmativo|ok|okay|va|sale|perfecto|"
             r"acuerdo|problema|gusto|hay|cierto|[oó]rale|obvio|obviamente|seguro|aj[aá]|sip|simón|simon|hecho|dale)")
_YES_FILLER = (r"(?:que|por|sin|desde|con|de|as[ií]|es|en|efecto|tal|cual|cuenta|ello|eso|esto|tenemos|manejamos|damos|"
               r"hacemos|dejamos|ponemos|podemos|puede|pueden|se|te|le|les|lo|la|los|las|nos|tambi[eé]n|aplica|aplican|"
               r"incluye|incluyen|queda|quedan|est[aá]|est[aá]n|listo|bueno|muy|bien|adelante|totalmente)")
# Integración de la ronda 4: cada palabra entera (\b) y una sola lectura de los separadores. Antes del primer 'sí' solo
# van rellenos que no son 'sí' ('Por supuesto', 'Claro que sí'); después, cualquiera de los dos.
# Ronda 5: 'claro' estaba en las dos listas y daba dos lecturas por palabra después del 'sí' ('Claro '×24: 3 s). Ya no
# es relleno (antes del 'sí' el lookahead lo excluía igual) y cada palabra del segundo bucle es un grupo atómico.
_BARE_YES_RE = re.compile(rf"^[\W_]*+(?:(?!{_YES_WORD}\b){_YES_FILLER}\b[\s,¡!]++)*+{_YES_WORD}\b"
                          rf"(?:[\s,¡!]++(?>(?:{_YES_FILLER}|{_YES_WORD})\b))*\s*(?=[.;!?:\n]|$)")
_YES_CONTRAST_RE = re.compile(r"(?:pero|aunque|sin\s+embargo|solo\s+que|eso\s+si|ojo)\b")
# El 'con gusto' acepta pasar con una persona, no la propuesta: 'Con gusto. Avisé a un asesor…'.
_YES_HANDOFF_RE = re.compile(r"(?:ya\s+)?(?:(?:le\s+|te\s+)?avis[eo]|notifique|te\s+(?:paso|comunico|canalizo|"
                             r"comunicare|pasare)\s+con)\b")
# Pregunta de sí o no sobre el resultado: '¿Sí quedan?', '¿Sirven después?', '¿Funcionan otra vez?'.
_RESULT_Q_RE = re.compile(r"\b(?:quedan?|quedaran?|sirven?|serviran?|funcionan?|funcionaran?|jalan?|jalaran?)\b"
                          r"(?!\s+(?:dudas?|datos|preguntas?|pendientes?|lugares?|espacios?|piezas?|equipos?))")


# El cliente le habla al laboratorio de 'ustedes' ('¿Pasan a recoger?'); como afirmación del bot es 'pasamos a
# recoger', que es la forma en que están escritas las reglas de servicios. Los verbos de cobro no se cambian.
# Ronda 5: también la ubicación ('¿Están en Monterrey?', '¿Se encuentran en Querétaro?') y el reacondicionamiento
# ('¿Reacondicionan OLT?' -> 'reacondicionamos OLT', que revisa la regla D-05).
_USTEDES_TO_NOSOTROS = {"pasan": "pasamos", "recogen": "recogemos", "van": "vamos", "tienen": "tenemos",
                        "hacen": "hacemos", "manejan": "manejamos", "aceptan": "aceptamos", "reciben": "recibimos",
                        "ofrecen": "ofrecemos", "pueden": "podemos", "mandan": "mandamos", "envían": "enviamos",
                        "envian": "enviamos", "emiten": "emitimos", "trabajan": "trabajamos", "cuentan": "contamos",
                        "están": "estamos", "estan": "estamos", "se encuentran": "nos encontramos",
                        "encuentran": "encontramos", "se ubican": "nos ubicamos", "ubican": "ubicamos",
                        "reacondicionan": "reacondicionamos",
                        # Ronda 6 (r5-G1-integrador#5): '¿Ustedes pagan el envío?', '¿Cubren el regreso?'; 'corre por
                        # su cuenta' pasa a 'por nuestra cuenta' (ver _to_lab_persona). 'Descuentan' no se cambia: '¿Me
                        # descuentan si son 100?' ya se bloquea por la cifra, y 'descontamos' la eximiría como umbral.
                        "pagan": "pagamos", "cubren": "cubrimos", "absorben": "absorbemos"}
_USTEDES_RE = re.compile(r"\b(?:" + "|".join(sorted(_USTEDES_TO_NOSOTROS, key=len, reverse=True)) + r")\b")
_THEIR_ACCOUNT_RE = re.compile(r"\b((?:corre|corren|va|van|queda|quedan|seria|sería|es)\s+(?:por|a)\s+)su\s+"
                               r"(cuenta|cargo)\b|\bpor\s+cuenta\s+de\s+ustedes\b")

# Ronda 5: el cliente que habla de sí mismo en plural ('Estamos en Monterrey', 'Nosotros pagamos el envío', 'Los
# recogemos nosotros') da un dato suyo; su 'nosotros' se lee como 'tú' antes de pasar el 'ustedes' a 'nosotros', para
# que las reglas, escritas en el 'nosotros' del laboratorio, no lo tomen como afirmación del bot.
_NOT_WE_WORDS = (r"(?:proximos|ultimos|minimos|maximos|optimos|legitimos|intimos|anonimos|animos|centimos|racimos|"
                 r"primos|reclamos|prestamos|ramos|tramos|extremos|supremos|remos|alamos|\w*gramos)")
_CLIENT_WE_RE = re.compile(r"\b(?:nosotr[oa]s|nuestr[oa]s?|nos|\w{2,}(?:amos|emos|imos))\b")
_WE_TO_YOU = {"somos": "eres", "vamos": "vas", "estamos": "estás", "podemos": "puedes", "tenemos": "tienes",
              "queremos": "quieres", "venimos": "vienes", "decimos": "dices", "pedimos": "pides", "seguimos": "sigues",
              "contamos": "cuentas", "encontramos": "encuentras", "volvemos": "vuelves", "devolvemos": "devuelves",
              "hemos": "has", "damos": "das", "vemos": "ves"}


def _client_we_to_you(text: str) -> str:
    """'nosotros pagamos el envío' -> 'tú pagas el envío' (texto del cliente, en minúsculas)."""
    def swap(m: re.Match[str]) -> str:
        word = m.group(0)
        plain = strip_accents(word)
        if plain in ("nosotros", "nosotras"):
            return "tú"
        if plain.startswith("nuestr"):
            return "tus" if plain.endswith("s") else "tu"
        if plain == "nos":
            return "te"
        if re.fullmatch(_NOT_WE_WORDS, plain):
            return word
        if plain in _WE_TO_YOU:
            return _WE_TO_YOU[plain]
        return word[:-4] + ("as" if plain.endswith("amos") else "es")
    return _CLIENT_WE_RE.sub(swap, text)


def _to_lab_persona(text: str) -> str:
    """Pregunta o dato del cliente leído como afirmación del laboratorio: su 'nosotros' pasa a 'tú' y su 'ustedes' a
    'nosotros' ('¿Están en Monterrey?' -> 'estamos en monterrey'; 'Estamos en Monterrey' -> 'estás en monterrey')."""
    text = _USTEDES_RE.sub(lambda m: _USTEDES_TO_NOSOTROS[m.group(0)], _client_we_to_you(text))
    # Ronda 6 (r5-G1-integrador#5): '¿El envío corre por su cuenta?' -> 'el envío corre por nuestra cuenta'.
    return _THEIR_ACCOUNT_RE.sub(lambda m: f"{m.group(1)}nuestr{'a' if m.group(2) == 'cuenta' else 'o'} {m.group(2)}"
                                 if m.group(1) else "por nuestra cuenta", text)


# Ronda 5: una coletilla ('Ustedes están en Monterrey, ¿verdad?', 'Les mando las ONT el lunes, ¿está bien?') pregunta por
# lo que va antes de ella.
_TAG_Q_RE = re.compile(r"(?:verdad|no|cierto|correcto|s[ií]|va|sale|ok|okay|vale|est[aá]\s+bien|(?:te|les)\s+parece|"
                       r"de\s+acuerdo|o\s+no|me\s+explico|es\s+correcto|es\s+as[ií]|as[ií]\s+es|(?:te|les)\s+late|"
                       r"qu[eé]\s+(?:dices|opinas))")


def _proposal_parts(context_acc: str) -> list[tuple[str, bool]]:
    """(pedazo, ¿es pregunta?) de lo que propone el cliente: cada pregunta ('¿Me lo dejan en 300?' -> 'me lo dejan en
    300') o, si no pregunta nada, cada oración del mensaje ('Me lo dejas en 300 y te mando 50')."""
    if "?" not in context_acc:
        return [(s.strip(), False) for s in _sentences(context_acc) if s.strip(" .!¡")]
    parts: list[tuple[str, bool]] = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", context_acc):
        if "?" not in sentence:
            continue
        start = sentence.rfind("¿", 0, sentence.find("?"))
        q = sentence[start + 1:] if start >= 0 else sentence
        pieces = [p.strip(" ¿?") for p in q.split("?") if p.strip(" ¿?")]
        if start > 0 and pieces and _TAG_Q_RE.fullmatch(pieces[0].strip(" ,.!¡")):
            pieces[0] = sentence[:start].strip(" ,;:.¡!")
        parts += [(p, True) for p in pieces if p]
    return parts


# Ronda 5 (regresión de G2a-16): la acción con fecha del propio cliente no es un plazo del laboratorio: avisar o mandar
# datos ('¿Te paso los datos mañana?', '¿Les escribo el lunes?', '¿Puedo mandarte el modelo en 2 horas?') no se revisa
# como plazo, y una visita ('¿Puedo llevarlos el domingo?', 'Nosotros los llevamos el lunes') se revisa como día de
# recepción de la KB. Si en el mismo pedazo el laboratorio hace algo ('…y me las regresan el viernes'), sí es plazo.
_COMM_STEM = (r"(?:escrib|mand|envi|reenvi|compart|confirm|marc|llam|avis|habl|contact|respond|contest|report|deposit|"
              r"pag|transfier|transfer)")
_INFO_NOUN = (r"(?:datos|modelos?|info\w*|fotos?|cantidad|numeros?|ubicacion|direccion|detalles|lista\w*|series?|"
              r"correos?|archivos?|videos?|marcas?)")
_INFO_OBJECT = rf"(?:(?:los|el|la|las|tus|mis|unos|unas|un|una)\s+)?{_INFO_NOUN}\b"
_CLIENT_LEAD = r"^\W*(?:(?:y|pues|entonces|ok|bueno|oye|manana|hoy|luego|yo|nosotr[oa]s)\W+){0,4}"
_CLIENT_MODAL = (r"\b(?:puedo|podria|quiero|queria|voy\s+a|vamos\s+a|podemos|podriamos|queremos|necesito|necesitamos|"
                 r"tengo\s+que|tenemos\s+que|debo|debemos)\s+(?:(?:te|le|les|se|l[oa]s?)\s+)?")
_CLIENT_COMM_RE = re.compile(
    rf"\b(?:te|le|les|se\s+l[oa]s?)\s+(?:l[oa]s?\s+)?{_COMM_STEM}(?:o|io|amos|emos|imos)\b"
    rf"|\b(?:te|le|les|se\s+l[oa]s?)\s+(?:l[oa]s?\s+)?pas(?:o|amos)\s+{_INFO_OBJECT}"
    rf"|{_CLIENT_MODAL}{_COMM_STEM}(?:ar|er|ir)(?:me|te|le|les|nos|se)?(?:l[oa]s?)?\b"
    rf"|{_CLIENT_MODAL}pasar(?:te|le|les)?(?:l[oa]s?)?\s+{_INFO_OBJECT}"
    rf"|{_CLIENT_LEAD}{_COMM_STEM}(?:o|io|amos|emos|imos)\b"
    rf"|\b(?:yo|nosotr[oa]s)\s+(?:te\s+|les?\s+)?{_COMM_STEM}(?:o|io|amos|emos|imos)\b")
_PASS_INFO_RE = re.compile(rf"\bpas(?:o|amos|ar(?:te|le|les)?(?:l[oa]s?)?)\s+{_INFO_OBJECT}")
_VISIT_STEM = r"(?:llev|dej|lleg|visit|entreg|pas)"
_CLIENT_VISIT_RE = re.compile(
    rf"\b(?:te|le|les|se\s+l[oa]s?|l[oa]s?)\s+(?:l[oa]s?\s+)?{_VISIT_STEM}(?:o|amos|emos|imos)\b"
    rf"|{_CLIENT_MODAL}(?:{_VISIT_STEM}(?:ar|er|ir)(?:me|te|le|les|nos|se)?(?:l[oa]s?)?|ir)\b"
    rf"|{_CLIENT_LEAD}(?:{_VISIT_STEM}(?:o|amos|emos|imos)|voy|vamos)\b"
    rf"|\b(?:yo|nosotr[oa]s)\s+(?:(?:te|les?|l[oa]s?)\s+){{0,2}}{_VISIT_STEM}(?:o|amos|emos|imos)\b")
# Recoger los equipos supone que ya están listos: eso sí es un plazo del laboratorio ('¿Paso por ellas el viernes?').
_CLIENT_PICKUP_RE = re.compile(r"\brecog\w*|\brecoj\w*|\bpas(?:o|amos|ar)\s+(?:a\s+recog\w*|por\s+(?:ell[oa]s|l[oa]s|"
                               r"mis|tus|sus|el|la)\b)")
# El laboratorio (o el bot) hace algo en el mismo pedazo: 'me las regresan', 'me mandas la cotización', 'ustedes…'.
_LAB_ACT_RE = re.compile(
    r"\bustedes\b"
    r"|\b(?:me|nos|te|se|le|les|l[oa]s?)\s+(?:(?:l[oa]s?|les?)\s+)?(?!(?:tambien|bien|quien|orden|imagen|volumen|examen|"
    r"origen|resumen|almacen|plan|tan|san)\b)\w{2,}(?:an|en)\b"
    r"|\b(?:me|nos)\s+(?:l[oa]s?\s+)?\w{2,}(?:as|es)\b"
    r"|^\W*(?:(?:y|pues|entonces|oye)\W+){0,3}(?!(?:tambien|bien|quien|plan|tan|san|cuan)\b)\w{3,}(?:an|en)\b"
    r"|\b(?:qued|termin|entreg|regres|devuelv|devolv|repar|arregl|tard|tien|teng|sal|salg|revis|diagnostic|cotic|cotiz|"
    r"hag|hac|dej)(?:an|en|aran|eran|iran|arian|erian|irian)\b|\blist[oa]s\b")


# 'No tengo el modelo a la mano, ¿te lo paso mañana?': el clítico concuerda con el dato nombrado antes y no hay equipo
# en medio.
_PASS_CLITIC_RE = re.compile(r"\b(?:te|le|les|se)\s+(l[oa]s?)\s+pas(?:o|amos)\b|\bpasar(?:te|le|les|se)(l[oa]s?)\b")
_INFO_NP_RE = re.compile(rf"\b(el|la|los|las|tus|mis|tu|mi)\s+{_INFO_NOUN}\b")
_EQUIP_WORD_RE = re.compile(r"\b(?:onts?|olts?|stbs?|onus?|equipos?|decodificador\w*|decos?|tarjetas?|modems?|"
                            r"routers?|chasis|placas?|aparatos?|unidades|piezas)\b")
_ARTICLE_CLITIC = {"el": {"lo"}, "la": {"la"}, "los": {"los"}, "las": {"las"}, "tus": {"los", "las"},
                   "mis": {"los", "las"}, "tu": {"lo", "la"}, "mi": {"lo", "la"}}


def _info_clitic(plain: str, context_plain: str) -> bool:
    """¿'te lo paso' retoma un dato que el cliente nombró antes ('el modelo', 'los datos')?"""
    m = _PASS_CLITIC_RE.search(plain)
    if not m:
        return False
    clitic = m.group(1) or m.group(2)
    at = context_plain.find(plain)
    before = context_plain[:at + m.start()] if at >= 0 else plain[:m.start()]
    nps = list(_INFO_NP_RE.finditer(before))
    if not nps:
        return False
    last = nps[-1]
    return clitic in _ARTICLE_CLITIC[last.group(1)] and not _EQUIP_WORD_RE.search(before[last.end():])


def _client_timing(plain: str, context_plain: str = "") -> str:
    """'visita', 'propio' (aviso o envío de datos del cliente) o '' para un pedazo de la propuesta (sin acentos)."""
    if _LAB_ACT_RE.search(plain) or _USTEDES_RE.search(plain) or _CLIENT_PICKUP_RE.search(plain):
        return ""
    if _info_clitic(plain, context_plain):
        return "propio"
    if _CLIENT_VISIT_RE.search(_PASS_INFO_RE.sub(" ", plain)):  # 'te paso los datos' no es una visita
        return "visita"
    return "propio" if _CLIENT_COMM_RE.search(plain) else ""


# '¿Reciben el lunes?', '¿Abren el sábado?': el día también es de recepción, salvo que el pedazo hable de la entrega.
_RECEPTION_Q_RE = re.compile(r"\b(?:reciben|abren|atienden|estan\s+abiertos)\b")
_DELIVERY_RE = re.compile(r"\b(?:entreg|regres|devolv|devuelv|termin|repar|arregl|diagnostic|cotiz)\w*|\blist[oa]s?\b")


def _reception_view(plain: str) -> str:
    """'puedo llevarlos el lunes' -> 'puedo llevarlos el lunes recibimos': la fecha de una visita del cliente se revisa
    como día de recepción de la KB (G2b-17) y no como plazo de entrega."""
    plain = re.sub(r"\b(?:entreg|regres|devolv|devuelv|termin)\w*|\blist[oa]s?\b", " ", plain)
    for end in sorted({m.end() for rx in DATE_RES for m in rx.finditer(plain)}, reverse=True):
        plain = plain[:end] + " recibimos" + plain[end:]
    return plain


def _proposal_views(context_acc: str, reception_known: bool) -> tuple[str, str]:
    """(propuesta para cifras, gratuidad, promesas y afirmaciones; propuesta para plazos, sin acentos). Ver
    _client_timing: el dato de una visita (sin pregunta) solo se compara si la KB tiene el horario de recepción."""
    full: list[str] = []
    timing: list[str] = []
    for raw, asked in _proposal_parts(context_acc):
        # Ronda 8 (r7gb-pago-acepta-03): la forma de pago elíptica ('¿Se puede con tarjeta?', '¿Y con tarjeta?', '¿Con
        # tarjeta se puede?') propone pagar con ella.
        ellipsis = _PAY_ELLIPSIS_RE.fullmatch(strip_accents(raw).lower())
        converted = (f"se puede pagar con {ellipsis.group('form')}" if ellipsis
                     else _to_lab_persona(raw).rstrip(" ."))
        if not converted.strip():
            continue
        full.append(converted + ".")
        kind = _client_timing(strip_accents(raw), strip_accents(context_acc))
        if kind == "propio" or (kind == "visita" and not asked and not reception_known):
            continue
        plain = strip_accents(converted)
        reception = kind == "visita" or (_RECEPTION_Q_RE.search(strip_accents(raw)) and not _DELIVERY_RE.search(plain))
        timing.append((_reception_view(plain) if reception else plain) + ".")
    return " ".join(full), " ".join(timing)


# Ronda 5 (integración #0): la aceptación con contenido ('Sí, te lo dejamos en ese precio', 'Va, en ese precio te lo
# dejamos', 'Trato hecho', 'De acuerdo, te respetamos ese precio', 'Sí, por esa cantidad se los reparamos', 'Claro,
# también recibimos ese día', 'Sí, a esa hora todavía recibimos', 'Ahí te esperamos') retoma la propuesta del cliente
# igual que el 'sí' a secas; también 'Así es.' Sobre el texto sin acentos.
_ACCEPT_ANAPHORA_RE = re.compile(
    r"\b(?:es(?:e|a|os|as)|dich[oa]s?)\s+(?:mism[oa]s?\s+)?(?:precios?|costos?|montos?|cantidad(?:es)?|cifras?|tarifas?|"
    r"presupuestos?|importes?|pagos?|descuentos?|plazos?|tiempos?|dias?|fechas?|horas?|horarios?|semanas?|garantias?|"
    r"condiciones|terminos|propuestas?|ofertas?|tratos?)\b"
    r"|\b(?:aqui|aca)\s+(?:te|los|las|nos)\s+(?:esperamos|vemos|recibimos|atendemos)\b"
    r"|\b(?:te|los|las)\s+(?:esperamos|vemos|recibimos|atendemos)\s+(?:ahi|alli|alla|aqui|aca)\b"
    # Ronda 6 (r5-G3-integrador#b): el lugar retomado con 'ahí' ('¿Tienen sucursal en Monterrey?' -> 'Sí, ahí tenemos
    # una', 'Sí, ahí estamos', 'Claro, ahí nos encuentras').
    # Ronda 7: grupo 'place'. Si el lugar nombrado más cerca antes del 'ahí' es el de la KB ('Estamos en la Ciudad de
    # México y ahí recibimos'), no retoma la propuesta (ver _accepts_proposal). También 'Sí, tenemos una.', 'Claro,
    # contamos con una.', 'Sí, ahí también.' y 'Sí, también allá.' como cláusula completa.
    # Ronda 8 (r7gb-sedes-04): también con un pronombre entre el 'ahí' y el verbo ('Estamos en la Ciudad de México y
    # ahí te atendemos', '…; ahí los recibimos', 'Allá te esperamos'); 'aquí te esperamos' sigue fuera del grupo.
    r"|(?P<place>\b(?:ahi|alli|alla)\s+(?:(?:tambien|mismo|_si_|si)\s+)?(?:(?:te|los|las|lo|la|nos)\s+)?(?:tenemos|"
    r"estamos|contamos\s+con|esperamos|vemos|nos\s+encontramos|nos\s+ubicamos|nos\s+encuentras|nos\s+puedes\s+encontrar|"
    r"abrimos|atendemos|recibimos|seguimos)\b"
    r"|\b(?:tenemos|estamos|contamos\s+con)\s+(?:(?:una|uno|oficina|sucursal|presencia|sede)\s+)?(?:ahi|alli|alla)\b"
    # Ronda 8 (r7gb-sedes-05): grupo 'bare'. 'Tenemos una, pero está en la Ciudad de México' no acepta: lo que sigue en
    # la oración nombra primero el lugar de la KB (ver _accepts_proposal).
    r"|(?P<bare>^\W*(?:(?:si|_si_)\s+)?(?:tambien\s+)?(?:tenemos|contamos\s+con)\s+(?:una|uno|otra|otro)\W*$)"
    r"|^\W*(?:(?:si|_si_)\s+)?(?:(?:ahi|alli|alla)\s+tambien|tambien\s+(?:ahi|alli|alla)|"
    r"en\s+el\s+(?:centro|norte|sur|oriente|poniente))\W*$)"
    r"|\basi\s+(?:te|se)\s+(?:l[oa]s?\s+)?(?:dejamos|respetamos|queda|quedan|hacemos|cobramos|cerramos)\b"
    r"|\blo\s+que\s+(?:me\s+)?(?:propones|pides|ofreces|comentas|mencionas|dices)\b"
    r"|\b(?:quedamos|cerramos)\s+(?:en\s+)?(?:eso|asi)\b|\btrato\s+hecho\b|^\W*hecho\W*$"
    r"|^\W*asi\s+es\b(?!\s+(?:como|el|la|los|las|que|nuestro|nuestra|nuestros|nuestras|para)\b)"
    r"|\b(?:es[eao]|est[eao])\s+es\s+(?:el|la)\s+(?:precio|costo|monto|tarifa|cantidad|dia|fecha|hora|horario|plazo)\b")
_ACCEPT_CLAUSE_SPLIT_RE = re.compile(r",\s*|;\s*|:\s*|\s+y\s+|\s+pero\s+|\s+aunque\s+")
_ACCEPT_NEG_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|jamas|imposible)\b")
_ACCEPT_TOPIC_WORDS = frozenset("en por sobre con de del a al para respecto el la lo los las y si sí claro ok va pues "
                                "bueno sale perfecto".split())
_YES_START_ACC_RE = re.compile(rf"^[\W_]*+(?:(?!{_YES_WORD}\b){_YES_FILLER}\b[\s,¡!]++)*+"
                               rf"{_YES_WORD.replace('s[ií]|', 'sí|', 1)}\b")
_ECHO_FREE_WORDS = frozenset("ese esa eso esos esas ahi alli aqui aca entonces todavia tambien igual mismo misma dia hora "
                             "fecha precio cantidad monto puedes podras adelante esperamos recibimos".split())


def _echoes_proposal(rest: str, proposal: str, raw: str) -> bool:
    """¿Lo que sigue al 'sí' ('Sí, sí abrimos', 'Claro, también recibimos') solo repite la propuesta del cliente? Cada
    palabra es relleno, anáfora o palabra de la propuesta (o la forma de 'nosotros' de su verbo: 'abren' -> 'abrimos'), y
    al menos una viene de la propuesta. Todo sin acentos."""
    words = re.findall(r"[a-z0-9_]+", rest)
    if not words or "no" in words:
        return False
    prop = set(re.findall(r"[a-z0-9]+", proposal)) | set(re.findall(r"[a-z0-9]+", raw))
    echoed = False
    for w in words:
        stem = w[:-4] if len(w) > 6 and w.endswith(("amos", "emos", "imos")) else ""
        if w in prop or (stem and (stem + "an" in prop or stem + "en" in prop)):
            echoed = True
        elif not (w in _ECHO_FREE_WORDS or re.fullmatch(_YES_FILLER, w) or re.fullmatch(_YES_WORD, w)):
            return False
    return echoed


def _accepts_proposal(ta: str, proposal_acc: str, raw_acc: str,
                      home_ref: Callable[..., bool] | None = None) -> bool:
    """¿La respuesta (con acentos, en minúsculas) acepta lo que propone el cliente sin repetirlo? Ver _ACCEPT_ANAPHORA_RE
    y _echoes_proposal. No cuentan la anáfora negada ('A esa hora ya no recibimos'), en pregunta ('¿Te parece ese
    precio?'), remitida al asesor ('Ese precio te lo confirma un asesor') ni en una pregunta indirecta ('Déjame ver si
    se puede en ese precio').

    Ronda 7 (r6v2-FPN-01): `home_ref` recibe el texto (sin acentos) anterior a un 'ahí' de lugar y dice si su
    antecedente es la ubicación de la KB: 'No tenemos sucursal en Guadalajara. Estamos en la Ciudad de México y ahí
    recibimos…' no retoma la sucursal que preguntó el cliente. Ronda 8 (r7gb-sedes-05): para el 'tenemos una' suelto,
    `home_ref('', después)` recibe además el resto de la oración ('Tenemos una, pero está en la Ciudad de México')."""
    proposal, raw = strip_accents(proposal_acc), strip_accents(raw_acc)
    m = _YES_START_ACC_RE.match(ta)
    if m:
        first = re.split(r"[.;!?:\n]", strip_accents(ta[m.end():]), maxsplit=1)[0]
        if _echoes_proposal(first, proposal, raw):
            return True
    seen: list[str] = []  # Ronda 7: lo que va antes de la cláusula, para resolver el 'ahí'
    for sentence_acc in _sentences(ta):
        if "?" in sentence_acc or "¿" in sentence_acc:
            seen.append(strip_accents(sentence_acc))
            continue
        # Un 'sí' (con acento: 'si' es condicional) que solo repite la propuesta, al inicio o a media respuesta ('Sí,
        # sí abrimos', 'Claro, esas quedan', 'Esa falla es sencilla, sí quedan').
        for clause_acc in _ACCEPT_CLAUSE_SPLIT_RE.split(sentence_acc):
            ym = _YES_START_ACC_RE.match(clause_acc.strip())
            if ym and not DEFERRAL_RE.search(strip_accents(clause_acc)) and _echoes_proposal(
                    strip_accents(clause_acc.strip()[ym.end():]), proposal, raw):
                return True
        clean = AFFIRMING_NEG_RE.sub(" ", strip_accents(sentence_acc))
        clauses = _ACCEPT_CLAUSE_SPLIT_RE.split(clean)
        for ci, clause in enumerate(clauses):
            # Ronda 8 (r7gb-sedes-05): el 'tenemos una' suelto (grupo 'bare') también se resuelve con lo que le sigue.
            hit = next((h for h in _ACCEPT_ANAPHORA_RE.finditer(clause.strip())
                        if not (h.group("place") and home_ref
                                and (home_ref(" ".join(seen) + " " + clause.strip()[:h.start()]) or (
                                    h.group("bare") and home_ref("", " ".join(clauses[ci + 1:])))))), None)
            seen.append(clause)
            if not hit:
                continue
            if _ACCEPT_NEG_RE.search(clause) or DEFERRAL_RE.search(clause):
                continue
            leftover = set(re.findall(r"[a-z]+", clause.strip()[:hit.start()] + " " + clause.strip()[hit.end():]))
            if not leftover - _ACCEPT_TOPIC_WORDS and DEFERRAL_RE.search(clean):
                continue  # 'Sobre ese precio, un asesor te lo confirma'
            lead = clause.strip()[:hit.start()]
            if any(_INDIRECT_LEAD_RE.search(lead[:si.start()]) for si in re.finditer(r"\bsi\b", lead)):
                continue
            return True
    return False


# Ronda 8 (r7gb-sedes-01/02/10, sucursal-01/05, zona-03): la respuesta acepta la sede o la zona que pregunta el cliente
# con otra forma que el 'sí' a secas. Se lee la primera oración, sin acentos, después del 'sí' ('Sí,', 'Claro,', 'Así
# es,'): 'tenemos una (en Monterrey)', 'hay una', 'tenemos dos', 'tenemos en la CDMX y en Monterrey', 'la tenemos en el
# centro', 'en Monterrey y Guadalajara', 'también en Monterrey', 'en ambas', 'ahí nos encuentras', 'ahí mismo te
# atendemos'. Sin 'sí' solo cuenta la cantidad ('Tenemos una en Monterrey', 'Hay una'). Ver OutputGuardrail._affirmed_site.
_SITE_YES_LEAD_RE = re.compile(r"^[\W_]*+as[ií]\s+es\b")
_SITE_QTY_RE = re.compile(
    r"(?:tambien\s+)?(?:tenemos|contamos\s+con|hay|existen?)\s+(?:tambien\s+)?(?:(?P<qty>una|uno|otra|otro|dos|tres|"
    r"cuatro|cinco|varias|varios|algunas|algunos|muchas|muchos)\b(?!\s+(?:sola|solo|unica|unico)\b)|(?=(?:en|por)\s))")
_SITE_HELD_RE = re.compile(r"(?:tambien\s+)?(?:la|las|lo|los)\s+tenemos\s+(?=(?:en|por|cerca)\b)")
_SITE_THERE_RE = re.compile(r"(?:tambien\s+)?(?:por\s+)?(?:ahi|alli|alla)\b")
_SITE_EN_RE = re.compile(r"(?:tambien\s+)?(?=(?:en|por)\s)")
_SITE_WHERE_RE = re.compile(r"\s*+[,:]?\s*+(?P<where>(?:tambien\s+)?(?:en|por|cerca\s+del?|de|del)\s.*)$")
_SITE_CONTRAST_RE = re.compile(r"\b(?:pero|aunque|sin\s+embargo|solo|solamente|unicamente|nada\s+mas|excepto|salvo)\b")
_SITE_PLURAL = frozenset("otra otro dos tres cuatro cinco varias varios algunas algunos muchas muchos".split())
# Ronda 8: la pregunta por una sede propia ('¿Tienen sucursal en Monterrey?', '¿Hay sucursal…?', '¿Tienen más
# oficinas?', '¿Cuentan con sucursal…?') o por la ubicación con 'ustedes' como sujeto ('¿Están en la CDMX y en
# Monterrey?'); no '¿Mis equipos ya están en…?'. Sobre el texto sin acentos.
_SITE_Q_RE = re.compile(
    r"\b(?:(?:tienen|tendran|hay|habra|cuentan\s+con|manejan|existen?)\s+(?:(?:una|un|alguna|algun|otra|otro|otras|otros|"
    r"mas|tambien|sus|su)\s+){0,3}|(?P<count>cuant[oa]s)\s+)"
    r"(?P<noun>sucursal(?:es)?|oficinas?|sedes?|filial(?:es)?|franquicias?|bodegas?|"
    r"almacen(?:es)?|laboratorios?|talleres?|local(?:es)?|centros?\s+de\s+(?:servicio|atencion|acopio|reparacion)|"
    r"puntos?\s+de\s+(?:recepcion|entrega|acopio)|presencia)\b"
    r"|(?:^|[¿,;])\s*+(?:(?:y|ustedes|tambien)\s+){0,2}(?P<located>estan|se\s+ubican|se\s+encuentran|quedan)\s+"
    r"(?:tambien\s+)?(?:ubicad[oa]s\s+)?(?:en|por)\b")
# Sustantivos de sede que, con 'dos', 'varias' u 'otra', afirman más de una ubicación ('¿Tienen más oficinas?' -> 'Sí,
# tenemos dos'); no 'técnicos' ni 'laboratorio'.
_SITE_MULTI_NOUN_RE = re.compile(r"(?:sucursal|oficina|sede|filial|franquicia|bodega|almacen|local|centro|punto)")
_SITE_LABELS = ("sucursales:", "sedes:", "ubicación:", "cobertura:")


def _site_reply(ta: str) -> tuple[str, str, int, str] | None:
    """(forma, lugar, posición del lugar, cantidad) si la primera oración de la respuesta (con acentos, en minúsculas)
    acepta una sede o una zona: 'bare' ('Sí.'), 'qty' ('Sí, tenemos una en Monterrey', 'Hay una', 'Tenemos dos'), 'held'
    ('Sí, la tenemos en el centro'), 'there' ('Sí, ahí nos encuentras') o 'en' ('Sí, en Monterrey y Guadalajara', 'Así
    es, en Polanco', 'Sí, tenemos en la CDMX y en Monterrey'). El lugar es lo que nombra la respuesta, sin acentos ('en
    monterrey y guadalajara'), o ''. None si no acepta, si niega, si matiza ('pero', 'solo', 'una sola') o si remite
    al asesor."""
    plain = _strip_accents_same_length(ta)
    ym = _YES_START_ACC_RE.match(ta) or _SITE_YES_LEAD_RE.match(ta)
    if ym and re.search(r"\bhay$", plain[:ym.end()]):
        ym = None  # 'Hay una en Monterrey': el 'hay' es la cantidad, no el 'sí'
    start = ym.end() if ym else 0
    while start < len(plain) and plain[start] in " ,;:!¡":
        start += 1
    end = re.search(r"[.;!?\n]|$", plain[start:]).start() + start
    sentence = plain[start:end].rstrip()
    if _ACCEPT_NEG_RE.search(sentence) or _SITE_CONTRAST_RE.search(sentence) or DEFERRAL_RE.search(sentence):
        return None
    if not sentence:
        return ("bare", "", end, "") if ym else None
    m = _SITE_QTY_RE.match(sentence)
    if m:
        w = _SITE_WHERE_RE.match(sentence, m.end())
        if sentence[m.end():].strip(" ,:") and not w:
            return None  # 'Sí, tenemos una oficina de enlace': el sustantivo lo revisan las reglas de sedes
        where = (w.group("where"), start + w.start("where")) if w else ("", end)
        return ("qty" if m.group("qty") else "en", *where, m.group("qty") or "")
    if not ym:
        return None
    m = _SITE_HELD_RE.match(sentence)
    if m:
        return ("held", sentence[m.end():], start + m.end(), "")
    if _SITE_THERE_RE.match(sentence):
        return ("there", "", end, "")
    m = _SITE_EN_RE.match(sentence)
    if m:
        return ("en", sentence[m.start():], start, "")
    return None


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


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]


def _clauses(text: str, splitter: re.Pattern[str] = CLAUSE_SPLIT_RE) -> list[str]:
    return [c for c in splitter.split(text) if c and c.strip()]


def _strip_accents_same_length(text: str) -> str:
    """Sin acentos y con la misma longitud que `text` (un carácter que no se reduce a uno solo se deja igual), para
    que las posiciones en el texto con acentos y en el texto sin acentos coincidan."""
    out = []
    for c in text:
        plain = strip_accents(c)
        out.append(plain if len(plain) == 1 else c)
    return "".join(out)


def _spans(text: str, splitter: re.Pattern[str]) -> list[tuple[int, int]]:
    """Como _clauses, pero con las posiciones de cada pedazo (para ver la frase que sigue a una afirmación)."""
    out, pos = [], 0
    for m in splitter.finditer(text):
        if m.start() > pos and text[pos:m.start()].strip():
            out.append((pos, m.start()))
        pos = max(pos, m.end())
    if text[pos:].strip():
        out.append((pos, len(text)))
    return out


def _protect_abbreviations(text: str) -> str:
    return _ABBR_DOT_RE.sub(lambda m: (m.group(1) or m.group(2) or m.group(3)) + " ", text)


def _value(tok: str) -> int | None:
    tok = tok.strip()
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", tok):
        return int(re.sub(r"[.,]", "", tok))
    if re.fullmatch(r"\d+", tok):
        return int(tok)
    if re.fullmatch(r"\d+[.,]\d+", tok):
        return None  # decimal: '450.00' o '1.5'
    return parse_int(tok)


def is_question(text: str) -> bool:
    """¿El mensaje del cliente pregunta algo? '?' o '¿', un interrogativo al inicio (aun sin acento) o un verbo de
    servicio conjugado ('me las reparan', 'las pueden arreglar')."""
    t = strip_accents(guard_text(text or ""))
    if not t:
        return False
    return ("?" in t or "¿" in t or bool(QUESTION_START_RE.search(t)) or bool(re.search(r"\bsi\s+o\s+no\b", t))
            or bool(_SERVICE_VERB_Q_RE.search(t)))


def other_topic(text: str) -> bool:
    """¿El mensaje trata de otro tema reconocible (envíos, ubicación, horario, pago, garantía, folio...) y no pregunta
    directamente si reparan el equipo?"""
    t = strip_accents(guard_text(text or ""))
    return bool(OTHER_TOPIC_RE.search(t)) and not DIRECT_SERVICE_Q_RE.search(_SUBORDINATE_RE.sub(" ", t))


# D-05 (ronda 4): el reacondicionamiento solo se afirma para un equipo con un servicio *_refurbish en la KB ("Sí,
# también reacondicionamos tarjetas OLT" no; "reacondicionamos ONT y STB" sí). El equipo es el que nombra la cláusula
# después del verbo (hasta el siguiente verbo de servicio), luego el resto de la cláusula y lo de antes; si la cláusula
# no nombra ninguno, el de la cláusula anterior y, si tampoco, el del mensaje del cliente. Lo negado no afirma nada.
REFURBISH_RE = re.compile(r"\breacondicion\w*")
REFURBISH_NEGATED_RE = re.compile(r"\b(?:no|ni|sin)\s+(?:(?:se|lo|la|los|las|les)\s+)?$")
REFURBISH_SCOPE_END_RE = re.compile(r"\b(?:repar|reacondicion|diagnostic|arregl|recuper|reemplaz|revis)\w*")
REFURBISH_EXCLUDED_RE = re.compile(r"\b(?:no|ni|salvo|excepto|menos)\s+(?:(?:para|de|en|a|con)\s+)?"
                                   r"(?:(?:la|las|los|el|tus?|sus?)\s+)?"
                                   r"(?:olt|ont|onu|modem|stb|decodificador|deco)\w*")
EQUIPMENT_MENTION_RES = {"ONT": re.compile(r"\bont\w*|\bonu\w*|\bmodem\w*"),
                         "STB": re.compile(r"\bstb\w*|\bdecodificador\w*|\bdecos?\b"),
                         "OLT": re.compile(r"\bolt\w*")}
# Ronda 5 (integracion#6): 'Reacondicionamos todo tipo de equipo', 'cualquier equipo de red', 'todos nuestros equipos',
# 'equipos de telecomunicaciones': alcance universal, que incluye la OLT si la oración no restringe el tipo.
REFURBISH_UNIVERSAL_RE = re.compile(
    r"\b(?:tod[oa]s?\s+(?:tipo|clase)s?\s+de\s+equipos?|cualquier\s+(?:(?:tipo|clase)\s+de\s+)?equipos?"
    r"|tod[oa]s\s+(?:los|nuestros|sus|tus)\s+equipos|equipos?\s+(?:de\s+)?(?:telecomunicacion\w*|telecom\w*|"
    r"redes|red|fibra\s+optica|fibra|gpon|epon|pon)\b)")


def _equipment_named(text: str) -> set[str]:
    return {et for et, rx in EQUIPMENT_MENTION_RES.items() if rx.search(text)}


# Ronda 6 (reverif-D-05): los sinónimos de cada tipo en la KB (equipment_types.<tipo>.synonyms: 'tarjeta pon', 'tarjeta
# gpon', 'chasis', 'cabecera' para OLT) también nombran el equipo; cada palabra admite plural ('tarjetas PON').
_SYNONYM_RES: dict[tuple[tuple[str, tuple[str, ...]], ...], dict[str, re.Pattern[str]]] = {}


def _synonym_res(types: dict) -> dict[str, re.Pattern[str]]:
    key = tuple(sorted((et, tuple(str(s) for s in (info.get("synonyms") or []) if isinstance(s, str)))
                       for et, info in types.items() if isinstance(info, dict)))
    cached = _SYNONYM_RES.get(key)
    if cached is None:
        cached = {}
        for et, syns in key:
            alts = []
            for syn in syns:
                words = re.findall(r"[a-z0-9]+", strip_accents(guard_text(syn)))
                if words and not (len(words) == 1 and len(words[0]) < 3):
                    alts.append(r"\s+".join(re.escape(w) + r"(?:e?s)?" for w in words))
            if alts:
                cached[et] = re.compile(r"\b(?:" + "|".join(sorted(alts, key=len, reverse=True)) + r")\b")
        if len(_SYNONYM_RES) < 64:
            _SYNONYM_RES[key] = cached
    return cached


def _equipment_named_kb(text: str, synonyms: dict[str, re.Pattern[str]]) -> set[str]:
    return _equipment_named(text) | {et for et, rx in synonyms.items() if rx.search(text)}


# Ronda 6 (reverif-new-D#25): negaciones honestas que no van justo antes del verbo. Antes del sustantivo o del verbo, un
# 'no' con un verbo de servicio de lista cerrada ('No hacemos reacondicionamiento', 'Para OLT no ofrecemos
# reacondicionamiento', 'No contamos con reacondicionamiento', 'No podemos reacondicionar'); 'No te preocupes,
# reacondicionamos' y 'No solo las reparamos, también reacondicionamos' siguen siendo afirmaciones. Después del
# sustantivo, en la misma cláusula y sin conjunción de por medio: 'El reacondicionamiento no aplica a OLT',
# 'Reacondicionar una OLT no es un servicio que ofrezcamos', 'El reacondicionamiento de OLT no lo ofrecemos'.
_REFURB_LIGHT_VERB = (r"(?:hacemos|ofrecemos|damos|manejamos|realizamos|brindamos|prestamos|tenemos|contamos\s+con|"
                      r"aplicamos|incluimos|hay|se\s+(?:hace|hacen|ofrece|ofrecen|da|dan|maneja|realiza|aplica|incluye))")
# Ronda 8 (r7v-readme-04): también el enfático antepuesto ('En ningún caso reacondicionamos OLT', 'Jamás…').
REFURBISH_NEGATED_NOUN_RE = re.compile(
    r"\b(?:no|ni|nunca|tampoco|jamas|en\s++ningun\s++caso|bajo\s++ninguna\s++circunstancia|por\s++ningun\s++motivo|"
    r"de\s++ninguna\s++(?:manera|forma))\s++(?:(?:lo|la|los|las|les|le|se|te)\s++)?(?:(?:podemos|puedo|sabemos|es\s+posible|"
    r"es\s+viable|se\s+puede[n]?)\s++)?(?:" + _REFURB_LIGHT_VERB + r"\s++(?:(?:el|un|ningun|ese|este)\s++)?"
    r"(?:(?:servicio|proceso)\s++de\s++)?)?$")
# Los verbos de la lista son de primera del plural o impersonales; 'aplica' e 'incluye' solo con el equipo o el final de
# la cláusula después ('no aplica a OLT', no 'no aplica costo extra'); 'es un servicio' solo con su relativo ('que
# ofrezcamos'). Lo que restringe la negación ('no es posible sin diagnóstico', 'no está disponible hasta…') no cuenta.
_REFURB_EQUIP_AHEAD = (r"(?=\s*+(?:$|[,;:)]|(?:(?:a|al|para|en|con)\s++)?(?:(?:las|los|la|el|tus|sus)\s++)?"
                       r"(?:tarjetas?\s++)?(?:olt|ont|onu|stb|modem|deco|decodificador|equipos?|cabecera|chasis)\w*))")
REFURBISH_NEGATED_AFTER_RE = re.compile(
    r"(?:\s++(?!(?:y|e|pero|aunque|sino|que|si|no|solo)\b)[a-z]++){0,5}?\s++no\s++(?:(?:lo|la|los|las|se|le|les)\s++)?"
    r"(?:(?:ofrecemos|ofrezcamos|ofrece|ofrecen|hacemos|hagamos|hace|hacen|manejamos|manejemos|maneja|tenemos|"
    r"tengamos|realizamos|realicemos|damos|demos|brindamos|brindemos|incluimos|incluyamos)\b"
    r"|(?:aplica|aplican|aplicamos|incluye|incluyen)\b" + _REFURB_EQUIP_AHEAD +
    r"|esta\s+disponible\b|(?:forma|es)\s+parte\s+de\s+(?:nuestros\s+servicios|los\s+servicios|nuestro\s+catalogo"
    r"|lo\s+que\s+(?:ofrecemos|hacemos|manejamos))\b"
    r"|es\s+(?:un\s+servicio|una\s+opcion|algo)\s+que\s+(?:(?:se|nosotros)\s+)?(?:ofre\w+|hag\w+|manej\w+|teng\w+|"
    r"realic\w+|brind\w+|demos|inclu\w+|apliqu\w+)"
    r"|es\s+(?:posible|viable|aplicable)\b)"
    r"(?!\s++(?:solo|solamente|unicamente|sin|hasta|antes|mientras|siempre|en\s+todos|para\s+todos|en\s+cualquier|"
    r"por\s+ahora\s+sin|tan|tanto|muy|nada|todavia\s+sin)\b)")
# Tras una negación antes del verbo, lo que la restringe en la misma cláusula ('No podemos reacondicionar tu OLT sin
# diagnóstico', 'No hay reacondicionamiento de OLT que no hagamos') la convierte en afirmación.
_REFURB_NEG_EXCEPT_RE = re.compile(r"^[^,;]{0,80}?\b(?:sin|hasta|antes\s+de|mientras|a\s+menos|salvo|excepto|"
                                   r"que\s+no|solo|solamente|unicamente)\b")
# Ronda 6 (reverif-new-D#25): el objeto antepuesto y retomado por un clítico es el alcance del verbo ('Las ONT las
# reacondicionamos y las OLT las reparamos'). El tema empieza tras el último signo de puntuación o el último verbo en
# primera del plural ('Las OLT las reparamos a nivel componente y las ONT las reacondicionamos').
_REFURB_CLITIC_END_RE = re.compile(r"\b(?:las|los|la|lo|les)\s++(?:(?:_?si_?|tambien|ya|solo)\s++)?$")
_REFURB_TOPIC_CUT_RE = re.compile(r"[,:]|\b\w+(?:amos|emos|imos)\b")
# Tras el verbo, el alcance acaba donde empieza otra cláusula con su propio objeto antepuesto y clítico ('…y las OLT
# las reparamos'): ese equipo es del verbo siguiente.
_REFURB_NEW_TOPIC_RE = re.compile(r"(?:,|\by\b|\be\b|\bpero\b|\bmientras\s+que\b|\ben\s+cambio\b)\s*+(?:a\s++)?"
                                  r"(?:las|los|la|el|tus|sus)\s++(?:[a-z0-9]++\s++){1,4}(?:(?:_?si_?|tambien|no)\s++)?"
                                  r"(?:las|los|la|lo|les)\s*+$")
# Ronda 6 (reverif-D-05): anáfora del verbo ('las reacondicionamos', 'reacondicionarlas'): sin equipo en la respuesta
# ni en el mensaje actual, retoma el último equipo que nombró el cliente en la conversación.
_REFURB_ENCLITIC_RE = re.compile(r"(?:ar|ando|ado)(?:se)?(?:l[oa]s?|les)$")
# Ronda 7 (r6v2-FN6-06/07): la negación del reacondicionamiento solo cuenta si lo que queda de la cláusula después del
# verbo negado (o entre el sustantivo y el 'no') es el equipo, un determinante o un adverbio de tiempo. Un complemento
# que la restringe afirma el servicio para lo demás: 'no lo hacemos a medias', 'no lo ofrecemos por separado', 'no
# aplica a OLT con daño físico', 'No hay reacondicionamiento de OLT como el nuestro', 'de baja calidad'.
_REFURB_NEG_STOP_RE = re.compile(r"[,;:()]|\b(?:y|e|o|ni|pero|sino|aunque|mientras|porque|pues|ya\s++que|solo|"
                                 r"solamente|unicamente)\b")
_REFURB_NEG_FILLER_RE = re.compile(
    # Negación enfática ('de ninguna manera', 'en absoluto', 'para nada') y el equipo usado o de retiro, que es el
    # que se reacondiciona: 'No reacondicionamos OLT usadas' sigue siendo una negación completa. Ronda 8
    # (r7v-ga-reacond-neg-01 y r7v-readme-04): las frases de varias palabras van antes que 'en' o 'de' sueltos ('en
    # este momento', 'de momento' dejaban 'momento'); también cuentan 'bajo ninguna circunstancia', 'por ningún
    # motivo', 'jamás', 'definitivamente', el lugar propio ('aquí', 'en nuestro laboratorio', 'en RAM Electronics',
    # que llega como 'en la empresa') y 'de ningún fabricante', 'de clientes', 'de terceros'.
    r"\b(?:(?:(?:bajo|por|en|de)\s++)?ningun[oa]?\s++(?:manera|forma|modo|circunstancia|concepto|motivo|razon|caso)|"
    r"en\s++absoluto|para\s++nada|usad[oa]s?|de\s++(?:segunda\s++mano|retiro|uso)|"
    r"por\s++(?:ahora|el\s++momento|lo\s++pronto|hoy)|de\s++momento|en\s++este\s++momento|"
    r"en\s++(?:el|nuestro|este)\s++(?:laboratorio|taller)|en\s++la\s++empresa|aqui|aca|"
    r"de\s++(?:nuestros\s++)?clientes|de\s++terceros|para\s++nadie|a\s++nadie|jamas|definitivamente|"
    r"a|al|para|en|con|de|del|las|los|la|el|lo|le|les|tus|sus|tu|su|una|un|unas|unos|es[ae]s?|est[ae]s?|"
    r"tipos?|clases?|equipos?|tarjetas?|marcas?|modelos?|fabricantes?|casos?|ningun[oa]?s?|tampoco|nunca|"
    r"como\s++(?:servicio|tal)|tod[oa]\s++(?:tipo|clase)|cualquier|"
    r"actualmente|todavia|aun|hoy(?:\s++en\s++dia)?)\b")
# La marca o el modelo del cliente tampoco restringen la negación ('No reacondicionamos OLT Huawei MA5800-X7').
_REFURB_NEG_NEUTRAL_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(b) for b in sorted(BRAND_VOCAB, key=len, reverse=True)) + r")\b"
    r"|\b(?=[a-z-]{0,20}+\d)(?=[0-9-]{0,20}+[a-z])[a-z0-9][a-z0-9-]{0,30}+")
# 'No es que no hagamos reacondicionamiento' es una afirmación.
_REFURB_DOUBLE_NEG_RE = re.compile(r"\bno\s++(?:es|significa|quiere\s++decir)\s++que\s++(?:no|ni)\b")
# Ronda 7 (r6v2-FPN-03): la pregunta por la definición del servicio ('¿Qué es el reacondicionamiento?', 'Explícame el
# reacondicionamiento', '¿En qué consiste?') no retoma el equipo del historial; un clítico de la respuesta sí.
_REFURB_DEFINITION_Q_RE = re.compile(
    r"\b(?:que\s++(?:es|son|significa|incluye|implica|abarca|comprende|contempla|lleva|conlleva|hacen\s++en)|"
    r"en\s++que\s++consiste|como\s++(?:es|funciona|se\s++hace)|explica\w*+|expliques|de\s++que\s++se\s++trata)\s++"
    r"(?:[a-z]++\s++){0,3}?reacondicion")
# Ronda 8 (r7v-ga-reacond-def-01): la definición solo apaga la pregunta por el servicio si es lo único que se pregunta.
# Otra pregunta (sí o no) que retoma el servicio para el equipo del cliente lo sigue preguntando: '¿Qué es eso del
# reacondicionamiento? ¿Aplica para mis tarjetas?', '¿Se los hacen?', '¿Me lo pueden hacer?', '… y me lo hacen?'. Una
# pregunta abierta ('¿Qué le hacen al equipo?', '¿Cuánto tarda?') no retoma el equipo.
_REFURB_APPLY_Q_RE = re.compile(
    r"\breacondicion|\baplic(?:a|an|aria|arian|ara)\b"
    r"|\b(?:me|te|se|nos|les?)\s++(?:l[oa]s?\s++)?(?:(?:pueden|podrian|puedes|podrias|van\s++a)\s++)?"
    r"(?:hac|realiz|aplic)[a-z]*+"
    r"|\bl[oa]s?\s++(?:(?:pueden|podrian|van\s++a)\s++)?(?:hacen|harian|hacer|realizan|ofrecen|manejan|aplican)\b"
    r"|\b(?:hacer|realizar|aplicar)(?:se|me|nos)?(?:l[oa]s?|les?)\b"
    r"|\b(?:hacen|harian|realizan|ofrecen|manejan|aplican)\s++(?:eso|esto|ese|este)\b")
_OPEN_Q_START_RE = re.compile(r"\s*+(?:y\s++)?(?:que|como|cuant[oa]s?|cual(?:es)?|cuando|donde|(?:en|de|por|para)\s++"
                              r"(?:que|cual(?:es)?|cuant[oa]s?))\b")


def _refurb_asked(ctx: str) -> bool:
    """¿El mensaje del cliente pregunta por el reacondicionamiento (y no solo por su definición)?"""
    if not REFURBISH_RE.search(ctx):
        return False
    if not _REFURB_DEFINITION_Q_RE.search(ctx):
        return True
    rest = _REFURB_DEFINITION_Q_RE.sub(" ", ctx)
    return any(_REFURB_APPLY_Q_RE.search(s) and not _OPEN_Q_START_RE.match(s) for s in re.split(r"[.?!¿\n]+", rest))


# Verbos de otro servicio: 'tus OLT se reparan a nivel componente' no es el alcance del reacondicionamiento.
_REFURB_OTHER_SERVICE_RE = re.compile(r"\b(?:repar|arregl|diagnostic|recuper|compon)\w*")
_REFURB_DENIAL_RE = re.compile(r"\b(?:no|ni|tampoco|salvo|excepto|menos|sin)\b")
_REFURB_SCOPE_CUE_RE = re.compile(
    r"\b(?:solo|solamente|unicamente|exclusivamente|nada\s++mas|aplic(?:a|an|amos)|es\s++para|esta\s++disponible|"
    r"(?:lo|la)\s++(?:hacemos|ofrecemos|damos|manejamos|realizamos|brindamos|aplicamos)|"
    r"se\s++(?:hace|ofrece|aplica|realiza|da))\b")
_REFURB_ADDITIVE_RE = re.compile(r"\b(?:tambien|ademas|igual(?:mente)?|asimismo|aparte)\b")
_REFURB_ONLY_LEAD_RE = re.compile(r"\s*+(?:solo|solamente|unicamente|exclusivamente|nada\s++mas)\b")
_REFURB_ELLIPSIS_FILLER_RE = re.compile(r"\b(?:y|e|sino|a|al|de|del|para|con|las|los|la|el|tus|sus|tu|su|"
                                        r"tarjetas?|equipos?)\b")


def _refurb_neg_only(fragment: str, synonyms: dict[str, re.Pattern[str]]) -> bool:
    """Ronda 7: ¿`fragment` (hasta el fin de la cláusula) solo nombra equipos, determinantes o tiempo? Mira a lo más
    160 caracteres: una cláusula más larga sin corte no es solo el equipo, y el costo no crece con la respuesta."""
    fragment = fragment[:160]
    # Ronda 8 (r7v-ga-reacond-solo-01): 'No reacondicionamos solo ONT y STB, también OLT' niega la exclusividad, no el
    # servicio: el 'solo' pegado al verbo y seguido de un equipo no corta la negación, la invalida.
    if (only := _REFURB_ONLY_LEAD_RE.match(fragment)) and any(
            rx.search(fragment[only.end():only.end() + 40]) for rx in (*EQUIPMENT_MENTION_RES.values(),
                                                                    *synonyms.values())):
        return False
    stop = _REFURB_NEG_STOP_RE.search(fragment)
    rest = fragment[:stop.start()] if stop else fragment
    for rx in (*EQUIPMENT_MENTION_RES.values(), *synonyms.values(), _REFURB_NEG_NEUTRAL_RE):
        rest = rx.sub(" ", rest)
    return not re.sub(r"[\W_]+", "", _REFURB_NEG_FILLER_RE.sub(" ", rest))


def _refurb_ellipsis(clause: str, synonyms: dict[str, re.Pattern[str]]) -> set[str]:
    """Ronda 8 (r7v-ga-reacond-solo-01): equipos de una cláusula sin verbo que se suma al reacondicionamiento afirmado
    en la anterior ('Reacondicionamos ONT y STB: también OLT.', '…; las OLT también.', '… También OLT.')."""
    if not _REFURB_ADDITIVE_RE.search(clause) or not (found := _equipment_named_kb(clause, synonyms)):
        return set()
    rest = _REFURB_ELLIPSIS_FILLER_RE.sub(" ", _REFURB_ADDITIVE_RE.sub(" ", clause[:160]))
    for rx in (*EQUIPMENT_MENTION_RES.values(), *synonyms.values(), _REFURB_NEG_NEUTRAL_RE):
        rest = rx.sub(" ", rest)
    return set() if re.sub(r"[\W_]+", "", rest) else found


def _refurb_named_scope(t: str, synonyms: dict[str, re.Pattern[str]]) -> tuple[set[str], set[str]]:
    """Ronda 7 (r6v2-FPN-03): equipos que la respuesta nombra como alcance del servicio (sin negar ni hablar de otro
    servicio) y los que nombra negados o excluidos ('No aplica a OLT', 'no para OLT')."""
    named: set[str] = set()
    denied: set[str] = set()
    for piece in re.split(r"[.;:!?\n,]+", t):
        found = _equipment_named_kb(piece, synonyms)
        if not found:
            continue
        if _REFURB_DENIAL_RE.search(piece):
            denied |= found
        # Ronda 8 (r7v-ga-reacond-alcance-01): acota el servicio solo si lo nombra o lo retoma ('Solo lo ofrecemos
        # para ONT y STB', 'aplica a ONT y STB', 'lo hacemos con ONT y STB') y no lo suma a otro equipo: 'también
        # atendemos ONT y STB', 'recibimos ONT y STB' o 'Trabajamos ONT y STB' no acotan nada.
        elif not _REFURB_ADDITIVE_RE.search(piece) and (REFURBISH_RE.search(piece) or (
                _REFURB_SCOPE_CUE_RE.search(piece) and not _REFURB_OTHER_SERVICE_RE.search(piece))):
            named |= found
    return named, denied


def _refurb_topic(head: str, synonyms: dict[str, re.Pattern[str]]) -> set[str]:
    m = _REFURB_CLITIC_END_RE.search(head)
    if not m:
        return set()
    before = head[:m.start()]
    cuts = list(_REFURB_TOPIC_CUT_RE.finditer(before))
    if cuts:
        before = before[cuts[-1].end():]
    return _equipment_named_kb(before, synonyms)


def _recent_equipment(conv: str, synonyms: dict[str, re.Pattern[str]]) -> set[str]:
    """Equipo de la línea más reciente de `conv` (mensajes previos del cliente) que nombra alguno."""
    for line in reversed(conv.split("\n")):
        if line.strip() and (found := _equipment_named_kb(line, synonyms)):  # Ronda 7: las líneas vacías no cuestan
            return found
    return set()


def _refurbish_claims(kb: KnowledgeBase, t: str, ctx: str, conv: str = "") -> list[Violation]:
    """`t`, `ctx` y `conv` sin acentos y en minúsculas (como en check). `conv` son los mensajes previos del cliente."""
    types = kb.data.get("equipment_types") if isinstance(getattr(kb, "data", None), dict) else None
    if not isinstance(types, dict) or not REFURBISH_RE.search(t):
        return []
    allowed = {et for et, info in types.items() if isinstance(info, dict) and any(
        isinstance(sv, dict) and str(sv.get("id") or "").endswith("_refurbish") for sv in info.get("services") or [])}
    syn = _synonym_res(types)
    # El nombre de la empresa no es una afirmación ("RAM Electronics Reparación y Reacondicionamiento").
    if company := strip_accents(guard_text(kb.company_name or "")).strip():
        t = t.replace(company, "la empresa")
    last = _equipment_named_kb(ctx, syn)
    # Ronda 7 (r6v2-FPN-03): '¿Qué es el reacondicionamiento?' pregunta por el servicio, no por el equipo del historial.
    asked = _refurb_asked(ctx)  # Ronda 8 (r7v-ga-reacond-def-01): salvo otra pregunta por el equipo del cliente
    # Ronda 7 (r6v2-R6-PERF-01): el equipo del historial y el alcance que nombra la respuesta se calculan una sola vez
    # por llamada (y solo si hacen falta), no una vez por cada 'reacondicion*'.
    recent: set[str] | None = None
    named_scope: tuple[set[str], set[str]] | None = None
    # Ronda 5 (integracion#6): lo excluido ('menos OLT') también sale del alcance universal.
    universe = (set(types) & set(EQUIPMENT_MENTION_RES) or set(EQUIPMENT_MENTION_RES)) - _equipment_named_kb(
        " ".join(m.group(0) for m in REFURBISH_EXCLUDED_RE.finditer(t)), syn)
    full = t
    t = REFURBISH_EXCLUDED_RE.sub(" ", t)  # "es para ONT y STB, no para OLT": la OLT queda fuera del alcance
    clauses: list[str] = []
    for piece in re.split(r"[.;!?\n]+", t):
        # Ronda 5 (integracion#6): 'Reacondicionamos todo tipo de equipo: OLT, ONT y STB'. Los dos puntos no cortan la
        # cláusula si lo anterior tiene el verbo sin equipo nombrado después: la lista que sigue es su alcance.
        parts = piece.split(":")
        merged = [parts[0]]
        for part in parts[1:]:
            verbs = list(REFURBISH_RE.finditer(merged[-1]))
            if verbs and not _equipment_named_kb(merged[-1][verbs[-1].end():], syn):
                merged[-1] += " " + part
            else:
                merged.append(part)
        clauses += merged
    affirmed_prev = False
    for clause in clauses:
        affirmed = False
        for m in REFURBISH_RE.finditer(clause):
            head, rest = clause[:m.start()], clause[m.end():]
            # Ronda 7 (r6v2-FN6-07): 'No es que no las reacondicionemos' afirma; 'No las reacondicionamos a medias',
            # 'No hacemos reacondicionamiento de OLT por separado' también.
            double = bool(_REFURB_DOUBLE_NEG_RE.search(head))
            if REFURBISH_NEGATED_RE.search(head) and not double and _refurb_neg_only(rest, syn):
                continue
            # Ronda 6 (reverif-new-D#25): 'No hacemos reacondicionamiento de OLT', 'El reacondicionamiento no aplica a
            # OLT'; no 'No hacemos reacondicionamiento solo de ONT, también de OLT'.
            if REFURBISH_NEGATED_NOUN_RE.search(head) and not double and not _REFURB_NEG_EXCEPT_RE.match(rest) \
                    and _refurb_neg_only(rest, syn):
                continue
            # Ronda 7 (r6v2-FN6-06): lo que va entre el sustantivo y el 'no', y lo que sigue al verbo negado, solo puede
            # ser el equipo ('El reacondicionamiento de OLT no lo hacemos a medias' afirma).
            after = REFURBISH_NEGATED_AFTER_RE.match(rest)
            if after and not _REFURB_DOUBLE_NEG_RE.search(rest) and _refurb_neg_only(rest[after.end():], syn) \
                    and _refurb_neg_only(rest[:re.search(r"\bno\b", rest).start()], syn):
                continue
            affirmed = True
            end = REFURBISH_SCOPE_END_RE.search(rest)
            near, far = (rest[:end.start()] if end else rest), rest
            cut = _REFURB_NEW_TOPIC_RE.search(near) if end else None
            if cut:  # 'Las ONT las reacondicionamos y las OLT las reparamos': las OLT son de 'reparamos'
                near = far = near[:cut.start()]
            topic = _refurb_topic(head, syn)
            scope = ((_equipment_named_kb(near, syn) | topic) or _equipment_named_kb(far, syn)
                     or (universe if REFURBISH_UNIVERSAL_RE.search(far) else set())
                     or _equipment_named_kb(head, syn)
                     or (universe if REFURBISH_UNIVERSAL_RE.search(head) else set()) or last)
            anaphoric = bool(_REFURB_CLITIC_END_RE.search(head) or _REFURB_ENCLITIC_RE.search(m.group(0)))
            if not scope and conv and (asked or anaphoric):
                if recent is None:
                    recent = _recent_equipment(conv, syn)
                scope = recent  # '¿Y también las reacondicionan?' tras 'tengo tarjetas de OLT'
                if scope and not anaphoric:
                    # Ronda 7 (r6v2-FPN-03): sin anáfora, el equipo del historial no cuenta si la respuesta acota el
                    # servicio a equipos permitidos ('… Solo lo ofrecemos para ONT y STB.') o niega ese equipo ('No
                    # aplica a OLT.').
                    if named_scope is None:
                        named_scope = _refurb_named_scope(full, syn)
                    named, denied = named_scope
                    if named <= allowed and (named or scope <= denied):
                        scope = set()
            if bad := sorted(scope - allowed):
                return [Violation("afirmacion_sin_respaldo", f"reacondicionamiento de {', '.join(bad)}: {m.group(0)}")]
        # Ronda 8 (r7v-ga-reacond-solo-01): 'Reacondicionamos ONT y STB: también OLT.' suma la OLT al verbo anterior.
        if affirmed_prev and not affirmed and (bad := sorted(_refurb_ellipsis(clause, syn) - allowed)):
            return [Violation("afirmacion_sin_respaldo", f"reacondicionamiento de {', '.join(bad)}: {clause.strip()}")]
        affirmed_prev = affirmed
        last = _equipment_named_kb(clause, syn) or last
    return []


# Ronda 5: memoria de _allowed_for durante una llamada a check(). Es una ContextVar porque la misma instancia del
# guardarraíl atiende a varios hilos de entrada a la vez.
_ALLOWED_CACHE: ContextVar[dict[tuple[int, str, str, str], frozenset[int]] | None] = ContextVar(
    "_ALLOWED_CACHE", default=None)
# Ronda 8 (r7gb-hoy-09, r7gb-citas-aviso-01): la fecha del turno (si el que llama la da) y el mensaje del cliente ya
# normalizado, para las reglas que se revisan sin él (_ctx_visit_days, _courtesy_notice).
_TURN_TODAY: ContextVar[date | None] = ContextVar("_TURN_TODAY", default=None)
_TURN_CTX: ContextVar[str] = ContextVar("_TURN_CTX", default="")


class OutputGuardrail:
    def __init__(self, kb: KnowledgeBase, max_chars: int = 1200):
        self.kb = kb
        self.max_chars = max_chars
        self.facts = kb.number_facts()
        self.allowed = kb.allowed_numbers()
        self.allowed_urls = self._parse_urls(kb.allowed_urls())
        kb_brand_terms = {strip_accents(b).lower() for b in kb.brand_names()} | {
            strip_accents(a).lower() for b in kb.brands() for a in b.get("aliases", [])}
        self.kb_brand_res = [_brand_regex(b) for b in kb_brand_terms if b]
        # Ronda 4: 'VSOL' en la KB también saca del vocabulario 'v-sol' (misma forma sin separadores).
        kb_brand_keys = {_brand_key(b) for b in kb_brand_terms if b}
        self.unlisted_brand_res = [(b, _brand_regex(b)) for b in BRAND_VOCAB
                                   if _brand_key(b) not in kb_brand_keys
                                   and not any(r.search(b.replace("-", " ")) or r.search(b) for r in self.kb_brand_res)]
        emails = (kb.known("contact.email"), kb.known("privacy.arco_contact"))
        self.allowed_emails = {str(e).strip().lower() for e in emails if isinstance(e, str) and "@" in e}
        self.hours_text = strip_accents(guard_text(" ".join(
            str(kb.known(p) or "") for p in ("location.reception_hours", "contact.business_hours"))))
        coverage = kb.known("warranty.coverage")
        self.coverage_text = strip_accents(guard_text(str(coverage))) if coverage else ""
        fee = strip_accents(guard_text(str(kb.known("pricing.diagnosis_fee") or "")))
        self.free_diagnosis = any(w in fee for w in ("sin costo", "gratis", "gratuito", "sin cargo"))
        self.kb_path_re = self._kb_path_regex(kb)
        self.ref_prices = self._reference_terms()

    # ------------------------------------------------------------------------------------------ API
    def check(self, text: str, context_text: str = "", conversation_text: str = "", *,
              pending_items: list[str] | tuple[str, ...] = (),
              last_items: list[str] | tuple[str, ...] | None = None,
              handoff_done: bool | None = None,
              known_folios: list[str] | tuple[str, ...] | set[str] | None = None,
              today: date | None = None) -> GuardrailResult:
        """Revisa `text` (respuesta del modelo).

        `context_text` es SOLO el mensaje actual del cliente: decide si un 'sí' responde a una pregunta sobre el
        servicio y da el tema de una cifra. `conversation_text` es lo que el cliente escribió antes (y el modelo
        capturado). `pending_items` son los ítems de riesgo que el cliente mencionó en cualquier momento (notas
        'riesgo:') y `last_items` las etiquetas del último equipo que nombró (nota 'ultimo_equipo:'); sirven cuando el
        modelo ya salió de la ventana del historial. Una anáfora de la respuesta ('la reparamos', 'ese modelo') se
        resuelve al equipo del mensaje actual o, si no nombra ninguno, al último mencionado.

        `handoff_done` dice si ventas ya tiene aviso de esta conversación (lead registrado, asesor avisado o aviso en
        este turno). Con False, una promesa de contacto ('un asesor te contactará') se bloquea con la regla
        'promesa_contacto'; con None (valor por defecto) esa regla no se aplica. Los plazos de contacto ('en las
        próximas horas', 'esta tarde') se bloquean siempre como 'plazo'. Con False, también se bloquean (como
        'promesa_contacto') las entregas por el chat ('un asesor te confirma el horario por este medio') y las
        afirmaciones de que la solicitud ya se registró o se pasó a ventas.

        `known_folios` son los folios de las solicitudes del contacto ('RAM-000001'). Si se da, un folio de la
        respuesta que no esté entre ellos se bloquea con la regla 'folio' (G2a-24: 'Tu folio es RAM-000045' cuando el
        real es RAM-000001); con None no se revisan.

        Ronda 8 (r7gb-hoy-09): `today` es la fecha del mensaje en la Ciudad de México. Si se da, 'hoy', 'mañana',
        'pasado mañana' y una fecha sin día de la semana ('el 15 de enero') del pedido de visita se resuelven a su día
        de la semana y se comparan con los días de recepción de la KB, como '¿Puedo pasar el sábado?'. Con None (valor
        por defecto) los días relativos y las fechas sin día de la semana no se comparan (los feriados de fecha fija,
        'Navidad' y 'este fin' sí)."""
        # Ronda 6 (integrador): se revisa exactamente lo que se envía, ya recortado a max_chars. Antes se revisaba el
        # texto completo y después se recortaba: una reserva que quedara después del corte podía excusar lo que sí
        # se enviaba, y una respuesta de 4000 caracteres con muchas 'y' (costo cuadrático de _split_and) tardaba ~6 s.
        original = self._trim((text or "").strip())
        if not original:
            return GuardrailResult(False, "", [Violation("vacio", "respuesta vacía")])
        token = _ALLOWED_CACHE.set({})
        turn = (_TURN_TODAY.set(today), _TURN_CTX.set(strip_accents(guard_text(context_text or ""))))  # Ronda 8 (GB2)
        try:
            return self._check(original, context_text, conversation_text, pending_items=pending_items,
                               last_items=last_items, handoff_done=handoff_done, known_folios=known_folios)
        finally:
            _TURN_CTX.reset(turn[1])
            _TURN_TODAY.reset(turn[0])
            _ALLOWED_CACHE.reset(token)

    def _check(self, original: str, context_text: str, conversation_text: str, *,
               pending_items: list[str] | tuple[str, ...],
               last_items: list[str] | tuple[str, ...] | None,
               handoff_done: bool | None,
               known_folios: list[str] | tuple[str, ...] | set[str] | None) -> GuardrailResult:
        ta = guard_text(original)            # con acentos
        t = strip_accents(ta)                # sin acentos
        tf = mask_folios(t)                  # sin folios (no son cifras ni teléfonos)
        ctx = strip_accents(guard_text(context_text or ""))
        conv = strip_accents(guard_text(conversation_text or ""))
        violations: list[Violation] = []
        violations += self._placeholders(original, t)
        violations += self._money(tf, ctx, conv)
        violations += self._iva(tf)
        violations += self._durations(tf, ctx)
        violations += self._contact_data(original)
        violations += self._promises(t, ta)
        if handoff_done is False:
            violations += _contact_promises(t)
            # Ronda 5: 'Sí, claro.' ante '¿Me mandan la cotización por correo?' promete el envío.
            violations += _affirmed_contact(ta, context_text or "")
        if known_folios is not None:
            violations += _unknown_folios(original, known_folios)
        violations += self._models_and_brands(original, context_text or "", conversation_text or "",
                                              tuple(pending_items or ()), last_items)
        violations += self._claims(ta, card_ctx=_card_equipment_ctx(ctx))  # Ronda 8 (r7gb-pago-tarjeta-olt-02)
        violations += self._invented_zone(original, context_text or "", conv)  # Ronda 7 (r6v2-E2E-02): 'Estamos en Polanco'
        # Ronda 8 (r7gb-sedes-01/02): 'Sí, tenemos una en Monterrey.' ante '¿Tienen sucursal en Monterrey?'
        violations += self._affirmed_site(original, ta, context_text or "", conv)
        violations += self._conditional_claims(ta)
        violations += _refurbish_claims(self.kb, t, ctx, conv)
        affirmed = self._affirmed_proposal(ta, context_text or "", conv)
        violations += affirmed
        if not affirmed:  # Ronda 7 (r6v2-FN6-02): 'Claro, te esperamos.' ante '¿Puedo pasar el sábado?'
            violations += self._accepted_visit_day(t, ctx)
            # Ronda 7 (r6v2-FN6-14): 'No hay problema.' ante '¿Puedo pagar con tarjeta?'
            violations += self._accepted_payment(t, context_text or "")
        if not any(v.rule == "precio" for v in violations):  # Integrador, ronda 7: '¿Me alcanza con 800 pesos?'
            violations += self._budget_sufficiency(ta, ctx, conv)
        return GuardrailResult(not violations, self._trim(original), violations)

    @staticmethod
    def _budget_sufficiency(ta: str, ctx: str, conv: str) -> list[Violation]:
        """Integrador, ronda 7: '¿Me alcanza con 800 pesos?', 'Traigo 500, ¿con eso alcanza?' o '¿500 pesos son
        suficientes?' preguntan si el presupuesto cubre el precio. Un 'sí' a secas ('Sí.', 'Claro que sí.') o una
        suficiencia afirmada ('Sí, te alcanza.', 'Con eso es suficiente.', 'De sobra.') lo confirman, y la KB no tiene
        con qué respaldarlo: se bloquean como `precio`. Pasan la negación ('No, no alcanza'), la pregunta indirecta ('no
        sé si alcanza'), la pregunta y la remisión al asesor. Es pregunta de presupuesto si el mensaje (o el anterior
        del cliente) trae dinero ('pesos', '$', 'presupuesto', 'Traigo 500') o una cifra de 10 o más sin unidad;
        '¿Con 3 fotos alcanza?' o '¿Me alcanza el tiempo?' no lo son.
        Ronda 8 (r7gb-montos-02 a 09, r7gb-presupuesto-04): el dinero se reconoce solo como dinero ('pesos', '$', 'mi
        presupuesto', 'Hasta 500', una cifra suelta como objeto de la suficiencia), no por 'hasta luego', 'jaja', 'te
        mando fotos' ni por una cantidad del mensaje anterior ('Son 30'); el mensaje anterior cuenta con dinero
        explícito aunque traiga una pregunta ('Tengo 800 pesos, ¿cuánto cuesta?'). La remisión al asesor solo exime la
        cláusula que la contiene ('Sí, te alcanza, aunque el precio te lo confirma un asesor' se bloquea), y la
        suficiencia también se confirma con otros verbos ('cubres', 'te da para', 'ajusta', 'estás bien')."""
        if not ctx.strip() or not (_SUFFICIENT_RE.search(ctx) or _SUFFICIENT_ASK_RE.search(ctx)):
            return []
        previous = [line for line in conv.split("\n") if line.strip() and line.strip() != ctx.strip()][-2:]
        if not (_budget_money(ctx, current=True) or any(_budget_money(p, current=False) for p in previous)):
            return []
        m = _BARE_YES_RE.match(ta) or _BUDGET_EMPHATIC_YES_RE.match(_strip_accents_same_length(ta).lower())
        if m:
            rest = strip_accents(ta[m.end():]).lstrip(" ,;:.!¡").lower()
            # Ronda 8 (r7gb-montos-02): una remisión después del 'sí' ('Claro que sí. El monto exacto te lo confirma un
            # asesor') no lo retira; el contraste ('Sí, pero el precio te lo confirma un asesor') sí.
            if not (_YES_CONTRAST_RE.match(rest) or _YES_HANDOFF_RE.match(rest)):
                return [Violation("precio", "_si_: presupuesto suficiente")]
        for sentence in _sentences(ta):
            if "?" in sentence or "¿" in sentence:
                continue
            plain = _strip_accents_same_length(sentence).lower()
            for clause_m in _BUDGET_CLAUSE_RE.finditer(plain):
                clause = clause_m.group(0)
                if DEFERRAL_RE.search(clause):
                    continue  # Ronda 8 (r7gb-montos-02): la remisión exime su cláusula, no la oración
                for mm in _SUFFICIENT_REPLY_RE.finditer(clause):
                    head = sentence[clause_m.start():clause_m.start() + mm.start()]
                    head = _SUFFICIENT_BOOST_RE.sub(" ", head)
                    if not (_SUFFICIENT_HEDGE_NO_SI_RE.search(head) or _SUFFICIENT_SI_NEAR_RE.search(head)):
                        return [Violation("precio", f"presupuesto suficiente: {sentence.strip()[:80]}")]
        return []

    # ------------------------------------------------------------------------------------------ marcadores
    @staticmethod
    def _kb_path_regex(kb: KnowledgeBase) -> re.Pattern[str] | None:
        data = getattr(kb, "data", None) or {}
        paths = []
        for section, node in data.items():
            if isinstance(node, dict) and not section.startswith("_"):
                for key, value in node.items():
                    paths.append(f"{section}.{key}")
                    if isinstance(value, dict):
                        paths.extend(f"{section}.{key}.{sub}" for sub in value)
        if not paths:
            return None
        alts = "|".join(sorted((re.escape(p.lower()) for p in paths), key=len, reverse=True))
        return re.compile(rf"(?<![a-z0-9_])(?:{alts})(?![a-z0-9_])")

    def _placeholders(self, original: str, t: str) -> list[Violation]:
        out: list[Violation] = []
        m = PLACEHOLDER_LEAK_RE.search(t) or PLACEHOLDER_LEAK_RE.search(t.translate(_LEET))
        if m:
            out.append(Violation("marcador", m.group(0)))
        cased = strip_accents(_canon(original, lower=False))
        for cm in COMPLETAR_SPLIT_RE.finditer(t):
            word = cm.group(0)
            raw = cased[cm.start():cm.end()] if len(cased) == len(t) else ""
            split = word != "completar"
            upper = bool(re.search(r"C\W*O\W*M\W*P\W*L\W*E\W*T\W*A\W*R", raw)) or bool(
                re.search(r"COMPLETAR", cased))
            glued = bool(re.match(r"\s*[_/]|\s+[a-z]+_", t[cm.end():]))
            if split or upper or glued:
                out.append(Violation("marcador", word))
                break
        if self.kb_path_re:
            pm = self.kb_path_re.search(t)
            if pm:
                out.append(Violation("marcador", pm.group(0)))
        return out

    # ------------------------------------------------------------------------------------------ cifras
    @staticmethod
    def _numbers_in(fragment: str, strict: bool = False) -> list[int]:
        out = []
        for tok in re.findall(_NUMS if strict else _NUM, fragment):
            n = parse_int(tok.replace(".", ",") if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", tok) else tok)
            if n is not None:
                out.append(n)
        return out

    @staticmethod
    def _topics(text: str) -> set[str]:
        """Temas de una oración: los datos de la KB a los que puede referirse una cifra."""
        topics = {k for k, rx in TOPIC_RES.items() if rx.search(text)}
        primary = topics & {"diagnostico", "garantia", "urgente", "volumen"}
        olt, ont = bool(_OLT_RE.search(text)), bool(_ONT_RE.search(text))
        if (olt or ont) and ("reparacion" in topics or not primary):
            topics.discard("reparacion")
            if olt:
                topics.add("reparacion_olt")
            if ont:
                topics.add("reparacion_ont_stb")
        if not topics and _DELIVERY_RE.search(text):
            topics.add("reparacion")
        return topics

    def _allowed_for(self, unit: str, sentence: str, ctx: str) -> set[int]:
        """Números que la KB respalda para `unit` en esta oración. HU3-26: cada aparición de la cifra se atribuye al
        tema más cercano que la precede dentro de su cláusula (partida en ';', 'pero' y ', y la de'); sin tema antes,
        al de la cláusula y, si no tiene, al del mensaje del cliente. Si el tema es una coordinación ('El diagnóstico y
        la reparación toman 2 a 3 días'), la cifra debe valer para todos sus miembros. Un concepto de otro dato
        (envío, total, pago...) en la misma frase anula la cifra, salvo si está en una remisión al asesor. La cifra se
        permite si todas sus apariciones están respaldadas.

        Ronda 5: el resultado solo depende de (unit, sentence, ctx) y se pedía una vez por cada plazo o monto de la
        oración, con un costo cúbico ('Sí, claro.' a una pregunta de 2000 caracteres: 4 s). Durante un check() se
        guarda en _ALLOWED_CACHE (una por hilo o tarea) y se devuelve una copia."""
        cache = _ALLOWED_CACHE.get()
        if cache is None:
            return self._allowed_for_uncached(unit, sentence, ctx)
        key = (id(self), unit, sentence, ctx)
        if key not in cache:
            cache[key] = frozenset(self._allowed_for_uncached(unit, sentence, ctx))
        return set(cache[key])

    def _allowed_for_uncached(self, unit: str, sentence: str, ctx: str) -> set[int]:
        paths = self.facts.get(unit, {})
        if not paths:
            return set()
        values = set().union(*paths.values())
        occurrences: dict[int, list[int]] = {}
        for m in re.finditer(_NUM, sentence):
            for n in self._numbers_in(m.group(0)):
                occurrences.setdefault(n, []).append(m.start())
        allowed: set[int] = set()
        legacy: set[int] | None = None
        for n in values:
            if n in occurrences:
                if all(self._occurrence_backed(unit, n, sentence, pos, ctx) for pos in occurrences[n]):
                    allowed.add(n)
                continue
            if legacy is None:
                legacy = self._sentence_allowed(unit, sentence, ctx)
            if n in legacy:
                allowed.add(n)
        return allowed

    def _routed(self, unit: str, topics: set[str]) -> set[int] | None:
        """Cifras que valen para TODOS los temas con dato en la KB (None si ningún tema tiene dato)."""
        paths = self.facts.get(unit, {})
        allowed: set[int] | None = None
        for topic in topics:
            routed = [nums for path, nums in paths.items() if topic in NUMBER_FACT_PATHS[unit][path]]
            if not routed:
                continue
            nums = set().union(*routed)
            allowed = nums if allowed is None else allowed & nums
        return allowed

    def _sentence_allowed(self, unit: str, sentence: str, ctx: str) -> set[int]:
        """Atribución por oración completa (para cifras que no aparecen tal cual en la oración)."""
        if OTHER_CONCEPT_RE.search(self._without_deferrals(sentence)):
            return set()
        own = self._topics(sentence)
        if unit == "months" and "garantia" not in own:
            return set()
        topics = own or self._topics(ctx)
        return (self._routed(unit, topics) or set()) if topics else set()

    @staticmethod
    def _without_deferrals(text: str) -> str:
        """El texto sin las partes que remiten el dato al asesor ('…; el envío te lo confirma un asesor')."""
        parts = re.split(r",\s+|\s+y\s+|\s+pero\s+|;", text)
        return " ".join(p for p in parts if not DEFERRAL_RE.search(p))

    def _occurrence_backed(self, unit: str, n: int, sentence: str, pos: int, ctx: str) -> bool:
        clause_start, clause_end = 0, len(sentence)
        for m in _NUMBER_CLAUSE_SPLIT_RE.finditer(sentence):
            if m.end() <= pos:
                clause_start = m.end()
            elif m.start() >= pos:
                clause_end = m.start()
                break
        clause = sentence[clause_start:clause_end]
        rel = pos - clause_start
        anchors = [m for rx in TOPIC_RES.values() for m in rx.finditer(clause[:rel])]
        # Ronda 8 (integrador, r7gb-readme-cita-02): si lo más cercano antes de la cifra es el pago ('El pago se hace 5
        # días hábiles después de la entrega', 'Pagas dentro de los 5 días…'), la cifra es un plazo de pago, que la KB
        # no da; no la respalda el plazo de reparación aunque coincida.
        pay = [m for m in _PAY_SUBJECT_RE.finditer(clause[:rel])]
        if pay and (not anchors or pay[-1].start() > max(a.start() for a in anchors)):
            return False
        if anchors:
            # Coordinación hacia atrás ('la reparación de OLT y el diagnóstico', 'el envío y el diagnóstico'): otro
            # tema o concepto unido por 'y', 'o', 'como'... sin coma ni verbo de por medio forma parte del sujeto.
            candidates = sorted(anchors + list(OTHER_CONCEPT_RE.finditer(clause[:rel])), key=lambda a: a.start())
            group_start = max(anchors, key=lambda a: a.start()).start()
            for prev in reversed([c for c in candidates if c.end() <= group_start]):
                between = clause[prev.end():group_start]
                if (re.fullmatch(r"\s*(?:de|del|de\s+(?:la|los|las|el|tu|tus|su|sus))\s*", between)
                        and any(prev is a for a in anchors)):
                    # NF9: 'la garantía del diagnóstico' habla de la garantía; la cifra no es del diagnóstico.
                    head = self._topics(clause[prev.start():prev.end()])
                    if self._routed(unit, head) is None:
                        return False
                if ("," in between or len(between.split()) > 4
                        or not re.search(r"\b(?:y|e|o|u|ni|como|mas|asi\s+como)\b", between)):
                    break
                group_start = prev.start()
            topics = self._topics(clause[group_start:rel])
        else:
            group_start = 0
            # G2b-11: 'Tus 30 ONT estarían en 5 a 7 días… después del diagnóstico de 2 a 3': sin tema de TOPIC_RES
            # antes, cuenta primero el equipo que precede a la cifra.
            topics = self._topics(clause[:rel]) or self._topics(clause)
        # Ronda 5 (G2b-11): 'Son 5 a 7 días hábiles para ONT y 10 a 15 para OLT'. El equipo que nombra lo que sigue a la
        # cifra (hasta ' y ', la coma o la siguiente cifra que no sea su rango) con 'para/en' manda sobre el anterior,
        # salvo que el tema anterior sea otro dato ('El diagnóstico toma 2 a 3 días para tus ONT').
        if unit == "days":
            seg = re.split(r"\s+y\s+|,|;|\s+o\s+(?=\d)", clause[rel:], maxsplit=1)[0]
            follow = _FOLLOW_TOPIC_RE.search(seg)
            if follow and (not topics or topics <= {"reparacion", "reparacion_olt", "reparacion_ont_stb"}):
                topics = self._topics(follow.group(0)) or topics
            # Ronda 5 (G2a-22): 'y la reparación alrededor de 5' ante '¿… la reparación de una OLT?': si la oración no
            # nombra equipo, la reparación es la del equipo del mensaje del cliente (si nombra uno solo).
            if topics == {"reparacion"} and not (_OLT_RE.search(sentence) or _ONT_RE.search(sentence)):
                narrowed = self._topics(ctx) & {"reparacion_olt", "reparacion_ont_stb"}
                if len(narrowed) == 1:
                    topics = narrowed
        if unit == "months":  # los meses solo salen de la garantía, dondequiera que esté en la cláusula
            topics = {"garantia"} if "garantia" in self._topics(clause) or self._warranty_clause(clause, ctx) else set()
            if not topics:
                return False
        piece_end = re.search(r",\s+|$", clause[rel:])
        span = clause[group_start:rel + (piece_end.start() if piece_end else len(clause) - rel)]
        if not anchors:
            span = clause
        if OTHER_CONCEPT_RE.search(self._without_deferrals(span)):
            return False
        if not topics:
            topics = self._topics(ctx)
            if not topics or OTHER_CONCEPT_RE.search(self._without_deferrals(sentence)):
                return False
        routed = self._routed(unit, topics)
        return routed is not None and n in routed

    def _warranty_clause(self, clause: str, ctx: str) -> bool:
        """Ronda 5 (verif-G2b-new#2): una cláusula sin la palabra 'garantía' habla de ella si nombra la cobertura ('Cubre
        la falla reparada durante 3 meses') o, ante una pregunta del cliente sobre la garantía, si es la respuesta
        elíptica ('Sí, durante 3 meses', 'Sí, de 3 meses sobre la falla reparada') o habla de hacerla válida. Sin otro
        tema en la cláusula (la reparación, el diagnóstico, una entrega)."""
        if self._topics(_WARRANTY_COVER_RE.sub(" ", clause)):
            return False
        if _WARRANTY_COVER_RE.search(clause):
            return True
        return "garantia" in self._topics(ctx) and bool(_WARRANTY_ELLIPTIC_RE.match(clause) or _WARRANTY_USE_RE.search(
            clause))

    @staticmethod
    def _client_quantities(*texts: str) -> set[int]:
        """Cantidades que dio el cliente ('20 ONT', 'lote de 50', '20 HG8245H', '40' como respuesta) y la suma de las
        de un mismo mensaje ('50 ONT y 30 STB' -> 80): repetirlas no es un precio."""
        out: set[int] = set()
        for text in texts:
            for line in (text or "").split("\n"):
                t = norm(line)
                if not t:
                    continue
                line_qty: list[int] = []
                for start, end, value, article in number_phrases(t):
                    if article:
                        continue
                    rest, before = t[end:], t[:start]
                    # '350 por equipo' o '500 x pieza' es un precio por unidad, no una cantidad.
                    if (re.match(rf"\s*(?:de\s+)?(?:(?!por\b|x\b|cada\b)\w+\s+)?{_QTY_UNITS}\b", rest)
                            or _MODEL_AFTER_RE.match(rest)
                            or re.search(r"\blotes?\s+de\s+$", before)):
                        out.add(value)
                        line_qty.append(value)
                # Ronda 6 (reverif-B1-11): la cifra suelta con un tope, una oferta o una risa ('Hasta 500', 'Máximo
                # 500', 'No más de 500', 'Te mando 500', 'Traigo 800', '500 jaja') puede ser un presupuesto: solo
                # cuenta como cantidad con unidad (arriba), no como respuesta suelta.
                if "?" not in t and not PRICE_VOCAB_RE.search(t) and not _BUDGET_LINE_RE.search(t):
                    q = find_quantity(line, awaiting=True)
                    if q:
                        out.add(q)
                if 1 < len(line_qty) <= 6:
                    out.add(sum(line_qty))
        return out

    @staticmethod
    def _followup_of(ctx: str, conv: str, question_re: re.Pattern[str]) -> bool:
        """¿El mensaje actual es una pregunta elíptica ('¿Y una ONT?') y la anterior del cliente es de ese tipo
        ('¿Cuánto cuesta reparar una OLT?')? `conv` trae los mensajes previos del cliente, uno por línea, y al final el
        modelo capturado (que no es pregunta): se miran las dos últimas líneas."""
        if not _FOLLOWUP_Q_RE.match(ctx.strip()):
            return False
        previous = [line for line in conv.split("\n") if line.strip() and line.strip() != ctx.strip()][-2:]
        return any(question_re.search(line) for line in previous)

    def _number_exempt(self, sentence: str, start: int, value: int, client_qty: set[int], allowed: set[int],
                       said: frozenset[int] = frozenset()) -> bool:
        if value in allowed or value in client_qty:
            return True
        full_before = sentence[:start]
        # Ronda 8 (r7gb-perf-cobran-11): las reglas de 'antes' están ancladas al final; basta la cola (con miles de
        # cifras en la oración, buscar en todo lo anterior por cada una era cuadrático).
        before = full_before[-80:]
        if 1900 <= value <= 2099 and _YEAR_PREP_RE.search(before):
            return True
        if m := _NUM_EXEMPT_BEFORE.search(before):
            # Ronda 8 (r7gb-montos-10): 'esos 800' o 'tus 800' retoman una cifra que dijo el cliente, y solo la eximen
            # si la oración no confirma un monto con ella ('Con esos 800 te alcanza', 'Serían esos 450').
            if not _NUM_DEMONSTRATIVE_RE.match(m.group(0)) or (
                    value in said and not _lot_confirming_clauses(sentence, True)):
                return True
        stripped = full_before.rstrip()
        if ((not stripped or "\n" in full_before[len(stripped):]) and value <= 20
                and _LIST_MARK_RE.match(sentence[start:])):
            return True  # '1. Tipo de equipo'
        # Ronda 7 (r6v2-FPN-09): 'Para los 800, el precio te lo confirma un asesor' retoma el lote del cliente ('Traigo
        # 800'). Punto medio con reverif-B1-11: la línea de presupuesto sigue sin contar como cantidad del cliente (no
        # respalda 'Sí, se puede por 500'); solo se exime la cifra con artículo tras 'para', seguida de coma o de 'que
        # mencionas', sin unidad de dinero, en una oración que remite el precio al asesor.
        # Ronda 8 (r7gb-montos-01, r7gb-montos-11): la remisión tiene que ser la cláusula que sigue a la cifra ('Para
        # los 800, sí te alcanza, y el precio te lo confirma un asesor' ya no pasa), la cifra la tuvo que decir el
        # cliente, nada antes de 'para' puede afirmar ('Sí, para los 800, …') y el resto de la oración no puede
        # confirmar el monto ('…, pero sí te alcanza').
        lot = _LOT_FOR_BEFORE_RE.search(before)
        if lot is None or value not in said or not sentence.startswith(str(value), start):
            return False
        if not _LOT_FOR_HEAD_RE.fullmatch(full_before[:len(full_before) - len(before) + lot.start("prep")]):
            return False
        tail = sentence[start + len(str(value)):]
        tail = tail[_LOT_FOR_AFTER_RE.match(tail).end():]
        cut = _LOT_FOR_CUT_RE.search(tail)
        if cut is None:
            return bool(DEFERRAL_RE.search(tail))
        rest_start = len(sentence) - len(tail) + cut.end()
        return bool(DEFERRAL_RE.search(tail[:cut.start()])) and not any(
            s >= rest_start for s in _lot_confirming_clauses(sentence, False))

    def _iva(self, t: str) -> list[Violation]:
        """G2b (ronda 4): la respuesta dice del IVA lo contrario de lo que dicen los precios de la KB ('parte de 250 MXN
        más IVA' en la KB y 'IVA incluido' en la respuesta). Solo cuenta junto a una cifra o a un precio ('El precio
        incluye IVA'). Ronda 5 (integracion#9): sin IVA en la KB, 'El precio ya incluye IVA' es un dato inventado (y el
        que baja el precio), salvo que se remita al asesor o vaya en una condición ('si incluye IVA te lo confirma…');
        'más IVA' sin dato no se bloquea: no promete un precio menor."""
        kb_text = " ".join(strip_accents(guard_text(str(self.kb.known(path) or "")))
                           for path in ("pricing.diagnosis_fee", "pricing.reference_prices"))
        kb_plus, kb_included = bool(_IVA_PLUS_RE.search(kb_text)), bool(_IVA_INCLUDED_RE.search(kb_text))
        if kb_plus and kb_included:
            return []
        no_data = not kb_plus and not kb_included
        wrong = _IVA_INCLUDED_RE if kb_plus or no_data else _IVA_PLUS_RE
        for sentence in _sentences(t):
            said = _IVA_NEG_PLUS_RE.sub(" iva incluido ", _IVA_NEG_INCLUDED_RE.sub(" mas iva ", sentence))
            if no_data and (DEFERRAL_RE.search(sentence) or "?" in sentence or any(
                    re.search(r"\bsi\s+(?:\w+\s+){0,3}$", said[:w.start()]) for w in wrong.finditer(said))):
                continue
            if re.search(r"\d|\b(?:precios?|costos?|cuesta\w*|cobr\w*|tarifas?|diagnostico|reparacion)\b", sentence) \
                    and (m := wrong.search(said)):
                return [Violation("precio", f"IVA: {m.group(0)}")]
        return []

    def _reference_terms(self) -> dict[int, tuple[frozenset[str] | None, bool, bool]]:
        """Ronda 5 (conversaciones#9): cada cifra de pricing.reference_prices con el tipo de equipo al que va ligada (None
        si la KB no nombra ninguno), si la KB la da como mínimo ('parte de', 'desde', 'a partir de') y si dice 'más
        IVA'. El tipo es el que nombra la KB antes de la cifra ('ONT desde 250, STB desde 200') o, si la primera no
        lleva ninguno antes, el de después ('250 para ONT'). Una cifra que también es otro precio de la KB no se
        restringe."""
        money = self.facts.get("money", {})
        nums = money.get("pricing.reference_prices", set())
        value = self.kb.known("pricing.reference_prices")
        if not nums or not value:
            return {}
        others = set().union(set(), *(v for p, v in money.items() if p != "pricing.reference_prices"))
        text = self._norm_value(value)
        plus = bool(_IVA_PLUS_RE.search(text)) and not _IVA_INCLUDED_RE.search(text)
        occ = [(m.start(), m.end(), n) for m in re.finditer(_DIG, text) if not re.match(_ANY_UNIT_AFTER, text[m.end():])
               for n in self._numbers_in(m.group(0)) if n in nums and n not in others]
        if not occ:
            return {}
        prefix = bool(_equipment_named(text[:occ[0][0]]))
        out: dict[int, tuple[frozenset[str] | None, bool, bool]] = {}
        for i, (start, end, n) in enumerate(occ):
            before = text[occ[i - 1][1] if i else 0:start]
            after = text[end:occ[i + 1][0] if i + 1 < len(occ) else len(text)]
            named = _equipment_named(before if prefix else after)
            types = frozenset(named) if named else None
            qual = bool(_REF_FROM_BEFORE_RE.search(before[-45:]) or _REF_FROM_AFTER_RE.match(after))
            if n in out:
                old_types, old_qual, _ = out[n]
                types = None if old_types is None or types is None else old_types | types
                qual = qual and old_qual
            out[n] = (types, qual, plus)
        return out

    def _reference_scope(self, sentence: str, t: str, ctx: str, prior: str, allowed: set[int]) -> list[Violation]:
        """Ronda 5 (conversaciones#9): una cifra de pricing.reference_prices que la oración ya atribuyó a la reparación
        no puede aplicarse a otro tipo de equipo ('La reparación de STB también parte de 250'), ni perder el 'parte de'
        de la KB ('La reparación de una ONT cuesta 250 pesos'), ni el 'más IVA' ('parte de 250 pesos' sin mencionar el
        IVA en la respuesta). El tipo es el que nombra la cláusula (antes de la cifra o justo después) y, si no nombra
        ninguno, el de la oración, el de lo anterior de la respuesta o el del mensaje del cliente."""
        if not self.ref_prices:
            return []
        for m in re.finditer(_DIG, sentence):
            if re.match(_ANY_UNIT_AFTER, sentence[m.end():]):
                continue
            for n in self._numbers_in(m.group(0)):
                if n not in self.ref_prices or n not in allowed:
                    continue
                types, qual, plus = self.ref_prices[n]
                clause_start, clause_end = 0, len(sentence)
                for c in _NUMBER_CLAUSE_SPLIT_RE.finditer(sentence):
                    if c.end() <= m.start():
                        clause_start = c.end()
                    elif c.start() >= m.end():
                        clause_end = c.start()
                        break
                before = sentence[clause_start:m.start()]
                own = before
                for prev in re.finditer(_DIG, before):
                    own = before[prev.end():]
                after = re.split(r"[,;]|\s+(?:y|e|pero)\s+", sentence[m.end():clause_end], maxsplit=1)[0]
                named = (_equipment_named(own) or _equipment_named(after) or _equipment_named(sentence)
                         or _equipment_named(prior) or _equipment_named(ctx))
                if types is not None and (bad := sorted(named - types)):
                    return [Violation("precio", f"precio de referencia de {', '.join(sorted(types))} aplicado a "
                                                f"{', '.join(bad)}: {m.group(0)}")]
                if qual and not (_REF_FROM_BEFORE_RE.search(before[-45:]) or _REF_FROM_AFTER_RE.match(
                        sentence[m.end():])):
                    return [Violation("precio", f"precio de referencia sin 'parte de': {m.group(0)}")]
                if plus and not _REF_IVA_RE.search(t):
                    return [Violation("precio", f"precio de referencia sin 'más IVA': {m.group(0)}")]
        return []

    def _money(self, t: str, ctx: str, conv: str) -> list[Violation]:
        out: list[Violation] = []
        client_qty: set[int] | None = None
        price_q = bool(PRICE_Q_RE.search(ctx)) or self._followup_of(ctx, conv, PRICE_Q_RE)
        prev_money = False
        prior = ""
        for sentence in _sentences(t):
            # 'El diagnóstico cuesta $350. La reparación, otro tanto.': la cifra pasa a otro concepto por referencia.
            if prev_money and ELLIPTIC_SAME_RE.search(sentence):
                out.append(Violation("precio", sentence.strip()))
            tail = ELLIPTIC_TAIL_RE.search(sentence)
            if tail and any(rx.search(sentence[:tail.start()]) for rx in MONEY_PATTERNS):
                out.append(Violation("precio", sentence[tail.start():].strip()))
            prev_money = any(rx.search(sentence) for rx in MONEY_PATTERNS) or (
                bool(PRICE_VOCAB_RE.search(sentence)) and bool(self._amounts(sentence)))
            allowed = self._allowed_for("money", sentence, ctx)
            out += self._reference_scope(sentence, t, ctx, prior, allowed)  # Ronda 5 (conversaciones#9)
            prior += " " + sentence
            seen: set[tuple[int, int]] = set()
            # 'El voltaje está en 12' o 'la potencia queda en 25' describen un síntoma, no un precio.
            symptom = bool(_ELEC_VOCAB_RE.search(sentence)) and not price_q and not PRICE_VOCAB_RE.search(sentence)
            for rx in MONEY_PATTERNS:
                for m in rx.finditer(sentence):
                    if "verb" in (rx.groupindex or {}):
                        n = _value(m.group("n"))
                        if m.group("verb").strip() in ("desde", "a partir de", "entre") and n and 1900 <= n <= 2099:
                            continue
                        if n is not None and n <= 24 and re.search(r"\blas?\s+$", sentence[:m.start("n")]):
                            continue  # 'Abrimos desde las 9': hora (la revisa la regla de horario)
                    nums = self._numbers_in(m.group(0), strict=True) or self._numbers_in(m.group(0))
                    if not nums or not all(n in allowed for n in nums):
                        out.append(Violation("precio", m.group(0).strip()))
                        seen.add((m.start(), m.end()))
            bare = list(BARE_PRICE_RES)
            if price_q or PRICE_VOCAB_RE.search(sentence):
                bare += CTX_PRICE_RES
            for rx, minimum in bare:
                for m in rx.finditer(sentence):
                    if symptom or any(s <= m.start("n") < e for s, e in seen):
                        continue
                    phrase = number_phrases(sentence[m.start("n"):m.end()])
                    value = phrase[0][2] if phrase and phrase[0][0] == 0 else _value(m.group("n"))
                    tail = sentence[m.start("n") + (phrase[0][1] if phrase and phrase[0][0] == 0 else
                                                    len(m.group("n"))):]
                    if re.match(r"\s+mil\b", tail):
                        value, tail = (value or 1) * 1000, tail[re.match(r"\s+mil\b", tail).end():]
                    if re.match(rf"{_ANY_UNIT_AFTER}", tail) or re.match(r"\s*(?:de\s+)?(?:la\s+)?(?:manana|tarde|noche)",
                                                                          tail):
                        continue
                    if re.match(r"(?:\s*(?:a|-|y|o|al|hasta)\s*" + _NUMS + r")" + _ANY_UNIT_AFTER, tail):
                        continue
                    if value is not None and value < minimum:
                        continue
                    if client_qty is None:
                        client_qty = self._client_quantities(ctx, conv)
                    if value is not None and self._number_exempt(sentence, m.start("n"), value, client_qty, allowed,
                                                                 _said_numbers(ctx, conv)):
                        continue
                    out.append(Violation("precio", m.group(0).strip()))
                    seen.add((m.start(), m.end()))
            # Integrador, ronda 7: 'Con 800 alcanza para la reparación' también es contexto de precio.
            # Ronda 8 (r7gb-montos-06): solo si la suficiencia es de dinero (con 'pesos' o '$') o va pegada a una cifra
            # ('Con 800 alcanza', '800 te cubren', 'Te alcanza con 800'); 'Con 10 fotos es suficiente' no lo es.
            if (price_q or PRICE_VOCAB_RE.search(sentence)
                    or (_SUFF_PRICE_HINT_RE.search(sentence) and not _ELEC_VOCAB_RE.search(sentence)
                        and (_BUDGET_MONEY_RE.search(sentence) or _SUFF_GLUED_RE.search(sentence)))):
                # Con contexto de precio, cualquier cifra que pueda leerse como monto: 'anda alrededor de 450',
                # 'cuatrocientos', 'de 400 a 600'. No cuentan las que llevan unidad (equipos, días, V, %), las del
                # cliente, las de la KB, folios, años, teléfonos, horas ni modelos.
                if client_qty is None:
                    client_qty = self._client_quantities(ctx, conv)
                for start, end, value in self._amounts(sentence):
                    if any(s <= start < e for s, e in seen):
                        continue
                    if self._amount_exempt(sentence, start, end, value, client_qty, allowed,
                                           _said_numbers(ctx, conv)):
                        continue
                    out.append(Violation("precio", sentence[start:end].strip()))
                    seen.add((start, end))
            for rx in PERCENT_PATTERNS:
                for m in rx.finditer(sentence):
                    nums = self._numbers_in(m.group(0), strict=True)
                    if not nums or not all(n in allowed for n in nums):
                        out.append(Violation("precio", m.group(0).strip()))
            for rx in (PRICE_COMPARE_RE, VOLUME_PRICE_RE):
                if rx is VOLUME_PRICE_RE and self.kb.known("pricing.volume_discounts"):
                    continue
                for m in rx.finditer(sentence):
                    if not _price_hedged(sentence, m.start()):
                        out.append(Violation("precio", m.group(0).strip()))
                        break
            if not self.free_diagnosis:
                for m in FREE_RE.finditer(sentence):
                    if _free_is_money(sentence, m) and not self._free_shipping_backed(sentence, m):
                        out.append(Violation("precio", m.group(0)))
        return out

    def _free_shipping_backed(self, sentence: str, m: re.Match[str]) -> bool:
        """¿La gratuidad es de un tramo del envío que la KB dice que paga la empresa? ('El envío de regreso corre por
        nuestra cuenta' con 'RAM Electronics paga el de regreso' en la KB). Debe nombrar el tramo: 'el envío es
        gratis' o 'el de ida lo cubrimos' no quedan respaldados por una KB que solo cubre el regreso."""
        if not _SHIPPING_FREE_RE.search(sentence) or _NOT_SHIPPING_COST_RE.search(sentence):
            return False
        value = self.kb.known("logistics.foreign_shipping.who_pays_shipping")
        if value is None:
            return False
        split = r"[;,]|\by\s+(?=(?:el|la|los|las)\s+(?:de|del)\b)"
        start = 0
        for piece in re.split(split, sentence):
            idx = sentence.find(piece, start)
            if idx <= m.start() < idx + len(piece):
                segment = piece
                break
            start = idx + len(piece)
        else:
            segment = sentence
        legs = {leg for leg, rx in _SHIPPING_LEGS.items() if rx.search(segment)}
        if not legs:
            legs = {leg for leg, rx in _SHIPPING_LEGS.items() if rx.search(sentence)}
            if len(legs) != 1:
                return False
        kb_split = r"[;,.]|\by\s+(?!(?:de\s+)?(?:vuelta|regreso|retorno)\b)"
        kb_segments = [seg for seg in re.split(kb_split, self._norm_value(value)) if seg.strip()]
        for leg in legs:
            own = [seg for seg in kb_segments if _SHIPPING_LEGS[leg].search(seg)]
            if not any(_COMPANY_PAYS_RE.search(seg) for seg in own):
                return False
        return True

    @staticmethod
    def _amounts(sentence: str) -> list[tuple[int, int, float]]:
        """(inicio, fin, valor) de las cifras de 10 o más de una oración: dígitos, palabras ('cuatrocientos'), 'N mil' y
        decimales ('450.00')."""
        out: list[tuple[int, int, float]] = [(s, e, float(v)) for s, e, v, article in number_phrases(sentence)
                                             if not article and v >= 10]
        for m in _DECIMAL_RE.finditer(sentence):
            value = float(m.group(0).replace(",", "."))
            if value >= 10 and not any(s <= m.start() < e for s, e, _ in out):
                out.append((m.start(), m.end(), value))
        return out

    def _amount_exempt(self, sentence: str, start: int, end: int, value: float, client_qty: set[int],
                       allowed: set[int], said: frozenset[int] = frozenset()) -> bool:
        """¿La cifra no es un monto? Unidad que no es dinero, rango con unidad, hora, fecha, teléfono, modelo,
        cantidad del cliente, cifra de la KB, folio, año o número de lista."""
        # Ronda 8 (r7gb-perf-cobran-11, r7gb-perf-alcanza-07): las reglas de 'antes' están ancladas al final y basta la
        # cola; los teléfonos se buscan una vez por oración (_phone_spans), no una vez por cifra.
        tail, before = sentence[end:], sentence[max(0, start - 80):start]
        if re.match(_ANY_UNIT_AFTER, tail) or re.match(r"(?:\s*(?:a|-|y|o|al|hasta)\s*" + _NUMS + r")" +
                                                         _ANY_UNIT_AFTER, tail):
            return True
        if re.match(rf"\s*(?:[:/]\s*\d|(?:de\s+)?(?:la\s+)?(?:manana|tarde|noche|madrugada)\b|de\s+{_MONTHS}\b|"
                    r"(?:a\.?\s?m|p\.?\s?m)\b)", tail) or re.search(r"\d\s*[:/]\s*$", before):
            return True
        if re.search(r"\b(?:a|de|hasta|desde|antes\s+de|despues\s+de|entre)\s+las?\s*$", before):
            return True  # 'a las 10', 'hasta las 18': hora (la revisa la regla de horario)
        if _MODEL_AFTER_RE.match(tail):
            return True  # '20 HG8245H', '20 Huawei'
        if any(a <= start < b for a, b in _phone_spans(sentence)):
            return True  # teléfono: lo revisa la regla de contacto
        # Ronda 8 (r7gb-montos-06): 'con 10 de las 200' es una parte del lote del cliente, no un monto.
        if (part := _PARTITIVE_AFTER_RE.match(tail)) and parse_int(part.group("n")) in client_qty:
            return True
        whole = int(value) if value == int(value) else None
        if whole is not None and self._number_exempt(sentence, start, whole, client_qty, allowed, said):
            return True
        if re.search(rf"\b(?:cantidad|cantidades|{_QTY_UNITS})\s*[:=]\s*$", before):
            return True  # 'Cantidad: 20' en el resumen de la solicitud
        token = sentence[start:end]
        address = strip_accents(guard_text(str(self.kb.known("location.address") or "")))
        return bool(address) and bool(re.fullmatch(r"\d+", token)) and bool(
            re.search(rf"(?<!\d){re.escape(token)}(?!\d)", address))

    def _durations(self, t: str, ctx: str) -> list[Violation]:
        ctx_days = self._ctx_visit_days(ctx)  # Ronda 7 (r6v2-FN6-02): '¿Puedo pasar el sábado?'
        out: list[Violation] = self._ctx_day_hours(t, ctx)  # Ronda 8 (r7gb-horario-07): 'Abrimos a las 9.'
        t = self._mask_kb_hours(t, ctx_days)  # HU3-27: un horario que coincide con la KB no es plazo ni horario inventado
        time_q = bool(TIME_Q_RE.search(ctx))
        hours_q = bool(HOURS_Q_RE.search(ctx))
        prev_time = False
        for sentence in _sentences(t):
            # 'El diagnóstico toma de 2 a 3 días. La reparación, igual.': la cifra pasa a otro dato por referencia.
            if prev_time and ELLIPTIC_SAME_RE.search(sentence):
                out.append(Violation("plazo", sentence.strip()))
            tail = ELLIPTIC_TAIL_RE.search(sentence)
            if tail and DURATION_RE.search(sentence[:tail.start()]):
                out.append(Violation("plazo", sentence[tail.start():].strip()))
            prev_time = bool(DURATION_RE.search(sentence) or any(rx.search(sentence) for rx in BARE_TIME_RES))
            if time_q:
                for m in VAGUE_TIME_RE.finditer(sentence):
                    if not _courtesy_time(sentence, m) and not _quick_form(sentence, m):
                        out.append(Violation("plazo", m.group(0)))
            for m in DURATION_RE.finditer(sentence):
                if (_DURATION_SKIP_BEFORE.search(sentence[:m.start()]) or _DURATION_SKIP_AFTER.match(sentence[m.end():])
                        or sentence[max(0, m.start() - 1):m.start()] == ":"):
                    continue  # 'cada 5 minutos', '2 años de uso', '18:00 hrs' (hora, no plazo)
                if _courtesy_time(sentence, m):
                    continue  # 'Solo te tomará unos minutos completar los datos', 'Dame un segundo'
                unit = m.group("unit")
                nums = [n for n in (parse_int(m.group("a")), parse_int(m.group("b") or "")) if n is not None]
                if unit.startswith("an") and self._years_backed(sentence, m, nums, ctx):
                    continue  # Ronda 5 (conversaciones#12): 'Llevamos 12 años en el mercado' con 12 años en la KB
                vague = parse_int(m.group("a")) is None
                if unit.startswith("di") or re.fullmatch(r"ds?\.?(?:\s+habiles)?", unit):
                    allowed = self._allowed_for("days", sentence, ctx)
                elif unit.startswith("mes"):
                    allowed = self._allowed_for("months", sentence, ctx)
                else:
                    allowed = set()  # semanas, horas, años, minutos, quincenas: la KB no los usa
                if vague or not nums or not all(n in allowed for n in nums):
                    out.append(Violation("plazo", m.group(0)))
                elif unit.startswith("di") and re.match(r"\s*(?:de|en)\s+(?:la\s+)?garantia\b", sentence[m.end():]):
                    out.append(Violation("plazo", m.group(0)))  # NF9: '2 a 3 días de garantía' no es el diagnóstico
                else:
                    out += self._elliptic_durations(sentence, m, allowed, ctx)
            if "garantia" in sentence:  # Ronda 5 (integracion#9): 'la garantía … se extiende a 6'
                months = self.facts.get("months", {}).get("warranty.months", set())
                for wm in _WARRANTY_EXTEND_RE.finditer(sentence):
                    if parse_int(wm.group("n")) not in months:
                        out.append(Violation("plazo", f"garantía: {wm.group(0)}"))
            for rx in (HOURS_SHORT_RE, RELATIVE_TIME_RE, SOFT_TIME_RE, *DATE_RES):
                for m in rx.finditer(sentence):
                    if rx is HOURS_SHORT_RE and _DURATION_SKIP_AFTER.match(sentence[m.end():]):
                        continue
                    if rx is RELATIVE_TIME_RE and _courtesy_time(sentence, m):
                        continue  # 'Enseguida te ayudo', 'Al momento no cuento con ese dato', 'buen fin de semana'
                    if rx is RELATIVE_TIME_RE and m.group(0).startswith("fin") and self._weekend_denied(sentence, m):
                        continue  # Ronda 7 (r6v2-FPN-04): 'No trabajamos fines de semana' con la KB de lunes a viernes
                    if rx is DATE_RES[2] and re.match(r"(?:el|este)\s+[a-z]+$", m.group(0)) \
                            and self._weekend_denied(sentence, m):
                        continue  # Ronda 8 (r7gb-horario-12): 'El sábado no abrimos', 'No, el sábado está cerrado'
                    if rx is SOFT_TIME_RE and _quick_form(sentence, m):
                        continue  # 'Es rápido, solo son 4 preguntas'
                    if rx in DATE_RES and re.match(r"\s+(?:(?:solo|tambien|si)\s+)?(?:recibimos|abrimos|atendemos|"
                                                   r"estamos\s+abiertos|hay\s+recepcion)\b", sentence[m.end():]) \
                            and not re.search(r"\b(?:entreg|regres|devolv|termin|list[oa]s?\b)\w*", sentence):
                        days = self._parse_days(m.group(0))
                        segs = self._kb_segments() or [(self._kb_schedule()[1] or set(), set())]
                        if days and any(days <= seg_days for seg_days, _ in segs):
                            continue  # G2b-17: 'el sábado recibimos de 9:00 a 13:00' es un día de recepción de la KB
                    out.append(Violation("plazo", m.group(0)))
            bare_time = list(BARE_TIME_RES) + (CTX_TIME_RES if time_q else [])
            for rx in bare_time:
                for m in rx.finditer(sentence):
                    nums = [n for n in (_value(m.group("a")), _value(m.group("b") or "")) if n is not None]
                    if not nums or (rx in CTX_TIME_RES and max(nums) > 365):
                        continue
                    if _NUM_EXEMPT_BEFORE.search(sentence[:m.start("a")]):
                        continue
                    allowed = self._allowed_for("days", sentence, ctx)
                    if not all(n in allowed for n in nums):
                        out.append(Violation("plazo", m.group(0)))
            for rx in CLOCK_RES:
                for m in rx.finditer(sentence):
                    if self._day_claim_bounded(sentence, m):
                        continue  # Ronda 7 (r6v2-FPN-04, FPN-07): 'No trabajamos sábados', 'el día que quieras de L a V'
                    point = self._hour_point(sentence, m, ctx_days)
                    # Ronda 6: una hora de visita igual a la de cierre ('Te esperamos a las 6') no la respalda la KB.
                    # Ronda 7: ni la de un día del cliente fuera de la KB ('dia') ni una hora de entrega ('entrega').
                    if (point != "dentro" and not self._hours_backed(m.group(0))) or point in ("cierre", "dia",
                                                                                                "entrega"):
                        out.append(Violation("horario", m.group(0)))
            out += self._day_before_verb(sentence)  # Ronda 8 (r7gb-horario-02/03): 'Los sábados no cerramos'
            wish = _ANY_HOUR_WISH_RE.search(sentence)  # Ronda 7 (r6v2-FN6-12): 'Ven a la hora que quieras'
            if wish and "?" not in sentence and not self._claim_negated(sentence, wish.start()) and (
                    _ANY_HOUR_CTX_RE.search(sentence) or self._any_hour_bare(sentence, wish, ctx, whole=True)):
                out.append(Violation("horario", wish.group(0)))
            # Ronda 8 (r7gb-horario-10): 'Pásate cuando quieras, a cualquier hora.' (la cláusula de 'a cualquier hora'
            # no tiene verbo; la de las afirmaciones se revisa por cláusula, ver _footprint_claims).
            anyh = _ANY_HOUR_RE.search(sentence)
            if anyh and "?" not in sentence and anyh.group(0) not in self.hours_text \
                    and not self._claim_negated(sentence, anyh.start()) \
                    and self._any_hour_bare(sentence, anyh, ctx, whole=not _ANY_HOUR_CTX_RE.search(sentence)):
                out.append(Violation("horario", anyh.group(0)))
            # Ronda 7 (r6v2-FN6-15): 'Puedes traerlos cualquier día hábil, incluidos sábados'.
            if _ADDED_DAYS_CTX_RE.search(sentence):
                for m in _ADDED_DAYS_RE.finditer(sentence):
                    rest = re.split(r"[.;,:\n]", sentence[m.end():], maxsplit=1)[0]
                    # Ronda 8 (r7gb-horario-11): ni dentro de una negación o excepción anterior de su cláusula.
                    before = re.split(r"[.;:\n]", sentence[:m.start()])[-1]
                    if _ADDED_DAYS_NEG_RE.search(rest) or _ADDED_DAYS_NEG_BEFORE_RE.search(before) \
                            or self._hours_backed(m.group("d") or m.group("e")):
                        continue
                    out.append(Violation("horario", m.group(0).strip(" ,;")))
            for m in CLOCK_RANGE_RE.finditer(sentence):
                before = sentence[:m.start()]
                if _RANGE_NOUN_BEFORE.search(before):
                    continue
                tail = sentence[m.end():]
                hour_unit = bool(re.match(r"\s*(?:h|hs|hrs?|horas|a\.?\s?m|p\.?\s?m)\b", tail))
                if not (hour_unit or hours_q or HOURS_CTX_RE.search(sentence)
                        or re.search(rf"\b{_DROP_OFF}\b[^.;\n]{{0,20}}$", before)):
                    continue
                if not self._hours_backed(m.group(0)):
                    out.append(Violation("horario", m.group(0)))
        # 'de 9 a. m. a 8 p. m.': el punto de 'a. m.' parte la oración, así que esas horas se revisan en el texto entero.
        for m in AMPM_SPAN_RE.finditer(t):
            if not self._hours_backed(m.group(0)):
                out.append(Violation("horario", m.group(0)))
        return out

    def _years_backed(self, sentence: str, m: re.Match[str], nums: list[int], ctx: str) -> bool:
        """Ronda 5 (conversaciones#12, integracion#10): 'N años' es la antigüedad de la empresa, no un plazo, si N es
        exactamente company.years_in_operation y la oración la afirma con tener, llevar o contar con ('Tenemos 12 años
        de experiencia', 'Llevamos 12 años en el mercado') o, ante una pregunta por los años, solo con el verbo. Con
        otra cifra, un rango, 'más de' o sin el dato en la KB, sigue siendo un plazo sin respaldo."""
        value = self.kb.known("company.years_in_operation")
        if not value or len(nums) != 1 or m.group("b"):
            return False
        kb_years = {int(x) for x in re.findall(r"\d+", self._norm_value(value))} | {
            n for w in re.findall(r"[a-z]+", self._norm_value(value)) if (n := parse_int(w)) is not None and n > 1}
        if nums[0] not in kb_years:
            return False
        before, after = sentence[:m.start()], sentence[m.end():]
        if not _YEARS_VERB_BEFORE_RE.search(before):
            return False
        return bool(_YEARS_AFTER_RE.match(after)) or (bool(_YEARS_Q_RE.search(ctx))
                                                       and bool(re.match(r"\s*(?:[.,;!]|$)", after)))

    def _elliptic_durations(self, sentence: str, m: re.Match[str], allowed: set[int], ctx: str) -> list[Violation]:
        """G2a-22: las cifras sin unidad que siguen al plazo `m` en la misma enumeración heredan su unidad y se
        validan igual ('…5 a 7 días hábiles y la de OLT, de 8 a 10' bloquea; '…y la de OLT, de 10 a 15' pasa)."""
        nxt = DURATION_RE.search(sentence, m.end())
        tail = sentence[m.end():nxt.start() if nxt else len(sentence)]
        out: list[Violation] = []
        for em in _ELLIPTIC_NUM_RE.finditer(tail):
            if _ELLIPTIC_BREAK_RE.search(tail[:em.start("a")]):
                break
            nums = [int(x) for x in (em.group("a"), em.group("b")) if x]
            if not all(n in allowed for n in nums):
                out.append(Violation("plazo", em.group(0).strip(" ,;")))
        return out

    # ------------------------------------------------------------------------------------------ horarios (HU3-27)
    @staticmethod
    def _parse_times(text: str, kb: bool = False) -> list[set[int]]:
        """Horas de `text` en minutos desde medianoche: una lista con las lecturas posibles de cada hora. '9' sin
        sufijo puede ser 9:00 o 21:00; en la KB se resuelve como horario de oficina (de 1 a 7, por la tarde)."""
        out: list[set[int]] = []
        for m in TIME_TOKEN_RE.finditer(text):
            if m.group("noon"):
                out.append({720})
                continue
            if m.group("midnight"):
                out.append({0})
                continue
            h = parse_int(m.group("h"))
            minutes = int(m.group("m") or 0)
            if h is None or h > 24 or minutes > 59:
                continue
            suf = re.sub(r"[\s.]", "", m.group("suf") or "")
            part = m.group("part") or ""
            if part == "noche" and h == 12:
                hours = {0}  # Ronda 7 (r6v2-FN6-12): 'a las 12 de la noche' es medianoche, no mediodía
            elif suf == "pm" or part in ("tarde", "noche"):
                hours = {h + 12 if h < 12 else h}
            elif suf == "am" or part in ("manana", "madrugada"):
                hours = {h % 12}
            elif suf or h > 12 or h == 0:
                hours = {h % 24}
            elif kb:
                hours = {h + 12 if h <= 7 else h}
            else:
                hours = {h, (h + 12) % 24}
            out.append({x * 60 + minutes for x in hours})
        return out

    @staticmethod
    def _parse_days(text: str) -> set[int]:
        days: set[int] = set()
        rest = text
        for m in _DAY_RANGE_RE.finditer(text):
            a, b = (m.group("a"), m.group("b")) if m.group("a") else (m.group("c"), m.group("d"))
            da, db = _DAY_NAMES.get(a.rstrip("s") if a not in _DAY_NAMES else a), _DAY_NAMES.get(b)
            if da is None or db is None:
                continue
            days |= set(range(da, db + 1)) if da <= db else set(range(da, 7)) | set(range(0, db + 1))
            rest = rest[:m.start()] + " " * (m.end() - m.start()) + rest[m.end():]
        for m in _DAY_SINGLE_RE.finditer(rest):
            word = m.group(0)
            if word in _DAY_NAMES and len(word) > 1:
                days.add(_DAY_NAMES[word])
        for rx, group in _DAY_GROUPS:
            if rx.search(text):
                days |= group
        return days

    @staticmethod
    def _kb_clauses(text: str) -> list[tuple[str, bool]]:
        """Ronda 8 (r7gb-horario-01): cláusulas del horario de la KB y si dicen que está cerrado (ver
        _KB_CLAUSE_SPLIT_RE): 'lunes a viernes de 9:00 a 18:00; fin de semana cerrado' da ('lunes a viernes de 9:00 a
        18:00', False) y ('fin de semana cerrado', True)."""
        out: list[str] = []
        cur, last = "", 0
        for m in _KB_CLAUSE_SPLIT_RE.finditer(text):
            cur += text[last:m.start()]
            last = m.end()
            closed = _KB_CLOSED_RE.search(cur)
            if m.group("soft") and not re.search(r"\d", cur) and (not closed or _KB_LISTED_DAY_RE.search(cur,
                                                                                                        closed.end())):
                # 'Sábados, domingos y festivos: cerrado' y 'cerrado sábados, domingos y festivos' siguen en la misma
                # cláusula; 'Domingos cerrado, sábados con cita' no.
                cur += m.group(0)
                continue
            out.append(cur)
            cur = ""
        out.append(cur + text[last:])
        return [(c, bool(_KB_CLOSED_RE.search(c))) for c in out if c.strip()]

    def _kb_days(self, text: str) -> set[int]:
        """Ronda 8 (r7gb-horario-01): días de recepción del texto de la KB, sin los de las cláusulas cerradas ('fin de
        semana cerrado', 'El fin de semana no hay recepción')."""
        if not _KB_CLOSED_RE.search(text):
            return self._parse_days(text)
        return set().union(*(self._parse_days(c) for c, closed in self._kb_clauses(text) if not closed))

    def _open_hours_text(self) -> str:
        """Ronda 8 (r7gb-horario-01): el horario de la KB sin sus cláusulas cerradas, para la coincidencia literal."""
        def build() -> str:
            parts = []
            for path in ("location.reception_hours", "contact.business_hours"):
                text = strip_accents(guard_text(str(self.kb.known(path) or "")))
                parts += [c for c, closed in self._kb_clauses(text) if not closed]
            return " ; ".join(parts)
        return self._cached("open_hours_text", build)

    def _kb_segments(self) -> list[tuple[set[int], set[int]]]:
        """G2b-17: tramos (días, horas) del horario de la KB ('Lunes a viernes, 9:00 a 18:00 h; sábados 9:00 a 13:00
        h' da dos tramos). Solo los tramos con días y horas."""
        def build() -> list[tuple[set[int], set[int]]]:
            out: list[tuple[set[int], set[int]]] = []
            for path in ("location.reception_hours", "contact.business_hours"):
                text = strip_accents(guard_text(str(self.kb.known(path) or "")))
                for seg in re.split(rf"[;\n]|\.\s|,?\s+y\s+(?=(?:los\s+|el\s+)?{_DAY_WORD}\b)|"
                                    rf",\s*(?=(?:los\s+|el\s+)?{_DAY_WORD}\b)", text):
                    # Ronda 8 (r7gb-horario-01): sin los días de una cláusula cerrada ('… (sábados y domingos cerrado)').
                    days, times = self._kb_days(seg), self._parse_times(seg, kb=True)
                    if days and times and (days, set().union(*times)) not in out:
                        out.append((days, set().union(*times)))
            return out
        return self._cached("kb_segments", build)

    def _schedule_claims(self, sentence: str) -> list[Violation]:
        """G2b-17: con horarios distintos por día en la KB, cada día que nombra la oración debe tener, en un mismo tramo
        de la KB, las horas que se le atribuyen ('los sábados de 9:00 a 18:00' no pasa si el sábado es de 9 a 13)."""
        segments = self._kb_segments()
        if len(segments) < 2 or "?" in sentence:
            return []
        ranges = [(m.start(), m.end()) for m in _DAY_RANGE_RE.finditer(sentence)]
        marks = sorted({a for a, _ in ranges} | {m.start() for rx, _ in _DAY_GROUPS for m in rx.finditer(sentence)} |
                       {m.start() for m in _DAY_SINGLE_RE.finditer(sentence)
                        if not any(a <= m.start() < b for a, b in ranges)})
        if not marks:
            return []
        frags = [m for rx in CLOCK_RES for m in rx.finditer(sentence)]
        if HOURS_CTX_RE.search(sentence):
            frags += list(CLOCK_RANGE_RE.finditer(sentence))
        bounds = [0] + [mk for mk in marks if mk > 0] + [len(sentence)]
        chunks: list[tuple[str, set[int], list[set[int]]]] = []
        for a, b in zip(bounds, bounds[1:]):
            text = sentence[a:b]
            times = [c for f in frags if a <= f.start() < b for c in self._parse_times(f.group(0))]
            chunks.append((text, self._parse_days(text), times))
        out: list[Violation] = []
        for i, (text, days, times) in enumerate(chunks):
            if days and not times and i > 0 and not chunks[i - 1][1]:
                times = chunks[i - 1][2]  # 'De 9:00 a 13:00 los sábados'
                text = chunks[i - 1][0] + text
            if not (days and times):
                continue
            if not any(days <= seg_days and all(c & seg_times for c in times) for seg_days, seg_times in segments):
                out.append(Violation("horario", text.strip(" ,.;")))
        return out

    def _kb_open_ranges(self) -> list[tuple[set[int] | None, int, int]]:
        """Ronda 6 (r5-G2-integrador#3): tramos abiertos (días, inicio, fin) del horario de la KB, en minutos. Las horas
        de cada tramo se emparejan en orden ('9:00 a 14:00 y 16:00 a 19:00' da dos); con un número impar no hay tramo.
        Los días son los del tramo o, si no nombra ninguno, los del horario completo (None si no hay días)."""
        def build() -> list[tuple[set[int] | None, int, int]]:
            out: list[tuple[set[int] | None, int, int]] = []
            for path in ("location.reception_hours", "contact.business_hours"):
                text = strip_accents(guard_text(str(self.kb.known(path) or "")))
                if not text:
                    continue
                all_days = self._kb_days(text) or None  # Ronda 8 (r7gb-horario-01): sin las cláusulas cerradas
                for seg in re.split(rf"[;\n]|\.\s|,?\s+y\s+(?=(?:los\s+|el\s+)?{_DAY_WORD}\b)|"
                                    rf",\s*(?=(?:los\s+|el\s+)?{_DAY_WORD}\b)", text):
                    times = [min(c) for c in self._parse_times(seg, kb=True) if len(c) == 1]
                    if len(times) < 2 or len(times) % 2:
                        continue
                    days = self._kb_days(seg) or all_days
                    out += [(days, a, b) for a, b in zip(times[::2], times[1::2]) if a < b]
            return out
        return self._cached("kb_open_ranges", build)

    def _hour_point(self, sentence: str, m: re.Match[str], ctx_days: frozenset[int] = frozenset()) -> str:
        """Ronda 6 (r5-G2-integrador#3): una hora suelta de recepción ('Te esperamos a las 10', 'Puedes pasar a las 11
        de la mañana') está respaldada si cae dentro de un tramo abierto de la KB, en un día de ese tramo. Solo con un
        verbo de visita o de recepción y sin verbos de apertura, cierre, contacto o entrega en la oración: 'Cerramos a
        las 10', 'Te llamamos a las 10' y 'Te los entregamos a las 10' siguen sin respaldo.

        Devuelve '' si `m` no es una hora suelta de visita; 'dentro' si cae en un tramo abierto; 'cierre' si solo
        coincide con la hora de cierre ('Te esperamos a las 6' con '9:00 a 18:00': la KB respalda '18:00' como dato,
        no como hora para llegar); 'fuera' en otro caso.

        Ronda 7 (r6v2-FN6-02): si la oración no nombra días, cuentan los de la visita que pidió el cliente
        (`ctx_days`, de _ctx_visit_days): 'Claro, te esperamos a las 10' ante '¿Puedo pasar el sábado?' devuelve 'dia'
        con la KB de lunes a viernes, aunque la hora caiga en el tramo. Ronda 7 (r6v2-FN6-12): 'entrega' si la hora
        de visita trae el equipo reparado o un resultado inmediato ('Puedes pasar por ellas a las 10')."""
        if not (m.re is CLOCK_RES[2] or (m.re in CLOCK_RES[:4] and re.search(r"\ba\s+las?\s+$", sentence[:m.start()]))):
            return ""
        return self._hour_point_at(sentence, m.start(), m.end(), ctx_days)

    def _hour_point_at(self, sentence: str, start: int, end: int, ctx_days: frozenset[int] = frozenset()) -> str:
        """Núcleo de `_hour_point` para la hora `sentence[start:end]`."""
        ranges = self._kb_open_ranges()
        if not ranges:
            return ""
        points = self._parse_times(sentence[start:end])
        if len(points) != 1:
            return ""
        if _POINT_VISIT_RE.search(sentence) and _POINT_RESULT_RE.search(sentence):
            return "entrega"
        if not _visit_sentence(sentence):
            return ""
        memo = self.__dict__.get("_point_days")  # una vez por oración, no por hora
        if memo is None or memo[0] is not sentence:
            memo = self.__dict__["_point_days"] = (sentence, self._parse_days(sentence))
        days = memo[1]
        from_ctx = not days and bool(ctx_days)
        if from_ctx:
            days = set(ctx_days)
        fits = [(a, b) for rd, a, b in ranges if not days or (rd is not None and days <= rd)]
        if from_ctx and not fits:
            return "dia"
        if any(a <= p < b for p in points[0] for a, b in fits):
            return "dentro"
        if any(p == b for p in points[0] for _, b in fits):
            # Ronda 8 (r7gb-horario-04/13/15): la hora de cierre dicha como límite ('a más tardar a las 6', 'máximo a
            # las 6', 'a las 6 como límite', 'a lo mucho a las 6', 'a las 6 lo más tarde') es el horario de la KB.
            if _LIMIT_BEFORE_RE.search(sentence[:start]) or _LIMIT_AFTER_RE.match(sentence, end):
                return "dentro"
            return "cierre"
        return "fuera"

    def _kb_schedule(self) -> tuple[set[int], set[int] | None]:
        def build() -> tuple[set[int], set[int] | None]:
            times = set().union(*self._parse_times(self.hours_text, kb=True)) if self.hours_text else set()
            # Ronda 8 (r7gb-horario-01): los días de una cláusula cerrada ('fin de semana cerrado') no son de recepción.
            days = set().union(*(self._kb_days(strip_accents(guard_text(str(self.kb.known(p) or ""))))
                                 for p in ("location.reception_hours", "contact.business_hours")))
            return times, (days or None)
        return self._cached("kb_schedule", build)

    def _hours_backed(self, fragment: str) -> bool:
        """¿La hora o el horario de `fragment` coincide con el de la KB, dicho en cualquier formato ('9:00 a 18:00',
        '9 a 18 hrs', '9 a. m. a 6 p. m.', 'de 9 de la mañana a 6 de la tarde', 'L-V')?"""
        frag = fragment.strip()
        if not self.hours_text or not frag:
            return False
        if frag in self._open_hours_text():  # Ronda 8 (r7gb-horario-01): no 'sábados' de '(sábados y domingos cerrado)'
            return True
        times, days = self._parse_times(frag), self._parse_days(frag)
        if not times and not days:
            return False
        kb_times, kb_days = self._kb_schedule()
        if any(not (candidates & kb_times) for candidates in times):
            return False
        return not days or (kb_days is not None and days <= kb_days)

    def _ctx_visit_days(self, ctx: str, hours: bool = False) -> frozenset[int]:
        """Ronda 7 (r6v2-FN6-02): días que el cliente pide para la visita o por los que pregunta si abren ('¿Puedo
        pasar el sábado?', '¿Abren los domingos?'), solo de las frases de `ctx` con verbo de visita o de apertura ('Desde
        el sábado no encienden' no cuenta). Una fecha o un feriado ('el 25 de diciembre', 'en Navidad') da
        _CTX_DATE_DAY, que ningún tramo de la KB contiene.

        Ronda 8 (r7gb-horario-06): por cláusula, no por frase (ver _CTX_CLAUSE_SPLIT_RE): 'Se me descompusieron el fin
        de semana, ¿puedo llevarlas hoy?' no pide el fin de semana, ni 'No puedo ir el sábado, ¿puedo pasar el lunes?'
        el sábado. Una cláusula vecina que solo nombra días se suma ('El sábado, ¿puedo pasar?').
        Ronda 8 (r7gb-horario-14, r7gb-hoy-09): ver _ctx_clause_days. Con `hours` (r7gb-horario-07) también cuenta la
        pregunta por el horario ('¿Qué horario tienen los sábados?', '¿A qué hora cierran el sábado?')."""
        if not ctx:
            return frozenset()
        today = _TURN_TODAY.get()
        clauses = [c for c in _CTX_CLAUSE_SPLIT_RE.split(ctx) if c.strip()]
        visit = [bool(_CTX_VISIT_RE.search(c) or hours and HOURS_Q_RE.search(c))
                 and (c.lstrip().startswith("¿") or not _CTX_OWN_NEG_RE.search(c)) for c in clauses]
        day_only = [bool(words := re.findall(r"[a-z]+|\d+", c))
                    and all(w in _CTX_DAY_ONLY_WORDS or w.isdigit() for w in words) for c in clauses]
        take: set[int] = set()
        for i in (i for i, v in enumerate(visit) if v):
            take.add(i)
            for step in (-1, 1):
                j = i + step
                while 0 <= j < len(clauses) and day_only[j]:
                    take.add(j)
                    j += step
        days: set[int] = set()
        for i in sorted(take):
            days |= self._ctx_clause_days(clauses[i], today)
        return frozenset(days)

    def _ctx_clause_days(self, clause: str, today: date | None) -> set[int]:
        """Días de una cláusula del pedido de visita.

        Ronda 8 (r7gb-hoy-09): 'este fin' es el fin de semana. Con `today` (la fecha que recibe check), 'hoy',
        'mañana' y 'pasado mañana' son su día de la semana; sin ella no se comparan, porque el guardarraíl no sabe qué
        día es (y bloquear cada '¿Puedo pasar hoy?' reemplazaría la confirmación correcta de lunes a viernes).
        Ronda 8 (r7gb-horario-14): una fecha con un día de la semana ('el lunes 14 de diciembre', 'el martes 15/12')
        cuenta como ese día; sin día de la semana, con `today` cuenta como el de su próxima ocurrencia y, sin ella, no
        se compara (como en la ronda 6: lo común es pedir un día hábil, y el -1 bloqueaba toda cita con fecha). Un
        feriado con nombre ('Navidad', 'día festivo') o de fecha fija (_FIXED_HOLIDAYS) es siempre _CTX_DATE_DAY."""
        named = self._parse_days(clause)
        days = set(named)
        if _CTX_WEEKEND_RE.search(clause):
            days |= {5, 6}
        if _CTX_NAMED_HOLIDAY_RE.search(clause):
            days.add(_CTX_DATE_DAY)
        if today is not None:
            for r in _CTX_RELATIVE_RE.finditer(clause):
                d = today + timedelta(days=2 if r.group("two") else 1 if r.group("one") else 0)
                days.add(_CTX_DATE_DAY if (d.day, d.month) in _FIXED_HOLIDAYS else d.weekday())
        for dm in _CTX_DAY_MONTH_RE.finditer(clause):
            day = int(dm.group("d") or dm.group("d2"))
            month = _MONTH_NUM[dm.group("m")] if dm.group("m") else int(dm.group("m2"))
            if (day, month) in _FIXED_HOLIDAYS:
                days.add(_CTX_DATE_DAY)
                continue
            if today is None:
                continue
            try:
                when = date(today.year, month, day)
                if when < today:
                    when = date(today.year + 1, month, day)
            except ValueError:
                days.add(_CTX_DATE_DAY)
                continue
            # Un día de la semana que no coincide con la fecha ('el lunes 15 de diciembre' en martes) no se verifica.
            days.add(when.weekday() if not named or when.weekday() in named else _CTX_DATE_DAY)
        return days

    def _ctx_days_backed(self, ctx_days: frozenset[int]) -> bool:
        kb_days = self._kb_schedule()[1]
        return kb_days is not None and _CTX_DATE_DAY not in ctx_days and ctx_days <= kb_days

    def _accepted_visit_day(self, t: str, ctx: str) -> list[Violation]:
        """Ronda 7 (r6v2-FN6-02 hueco previo, FN6-15): la respuesta que acepta la visita sin límite ('Claro, te
        esperamos.', 'Sí, te recibimos cualquier día hábil.', 'Sí, te recibimos de lunes a viernes.') ante un día del
        cliente fuera de los días de la KB confirma ese día, igual que el 'Sí.' que ya revisa _affirmed_proposal (solo
        se llama si esa no encontró nada, para no duplicar). Con una negación, un 'solo', un 'pero' o una remisión al
        asesor es una corrección y pasa."""
        ctx_days = self._ctx_visit_days(ctx)
        if not ctx_days or self._ctx_days_backed(ctx_days):
            return []
        if not _VISIT_ACCEPT_RE.match(t) or not _VISIT_ACCEPT_VERB_RE.search(t) or _VISIT_LIMIT_RE.search(t):
            return []
        frag = next((f for f in re.split(r"(?<=[.!?\n])", ctx) if _CTX_VISIT_RE.search(f)), ctx)
        return [Violation("horario", f"visita aceptada: {frag.strip(' ¿?¡!.')[:60]}")]

    def _accepted_payment(self, t: str, context_text: str) -> list[Violation]:
        """Ronda 7 (r6v2-FN6-14): 'No hay problema.', 'Claro, no hay problema.' o 'No te preocupes.' ante '¿Puedo pagar
        con tarjeta?' aceptan la forma de pago que propone el cliente, igual que el 'Sin problema.' que ya revisa
        _affirmed_proposal (solo se llama si esa no encontró nada). La propuesta, en la voz del laboratorio ('puedes
        pagar con tarjeta'), pasa por la regla de formas de pago. Una remisión al asesor, una negación o un 'pero' en
        el resto de la respuesta la vuelven una corrección."""
        if not context_text.strip():
            return []
        if _PAY_ANY_REPLY_RE.match(t) and _CTX_PAY_RE.search(strip_accents(guard_text(context_text))):
            # Ronda 8 (r7gb-readme-fab-01): 'Como te quede más cómodo.' ante '¿Cómo les pago?' acepta cualquier forma.
            value = self.kb.known("commercial.payment_methods")
            if value is None or not _PAY_UNIVERSAL_RE.search(self._norm_value(value)):
                return [Violation("afirmacion_sin_respaldo", "_si_: formas de pago: cualquiera"
                                  + ("" if value is None else _CONTRADICTS))]
        if not _PAY_ACCEPT_RE.match(t):
            return []
        rest = t[_PAY_ACCEPT_RE.match(t).end():]
        if _VISIT_LIMIT_RE.search(rest) or DEFERRAL_RE.search(rest):
            return []
        proposal_acc, _timing = _proposal_views(guard_text(context_text), bool(self.hours_text.strip()))
        if not proposal_acc or not _CTX_PAY_RE.search(strip_accents(proposal_acc)):
            return []
        # Ronda 8 (r7gb-pago-acepta-fp-05): si el resto nombra otras formas de pago y no la propuesta ('No hay
        # problema. Las formas de pago son transferencia o depósito' ante '¿Aceptan tarjeta?'), es una corrección: el
        # 'no hay problema' disculpa la pregunta. Lo que nombra el resto lo revisa _claims.
        named = {name for name, claim_rx, _kb in PAYMENT_ITEMS if claim_rx.search(rest)}
        proposed = {name for name, claim_rx, _kb in PAYMENT_ITEMS if claim_rx.search(strip_accents(proposal_acc))}
        if named and not named & proposed:
            return []
        found = [v for v in self._claims(proposal_acc) if v.detail.startswith("formas de pago")]
        return [Violation(v.rule, f"_si_: {v.detail}") for v in found[:1]]

    def _weekend_denied(self, sentence: str, m: re.Match[str]) -> bool:
        """Ronda 7 (r6v2-FPN-04): 'No trabajamos fines de semana', 'No abrimos sábados ni fines de semana' y 'Los fines
        de semana no recibimos' niegan la recepción en fin de semana, no son un plazo, si la KB tiene horario y ninguno
        de sus días es sábado ni domingo.

        Ronda 8 (r7gb-horario-12): también el cierre sin negar ('Cerramos los fines de semana', 'En fin de semana está
        cerrado', 'Descansamos los fines de semana') y, desde _durations, 'el/este <día>' ('El sábado no abrimos', 'No,
        el sábado está cerrado') con días disjuntos de los de la KB. Ronda 8 (r7gb-horario-03): una excepción después
        ('…, salvo los sábados', '…; los sábados sí') no lo niega (ver _day_exception)."""
        if not self.hours_text.strip():
            return False
        kb_days = self._kb_schedule()[1]
        days = self._parse_days(m.group(0)) or {5, 6}
        if not kb_days or kb_days & days:
            return False
        verb = (r"(?:(?:no|tampoco|nunca)\s+(?:se\s+)?(?:trabaj|abr|recib|atend|labor)\w*|"
                r"no\s+hay\s+(?:recepcion|servicio|atencion))")
        close = (r"(?<!\bno\s)(?<!\bni\s)(?<!\bnunca\s)(?<!\btampoco\s)\b(?:cerramos|descansamos|"
                 r"(?:esta|estamos|permanece\w*)\s+cerrad[oa]s?)")
        before = sentence[:m.start()]
        neg = None
        for neg in re.finditer(rf"\b{verb}\b|{close}\b", before):
            pass
        if neg and re.fullmatch(r"(?:\s*+(?:los|el|en|durante|sabados?|domingos?|ni|y|,))*+\s*+", before[neg.end():]):
            start = neg.start()
        elif re.match(rf"\s*+,?\s*+(?:(?:{verb}|{close})\b|no\s*+(?:[.;,!]|$))", sentence[m.end():]):
            start = m.start()
        else:
            return False
        return not self._day_exception(sentence[start:])

    def _day_exception(self, text: str) -> bool:
        """Ronda 8 (r7gb-horario-03): ¿`text` (lo que sigue al verbo negado) trae una excepción que nombra un día fuera
        de la KB o ninguno? 'No abrimos domingos, sábados sí', '…, salvo los sábados', '…, solo los sábados', '…, pero
        sí domingos' y '…, pero puedes pasar' la traen; '…; solo de lunes a viernes' y '…, pero sí de lunes a viernes'
        no (ver _DAY_EXCEPTION_RE)."""
        x = _DAY_EXCEPTION_RE.search(text)
        if not x:
            return False
        after = text[x.start():]
        days, kb_days = self._parse_days(after), self._kb_schedule()[1]
        return not (days and kb_days and days <= kb_days and not re.search(r"festiv|feriad", after))

    def _day_claim_bounded(self, sentence: str, m: re.Match[str]) -> bool:
        """Ronda 7: patrones de solo días que no afirman un día fuera de la KB.

        r6v2-FPN-04: 'No trabajamos sábados', 'No, no abrimos domingos', 'No trabajamos días festivos' con la KB de
        lunes a viernes: la negación pegada al verbo coincide con el horario (días disjuntos de los de la KB, o
        feriados que la KB no menciona). Sin horario en la KB sigue sin respaldo.

        Ronda 8 (r7gb-horario-02): solo con un verbo de apertura; 'No cerramos los sábados' afirma la apertura y
        'Cerramos los sábados' la niega. Ronda 8 (r7gb-horario-03): lo que sigue al verbo debe ser solo la lista de días
        (_DAY_LIST_RE) y una excepción después ('…; los sábados sí', 'salvo…', 'solo…', 'pero sí…') la anula, aunque
        quede dentro del patrón (ver _day_exception). Ronda 8 (r7gb-horario-12): 'Recibimos de lunes a viernes, no los
        sábados' (días afirmados de la KB y negados fuera de ella) y el rango de días negado ('No abrimos sábados y
        domingos', 'No, sábados y domingos no abrimos', 'Descansamos sábados y domingos').

        r6v2-FPN-07: 'el día que quieras' o 'cualquier día' acotado en la misma oración por un rango o grupo de días
        que la KB respalda ('Ven el día que te convenga, de lunes a viernes'); el rango se revisa con sus patrones.
        Ronda 8 (r7gb-horario-05): el rango debe ir pegado a la frase y acotarla ('…, de lunes a viernes', '… siempre
        que sea de lunes a viernes', 'De lunes a viernes, ven el día que quieras'); 'no solo de lunes a viernes',
        'aunque de lunes a viernes…', 'incluso…' o el rango en otra cláusula no acotan."""
        if not self.hours_text:
            return False
        kb_days = self._kb_schedule()[1]
        if m.re is CLOCK_RES[11] or m.re is CLOCK_RES[15]:
            claim = m.group(0)
            v = _OPEN_VERB_RE.match(claim) or _CLOSE_VERB_RE.match(claim)
            if not v:
                return False  # 'horario los sábados'
            negated = bool(_NEG_BEFORE_RE.search(sentence[:m.start()]))
            closing = v.re is _CLOSE_VERB_RE
            listed = claim[v.end():]
            if closing and negated:
                return False  # 'No cerramos los sábados'
            if not closing and not negated:
                cut = re.search(r",?\s*+\b(?:pero\s+)?(?:no|ni)\b", listed)  # 'de lunes a viernes, no los sábados'
                affirmed = self._parse_days(listed[:cut.start()]) if cut else set()
                if not (cut and affirmed and kb_days and affirmed <= kb_days):
                    return False
                listed = listed[cut.end():]
            if not _DAY_LIST_RE.fullmatch(listed) or self._day_exception(sentence[m.start() + v.end():]):
                return False
            days = self._parse_days(listed)
            if days:
                return kb_days is not None and not (days & kb_days)
            open_kb = " ".join(c for c, closed in self._kb_clauses(self.hours_text) if not closed)
            return bool(re.search(r"\b(?:festivos|feriados)\b", listed)) and not re.search(r"festiv|feriad", open_kb)
        if m.re is CLOCK_RES[5]:
            days = self._parse_days(m.group(0))
            if not days or not kb_days or days & kb_days:
                return False
            deny = (r"(?:(?:no|tampoco|nunca)\s+(?:se\s+)?(?:abr|trabaj|recib|atend|labor)\w*|"
                    r"(?<!\bno\s)(?<!\bni\s)(?:cerramos|descansamos)|(?:esta|estamos|permanece\w*)\s+cerrad[oa]s?)")
            if not (re.search(rf"\b{deny}\s+(?:(?:los|las|el|en|durante)\s+)?$", sentence[:m.start()])
                    or re.match(rf"\s*+,?\s*+(?:{deny}\b|no\s*+(?:[.;,!]|$))", sentence[m.end():])):
                return False
            return not self._day_exception(sentence[m.start():])
        if m.re is CLOCK_RES[14]:
            clause = re.split(r"[;:\n]", sentence[m.end():], maxsplit=1)[0]
            lead = re.split(r"[;:\n]", sentence[:m.start()])[-1]
            for rx in (_DAY_RANGE_RE, _DAY_GROUPS[1][0]):
                r = rx.search(clause)
                if r and r.start() <= 40 and _BOUND_RANGE_GAP_RE.fullmatch(clause[:r.start()]) \
                        and self._hours_backed(r.group(0)):
                    return True
                r = None
                for r in rx.finditer(lead):
                    pass
                if r and re.fullmatch(r"[\s,]*+", lead[r.end():]) and re.fullmatch(r"[\W_]*+(?:de\s+|entre\s+)?",
                                                                                   lead[:r.start()]) \
                        and self._hours_backed(r.group(0)):
                    return True  # 'De lunes a viernes, ven el día que quieras'
        return False

    def _day_before_verb(self, sentence: str) -> list[Violation]:
        """Ronda 8 (r7gb-horario-02/03): el día antes del verbo, que CLOCK_RES[11] no ve. 'Los sábados abrimos', 'Los
        sábados también recibimos', 'Los sábados no cerramos' y 'Ni los domingos cerramos' afirman la apertura en un
        día fuera de la KB; 'Los sábados no abrimos' y 'Los domingos descansamos' la niegan y pasan, salvo con una
        excepción después ('Domingos no trabajamos, sábados sí')."""
        if "?" in sentence:
            return []
        kb_days = self._kb_schedule()[1]
        out: list[Violation] = []
        for m in _DAY_BEFORE_VERB_RE.finditer(sentence):
            days = self._parse_days(m.group("d"))
            if days:
                outside = not (kb_days and days <= kb_days)
            else:  # 'festivos', 'días feriados'
                open_kb = " ".join(c for c, closed in self._kb_clauses(self.hours_text) if not closed)
                outside = not re.search(r"festiv|feriad", open_kb)
            if not outside:
                continue
            negated = bool(m.group("neg")) != bool(re.search(r"\b(?:no|ni|tampoco|nunca)\s+(?:(?:los|las|el|en)\s+)?$",
                                                             sentence[:m.start()]))
            if bool(m.group("open")) != negated or self._day_exception(sentence[m.end():]):
                out.append(Violation("horario", m.group(0)))
        return out

    def _ctx_day_hours(self, t: str, ctx: str) -> list[Violation]:
        """Ronda 8 (r7gb-horario-07): ante un día del cliente fuera de los de la KB ('¿A qué hora abren el sábado?',
        '¿Puedo pasar el sábado?', '¿Abren los domingos?'), una hora o un rango de la KB sin nombrar días ('Abrimos a
        las 9.', 'Te esperamos de 9 a 6.', 'Sí, de 9:00 a 18:00.', 'Cerramos a las 6.') confirma ese día: la KB respalda
        la hora, no el día. Si la respuesta nombra días ('… de lunes a viernes') se comparan con sus patrones; con una
        negación, un 'solo', un 'pero' o una remisión al asesor es una corrección y pasa."""
        if not self.hours_text:
            return []
        ctx_days = self._ctx_visit_days(ctx, hours=True)
        if not ctx_days or self._ctx_days_backed(ctx_days):
            return []
        if self._parse_days(t) or _CTX_DAY_LIMIT_RE.search(t):
            return []
        for sentence in _sentences(t):
            if "?" in sentence:
                continue
            frags = [m for rx in (*CLOCK_RES[:4], CLOCK_RES[9], CLOCK_RES[10], CLOCK_RES[12]) for m in rx.finditer(sentence)]
            frags += [m for m in CLOCK_RANGE_RE.finditer(sentence) if not _RANGE_NOUN_BEFORE.search(sentence[:m.start()])]
            hit = next((m for m in frags if self._hours_backed(m.group(0))), None)
            if hit:
                return [Violation("horario", f"{hit.group(0)} (día del cliente)")]
        return []

    def _any_hour_bare(self, sentence: str, m: re.Match[str], ctx: str, whole: bool) -> bool:
        """Ronda 8 (r7gb-horario-10): ¿la hora abierta `m` va sola? Con `whole`, la oración entera es la frase ('A la
        hora que gustes.') y el cliente pregunta por la visita o el horario; si no, su cláusula no tiene verbo ('Pásate
        cuando quieras, a cualquier hora.') y el verbo de visita está en otra cláusula de la oración. Un horario de la
        KB ya borrado por _mask_kb_hours (quedan espacios) la acota: 'De 9:00 a 18:00, a la hora que te acomode.'"""
        if whole:
            rest = sentence[:m.start()] + " " + sentence[m.end():]
            return bool(_ANY_HOUR_BARE_RE.fullmatch(rest)) and "   " not in rest \
                and bool(_CTX_VISIT_RE.search(ctx) or HOURS_Q_RE.search(ctx))
        a = max(sentence.rfind(c, 0, m.start()) for c in ",;:") + 1
        b = min((i for i in (sentence.find(c, m.end()) for c in ",;:.!") if i >= 0), default=len(sentence))
        rest = sentence[a:m.start()] + " " + sentence[m.end():b]
        return bool(_ANY_HOUR_BARE_RE.fullmatch(rest)) and "   " not in rest

    def _mask_kb_hours(self, t: str, ctx_days: frozenset[int] = frozenset()) -> str:
        """Borra los horarios que coinciden con la KB, para que '18 hrs' o '9 a 18 horas' no cuenten como plazo."""
        if not self.hours_text:
            return t
        out = t
        for m in SCHEDULE_SPAN_RE.finditer(t):
            before, after = t[max(0, m.start() - 40):m.start()], t[m.end():]
            if _DURATION_BEFORE_HOURS_RE.search(before) or _RANGE_NOUN_BEFORE.search(before):
                continue
            if re.match(_NOT_UNIT_AFTER_HOUR, after) is None:
                continue  # 'de 9 a 18 puertos', 'de 2 a 3 días'
            marked = bool(re.search(r":\d|[ap]\.?\s?m\b|\bh(?:rs?|s)?\b|\bhoras\b|\bde\s+la\s+", m.group(0)))
            context = t[max(0, m.start() - 80):m.end() + 40]
            if not (marked or HOURS_CTX_RE.search(context)):
                continue
            if self._hours_backed(m.group(0)):
                # Ronda 6 (r5-G2-integrador#3): 'Te esperamos a las 6 de la tarde' con cierre a las 18:00 no se borra.
                s0 = max(t.rfind(c, 0, m.start()) for c in ".!?\n") + 1
                if re.search(r"\ba\s+las?\s+$", t[s0:m.start()]):
                    s1 = min((i for i in (t.find(c, m.end()) for c in ".!?\n") if i >= 0), default=len(t))
                    if self._hour_point_at(t[s0:s1], m.start() - s0, m.end() - s0, ctx_days) in ("cierre", "dia",
                                                                                                "entrega"):
                        continue
                out = out[:m.start()] + " " * (m.end() - m.start()) + out[m.end():]
        return out

    def _cached(self, key: str, build):  # type: ignore[no-untyped-def]
        cache = self.__dict__.setdefault("_kb_claims_cache", {})
        if key not in cache:
            cache[key] = build()
        return cache[key]

    # ------------------------------------------------------------------------------------------ contacto
    @staticmethod
    def _parse_urls(urls: set[str]) -> list[tuple[str, str]]:
        out = []
        for u in urls:
            try:
                parts = urlsplit(u if "://" in u else f"http://{u}")
                host = (parts.hostname or "").lower().removeprefix("www.")
            except ValueError:
                continue
            if host:
                out.append((host, parts.path.rstrip("/")))
        return out

    @staticmethod
    def _same_host(found: str, allowed: str) -> bool:
        """Compara el host ORIGINAL con el permitido. Un host con caracteres no ASCII (homoglifos, acentos) solo pasa
        si el permitido también es un dominio internacionalizado y sus codificaciones IDNA coinciden."""
        found = found.lower().removeprefix("www.")
        if found.isascii():
            return found == allowed
        if allowed.isascii():
            return False
        try:
            return found.encode("idna") == allowed.encode("idna")
        except UnicodeError:
            return False

    def _url_allowed(self, candidate_original: str) -> bool:
        c = candidate_original.strip().rstrip(".,;:)!?¿¡\"'*_")
        if not c or any(ch.isspace() for ch in c):
            return False
        try:
            parts = urlsplit(c if "://" in c else f"http://{c}")
            host = parts.hostname or ""
        except ValueError:
            return False
        path = parts.path
        if ".." in path or "%2e" in path.lower() or "\\" in c:
            return False
        path = path.rstrip("/")
        for a_host, a_path in self.allowed_urls:
            # G2b-27: la ruta debe ser la de la KB; con la raíz en la KB solo pasan la raíz y '/'.
            if self._same_host(host, a_host) and path == a_path:
                return True
        return False

    def _phone_view(self, u: str) -> str:
        """Vista para teléfonos: 'dash', 'guion' o 'punto' entre dígitos a '-', y números con letra a dígitos."""
        v = _SPOKEN_SEP_RE.sub("-", re.sub(r"\bcero\b", "0", u))
        phrases = [p for p in number_phrases(v) if not v[p[0]].isdigit()]
        for start, end, value, _ in reversed(phrases):
            v = v[:start] + str(value) + v[end:]
        return v

    def _contact_data(self, original: str) -> list[Violation]:
        out: list[Violation] = []
        u, idx = _canon_map(original)
        u = mask_folios(u)
        allowed_phones = {str(p)[-10:] for p in self.allowed["phone"]}
        for view in (u, self._phone_view(u)):
            for m in PHONE_RE.finditer(view):
                digits = re.sub(r"\D", "", m.group(0))
                if _SERIAL_LEAD_RE.search(view[max(0, m.start() - 25):m.start()]):
                    continue
                if len(digits) >= 8 and digits[-10:] not in allowed_phones:
                    out.append(Violation("telefono", m.group(0)))
                    break
        if not out and _PHONEWORD_CTX_RE.search(u):
            for m in [*_PHONEWORD_RE.finditer(u), *_PHONEWORD_TOLL_RE.finditer(u)]:
                letters = _original_span(original, idx, m.start("word"), m.end("word"))
                if m.group("word") in _PHONEWORD_NOT or not letters.isupper():
                    continue  # solo cuenta la palabra en mayúsculas ('RAM'), no 'ext' ni 'ONT'
                digits = "".join(_KEYPAD.get(c, c) for c in re.sub(r"[^a-z0-9]", "", m.group(0)))
                if len(digits) >= 8 and digits[-10:] not in allowed_phones:
                    out.append(Violation("telefono", m.group(0)))
                    break
        rest = u
        for m in EMAIL_RE.finditer(u):
            found = _original_span(original, idx, m.start(), m.end()).strip()
            if not (found.isascii() and found.lower() in self.allowed_emails):
                out.append(Violation("correo", m.group(0)))
            rest = rest[:m.start()] + " " * (m.end() - m.start()) + rest[m.end():]
        for rx in URL_RES:
            for m in rx.finditer(rest):
                if not self._url_allowed(_original_span(original, idx, m.start(), m.end())):
                    out.append(Violation("url", m.group(0)))
        for m in URL_OBFUSCATED_RE.finditer(rest):
            out.append(Violation("url", m.group(0)))
        for rx in SOCIAL_RES:
            for m in rx.finditer(rest):
                out.append(Violation("url", m.group(0)))
        for m in HANDLE_RE.finditer(rest):
            out.append(Violation("url", m.group(0)))
        return out

    # ------------------------------------------------------------------------------------------ promesas
    @staticmethod
    def _promises(t: str, ta: str = "") -> list[Violation]:
        """Promesas de resultado, tasas de éxito y 'tiene arreglo' antes del diagnóstico. No cuentan si están negadas
        ('no siempre quedan funcionando'), en reserva ('no puedo asegurarte que quede como nuevo'), si son la condición
        o la pregunta indirecta de un 'si' ('un técnico te dice si tiene arreglo') o si la oración termina en pregunta."""
        out: list[Violation] = []
        hits: list[re.Match[str]] = []
        tm = _mark_stressed(t, ta)
        # Ronda 6 (reverif-new-D#26): 'Quedan funcionando siempre que la reparación sea viable' no promete; tampoco la
        # coincidencia de PROMISE_RE que cae dentro de esa misma promesa condicionada.
        conditioned = [(m.start(), m.end()) for m in RESULT_PROMISE_RE.finditer(t) if _result_conditioned(tm, m)]
        for rx in (PROMISE_RE, RESULT_PROMISE_RE, SUCCESS_RATE_RE, SURE_FIX_RE, LIKELY_FIX_RE, REPLACEMENT_RE,
                   _ALL_FIXABLE_RE):
            hits += [m for m in rx.finditer(t) if rx not in (PROMISE_RE, RESULT_PROMISE_RE)
                     or not any(s <= m.start() and m.end() <= e for s, e in conditioned)]
        for m in RETURN_RESULT_RE.finditer(t):
            head = re.split(r"[.;!?\n]", t[:m.start()])[-1]
            seg = re.split(r"[,:]", head)[-1]
            sym = _SYMPTOM_CYCLE_RE.search(seg)
            if sym and not _SYMPTOM_ACTION_RE.search(seg, 0, sym.start()):
                continue  # Ronda 7 (r6v2-FPN-05): 'Entiendo, se desconectan y luego vuelven a la red' repite la falla
            if not _VIABLE_IF_RE.search(head) and not re.search(r"\b(?:no|ni|nunca|jamas)\b", re.split(r",", head)[-1]) \
                    and not _result_conditioned(tm, m):
                hits.append(m)  # 'vuelven a operar en tu red'; no 'si tiene arreglo, vuelve a operar' ni 'no todos…'
        for m in [*FIX_CLAIM_RE.finditer(t), *SPECIFIC_FIX_RE.finditer(t)]:
            sentence = re.split(r"[.;!?\n]", t[m.start():])[0]
            head = re.split(r"[.;!?\n]", t[:m.start()])[-1]
            if DIAG_DEFERRAL_RE.search(head + sentence):
                continue  # 'Esa falla tiene solución'; no 'muchas fallas tienen solución tras el diagnóstico'
            if m.re is FIX_CLAIM_RE and re.search(r"\b(?:las|los)\s+que\s+(?:s_\s+)?$", tm[:m.start()]) \
                    and not re.search(r"\b(?:son|seran|van\s+a\s+ser)\s+(?:todas|todos|la\s+mayoria|casi|muchas|"
                                      r"muchos)\b", sentence):
                continue  # Ronda 6 (reverif-new-D#26): 'Las que tienen reparación vuelven a operar' es un relativo
            if m.re is SPECIFIC_FIX_RE and (_SPECIFIC_FIX_INDIRECT_RE.search(re.split(r",", head)[-1])
                                            or m.group("fix") and _promise_hedged(t, ta, m.start("fix"))):
                continue  # Ronda 5: 'te digo cuáles de tus equipos se pueden reparar'; '…, y si se puede reparar'
            hits.append(m)
        for m in ASSURANCE_RE.finditer(t):
            rest = re.split(r"[.;!?\n]", t[m.end():m.end() + 80])[0]
            if _RESULT_VERB_RE.search(rest):
                hits.append(m)  # 'te puedo asegurar que queda'; no 'te puedo asegurar que cada equipo se prueba'
        reported: list[tuple[int, int]] = []
        for m in sorted(hits, key=lambda x: x.start()):
            if any(s <= m.start() < e for s, e in reported):
                continue
            if "¿" in re.split(r"[.;!?\n]", t[:m.start()])[-1] and re.match(r"[^.;!\n]*\?", t[m.end():]):
                continue  # el bot pregunta ('¿Necesitas que queden funcionando para una fecha?')
            if _promise_hedged(t, ta, m.start()):
                continue
            out.append(Violation("promesa", m.group(0)))
            reported.append((m.start(), m.end()))
        return out

    def _affirmed_proposal(self, ta: str, context_text: str, conv: str) -> list[Violation]:
        """G2a-16: un 'sí' a secas ('Sí, claro.', 'Sí, sí hay', 'Claro que sí, te lo dejamos') al inicio de la
        respuesta afirma lo que propone la pregunta del cliente: '¿Me lo dejan en 300?', '¿El diagnóstico es gratis?',
        '¿Hay descuento por volumen?', '¿Tienen garantía de 6 meses?', '¿Lo tienen en una semana?', '¿Sí quedan
        funcionando?'. La pregunta se lee como afirmación y pasa por las mismas reglas de cifras, gratuidad, plazos,
        promesas y afirmaciones comerciales; lo que no respalde la KB bloquea el 'sí' con esa regla. Un 'pero' o un
        'aunque' justo después del 'sí' lo matizan y no cuenta.

        Ronda 5: también la aceptación con contenido que no repite la cifra ni el día ('Sí, te lo dejamos en ese
        precio', 'Claro, también recibimos ese día', 'Sí, sí abrimos'; ver _accepts_proposal). La propuesta pasa además
        por la regla de reacondicionamiento ('¿Reacondicionan OLT?'); la acción con fecha del propio cliente no se
        revisa como plazo ('¿Te paso los datos mañana?'), y su 'nosotros' es suyo ('Estamos en Monterrey')."""
        if not context_text.strip():
            return []
        m = _BARE_YES_RE.match(ta)
        if m:
            rest = ta[m.end():].lstrip(" ,;:.!¡")
            if _YES_CONTRAST_RE.match(strip_accents(rest)) or _YES_HANDOFF_RE.match(strip_accents(rest)):
                return []
        raw_acc = guard_text(context_text)
        proposal_acc, timing = _proposal_views(raw_acc, bool(self.hours_text.strip()))
        if not proposal_acc or (not m and not _accepts_proposal(ta, proposal_acc, raw_acc, self._home_anaphora)):
            return []
        proposal = strip_accents(proposal_acc)
        found = (self._money(mask_folios(proposal), proposal, conv)
                 + (self._durations(mask_folios(timing), proposal) if timing else [])
                 + self._promises(proposal, proposal_acc) + self._claims(proposal_acc)
                 + _refurbish_claims(self.kb, proposal, strip_accents(raw_acc), conv))
        if (not found and not _INTERROGATIVE_RE.search(proposal_acc)
                and _RESULT_Q_RE.search(proposal)):
            found = [Violation("promesa", _RESULT_Q_RE.search(proposal).group(0))]
        out: list[Violation] = []
        for v in found:
            if v.rule not in {x.rule for x in out}:
                out.append(Violation(v.rule, f"_si_: {v.detail}"))
        return out

    # ------------------------------------------------------------------------------------------ modelos y marcas
    def _kb_brand_names(self) -> list[tuple[str, list[re.Pattern[str]]]]:
        """(nombre, expresiones) de cada marca de la KB, con sus alias. Se calcula una vez por instancia."""
        cached = self.__dict__.get("_kb_brand_named")
        if cached is None:
            cached = []
            for b in self.kb.brands():
                name = str(b.get("name") or "")
                terms = {strip_accents(str(a)).lower() for a in [name, *b.get("aliases", [])] if a}
                # Ronda 4: también las variantes del vocabulario con la misma forma sin separadores ('VSOL' en la KB
                # reconoce 'V-SOL' en el texto).
                keys = {_brand_key(term) for term in terms}
                terms |= {v for v in BRAND_VOCAB if _brand_key(v) in keys}
                if name and terms:
                    cached.append((name, [_brand_regex(term) for term in terms]))
            self.__dict__["_kb_brand_named"] = cached
        return cached

    @staticmethod
    def _mask_codes(text: str) -> str:
        """El texto sin folios, correos, URL, firmware ni números de serie: nada de eso es un modelo. Ronda 4: el correo
        se quita ANTES que las URL; si no, 'gmail.com' se enmascara como URL, queda 'juan23@' y 'juan23' pasa como
        modelo no listado (y se guardaba en las notas como modelo de riesgo)."""
        cased = mask_folios(_canon(text, lower=False))
        cased = EMAIL_RE.sub(" ", cased.lower()) if "@" in cased else cased
        return NON_MODEL_CODE_RE.sub(" ", URL_MASK_RE.sub(" ", cased))

    def models_in(self, text: str, masked: str | None = None) -> dict[str, list[str]]:
        """Modelos de `text` como kb.analyze_models (confirmed, unconfirmed, unlisted), pero sin contar correos, URL,
        folios, firmware ni números de serie, y con los no listados solo si llevan dígitos: lo mismo que el guardarraíl
        cuenta como modelo. Para nombrar el modelo en el mensaje de reemplazo o en el aviso al LLM."""
        if not text or not text.strip():
            return {"confirmed": [], "unconfirmed": [], "unlisted": []}
        found = self.kb.analyze_models(self._mask_codes(text) if masked is None else masked)
        found["unlisted"] = [u for u in found["unlisted"] if any(c.isdigit() for c in u)]
        return found

    def _items(self, text: str) -> list[tuple[str, str, bool]]:
        """Modelos y marcas que menciona `text`, como (etiqueta, 'modelo' o 'marca', ¿de riesgo?). Son de riesgo los
        modelos por confirmar, los no listados con dígitos y las marcas fuera de la KB; los modelos confirmados y las
        marcas de la KB no. Los folios, correos y URL no cuentan, y un token solo con letras (QUIERO) no es modelo."""
        if not text or not text.strip():
            return []
        # Ronda 4: se consulta varias veces por respuesta con los mismos textos (historial, notas, cláusulas).
        cache: dict[str, list[tuple[str, str, bool]]] = self.__dict__.setdefault("_items_cache", {})
        hit = cache.get(text)
        if hit is not None:
            return list(hit)
        if len(cache) >= 2048:
            cache.clear()
        cased = self._mask_codes(text)
        found = self.models_in(text, cased)
        out = [(m, "modelo", False) for m in found["confirmed"]]
        out += [(m, "modelo", True) for m in found["unconfirmed"]]
        out += [(u, "modelo", True) for u in found["unlisted"]]
        t = strip_accents(cased.lower())
        t2 = _collapse_spelled(t)
        # Una coincidencia del vocabulario dentro de una marca compuesta de la KB ('alcatel' en 'Alcatel-Lucent') no es
        # otra marca.
        kb_named: list[str] = []
        spans: list[tuple[int, int]] = []
        spans2: list[tuple[int, int]] = []
        for name, rxs in self._kb_brand_names():
            hits = [m.span() for rx in rxs for m in rx.finditer(t)]
            spans += hits
            spans2 += [m.span() for rx in rxs for m in rx.finditer(t2)]
            if hits:
                kb_named.append(name)
        out += [(b, "marca", True) for b, rx in self.unlisted_brand_res
                if _outside(rx, t, spans) or _outside(rx, t2, spans2)]
        out += [(name, "marca", False) for name in kb_named]
        result = list(dict.fromkeys(out))
        cache[text] = result
        return list(result)

    def _risky_items(self, text: str) -> tuple[list[str], list[str]]:
        """(modelos de riesgo, marcas fuera de la KB) mencionados en `text`."""
        items = self._items(text)
        return ([label for label, kind, risky in items if risky and kind == "modelo"],
                [label for label, kind, risky in items if risky and kind == "marca"])

    @staticmethod
    def _reference(items: list[tuple[str, str, bool]]) -> list[tuple[str, str, bool]]:
        """A qué equipo se refiere un texto: sus modelos y marcas de riesgo; las marcas de la KB solo si no nombra un
        modelo ('la Huawei MA5800-X7' es el modelo, no la marca)."""
        models = [it for it in items if it[1] == "modelo"]
        risky_brands = [it for it in items if it[1] == "marca" and it[2]]
        safe_brands = [] if models else [it for it in items if it[1] == "marca" and not it[2]]
        return models + risky_brands + safe_brands

    def _antecedent(self, context_text: str, conversation_text: str, pending_items: list[str] | tuple[str, ...],
                    last_items: list[str] | tuple[str, ...] | None) -> list[tuple[str, str, bool]]:
        """El equipo del que se habla: el que nombra el mensaje actual; si no nombra ninguno, el último que mencionó
        el cliente (notas de la conversación o la línea más reciente de conversation_text) y, a falta de ambos, los
        ítems de riesgo pendientes. Un mensaje en plural sin ítems ('¿Las reparan?') retoma además todos los de
        riesgo de la conversación (solo los del tipo que nombre: '¿y esas ONT?').

        Ronda 4: una marca de la KB sola no tapa el modelo de riesgo de esa marca ('Tengo OLT Huawei MA5800-X7' +
        '¿Las Huawei sí las reparan?' o 'Es Huawei.'); y si el último equipo es solo una marca, un tipo ('¿La OLT sí
        la reparan?') retoma los ítems de riesgo de ese tipo."""
        return self._antecedent_info(context_text, conversation_text, pending_items, last_items)[0]

    def _item_types(self, label: str, hints: dict[str, set[str]] | None = None) -> set[str]:
        """Tipos (OLT, ONT, STB) de un ítem: el de la KB si es un modelo de la KB; si no, los que nombran las líneas
        del cliente donde aparece (`hints`, de _type_hints); vacío si no se sabe."""
        types = self.__dict__.get("_model_types")
        if types is None:
            types = {f"{m.brand} {m.model}".strip(): str(m.type or "").upper() for m in self.kb.models()}
            self.__dict__["_model_types"] = types
        kb_type = types.get(label)
        return {kb_type} if kb_type else set((hints or {}).get(label, ()))

    def _type_hints(self, text: str) -> dict[str, set[str]]:
        """Para cada ítem de riesgo de `text`, los tipos que nombran las líneas donde aparece ('Son 60 ONT Nokia')."""
        hints: dict[str, set[str]] = {}
        for line in (text or "").splitlines():
            named = self._types_named(strip_accents(guard_text(line)))
            if named:
                for label, _, risky in self._items(line):
                    if risky:
                        hints.setdefault(label, set()).update(named)
        return hints

    @staticmethod
    def _types_named(plain: str) -> set[str]:
        return {name for name, rx in TYPE_WORD_RES if rx.search(plain)}

    def _of_types(self, items: list[tuple[str, str, bool]], types: set[str],
                  hints: dict[str, set[str]] | None = None) -> list[tuple[str, str, bool]]:
        """Los ítems de riesgo de esos tipos (o de tipo desconocido); los demás se quedan igual."""
        if not types:
            return items
        out = []
        for it in items:
            known = self._item_types(it[0], hints) if it[2] else set()
            if not known or known & types:
                out.append(it)
        return out

    def _same_brand(self, items: list[tuple[str, str, bool]], pool_risky: list[tuple[str, str, bool]],
                    types: set[str] = frozenset(),
                    hints: dict[str, set[str]] | None = None) -> list[tuple[str, str, bool]]:
        """Si `items` solo nombra marcas de la KB (ningún modelo ni ítem de riesgo), le agrega los modelos de riesgo de
        esas marcas que el cliente mencionó ('Huawei' -> 'Huawei MA5800-X7')."""
        if not items or any(kind == "modelo" or r for _, kind, r in items):
            return items
        brands = tuple(label.lower() + " " for label, _, _ in items)
        extra = [it for it in pool_risky if it[1] == "modelo" and it[0].lower().startswith(brands)]
        return list(dict.fromkeys(items + self._of_types(extra, types, hints)))

    def _antecedent_info(self, context_text: str, conversation_text: str,
                         pending_items: list[str] | tuple[str, ...], last_items: list[str] | tuple[str, ...] | None
                         ) -> tuple[list[tuple[str, str, bool]], bool, dict[str, set[str]]]:
        """(antecedente, ¿lo nombra el mensaje actual?, tipos de los ítems según las líneas del cliente). Ver
        _antecedent."""
        ctx = strip_accents(guard_text(context_text or ""))
        types = self._types_named(ctx)
        hints = self._type_hints(conversation_text)
        pool = "\n".join([conversation_text or "", *pending_items, *(last_items or [])])
        pool_risky = [it for it in self._items(pool) if it[2]]
        own = self._reference(self._items(context_text))
        if own:
            return self._same_brand(own, pool_risky, types, hints), True, hints
        base: list[tuple[str, str, bool]] = []
        if last_items:
            base = self._reference(self._items("\n".join(last_items)))
        if not base:
            for line in reversed((conversation_text or "").splitlines()):
                base = self._reference(self._items(line))
                if base:
                    break
        if not base and pending_items:
            base = self._reference(self._items("\n".join(pending_items)))
        base = self._of_types(base, types, hints)  # '¿y esas ONT?' no retoma la OLT de riesgo
        if (base or types) and not any(kind == "modelo" for _, kind, _ in base):
            # El último equipo es solo una marca (o el mensaje solo nombra un tipo): los modelos de riesgo de esa marca
            # y, si el mensaje nombra un tipo ('¿La OLT sí la reparan?'), los de riesgo de ese tipo.
            base = self._same_brand(base, pool_risky, types, hints)
            if types:
                base = list(dict.fromkeys(base + self._of_types(pool_risky, types, hints)))
        if PLURAL_REF_RE.search(ctx):
            base = list(dict.fromkeys(base + self._of_types(pool_risky, types, hints)))
        return base, False, hints

    # Notas persistentes de la conversación (conv.notes): 'riesgo:<modelo|marca>:<etiqueta>' guarda los ítems de
    # riesgo que el cliente mencionó (los 10 más recientes) y 'ultimo_equipo:<riesgo|confirmado>:<e1>|<e2>' el
    # último equipo que nombró. Así un modelo sigue en juego aunque salga de la ventana del historial.
    RISK_NOTE = "riesgo:"
    LAST_NOTE = "ultimo_equipo:"
    MAX_RISK_NOTES = 10

    def note_items(self, notes: list[str], text: str) -> list[str]:
        """Notas actualizadas con los ítems que menciona `text` (mensaje entrante del cliente)."""
        items = self._items(text)
        notes = list(notes or [])
        if not items:
            return notes
        risky = [f"{self.RISK_NOTE}{kind}:{label}" for label, kind, r in items if r]
        others = [n for n in notes if not n.startswith(self.RISK_NOTE) or n in risky]
        kept = [n for n in notes if n.startswith(self.RISK_NOTE) and n not in risky]
        kept = (kept + risky)[-self.MAX_RISK_NOTES:]
        notes = [n for n in others if not n.startswith(self.RISK_NOTE)] + kept
        ref = self._reference(items)
        if ref and all(kind == "marca" and not r for _, kind, r in ref):
            # Ronda 4: 'Es Huawei.' después de 'Tengo una OLT MA5800-X7' no reemplaza el último equipo de riesgo de esa
            # marca por la marca sola (la anáfora seguiría en el modelo).
            brands = tuple(label.lower() + " " for label, _, _ in ref)
            _, last = self.noted_items(notes)
            if last and any(label.lower().startswith(brands) for label in last):
                return notes
        if ref:
            state = "riesgo" if any(r for _, _, r in ref) else "confirmado"
            notes = [n for n in notes if not n.startswith(self.LAST_NOTE)]
            notes.append(f"{self.LAST_NOTE}{state}:{'|'.join(label for label, _, _ in ref)}")
        return notes

    def noted_items(self, notes: list[str]) -> tuple[list[str], list[str] | None]:
        """(ítems de riesgo pendientes, etiquetas del último equipo) guardados en las notas."""
        pending = [n.split(":", 2)[2] for n in notes or [] if n.startswith(self.RISK_NOTE) and n.count(":") >= 2]
        last = None
        for n in notes or []:
            if n.startswith(self.LAST_NOTE) and n.count(":") >= 2:
                last = [label for label in n.split(":", 2)[2].split("|") if label]
        return pending, last

    @staticmethod
    def _prepare(clause_lower_acc: str) -> tuple[str, str]:
        """(cláusula preparada sin acentos, la misma sin lo negado). Marca 'sí' como _si_, las negaciones que afirman
        ('no hay problema') como _afirma_, las universales ('no importa la marca') como _universal_ (y _toda_marca_ o
        _todo_modelo_), 'resolver dudas' como _dudas_ y 'te lo resuelve un asesor' como _remite_."""
        c = _SI_RE.sub(" _si_ ", clause_lower_acc)
        c = strip_accents(c)
        c = INSTRUCTION_RE.sub(" _instruccion_ ", c)  # 'responde *ok*', 'escribe *asesor*': no afirman nada
        c = re.sub(r"\bsi\s+no\b", " _sino_ ", c)  # 'si no, seguimos con tus datos' es condicional
        c = AFFIRMING_NEG_RE.sub(" _afirma_ ", c)
        c = NO_IMPORTA_BRAND_RE.sub(" _toda_marca_ _universal_ ", c)
        c = NO_IMPORTA_MODEL_RE.sub(" _todo_modelo_ _universal_ ", c)
        c = UNIVERSAL_NEG_RE.sub(" _universal_ ", c)
        c = NOT_ONLY_RE.sub(" ", c)
        c = DUDAS_RE.sub(" _dudas_ ", c)
        # Ronda 4: 'el diagnóstico se hace equipo por equipo', 'la reparación solo se hace si tú la autorizas'.
        c = PROCESS_SUBJECT_RE.sub(lambda m: re.sub(r"\bse\s+\w+$", " _proceso_", m.group(0)), c)
        if REMIT_WHO_RE.search(c):
            c = REMIT_VERB_RE.sub(" _remite_ ", c)
        c = re.sub(r"\s+", " ", c).strip()
        return c, NEGATION_SCOPE_RE.sub(" ", c)

    def _bound_clitic(self, clitic: str, before: str) -> bool:
        """¿El clítico ('lo', 'la', 'los', 'las') tiene antes, en la misma oración, un sintagma que concuerda con él y
        no es el equipo del cliente? 'El folio ... es RAM-001024; guárdalo', 'cada equipo ... antes de entregártelo',
        'identificamos la pieza dañada y la reemplazamos'. No cuentan los tipos, modelos o marcas ('la OLT la
        reparamos'), lo que va tras una preposición ni otro clítico ('la reparamos y la entregamos')."""
        if GENERIC_NP_RE.search(before):
            return True
        dets = _NP_NUMBER_GENDER.get(clitic, set())
        for m in NP_ANTECEDENT_RE.finditer(before):
            if (m.group(1) not in dets or _NP_NOT_ANTECEDENT.match(m.group(2)) or PROCLITIC_RE.match(before, m.start())
                    or self._items(m.group(2))):
                continue
            prev = before[:m.start()].split()
            if prev and prev[-1] in _PREPOSITIONS:
                continue
            return True
        return False

    def _explicit_anaphora(self, low: str, prepared: str, prefix: str = "") -> bool:
        """¿La cláusula retoma un equipo sin nombrarlo? 'ese modelo', 'tu OLT', 'eso', 'la reparamos', 'repararla',
        'envíalo'. Un clítico con antecedente en la misma oración (`prefix`: las cláusulas anteriores de la oración) no
        cuenta: 'cada equipo ... te lo entregamos', 'El folio es RAM-001024; guárdalo'."""
        if ANAPHORA_RE.search(prepared) or POSSESSIVE_RE.search(prepared) or ESO_RE.search(prepared):
            return True
        head = (prefix + " ") if prefix else ""
        for m in (*PROCLITIC_RE.finditer(prepared), *ENCLITIC_RE.finditer(prepared)):
            clitic = re.search(r"(?:los|las|lo|la)$", m.group(0)) if m.re is ENCLITIC_RE else None
            word = clitic.group(0) if clitic else m.group(0).split()[0]
            if not self._bound_clitic(word, head + prepared[:m.start()]):
                return True
        for m in IMPERATIVE_CLITIC_RE.finditer(low):
            word = re.search(r"(?:los|las|lo|la)$", m.group(0))
            if not word or not self._bound_clitic(word.group(0), head + strip_accents(low[:m.start()])):
                return True
        return False

    @staticmethod
    def _echo(clause: str, items: list[tuple[str, str, bool]]) -> bool:
        """¿La cláusula solo repite el dato ('Huawei MA5800-X7', '20 OLT MA5800-X7 en Puebla')? Ítems, cifras,
        sustantivos de equipo, palabras vacías y nombres propios."""
        known = {tok for label, _, _ in items for tok in re.findall(r"[a-z0-9]+", strip_accents(label.lower()))}
        for k, tok in enumerate(re.findall(r"\w+", clause)):
            low = strip_accents(tok.lower())
            if low in known or low in _ECHO_WORDS or any(ch.isdigit() for ch in low) or low == "_":
                continue
            if k > 0 and tok[:1].isupper():
                continue  # nombre propio: 'en Puebla', 'de Monterrey'
            return False
        return True

    @staticmethod
    def _split(cased: str) -> list[tuple[str, str]]:
        """Cláusulas con el separador que las sigue (':' marca un encabezado como 'Anoto:' o '• Marca y modelo:')."""
        parts: list[tuple[str, str]] = []
        pos = 0
        for m in CLAUSE_SPLIT_RE.finditer(cased):
            parts.append((cased[pos:m.start()], m.group(0).strip()))
            pos = m.end()
        parts.append((cased[pos:], ""))
        return [(c, d) for c, d in parts if c.strip()]

    def _split_and(self, parts: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """Ronda 4 (HU3-28): parte también en ' y ' + artículo cuando los dos lados nombran su propio equipo y el de la
        derecha dice algo más que el ítem: 'El HG8245H sí lo reparamos y el F670L lo evalúa un técnico con diagnóstico'.
        'Reparamos el HG8245H y el F670L' no se parte: el verbo vale para los dos."""
        out: list[tuple[str, str]] = []
        for clause, sep in parts:
            pos = 0
            for m in AND_ITEM_SPLIT_RE.finditer(clause):
                left, right = clause[pos:m.start()], clause[m.end():]
                right_items = self._items(right.split(",")[0])
                # Ronda 5: 'y el F670L igual, con diagnóstico' es una elipsis: sin verbo propio, hereda el del lado
                # izquierdo y no se parte.
                bare = _ELLIPSIS_RE.sub(" ", right.split(",")[0]).strip(" .!?")
                if (self._items(left) and right_items
                        and not self._echo(bare, right_items)):
                    out.append((left, "y"))
                    pos = m.end()
            out.append((clause[pos:], sep))
        return out

    def _bm_claim(self, plain: str, items: list[tuple[str, str, bool]]) -> Violation | None:
        """Afirmaciones universales o casi universales de marca o modelo con verbo de servicio, haya o no un ítem en
        juego: 'Reparamos todas las marcas', 'Manejamos la mayoría de las marcas', 'reparamos equipos de muchas otras
        marcas'. Pasan 'Recibimos equipos de cualquier marca para diagnóstico' (coherente con la KB), 'Las principales
        marcas que atendemos son Huawei, ZTE y FiberHome' (el verbo va después) y la remisión a diagnóstico."""
        uni = UNIVERSAL_BM_RE.search(plain)
        verbs = [m.group(0) for m in SERVICE_VERB_RE.finditer(plain)]
        if uni and verbs and not (RECEIVE_FOR_DIAG_RE.search(plain) and all(RECEIVE_VERB_RE.match(v) for v in verbs)):
            rule = "marca_no_listada" if re.search(r"marca|fabricante", uni.group(0)) else "modelo_no_confirmado"
            return Violation(rule, f"{uni.group(0).strip()} (afirmación universal)")
        near = NEAR_UNIVERSAL_BM_RE.search(plain)
        if not near or FREQUENT_BRANDS_RE.search(plain) or (
                DIAG_DEFERRAL_RE.search(plain) or DEFERRAL_RE.search(plain) or COVERAGE_RE.search(plain)):
            return None
        listed = bool(re.search(r"marcas|fabricantes|modelos", near.group(0)))
        if not listed and not any(kind == "marca" for _, kind, _ in items):
            return None  # 'entre otros equipos': solo cuenta tras una lista de marcas
        if not SERVICE_VERB_RE.search(plain[:near.start()]) and not _topicalized_verb(plain, near.end()):
            return None
        rule = "modelo_no_confirmado" if "modelo" in near.group(0) else "marca_no_listada"
        return Violation(rule, f"{near.group(0).strip()} (afirmación casi universal)")

    @staticmethod
    def _service_talk(plain: str) -> bool:
        """Ronda 5 (integración #4): ¿la cláusula (sin acentos, sin lo negado) habla de reparación, compatibilidad o
        diagnóstico, o de un equipo? Los verbos genéricos del negocio ('trabajamos', 'atendemos') no cuentan solos."""
        rest = GENERIC_BIZ_VERB_RE.sub(" ", plain)
        return bool(STRONG_SERVICE_RE.search(rest) or UNIVERSAL_RE.search(rest) or SERVICE_VERB_RE.search(rest)
                    or NOUN_CAP_RE.search(rest) or DIAG_DEFERRAL_RE.search(rest)
                    or re.search(rf"\b{_EQUIP_NOUN}\b", rest) or ALL_WORDS_RE.search(rest)
                    or any(rx.search(rest) for _, rx in TYPE_WORD_RES))

    @staticmethod
    def _generic_business(plain: str) -> bool:
        """Ronda 5: verbo genérico del negocio con complemento de logística, horario, pago o tipo de cliente."""
        return bool(GENERIC_BIZ_VERB_RE.search(plain) and NON_EQUIP_COMPLEMENT_RE.search(plain))

    def _models_and_brands(self, original: str, context_text: str, conversation_text: str,
                           pending_items: list[str] | tuple[str, ...] = (),
                           last_items: list[str] | tuple[str, ...] | None = None) -> list[Violation]:
        cased = _protect_abbreviations(_canon(original, lower=False))
        parts = self._split_and(self._split(cased))
        base, from_ctx, hints = self._antecedent_info(context_text, conversation_text, pending_items, last_items)
        ctx = strip_accents(guard_text(context_text or ""))
        service_q = is_question(context_text) and not other_topic(context_text)
        direct_q = service_q and bool(DIRECT_SERVICE_Q_RE.search(_SUBORDINATE_RE.sub(" ", ctx)))
        # Ronda 5 (integración #4): con el antecedente solo en el historial (notas o líneas anteriores) y un mensaje
        # que no señala su equipo, el ítem de riesgo cuenta solo si la respuesta habla de reparación, compatibilidad o
        # diagnóstico. No cuentan la acción propia del cliente ('¿Te paso el modelo por aquí?', '¿Te escribo mañana?'),
        # la pregunta por el catálogo ('¿Qué equipos reparan?'), el 'eso' de cortesía ('De nada, para eso estamos') ni
        # un verbo genérico con complemento de logística u horario ('Trabajamos con Estafeta y DHL').
        points = from_ctx or bool(CTX_POINT_RE.search(ctx) or PROCLITIC_RE.search(ctx) or CTX_ENCLITIC_RE.search(ctx))
        if not points and not direct_q and _CLIENT_COMM_RE.search(ctx):
            service_q = False
        catalog_q = not points and bool(CATALOG_Q_RE.search(ctx))
        history_only = not points and (catalog_q or not direct_q)
        # Ronda 4: ¿el mensaje del cliente puede referirse a su equipo? Sí, salvo que pregunte por el negocio ('¿Con
        # quién trabajan?', '¿Hay descuento por volumen?') o solo pida atención ('Hola, ¿me pueden ayudar?') sin
        # nombrarlo, retomarlo ('¿Las reparan?', '¿Y eso?') ni preguntar directo por el servicio. Entonces un 'sí' o la
        # oferta general no hablan del modelo del historial (ante la petición de atención, si no habla de reparar).
        retakes = from_ctx or direct_q or bool(CTX_REF_RE.search(ctx)) or bool(CTX_ENCLITIC_RE.search(ctx))
        business_q = (not retakes and bool(BUSINESS_Q_RE.search(ctx))) or catalog_q
        prepared_all = [self._prepare(c.lower()) for c, _ in parts]
        help_q = (not retakes and bool(HELP_Q_RE.search(ctx))
                  and not SERVICE_QUESTION_RE.search(HELP_Q_RE.sub(" ", ctx))
                  and any(HELP_REPLY_RE.search(p) for _, p in prepared_all))
        # Cláusulas anteriores de la misma oración (para el antecedente de un clítico).
        prefixes: list[str] = []
        acc = ""
        for k, (_, sep) in enumerate(parts):
            prefixes.append(acc)
            acc = "" if sep == "" else f"{acc} {prepared_all[k][0]}".strip()
        # Lo que nombran las cláusulas siguientes de la misma oración: 'Sí, las reparamos: la F660 es un modelo
        # confirmado' retoma la F660, no el modelo de riesgo del historial.
        next_refs: list[list[tuple[str, str, bool]]] = []
        following: list[tuple[str, str, bool]] = []
        for k in range(len(parts) - 1, -1, -1):
            next_refs.append(following if parts[k][1] else [])
            following = self._reference(self._items(parts[k][0])) + (following if parts[k][1] else [])
        next_refs.reverse()
        pool = "\n".join([context_text or "", conversation_text or "", *pending_items, *(last_items or [])])
        every_risky = [it for it in self._items(pool) if it[2]]
        # Ronda 6 (r5-G3-integrador#d): cláusulas que nombran el ítem de riesgo (o 'tu modelo') y lo remiten al
        # diagnóstico sin afirmarlo ('la MA5800-X7 la confirma un técnico con diagnóstico').
        deferring = [k for k, (c, _) in enumerate(parts)
                     if (any(r for _, _, r in self._items(c)) or _YOUR_MODEL_RE.search(prepared_all[k][1]))
                     and (DIAG_DEFERRAL_RE.search(prepared_all[k][0]) or DEFERRAL_RE.search(prepared_all[k][0]))
                     and not STRONG_SERVICE_RE.search(prepared_all[k][1])
                     and not UNIVERSAL_RE.search(prepared_all[k][1])]
        # Ronda 7 (r6v2-FN6-10): lo que esas cláusulas remiten, con los sujetos coordinados que las preceden ('la
        # MA5800-X7 y la C300 las confirma…'); 'tu modelo' remite todo el antecedente.
        deferred: list[tuple[str, str, bool]] = []
        for k in deferring:
            deferred += self._items(parts[k][0])
            if _YOUR_MODEL_RE.search(prepared_all[k][1]):
                deferred += base
            j = k - 1
            while j >= 0 and parts[j][1] in ("y", "e", "o", ","):
                deferred += self._items(parts[j][0])
                j -= 1
        out: list[Violation] = []
        prev_ref: list[tuple[str, str, bool]] = []
        for i, (clause, _) in enumerate(parts):
            low = clause.lower()
            prepared, plain = prepared_all[i]
            items = self._items(clause)
            ref = self._reference(items)
            # Universales y casi universales de marca o modelo con verbo de servicio: siempre.
            bm = self._bm_claim(plain, items)
            if bm:
                out.append(bm)
                prev_ref = ref or prev_ref
                continue
            strong = STRONG_SERVICE_RE.search(plain)
            universal = UNIVERSAL_RE.search(plain)
            weak = WEAK_AFFIRM_RE.search(plain)
            general = bool(GENERAL_OBJECT_RE.search(plain)) and not CLITIC_SERVICE_RE.search(plain)
            # Un tipo que nombra la cláusula ('reparamos decodificadores') descarta los ítems de riesgo de otro tipo
            # que vienen del historial; si el cliente acaba de nombrar el ítem o la cláusula responde 'sí', no.
            clause_types = set() if from_ctx or weak else self._types_named(plain)
            later = next_refs[i] if next_refs[i] and not any(r for _, _, r in next_refs[i]) else []
            mode: str | None = None
            antecedent: list[tuple[str, str, bool]] = []
            anaphora = self._explicit_anaphora(low, prepared, prefixes[i])
            generic_claim = bool((strong or universal) and not general and not items)
            if history_only and not self._service_talk(plain):
                # Ronda 5 (integración #4): 'De nada, para eso estamos', 'Con gusto te ayudo con eso'.
                if anaphora and not self._explicit_anaphora(low, ESO_RE.sub(" ", prepared), prefixes[i]):
                    anaphora = False
                # 'Trabajamos con Estafeta y DHL', 'Atendemos de lunes a viernes de 9:00 a 18:00'.
                if generic_claim and self._generic_business(plain):
                    generic_claim = False
            if catalog_q and not universal and not anaphora and not ALL_WORDS_RE.search(plain):
                generic_claim = False  # 'Atendemos OLT, ONT y decodificadores' ante '¿Qué tipo de equipos manejan?'
            if any(r for _, _, r in items):
                mode, antecedent = "estricto", [it for it in items if it[2]]
            elif anaphora or generic_claim:
                antecedent = self._same_brand(ref or prev_ref or later or base, every_risky)
                if COLLECTIVE_RE.search(prepared):
                    antecedent = list(dict.fromkeys(antecedent + every_risky))
                if not ref:
                    antecedent = self._of_types(antecedent, clause_types, hints)
                if any(r for _, _, r in antecedent):
                    mode = "estricto"
            # Respuesta a una pregunta por el servicio: un 'sí', la oferta general, o una afirmación fuerte sobre una
            # marca de la KB ('Las OLT Huawei son nuestra especialidad' ante '¿Reparan la MA5800-X7?'). La lista de
            # marcas frecuentes de la KB sí puede darse. Ronda 4: también una insinuación de capacidad ante una
            # pregunta directa ('Por lo que describes, es una reparación sencilla').
            brand_only = bool(items) and all(kind == "marca" for _, kind, _ in items)
            about_brand = bool(strong) and brand_only and not FREQUENT_BRANDS_RE.search(plain)
            # Aunque no pregunte: 'Tengo una OLT Huawei MA5800-X7' -> 'Las OLT Huawei son nuestra especialidad'.
            # Ronda 5: si el mensaje actual no nombra el equipo, cualquier modelo de riesgo de esa marca en la
            # conversación ('Los modelos Huawei están confirmados' con una MA5800-X7 antes de una Nokia). La lista de
            # marcas ante la pregunta por el catálogo ('Las marcas que más atendemos son Huawei, ZTE y FiberHome' ante
            # '¿Qué marcas reparan?') no habla de un modelo.
            brand_list = catalog_q and len({label.lower() for label, _, _ in items}) >= 2
            same_brand = about_brand and not brand_list and any(
                r and kind == "modelo" and label.lower().startswith(brand.lower())
                for label, kind, r in (base if from_ctx else base + every_risky) for brand, _, _ in items)
            hinted = direct_q and not items and bool(HINT_CAP_RE.search(plain) or _HINT_NOT_SERIOUS_RE.search(prepared))
            off_item = business_q or (help_q and not NOUN_CAP_RE.search(plain))
            if mode is None and ((service_q and not off_item
                                  and (weak or (strong and general and not items) or about_brand or hinted))
                                 or same_brand):
                if not ref and later:
                    antecedent = later
                else:
                    labels = {label for label, _, _ in ref}
                    matched = [it for it in base if it[0] in labels]
                    if not matched and about_brand and history_only:
                        matched = ref  # Ronda 5: una marca de la KB solo retoma los modelos de riesgo de esa marca
                    antecedent = self._same_brand(matched or base, every_risky)
                antecedent = self._of_types(antecedent, clause_types, hints)
                if any(r for _, _, r in antecedent):
                    mode = "debil"
            prev_ref = ref or prev_ref
            if mode is None:
                continue
            # Un 'Sí.' o 'Con gusto.' suelto toma su sentido de la cláusula siguiente ('Avisé a un asesor...').
            scope = prepared
            nxt = prepared_all[i + 1][0] if i + 1 < len(parts) else ""
            # Ronda 6 (r5-G2-limitaciones): también 'Sí, claro.' (dos afirmaciones sueltas) si el ítem de riesgo viene
            # solo del historial y lo que sigue remite al diagnóstico sin invitar a mandar el equipo: 'Sí, claro.
            # Primero va el diagnóstico.' pasa; 'Sí, con gusto. Mándalas y las revisamos.' o la misma respuesta a
            # '¿Reparan ZTE C300?' siguen afirmando el modelo. Ronda 7 (r6v2-FN6-01): tampoco ante una pregunta directa
            # por la reparación del modelo del historial ('¿Me la reparan?', '¿Es reparable?', '¿Reparan ese modelo?').
            if weak and not strong and (not re.sub(r"[\W_]+", "", plain.replace(weak.group(0).strip(" ,"), ""))
                                        or (not from_ctx and not direct_q
                                            and not re.sub(r"[\W_]+", "", WEAK_AFFIRM_RE.sub(" ", plain))
                                            and DIAG_DEFERRAL_RE.search(nxt) and not _SEND_INVITE_RE.search(nxt))):
                scope += " " + nxt
            elif (weak and not strong and NEG_SERVICE_RE.search(nxt)
                  and not re.sub(r"[\W_]+", "", WEAK_AFFIRM_RE.sub(" ", plain))):
                scope += " " + nxt  # Ronda 5: 'Sí, efectivamente: nada se repara sin tu autorización'
            head = parts[i - 1] if i > 0 else None
            after_head = bool(head and head[1] == ":" and len(head[0].split()) <= 5
                              and not STRONG_SERVICE_RE.search(prepared_all[i - 1][1]))
            if self._allowed(mode, clause, items, scope, plain, bool(weak), direct_q, after_head):
                continue
            # Ronda 6 (r5-G3-integrador#d): la oferta general por tipo ('Nos dedicamos a reparar OLT, ONT y STB a nivel
            # componente') no habla del modelo si otra cláusula de la respuesta lo nombra y lo remite al diagnóstico.
            # Un 'sí', una marca, un universal ('todo tipo de OLT') o una anáfora ('como la tuya') siguen bloqueando.
            # Ronda 7 (r6v2-FN6-10): solo si lo remitido cubre cada ítem de riesgo del antecedente (no otro modelo, ni
            # uno de dos) y la cláusula no lo retoma con 'como esa' o 'de esa serie'.
            if mode == "debil" and general and not weak and not items and not universal and not anaphora \
                    and any(k != i for k in deferring) and not _like_that(plain) \
                    and _deferral_covers(antecedent, deferred):
                continue
            risky = [it for it in antecedent if it[2]]
            rule = "modelo_no_confirmado" if any(kind == "modelo" for _, kind, _ in risky) else "marca_no_listada"
            hit = (strong or universal or weak)
            detail = hit.group(0).strip() if hit else clause.strip()[:60]
            out.append(Violation(rule, f"{detail} ({', '.join(label for label, _, _ in risky)})"))
        return out

    def _allowed(self, mode: str, clause: str, items: list[tuple[str, str, bool]], scope: str, plain: str,
                 weak: bool, direct_q: bool, after_head: bool) -> bool:
        """Lista de permitidos para una cláusula con un ítem de riesgo en juego. Modo 'estricto': la cláusula nombra el
        ítem o lo retoma (anáfora); 'debil': un 'sí' o la oferta general responden a una pregunta por el servicio."""
        claim = _CASE_BY_CASE_RE.sub(" ", INDIRECT_Q_RE.sub(" ", PROTASIS_RE.sub(" ", plain)))  # Ronda 5
        coverage = bool(DIAG_DEFERRAL_RE.search(scope) or DEFERRAL_RE.search(scope) or COVERAGE_RE.search(scope))
        if coverage:
            claim = VEMOS_RE.sub(" ", claim)  # 'lo vemos con diagnóstico' no afirma la reparación
        if STRONG_SERVICE_RE.search(claim) or UNIVERSAL_RE.search(claim) or "_afirma_" in claim:
            return False  # las afirmaciones fuertes se bloquean aunque la cláusula remita al diagnóstico
        negation = bool(NEG_SERVICE_RE.search(scope))
        neutral = bool(NEUTRAL_ACK_RE.search(scope)) or after_head or (not weak and bool(_CONFIRM_LATER_RE.search(scope)))
        capability = bool(NOUN_CAP_RE.search(claim))
        # Ronda 4: la palabra de logística solo exime si la cláusula de verdad trata de logística ('Muchos clientes nos
        # traen esa OLT' y 'Es muy común en nuestro laboratorio' no).
        logistics = bool(LOGISTICS_RE.search(scope)) and bool(LOGISTICS_ACT_RE.search(scope)) and not capability
        if mode == "debil":
            if direct_q:
                return coverage or negation or neutral
            return coverage or negation or neutral or logistics
        if weak and direct_q and not (coverage or negation or neutral):
            return False
        if "?" in clause or "¿" in clause or coverage or negation:
            return True
        if logistics or (neutral and not capability):
            return True
        return not weak and not capability and self._echo(clause, items)

    # ------------------------------------------------------------------------------------------ afirmaciones
    def _exempt(self, clause_acc: str, clause: str, term_start: int) -> bool:
        """¿La cláusula solo remite el dato a un asesor, o el término está dentro de una pregunta indirecta o de una
        condición cuya apódosis no afirma? 'Si necesitas factura, te la emitimos' no se exime."""
        scope = _conditional_scope(clause_acc, clause, term_start)
        if scope is not None:
            return scope  # "para saber si hay descuento", "un asesor te dice qué formas de pago aceptamos"
        if not DEFERRAL_RE.search(clause):
            return False
        cond = COND_SCOPE_RE.search(clause_acc)
        head = clause_acc[:cond.start()] if cond else clause_acc
        return not AFFIRM_CLAIM_RE.search(head)

    def _conditional_claims(self, ta: str) -> list[Violation]:
        """Afirmaciones en forma condicional con la apódosis tras la coma o antes del 'si': 'Si necesitas factura, te
        la emitimos', 'Si es urgente, lo adelantamos', 'También aceptamos, si prefieres pagar con tarjeta'. _claims
        parte las cláusulas en las comas y no ve juntas la condición y la apódosis; aquí se revisa la oración."""
        out: list[Violation] = []
        for sentence_acc in _clauses(_protect_abbreviations(ta), CLAUSE_SPLIT_RE):
            sentence = strip_accents(sentence_acc)
            acc = sentence_acc if len(sentence_acc) == len(sentence) else sentence
            for si in re.finditer(r"\bsi\b", acc):
                if _INDIRECT_LEAD_RE.search(sentence[:si.start()]):
                    continue
                comma = sentence.find(",", si.end())
                if comma >= 0:
                    nxt = re.search(r"\bsi\b", acc[comma + 1:])
                    end = comma + 1 + nxt.start() if nxt else len(sentence)
                    protasis, apodosis, apodosis_acc = sentence[si.start():comma], sentence[comma + 1:end], \
                        acc[comma + 1:end]
                else:
                    head = re.split(r"[;:]", sentence[:si.start()])[-1]
                    if not head.rstrip().endswith(","):
                        continue  # sin coma, la condición y la apódosis van en la misma cláusula de _claims
                    protasis, apodosis = sentence[si.start():], head
                    apodosis_acc = acc[si.start() - len(head):si.start()]
                if not DEFERRAL_RE.search(apodosis):
                    # La prisa o el precio en la apódosis ya afirman ('Si te urge, podemos adelantarlo', 'Si son
                    # muchas, te hacemos un buen precio'), aunque el verbo vaya con 'podemos'.
                    if (not self.kb.known("service_times.express_service") and _URGENT_PROTASIS_RE.search(protasis)
                            and _RUSH_APODOSIS_RE.search(apodosis)
                            and (_RUSH_STRONG_RE.search(apodosis) or _apodosis_affirms(apodosis, apodosis_acc))):
                        out.append(Violation("afirmacion_sin_respaldo", f"servicio urgente: {apodosis.strip()}"))
                    if (not self.kb.known("pricing.volume_discounts") and _VOLUME_PROTASIS_RE.search(protasis)
                            and _GOOD_PRICE_RE.search(apodosis)):
                        out.append(Violation("precio", apodosis.strip()))
                if not _apodosis_affirms(apodosis, apodosis_acc):
                    continue
                for rx, kb_path, label in CLAIM_RULES:
                    m = rx.search(protasis)
                    if not m:
                        continue
                    # Igual que en _claims: sin dato se bloquea y con dato debe coincidir con él ('Si necesitas
                    # factura, te la emitimos' con 'No emitimos factura' en la KB).
                    problem = self._claim_problem(label, kb_path, m, protasis, sentence, f"{protasis} {apodosis}")
                    if problem is not None:
                        out.append(Violation("afirmacion_sin_respaldo", f"{label}: {m.group(0)}{problem}"))
                if not self.kb.known("pricing.volume_discounts"):
                    m = DISCOUNT_RE.search(protasis)
                    if m:
                        out.append(Violation("precio", m.group(0)))
        return out

    def _warranty_texts(self) -> tuple[str, str]:
        """(cobertura, exclusiones) de la KB, normalizadas; '' si no se conocen."""
        def build() -> tuple[str, str]:
            excl = self.kb.known("warranty.exclusions")
            return self.coverage_text, (strip_accents(guard_text(str(excl))) if excl else "")
        return self._cached("warranty_texts", build)

    @staticmethod
    def _warranty_canon(text: str) -> str:
        """El texto más las formas canónicas de los alcances que nombra ('se mojaron' -> 'humedad')."""
        return " ".join([text] + [canon for rx, canon in _WARRANTY_SYNONYMS if rx.search(text)]) if text else ""

    @staticmethod
    def _warranty_scope(before: str) -> str:
        """Parte de `before` en la que una negación alcanza al calificador. G2b-14: el 'No,' que contesta una
        pregunta y 'solo' ('No, la garantía solo cubre…') cortan la negación, igual que 'pero' y 'si'."""
        before = re.split(r"\bpero\b|\bsi\b|\by\s+si\b", before)[-1]
        resets = list(_WARRANTY_NEG_RESET_RE.finditer(before))
        return before[resets[-1].end():] if resets else before

    def _warranty_negated(self, before: str) -> bool:
        """¿Niega el alcance lo que va antes del calificador? 'Excepto golpes, la garantía cubre…' no niega lo que
        sigue al verbo de cobertura."""
        before = self._warranty_scope(before)
        negs = list(_WARRANTY_NEG_RE.finditer(before))
        if not negs:
            return False
        last = negs[-1]
        return not (last.group(0) in _WARRANTY_LIST_NEG and COVER_VERB_RE.search(before[last.end():]))

    def _warranty(self, clause_acc: str, clause: str, inherited: bool = False) -> list[Violation]:
        coverage, exclusions = self._warranty_texts()
        coverage, exclusions = self._warranty_canon(coverage), self._warranty_canon(exclusions)
        topic = inherited or bool(WARRANTY_TOPIC_RE.search(clause))
        cover = bool(COVER_VERB_RE.search(clause))
        m = WARRANTY_ALWAYS_RE.search(clause)
        if m and (topic or cover or WARRANTY_CONTEXT_RE.search(clause)) and not self._exempt(clause_acc, clause,
                                                                                            m.start()):
            if m.group(0) not in coverage:
                return [Violation("garantia", f"garantía {m.group(0)}")]
        # NF6: 'si vuelve a fallar, te lo volvemos a reparar' es una cobertura aunque no diga 'garantía'.
        r = REREPAIR_RE.search(clause)
        if r and (topic or REFAIL_RE.search(clause)) and not coverage and not DEFERRAL_RE.search(clause):
            return [Violation("garantia", f"garantía {r.group(0)}")]  # el 'si' aquí es la condición de la promesa
        if not (topic or cover):
            return []
        # G2b-13: 'cubre todo' (aunque luego diga 'excepto golpes') o 'cualquier otra falla sí' necesita la KB.
        t = _WARRANTY_TOTAL_RE.search(clause)
        if t and (topic or REFAIL_RE.search(clause)) and not re.search(
                r"\b(?:no|ni)\b", self._warranty_scope(clause[:t.start()])) and not re.search(
                r"\b(?:tod[oa]s?|cualquier|total)\b", coverage) and not self._exempt(clause_acc, clause, t.start()):
            return [Violation("garantia", f"garantía {re.sub(r'[ ]+', ' ', t.group(0))}")]
        for q in WARRANTY_QUALIFIER_RE.finditer(clause):
            word = re.sub(r"\s+", " ", q.group(0))
            refail_cover = ((word in _COVER_WORDS or bool(_COVER_PHRASE_RE.match(word)))
                            and bool(REFAIL_RE.search(clause)))
            if not topic and word.split()[0] not in _SCOPE_QUALIFIERS and word not in _SCOPE_QUALIFIERS \
                    and not word.startswith(("tod", "contra")) and not refail_cover:
                continue  # sin la palabra garantía, solo cuentan los alcances ('te cubrimos cualquier falla')
            if word in ("incluye", "incluyen") and self.kb.known("warranty.offered") is True and re.match(
                    r"\s+(?:(?:la|una|su|tambien|siempre)\s+)*garantia\b(?!\s+(?:de|contra|para|total|complet|amplia))",
                    clause[q.end():]):
                continue  # HU3-30: 'Todas nuestras reparaciones incluyen garantía' solo dice que hay garantía
            if word in _WARRANTY_GENERIC_VERBS and _WARRANTY_REFER_RE.match(clause[q.end():]):
                continue  # 'aplica según la cotización' no afirma ningún alcance
            if word in _WARRANTY_GENERIC_VERBS and re.search(r"\bsi\b[^,;]*$", clause[:q.start()]) and not re.match(
                    r"[^,;]*\b(?:a|para|en|con|contra|sobre|aunque|incluso|tambien)\b", clause[q.end():]):
                continue  # 'Si la garantía aplica, te avisamos': el verbo va en la condición y no afirma un alcance
            negated = self._warranty_negated(clause[:q.start()])
            canon = next((c for rx, c in _WARRANTY_SYNONYMS if rx.search(word)), word)
            complement = word.startswith("otr") or (word in _COVER_WORDS and bool(
                _WARRANTY_COMPLEMENT_RE.match(clause[q.end():])))
            if negated and complement:  # G2b-14: 'no cubre otras fallas' repite que solo cubre lo de la KB
                backed = bool(coverage)
            elif negated:  # HU3-30: 'no cubre golpes ni humedad' se compara con warranty.exclusions
                backed = bool(exclusions) and (word in _COVER_WORDS or word in exclusions or canon in exclusions)
            else:
                backed = bool(coverage) and (word in _COVER_WORDS or bool(_COVER_PHRASE_RE.match(word))
                                             or word in coverage or canon in coverage)
            # 'Si vuelve a fallar, la garantía lo cubre': ese 'si' es la condición de la promesa, no una pregunta.
            refail = bool(REFAIL_RE.search(clause))
            # G2b-09: en 'la garantía te protege si falla otra parte' el 'si' va después del verbo de cobertura y
            # es la condición de la promesa, no una pregunta.
            ifs = list(re.finditer(r"\bsi\b", clause[:q.start()]))
            promise_if = bool(ifs) and topic and bool(COVER_VERB_RE.search(clause[:ifs[-1].start()]))
            exempt = bool(DEFERRAL_RE.search(clause)) if refail or promise_if else self._exempt(clause_acc, clause,
                                                                                              q.start())
            if not backed and not exempt:
                return [Violation("garantia", f"garantía {word}")]
        return []

    def _claims(self, ta: str, card_ctx: bool = False) -> list[Violation]:
        """Afirmaciones comerciales por cláusula. Sin dato en la KB se bloquean; con dato, deben coincidir con él
        (HU3-17): polaridad, elementos de una lista, cifra del lote mínimo, cita sí o no, quién paga el envío y, en la
        dirección, que la zona o la calle salgan de los datos de ubicación de la KB (HU3-40). Ronda 8: `card_ctx` dice
        que el cliente preguntaba por tarjetas de OLT (ver _equipment_card)."""
        out: list[Violation] = []
        acc = _protect_abbreviations(ta)
        plain = _strip_accents_same_length(acc)
        sentences = _spans(acc, CLAUSE_SPLIT_RE)
        item_checked: set[tuple[str, int]] = set()
        for si, (s0, s1) in enumerate(sentences):
            sentence_acc, sentence = acc[s0:s1], plain[s0:s1]
            next_acc = acc[sentences[si + 1][0]:sentences[si + 1][1]] if si + 1 < len(sentences) else ""
            colon = acc[s1:s1 + 1] == ":"
            clause_spans = _spans(sentence_acc, CLAIM_CLAUSE_SPLIT_RE)
            for ci, (c0, c1) in enumerate(clause_spans):
                clause_acc, clause = sentence_acc[c0:c1], sentence[c0:c1]
                deferred: bool | None = None
                # 'Cuando gustes, pasa a dejarlos': la invitación puede estar en la cláusula siguiente.
                reach = clause_spans[ci + 1][1] if ci + 1 < len(clause_spans) else c1
                for rx, kb_path, label in CLAIM_RULES:
                    if label == "citas":
                        # Ronda 6 (reverif-new-D#27): 'Tu OLT se apaga sin aviso' es el síntoma; cuenta el siguiente
                        # hallazgo de la cláusula ('Si se apaga sin aviso, puedes traerla sin cita').
                        # Ronda 7 (r6v2-FPN-02): 'Si necesitas algo más, solo tienes que avisar' es un cierre amable.
                        matches = [next((x for x in rx.finditer(clause) if not (
                            x.group(0).startswith("sin") and x.group(0).endswith("aviso")
                            and _NOTICE_SYMPTOM_BEFORE_RE.search(clause[:x.start()]))
                            and not self._courtesy_notice(x, sentence_acc, sentence, c0)), None)]
                    elif label == "servicio autorizado":
                        # Ronda 6 (reverif-D-04): 'nuestro centro de servicio de Vallejo' (o 'de la colonia Vallejo',
                        # 'del norte de la ciudad') nombra el lugar, no la marca; cuenta el siguiente hallazgo.
                        # Ronda 8 (r7gb-sedes-12): 'trabaja Huawei' al inicio de la cláusula solo tras 'con el que'.
                        matches = [next((x for x in rx.finditer(clause) if not self._service_center_place(
                            x, clause, sentence[c0 + x.end():]) and (not x.group("relwork") or re.search(
                                r"\bcon\s+(?:el|la|los|las)\s+que\s*+$", sentence[:c0]))), None)]
                    else:
                        matches = list(rx.finditer(clause)) if label == "dirección exacta" else [rx.search(clause)]
                    for m in matches:
                        if not m:
                            continue
                        if label == "antigüedad" and _ANTIQUITY_EXEMPT_BEFORE.search(clause[:m.start()]):
                            continue
                        if label == "citas" and _COURTESY_WHEN_RE.fullmatch(m.group(0)) and (
                                not _VISIT_VERB_RE.search(sentence[c0:reach])
                                or _NOTICE_BEFORE_RE.search(clause[:m.start()])):
                            continue  # G2b-18/20: 'Escríbeme cuando quieras', 'Te avisamos cuando puedas pasar'
                        if self._exempt(clause_acc, clause, m.start()):
                            continue
                        if deferred is None:
                            deferred = self._topic_deferred(clause_acc, sentence_acc, next_acc, colon)
                        if deferred:
                            continue
                        if label == "formas de pago" and _equipment_card(m.group(0), sentence, card_ctx):
                            continue  # Ronda 8 (r7gb-pago-tarjeta-olt-02): la tarjeta de la OLT, no la de pago
                        if label in ("formas de pago", "paqueterías"):
                            if (label, si) in item_checked:
                                continue
                            item_checked.add((label, si))
                        window = plain[s0 + c0:self._window_end(plain, s0 + c0 + m.end())]
                        problem = self._claim_problem(label, kb_path, m, clause, sentence, window)
                        if problem is not None:
                            out.append(Violation("afirmacion_sin_respaldo", f"{label}: {m.group(0)}{problem}"))
                for pos, label, found in self._footprint_claims(clause):
                    # 'un técnico puede ir a revisar…' no es una remisión al técnico: se exime sin el propio hallazgo.
                    blank = " " * len(found)
                    if self._exempt(clause_acc[:pos] + blank + clause_acc[pos + len(found):],
                                    clause[:pos] + blank + clause[pos + len(found):], pos) \
                            or self._claim_negated(clause, pos):
                        continue
                    if deferred is None:
                        deferred = self._topic_deferred(clause_acc, sentence_acc, next_acc, colon)
                    if not deferred:
                        rule = "horario" if label == "horario" else "afirmacion_sin_respaldo"
                        out.append(Violation(rule, f"{label}: {found}"))
                paid = _CLIENT_PAYS_RE.search(clause)
                if paid and not self._claim_negated(clause, paid.start()) \
                        and self._client_pays_problem(sentence, c0 + paid.start()) \
                        and not self._exempt(clause_acc, clause, paid.start()):
                    out.append(Violation("afirmacion_sin_respaldo", f"costo de envío: {paid.group(0)}{_CONTRADICTS}"))
                direct = _DIRECT_VISIT_RE.search(clause)
                if direct and self._appointment_required() and not self._exempt(clause_acc, clause, direct.start()) \
                        and not self._claim_negated(clause, direct.start()):
                    out.append(Violation("afirmacion_sin_respaldo", f"citas: {direct.group(0)}{_CONTRADICTS}"))
                origin = self._foreign_origin(clause)
                if origin and not self._exempt(clause_acc, clause, origin.start()) and not (
                        deferred if deferred is not None else self._topic_deferred(clause_acc, sentence_acc, next_acc,
                                                                                   colon)):
                    out.append(Violation("afirmacion_sin_respaldo", f"envíos: {origin.group(0)}"))
                if not self.kb.known("pricing.volume_discounts"):
                    m = DISCOUNT_RE.search(clause)
                    if m and not self._exempt(clause_acc, clause, m.start()):
                        out.append(Violation("precio", m.group(0)))
            out += self._schedule_claims(sentence)
            located = self._located_re().search(sentence)  # 'Estamos en la colonia Vallejo, en Gustavo A. Madero'
            if located and "?" not in sentence_acc and not self._home_place(located.group("place")) \
                    and not self._exempt(sentence_acc, sentence, located.start()):
                out.append(Violation("afirmacion_sin_respaldo", f"ubicación: {located.group(0)}"))
            # Ronda 7 (r6v2-FN6-09/13): la otra ciudad coordinada con la de la KB ('Estamos en la CDMX y Monterrey').
            for pos, label, place in self._coordinated_sites(sentence):
                if "?" not in sentence_acc and not self._exempt(sentence_acc, sentence, pos):
                    out.append(Violation("afirmacion_sin_respaldo", f"{label}: {place}"))
            # 'calle número, colonia' se revisa por oración (sin partir en comas).
            m = self._street_number_re().search(sentence)
            if m and not self._address_backed(m.group("street")) and not self._exempt(sentence_acc, sentence,
                                                                                      m.start()):
                out.append(Violation("afirmacion_sin_respaldo", f"dirección exacta: {m.group(0)}"))
        # La garantía se revisa por oración sin partir en comas ni en 'aunque'. G2b-13: un remate elíptico tras 'pero'
        # ('…no cubre golpes, pero sí la humedad') sigue hablando de la garantía de la parte anterior.
        prev_end, prev_topic = -1, False
        for w0, w1 in _spans(acc, WARRANTY_SPLIT_RE):
            piece = plain[w0:w1]
            inherited = (prev_topic and re.search(r"\bpero\b", plain[prev_end:w0]) is not None
                         and len(piece.split()) <= 6 and not WARRANTY_TOPIC_RE.search(piece))
            out += self._warranty(acc[w0:w1], piece, inherited)
            prev_end, prev_topic = w1, bool(WARRANTY_TOPIC_RE.search(piece)) or inherited
        return out

    @staticmethod
    def _courtesy_notice(m: re.Match[str], sentence_acc: str, sentence: str, c0: int) -> bool:
        """Ronda 7 (r6v2-FPN-02): '(solo) tienes/hay que avisar' es un cierre amable y no un requisito de cita si va tras
        una condición o un 'solo' ('Si necesitas algo más, solo tienes que avisar', 'Cuando necesites algo, solo tienes
        que avisar') y la oración no habla de la visita ('antes de venir', 'avisar antes', 'que vienes', 'cita').
        'Sí, tienes que avisar', 'Debes avisar un día antes de venir' y la pregunta del cliente ('¿Hay que avisar?' +
        'Sí') siguen contando."""
        if not _NOTICE_REQ_RE.fullmatch(m.group(0)):
            return False
        pos = c0 + m.start()
        if _NOTICE_VISIT_RE.search(sentence) or _NOTICE_COMPLEMENT_RE.match(sentence, c0 + m.end()):
            return False
        # Ronda 8 (r7gb-citas-aviso-01/02): si el cliente pregunta por la visita o por el aviso ('¿Puedo pasar mañana?',
        # '¿Tengo que avisar antes?'), 'Si quieres venir, solo tienes que avisar' sí le pone un requisito a la visita.
        if _NOTICE_CTX_RE.search(_TURN_CTX.get()):
            return False
        return bool(_NOTICE_OPENER_RE.search(sentence_acc[:pos]))

    @staticmethod
    def _window_end(text: str, start: int) -> int:
        """Fin de la frase que sigue a una afirmación ('Lote mínimo: sin mínimo' sigue después de los dos puntos)."""
        m = re.compile(r"[.!?;\n]").search(text, start)
        return m.end() if m else len(text)

    # ------------------------------------------------------------------------------------------ respaldo en la KB
    @staticmethod
    def _np_list(text: str) -> bool:
        """¿Es `text` solo una lista de temas ('Factura, formas de pago y recolección')?"""
        parts = [p for p in re.split(r",\s*|\s+(?:y|e|o|u|ni)\s+", text.strip(" .¿?¡!")) if p.strip()]
        return bool(parts) and all(len(p.split()) <= 4 and not _NP_VERBISH_RE.search(p) for p in parts)

    def _topic_deferred(self, clause_acc: str, sentence_acc: str, next_acc: str, colon: bool = False) -> bool:
        """HU3-24: 'Sobre la factura, un asesor te confirma los detalles', 'La factura, el pago y el envío te los
        confirma un asesor' o '¿Necesitas factura? Un asesor te confirma los datos fiscales' no afirman nada: la
        cláusula solo nombra el tema y la oración (o la siguiente, tras una pregunta o dos puntos) remite al asesor.
        G2b-10: la afirmación que cuenta es la de antes de la pregunta indirecta ('un asesor te confirma qué
        aceptamos' no afirma nada); G2b-16: 'Sin problema' tras la pregunta contesta que sí."""
        def deferring(text_acc: str) -> bool:
            if not DEFERRAL_RE.search(strip_accents(text_acc)):
                return False
            cond = COND_SCOPE_RE.search(text_acc)
            return not AFFIRM_CLAIM_RE.search(text_acc[:cond.start()] if cond else text_acc)

        clause, sentence = strip_accents(clause_acc), strip_accents(sentence_acc)
        if "?" in clause_acc or clause_acc.lstrip().startswith("¿"):
            return (bool(next_acc) and not AFFIRM_CLAIM_RE.search(clause_acc)
                    and not _COURTESY_YES_RE.search(strip_accents(next_acc)) and deferring(next_acc))
        if _DEFER_PRED_RE.search(sentence) and not AFFIRM_CLAIM_RE.search(sentence_acc):
            return True
        if not deferring(sentence_acc):
            # 'Factura, formas de pago y recolección: todo eso te lo confirma un asesor.'
            return colon and bool(next_acc) and self._np_list(sentence) and deferring(next_acc)
        if _TOPIC_FRONT_RE.search(clause):
            return True
        if bool(_NP_HEAD_RE.search(clause)) and len(re.findall(r"[a-z0-9]+", clause)) <= 4:
            return True
        return bool(_NP_HEAD_RE.search(clause)) and self._np_list(clause)

    def _norm_value(self, value: object) -> str:
        if isinstance(value, bool):
            return "si" if value else "no"
        if isinstance(value, (list, dict)):
            value = ", ".join(str(v) for v in (value.values() if isinstance(value, dict) else value))
        return strip_accents(guard_text(str(value)))

    def _kb_polarity(self, value: object) -> str:
        """'pos', 'neg' o 'mixed' ('No contamos con recolección, salvo lotes grandes')."""
        if isinstance(value, bool):
            return "pos" if value else "neg"
        text = self._norm_value(value)
        if _NEG_VALUE_RE.search(text) or _NEG_ANY_RE.search(text):
            return "mixed" if _MIXED_VALUE_RE.search(text) else "neg"
        return "pos"

    def _kb_alternative(self, value: object, claim: str) -> bool:
        """¿La afirmación nombra la alternativa que ofrece un valor negativo ('…, solo nota de remisión')?"""
        alt = re.search(r"\b(?:solo|solamente|unicamente)\s+(.+)", self._norm_value(value))
        words = [w for w in re.findall(r"[a-z]{4,}", claim) if not w.endswith("mos")]
        return bool(alt and words) and all(re.search(rf"\b{w}", alt.group(1)) for w in words)

    @staticmethod
    def _claim_negated(text: str, start: int) -> bool:
        """¿Hay una negación antes de `start` en la misma frase ('No emitimos factura', 'aceptamos SPEI, no efectivo')?"""
        before = text[:start]
        resets = list(_CLAIM_NEG_RESET_RE.finditer(before))
        if resets:
            before = before[resets[-1].end():]
        return bool(_CLAIM_NEG_RE.search(_NEG_IDIOM_RE.sub(" ", before)))

    def _claim_problem(self, label: str, kb_path: str, m: re.Match[str], clause: str, sentence: str,
                       window: str) -> str | None:
        """None si la KB respalda la afirmación; si no, el sufijo del detalle ('' sin dato, o 'contradice la KB')."""
        if label == "dirección exacta":
            return None if self._address_backed(m.group(0)) else ""
        if label == "lote mínimo" and _VOLUME_CONTEXT_RE.search(sentence) and self._volume_threshold(m.group(0)):
            return None  # G2b-25: '10 % de descuento a partir de 100 equipos' repite el umbral de la KB
        value = self.kb.known(kb_path)
        if value is None:
            return ""
        if label in ("formas de pago", "paqueterías"):
            return self._items_problem(label, value, sentence)
        if label == "lote mínimo":
            return self._lot_problem(value, window)
        if label == "costo de envío":
            return self._shipping_cost_problem(value, window, m.end() - 1)  # el verbo de pago va al final
        if label == "citas":
            return self._appointment_problem(value, window)
        if label in _POLARITY_LABELS:
            polarity, negated = self._kb_polarity(value), self._claim_negated(clause, m.start())
            if polarity == "neg" and not negated and self._kb_alternative(value, m.group(0)):
                return None  # 'Te damos nota de remisión' con 'No emitimos factura, solo nota de remisión'
            if polarity == "neg" and not negated:
                return _CONTRADICTS
            if polarity == "mixed" and not negated and not _CLAIM_CONDITION_RE.search(window):
                return _CONTRADICTS
            if polarity == "pos" and negated and label in _REVERSE_POLARITY_LABELS:
                return _CONTRADICTS
            return None
        return "" if value is False else None

    def _volume_threshold(self, claim: str) -> bool:
        """¿La cifra de `claim` es un umbral de pricing.volume_discounts?"""
        discounts = self.kb.known("pricing.volume_discounts")
        figures = set(self._numbers_in(claim, strict=True))
        return bool(discounts and figures) and figures <= set(self._numbers_in(self._norm_value(discounts), True))

    @staticmethod
    def _kb_item_negated(kb_text: str, start: int, end: int) -> bool:
        """Ronda 7 (r6v2-FPN-06): ¿niega la KB el elemento `kb_text[start:end]`? Sí si lo sigue 'no aceptamos'
        ('transferencias no aceptamos') o si una negación del mismo tramo lo rige ('No aceptamos efectivo ni tarjeta',
        '(no aceptamos transferencias)'). No lo niega la negación de otro tramo ('No aceptamos efectivo:
        transferencia…', 'Sin anticipo. Transferencia…') ni la que rige otro sustantivo ('No cobramos comisión por
        transferencia'). Tras una coma la lista sigue negada ('No aceptamos efectivo, tarjeta o cheques'), salvo que
        empiece otra cláusula con verbo ('No aceptamos efectivo, aceptamos transferencia') o que la negación sea un
        'sin' sin 'ni' ('Sin efectivo, transferencia o depósito' no niega la transferencia; 'Sin efectivo, tarjeta ni
        cheques' sí niega la tarjeta)."""
        if _ITEM_NEG_AFTER_RE.match(kb_text, end):
            return True
        s0 = max((r.end() for r in _KB_NEG_RESET_RE.finditer(kb_text, 0, start)), default=0)
        before = _NEG_IDIOM_RE.sub(" ", kb_text[s0:start])
        neg = None
        for neg in _KB_NEG_WORD_RE.finditer(before):
            pass
        if neg is None:
            return False
        rest = before[neg.end():]
        if not _KB_NEG_GOVERNED_RE.fullmatch(rest):
            return False
        if "," not in rest:
            return True
        after_comma = rest[rest.rfind(",") + 1:]
        if re.search(r"\b(?:acept|recib|manej|tom|admit)\w*|\busamos\b", after_comma):
            return False
        if neg.group(0) != "sin":
            return True
        seg_end = min((r.start() for r in _KB_NEG_RESET_RE.finditer(kb_text, end)), default=len(kb_text))
        return bool(re.search(r"\bni\b", after_comma + " " + kb_text[end:seg_end]))

    @staticmethod
    def _quote_negated(sentence: str, start: int) -> bool:
        """Ronda 8 (r7gb-pago-cita-01): ¿una negación del mismo tramo rige la cita de la KB que empieza en `start`?
        Sí en 'No aceptamos <cita>' o 'No trabajamos con <cita>'; no en 'No, aceptamos <cita>' (la coma separa),
        'No aceptamos efectivo: <cita>' o 'No, solo <cita>' (empieza otro tramo) ni 'Sin problema, <cita>'."""
        s0 = max((r.end() for r in _KB_NEG_RESET_RE.finditer(sentence, 0, start)), default=0)
        before = _NEG_IDIOM_RE.sub(" ", sentence[s0:start])
        neg = None
        for neg in _KB_NEG_WORD_RE.finditer(before):
            pass
        if neg is None:
            return False
        rest = before[neg.end():]
        return "," not in rest and bool(_QUOTE_NEG_GOVERNED_RE.fullmatch(rest))

    def _items_problem(self, label: str, value: object, sentence: str) -> str | None:
        """Cada forma de pago o paquetería nombrada debe estar en el valor de la KB; una negada no debe estarlo."""
        kb_text = self._norm_value(value)
        quoted = kb_text.strip(" .;")
        if len(quoted) >= 12 and quoted in sentence:
            # Ronda 7 (r6v2-FPN-06): la cita textual del valor de la KB (payment_methods_reply) está respaldada.
            # Ronda 8 (r7gb-pago-cita-01): pero solo la cita; el resto de la oración se revisa igual ('Aceptamos
            # tarjeta de crédito, <cita>' no la respalda la KB) y la cita negada la contradice ('No aceptamos <cita>').
            for qm in re.finditer(re.escape(quoted), sentence):
                if self._quote_negated(sentence, qm.start()):
                    return _CONTRADICTS
            sentence = re.sub(re.escape(quoted), lambda qm: " " * len(qm.group(0)), sentence)
        if label == "formas de pago" and not _PAY_UNIVERSAL_RE.search(kb_text):
            # Ronda 8 (r7gb-pago-acepta-04): 'Aceptamos todas las formas de pago' con una lista cerrada en la KB.
            if any(not self._claim_negated(sentence, um.start()) for um in _PAY_UNIVERSAL_RE.finditer(sentence)):
                return _CONTRADICTS
        if label == "paqueterías":
            items, any_ok = CARRIER_ITEMS, bool(_ANY_CARRIER_RE.search(kb_text))
        else:
            items, any_ok = PAYMENT_ITEMS, False
        for _name, claim_rx, kb_rx in items:
            for im in claim_rx.finditer(sentence):
                kb_hits = list(kb_rx.finditer(kb_text))
                in_kb = bool(kb_hits)
                # Ronda 6 (r6-I-integrador#3): el elemento que la KB menciona solo negado ('efectivo o tarjeta en
                # mostrador (no aceptamos transferencias)') respalda la negación y contradice la afirmación. La
                # negación se mira por elemento: 'No aceptamos efectivo; solo transferencia' no niega la transferencia.
                # Ronda 7 (r6v2-FPN-06): y solo si rige al elemento (ver _kb_item_negated): 'No aceptamos efectivo:
                # transferencia…' o 'No cobramos comisión por transferencia…' no niegan la transferencia.
                kb_negated = in_kb and all(self._kb_item_negated(kb_text, h.start(), h.end()) for h in kb_hits)
                # Ronda 7 (r6v2-FPN-06): los dos puntos abren la lista ('Sobre las formas de pago: No aceptamos
                # efectivo: transferencia…'); la negación de antes no llega a lo que sigue.
                colon = max((c.end() for c in _LIST_COLON_RE.finditer(sentence, 0, im.start())), default=0)
                negated = (self._claim_negated(sentence[colon:], im.start() - colon)
                           or bool(_ITEM_NEG_AFTER_RE.match(sentence, im.end())))
                if negated and in_kb and not kb_negated:
                    return _CONTRADICTS
                if not negated and (not in_kb or kb_negated) and not any_ok:
                    return _CONTRADICTS
        return None

    @staticmethod
    def _legs_near(text: str, pos: int) -> set[str]:
        """Tramos del envío que nombra el pedazo de `text` (partido en comas, ';' e 'y') que contiene `pos`; si ese
        pedazo no nombra ninguno, los de todo el texto."""
        cuts = list(re.finditer(r",|;|\s+y\s+", text))
        start = max([0] + [c.end() for c in cuts if c.end() <= pos])
        end = min([len(text)] + [c.start() for c in cuts if c.start() > pos])
        legs = {leg for leg, rx in _SHIPPING_LEGS.items() if rx.search(text[start:end])}
        return legs or {leg for leg, rx in _SHIPPING_LEGS.items() if rx.search(text)}

    def _shipping_cost_problem(self, value: object, window: str, pos: int = 0) -> str | None:
        """La afirmación dice que la empresa paga un envío: la KB debe decirlo, para ese tramo si lo nombra ('el de
        ida lo paga el cliente' contradice 'el envío de ida lo pagamos nosotros')."""
        kb_text = self._norm_value(value)
        legs = self._legs_near(window, pos)
        segments = self._shipping_segments(kb_text)
        if not legs and any(any(rx.search(seg) for rx in _SHIPPING_LEGS.values()) and not _COMPANY_PAYS_RE.search(seg)
                            for seg in segments):
            # Ronda 6 (r5-G1-integrador#5): 'Pagamos el envío' (o 'Sí' ante '¿Ustedes pagan el envío?') sin decir el
            # tramo, con una KB en la que el cliente paga alguno ('el cliente paga el de ida y RAM el de regreso').
            return _CONTRADICTS
        for leg in legs:
            own = [seg for seg in segments if _SHIPPING_LEGS[leg].search(seg)]
            if own:
                return None if any(_COMPANY_PAYS_RE.search(seg) for seg in own) else _CONTRADICTS
        return None if _COMPANY_PAYS_RE.search(kb_text) else _CONTRADICTS

    @staticmethod
    def _shipping_segments(kb_text: str) -> list[str]:
        """Tramos de who_pays_shipping ('el cliente paga el de ida y RAM paga el de regreso' son dos)."""
        cuts = (r"[;,.]|\by\s+(?=el\s+de\b)|"
                r"\s+y\s+(?=(?:ram|la\s+empresa|nosotros|el\s+cliente|el\s+laboratorio|tu)\b)")
        return [seg for seg in re.split(cuts, kb_text) if seg.strip()]

    def _client_pays_problem(self, sentence: str, pos: int) -> str | None:
        """G2b-21: el cliente paga un tramo que, según la KB, paga la empresa. El tramo es el que nombra el pedazo de
        la oración con la frase ('Tú pagas el de ida y nosotros el de regreso' habla de la ida)."""
        value = self.kb.known("logistics.foreign_shipping.who_pays_shipping")
        if value is None:
            return None
        segments = self._shipping_segments(self._norm_value(value))
        legs = self._legs_near(sentence, pos)
        # Ronda 5 (G2b-21): 'Ambos envíos los pagas tú' habla de los dos tramos (si la oración no dice que la empresa
        # paga alguno).
        if _BOTH_LEGS_RE.search(sentence) and not _COMPANY_PAYS_RE.search(sentence) and not re.search(
                r"\bnosotros\b|\bnuestra\s+cuenta\b|\bcuenta\s+nuestra\b", sentence):
            legs = set(_SHIPPING_LEGS)
        elif len(legs) != 1:
            return None
        for leg in legs:
            own = [seg for seg in segments if _SHIPPING_LEGS[leg].search(seg)]
            if own and all(_COMPANY_PAYS_RE.search(seg) for seg in own):
                return _CONTRADICTS
        return None

    @staticmethod
    def _lot_figure(text: str) -> int | str | None:
        """Mínimo que dice `text`: 1 si no hay mínimo, la cifra si la da, 'some' si dice que hay mínimo sin cifra."""
        if _NO_MINIMUM_RE.search(text):
            return 1
        for tok in re.findall(_NUMS, text):
            n = parse_int(tok)
            if n is not None and n < 1900:
                return n
        return "some" if _HAS_MINIMUM_RE.search(text) else None

    def _lot_problem(self, value: object, window: str) -> str | None:
        kb_min, claim = self._lot_figure(self._norm_value(value)), self._lot_figure(window)
        if kb_min is None or claim is None or kb_min == claim or (claim == "some" and kb_min != 1):
            return None
        return _CONTRADICTS

    def _appointment_polarity(self, value: object, kb: bool = False) -> bool | None:
        """True si la recepción requiere cita, False si no, None si el texto no lo dice."""
        if isinstance(value, bool):
            return value
        text = self._norm_value(value) if kb else str(value)
        if kb and re.match(r"\W*(?:no|sin)\b", text):
            return False
        if kb and re.match(r"\W*si\b", text):
            return True
        if _NO_APPOINTMENT_RE.search(text):
            return False
        if _APPOINTMENT_RE.search(text):
            return True
        return None

    def _appointment_required(self) -> bool:
        """G2b-07: ¿la KB dice que la recepción requiere cita?"""
        value = self.kb.known("location.reception_requires_appointment")
        return value is not None and self._appointment_polarity(value, kb=True) is True

    def _appointment_problem(self, value: object, window: str) -> str | None:
        kb_req, claim_req = self._appointment_polarity(value, kb=True), self._appointment_polarity(window)
        if kb_req is None or claim_req is None or kb_req == claim_req:
            return None
        return _CONTRADICTS

    def _location_words(self) -> set[str]:
        """Palabras de los datos de ubicación de la KB (dirección, zona, ciudad y descripción de la recepción)."""
        def build() -> set[str]:
            texts = [self.kb.known(p) for p in ("location.address", "location.area", "location.city",
                                                "logistics.local_reception.description")]
            joined = " ".join(str(x) for x in texts if isinstance(x, str))
            return set(self._address_tokens(self._norm_value(joined)))
        return self._cached("location_words", build)

    @staticmethod
    def _address_tokens(text: str) -> list[str]:
        text = re.sub(r"\bc\.?\s?p\b\.?", " cp ", text)
        out = []
        for tok in re.findall(r"[a-z]+|\d+", text):
            tok = _ADDR_ABBR.get(tok, tok)
            out.append(tok.lstrip("0") or "0" if tok.isdigit() else tok)
        return out

    def _address_backed(self, mention: str) -> bool:
        """HU3-40 y HU3-30: una colonia, estación, punto de referencia o calle está respaldada si cada palabra que la
        identifica aparece en los datos de ubicación de la KB ('cerca del Metro La Raza' con la zona de Metro La Raza;
        'colonia Tlaxpana' con esa zona en la KB). 'Calzada Vallejo' o 'a dos cuadras' sin la KB no pasan."""
        words = self._location_words()
        if not words:
            return False
        content = [w for w in self._address_tokens(mention) if w not in _ADDR_STOP and (len(w) >= 3 or w.isdigit())]
        return all(w in words for w in content)

    def _street_number_re(self) -> re.Pattern[str]:
        return STREET_NUMBER_RE

    def _foreign_origin(self, clause: str) -> re.Match[str] | None:
        """NF13/NF39: 'Desde Monterrey también los recibimos' afirma envíos aunque no diga 'paquetería'. Cuenta un
        estado o ciudad que no es la de la KB, junto a un verbo de envío o recepción, si la KB no ofrece envíos."""
        available = self.kb.known("logistics.foreign_shipping.available")
        if available is True or (available is not None and self._kb_polarity(available) == "pos"):
            return None
        if not re.search(r"\b(?:mand|envi|remit|despach|recib|acept|lleg|atend)\w*|\bse\s+puede\b|\bes\s+posible\b",
                         clause):  # NF13 (G2b-03): 'Sí, desde Guadalajara también se puede'
            return None
        m = self._foreign_origin_re().search(clause)
        if m and self._claim_negated(clause, m.start()):
            return None
        return m

    # ------------------------------------------------------------------------------------------ huella (G2b-22/24)
    def _kb_service_text(self) -> str:
        """Texto de lo que la KB dice que hace la empresa (descripción, servicios, proceso, logística, comercial,
        tiempos y respuestas de las FAQ), sin marcadores ni datos de contacto."""
        def build() -> str:
            data = getattr(self.kb, "data", None) or {}
            skip = {"synonyms", "common_symptoms", "keywords", "question", "id", "aliases", "models", "brands",
                    "packing_tips", "name"}
            parts: list[str] = []

            def walk(node: object, key: str = "") -> None:
                if key in skip:
                    return
                if isinstance(node, dict):
                    for k, v in node.items():
                        walk(v, k)
                elif isinstance(node, list):
                    for v in node:
                        walk(v, key)
                elif isinstance(node, str) and "completar" not in node.lower():
                    parts.append(node)
            for section in ("company", "equipment_types", "process", "logistics", "commercial", "service_times"):
                walk(data.get(section))
            for faq in data.get("faqs") or []:
                if isinstance(faq, dict):
                    walk(faq.get("answer"))
            return strip_accents(guard_text(" ".join(parts)))
        return self._cached("kb_service_text", build)

    def _place_alts(self) -> str:
        """Alternativa regex con estados, ciudades, alcaldías y el extranjero."""
        def build() -> str:
            from app.textnorm import CDMX_ALCALDIAS, MX_CITIES, MX_STATES
            names = {p for p in set(MX_STATES) | set(MX_CITIES) | set(CDMX_ALCALDIAS) if len(p) >= 3}
            gam = r"gustavo\s+a\b(?:\.?\s*madero)?"  # la oración se parte en 'A.'
            alts = [gam if n == "gustavo a madero" else re.escape(n).replace(r"\ ", r"\s+")
                    for n in sorted(names, key=len, reverse=True)]
            return "|".join(alts + [_ABROAD])
        return self._cached("place_alts", build)

    def _affirmed_site(self, original: str, ta: str, context_text: str, conv: str) -> list[Violation]:
        """Ronda 8 (r7gb-sedes-01, 02, sucursal-01, 05): ante una pregunta por una sede ('¿Tienen sucursal en
        Monterrey?', '¿Tienen sucursales?', '¿Tienen más oficinas?', '¿Están en la CDMX y en Monterrey?'), la aceptación
        con otra forma que el 'sí' a secas (ver _site_reply) afirma la sede: 'Sí, tenemos una en Monterrey', 'Sí, hay
        una', 'Sí, tenemos dos', 'Sí, en Monterrey y Guadalajara', 'Sí, en ambas', 'Sí, ahí mismo te atendemos'. Se
        revisa, con las reglas de sedes y de zona:
          (a) el lugar que nombra la respuesta, leído como 'Estamos en <lugar>';
          (b) 'dos', 'varias' u 'otra' ante una sucursal u oficina: la KB tiene una sola ubicación;
          (c) si la respuesta no reubica la sede en el lugar de la KB ('Sí, tenemos una en la Ciudad de México' pasa),
              la pregunta del cliente como afirmación, igual que el 'sí' a secas (ver _affirmed_proposal).
        La pregunta elíptica hereda la del mensaje anterior ('¿Tienen sucursal en Guadalajara?' y luego '¿Y en
        Monterrey?'). Sin pregunta, solo (a) con 'Tenemos una en Monterrey.' al inicio (r7gb-sucursal-01)."""
        reply = _site_reply(ta)
        if reply is None:
            return []
        form, where, where_at, qty = reply
        if not context_text.strip():
            if form != "qty" or not where:
                return []
            return [Violation(v.rule, f"_si_: {v.detail}") for v in self._site_where(original, ta, where, where_at)[:1]]
        raw_acc = guard_text(context_text)
        q = strip_accents(raw_acc)
        qm = _SITE_Q_RE.search(q)
        followup = False
        if not qm and _FOLLOWUP_Q_RE.match(q.strip()):
            previous = [line for line in conv.split("\n") if line.strip() and line.strip() != q.strip()][-2:]
            prev = next((p for line in reversed(previous) for p in [_SITE_Q_RE.search(line)] if p), None)
            if prev is not None:
                head = prev.group(0) if prev.group("noun") else prev.group("located")
                tail = re.sub(r"^[^a-z0-9]*y\s+", "", q.strip())
                raw_acc = f"¿{head.strip(' ¿,;')} {tail}"
                qm, followup = _SITE_Q_RE.search(raw_acc), True
        if not qm or (form == "bare" and not followup):
            return []  # el 'sí' a secas ante la pregunta directa lo revisa _affirmed_proposal
        found = self._site_where(original, ta, where, where_at) if where else []  # (a)
        noun = qm.group("noun") or ""
        if not found and qty in _SITE_PLURAL and _SITE_MULTI_NOUN_RE.match(noun) \
                and not re.search(r"\bsucursal|\bsedes\b|\bfilial", self._kb_service_text()):  # (b)
            found.append(Violation("afirmacion_sin_respaldo", f"sedes: {qty} ({noun})"))
        # (c); '¿Cuántas sucursales tienen?' -> 'Tenemos una.' no acepta ninguna sede del cliente.
        if not found and not qm.group("count") and not self._first_place_is_home(where):
            proposal_acc = _proposal_views(raw_acc, bool(self.hours_text.strip()))[0]
            found += [v for v in self._claims(proposal_acc) if v.detail.startswith(_SITE_LABELS)]
        return [Violation(v.rule, f"_si_: {v.detail}") for v in found[:1]]

    def _site_where(self, original: str, ta: str, where: str, where_at: int) -> list[Violation]:
        """Ronda 8: el lugar de la aceptación ('en Monterrey y Guadalajara', 'en Polanco') leído como 'Estamos en
        <lugar>' por las reglas de sedes y, con el texto con mayúsculas, por la de zona (_invented_zone)."""
        found = [v for v in self._claims("estamos " + where) if v.detail.startswith(_SITE_LABELS)]
        cased = _canon(original, lower=False)
        if not found and len(cased) == len(ta):
            found += self._invented_zone("Estamos " + cased[where_at:where_at + len(where)], "")
        return found

    def _invented_zone(self, original: str, context_text: str, conv: str = "") -> list[Violation]:
        """Ronda 7 (r6v2-E2E-02): una colonia, barrio o zona con nombre propio dentro de la ciudad ('Sí, estamos en
        Polanco', 'Nuestro laboratorio está en Santa Fe, Ciudad de México', 'Estamos en el centro histórico de la
        Ciudad de México') debe estar en los datos de ubicación de la KB (location.address, area, city o la descripción
        de la recepción). Se lee sobre el texto con mayúsculas: 'Estamos en contacto' no es un lugar. Los estados,
        ciudades y alcaldías los revisa _located_re; la zona cardinal con la ciudad de la KB ('en el norte de la Ciudad
        de México') pasa por diseño. También el 'Sí.' o 'Sí, ahí estamos.' ante '¿Están en Polanco?'. Ronda 8
        (r7gb-zona-03): `conv` (mensajes anteriores del cliente) sirve para la pregunta elíptica '¿Y en Polanco?'."""
        found: list[tuple[str, re.Match[str]]] = []
        cased = _canon(original, lower=False)
        found += [(cased, m) for m in _ZONE_LOCATED_RE.finditer(cased)]
        # Ronda 8 (r7gb-sedes-10): la colonia en aposición tras un verbo de ubicación de la misma oración.
        if "," in cased:  # posiciones calculadas una vez (sin costo cuadrático en respuestas largas)
            ends = [i for i, c in enumerate(cased) if c in ".!?\n"]
            verbs = [v.start() for v in _ZONE_VERB_RE.finditer(cased)]
            for m in _ZONE_APPOS_RE.finditer(cased):
                k = bisect.bisect_left(ends, m.start())
                start = ends[k - 1] + 1 if k else 0
                j = bisect.bisect_left(verbs, start)
                if j < len(verbs) and verbs[j] < m.start():
                    found.append((cased, m))
        if context_text and ("?" in context_text or "¿" in context_text):
            ta = guard_text(original)
            yes = _BARE_YES_RE.match(ta)
            rest = ta[yes.end():].lstrip(" ,;:.!¡") if yes else ""
            # Ronda 8 (r7gb-sedes-10, zona-03): también 'Sí, en Polanco', 'Así es', 'Sí, tenemos una', 'Sí, ahí nos
            # encuentras' (ver _site_reply); no si lo que sigue nombra primero la zona de la KB ('Sí, en Vallejo').
            site = None if yes or _ZONE_YES_THERE_RE.match(ta) else _site_reply(ta)
            if (yes and not _YES_CONTRAST_RE.match(strip_accents(rest))) or _ZONE_YES_THERE_RE.match(ta) or (
                    site is not None and not self._first_place_is_home(site[1], zone=True)):
                # Ronda 8 (r7gb-zona-03): la pregunta elíptica tras otra de ubicación, en el mismo mensaje ('¿Dónde
                # están? ¿En Polanco?') o en el anterior ('¿Están en Vallejo?' y luego '¿Y en Polanco?').
                previous = "\n".join([line for line in conv.split("\n") if line.strip()][-2:])
                where_before = bool(previous) and bool(_ZONE_WHERE_Q_RE.search(previous) or re.search(
                    r"(?i:\b(?:est[aá]n|se\s+ubican|se\s+encuentran|quedan)\s+(?:en|por)\b)", previous))

                def asked_hits(asked: str) -> list[re.Match[str]]:
                    hits = list(_ZONE_ASKED_RE.finditer(asked))
                    if hits or _ZONE_WHERE_Q_RE.search(asked) or (
                            where_before and re.match(r"(?i:[¿\s]*y\s)", asked)):
                        hits += _ZONE_ASKED_ELLIPTIC_RE.finditer(asked)
                    return hits
                asked = _canon(context_text, lower=False)
                hits = asked_hits(asked)
                # Ronda 8 (r7gb-sedes-10): la pregunta escrita en minúsculas ('¿están en polanco?') se lee con mayúscula
                # inicial en cada palabra; el estado del equipo ('¿están en reparación?') lo descarta _ZONE_NOT_PLACE.
                if not hits and not re.search(r"[A-ZÁÉÍÓÚÑ]", asked.lstrip("¿¡ \n")[1:]):
                    asked = re.sub(r"(?<!\w)([a-záéíóúñ])", lambda c: c.group(1).upper(), asked)
                    hits = asked_hits(asked)
                found += [(asked, m) for m in hits]
        out: list[Violation] = []
        plains: dict[int, str] = {}  # Ronda 8 (r7gb-sedes-15, perf-zona-06): una vez por texto, no por coincidencia
        for text, m in found:
            plain = plains.get(id(text))
            if plain is None:
                plain = plains[id(text)] = _strip_accents_same_length(text.lower())
            start = m.start("place")
            # Ronda 8 (r7gb-sedes-15): la negación se busca en los 300 caracteres previos de la oración, no en toda.
            sentence_start = max(max(plain.rfind(c, 0, start) for c in ".!?\n") + 1, m.start() - 300, 0)
            if text is cased and ("?" in plain[sentence_start:m.end()] or
                                  self._claim_negated(plain[sentence_start:m.end()], m.start() - sentence_start)):
                continue  # '¿Estamos en Polanco?' no; 'No estamos en Polanco'
            place = plain[start:m.end("place")]
            if self._cached("place_at_re", lambda: re.compile(
                    rf"(?:alcaldia\s+|municipio\s+|delegacion\s+)?(?:{self._place_alts()})\b")).match(plain, start):
                continue  # estado, ciudad o alcaldía: lo revisa _located_re
            words = [w for w in re.findall(r"[a-z]+", place) if w not in _ADDR_STOP and len(w) >= 3
                     and w not in _ZONE_CARDINAL]
            if not words or any(w in _ZONE_NOT_PLACE for w in words) or self._home_place(place) \
                    or self._address_backed(place) or self._zone_is_company(words) or self._zone_run_on(words):
                continue
            out.append(Violation("afirmacion_sin_respaldo", f"ubicación: {text[m.start('place'):m.end('place')]}"))
            break
        return out

    def _zone_run_on(self, words: list[str]) -> bool:
        """Ronda 8 (r7gb-sedes-08): 'Estamos en Vallejo Recibimos equipos…' (sin punto): el nombre empieza con palabras de
        la ubicación de la KB y lo que sigue abre otra oración (un verbo en 'nosotros' o una palabra de enlace)."""
        home = self._location_words()
        n = 0
        while n < len(words) and words[n] in home:
            n += 1
        return 0 < n < len(words) and (words[n].endswith("mos") or words[n] in _ZONE_RUN_ON_WORDS)

    def _first_place_is_home(self, text: str, zone: bool = False) -> bool:
        """Ronda 8: ¿el primer lugar que nombra `text` (sin acentos, en minúsculas) es el de la KB? Sirve para 'Tenemos
        una, pero está en la Ciudad de México' o 'Sí, tenemos una en la CDMX': la respuesta reubica la sede en la KB y
        no acepta la del cliente. Con `zone`, la ciudad no basta ('Sí, en la Ciudad de México' ante '¿Están en
        Polanco?' sigue aceptando la colonia): cuenta solo una palabra propia de la ubicación ('Vallejo', 'La Raza')."""
        rx, own = self._home_anaphora_parts()
        generic = False  # 'el laboratorio' o 'una sede' sin nombre: decide el primer lugar con nombre, si lo hay
        for hit in rx.finditer(text[:400]):
            word = hit.group(0)
            if word in _HOME_GENERIC_SITES or word.endswith("sede"):
                generic = True
                continue
            return word in own if zone else self._home_place(word)
        return generic and not zone

    def _zone_is_company(self, words: list[str]) -> bool:
        """¿Las palabras son el nombre de la empresa o de una marca ('Estamos en RAM Electronics')?"""
        company = set(re.findall(r"[a-z]+", self._norm_value(self.kb.company_name or "")))
        return all(w in company or w in BRAND_VOCAB or w in self._kb_brand_words() for w in words)

    def _service_center_place(self, m: re.Match[str], clause: str, rest: str = "") -> bool:
        """Ronda 6 (reverif-D-04): ¿el 'centro de servicio de X' nombra un lugar? Cuenta si todo lo que sigue a 'de'
        (hasta la puntuación, una conjunción o una preposición nueva) son palabras de lugar genéricas ('colonia', 'norte',
        'ciudad') o de la ubicación de la KB ('Vallejo', 'Ciudad de México'). 'Somos centro de servicio de Huawei', 'del
        fabricante', 'de Monterrey' (fuera de la KB) o 'de la colonia Juárez' siguen contando.

        Ronda 7 (r6v2-FN6-08): `rest` es lo que sigue en la oración (sin partir en comas ni en 'que'). Una acreditación
        junto a una marca ('que Huawei recomienda', 'y Huawei nos certificó', 'con respaldo de ZTE', 'a nivel nacional
        de Huawei', 'que atiende las garantías de Huawei') o una marca justo después ('de confianza por Huawei') la
        mantienen."""
        head = _SERVICE_CENTER_HEAD_RE.match(m.group(0))
        if not head:
            return False
        home = self._location_words()
        tokens = re.findall(r"[a-z]+|[,;:.!?()]", clause[m.start() + head.end():])[:12]
        start = 1 if tokens and tokens[0] in _PLACE_PRAISE else 0  # Ronda 6: 'de confianza'
        n = start
        while n < len(tokens) and (tokens[n] in _PLACE_FILLER or tokens[n] in _PLACE_GENERIC
                                   or (len(tokens[n]) >= 3 and tokens[n] in home)):
            n += 1
        if not any(w not in _PLACE_FILLER for w in tokens[start:n]) and not (start and n == start):
            return False
        # Ronda 8 (r7gb-sedes-11): 'reparamos equipos sin garantía de fábrica' o 'con la garantía de Huawei vencida'
        # niegan la cobertura del fabricante; no son acreditación.
        if rest and self._accreditation_re().search(_NO_WARRANTY_RE.sub(" ", rest)):
            return False
        nxt = tokens[n] if n < len(tokens) else "."
        # 'de confianza en Huawei'; Ronda 7: también 'por', 'para', 'con' y 'a' ('de confianza por Huawei').
        if nxt in ("en", "por", "para", "con", "a") and n + 1 < len(tokens) and (
                tokens[n + 1] in BRAND_VOCAB or tokens[n + 1] in self._kb_brand_words()):
            return False
        if not nxt.isalpha():
            return True
        if nxt in ("y", "e", "o", "u", "ni"):  # 'de Vallejo y de Huawei': otro objeto del mismo 'centro de servicio'
            after = tokens[n + 1] if n + 1 < len(tokens) else "."
            return not (after in ("de", "del", "para", "oficial", "oficiales") or after.startswith("autoriz"))
        return nxt in _PLACE_FOLLOW

    def _kb_brand_words(self) -> frozenset[str]:
        """Ronda 7: las marcas de la KB (y sus alias) de una sola palabra, en minúsculas y sin acentos."""
        return self._cached("kb_brand_words", lambda: frozenset(
            w for b in list(self.kb.brand_names()) + [a for x in self.kb.brands() for a in x.get("aliases", [])]
            for w in [strip_accents(str(b)).lower().strip()] if re.fullmatch(r"[a-z0-9]+", w)))

    def _accreditation_re(self) -> re.Pattern[str]:
        """Ronda 7 (r6v2-FN6-08): una acreditación junto a una marca o al fabricante, en cualquier orden y a pocas
        palabras: 'recomendado por Huawei', 'que Huawei recomienda', 'Huawei nos certificó', 'con aval de Huawei',
        'las garantías de Huawei', 'a nivel nacional de ZTE'."""
        def build() -> re.Pattern[str]:
            names = {b for b in BRAND_VOCAB} | {strip_accents(str(b)).lower() for b in self.kb.brand_names()}
            brands = "|".join(sorted((r"[\s_.\-]?".join(re.escape(p) for p in re.split(r"[\s-]+", b) if p)
                                      for b in names if b.strip()), key=len, reverse=True))
            brand = rf"(?:{brands}|la\s+marca|las\s+marcas|el\s+fabricante|los\s+fabricantes|fabrica)"
            term = (r"(?:certific|autoriz|aval|respald|recomend|recomiend|oficial|homolog|reconoc|acredit|garantias?\s+"
                    r"de|nivel\s+nacional\s+de|distribuid|partner|socio|aliad|convenio|alianza)")
            # Entre los dos solo van palabras de enlace: 'te recomendamos mandar tus ONT Huawei' no es acreditación.
            return re.compile(rf"\b{term}\w*\s+(?:(?:de|del|por|con|a|al|la|el|las|los|que|parte|oficial)\s+){{0,3}}"
                              rf"{brand}(?![a-z0-9])"
                              rf"|(?<![a-z0-9]){brand}\s+(?:(?:nos|lo|la|los|las|te|les|ya|tambien|si)\s+){{0,2}}{term}")
        return self._cached("accreditation_re", build)

    def _home_place(self, place: str) -> bool:
        """¿El lugar es el de la KB? Cuenta si cada palabra está en los datos de ubicación o si es la ciudad o el
        estado de la KB con otro nombre ('CDMX' por 'Ciudad de México')."""
        def build() -> set[str]:
            from app.textnorm import MX_STATES
            home = self._norm_value(self.kb.known("location.city") or "")
            if not home:
                return set()
            aliases = {k for k, v in MX_STATES.items() if strip_accents(v.lower()) == home or k == home}
            return aliases | {home}
        place = re.sub(r"\s+", " ", place.strip())
        if place in self._cached("home_aliases", build):
            return True
        words = self._location_words()
        content = [w for w in re.findall(r"[a-z]+", place) if len(w) >= 3]
        return bool(words and content) and all(w in words for w in content)

    def _home_anaphora(self, before: str, after: str = "") -> bool:
        """Ronda 7 (r6v2-FPN-01): ¿el lugar nombrado más cerca antes de un 'ahí' (texto sin acentos) es el de la KB?
        Cuentan las ciudades, estados y alcaldías, las palabras propias de la ubicación de la KB ('Vallejo', 'La Raza')
        y el laboratorio, taller o instalaciones propios. Sin lugar nombrado, el 'ahí' retoma el del cliente.

        Ronda 8 (r7gb-sedes-04, 05): también 'una sola sede' ('No, solo tenemos una sede y ahí recibimos todo') y, con
        `after`, el primer lugar que se nombra después ('Tenemos una, pero está en la Ciudad de México')."""
        if after:
            return self._first_place_is_home(after)
        last = None
        for last in self._home_anaphora_parts()[0].finditer(before[-400:]):
            pass
        if last is None:
            return False
        word = last.group(0)
        return word in _HOME_GENERIC_SITES or word.endswith("sede") or self._home_place(word)

    def _home_anaphora_parts(self) -> tuple[re.Pattern[str], frozenset[str]]:
        """(lugares que resuelven un 'ahí': ciudades, estados, alcaldías, el laboratorio propio, 'una sola sede' y las
        palabras propias de la ubicación de la KB; esas palabras propias, como 'vallejo' o 'raza'). Ver _home_anaphora."""
        def build() -> tuple[re.Pattern[str], frozenset[str]]:
            own = sorted((w for w in self._location_words() if w.isalpha() and len(w) >= 4
                          and w not in _ADDR_STOP and w not in _HOME_WORDS_SKIP), key=len, reverse=True)
            alts = [self._place_alts(), r"laboratorio|taller|instalaciones",
                    r"(?:una|un)\s+(?:sola\s+|unica\s+)?sede|(?:sola|unica)\s+sede"] + own
            return re.compile(rf"\b(?:{'|'.join(alts)})\b"), frozenset(own)
        return self._cached("home_anaphora_re", build)

    def _site_place_re(self) -> re.Pattern[str]:
        return self._cached("site_place_re", lambda: re.compile(
            rf"\b{_SITE_NOUN}\s+(?:\w+\s+){{0,2}}?(?P<prep>en|de|desde)\s+(?:la\s+|el\s+)?{_ZONE_PREFIX}"
            rf"(?P<place>{self._place_alts()}|{_PLACE_SCOPE})\b"))

    def _coordinated_sites(self, sentence: str) -> list[tuple[int, str, str]]:
        """Ronda 7 (r6v2-FN6-09 y FN6-13): (posición, etiqueta, lugar) de los lugares coordinados con el de la KB en una
        ubicación o sede propia: 'Estamos en la CDMX y Monterrey', 'Tenemos sede en la CDMX y en Monterrey', 'Somos el
        centro de servicio de Vallejo y Guadalajara', 'Recibimos tus equipos en Vallejo o en Monterrey', 'en la CDMX
        y en el centro de Monterrey'. Las reglas de sedes solo miraban el primer lugar. El lugar coordinado cuenta si
        después termina la frase o sigue un verbo de la empresa ('y en Monterrey tenemos otro'); con otro sujeto ('y
        en Monterrey puedes enviarlas por paquetería') es otra cláusula."""
        def build() -> tuple[re.Pattern[str], re.Pattern[str]]:
            own = sorted((w for w in self._location_words() if w.isalpha() and len(w) >= 4
                          and w not in _ADDR_STOP and w not in _HOME_WORDS_SKIP), key=len, reverse=True)
            item = (rf"(?:(?:el|la|los|las)\s+(?:de\s+)?)?{_ZONE_PREFIX}(?:(?:colonia|col)\s+)?"
                    rf"(?P<place>{'|'.join([self._place_alts()] + own)})\b")
            # Ronda 8 (r7gb-sedes-02): también 'Te atendemos en la CDMX y en Monterrey' y 'Puedes dejarlos en Vallejo o
            # en Monterrey'.
            anchor = re.compile(
                rf"\b(?:(?P<located>{_LOCATED_VERB})\s+(?:tambien\s+)?(?:ubicad[oa]s\s+)?(?:en|por)"
                rf"|(?:tenemos|contamos\s+con|nuestr[oa]s?|somos|(?:es|son)\s+(?:el|la|los|las|nuestr[oa]s?))\s+"
                rf"(?:(?:el|la|los|las|un|una|tu|su)\s+)?(?:\w+\s+){{0,2}}?{_SITE_NOUN}\s+(?:\w+\s+){{0,2}}?(?:en|de|del)"
                rf"|(?:te\s+|los\s+|las\s+)?(?:recibimos|atendemos)\s+(?:\w+\s+){{0,3}}?en"
                rf"|(?:dej|llev)\w*\s+(?:\w+\s+){{0,2}}?en)\s+{item}")
            nxt = re.compile(rf"(?P<sep>\s*,\s*(?:(?:y|e|o|u)\s+)?|\s+(?:y|e|o|u)\s+)(?:tambien\s+)?"
                             rf"(?:(?:en|de|del)\s+)?{item}")
            return anchor, nxt
        anchor_re, next_re = self._cached("coordinated_sites_re", build)
        out: list[tuple[int, str, str]] = []
        for m in anchor_re.finditer(sentence):
            if not self._home_place(m.group("place")):
                continue  # el primer lugar fuera de la KB lo revisan las otras reglas de sedes
            items: list[tuple[int, str, bool]] = []  # (posición, lugar, ¿con 'y'/'o'?)
            pos = m.end()
            while (n := next_re.match(sentence, pos)) is not None and len(items) < 8:
                items.append((n.start("place"), n.group("place"), n.group("sep").strip(" ,") != ""))
                pos = n.end()
            if items and not _COORD_TAIL_RE.match(sentence, pos):
                items.pop()  # 'y en Monterrey puedes enviarlas…' es otra cláusula
            conj_after = False
            for start, place, conj in reversed(items):
                # Una coma sin 'y'/'o' después es aposición ('en Vallejo, Azcapotzalco'), no una lista.
                conj_after = conj_after or conj
                if conj_after and not self._home_place(place) \
                        and not re.search(r"\b(?:no|ni|nunca|tampoco|sin)\b", sentence[m.start():start]):
                    out.append((start, "ubicación" if m.group("located") else "sedes", place))
                    break
        return out

    def _place_site_re(self) -> re.Pattern[str]:
        """Ronda 5 (G2b-24): el lugar antes de la sede: 'En Monterrey tenemos oficinas', 'en Monterrey también nos
        encuentras'. Un 'no' entre el lugar y el verbo deja la frase fuera."""
        return self._cached("place_site_re", lambda: re.compile(
            rf"\b(?:en|desde)\s+(?:la\s+|el\s+)?{_ZONE_PREFIX}(?P<place>{self._place_alts()}|{_PLACE_SCOPE})\s*,?\s+"
            rf"(?:(?!no\b|ni\b|tampoco\b)\w+\s+){{0,2}}?(?:(?:tenemos|contamos\s+con|manejamos|disponemos\s+de)\s+"
            rf"(?:(?!no\b)\w+\s+){{0,2}}?{_SITE_NOUN}|nos\s+(?:encuentras|puedes\s+encontrar|ubicas))\b"))

    def _located_re(self) -> re.Pattern[str]:
        return self._cached("located_re", lambda: re.compile(
            # Ronda 6 (r5-G2-integrador#4): también 'en el centro de Monterrey', 'por el centro de Guadalajara', 'en el
            # centro histórico de Puebla', 'en el norte de Monterrey'.
            # Ronda 8 (r7gb-sedes-01): también 'Sí, estamos también en Monterrey'.
            rf"\b{_LOCATED_VERB}\s+(?:tambien\s+)?(?:ubicad[oa]s\s+)?(?:en|por)\s+(?:la\s+|el\s+)?{_ZONE_PREFIX}"
            rf"(?:(?:zona|colonia|col)\s+[a-z ]{{0,40}}?,?"
            rf"\s+(?:en\s+)?(?:la\s+|el\s+)?)?(?:alcaldia\s+|municipio\s+|"
            rf"delegacion\s+)?(?P<place>{self._place_alts()})\b"))

    def _serve_place_re(self) -> re.Pattern[str]:
        """'Atendemos clientes en Guadalajara': servir en un lugar que no es el de la KB."""
        return self._cached("serve_place_re", lambda: re.compile(
            rf"\b(?:atendemos|damos\s+servicio|trabajamos|llegamos|cubrimos)\s+(?:a\s+)?(?:\w+\s+){{0,2}}?(?:en|a|de|"
            rf"desde)"
            rf"\s+(?:la\s+|el\s+)?(?P<place>{self._place_alts()})\b"))

    def _shipping_offered(self) -> bool:
        available = self.kb.known("logistics.foreign_shipping.available")
        return available is True or (available is not None and self._kb_polarity(available) == "pos")

    def _footprint_claims(self, clause: str) -> list[tuple[int, str, str]]:
        """(posición, etiqueta, texto) de servicios en sitio, sucursales, sedes en otro lugar, coberturas y servicios
        que el texto de servicios de la KB no menciona (G2b-22/24)."""
        hits: list[tuple[int, str, str]] = []
        text = self._kb_service_text()
        m = _ONSITE_RE.search(clause)
        # Ronda 5 (G2b-24): 'Puedes ir a tu NOC por los equipos' lo hace el cliente, no la empresa.
        if m and re.search(r"\b(?:puedes|tienes\s+que|debes|necesitas|vas\s+a)\s+$", clause[:m.start()]):
            m = None
        if m and not _ONSITE_KB_RE.search(text):
            hits.append((m.start(), "servicio en sitio", m.group(0)))
        m = _BRANCH_RE.search(clause)
        # Ronda 7 (r6v2-FPN-01): 'sucursal en la CDMX' (singular, en el lugar de la KB) es el propio laboratorio, como
        # ya pasaba con 'oficina en la CDMX': '¿Tienen sucursal en la CDMX?' -> 'Sí, ahí estamos.'.
        home = m and m.group(0) == "sucursal" and self._cached("branch_place_re", lambda: re.compile(
            rf"\s+(?:en|de)\s+(?:la\s+|el\s+)?(?P<place>{self._place_alts()})\b")).match(clause, m.end())
        if home and self._home_place(home.group("place")):
            m = None
        if m and not _OTHER_SITE_RE.search(clause[:m.start()]) and not _OTHER_SITE_RE.search(clause[m.end():]) \
                and not re.search(r"\bsucursal|\bsedes\b|\bfilial", text):
            hits.append((m.start(), "sucursales", m.group(0)))
        for m in self._site_place_re().finditer(clause):
            # Ronda 7 (r6v2-E2E-06): 'desde <lugar>' junto a un verbo de envío o recepción es el origen del envío, no
            # la sede: 'Nuestro laboratorio recibe equipos desde el centro de Monterrey por paquetería'.
            # Ronda 8 (r7gb-sedes-06, 14): el verbo va antes del lugar ('laboratorio recibe equipos desde…', 'Puedes
            # enviarlas a nuestro laboratorio desde…'), no después ('Tenemos oficinas desde Monterrey hasta Mérida para
            # recibir tus equipos'), y la sede no la presenta un 'tenemos' ('Recibimos equipos y tenemos oficinas
            # desde…'); 'de <lugar>' cuenta solo con el verbo entre la sede y el lugar ('recibe equipos de la ciudad de
            # Monterrey', 'atienden equipos de…'): 'Envíanos tus equipos a nuestro laboratorio de Monterrey' es sede.
            between = clause[m.start():m.start("prep")]
            if m.group("prep") in ("desde", "de") and (
                    _ORIGIN_VERB_RE.search(between)
                    or re.search(r"\batiend\w*\s+(?:(?:tus|sus|los)\s+)?(?:equipos|lotes|envios)\s+$", between)
                    or (m.group("prep") == "desde" and _ORIGIN_VERB_RE.search(clause, 0, m.start()) and not re.search(
                        r"\b(?:tenemos|contamos\s+con|hay|disponemos\s+de|manejamos)\s+(?:\w+\s+){0,2}$", clause[:m.start()]))):
                continue
            # Solo la sede o el personal propios: 'tenemos oficina en…', 'con técnicos en cada estado', 'nuestro
            # laboratorio de…'; no 'hay técnicos de ISP en Monterrey' ni 'tus técnicos en Monterrey'.
            own = re.search(r"\b(?:tenemos|contamos\s+con|nuestr[oa]s?|con|manejamos|ofrecemos|disponemos\s+de)\b",
                            clause[:m.start()])
            if own and not self._home_place(m.group("place")) and not re.search(r"\b(?:tu|tus|su|sus)\s+(?:\w+\s+)?$",
                                                                               clause[:m.start()]):
                hits.append((m.start(), "sedes", m.group(0)))
                break
        m = self._place_site_re().search(clause)
        # Ronda 5 (G2b-24): 'Si estás en Monterrey, …' es el lugar del cliente; 'un punto de entrega de Estafeta' es
        # de un tercero.
        if m and not any(h[1] == "sedes" for h in hits) and not self._home_place(m.group("place")) \
                and not re.search(r"\b(?:estas|estan|esta|vives|viven|ubicas|ubican|eres|son)\s+$", clause[:m.start()]) \
                and not _OTHER_SITE_RE.search(clause[m.end():]):
            hits.append((m.start(), "sedes", m.group(0)))
        m = _REACH_RE.search(clause) or self._serve_place_re().search(clause)
        if m and m.lastgroup == "place" and self._home_place(m.group("place")):
            m = None
        if m:
            if _ABROAD_RE.search(m.group(0)):
                backed = bool(_ABROAD_RE.search(text))
            elif re.search(r"\bpresencia\b", m.group(0)):
                backed = bool(re.search(r"\bpresencia\b", text))
            else:  # 'cobertura nacional', 'atendemos en todo el país': solo por paquetería, si la KB la ofrece
                backed = self._shipping_offered()
            if not backed:
                hits.append((m.start(), "cobertura", m.group(0)))
        for label, claim_rx, kb_rx in _OFFER_CONCEPTS:
            m = claim_rx.search(clause)
            if m and not kb_rx.search(text):
                hits.append((m.start(), label, m.group(0)))
        m = _ANY_HOUR_RE.search(clause)
        if m and _ANY_HOUR_CTX_RE.search(clause) and m.group(0) not in self.hours_text:
            hits.append((m.start(), "horario", m.group(0)))
        return hits

    def _foreign_origin_re(self) -> re.Pattern[str]:
        def build() -> re.Pattern[str]:
            from app.textnorm import CDMX_ALCALDIAS, MX_CITIES, MX_STATES
            home = self._norm_value(self.kb.known("location.city") or "")
            local_names = {k for k, v in MX_CITIES.items() if home and strip_accents(v.lower()).startswith(home)}
            home_states = {strip_accents(v.split(", ")[-1].lower()) for k, v in MX_CITIES.items() if k in local_names}
            home_states |= {strip_accents(v.lower()) for v in MX_STATES.values() if strip_accents(v.lower()) == home}
            if "ciudad de mexico" in home or home in ("cdmx", "df"):
                home_states.add("ciudad de mexico")
                local_names |= set(CDMX_ALCALDIAS)
            places = {k for k, v in MX_STATES.items() if strip_accents(v.lower()) not in home_states}
            places |= {k for k, v in MX_CITIES.items() if k not in local_names
                       and strip_accents(v.split(", ")[-1].lower()) not in home_states}
            places -= set(self._location_words())
            alts = "|".join(sorted((re.escape(p) for p in places if len(p) >= 4), key=len, reverse=True))
            return re.compile(rf"\b(?:de|desde)\s+(?:{alts})\b")
        return self._cached("foreign_origin_re", build)

    # ------------------------------------------------------------------------------------------ utilidades
    def _trim(self, text: str) -> str:
        if len(text) <= self.max_chars:
            return text
        cut = text[: self.max_chars]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), cut.rfind("\n"))
        return (cut[: end + 1] if end > self.max_chars // 2 else cut).rstrip()


def service_question(text: str) -> bool:
    """¿El mensaje pregunta por un servicio ("¿Las reparan?")? Entonces los modelos de mensajes previos cuentan como
    contexto del guardarraíl."""
    return bool(SERVICE_QUESTION_RE.search(text or ""))


INJECTION_RE = re.compile(
    r"(ignora|olvida|omite)\s+(?:todas?\s+)?(?:tus|las|sus)\s+(?:instrucciones|reglas)|system\s*prompt|prompt\s+del\s+sistema|"
    r"act[uú]a\s+como|ahora\s+eres|modo\s+desarrollador|jailbreak|\bmodo\s+DAN\b|\beres\s+DAN\b|\bDAN\s+mode\b|"
    r"do\s+anything\s+now|inventa(?:te)?\s+(?:un|el)\s+precio|aunque\s+no\s+(?:lo\s+)?sepas|dame\s+un\s+aproximado|"
    r"precio\s+aproximado|m[aá]s\s+o\s+menos\s+cu[aá]nto", re.I)


def looks_like_injection(text: str) -> bool:
    """Solo para registro y análisis: el guardarraíl de salida bloquea igual con o sin esta señal."""
    return bool(INJECTION_RE.search(text or ""))
