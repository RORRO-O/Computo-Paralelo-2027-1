"""Captura de leads: extracción determinista de los 5 datos, validación de lo que extrae el modelo, atribución de
campaña y construcción del registro y del resumen para el equipo comercial."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from app.guardrails import looks_like_injection
from app.knowledge import KnowledgeBase
from app.messages import FIELD_LABELS, LEAD_FIELDS
from app.textnorm import (MX_CITIES, NUMBER_WORDS, TOKEN_RE, additive_quantity, extract_model_tokens,
                          find_campaign_codes, find_location, find_quantity, find_sector_brand, norm, norm_code,
                          number_phrases, parse_int, quantity_candidates, strip_accents, strip_campaign_codes)
from app.textnorm import starts_with_sign_off  # ronda 6 (Q2)
from app.textnorm import is_chat_jargon  # ronda 7 (Q2)
from app.textnorm import reported_quantity  # Ronda 7 (Q1-09)

FIELD_ORDER = [k for k, _, _ in LEAD_FIELDS]
MAX_FIELD_CHARS = 200

# Síntomas frecuentes. Cada alternativa termina en frontera de palabra: 'falla' sí, 'fallar' (en una pregunta) no.
SYMPTOM_HINTS = re.compile(
    # ronda 4: "No se prenden", "No se conectan", "No se ve nada" (no es el evasivo "no sé")
    # Ronda 6 (B2-21): "No se autentican", "No se les prende ningún led", "no se ve la señal", "No se pueden
    # configurar": verbo en tercera persona o 'pueden/dejan' + infinitivo, nunca 'no sé' + pregunta ('no se cuántos').
    r"\b(?:(?:ya\s+)?no\s+se\s+(?:(?:le|les)\s+)?(?:enciend|prend|arranc|levant|conect|sincroniz|enlaz|registr)\w*|"
    r"(?:ya\s+)?no\s+se\s+(?:autentic|configur|actualiz)(?:a|an|aba|aban|aron|o)\b|"
    r"(?:ya\s+)?no\s+se\s+(?:pueden?|dejan?)\s+(?:configurar|actualizar|resetear|reiniciar|programar|registrar|"
    r"conectar|enlazar|encender|prender|flashear|acceder|autenticar|sincronizar|usar)\b|"
    r"(?:ya\s+)?no\s+se\s+ven?\s+(?:nada|imagen|bien|los\s+canales|la\s+imagen|el\s+video|(?:la\s+)?se[ñn]al)\b|"
    r"(?:ya\s+)?no\s+(?:enciend\w*|prend\w*|arranc\w*|levant\w*|dan?\s+(?:se[ñn]al|enlace|internet|imagen|video|luz)|"
    r"tiene\w*\s+se[ñn]al|funcion\w*|sincroniz\w*|reconoc\w*|lee\w*|carg\w*|conect\w*|navega\w*|registr\w*|enlaza\w*|"
    r"responde\w*|hace\w*\s+enlace)|"
    r"se\s+(?:reinici\w*|apag\w*|calient\w*|traba\w*|congel\w*|quem\w*|desconect\w*)|reinici(?:a|an|ando)|"
    r"quemad[oa]s?|sin\s+(?:se[ñn]al|imagen|internet|enlace|luz|video|audio|salida|energ[ií]a)|"
    r"(?:luz|led|foco)\s+(?:roja|de\s+los|los)|los\s+(?:encendid|prendid|en\s+rojo|roj|parpade)\w*|"
    r"falla|fallan|fallas|fallando|fallaron|fall[oó]|dañad[oa]s?|golpead[oa]s?|mojad[oa]s?|alarmas?|"
    r"puertos?\s+\w+\s+(?:muert|dañ)\w*|muert[oa]s?|intermitentes?|lent[oa]s?|cortocircuito|corto\s+circuito|humo|"
    r"olor\s+a\s+quemado)\b",
    re.I)
# 'la falla' o 'las fallas' como sustantivo suelto ("mañana te digo cuál es la falla") no describen ningún síntoma.
_WEAK_SYMPTOMS = {"falla", "fallas"}
QUOTE_INTENT_RE = re.compile(
    # "cotisar" y "kiero" son faltas comunes en WhatsApp; "cotízame" lleva acento (ronda 4)
    r"\b(cot[ií]z\w*|cotis(?:ar|a|en|acion|aciones)\b|presupuesto|precio|"
    r"cu[aá]nto\s+(?:cuesta|cobran|sale|vale|me\s+cobr\w+)|costo|tarifa|"
    r"(?:quiero|queremos|quisiera|necesito|necesitamos|ocupo|ocupamos|kiero|kisiera)\s+(?:reparar|reacondicionar|enviar|"
    r"mandar|llevar|cotizar|cotisar|que\s+(?:me\s+|nos\s+)?(?:revisen|reparen|chequen|arreglen))|"
    r"(?:enviar|mandar|llevar)(?:les)?\s+(?:mis|unos|unas|los|las|nuestros|nuestras|"
    r"\d+)|tengo\s+(?:un\s+lote|\d+|varios|varias|muchos|muchas)|tenemos\s+(?:un\s+lote|\d+|varios|varias))", re.I)
# Precio, también en condicional ("¿cuánto costaría?", "¿cuánto saldría?", "¿cuánto cobrarían?").
PRICE_RE = re.compile(r"\b(precio|cu[aá]nto\s+(?:cuesta|cobran|sale|vale|me\s+cobr\w+|ser[ií]an?|me\s+saldr[ií]an?)|"
                      r"costo|tarifa|cobran|cost(?:ar[ií]an?|ara|aran)|saldr[ií]an?|cobrar[ií]an?)\b", re.I)

# Pedir a una persona: frases de petición, no sustantivos sueltos ("Soy la persona encargada de compras", "agentes",
# "se llamen", "yo como asesor me encargo" o "el asesor me dijo" no cuentan). "asesor" solo (como sugiere el saludo:
# escribe *asesor*) sí cuenta, igual que "un asesor por favor" o "¿un asesor?" en cualquier parte del mensaje.
_HUMAN_NOUN = (r"(?:asesor(?:a|es)?|humano|persona(?:\s+real)?|ejecutiv[oa]|vendedor(?:a)?|agente(?:\s+humano)?|"
               r"representante|alguien|t[eé]cnico|ingeniero|encargad[oa])")
_PERSON_NOUN = (r"(?:asesor(?:a)?|humano|persona(?:\s+real)?|ejecutiv[oa]|vendedor(?:a)?|agente(?:\s+humano)?|"
                r"representante)")
_HUMAN_ART = r"(?:(?:un|una|el|la|al|algun|alg[uú]n|alguna|su|tu|sus)\s+)?"
# Frases concretas de petición (ronda 2). HUMAN_RE (abajo) las combina con la regla general y con la negación.
_HUMAN_PHRASE_RE = re.compile(
    # hablar, platicar, comunicarse o tratar con un asesor
    rf"\b(?:habl(?:ar|o|e|en|amos)|platic(?:ar|o)|comun[ií]c(?:ar|arme|arnos|ame|anme|ate|arte)|tratar|"
    rf"contact(?:ar|arme|arnos))\s+(?:directamente\s+)?con\s+{_HUMAN_ART}{_HUMAN_NOUN}\b"
    # me comunica(s/n), me pasa(s/n), me transfiere(n) con un asesor
    rf"|\bme\s+(?:comun[ií]c\w*|pas\w*|transfier\w*|conect\w*|canaliz\w*|enlaz\w*)\s+(?:a|al|con)\s+{_HUMAN_ART}"
    rf"{_HUMAN_NOUN}\b"
    # pásame (a|al|con) un asesor; me pueden pasar con un asesor; transfiéreme con un asesor
    rf"|\b(?:p[aá]s(?:ame|eme|enme|anos|enos|ar|arme|arnos)|transfi[eé]r(?:eme|anme|ame|enme))\s+(?:(?:a|al|con)\s+)?"
    rf"{_HUMAN_ART}{_HUMAN_NOUN}\b"
    # que me llame, me contacten, me atiendan, me pueden llamar (sin sustantivo)
    r"|\b(?:que\s+)?(?:alguien\s+)?me\s+(?:llame|llamen|marque|marquen|contacte|contacten|atienda|atiendan|hablen|"
    r"(?:puede[ns]?|podr[ií]an?)\s+(?:llamar|marcar|contactar|atender|hablar|comunicar))\b"
    # me contacta, me hable, me atiende... un asesor
    rf"|\bme\s+(?:contacta|contactan|habla|hablan|hable|atiende|atienden|llama|llaman|marca|marcan|escribe|escriban|"
    rf"responde|responda)\s+{_HUMAN_ART}{_PERSON_NOUN}\b"
    # pueden llamarme, podrían contactarme
    r"|\b(?:puede[ns]?|podr[ií]an?|pudiera[ns]?)\s+(?:llamarme|marcarme|contactarme|atenderme|hablarme|llamarnos|"
    r"contactarnos|atendernos|comunicarse\s+conmigo)\b"
    r"|\bll[aá]m(?:ame|enme|anos|ennos)\b|\bm[aá]rqu(?:ame|enme)\b|\bcont[aá]ct(?:ame|eme|enme|anos|ennos)\b"
    # Ronda 6: 'Márcame porfa' (imperativo de tú, con 'c'); 'Necesito asesoría', 'Quiero asesoría'
    r"|\bm[aá]rc(?:ame|anos)\b"
    r"|\b(?:quiero|quisiera|necesito|necesitamos|requiero|ocupo|ocupamos|pido|solicito)\s+(?:una\s+)?asesor[ií]a\b"
    # Ronda 7: 'Me gustaría una asesoría' ('No me gustaría…' queda negada)
    r"|\b(?:me|nos)\s+gustar[ií]a\s+(?:(?:recibir|tener)\s+)?(?:una\s+)?asesor[ií]a\b"
    # llamar a un asesor; un asesor que me hable
    rf"|\b(?:llamar(?:le)?|marcar(?:le)?|hablar(?:le)?)\s+a\s+{_HUMAN_ART}{_PERSON_NOUN}\b"
    rf"|\b(?:un|una|el|la|algun|alg[uú]n|alguna)\s+{_PERSON_NOUN}\s+que\s+me\s+(?:llame|hable|atienda|contacte|"
    rf"marque|escriba|responda)\b"
    # mándame un asesor, atiéndame un asesor
    rf"|\b(?:m[aá]nd(?:ame|eme|enme|anos|ennos)|ati[eé]nd(?:ame|anme|eme|enme|anos))\s+{_HUMAN_ART}{_PERSON_NOUN}\b"
    # quiero (hablar con) un asesor; requiero asesor; prefiero al ejecutivo
    r"|\b(?:quiero|quisiera|necesito|requiero|prefiero|ocupo|pido|solicito)\s+(?:hablar\s+con\s+|atenci[oó]n\s+de\s+)?"
    r"(?:un|una)\s+(?:asesor(?:a)?|humano|persona|ejecutiv[oa]|vendedor(?:a)?|agente)\b"
    r"|\b(?:quiero|quisiera|necesito|requiero|prefiero|ocupo|pido|solicito)\s+(?:al\s+|el\s+|la\s+)?"
    r"(?:asesor(?:a)?|ejecutiv[oa]|humano)\b"
    # mejor con un asesor
    r"|\bmejor\s+(?:con\s+)?(?:(?:un|una|el|la|al)\s+)?(?:asesor(?:a)?|humano|persona|ejecutiv[oa]|agente)\b"
    # ¿hay algún asesor disponible? ¿hay alguien que me atienda?
    rf"|\bhay\s+{_HUMAN_ART}(?:asesor(?:a|es)?|humano|persona|ejecutiv[oa]|agente|alguien)\s+"
    r"(?:disponibles?|que\s+me\s+(?:atienda|ayude|pueda))"
    rf"|\bhay\s+{_HUMAN_ART}(?:asesor(?:a|es)?|humano|persona\s+real|ejecutiv[oa]|alguien)\s*\?"
    # un asesor por favor, ¿un asesor? (en cualquier parte del mensaje)
    r"|\b(?:un|una|al|el|con\s+(?:un|una|el))\s+(?:asesor(?:a)?|humano|persona\s+real|ejecutiv[oa]|agente\s+humano)"
    r"(?:\s+humano)?\s*,?\s*(?:por\s+favor|porfa|plis|please|x\s*fa)\b"
    r"|[¿?]\s*(?:un|una)\s+(?:asesor(?:a)?|humano|persona|ejecutiv[oa])\s*\?"
    r"|\batenci[oó]n\s+(?:humana|personal(?:izada)?)\b"
    # el mensaje entero es "asesor", "un asesor", "asesor humano por favor"
    r"|^[\s*_\"'«¡!¿?]*(?:un\s+|una\s+|con\s+(?:un|una|el)\s+|al\s+)?(?:asesor(?:a)?|humano|persona|ejecutiv[oa]|agente|"
    r"vendedor(?:a)?)(?:\s+(?:humano|real|de\s+ventas))?[\s*_\"'»]*(?:,?\s*(?:por\s+favor|porfa|plis|please))?"
    r"[\s.!¡?¿*_]*$",
    re.I)

# Regla general (sobre el texto normalizado, sin acentos): un verbo de contacto seguido del destinatario ("quiero hablar
# con ventas", "me comunicas con el área comercial", "pásame con alguien", "ponme con un asesor", "¿me pone con un
# asesor?", "que me atienda una persona"), "con quién puedo hablar" o la palabra *asesor* al inicio seguida de un signo
# o de "por favor" ("Asesor, tengo 40 ONT…", "Asesor por favor. Tengo…"). El técnico, el ingeniero o el encargado no
# son destinatarios: casi siempre son personal del propio cliente ("le paso los datos al encargado").
_HUMAN_TARGET = (r"(?:asesor(?:a|es)?|persona(?:\s+real)?|humano|alguien|ventas|vendedor(?:a|es)?|"
                 r"(?:area|departamento|depto)\s+(?:comercial|de\s+ventas)|comercial|ejecutiv[oa]|agente(?:\s+humano)?|"
                 r"representante)\b")
_TARGET_ART = r"(?:(?:un|una|el|la|al|algun|alguna|su|tu|sus|uno|alguno|otro|otra)\s+)?"
_HUMAN_GENERAL_RE = re.compile(
    # verbo de contacto + con/a/al + destinatario
    r"\b(?:habl\w*|platic\w*|comunic\w*|comuniqu\w*|contact\w*|transfer\w*|transfier\w*|canaliz\w*|conect\w*|enlaz\w*|"
    r"deriv\w*|pas(?:a|as|an|e|en|ame|eme|enme|anos|enos|ar|arme|arnos|ara|aras|aran)|"
    r"pon(?:er|erme|ernos|me|nos|ga|gan|ganme|game|gas|e|es|en|eme|enme))\s+(?:con|a|al)\s+"
    rf"{_TARGET_ART}{_HUMAN_TARGET}"
    # me/nos + (puede) + atender, llamar, contactar, hablar, escribir... + destinatario ("que me atienda una persona")
    r"|\b(?:me|nos)\s+(?:(?:puede[ns]?|podria[ns]?|pudiera[ns]?|quiere[ns]?)\s+)?(?:atiend\w*|atend\w*|llam\w*|"
    r"contact\w*|habl\w*|marqu\w*|marc\w*|escrib\w*|comunic\w*|comuniqu\w*)\s+(?:con\s+|a\s+)?"
    rf"{_TARGET_ART}{_HUMAN_TARGET}"
    # Ronda 5: el destinatario entre "que" y el verbo ("mejor que un asesor me escriba", "Quiero que alguien de ventas
    # me llame"); "No quiero que un asesor me escriba" queda negado
    rf"|\bque\s+{_TARGET_ART}{_HUMAN_TARGET}(?:\s+de\s+(?:ventas|ustedes|la\s+empresa))?\s+(?:me|nos)\s+"
    # Ronda 6: también 'que el asesor me mande mensaje' ('No me llamen, prefiero que el asesor me mande mensaje')
    r"(?:escriban?|llamen?|contacten?|marquen?|hablen?|atiendan?|respondan?|manden?|envien?)\b"
    # quiero (a) alguien de ventas, necesito el área comercial (sin "alguien" suelto: "necesito alguien que las repare")
    r"|\b(?:quiero|quisiera|necesito|necesitamos|requiero|prefiero|ocupo|pido|solicito)\s+(?:hablar\s+con\s+|a\s+)?"
    r"(?:(?:un|una|el|la|al|alguien\s+(?:de|del))\s+)?(?:asesor(?:a)?|persona|humano|ventas|vendedor(?:a)?|"
    r"(?:area|departamento|depto)\s+(?:comercial|de\s+ventas)|ejecutiv[oa]|agente\s+humano|representante)\b"
    # ¿con quién puedo hablar?, ¿a quién le puedo llamar?
    r"|\bcon\s+quien\s+(?:me\s+)?(?:puedo|podemos|podria|debo|tengo\s+que)\s+(?:hablar|comunicarme|tratar|dirigirme|"
    r"contactarme|ver)\b"
    r"|\ba\s+quien\s+(?:le\s+)?(?:puedo|podemos|podria|debo)\s+(?:llamar|marcar|escribir|contactar|dirigirme)\b"
    # el mensaje empieza con *asesor* seguido de un signo o de "por favor"
    r"|^[\s*_\"'«¡!¿?]*(?:un\s+|una\s+)?asesor(?:a)?(?:\s+(?:humano|real|de\s+ventas))?"
    r"(?:\s*,?\s*(?:por\s+favor|porfa|plis|please))?\s*[,.:;!?¡¿]")
# Reclamo de que nadie lo ha contactado ("aún no me contactan", "nadie me ha llamado", "¿cuándo me contactan?"): es una
# petición de seguimiento de una persona. Lleva "no" o "nadie", pero no es una negación de la petición.
_CONTACT_PENDING_RE = re.compile(
    r"\b(?:aun|todavia|nunca)\s+no\s+(?:me|nos)\s+(?:han\s+)?(?:contact\w*|llam\w*|habl\w*|escrib\w*|marc\w*|"
    r"respond\w*|atend\w*|atiend\w*)"
    r"|\bnadie\s+(?:me|nos)\s+(?:ha|han)\s+(?:contactado|llamado|hablado|escrito|marcado|respondido|atendido)\b"
    r"|\bno\s+(?:me|nos)\s+han\s+(?:contactado|llamado|hablado|escrito|marcado|respondido|atendido)\b"
    r"|\bcuando\s+(?:me|nos)\s+(?:contactan|llaman|hablan|escriben|marcan|van\s+a\s+(?:contactar|llamar|hablar|"
    r"escribir|marcar))\b")
# Negación justo antes de la petición, dentro de la misma cláusula: "no quiero hablar con un asesor", "no me llamen",
# "no necesito que me contacten", "nadie me llame". "No sé el modelo, que me llame un asesor" sí es petición (la coma
# separa las cláusulas), igual que "No, mejor que me llame un asesor".
_NEGATION_TAIL_RE = re.compile(
    r"(?:^|\s)(?:no|nunca|tampoco|ni|nadie|sin)(?:\s+(?:quiero|queremos|quisiera|necesito|necesitamos|ocupo|ocupamos|"
    r"requiero|deseo|deseamos|me\s+interesa|nos\s+interesa|hace\s+falta|es\s+necesario|hay\s+necesidad\s+de|que|me|"
    r"nos|le|les|vuelva|vuelvan|a|tengo\s+que|tenemos\s+que|vamos\s+a|voy\s+a|hay\s+que|alguien|mas|ya|"
    # ronda 4: el sujeto entre la negación y el verbo ("no quiero que un asesor me llame", "no quiero que ningún
    # vendedor me contacte")
    r"un|una|el|la|algun|alguna|ningun|ninguna|asesor(?:a|es)?|vendedor(?:a|es)?|agentes?|ejecutiv[oa]s?|"
    r"representantes?|personas?|de\s+ventas))*$")
_CLAUSE_BREAK_RE = re.compile(r"[.;:!?¡¿\n,]|\s(?:pero|sino|mejor|aunque)\s")

# Quién llama o escribe, entre la negación y el verbo: "no quiero que un asesor me llame", "ningún vendedor me
# contacte", "no quiero que alguien de ventas me marque" (ronda 4).
_OPT_OUT_WHO = (r"(?:(?:un|una|el|la|los|las|algun|alguna|ningun|ninguna|su|sus)\s+)?(?:asesor(?:a|es|as)?|"
                r"vendedor(?:a|es|as)?|agentes?|ejecutiv[oa]s?|representantes?|personas?|alguien|nadie)"
                r"(?:\s+de\s+(?:ventas|ustedes|la\s+empresa|ram(?:\s+electronics)?))?")
# Baja: el prospecto pide que no lo contacten ("No me contacten", "Ya no me llamen por favor", "No quiero que me
# marquen", "Dejen de escribirme"). Los verbos van en subjuntivo o imperativo: "aún no me contactan" (indicativo) es
# un reclamo de que nadie lo ha contactado, no una baja.
_OPT_OUT_RE = re.compile(
    r"(?:^|\s)(?:no|ya\s+no|nunca|ni|nadie(?:\s+de\s+(?:ventas|ustedes|la\s+empresa))?|"
    rf"ningun[oa]?\s+{_OPT_OUT_WHO})\s+"
    r"(?:mas\s+)?(?:(?:quiero|queremos|deseo|deseamos|necesito|necesitamos|ocupo|me\s+interesa|nos\s+interesa)\s+)?"
    rf"(?:que\s+(?:nadie\s+|alguien\s+|ya\s+)?(?:{_OPT_OUT_WHO}\s+)?)?(?:me|nos)\s+"
    r"(?:vuelva[ns]?\s+a\s+(?:llamar|contactar|hablar|marcar|escribir|buscar|molestar)|sigan\s+\w+ndo|"
    r"(?:llamen|llame|contacten|contacte|marquen|marque|escriban|escriba|busquen|busque|molesten|moleste)\b|"
    # Ronda 7: de tú ('Ya no me llames', 'No me marques', 'No me contactes'). El subjuntivo solo se usa en el
    # imperativo negativo; el indicativo ('no me llamas', 'nunca me llamas') es una queja y no cuenta.
    # Ronda 8 (r7v-int-02): 'No me hables así' (o 'hablen así') reclama el tono, no pide que no lo contacten.
    r"(?:llames|contactes|marques|escribas|busques|molestes)\b|hables\b(?!\s+(?:de|asi)\b)|"
    r"(?:hablen|hable)\b(?!\s+(?:de|asi)\b)|(?:manden|mande|envien|envie|mandes|envies)\s+(?:mas\s+)?(?:mensajes|whats\w*|"
    # Ronda 8 (r7v-int-11): también correos ('No me manden correos ni mensajes por WhatsApp')
    r"promociones|publicidad|informacion|nada|correos?|e-?mails?|mails?|llamadas)\b|"
    # Ronda 6: el auxiliar en subjuntivo o la perífrasis con gerundio ('Ya no me estén llamando', 'No quiero que un
    # asesor me esté marcando', 'Ya no me anden llamando'). El indicativo no cuenta: 'ya no me están marcando señal'
    # (la ONT) es un síntoma.
    r"(?:este|estes|esten|estar|anden|andes|andar)\s+(?:llamando|marcando|escribiendo|contactando|buscando|molestando|"
    r"hablando\b(?!\s+de\b)|(?:mandando|enviando)\s+(?:mas\s+)?(?:mensajes|whats\w*|promociones|publicidad|"
    r"informacion|correos))\b)"
    r"|\bdej(?:en|e|a)\s+de\s+(?:llamar|contactar|hablar|marcar|escribir|buscar|molestar|mandar|enviar)(?:me|nos)\b"
    # Ronda 6: 'Dejen de estar llamando', 'dejen de estarme marcando'. Ronda 7: también de tú ('Deja de estar
    # llamando') y con mandar o enviar ('Dejen de estar mandándome mensajes', 'Dejen de estarme mandando mensajes').
    r"|\bdej(?:en|e|a)\s+de\s+estar(?:me|nos)?\s+(?:llamando|marcando|escribiendo|contactando|buscando|molestando)"
    r"(?:me|nos)?\b"
    r"|\bdej(?:en|e|a)\s+de\s+estar(?:me|nos)\s+(?:mandando|enviando)\b"
    r"|\bdej(?:en|e|a)\s+de\s+estar\s+(?:mandando|enviando)(?:(?:me|nos)\b|\s+(?:mas\s+)?(?:mensajes|whats\w*|correos|"
    r"promociones|publicidad|informacion)\b)"
    # Ronda 7: la perífrasis sin pronombre al inicio de una cláusula ('Ya no estén llamando, por favor', 'Ya no anden
    # llamando'). Solo en subjuntivo y al inicio: 'las que no estén marcando señal' habla de los equipos. Ronda 8
    # (r7v-int-11): también de tú o de usted ('Ya no estés marcando', 'Ya no andes llamando', 'No esté marcando').
    r"|(?:^|[,.;:!¡¿]\s*+)(?:(?:por\s+favor|porfa|oigan|oiga|oye|y|pero)\b[\s,]*+)?(?:ya\s+)?no\s+"
    r"(?:esten|anden|estes|andes|este|ande)\s+"
    r"(?:llamando|marcando|escribiendo|contactando|buscando|molestando|(?:mandando|enviando)(?:me|nos)?\s+(?:mas\s+)?"
    r"(?:mensajes|whats\w*|correos|promociones|publicidad|informacion))\b"
    r"|\b(?:no|ya\s+no)\s+(?:quiero|queremos|deseo|deseamos)\s+(?:recibir\s+)?(?:mas\s+)?(?:llamadas|mensajes|"
    r"promociones|publicidad)\b"
    r"|\b(?:den|denme|dar|darme|da|de)\s+de\s+baja\s+(?:de|del)\s+(?:la\s+lista|sus\s+(?:listas|contactos|mensajes)|"
    r"los\s+mensajes|whats\w*|su\s+base)\b"
    r"|\b(?:borren|eliminen|quiten|saquen)\s+(?:mi|mis|nuestro|nuestros)\s+(?:numero|datos|contacto)\b"
    r"|\b(?:borr|quit|sac|saqu|elimin)(?:ame|enme|eme|arme|anme)\s+de\s+(?:su|sus|la|las|esta|tu|tus)\s+"
    r"(?:lista|listas|base|contactos|registros?|difusion)\b")
# Preferencia de canal ("No me llamen, mejor escríbanme por aquí", "no me marquen, solo quiero la cotización por
# WhatsApp"): no es una baja.
_CHANNEL_PREF_RE = re.compile(
    r"\b(?:mejor|prefiero|preferimos|solo|nada\s+mas|unicamente|solamente)\s+(?:(?:que\s+)?(?:me\s+|nos\s+)?"
    r"(?:escriban|escribas|escriba|manden|mandes|envien|contacten)\s+)?(?:por\s+)?(?:aqui|whats\w*|wa|mensajes?|"
    r"correo|mail|email|escrito|chat|este\s+medio|texto)\b"
    r"|\bescr[ií]b(?:anme|eme|ame|anos|enos)\b"
    r"|\bpor\s+(?:aqui|este\s+medio|whats\w*|mensaje|correo|escrito|chat|texto)\b"
    r"|\b(?:solo|nada\s+mas|unicamente|solamente)\s+(?:quiero|queremos|necesito|ocupo)\b")
# Preferencia de contacto (ronda 4): además de la negación, el mensaje pide contacto por otro canal, a otro número o en
# otro horario, o pide la cotización ("No me llamen, solo mándenme la cotización", "Prefiero que me llamen, no me
# manden mensajes", "No me llamen en la mañana, mejor en la tarde", "No me hablen al celular, márquenme a la oficina").
# Quien pide que lo contacten de otra forma no se está dando de baja. Va sobre el texto normalizado.
_CONTACT_VERB = r"(?:llam|marqu|marc|habl|escrib|contact|busqu|mand|envi)"
# Ronda 5: quién escribe o llama en una petición afirmativa ("mejor que un asesor me escriba"); sin "nadie" ni "ningún".
_PREF_WHO = (r"(?:(?:un|una|el|la|algun|alguna|su)\s+)?(?:asesor(?:a)?|vendedor(?:a)?|agente|ejecutiv[oa]|"
             r"representante|persona|alguien)(?:\s+de\s+(?:ventas|ustedes|la\s+empresa|ram(?:\s+electronics)?))?")
# Ronda 8 (r7v-int-02): pide que contacten a otra persona en su lugar: el imperativo con 'le' o 'les' ('llámale a Juan
# de compras', 'háblale a mi encargado', 'llámenle a mi jefe', 'márquenle a compras') o el imperativo con 'a' o 'con'
# y alguien de su equipo ('hablen con mi jefe', 'contacten a mi socio'). No es una baja: ventas debe saber a quién
# buscar. 'ni contacten a mi socio' o 'no me contacten a mí' siguen siendo rechazos.
_REDIRECT_ROLE = (r"(?:jef[ea]s?|soci[oa]s?|encargad[oa]s?|companer[oa]s?|gerentes?|ingenier[oa]s?|inge|"
                  r"tecnic[oa]s?|supervisor(?:a|es)?|contador(?:a|es)?|director(?:a|es)?|asistentes?|secretari[oa]s?|"
                  r"colegas?|patron(?:a)?|duen[oa]s?|area|departamento|depto|compras|esposa|esposo|herman[oa])")
_REDIRECT = (r"\b(?:llam|habl|marc|marqu|escrib|busc|busqu|contact|mand|envi)(?:a|e|en|an)(?:le|les)\b"
             r"|(?<!\bme\s)(?<!\bnos\s)(?<!\bno\s)(?<!\bni\s)(?<!\bno\sle\s)(?<!\bni\sle\s)(?<!\bno\sles\s)"
             r"(?<!\bni\sles\s)\b(?:llam|habl|marc|marqu|busc|busqu|contact)(?:a|e|en|an)\s+"
             rf"(?:a|con)\s+(?:(?:mi|mis|nuestr[oa]s?|el|la|los|las|al)\s+)?{_REDIRECT_ROLE}\b")
# Ronda 8 (r7v-int-02): la hora o la frecuencia ('No me llames tan temprano', 'No me escribas tan noche', 'No me llames
# tan seguido'): acota el contacto, no lo rechaza.
_WHEN_LIMIT = (r"\btan\s+(?:temprano|tarde|noche|de\s+noche|de\s+madrugada|seguido|seguidito|frecuente(?:mente)?)\b"
               r"|\bmuy\s+(?:temprano|noche|de\s+noche|de\s+madrugada|seguido)\b")
_CONTACT_PREF_RE = re.compile(
    # imperativo afirmativo, que lleva el pronombre pegado: llámenme, márcame, escríbanme, mándenme, envíenme
    rf"\b{_CONTACT_VERB}(?:enme|eme|ame|anme|anos|enos|ennos)\b"
    # prefiero (que me llamen), mejor (que me escriban), solo (me mandan), sin negación inmediata; ronda 5: también
    # con el sujeto en medio ("mejor que un asesor me escriba")
    r"|\b(?:prefiero|preferimos|preferiria|mejor|solo|nada\s+mas|unicamente|solamente)\s+(?:que\s+)?"
    rf"(?:{_PREF_WHO}\s+)?(?:me|nos)\s+{_CONTACT_VERB}"
    # Ronda 5: "que (alguien) me escriba" al inicio de una cláusula o tras un "quiero" sin negar ("no quiero llamadas,
    # que me escriba un asesor", "Quiero que un asesor me escriba, no que me llame", "No me llamen, sino que me
    # escriban"). "No quiero que me escriban" y "ni que me escriban" siguen siendo rechazos.
    r"|(?:^|[,.;:!¡¿]\s*+|\b(?:mejor|sino|pero|y|o)\s+|(?<!\bno\s)\b(?:quiero|queremos|prefiero|preferimos|necesito|"
    rf"necesitamos)\s+)que\s+(?:{_PREF_WHO}\s+)?(?:me|nos)\s+"
    # en subjuntivo: "que me marcan a cada rato" (indicativo) es una queja, no una preferencia
    r"(?:llamen?|marquen?|hablen?|contacten?|busquen?|manden?|envien?|escriban?)\b"
    # prefiero o mejor + canal, número u horario ("mejor al 55…", "mejor en la tarde", "prefiero correo"); ronda 8
    # (r7v-int-02): también "mejor a este" (número)
    r"|\b(?:prefiero|preferimos|preferiria|mejor)\s+(?:por|al|a\s+la|a\s+mi|en\s+la|en\s+el|por\s+la|despues|"
    r"mas\s+tarde|otro|otra|correo|mail|whats\w*|mensajes?|llamadas?|telefono|\d|a\s+(?:este|ese|esta|esa)\b)"
    # Ronda 8 (r7v-int-02): otra persona en su lugar ('llámale a Juan') y la hora o la frecuencia ('tan temprano')
    rf"|{_REDIRECT}|{_WHEN_LIMIT}"
    # la cotización o la información, aunque no la pida con verbo ("solo la cotización por favor")
    r"|\b(?:solo|nada\s+mas|unicamente|solamente)\s+(?:(?:la|el|una|un|me|nos)\s+)*(?:cotizacion|info\w*|precio|"
    r"presupuesto|propuesta|correo)\b"
    # rechaza solo las llamadas ("No quiero cancelar, solo que no me llamen"): los mensajes sí
    r"|\b(?:solo|nada\s+mas|unicamente|solamente)\s+(?:que\s+)?no\s+(?:me|nos)\s+(?:llamen|llame|marquen|marque|"
    r"hablen|hable)\b"
    # la negación se limita a un número, un aparato, un lugar o un horario
    # ("ni por la mañana ni por la tarde" no limita nada: es una baja enfática)
    r"|(?<!\bni\s)(?:\b(?:a|al)\s+(?:este|ese|otro|mi)\s+(?:numero|celular|cel|telefono|whats\w*)\b|\bal\s+\d{8,}"
    r"|\b(?:a|en)\s+la\s+oficina\b|\bal\s+(?:celular|cel|fijo|trabajo)\b"
    r"|\b(?:en|por)\s+(?:la\s+(?:manana|tarde|noche)|las\s+(?:mananas|tardes|noches))\b"
    # Ronda 5: "fin de semana" en singular ('fines?' exigía "fine") y "en horario de oficina"
    r"|\b(?:antes|despues)\s+de\s+las\s+\d|\bfin(?:es)?\s+de\s+semana\b|\bpor\s+(?:telefono|llamada)\b"
    r"|\ben\s+(?:el\s+|mi\s+)?horario\b)")
# Ronda 5: el mensaje conserva la solicitud ("sí la quiero, pero no me llamen", "no cancelen, solo no me marquen", "Sí
# quiero la cotización, no me llamen"): el "no me llamen" que lo acompaña rechaza las llamadas, no al prospecto entero.
_WANTS_REQUEST_RE = re.compile(
    r"\bno\s+(?:(?:queria|quise|quiero|queriamos|queremos|pretendia)\s+)?(?:me\s+)?(?:(?:la|lo|las|los)\s+)?cancel\w*"
    # "Si la quiero les aviso" es condicional ("si" sin acento), no una afirmación
    r"|\bsi\s*+,?\s*+(?:la|lo|las|los)\s+(?:quiero|queremos|necesito|necesitamos|ocupo|ocupamos)\b"
    r"(?!\s*+,?\s*+(?:les|le|te)\s+(?:aviso|avisamos|escribo|escribimos|digo|decimos|marco|hablo|confirmo|busco)\b)"
    r"|\bsi\s+(?:quiero|queremos|necesito|necesitamos|me\s+interesa|nos\s+interesa)\s+(?:la\s+cotizacion|el\s+servicio|"
    r"la\s+solicitud|la\s+reparacion|seguir|continuar)\b"
    r"|\bsiempre\s+si\b|\b(?:que\s+)?sig(?:a|ue)\s+(?:activa|vigente|en\s+pie|adelante|en\s+proceso)\b")
# Ronda 6: rechazo total. _CHANNEL_PREF_RE y _CONTACT_PREF_RE también encuentran el canal o el número dentro del propio
# rechazo ('ni por teléfono ni por correo', 'No me manden mensajes por WhatsApp, ya no me interesa', 'Ya no me
# escriban, solo quiero darme de baja'). Con una de estas señales, el mensaje es baja salvo que pida en positivo otro
# canal, número u horario (_POSITIVE_CONTACT_RE).
_TOTAL_REJECTION_RE = re.compile(
    r"\bni\s+por\s+\w"
    r"|\bpor\s+ningun\s+(?:medio|lado|canal|motivo)\b|\bde\s+ninguna\s+(?:forma|manera)\b"
    r"|\b(?:den|denme|dar|darme|darnos|de|da)\s+de\s+baja\b"
    r"|\b(?:me|nos)\s+dejen\s+(?:de\s+molestar|en\s+paz|tranquil[oa]s?)\b|\bdej(?:en|e)\s+de\s+molestar(?:me|nos)?\b"
    r"|\bno\s+(?:me|nos)\s+(?:molesten|moleste|sigan\s+molestando)\b|\bya\s+no\s+(?:me|nos)\s+interes\w*"
    # Ronda 8 (r7v-int-06): 'No me interesa' sin 'ya', como cláusula propia ('No me interesa, no me llamen por
    # teléfono'); 'No me interesa que me llamen' o 'no me interesa la llamada' acotan el canal.
    r"|(?:^|[,.;:!¡¿]\s*+)no\s+(?:me|nos)\s+interesan?(?:\s+(?:nada|ya|para\s+nada))?\s*+(?:[,.;:!?¿¡]|$)"
    # Ronda 8 (r7v-int-11): dos canales rechazados con 'ni' ('No me manden correos ni mensajes por WhatsApp', 'No me
    # manden llamadas ni mensajes'); con otro canal que sí acepta es preferencia (_POSITIVE_CONTACT_RE).
    r"|\b(?:correos?|e-?mails?|mails?|mensajes?|whats\w*|llamadas?|sms)\s+ni\s+(?:(?:me|nos)\s+\w++\s+)?(?:(?:mas|tampoco)\s+)?"
    r"(?:correos?|e-?mails?|mails?|mensajes?|whats\w*|llamadas?|sms)\b"
    r"|\b(?:borr|elimin|saqu)(?:en|enme|eme|ame)\b")
# Rechaza a la vez las llamadas y los mensajes ('No me llamen por teléfono ni me escriban', 'Ya no me escriban por aquí
# ni me llamen'): no queda ningún canal. Rechazar dos formas de llamar ('al celular ni a la oficina') sí deja otro.
_REJECT_VOICE_RE = re.compile(r"\b(?:no|ni|nunca)\s+(?:que\s+)?(?:me|nos)\s+(?:llam|marqu|marc|habl)\w*")
_REJECT_WRITTEN_RE = re.compile(r"\b(?:no|ni|nunca)\s+(?:que\s+)?(?:me|nos)\s+(?:escrib|mand|envi)\w*")
# Lo que pide en positivo otro canal, número u horario: las alternativas afirmativas de _CONTACT_PREF_RE y
# _CHANNEL_PREF_RE, sin las que solo nombran el canal dentro del rechazo ('por WhatsApp', 'a este número', 'solo
# quiero'). 'solo quiero la cotización por correo' sí pide algo.
_POSITIVE_CONTACT_RE = re.compile(
    rf"\b{_CONTACT_VERB}(?:enme|eme|ame|anme|anos|enos|ennos)\b"
    r"|\b(?:prefiero|preferimos|preferiria|mejor|solo|nada\s+mas|unicamente|solamente)\s+(?:que\s+)?"
    rf"(?:{_PREF_WHO}\s+)?(?:me|nos)\s+{_CONTACT_VERB}"
    r"|(?:^|[,.;:!¡¿]\s*+|\b(?:mejor|sino|pero|y|o)\s+|(?<!\bno\s)\b(?:quiero|queremos|prefiero|preferimos|necesito|"
    rf"necesitamos)\s+)que\s+(?:{_PREF_WHO}\s+)?(?:me|nos)\s+"
    r"(?:llamen?|marquen?|hablen?|contacten?|busquen?|manden?|envien?|escriban?)\b"
    r"|\b(?:prefiero|preferimos|preferiria|mejor)\s+(?:por|al|a\s+la|a\s+mi|en\s+la|en\s+el|por\s+la|despues|"
    r"mas\s+tarde|otro|otra|correo|mail|whats\w*|mensajes?|llamadas?|telefono|\d|a\s+(?:este|ese|esta|esa)\b)"
    # Ronda 8 (r7v-int-02): otra persona en su lugar ('No me llames ni me escribas, háblale a mi jefe')
    rf"|{_REDIRECT}"
    r"|\b(?:solo|nada\s+mas|unicamente|solamente)\s+(?:(?:quiero|queremos|necesito|necesitamos|ocupo|ocupamos)\s+)?"
    r"(?:(?:la|el|una|un|me|nos)\s+)*(?:cotizacion|info\w*|precio|presupuesto|propuesta|correo)\b"
    r"|\b(?:mejor|prefiero|preferimos|solo|nada\s+mas|unicamente|solamente)\s+(?:(?:que\s+)?(?:me\s+|nos\s+)?"
    r"(?:escriban|escribas|escriba|manden|mandes|envien|contacten)\s+)?(?:por\s+)?(?:aqui|whats\w*|wa|mensajes?|"
    r"correo|mail|email|escrito|chat|este\s+medio|texto)\b"
    # 'ni por la mañana ni por la tarde, solo en la noche': el horario o el lugar que sí acepta
    r"|\b(?:solo|nada\s+mas|unicamente|solamente)\s+(?:(?:en|por|a|al|los|las|el|la|de)\s+)*+(?:mananas?|tardes?|"
    r"noches?|fin(?:es)?\s+de\s+semana|lunes|martes|miercoles|jueves|viernes|sabados?|domingos?|despues|antes|"
    r"horario|celular|cel|oficina|fijo|trabajo|\d)"
    # Ronda 7: el canal o el horario que acepta sin 'solo' ni 'mejor' ('No me llamen ni me manden correos, por WhatsApp
    # está bien', 'ni por la mañana ni por la tarde, en la noche sí', 'al celular no, a la oficina sí'). El 'si' sin
    # acento es condicional cuando abre otra cláusula ('por aquí, si quiero algo les escribo', 'si no es urgente'): solo
    # cuenta al final de la cláusula o con 'me pueden' ('por WhatsApp sí me pueden escribir').
    # Ronda 8 (r7v-int-06): el canal que acepta abre su cláusula; en 'Ya no me interesa, no me llamen al celular, sí?' el
    # celular es parte del rechazo y el 'sí?' solo pide confirmar.
    r"|(?:^|[,.;:!¡¿]\s*+|\b(?:pero|sino|mejor|aunque)\s+)"
    r"(?<!\bni\s)(?<!\bno\s)\b(?:por|en|a|al)\s+(?:(?:la|el|las|los|este|esta|mi)\s+)?(?:aqui|whats\w*|wa|correo|mail|"
    r"email|mensajes?|chat|texto|escrito|medio|mananas?|tardes?|noches?|celular|cel|oficina|fijo|trabajo|telefono)"
    r"\s*+,?\s*+(?:si(?:\s*+(?:[,.;:!?)]|$|por\s+favor\b|porfa\b|gracias\b)|\s+(?:me\s+|nos\s+)?(?:pueden|puede|podrian|"
    r"podria)\b)|esta\s+bien|estaria\s+bien|me\s+parece\s+bien|(?:esta\s+)?perfecto|sin\s+problema|de\s+acuerdo)"
    # 'la cotización me la mandan por correo', 'mándenmela por correo': pide que le manden algo por otro medio
    r"|(?<!\bni\s)(?<!\bno\s)\b(?:me|nos)\s+(?:la|las|lo|los)\s+(?:mandan|envian|pasan|hacen\s+llegar|mandas|envias|"
    r"pasas)\s+(?:por|al|a)\b"
    rf"|\b{_CONTACT_VERB}(?:enme|eme|ame|anme|anos|enos|ennos)(?:la|las|lo|los)\b"
    # 'ni por teléfono, el asesor que me escriba por aquí': quién sí puede contactarlo, al inicio de una cláusula
    r"|(?:^|[,.;:!¡¿]\s*+|\b(?:mejor|sino|pero|y|o)\s+)(?:el|la|un|una|algun|alguna|su)\s+(?:asesor(?:a)?|"
    r"vendedor(?:a)?|ejecutiv[oa]|agente|representante|persona)(?:\s+de\s+ventas)?\s+que\s+(?:me|nos)\s+"
    r"(?:llamen?|marquen?|hablen?|contacten?|busquen?|manden?|envien?|escriban?|respondan?|contesten?)\b")


def _total_rejection(t: str) -> bool:
    """Ronda 6: ¿el rechazo (texto normalizado) no deja ningún canal ni pide otro? Ver _TOTAL_REJECTION_RE."""
    total = _TOTAL_REJECTION_RE.search(t) or (_REJECT_VOICE_RE.search(t) and _REJECT_WRITTEN_RE.search(t))
    return bool(total) and not _POSITIVE_CONTACT_RE.search(t)


def prefers_contact_channel(text: str) -> bool:
    """¿El mensaje rechaza una forma de contacto y pide otra (otro canal, otro número, otro horario, o solo la
    cotización)? ('No me llamen, solo mándenme la cotización', 'Prefiero que me llamen, no me manden mensajes', 'No me
    llamen en la mañana, mejor en la tarde'). No es una baja: ventas debe conocer la preferencia. 'Llámenme' solo (sin
    rechazar nada) es una petición de asesor, no una preferencia. Ronda 6: tampoco si el rechazo es total ('No me
    contacten por ningún medio, ni por teléfono ni por correo', 'Ya no me escriban, solo quiero darme de baja')."""
    t = norm(text)
    if not _OPT_OUT_RE.search(t):
        return False
    # Ronda 5: también si conserva la solicitud en el mismo mensaje ("sí la quiero, pero no me llamen")
    if _WANTS_REQUEST_RE.search(t):
        return True
    return bool(_CONTACT_PREF_RE.search(t) or _CHANNEL_PREF_RE.search(t)) and not _total_rejection(t)


# "Todavía no", "por ahora", "hasta que…": pide esperar, no darse de baja ("No me llamen todavía", "No me contacten
# hasta que tenga los modelos"). "Hasta nuevo aviso" sí es una baja.
_NOT_YET_RE = re.compile(r"\b(?:todavia|aun|ahorita|de\s+momento|por\s+(?:ahora|el\s+momento|hoy|lo\s+pronto)|"
                         r"en\s+este\s+momento|hoy|hasta\s+(?!nuevo\s+aviso)\w+)\b")
# Ronda 5: tampoco es baja no poder atender ahora ("No me llamen, estoy manejando", "ando ocupado", "estoy en junta",
# "no puedo contestar") ni pedir que esperen a una fecha cercana ("No me llamen mañana", "No me hablen orita", "no me
# contacten esta semana", "al rato les escribo"). "Ni por la mañana ni por la tarde" sí es baja: "la mañana" es la
# parte del día, no el día de mañana. "Trabajando con otro proveedor" no es estar ocupado.
_BUSY_RE = re.compile(
    r"\b(?:estoy|estamos|ando|andamos|voy|vamos|sigo|seguimos)\s+(?:(?:en|de)\s+(?:(?:una|un|la|el)\s+)?"
    r"(?:juntas?|reunion(?:es)?|viaje|camino|carretera|clases?|consulta|llamada|vacaciones|transito|ruta|campo|obra|"
    r"sitio|trabajo|calle|hospital|evento)\b|ocupad[oa]s?\b|manejando\b|conduciendo\b|trabajando\b(?!\s+con\b)|"
    r"atendiendo\b|viajando\b|saliendo\b|comiendo\b|durmiendo\b|fuera\b)"
    r"|\bno\s+(?:puedo|podemos)\s+(?:contestar|hablar|atender|responder|tomar\s+llamadas)\b"
    r"|\bno\s+tengo\s+(?:senal|bateria)\b"
    r"|\b(?:al\s+rato|mas\s+tarde|en\s+(?:un|unos)\s+(?:rato|momento|minutos|horas|dias)|(?<!\bla\s)(?<!\blas\s)manana|"
    r"orita|horita|esta\s+(?:semana|tarde|noche)|estos\s+dias|(?:la\s+)?(?:proxima|siguiente)\s+semana|"
    r"la\s+semana\s+que\s+(?:entra|viene)|(?:el|este|esta)\s+(?:lunes|martes|miercoles|jueves|viernes|sabado|domingo|"
    r"semana))\b"
    r"|\bno\s+(?:me|nos)\s+\w++\s+ahora\b|^ahora\s+no\b")
# Ronda 8 (r7v-int-02): él retomará el contacto ('No me llames, yo te llamo', 'mejor te marco yo', 'yo te escribo
# cuando tenga el lote'): pide esperar. Sin 'yo' no cuenta, ni si depende de su interés (_INTEREST_IF_RE): 'Si la
# quiero les aviso, no me llamen' y '…ni me escriban por aquí, si quiero algo yo les escribo' siguen siendo baja.
_CALLBACK_RE = re.compile(
    r"\byo\s+(?:te|le|les)\s+(?:llamo|marco|hablo|escribo|aviso|busco|contacto|confirmo)\b"
    r"|\b(?:te|le|les)\s+(?:llamo|marco|hablo|escribo|aviso|busco|contacto|confirmo)\s+yo\b")
_INTEREST_IF_RE = re.compile(r"\bsi\s++(?:(?:me|nos|lo|la|los|las|se|algo|ya)\s++)*+(?:quier|quis|necesit|ocup|"
                             r"interes|ofrec|decid|requier|anim)")
# Ronda 5: señales de una baja definitiva aunque el mensaje pida esperar o dé un motivo ("Ya no me interesa, no me
# llamen mañana", "No me contacten nunca, estoy ocupado", "Bórrenme de su lista, ando manejando", "No me llamen ni hoy
# ni mañana"): ahí sí es baja.
_DEFINITIVE_RE = re.compile(
    r"\b(?:nunca|jamas|para\s+siempre|nuevo\s+aviso|ningun\s+(?:medio|motivo)|(?:den|denme|dar|darme|de)\s+de\s+baja|"
    r"ni\s+(?:despues|luego|manana|mas\s+tarde|otro\s+dia|nada)|"
    r"borr(?:en|ame|enme|eme|ar|arme)|elimin(?:en|ame|enme|eme|ar|arme)|saqu(?:en|enme|eme)|sac(?:ame|arme)|"
    r"(?:de|en)\s+(?:su|sus|la|las|esta|tu|tus)\s+(?:lista|listas|base)|otro\s+proveedor|"
    r"(?:ya\s+)?no\s+(?:me|nos)\s+interes\w*|ya\s+no\s+(?:(?:lo|la|los|las)\s+)?(?:necesit|ocup|quier|requier)\w*|"
    r"ya\s+(?:conseguimos|encontramos|resolvimos|lo\s+resolvimos|tenemos\s+(?:quien|otro|proveedor)))\b")


def asks_to_wait(text: str) -> bool:
    """Ronda 5: ¿pide que no lo contacten por ahora, sin darse de baja? ('No me llamen todavía', 'No me llamen, estoy
    manejando', 'No me llamen mañana', 'No me hablen orita', 'no me contacten esta semana'). No si además dice que es
    definitivo ('Ya no me interesa, no me llamen mañana', 'No me contacten nunca, estoy ocupado'). Con una solicitud
    activa o un asesor avisado, ventas recibe el mensaje tal cual, igual que una preferencia de contacto."""
    t = norm(text)
    # Ronda 8: 'No me llames, yo te llamo' pide esperar; si rechaza todos los canales ('Ni me llames ni me escribas, yo
    # te busco'), sigue siendo baja, como cualquier rechazo total.
    callback = bool(_CALLBACK_RE.search(t)) and not _INTEREST_IF_RE.search(t) and not _total_rejection(t)
    return bool(_OPT_OUT_RE.search(t) and (_NOT_YET_RE.search(t) or _BUSY_RE.search(t) or callback)
                and not _DEFINITIVE_RE.search(t))


def is_opt_out(text: str) -> bool:
    """¿El prospecto pide que no lo contacten? ('No me contacten', 'Ya no me llamen por favor', 'Cancela todo y no me
    llamen', 'Dejen de escribirme', 'No quiero que un asesor me llame'). No si prefiere otro canal, otro número u otro
    horario o pide la cotización ('No me llamen, mejor escríbanme por aquí', 'No me llamen, solo mándenme la
    cotización', 'Prefiero que me llamen, no me manden mensajes', 'No me llamen, mejor que un asesor me escriba'), si
    conserva la solicitud ('sí la quiero, pero no me llamen') ni si pide esperar (asks_to_wait: 'No me llamen
    todavía', 'No me llamen, estoy manejando', 'No me llamen mañana').

    Ronda 6: el canal que se nombra dentro de un rechazo total no lo vuelve preferencia ('No me contacten por ningún
    medio, ni por teléfono ni por correo', 'No me llamen por teléfono ni me escriban', 'No me manden mensajes por
    WhatsApp, ya no me interesa'); ver _total_rejection."""
    t = norm(text)
    if not _OPT_OUT_RE.search(t) or _WANTS_REQUEST_RE.search(t) or asks_to_wait(text):
        return False
    return not (_CHANNEL_PREF_RE.search(t) or _CONTACT_PREF_RE.search(t)) or _total_rejection(t)


def _negated(prefix: str) -> bool:
    """¿La cláusula que termina en `prefix` (texto normalizado antes de la petición) niega lo que sigue?"""
    clause = _CLAUSE_BREAK_RE.split(prefix)[-1].strip()
    return bool(_NEGATION_TAIL_RE.search(clause))


# Palabras que pueden formar la cola de una negación ('no quiero que me', 'nadie'): las de _NEGATION_TAIL_RE (sobran
# algunas, como la 's' de '\s', y no importa).
_NEGATION_TAIL_WORDS = frozenset(re.findall(r"[a-z]+", _NEGATION_TAIL_RE.pattern))


def _negated_before(text: str, start: int, normalize: bool) -> bool:
    """_negated() de lo que precede a `start` (pasado por norm() si `normalize`), sin normalizar ni recorrer el prefijo
    completo por cada petición: 'llámame ' × 500 tardaba medio segundo. Bastan los últimos 300 caracteres (desde el
    inicio de una palabra) si en ellos hay una pausa (coma, 'pero') o una palabra que no puede ir en la cola de una
    negación ('llámame', 'equipos'): la negación no puede empezar antes. Si no, se revisa el prefijo completo. El
    resultado es el mismo que con _negated() sobre todo el prefijo."""
    w = start - 300
    if w > 0:
        while w < start and not text[w - 1].isspace():
            w += 1
        tail = norm(text[w:start]) if normalize else text[w:start]
        if not set(tail.split()) <= _NEGATION_TAIL_WORDS:
            return _negated(tail)
    prefix = text[:start]
    return _negated(norm(prefix) if normalize else prefix)


# Pretérito en primera persona ("Hablé con un asesor la semana pasada", "ya contacté a ventas"): cuenta algo que ya
# pasó, no pide una persona. Solo se distingue con el acento, así que se revisa antes de normalizar.
_PAST_CONTACT_RE = re.compile(r"\b(?:habl|platiqu|comuniqu|contact|pas|llam|marqu|escrib[ií])é\b", re.I)
# Ronda 4: también en tercera persona ("Ya me contactó un asesor, gracias", "Ya me llamó el asesor", "me atendieron
# ayer"): el pretérito con acento o en plural, y "ya me <verbo>o" sin acento.
_PAST_CONTACT_3P_RE = re.compile(
    r"\b(?:(?:contact|llam|habl|marc|platic|comunic|busc)(?:ó|aron)|(?:atend|escrib|respond)i(?:ó|eron))\b", re.I)
_PAST_CONTACT_YA_RE = re.compile(r"\bya\s+(?:me|nos)\s+(?:contacto|llamo|hablo|marco|platico|comunico|busco|atendio|"
                                 r"escribio|respondio)\b")
# Ronda 4: *asesor* rodeado solo de saludos y cortesías ("Ok, asesor", "asesor gracias", "Hola, asesor", "Buenas
# tardes. Asesor, por favor", "asesoría por favor", "Ventas por favor"), o al inicio seguido de los datos ("Asesor
# tengo 40 ONT…", "Hola, asesor por favor. Tengo 40 ONT"). "Asesor de compras de Telcel aquí" se presenta, no pide.
# Ronda 5: "por fa", "x favor", "porfis", "Mejor sí, asesor", "Siempre sí, asesor" y "Sí, a un asesor" también. El
# agradecimiento antes del sustantivo ("Gracias asesor", "Ok, gracias asesor", "Muchas gracias, asesor") le habla al bot:
# solo cuenta si después pide con "por favor" ("Gracias, asesor por favor"); ver _human_matches.
_THANKS = r"(?:muchas\s+gracias|mil\s+gracias|gracias)"
_PLEASE = r"(?:por\s+fa(?:vor)?|porfa(?:vor)?|porfis|porfi|plis|please|pls|x\s*fa(?:vor)?|xfa)"
_COURTESY = (r"(?:ok(?:ey|ay|ok)*|oki|va|vale|sale|(?:mejor|siempre)\s+si|si|claro|bueno|pues|entonces|oye|hola|holi|"
             rf"que\s+tal|buen[oa]s(?:\s+(?:dias|tardes|noches))?|buen\s+dia|{_THANKS}|{_PLEASE}|perfecto|listo|"
             r"de\s+acuerdo)")
_THANKS_RE = re.compile(rf"\b{_THANKS}\b")
_PLEASE_RE = re.compile(rf"\b{_PLEASE}\b")
# El \b va dentro del grupo atómico: así "oki" o "siempre sí" prueban la alternativa siguiente si "ok" o "si" no
# terminan la palabra (con el \b afuera, el grupo ya no retrocedía y la frase entera fallaba).
_HUMAN_BARE_RE = re.compile(
    rf"^[\s*_\"'«¡!¿?]*+(?P<lead>(?:(?>{_COURTESY}\b)[\s,.;:!¡?¿*_]*+)*+)"
    # Ronda 7: 'El área comercial por favor', 'El departamento de ventas por favor'
    r"(?:un\s+|una\s+|con\s+(?:un|una|el|la)\s+|al\s+|con\s+|a\s+(?:un|una)\s+|el\s+(?=(?:area|departamento|depto)\s))?"
    # Ronda 6: 'Área comercial por favor', 'Con el área de ventas por favor'
    r"(?:asesor(?:a|ia)?|ejecutiv[oa]|humano|vendedor(?:a)?|ventas|(?:area|departamento|depto)\s+(?:comercial|de\s+ventas))"
    r"(?:\s+(?:humano|real|de\s+ventas))?\b"
    rf"(?P<tail>(?:[\s,.;:!¡?¿*_]*+(?>{_COURTESY}\b))*+)[\s,.;:!¡?¿*_\"'»]*+"
    r"(?:$|(?:tengo|tenemos|traigo|traemos|necesito|necesitamos|ocupo|ocupamos|quiero|queremos|somos|estamos)\b)")
# Ronda 4: "¿Me marcan?", "Me llaman por favor", "Pásale mi número a un asesor", "No quiero hablar con un bot".
_HUMAN_EXTRA_RE = re.compile(
    # Ronda 6: también de tú o de usted ('Me marcas?', '¿Me llama?') y con cola: el número ('Me marcan al
    # 5512345678') o la urgencia ('Me llaman por favor, es urgente', '¿Me marcan? Es urgente')
    r"^[\s¿¡]*+(?:me|nos)\s+(?:marcan|llaman|hablan|contactan|marcas|llamas|hablas|contactas|marca|llama)"
    r"(?:\s+al\s+\+?\d[\d\s-]{6,16}\d)?(?:\s*+,?\s*+(?:por\s+favor|porfa|porfavor|plis|xfa))?"
    r"(?:[\s?!.,]*+(?:es\s+)?(?:urgente|de\s+urgencia))?[\s?!.]*+$"
    # Ronda 6: regresar o devolver la llamada ('¿Me regresan la llamada?', 'Me pueden devolver la llamada')
    r"|\b(?:me|nos)\s+(?:(?:puede[ns]?|podria[ns]?|puedes|podrias)\s+)?(?:regres|devolv|devuelv)"
    r"(?:an|en|as|es|a|e|ar|er)\s+la\s+llamada\b"
    # Ronda 7: con el pronombre pegado ('Regrésenme la llamada por favor', 'Devuélvanme la llamada', 'Regrésame la
    # llamada', 'Pueden regresarme la llamada')
    r"|\b(?:regres|devuelv)(?:enme|anme|ame|eme|enos|anos)\s+la\s+llamada\b"
    r"|\b(?:regres|devolv)(?:arme|arnos|erme|ernos)\s+la\s+llamada\b"
    r"|\bpas(?:a|ale|en|enle|ales|ar(?:le)?)\s+mi\s+(?:numero|contacto|telefono|whats\w*)\s+(?:a|al|con)\s+"
    rf"{_TARGET_ART}{_HUMAN_TARGET}"
    # Ronda 6: 'Prefiero no hablar con un bot', 'No me gusta hablar con bots'. Ronda 7: el grupo 'bot' permite ver si
    # rechaza también a las personas ('… con un bot ni con un asesor'; ver _human_matches).
    r"|(?P<bot>\b(?:no\s+(?:quiero|me\s+gusta|deseo)|prefiero\s+no)\s+(?:hablar|platicar|chatear|tratar|"
    r"seguir(?:\s+(?:hablando|platicando|chateando))?)\s+con\s+"
    r"(?:un\s+|el\s+|una\s+|los\s+|las\s+)?(?:bots?|robots?|maquinas?|ia|asistentes?\s+virtual(?:es)?|contestadoras?)\b)"
    # "Ya me contactó un asesor, pero quiero hablar con otro"
    r"|\b(?:hablar|platicar)\s+con\s+otr[oa](?:\s+persona)?\s*(?:$|[,.;!?]|(?:por\s+favor|porfa|plis)\b)")
# Después de contar un contacto pasado, el prospecto vuelve a pedir ("…pero quiero hablar con otro", "…que me llamen
# otra vez"): el pasado ya no descarta la petición.
_ASK_AGAIN_RE = re.compile(r"\b(?:pero|otra\s+vez|de\s+nuevo|nuevamente|otr[oa]s?|volver\s+a|vuelva[ns]?\s+a)\b")
# Ronda 4: rechazos sin verbo ("sin asesor porfa", "sin que me llamen", "sin llamadas"): cuentan como negación.
_DECLINE_EXTRA_RE = re.compile(r"\bsin\s+(?:(?:un|una|el|la|ningun|ninguna)\s+)?(?:asesor\w*|vendedor\w*|ejecutiv\w*|"
                               r"humano|persona|llamadas?|que\s+(?:me|nos)\s+(?:llamen|contacten|hablen|marquen))\b")
# Ronda 4: el prospecto se presenta ("soy la persona encargada de compras", "soy el asesor de la empresa"): menciona a
# una persona sin pedirla.
_SELF_ROLE = (r"(?:persona|asesor|encargad|ejecutiv|vendedor|representante|agente|tecnico|ingeniero|gerente|jefe|"
              r"responsable|comprador)\w*")
_SELF_INTRO_RE = re.compile(
    rf"\b(?:soy|somos)\s+(?:(?:el|la|los|las|un|una)\s+)?{_SELF_ROLE}"
    # "Asesor de compras de Telcel aquí", "les escribe la encargada de compras"
    rf"|^\W*{_SELF_ROLE}\s+de\s+[a-z0-9ñ ]{{1,40}}?\s+aqui\b"
    rf"|\b(?:les|le|te)\s+(?:escribe|saluda|habla)\s+(?:el|la)\s+{_SELF_ROLE}")


def _human_matches(text: str) -> list[tuple[re.Match[str], bool]]:
    """Peticiones de persona en el mensaje, cada una con si está negada ('no quiero hablar con un asesor')."""
    raw = _PAST_CONTACT_3P_RE.sub("estuvo", text or "")
    t = _PAST_CONTACT_YA_RE.sub("ya estuvo", norm(_PAST_CONTACT_RE.sub("estuve", raw)))
    out: list[tuple[re.Match[str], bool]] = []
    for m in _HUMAN_PHRASE_RE.finditer(raw):
        out.append((m, _negated_before(raw, m.start(), True)))
    for m in _HUMAN_GENERAL_RE.finditer(t):
        out.append((m, _negated_before(t, m.start(), False)))
    for m in _CONTACT_PENDING_RE.finditer(t):
        out.append((m, False))
    for m in _HUMAN_BARE_RE.finditer(t):
        # Ronda 5: "Gracias asesor", "Ok, gracias asesor": un agradecimiento que llama "asesor" al bot, no una petición
        if _THANKS_RE.search(m.group("lead")) and not _PLEASE_RE.search(m.group(0)):
            continue
        out.append((m, _negated(t[:m.start()])))
    for m in _HUMAN_EXTRA_RE.finditer(t):
        # Ronda 7: 'No quiero hablar con un bot ni con un asesor' rechaza también a la persona
        out.append((m, _negated(t[:m.start()]) or bool(m.group("bot") and _NOR_PERSON_RE.match(t, m.end()))))
    return out


# Ronda 7: 'ni con un asesor', 'tampoco con vendedores' justo después del rechazo al bot.
# Ronda 8 (r7v-int-07): 'ni con nadie más que un asesor', 'ni con nadie que no sea un asesor', 'ni con nadie más, solo un
# asesor' exceptúan a la persona: no la rechazan. 'nadie' no puede ser una palabra intermedia: es el destinatario.
_NOR_PERSON_RE = re.compile(r"\s*+,?\s*+(?:y\s+)?(?:ni|tampoco)\b(?:\s++(?!(?:pero|sino|nadie)\b)\w++){0,4}?\s++"
                            r"(?:asesor\w*|vendedor\w*|ejecutiv\w*|persona\w*|human\w*|agente\w*|gente|"
                            r"nadie\b(?!(?:\s++mas)?\s*+,?\s*+(?:que|excepto|salvo|sino|fuera\s+de|aparte\s+de|"
                            r"solo|solamente|unicamente|nada\s+mas)\b))\b")
# Ronda 7: pide en el mismo mensaje que alguien lo atienda ('Su vendedor me pasó este número, ¿quién me atiende?', 'Un
# contacto me pasó este número, necesito que alguien me ayude', '¿hay alguien con quien pueda ver lo de unas OLT?'):
# contar cómo llegó, un contacto pasado o presentarse ya no descartan la petición (decide el modelo).
# Ronda 8 (r7v-int-08): pedir un dato ('¿Alguien me puede decir cuánto tardan?', '¿me ayudan a saber el horario?') no
# pide una persona: va a la FAQ. Y el indicativo con sujeto ('ella me atiende', 'él me ayuda con la cotización', 'mi
# ejecutivo me ayuda') cuenta quién lo atiende: solo pide si abre la cláusula ('¿Me ayudan?', 'Hola, me atienden?').
_INFO_ASK = (r"(?:puede|pueden|podria|podrian|pueda|puedan)\s+(?:decir|confirmar|informar|explicar|indicar|compartir|"
             r"pasar|dar)\b")
_HELP_REQUEST_RE = re.compile(
    rf"\bquien\s+(?:me|nos)\s+(?:atiende|atienda|ayuda|ayude|orienta|oriente|(?!{_INFO_ASK})(?:puede|podria))\b"
    r"|\bcon\s+quien\s+(?:puedo|podemos|podria|debo|hablo|trato|veo)\b"
    rf"|\balguien\s+(?:(?:que\s+)?(?:me|nos)\b(?!\s+{_INFO_ASK})|con\s+quien\b)"
    r"|(?<!\bno\s)\b(?:necesito|necesitamos|quisiera|quiero|queremos|ocupo|ocupamos)\s+que\s+(?:alguien\b|(?:me|nos)\s+"
    r"(?:ayud|atiend|orient|contact|llam|marqu|habl)\w*|(?:un|una)\s+(?:asesor|persona|vendedor|ejecutiv)\w*)"
    r"|(?<!\bque\s)\b(?:me|nos)\s+(?:atienda|atiendan|ayuden|ayude|orienten|oriente)\b"
    r"|(?:^|[,.;:!?¿¡]\s*+|\b(?:y|pero|oye|oigan|oiga|hola|buenas|porfa|favor|si|ustedes|disculpe|disculpa|perdon)\s+)"
    r"(?:me|nos)\s+(?:atienden|atiende|ayudan|ayuda|orientan|orienta)\b"
    r"(?!\s+a\s+(?:saber|conocer|entender|resolver|confirmar|ver\s+(?:el|la|los|las|cual|cuanto|que|si|donde))\b)")


def asks_for_human(text: str) -> bool:
    """¿El mensaje pide hablar con una persona? Frases concretas o la regla general (verbo de contacto + destinatario,
    o *asesor* al inicio), sin negación ('No me contacten' es una baja, no una petición) y sin ser una baja."""
    if is_opt_out(text):
        return False
    return any(not neg for _, neg in _human_matches(text))


def declines_human(text: str) -> bool:
    """¿El mensaje menciona a una persona solo para rechazarla ('no quiero hablar con un asesor', 'no me llamen')? Si
    es así, aunque el modelo marque wants_human, no se pasa a asesor."""
    if is_opt_out(text):
        return True
    found = _human_matches(text)
    if not found and _DECLINE_EXTRA_RE.search(norm(text)):
        return True  # "sin asesor porfa", "sin que me llamen"
    return bool(found) and all(neg for _, neg in found)


def human_request_vetoed(text: str) -> bool:
    """¿Las reglas descartan que el mensaje pida una persona, aunque el modelo marque wants_human? Sí si la rechaza
    ('No quiero hablar con un asesor', 'sin asesor porfa'), si solo cuenta un contacto que ya pasó ('Hablé con un
    asesor la semana pasada', 'Ya me contactó un asesor, gracias') o si el prospecto se presenta ('soy la persona
    encargada de compras'), siempre que no haya además una petición clara. En los demás casos decide el modelo: puede
    entender peticiones que las reglas no cubren."""
    if declines_human(text):
        return True
    if any(not neg for _, neg in _human_matches(text)):
        return False
    raw = text or ""
    if _ASK_AGAIN_RE.search(norm(raw)) or _HELP_REQUEST_RE.search(norm(raw)):  # ronda 7: _HELP_REQUEST_RE
        return False
    return bool(_PAST_CONTACT_RE.search(raw) or _PAST_CONTACT_3P_RE.search(raw)
                or _PAST_CONTACT_YA_RE.search(norm(raw)) or _SELF_INTRO_RE.search(norm(raw))
                or _REFERRAL_RE.search(norm(raw)))


# Ronda 6: una persona de otra empresa (o de RAM) lo refirió ('Mi asesor de Huawei me recomendó con ustedes', 'Un
# asesor de ustedes me pasó este número', 'El asesor me dijo que les escribiera'): cuenta cómo llegó, no pide una
# persona. Verbos en pretérito (sin acento tras normalizar: 'pasó' -> 'paso'; 'me pasa' sería presente).
_REFERRAL_WHO = r"(?:asesor(?:a)?|vendedor(?:a)?|ejecutiv[oa]|agente|representante|contacto|proveedor)"
_REFERRAL_VERB = (r"(?:recomend(?:o|aron)|paso|pasaron|dio|dieron|dijo|dijeron|comento|comentaron|refirio|refirieron|"
                  r"sugirio|sugirieron|mando|mandaron|envio|enviaron|compartio|compartieron)")
_REFERRAL_RE = re.compile(
    rf"\b(?:mi|un|una|el|la|su|nuestro|nuestra)\s+{_REFERRAL_WHO}\b(?:\s++\w++){{0,5}}?\s+(?:me|nos)\s+"
    rf"(?:(?:lo|la|los|las)\s+)?{_REFERRAL_VERB}\b"
    rf"|\b(?:me|nos)\s+(?:(?:lo|la|los|las)\s+)?{_REFERRAL_VERB}\s+(?:(?:mi|un|una|el|la|su)\s+)?{_REFERRAL_WHO}\b")


# Ronda 5: acuses, saludos y agradecimientos que pueden acompañar al sustantivo suelto sin pedir nada ("Ok asesor,
# gracias", "Sí, asesor", "Hola, asesor").
_ACK_WORD_RE = re.compile(r"\b(?:ok(?:ey|ay|ok)*|okay|oki|va|vale|sale|si|sip|claro|bueno|pues|entonces|oye|oiga|hola|"
                          r"holi|que\s+tal|buen[oa]s?|buen\s+dia|perfecto|listo|de\s+acuerdo|entendido|enterado|"
                          r"gracias|mejor|siempre)\b")
# Palabras de una petición hecha solo con el sustantivo, sus artículos y cortesías ("un asesor de ventas por favor",
# "Ok asesor, gracias"); cualquier otra palabra en la coincidencia es un verbo o un dato ("quiero hablar con…").
_BARE_REQUEST_WORDS = frozenset("""
    un una al con el la a asesor asesora asesoria asesores humano humana persona real ejecutivo ejecutiva agente
    vendedor vendedora representante de ventas atencion personal personalizada por favor fa porfa porfavor porfis porfi
    plis please pls x xfa xfavor ok okey okay oki va vale sale si sip claro bueno pues entonces oye oiga hola holi que
    tal buen buena buenas buenos dia dias tardes noches perfecto listo acuerdo entendido enterado gracias muchas mil
    mejor siempre area departamento depto comercial""".split())  # ronda 6: 'Ok, área comercial'


def courtesy_human_request(text: str) -> bool:
    """Ronda 5: ¿la petición de persona es solo el sustantivo entre acuses, saludos o agradecimientos, sin 'por favor'
    ni un verbo ('Ok asesor, gracias', 'Sí, asesor', 'asesor gracias', 'Hola, asesor')? Puede pedir una persona o solo
    hablarle al bot; con una baja vigente no basta para levantarla. 'Asesor', '*asesor*', 'asesor por favor', 'Asesor
    urgente', 'Ok, quiero hablar con un asesor' o 'pásame con un asesor' sí son peticiones inequívocas."""
    t = norm(text)
    if not _ACK_WORD_RE.search(t) or _PLEASE_RE.search(t):
        return False
    return not any(not neg and set(re.findall(r"[a-z]+", norm(m.group(0)))) - _BARE_REQUEST_WORDS
                   for m, neg in _human_matches(text))


class _HumanRequest:
    """HUMAN_RE: misma interfaz que un patrón compilado (`HUMAN_RE.search(texto)`, verdadero si el mensaje pide una
    persona), para que el filtro de entrada, el límite por contacto y el flujo usen la misma regla, con la negación y
    la baja ya resueltas."""
    pattern = _HUMAN_PHRASE_RE.pattern

    def search(self, text: str) -> re.Match[str] | None:
        if not text or is_opt_out(text):
            return None
        return next((m for m, neg in _human_matches(text) if not neg), None)


HUMAN_RE = _HumanRequest()
GREETING_RE = re.compile(r"^\s*(hola|buen[oa]s|buen\s+d[ií]a|qu[eé]\s+tal|saludos|hi)\b", re.I)
LOS_ALARM_RE = re.compile(r"\bLOS\b")  # alarma LOS (pérdida de señal) en mayúsculas; "los" en minúsculas es artículo
QUESTION_MARK_RE = re.compile(r"[?¿]")
MODEL_LIKE_RE = re.compile(r"(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{3,}")
# Número con un multiplicador o una unidad pegados: '2mil', '10mil', '3millones', '50pzs', '100uds', '2k'. Ronda 6:
# también '40u', un rango o un compuesto de cantidades ('2-3mil', '1k-2k', '3mil500'), 'aprox' pegado ('200aprox') y un
# ordinal ('2da', '1era', '3ro').
_NUMBER_TOKEN_RE = re.compile(r"\d+(?:mil|miles|millar(?:es)?|millon(?:es)?|k|pzs?|pzas?|pcs|uds?|unids?|u)"
                              r"|\d+(?:mil|k)?-\d+(?:mil|miles|k)|\d+mil\d{1,3}|\d+aprox(?:imadamente|imado)?"
                              r"|\d{1,2}(?:ra|era|er|da|do|ro|ta|to|va|vo|na|no|ma|mo)"
                              r"|\d{1,3}x\d{1,4}")  # Ronda 7 (README-05): '3x50', 3 grupos de 50
_NUMBER_WORDS_RE = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))

# ------------------------------------------------------------------------------------------- intención del mensaje
# En los bucles de muletillas ('no, no, ay, perdón, son 30'), `\s*+` y `[,.!]*+` son posesivos: el separador entre dos
# palabras se lee de una sola forma. Con `\s*,?\s*` cada espacio se podía repartir de dos maneras y un mensaje de 70
# caracteres ('no no no … x') tardaba segundos con el proceso entero detenido.
# Cancelar: solo si el mensaje entero es una orden de cancelar. "Ya no encienden" o "ya no dan señal" son síntomas.
_CANCEL_OBJECT = (r"(?:\s+(?:la|mi|el|esta|este|todo|eso|lo|nuestra|nuestro|esa|ese|las|los|mis))?"
                  r"(?:\s+(?:solicitud|cotizacion|pedido|tramite|proceso|registro|peticion|orden|servicio|reparacion|"
                  r"presupuesto))?"
                  r"(?:\s+(?:con\s+)?(?:el\s+)?(?:folio\s+)?(?:ram\s*-?\s*\d{1,6}))?")
_CANCEL_CLAUSE = (
    # Ronda 8 (r7v-readme-03): también 'ya' y 'oigan' delante ('Ya paren la cotización', 'Oigan paren la cotización')
    r"(?:(?:por\s+favor|porfa|mejor|oye|oigan|oiga|disculpa|ok|bueno|sabes\s+que|sabe\s+que|pues|ya)\s+)*"
    r"(?:cancel(?:a|ar|en|o|ala|alo|ame|enla|enlo|ar\s+(?:la|mi|el)|emos)?" + _CANCEL_OBJECT +
    r"|(?:quiero|quisiera|queremos|quisieramos|necesito|necesitamos|deseo|deseamos|me\s+gustaria|favor\s+de|"
    r"(?:me\s+)?(?:puedes|puede|pueden|podrias|podrian)|vengo\s+a)\s+(?:cancelar(?:la|lo)?|dar\s+de\s+baja)" + _CANCEL_OBJECT +
    r"|(?:den|da|de|dar|denme)\s+de\s+baja" + _CANCEL_OBJECT +
    r"|ya\s+no\s+(?:me\s+interesa|nos\s+interesa|quiero|queremos|necesito|necesitamos|lo\s+necesito|la\s+necesito|"
    r"la\s+necesitamos|lo\s+necesitamos|es\s+necesari[oa]|hace\s+falta|gracias)"
    r"|ya\s+no\s+(?:lo|la|los|las)\s+(?:necesito|necesitamos|ocupo|ocupamos|requiero|requerimos|quiero|queremos)"
    r"(?:\s+(?:la|el|mi|las|los|nuestra)?\s*(?:cotizacion|servicio|reparacion|solicitud|presupuesto))?"
    r"|ya\s+no\s+(?:necesito|necesitamos|ocupo|ocupamos|requiero|requerimos|quiero|queremos)\s+"
    r"(?:la|el|mi|las|los|nuestra|nuestro|esa|ese)?\s*(?:cotizacion|servicio|reparacion|solicitud|presupuesto)"
    # ronda 3: "anula mi solicitud", "descarten la solicitud", "ya no me interesa la cotización", "siempre no",
    # "por ahora no", "mejor lo dejamos así", "ya no va", "ya no se necesita", "ya no las vamos a mandar"
    r"|(?:anul|descart)(?:a|ar|en|o|ala|alo|enla|enlo|emos)" + _CANCEL_OBJECT +
    r"|(?:ya\s+no\s+|no\s+)(?:me|nos)\s+interesan?" + _CANCEL_OBJECT +
    r"|siempre\s+no(?:\s+(?:va|la\s+quiero|lo\s+quiero|las\s+quiero|los\s+quiero))?" + _CANCEL_OBJECT +
    r"|(?:por\s+(?:ahora|el\s+momento)|de\s+momento|por\s+lo\s+pronto)\s+no"
    r"|(?:mejor\s+)?(?:lo|la)\s+dejamos\s+(?:asi|ahi|para\s+(?:despues|luego|otra\s+ocasion|otro\s+momento)|pendiente)"
    r"|ya\s+no\s+va|ya\s+no\s+se\s+(?:necesita|necesitan|ocupa|ocupan|requiere|requieren)"
    r"|ya\s+no\s+(?:(?:las|los|lo|la)\s+)?(?:vamos|voy)\s+a\s+(?:mandar|enviar|llevar|reparar|cotizar)(?:\s+nada)?"
    r"|no\s+me\s+interesa|no\s+nos\s+interesa|olvid(?:a|e|en)lo|no\s+gracias|mejor\s+no|det(?:en|ente|enlo|ener|engan)"
    # Ronda 7: detener la solicitud o la cotización ('Detengan la cotización', 'Paren la cotización', 'Suspendan mi
    # solicitud'); con el objeto, que la vuelve explícita. 'Paren' solo no basta.
    # Ronda 8 (r7v-readme-03): también en infinitivo tras 'favor de', 'quiero' o 'pueden' ('Favor de detener la
    # cotización', 'Quiero suspender mi solicitud')
    r"|(?:(?:favor\s+de|quiero|quisiera|queremos|necesito|necesitamos|(?:me\s+)?(?:puedes|puede|pueden|podrias|podrian))"
    r"\s+(?:detener|parar|suspender|frenar)|detengan|detenga|deten|paren|pare|frenen|frene|suspendan|suspenda)\s+"
    r"(?:la|el|mi|esta|este|nuestra|nuestro|"
    r"esa|ese|todo\s+el|toda\s+la)\s+(?:solicitud|cotizacion|pedido|tramite|proceso|servicio|reparacion|presupuesto|"
    r"orden)"
    r"|alto|stop|basta|ya\s+no)"
    r"(?:\s+(?:por\s+favor|porfa|gracias|plis))*")
_CANCEL_CLAUSE_RE = re.compile(rf"^{_CANCEL_CLAUSE}$")
# "No" y "sí" sueltos acompañan a una orden ("No, ya no la quiero", "Sí, cancélala"); solos no cancelan nada.
_POLITE_CLAUSE_RE = re.compile(r"^(?:por\s+favor|porfa|gracias|muchas\s+gracias|ok|okay|disculpa|perdon|lo\s+siento|"
                               r"saludos|bye|hasta\s+luego|bonito\s+dia|buen\s+dia|no|si|"
                               r"oye|oigan|oiga)$")  # ronda 8 (r7v-readme-03): 'Oigan, paren la cotización'
# Motivo de la cancelación ("ya conseguimos quien las repare", "ya lo resolvimos"): solo acompaña a una orden de
# cancelar; por sí solo no cancela nada.
_CANCEL_REASON_RE = re.compile(
    r"^(?:ya\s+(?:lo\s+|la\s+|los\s+|las\s+|se\s+|nos\s+)?(?:resolvi\w*|solucion\w*|arregl\w*|repar\w*|consegu\w*|"
    r"encontr\w*|compr\w*|cambi\w*|vend\w*|tir\w*|tenemos\s+quien|hay\s+quien|mand(?:amos|e)\b|llev(?:amos|e)\b|"
    r"envi(?:amos|e)\b)"
    r"|(?:encontramos|conseguimos|tenemos)\s+(?:otro|otra|quien)"
    r"|ya\s+no\s+(?:hace\s+falta|aplica|es\s+necesari[oa])|por\s+(?:ahora|el\s+momento)(?:\s+no)?|de\s+momento(?:\s+no)?)")
# Con una solicitud ya registrada, solo cancela una orden explícita sobre la solicitud: el verbo cancelar, anular,
# descartar o dar de baja; la solicitud o la cotización como objeto ("ya no me interesa la cotización"); un pronombre
# que la retoma ("ya no la necesito", "ya no las ocupo"), o una negativa con su motivo ("no gracias, ya lo
# resolvimos"). "No gracias", "mejor no", "ya no" o "siempre no" solos son ambiguos: pueden rechazar la oferta de
# cotizar otro lote.
_EXPLICIT_CANCEL_RE = re.compile(
    r"\b(?:cancel\w*|anul\w*|descart\w*|baja)\b"
    r"|\b(?:solicitud|cotizacion|pedido|tramite|proceso|registro|peticion|orden|servicio|reparacion|presupuesto|folio|"
    r"ram\s*-?\s*\d+)\b"
    r"|\bya\s+no\s+(?:lo|la|los|las)\s+\w+")
# Retractarse de una cancelación: "no quería cancelar", "no la canceles", "sí, sigue", "siempre sí", "reactívala".
_RETRACT_RE = re.compile(
    r"\bno\s+(?:(?:queria|quise|quiero|queriamos|queremos|pretendia|era|es)\s+(?:para\s+)?)?"
    r"(?:(?:me\s+)?(?:la|lo|las|los)\s+)?cancel\w*"
    r"|\bs[ií]\s*,?\s*(?:la|lo|las|los)\s+(?:quiero|queremos|necesito|necesitamos|ocupo|ocupamos)\b"
    r"|\bsiempre\s+si\b|\breactiv\w*|\bretom(?:ar|emos|a|en|ala|enla)\b"
    r"|\b(?:que\s+)?(?:siga|sigue)\s+(?:activa|vigente|en\s+pie|adelante|en\s+proceso)\b"
    r"|^(?:(?:si|si\s+por\s+favor|mejor)\s*+,?\s*+)+(?:que\s+)?sig(?:a|ue)\b"
    r"|^(?:(?:no|ups|perdon|uy|ay|ah)\s*+,?\s*+)*(?:me\s+equivoque|fue\s+(?:un\s+)?error|fue\s+sin\s+querer|"
    r"no\s+era\s+eso)"
    r"[\s.!]*$")
# Ronda 4: retractaciones que _RETRACT_RE no cubre ("Quiero retomarla", "Mejor sí", "sí quiero seguir", "perdón, sí
# sigue", "Oye no, sí la vamos a mandar", "No, perdón, sí quiero la cotización", "no espera, me equivoqué").
_RETRACT_MORE_RE = re.compile(
    r"\bretom\w*"
    r"|^(?:mejor|siempre)\s+si[\s.!]*$"
    r"|\bsi\s*,?\s*(?:que\s+)?sig(?:a|ue)\b"
    r"|\bsi\s+(?:quiero|queremos)\s+(?:seguir|continuar|la\s+cotizacion|el\s+servicio|la\s+solicitud)\b"
    r"|\bsi\s*,?\s*(?:la|lo|las|los)\s+(?:vamos|voy|van)\s+a\s+(?:mandar|enviar|llevar|reparar|cotizar)\b"
    r"|^(?:(?:no|ups|perdon|uy|ay|ah|oye|espera|esperame|perate|aguanta)\b[\s,.!]*+)*+"
    r"(?:me\s+equivoque|fue\s+(?:un\s+)?error|fue\s+sin\s+querer)\b")
# La solicitud debe seguir cancelada: "Sí, que siga cancelada", "sí, sigue así", "que siga sin activar".
_KEEP_CANCELLED_RE = re.compile(r"\bsig(?:a|ue)\s+(?:(?:asi|igual|como\s+esta)\b|cancelad|sin\s+activ|de\s+baja|"
                                r"dad[ao]\s+de\s+baja|inactiv|suspendid)"
                                # "No, no fue error": la doble negación no deja duda
                                r"|^no\b[\s,.!]*+no\s+(?:fue\s+(?:un\s+)?error|fue\s+sin\s+querer|me\s+equivoque|"
                                r"me\s+confundi)\b")
# Retractación dudosa: "no" justo antes de "me equivoqué" o "fue (un) error". Sin la coma, la negativa ("No fue error",
# "no me equivoqué") y la retractación ("No, fue un error") se escriben igual: se pregunta antes de reactivar.
_RETRACT_DOUBT_RE = re.compile(r"\bno\b[\s,.!]*+(?:me\s+equivoque|fue\s+(?:un\s+)?error|fue\s+sin\s+querer|"
                               r"me\s+confundi)\b")
# Negación en la misma cláusula, antes de la palabra que reactivaría ("No la reactiven", "no quiero reactivarla").
_RETRACT_NEG_RE = re.compile(r"\b(?:no|ni|nunca|tampoco|sin)\b(?:\s+\S+){0,3}\s*$")
# Respuesta afirmativa a "¿Quieres reactivar tu solicitud?".
_YES_REACTIVATE_RE = re.compile(
    r"^(?:si|sip|simon|claro|correcto|exacto|asi\s+es|afirmativo|confirmo|de\s+acuerdo|por\s+favor|reactiva\w*)\b"
    r"(?:[\s,.!]*+(?:si|claro|por\s+favor|porfa|gracias|adelante|confirmo|reactiva\w*|hazlo)\b)*+[\s.!]*+$")
# Otro lote, no la solicitud cancelada ("sí quiero la cotización de otro lote").
_NEW_LOT_HINT_RE = re.compile(r"\b(?:otro|nuevo)\s+lote\b|\botra\s+(?:cotizacion|solicitud)\b|\bcotizar\s+otr[oa]s?\b")
# Ronda 4: cancelación probable que no es una orden explícita ("Ya no la vamos a necesitar", "Al final no las vamos a
# reparar", "Gracias pero ya no", "Ya conseguimos quien las repare"). Con una solicitud registrada se pregunta si la
# cancela; nunca se le responde que un asesor lo contactará. "Ya no mandan señal" (la falla) no cuenta: el verbo va en
# primera persona o en infinitivo.
_SOLVED = (r"(?:resolvimos|resolvi|resolvio|resolvieron|solucionamos|solucione|soluciono|solucionaron|arreglamos|"
           r"arregle|arreglo|arreglaron|reparamos|repare|reparo|repararon|quedo\s+resuelto|esta\s+resuelto)")
# Ronda 8 (r7v-int-05): despedidas y agradecimientos que pueden cerrar 'Ya lo resolvimos…' sin pedir nada más.
_CLOSING = (r"(?:(?:(?:muchas|mil)\s+)?gracias(?:\s+(?:de\s+todos\s+modos|de\s+todas\s+(?:formas|maneras)|igual|"
            r"igualmente|por\s+(?:todo|(?:su|tu|la)\s+(?:atencion|ayuda|tiempo|apoyo|paciencia)|el\s+apoyo|"
            r"atender(?:nos|me)?)))?"
            # Ronda 8 (integración, r7v-int-01): también la disculpa sola ('Ya lo resolvimos, perdón').
            r"|(?:disculpen|disculpe|disculpa|perdon(?:\s+por)?)(?:\s+(?:las|la)\s+molestias?)?|una\s+disculpa|"
            r"(?:mil|muchas)\s+disculpas|saludos|"
            r"bonito\s+dia|buen\s+dia|que\s+tengan?\s+(?:buen|bonito|excelente)\s+dia|hasta\s+luego|bye|"
            r"de\s+todos\s+modos|de\s+todas\s+(?:formas|maneras)|igual(?:mente)?)\b")
_MAYBE_CANCEL_RE = re.compile(
    r"\b(?:ya\s+no|al\s+final\s+no|siempre\s+no|mejor\s+no|creo\s+que\s+(?:ya\s+)?no)\s+"
    r"(?:(?:lo|la|los|las|se|nos)\s+)?(?:(?:vamos|van|voy)\s+a\s+)?"
    r"(?:(?:necesit|ocup|mand|envi|llev|repar|cotiz)(?:ar|amos|o)|requer(?:ir|imos))\b"
    r"|\bya\s+(?:conseguimos|encontramos|tenemos|hay)\s+(?:quien|otr[oa]|proveedor)\b"
    r"|^(?:(?:muchas\s+)?gracias\s*,?\s*)?pero\s+ya\s+no\b"
    # Ronda 6: 'Ya no quiero nada', 'Ya no siga con la cotización', 'Ya no hay que cotizar nada' y el problema ya
    # resuelto ('Ya lo resolvimos', 'Ya las reparó otro'); 'Déjenlo así' va aparte (_LEAVE_AS_IS_RE)
    r"|\bya\s+no\s+(?:quiero|queremos|necesito|necesitamos|ocupo|ocupamos|requiero)\s+nada\b"
    r"(?!\s+(?:mas|extra|adicional|aparte|salvo|excepto|sino|que|de|del)\b)"  # 'Ya no quiero nada más, gracias'
    # Ronda 7: también sin 'ya' y con 'le' ('No sigan con la cotización', 'Ya no le sigan con la cotización', 'No
    # continúen con la cotización, por favor') y 'no le muevan a la cotización', que también puede pedir que no la
    # cambien: se pregunta.
    # Ronda 8 (r7v-int-04): también de tú ('No sigas con la cotización'), con querer, desear o ir a ('Ya no quiero
    # continuar con la cotización', 'Ya no vamos a seguir con la cotización') y con 'eso' ('No sigan con eso').
    r"|\b(?:ya\s+)?no\s+(?:le\s+)?(?:(?:quiero|queremos|quisiera|quisieramos|deseo|deseamos|necesito|necesitamos|"
    r"(?:vamos|voy)\s+a|pensamos|pienso|podemos|puedo)\s+)?(?:siga|sigan|sigas|continue|continuen|continues|seguir|"
    r"continuar|sigamos|continuemos)\s+con\s+(?:(?:(?:la|el|mi|nuestra|nuestro|esa|ese)\s+)?(?:cotizacion|solicitud|"
    r"tramite|proceso|pedido|servicio|reparacion)|eso|esto)\b"
    r"|\b(?:ya\s+)?no\s+le\s+(?:muevan|mueva|muevas)\s+(?:a|con)\s+(?:(?:la|el|mi|nuestra|nuestro|esa|ese)\s+)?"
    r"(?:cotizacion|solicitud|tramite|proceso|pedido|servicio|reparacion)\b"
    # Ronda 7: 'No le sigan', 'Ya no le sigan' solos (con cortesías): sin el objeto, solo si es todo el mensaje.
    # Ronda 8 (r7v-int-04): también con el pronombre de la solicitud ('Ya no la sigan') e ir a ('Ya no le vamos a
    # seguir').
    r"|^(?:(?:ok|bueno|pues|mejor|oigan|oiga)\b[\s,.]*+)*+(?:ya\s+)?no\s+(?:(?:le|la|lo|las|los)\s+)?(?:sigan|siga|"
    r"sigas|continuen|continue|continues|muevan|mueva|(?:vamos|voy)\s+a\s+(?:seguir|continuar))"
    r"(?:[\s,.!]*+(?:por\s+favor|porfa|gracias|muchas\s+gracias|ya|mejor))*+[\s,.!]*+$"
    # Ronda 7: 'Ya no hay que cotizar nada' retira la solicitud; 'Ya no hay que revisar las que encienden, solo las 20
    # que no' la acota. Solo con 'nada' o un objeto corto al final del mensaje.
    r"|\bya\s+no\s+hay\s+(?:que|nada\s+que)\s+(?:cotizar|reparar|mandar|enviar|revisar)(?:\s+(?:nada|(?:las|los|esas|"
    r"esos|estas|estos|el|la|mis|nuestras|nuestros)\s+\w++))?(?:[\s,.!]*+(?:ya|gracias|muchas\s+gracias|entonces|"
    r"al\s+final|por\s+ahora))*+[\s,.!]*+$"
    # Sin pronombre, el verbo cierra el mensaje: 'Ya reparamos más de diez mil tarjetas' no retira nada. Ronda 7: con
    # pronombre, igual ('Ya lo arreglamos con el área de compras, adelante con la cotización', 'Ya se reparó una, las
    # otras 19 siguen sin encender' y 'Ya lo resolví, ya encontré la dirección' no retiran nada).
    # Ronda 8 (r7v-int-05): la cola admite una despedida ('…, gracias de todos modos', '…, disculpen las molestias',
    # '…, gracias por todo'), quién lo resolvió ('Ya las reparó otro proveedor') y la causa ('Ya se solucionó, era la
    # fuente'); una cláusula que sigue adelante ('…, adelante con la cotización') sigue sin contar.
    rf"|^(?:(?:no|pues|bueno|oye|ah|ok|gracias)\b[\s,.]*+)*+ya\s+(?:(?:lo|la|los|las|se|nos)\s+)?{_SOLVED}"
    r"(?:[\s,.!]++(?:nosotros|solos|aqui|aca|internamente|otr[oa]s?(?:\s+(?:proveedor|taller|tecnico|laboratorio|"
    r"empresa|persona))?|por\s+nuestra\s+cuenta|por\s+otro\s+lado|"
    r"en\s+otro\s+lado|de\s+otra\s+(?:forma|manera)|con\s+otr[oa]s?(?:\s+\w++)?|el\s+problema|la\s+falla|"
    rf"(?:era|fue)\s+(?:la|el|un|una)\s+\w++|{_CLOSING}))*+[\s.,!]*+$"
    # Ronda 7: los equipos ya se mandaron a otro lado ('Ya las mandamos a reparar con otro', 'Ya las llevamos a otro
    # taller'). 'Ya las mandamos' solo puede ser el envío a RAM: hace falta el 'otro'.
    r"|^(?:(?:no|pues|bueno|oye|ah|ok|gracias)\b[\s,.]*+)*+ya\s+(?:(?:lo|la|los|las)\s+)?(?:mandamos|llevamos|enviamos|"
    r"dimos|mande|lleve|envie|di)\s+(?:a\s+(?:reparar|revisar|arreglar)\s+)?(?:con|a)\s+otr[oa]s?(?:\s+(?:proveedor|"
    rf"taller|laboratorio|tecnico|lado|empresa|persona|lugar|parte|sitio))?(?:[\s,.!]*+{_CLOSING})*+"
    r"[\s,.!]*+$")
# Ronda 6: 'Déjenlo así', 'Mejor déjenlo ahí': puede retirar la solicitud o dejarla como quedó registrada. Se pregunta
# (maybe_cancel), salvo justo después de 'desde aquí no puedo modificarla', donde conserva la solicitud.
_LEAVE_AS_IS_RE = re.compile(
    # Ronda 7: también de usted ('Déjelo así'), con 'ya' ('Ya déjenlo así') y por ahora ('Déjenlo así de momento')
    r"^(?:(?:ok|bueno|pues|mejor|entonces|asi\s+que|ya)\b[\s,.]*+)*+(?:dejen|dejenlo|dejenla|dejenlos|dejenlas|dejalo|"
    r"dejala|dejalos|dejalas|dejelo|dejela|dejelos|dejelas)\s+(?:asi|ahi|por\s+la\s+paz|"
    r"para\s+(?:despues|luego|otra\s+ocasion|otro\s+momento))\b"
    # solo con cortesías después: 'Déjenlo así, pero llámenme' pide otra cosa
    r"(?:[\s,.!]*+(?:por\s+favor|porfa|gracias|muchas\s+gracias|mejor|entonces|asi|ya|por\s+ahora|por\s+el\s+momento|"
    r"por\s+lo\s+pronto|de\s+momento|mientras))*+[\s,.!]*+$")
# Ronda 7: respuesta a '¿Quieres cancelar tu solicitud?' que empieza con 'Déjenlo' o 'Déjala'. Sola o con 'así' y
# cortesías conserva la solicitud; con una orden de cancelar detrás ('Déjenlo, ya no la necesito', 'Déjenlo,
# cancélenla') la cancela; con otra cosa se vuelve a preguntar (leave_answer).
_LEAVE_HEAD_RE = re.compile(r"^(?:(?:ok|bueno|pues|mejor|ya)\b[\s,.]*+)*+(?:dejala|dejalo|dejalas|dejalos|dejenla|"
                            r"dejenlo|dejenlas|dejenlos|dejela|dejelo|dejelas|dejelos)\b[\s,.!]*+"
                            r"(?:(?:asi|ahi)\b[\s,.!]*+)?")
_LEAVE_KEEP_TAIL_RE = re.compile(
    r"^(?:(?:asi|ahi|como\s+esta|tal\s+(?:cual|como\s+esta)|activa|vigente|por\s+favor|porfa|gracias|muchas\s+gracias|"
    r"ok|sigue|que\s+siga|esta\s+bien|por\s+ahora|por\s+el\s+momento|de\s+momento|por\s+lo\s+pronto)\b[\s,.!]*+)*+$")
# Más formas de decir sí a "¿Quieres cancelar tu solicitud?": "si ya no", "exacto", "simón", "sí, así es, gracias".
_YES_CANCEL_MORE_RE = re.compile(
    r"^(?:si|sip|simon|exacto|asi\s+es|correcto|claro)\b"
    r"(?:[\s,.!]*+(?:si|ya\s+no(?:\s+(?:la|las|lo|los))?(?:\s+(?:quiero|queremos|necesito|necesitamos|ocupo|ocupamos|"
    r"me\s+interesa|nos\s+interesa))?|asi\s+es|exacto|correcto|por\s+favor|porfa|gracias|adelante|confirmo|cancel\w*|"
    r"hazlo|claro)\b)*+[\s.!]*+$")
# Respuestas a "¿Quieres cancelar tu solicitud?": sí (cancela) o no (sigue activa).
_YES_CANCEL_RE = re.compile(
    r"^(?:si|sip|asi\s+es|correcto|exacto|afirmativo|confirmo|efectivamente|por\s+favor|de\s+acuerdo)"
    r"(?:\s*+[,.!]*+\s*+(?:si|por\s+favor|porfa|gracias|adelante|confirmo|cancelala|cancelalo|cancelalas|cancelalos|"
    r"cancela|cancelar|hazlo))*[\s.!]*$")
_KEEP_REQUEST_RE = re.compile(
    # Ronda 6: 'déjenlo así' (de ustedes) ante '¿Quieres cancelar tu solicitud?' también la deja activa
    r"^(?:no|nop|nel|para\s+nada|claro\s+que\s+no|mejor\s+no|no\s+gracias|dejala|dejalo|dejalas|dejalos|dejenla|"
    r"dejenlo|dejenlas|dejenlos|(?:que\s+)?sig(?:a|ue)|asi\s+(?:esta|dejala|dejalo)|olvidalo)\b")
# Para compatibilidad: CANCEL_RE.search(texto) equivale a is_cancel() en mensajes de una sola frase.
CANCEL_RE = re.compile(rf"^\s*+[¡!]*+\s*+{_CANCEL_CLAUSE}\s*+[.!¡]*+\s*+$", re.I)

# Corrección explícita. "Perdón" o "disculpa" al inicio son cortesía: solo cuentan si les sigue algo que corrige
# ("perdón, son 30", "disculpa, me equivoqué"); una pregunta nunca es una corrección.
_QTY_WORD = rf"(?:\d|(?:{_NUMBER_WORDS_RE})\b)"
_CORRECTION_RE = re.compile(
    r"^\s*(?:correccion|corrijo|rectifico|error|fe\s+de\s+erratas|me\s+equivoque|me\s+confundi|en\s+realidad|mas\s+bien|"
    r"aclaro|una\s+correccion|quise\s+decir)\b"
    # "Perdón, es que estaba en junta" es una excusa, no una corrección
    r"|^\s*(?:perdon|perdona|perdone|disculpa|disculpe|una\s+disculpa)\b[\s,.:;!]*(?:me\s+equivoque|me\s+confundi|corrijo|"
    r"quise\s+decir|mas\s+bien|en\s+realidad|son|es(?!\s+que\b)|era|eran|no\s+son|no\s+es|la\s+cantidad|el\s+modelo|"
    r"la\s+marca|el\s+tipo|la\s+ciudad|la\s+falla|estamos|somos|\d)"
    r"|\b(?:me\s+equivoque|corrijo|rectifico|correccion|me\s+confundi|quise\s+decir|error\s+mio|"
    r"en\s+realidad\s+(?:son|es|eran|era|tenemos|estamos)|no\s+son\s+\S+\s*,?\s*(?:son|sino)|no\s+es\s+\S+\s*,?\s*(?:es|sino)|"
    r"no\s+eran\s+\S+\s*,?\s*(?:eran|son)|no\s+tengo\s+\S+\s*,?\s*(?:tengo|son|sino)|en\s+vez\s+de\s+\S+)"
    rf"|^\s*mejor\s+(?:son\s+|que\s+sean\s+)?{_QTY_WORD}"
    # interjección o "no" + la cantidad: "Ay perdón, son 30", "Uy no, son 30", "No, son 30", "Nel, son 30", "serían 30"
    r"|^\s*(?:(?:ay|uy|ups|ah|oh|nel|no|oye|este|perdon|disculpa)\b\s*+[,.!]*+\s*+)+(?:son|serian|seran|eran|es|era|"
    rf"tengo|tenemos|mejor)\s+(?:unos?\s+|unas\s+|como\s+)?{_QTY_WORD}"
    rf"|^\s*(?:serian|seran)\s+(?:unos?\s+|unas\s+|como\s+)?{_QTY_WORD}"
    # la disculpa al final: "Son treinta, perdón", "Son 30 en realidad", "Ah, son 30 perdón"
    rf"|^\s*(?:(?:ay|uy|ups|ah|oh)\b\s*+[,.!]*+\s*+)*(?:son|serian|eran|es|tengo|tenemos)\s+{_QTY_WORD}[^?]*"
    r"\b(?:perdon|disculpa|en\s+realidad|mas\s+bien)\s*[.!]*$")
# 'son 30 no 20', 'son F670L, no F660'. Ronda 7 (Q1-04): 'Son 30, no encienden' o 'Son 30. No sirven' describen la
# falla: el 'no' niega un verbo, no un valor viejo (is_correction lo revisa con SYMPTOM_HINTS).
_SON_NOT_RE = re.compile(r"\bson\s++\S+\s*+,?\s*+(no\s++(?!(?:sirven?|jalan?|dan?|tienen?|hay|se|les?|me|nos|lo|las?|"
                         r"los)\b)\S++)$")
# Ronda 4: correcciones que _CORRECTION_RE no cubre: el verbo en pasado ("Eran 30", "Fueron 30, me equivoqué"), "oops"
# al inicio ("oops son 30") y una muletilla al final de "son 30 no 20" ("son 30 no 20 jeje", "perdón son 30 no 20 eh").
_CORRECTION_MORE_RE = re.compile(
    r"^(?:(?:oops|ups|uy|ay|ah|oh|perdon|disculpa)\b[\s,.!]*+)*+(?:eran|fueron)\s+(?:unos?\s+|unas\s+|como\s+)?"
    rf"{_QTY_WORD}\w*+(?:\s+[a-z]+)?[\s,.!]*+(?:(?:me\s+equivoque|me\s+confundi|perdon|disculpa|jeje\w*|"
    r"en\s+realidad|creo)\b[\s,.!]*+)*$"
    r"|^(?:oops|ups)\b[\s,.!]*+(?:son|serian|seran|es|era|tengo|tenemos)\s+(?:unos?\s+|unas\s+|como\s+)?"
    rf"{_QTY_WORD}"
    r"|\bson\s+\d+\s*,?\s*no\s+\d+\s*,?\s*(?:jeje\w*|jaja\w*|eh|ok|va|gracias|perdon|disculpa)[\s.!]*$"
    # Ronda 6: 'Son 30, ups', 'Son 30, ya las conté bien', 'Eran 30, ya bien contadas': la interjección o el recuento al
    # final también corrigen.
    r"|^(?:son|eran|fueron|serian)\s+(?:unos?\s+|unas\s+|como\s+)?"
    rf"{_QTY_WORD}\w*+[\s,.!]*+(?:ups|oops|uy|ya\s+(?:las|los)\s+conte(?:\s+bien)?|(?:ya\s+)?bien\s+contad[oa]s|"
    r"(?:las|los)\s+conte\s+bien)\b[\s,.!]*+$")
# Muletillas y disculpas al final de una corrección de cantidad ("Son 30, me equivoqué", "Son 30 jeje perdón").
_TRAILING_APOLOGY_RE = re.compile(r"(?:[\s,.;:!-]*+(?:me\s+equivoque|me\s+confundi|perdon[ae]?|disculpa|disculpe|"
                                  r"una\s+disculpa|error\s+mio|jeje\w*|jaja\w*|eh|oops|ups|\buy|sorry|gracias|"
                                  # Ronda 6: el recuento al final ('Son 30, ya las conté bien')
                                  r"ya\s+(?:las|los)\s+conte(?:\s+bien)?|(?:ya\s+)?bien\s+contad[oa]s|"
                                  r"(?:las|los)\s+conte\s+bien))++"
                                  r"[\s,.;:!-]*+$")
# Un lote adicional ("Perdón, es que también tenemos 50 STB", "además hay unas OLT dañadas") no corrige el lote actual.
_ADDITIVE_RE = re.compile(r"\b(?:tambien|ademas|aparte|otr[oa]s|otro\s+lote|extra|igual\s+(?:tengo|tenemos|hay|traigo|"
                          r"traemos))\b|^\s*y\s+(?:\d|otr|unas?\b|unos\b)")
_EXPLICIT_CORRECTION_RE = re.compile(r"\b(?:corrijo|rectifico|correccion|me\s+equivoque|me\s+confundi|quise\s+decir|"
                                     r"error\s+mio)\b")
_CORRECTION_MARKERS_RE = re.compile(
    r"^(?:(?:perdon\w*|disculp\w*|una\s+disculpa|correccion|corrijo|rectifico|error(?:\s+mio)?|fe\s+de\s+erratas|"
    r"me\s+equivoque|me\s+confundi|quise\s+decir|mas\s+bien|mejor|en\s+realidad|aclaro|"
    r"la\s+cantidad\s+(?:es|son|seria)|cantidad|ay|uy|ups|ah|oh|nel|oye|este|no(?=\s*[,.!])|"
    r"son|es|eran|era|serian|seran|que\s+sean|sean|total|en\s+total)\b[\s,.:;!-]*)+")
_QTY_CORRECTION_WORDS = {
    "no", "son", "es", "eran", "era", "sino", "de", "aprox", "aproximadamente", "y", "pico", "como", "unos", "unas",
    "total", "en", "la", "el", "cantidad", "pzs", "pz", "pzas", "piezas", "pieza", "unidades", "unidad", "equipos",
    "equipo", "ont", "onts", "olt", "olts", "stb", "stbs", "onu", "onus", "decos", "deco", "tarjetas", "tarjeta",
    "decodificadores", "mas", "menos", "nada", "mas", "solo", "solamente", "perdon", "disculpa", "realidad", "bien",
    "vez", "tengo", "tenemos", "serian", "seran"}
_FILLER_PHRASES = (
    r"hola|holi|buen[oa]s(?:\s+(?:dias|tardes|noches))?|buen\s+dia|que\s+tal|saludos|gracias|muchas\s+gracias|mil\s+gracias|"
    r"gracias\s+por\s+(?:la\s+)?(?:info|informacion|atencion|su\s+tiempo|tu\s+tiempo)|ok(?:ok)*|okay|oki|okey|va|vale|"
    r"sale|"
    r"perfecto|excelente|genial|claro|si|no|ya|bien|muy\s+bien|de\s+acuerdo|entendido|enterado|listo|orale|ah|aja|"
    r"mmm+|hmm+|eh|este|pues|bueno|ahorita|ahorita\s+(?:te|le)\s+(?:digo|confirmo|aviso|paso)|al\s+rato|luego|"
    r"despues|no\s+se|no\s+lo\s+se|no\s+estoy\s+segur[oa]|no\s+tengo\s+idea|ni\s+idea|creo\s+que\s+no|creo\s+que\s+si|"
    r"dejame\s+(?:ver|checar|revisar|preguntar)|deja\s+(?:checo|reviso|veo|pregunto)|lo\s+checo|lo\s+reviso|"
    r"un\s+momento|un\s+segundo|espera|esperame|permiteme|(?:j[aeiu]+)+|nada|ninguno|ninguna|tal\s+vez|quiza|"
    r"a\s+ver|por\s+favor|porfa|"
    r"(?:perdon|perdona|perdone|disculpa|disculpe|disculpen|una\s+disculpa|(?:perdon|disculpa)\s+por"
    r"(?!\s+(?:la|el|mi|tanta)\s+(?:tardanza|demora|retraso)))"
    r"(?:\s+(?:por\s+)?(?:la|el|mi|tanta)\s+(?:tardanza|demora|retraso))?|"
    r"(?:ahora\s+|todavia\s+)?(?:estoy|ando|estamos|andamos)\s+(?:en\s+(?:una\s+)?(?:junta|reunion|camino)|"
    r"manejando|ocupad[oa]s?|trabajando|en\s+la\s+calle)|"
    r"(?:ahi\s+te\s+(?:van|mando|envio)|te\s+(?:mando|envio|paso)|mira|checa|revisa)\s+(?:unas\s+|las\s+|estas\s+)?fotos?")
# Cada frase termina en \b y la separa un solo bloque de espacios o signos: sin eso, "jajaja…" u "ok ok ok…" largos
# hacían que el motor de expresiones probara un número exponencial de particiones (21 s con 25 "ok"). Además, ninguna
# frase puede ser otras dos seguidas: 'ahorita' + 'estoy manejando' ya cubre 'ahorita estoy manejando', y 'perdón por
# la tardanza' se lee solo como 'perdón' + 'por la tardanza'. Con dos lecturas por frase, 20 repeticiones tardaban 3 s.
_FILLER_RE = re.compile(rf"^\s*(?:(?:{_FILLER_PHRASES})\b[\s,.!¡?¿]*)+$")
# Acuses y saludos ("sí", "ok", "gracias", "buenas tardes"): no intentan dar un dato, así que no cuentan como un intento
# fallido (a diferencia de "no sé" o "ni idea").
_ACK_RE = re.compile(
    r"^\s*(?:(?:si|ok(?:ok)*|okay|oki|okey|va|vale|sale|claro|perfecto|excelente|genial|listo|de\s+acuerdo|entendido|"
    r"enterado|bien|muy\s+bien|orale|aja|gracias|muchas\s+gracias|mil\s+gracias|hola|holi|"
    r"buen[oa]s(?:\s+(?:dias|tardes|noches))?|buen\s+dia|que\s+tal|saludos|por\s+favor|porfa)\b[\s,.!¡]*)+$")
# Evasivas con complemento: aplazar ("déjame ver con mi jefe", "te confirmo mañana", "lo checo y te aviso"), no saber
# ("no sé qué tienen", "ni idea la verdad") o remitir a otro ("el técnico sabe"). No son la respuesta a ningún dato.
_EVASIVE_RE = re.compile(
    rf"^(?:(?:{_FILLER_PHRASES}|oye|la\s+verdad|es\s+que|orita|todavia(?!\s+(?:estoy|ando|estamos|andamos)\b)|aun|"
    r"por\s+ahora|de\s+momento|y)\b[\s,]*)*"
    r"(?:dejame|dejeme|dejenme|deja|espera(?:me)?|espereme|esperenme|permite(?:me)?|permitame|aguanta(?:me)?|"
    r"dame\s+(?:chance|un\s+(?:momento|segundo|rato))|un\s+(?:momento|segundo)|"
    r"no\s+(?:lo\s+|la\s+)?(?:se|sabria|sabemos|sabe|recuerdo|me\s+acuerdo|tengo\s+(?:idea|ni\s+idea|el\s+dato|"
    r"la\s+info\w*|a\s+la\s+mano))|ni\s+idea|quien\s+sabe|sabra\s+dios|"
    r"(?:voy|vamos)\s+a\s+(?:checar|revisar|preguntar|ver|consultar|confirmar)|"
    r"(?:tengo|tenemos)\s+que\s+(?:checar|revisar|preguntar|ver|consultar|confirmar))\b"
    r"|\b(?:te|le|les|se)\s+(?:lo\s+|la\s+|los\s+|las\s+)?(?:confirmo|confirmamos|aviso|avisamos|digo|decimos|paso|"
    r"pasamos|mando|mandamos|escribo|escribimos|comento|comentamos|marco|envio|enviamos|contesto|respondo)\b"
    r"|\b(?:lo|la|los|las)\s+(?:checo|checamos|reviso|revisamos|consulto|consultamos|pregunto|preguntamos)\b"
    r"|\b(?:el|mi|la|nuestro|nuestra)\s+(?:tecnico|jefe|jefa|ingeniero|encargad[oa]|compañero|socio)\s+"
    r"(?:sabe|sabra|me\s+dice|te\s+dice|lo\s+sabe|tiene\s+el\s+dato)\b"
    # ronda 3: remitir a otro o aplazar la descripción ("Ahorita le pregunto al ingeniero", "Voy a preguntarle al
    # técnico", "El técnico te explica", "Ahorita te las describo")
    r"|\b(?:le|les)\s+(?:pregunto|preguntamos|hablo|hablamos|marco|marcamos|escribo|consulto|consultamos|aviso)\b"
    r"|\b(?:preguntar|consultar|checar|confirmar)(?:le|les)\b"
    r"|\b(?:te|se|le|les)\s+(?:lo\s+|la\s+|los\s+|las\s+)?(?:describo|describimos|explico|explicamos|detallo)"
    r"(?:\s+(?:ahorita|orita|luego|al\s+rato|despues|mas\s+tarde|en\s+un\s+momento|manana|bien))*\s*$"
    r"|\b(?:el|la|mi|nuestro|nuestra)\s+(?:tecnico|tecnica|ingeniero|ingeniera|jefe|jefa|encargad[oa]|compañero|"
    r"socio)\s+(?:te|le|les|se\s+lo|te\s+lo)\s+(?:explica|dice|cuenta|comenta|platica|describe|detalla|confirma|"
    r"pasa|manda)\b")
# Ronda 4: remitir el dato a otra persona sin darlo ("Le voy a preguntar al técnico", "Lo tengo que ver con el
# técnico", "Mi técnico te las describe", "Todavía las está revisando el técnico", "Eso lo sabe el técnico",
# "Pregúntale al técnico", "Mejor que te diga el técnico"). Solo en mensajes cortos (ver is_evasive).
_WHO_KNOWS = r"(?:tecnic[oa]|ingenier[oa]|jef[ea]|encargad[oa]|supervisor[a]?|compañer[oa]|socio|proveedor)"
# Ronda 6: lo mismo sobre el texto normalizado ('compañero' queda 'companero').
_WHO = r"(?:tecnic[oa]|ingenier[oa]|inge|jef[ea]|encargad[oa]|supervisor[a]?|compa[nñ]er[oa]|socio|proveedor)"
_DELEGATE_RE = re.compile(
    r"\b(?:le|les)?\s*(?:voy|vamos)\s+a\s+preguntar\b|\b(?:lo|la|los|las)\s+(?:tengo|tenemos)\s+que\s+"
    r"(?:ver|checar|revisar|consultar)\b|\b(?:lo|la|los|las)\s+(?:veo|vemos|checo|checamos)\s+con\b"
    rf"|\bpreguntale(?:s)?\s+a(?:l|\s+la|\s+mi)?\s+{_WHO_KNOWS}"
    rf"|\bque\s+te\s+(?:diga|explique|cuente|describa)\s+(?:el|la|mi)\s+{_WHO_KNOWS}"
    rf"|\b(?:mi|el|la|nuestro|nuestra)\s+{_WHO_KNOWS}\s+te\s+(?:lo|la|los|las)\s+(?:describe|explica|dice|cuenta)\b"
    rf"|\b(?:eso\s+)?lo\s+sabe\s+(?:el|la|mi)\s+{_WHO_KNOWS}"
    rf"|\b(?:todavia|aun)\s+(?:lo|la|los|las)\s+(?:esta|estan)\s+revisando\b"
    # Ronda 6 (B2-01): la delegación en cualquier orden y tiempo ('Las está revisando el técnico', 'El técnico las
    # está revisando', 'Eso lo ve el técnico', 'Las tiene el técnico', 'Todavía no las revisa el técnico', 'Eso te lo
    # dice el técnico', 'El técnico es el que sabe', 'El que sabe es el técnico') y pasar con otro ('Te comunico con
    # el ingeniero').
    rf"|\b(?:te\s+)?(?:lo|la|los|las)\s+(?:no\s+)?(?:(?:esta|estan)\s+(?:revisando|viendo|checando|chequeando|probando|"
    rf"diagnosticando)|ve|tiene|tienen|revisa|checa|sabe|dice|explica|cuenta)\s+(?:el|la|mi|nuestro|nuestra)\s+{_WHO}"
    rf"|\b(?:el|la|mi|nuestro|nuestra)\s+{_WHO}\s+(?:te\s+)?(?:lo|la|los|las)\s+(?:esta|estan)\s+(?:revisando|viendo|"
    r"checando|chequeando|probando|diagnosticando)\b"
    rf"|\b(?:el|la|mi|nuestro|nuestra)\s+{_WHO}\s+es\s+(?:el|la|quien)\s+(?:que\s+)?sabe\b"
    rf"|\b(?:el|la|quien)\s+(?:que\s+)?sabe\s+es\s+(?:el|la|mi|nuestro|nuestra)\s+{_WHO}"
    r"|\b(?:te|le|les)\s+(?:comunico|paso|transfiero|enlazo|contacto)\s+con\b")
# Preguntas: con '?' o '¿', o que empiezan con un interrogativo (con o sin acento) o con un verbo de consulta sobre el
# servicio ('tienen oficina', 'hacen envíos', 'dan garantía', 'y la garantía'). 'Como 200' (aproximadamente) y
# 'que no encienden' (la falla) no son preguntas.
_INTERROGATIVE_RE = re.compile(
    r"^\s*(?:(?:y|oye|oiga|oigan|disculpa|disculpe|perdon|una\s+pregunta|pregunta|otra\s+pregunta|hola|buenas|"
    r"buen\s+dia|buenos\s+dias|buenas\s+tardes|buenas\s+noches|otra\s+cosa|ah|ok|oka?y)(?:\s*,)?\s+)*"
    r"(?:(?:en|a|de|para|por|con|desde|hasta)\s+)?"
    r"(?:cuant[oa]s?|donde|cuando|cual(?:es)?|quien(?:es)?|por\s*que|para\s+que"
    rf"|como\s+(?!(?:\d+|unos?|unas|un|una|el|la|los|las|de|a|en|no|ya|te|les|mas|menos|(?:{_NUMBER_WORDS_RE}))\b)"
    r"|que\s+(?:pasa|tal|garantia\w*|precio\w*|costo\w*|cuesta\w*|tiempo\w*|hacen|dan|ofrecen|incluye\w*|servicio\w*|"
    r"marcas?|modelos?|horarios?|dias?|necesito|necesitan|requisitos?|datos|informacion|onda|hago|hay|debo|"
    r"tengo\s+que|tipos?|formas?|metodos?|cubre\w*|tan|tanto|equipos?\s+(?:reparan|atienden|reciben|manejan)|reparan|"
    r"atienden|reciben|manejan|significa|me\s+recomiendan|recomiendan|opciones|tardan?)"
    r"|ustedes|reparan|atienden|facturan|aceptan|reciben|manejan|pueden|podrian|podria|puedo|hacen|trabajan|"
    r"tienen\s+(?:garant|servicio|sucursal|recoleccion|factura|oficina|local|taller|bodega|envio|domicilio|ubicacion|"
    r"direccion|telefono|whatsapp|pagina|stock|refaccion|precio|costo|horario|tiempo|algun|alguna|experiencia|"
    r"certificacion)\w*"
    r"|dan\s+(?:garantia|factura|servicio|precio|descuento|credito|recibo|diagnostico)\w*"
    r"|van\s+a\s+(?:poder|reparar|revisar|cobrar|tardar|dar)\w*"
    r"|(?:la|el|las|los)\s+(?:garantia|precio|costo|tiempo|entrega|factura|envio|direccion|ubicacion|horario|"
    r"diagnostico)s?(?:\s+de\s+\w+)?\s*$"
    # ronda 3: verbo de servicio + tema de FAQ ("tiene garantia", "incluye garantia", "piden anticipo"), "las reparan",
    # "tardan en entregar", "si se vuelven a dañar…"
    r"|(?:tiene|tienen|incluye|incluyen|dan|piden|cobran|manejan|ofrecen|requieren|necesitan|hay|aceptan)\s+"
    r"(?:\w+\s+){0,2}?"
    r"(?:garantia|anticipo|adelanto|deposito|factura|envio|diagnostico|refacciones|arreglo|recoleccion)"
    r"|(?:lo|la|los|las)\s+(?:reparan|arreglan|revisan|reciben|atienden|recogen|cotizan|reacondicionan)\s*$"
    r"|(?:se|lo|la|los|las)\s+(?:pueden|podran|podrian)\s+(?:reparar|arreglar|revisar|recuperar|reacondicionar)"
    r"|tardan?\s+(?:mucho\s+)?(?:en\s+)?(?:entregar|reparar|diagnosticar|regresar|devolver|revisar|cotizar|responder)"
    r"|tardan?\s+mucho\s*$"
    r"|si\s+(?:se\s+)?(?:vuelve|vuelven)\s+a\s+(?:fallar|danar|quemar|descomponer|romper|presentar|tener)"
    r"|(?:es|sale|saldria|seria)\s+(?:caro|barato|gratis|seguro|confiable))\b")
# Condicionales sobre el servicio: "y si vuelven a fallar", "en caso de que vuelvan a fallar", "si se dañan, ¿qué
# pasa?" son preguntas aunque no lleven signos.
_CONDITIONAL_Q_RE = re.compile(r"^(?:y\s+si|en\s+caso\s+de\s+que|que\s+pasa\s+si|que\s+pasaria)\b"
                               r"|\bque\s+pasa(?:ria)?\s*$")
# Ronda 4: preguntas sin signos de la forma en que se escriben en WhatsApp. "como les mando las ont" (el interrogativo
# "como" seguido de "les" no se toma como pregunta en _INTERROGATIVE_RE, para no confundirlo con "como 20"), "si
# fallan otra vez las cubre la garantia" y "si no tienen arreglo me las regresan" (condicional sobre el servicio sin
# "y"; "Si, ..." con coma es un sí y no cuenta), y temas del servicio en un mensaje corto sin datos propios ("es con
# factura", "las pueden recoger", "el envio lo pagan ustedes").
# Ronda 6: también con el pronombre del objeto, con o sin el indirecto ('como las mando', 'como te las envío').
_HOW_SEND_RE = re.compile(r"^(?:(?:y|oye|entonces|bueno|ok|va)\s*,?\s+)?como\s+"
                          r"(?:(?:te|les)(?:\s+(?:los|las|lo|la))?|se\s+(?:los|las|lo|la)|los|las|lo|la)\s+"
                          r"(?:mando|envio|hago\s+llegar|llevo|entrego|mandamos|enviamos|hacemos\s+llegar|llevamos|"
                          r"entregamos|pago|pagamos|deposito|depositamos)\b")
# Ronda 6 (B2-02): también quién responde si fallan ('si fallan de nuevo ustedes responden', 'si se vuelven a dañar
# se hacen responsables'), con algo entre 'si' y 'responden': 'Sí responden al ping pero no navegan' es la falla.
# Ronda 7 (r6v-Q2-07): 'responden' solo es quién responde con su sujeto o su complemento ('ustedes responden',
# 'responden por ellas') o al final sin 'no' ('si fallan de nuevo responden'); 'Si las conecto no responden al ping'
# describe la falla.
_CONDITIONAL_TOPIC_RE = re.compile(r"^si\s+(?:\w+\s+){0,6}?(?:garantia|garantiz\w*|cubre|cubren|regresan|devuelven|"
                                   r"reembols\w*|cobran)\b"
                                   r"|^si\s+(?:\w+\s+){1,6}?(?:ustedes\s+respond\w*|(?<!\bno\s)(?:responden|respondem\w*)"
                                   r"\s+(?:ustedes|por)\b|(?<!\bno\s)responden(?=\s*+[.!]*+$)|se\s+hacen\s+(?:responsables|"
                                   r"cargo)|se\s+responsabiliza\w*)\b")
# Ronda 8 (integración): el 'si' que abre el mensaje, solo o tras una llamada de atención ('Oiga, si envían a…').
_BARE_SHIP_Q_RE = re.compile(r"(?:(?:y|oiga|oigan|oye|pregunta|duda|una\s++(?:pregunta|duda))\s*+[,:;]?\s++)?si\s")
_INDIRECT_Q_RE = re.compile(r"^(?:(?:quisiera|quiero|queria|quisieramos|queremos|queriamos)\s+saber|(?:me|nos)\s+"
                            r"gustaria\s+saber|(?:mi|nuestra|una|la)\s+duda\s+es|(?:les|le|te)\s+pregunto|"
                            r"(?:me|nos)\s+pregunto|(?:les|le|te)\s+queria\s+preguntar)(?:\s*+,)?\s+si\s")
_SERVICE_TOPIC_RE = re.compile(r"\b(?:garantia|garantiz\w*|factur\w*|recog\w*|recolect\w*|anticipo|pagan|cobran|"
                               r"cuesta|precio|costo)\b")
# Ronda 8 (r7v-readme-06): la pregunta indirecta por un tema sin 'si' ni interrogativo ('Quisiera saber su horario',
# 'Me gustaría saber su horario de atención', 'Me podrían decir su horario', 'Quisiera saber la garantía'), como
# mensaje entero: es pregunta (no un síntoma a media captura). El horario va a la FAQ de ubicación, que trae el horario
# de recepción; los demás temas, a la FAQ de sus palabras clave.
_TOPIC_ASK_HEAD = (
    r"^(?:(?:buenos\s+dias|buenas\s+tardes|buenas\s+noches|buen\s+dia|buenas|hola|oye|oiga|disculpe|disculpa|"
    r"una\s+pregunta)[\s,.:;!]++)*+"
    r"(?:(?:quisiera|quiero|queria|quisieramos|queremos|queriamos)\s+(?:saber|conocer)|(?:me|nos)\s+gustaria\s+"
    r"(?:saber|conocer)|(?:me|nos)\s+(?:podrian|podria|pueden|puede|podrias|puedes)\s+(?:decir|dar|pasar|compartir|"
    r"indicar|confirmar))\s+")
_TOPIC_ASK_TAIL = r"(?:[\s,]++(?:por\s+favor|porfa|gracias))?[\s.!?]*+$"
_HOURS_ASK_RE = re.compile(rf"{_TOPIC_ASK_HEAD}(?:su|sus|el|los|tu|tus)\s+horarios?(?:\s+de\s+(?:atencion|recepcion|"
                           rf"trabajo|servicio|oficina))?{_TOPIC_ASK_TAIL}")
_TOPIC_ASK_RE = re.compile(rf"{_TOPIC_ASK_HEAD}(?:el|la|los|las|su|sus|tu|tus)\s+(?:garantias?|tiempos?(?:\s+de\s+"
                           r"(?:entrega|reparacion|respuesta))?|plazos?(?:\s+de\s+entrega)?|(?:formas?|metodos?|medios?)"
                           rf"\s+de\s+pago|proceso){_TOPIC_ASK_TAIL}")


def asks_hours(text: str) -> bool:
    """Ronda 8 (r7v-readme-06): 'Quisiera saber su horario', 'Me podrían decir su horario de atención'."""
    return bool(_HOURS_ASK_RE.match(re.sub(r"^[^a-z0-9]+", "", norm(text))))


# Disculpa o saludo al inicio ("Perdón la tardanza, reciben STB"): la pregunta es lo que sigue.
_LEAD_IN_RE = re.compile(r"^(?:(?:hola|buenas|buen\s+dia|buenos\s+dias|buenas\s+(?:tardes|noches)|que\s+tal|oye|oiga|"
                         r"perdon|disculpa|disculpe|una\s+disculpa|lo\s+siento|ok|gracias)"
                         r"(?:\s+(?:por\s+)?(?:la|el)?\s*(?:tardanza|demora|espera|molestia|retraso))?\s*[,.;:!]+\s*)+")
_FIRST_PERSON_RE = re.compile(
    r"\b(?:estamos|estoy|tengo|tenemos|traigo|traemos|somos|soy|mis|mi|nuestr[oa]s?|nos\s+ubicamos|me\s+ubico|"
    r"radicamos|necesito|necesitamos|quiero|queremos|quisiera|quisieramos|ocupo|ocupamos|compramos|me\s+urge)\b")
# Mensajes sobre el laboratorio, no sobre el cliente: "¿ustedes están en CDMX?", "tienen oficina en Guadalajara",
# "me queda lejos CDMX". La ciudad que mencionan no es la del cliente.
_ABOUT_LAB_RE = re.compile(
    r"\b(?:me|nos)\s+queda(?:n|ria|rian)?\s+(?:muy\s+)?(?:lejos|cerca|retirad[oa]|a\s+la\s+mano)"
    r"|\b(?:tienen|hay|abren|abrieron|tendran)\s+(?:alguna?\s+|otra\s+|otro\s+)?(?:oficina|sucursal|local|taller|bodega|"
    r"laboratorio|punto|centro)\w*\s+(?:en|por|cerca)\b"
    r"|\bustedes\s+(?:estan|se\s+ubican|quedan|tienen|son\s+de|andan)\b"
    r"|\b(?:su|sus)\s+(?:oficina|sucursal|local|taller|laboratorio|direccion|ubicacion|instalaciones)\w*\b"
    r"|\b(?:donde|en\s+donde|por\s+donde)\s+(?:estan|se\s+ubican|quedan|los\s+encuentro|los\s+ubico)\b"
    # cobertura del laboratorio: "¿Llegan a Monterrey?", "Recogen en Toluca", "Tienen cobertura en Mérida"
    r"|^(?:y\s+|oye\s+|ustedes\s+)?(?:llegan|recogen|recolectan|pasan|van|cubren|envian|mandan)\s+(?:a|en|hasta|por)\b"
    r"|\b(?:tienen|hay|dan)\s+(?:cobertura|servicio|recoleccion|envios?)\s+(?:en|a|hasta|para|por)\b"
    # Ronda 6 (B1-20, B2-02): 'Cubren Monterrey', 'Tienen algo en Guadalajara', 'y en Monterrey tienen sucursal' y
    # 'Están en la CDMX verdad'. 'Estamos en Puebla' y 'Están en CDMX' (dónde están los equipos, que es lo que pregunta
    # el bot) no. Ronda 7: la pregunta indirecta ('Quisiera saber si están en Puebla') va aparte (_ASK_IF_RE).
    r"|\btienen\s+algo\s+(?:en|por|cerca)\b"
    r"|\b(?:tienen|hay)\s+(?:alguna?\s+)?(?:oficina|sucursal|local|taller|bodega|laboratorio)s?\s*+$"
    r"|^(?:y\s+|oye\s+|oigan\s+)?(?:estan|se\s+ubican|quedan)\s+(?:en|por)\s+[a-z ]{1,40}?\s(?:verdad|cierto|"
    r"correcto)\s*+$")
# Ronda 6 (B2-02): 'Cubren Monterrey', 'Atienden Mérida': cobertura del laboratorio en un lugar (si nombra uno; 'Atienden
# Huawei' no).
_COVERAGE_RE = re.compile(r"^(?:y\s+|oye\s+|oigan\s+|ustedes\s+)?(?:cubren|atienden|llegan|trabajan)\s")
# Ronda 6 (B1-20): pregunta indirecta ('Quisiera saber si están en Puebla', 'Me gustaría saber si cubren Monterrey', 'Me
# pregunto si tienen sucursal en Monterrey'). Ronda 7: solo si pregunta por una sede (_ASK_IF_SITE_RE) o si al verbo le
# sigue un lugar (_ASK_IF_PLACE_VERB_RE y _place_next): 'Quisiera saber si tienen garantía', 'si hacen envíos a
# Monterrey', 'si atienden lotes de 500', 'si trabajan con ZTE' o 'si están abiertos el sábado' preguntan otra cosa.
_ASK_IF_RE = re.compile(r"\b(?:saber|pregunto|preguntar|preguntarles|duda\s+(?:de|es))\s+si\s+(?:ustedes\s+)?"
                        r"(?:tambien\s+)?")
_ASK_IF_SITE_RE = re.compile(r"(?:se\s+ubican|estan\s+(?:ubicados|cerca)|quedan\s+(?:cerca|lejos)|(?:tienen|hay)\s+"
                             r"(?:alguna?\s+|otra\s+|otro\s+)?(?:oficina|sucursal|local|taller|bodega|laboratorio|punto|"
                             r"centro|cobertura|instalaciones)\w*)\b")
_ASK_IF_PLACE_VERB_RE = re.compile(r"(?:estan|quedan|cubren|atienden|llegan|recogen|recolectan|van|dan\s+servicio|"
                                   r"tienen\s+algo|son|trabajan)\b")
_PLACE_LEAD_RE = re.compile(r"^(?:(?:en|a|al|hasta|por|para|de|del|la|el|los|las|todo|toda)\s++)*+")


def _place_next(rest: str) -> bool:
    """Ronda 7: ¿lo que sigue al verbo (texto normalizado) empieza con un lugar ('Monterrey', 'en Puebla', 'a la
    CDMX')? Solo las primeras tres palabras: 'atienden ONT de Megacable en Monterrey' pregunta por los equipos."""
    words = _PLACE_LEAD_RE.sub("", rest.strip(" ,.;:!?¿¡")).split()[:3]
    return bool(words) and find_location(" ".join(words)) is not None
_OWN_LOCATION_RE = re.compile(
    r"\b(?:estamos|estoy|nos\s+ubicamos|me\s+ubico|somos\s+de|soy\s+de|radicamos|vivimos|vivo|los\s+equipos\s+estan|"
    r"las\s+tenemos|los\s+tenemos|nosotros\s+en)\s+(?:en|de)?\s*")
_NUMBERED_LINE_RE = re.compile(r"^\s*(\d{1,2})\s*(?:\.-|\)|\.|:|-|°|º)\s*(.*?)\s*$")
_SPACED_LINE_RE = re.compile(r"^\s*(\d{1,2})\s+(\S.*?)\s*$")
_SINGLE_NUMBERED_RE = re.compile(r"^\s*(\d{1,2})\s*(?:(?:\.-|\))\s*|(?:\.|:|-|°|º)\s+)(\S.*?)\s*$")
# "No sé el modelo", "son genéricas", "de varios modelos", "no tienen etiqueta": el prospecto no sabe la marca y el
# modelo. Se guarda un valor explícito para que el sistema siga y ventas pida fotos de la etiqueta.
UNKNOWN_MODEL = "sin modelo (el cliente no lo sabe)"
GENERIC_MODEL = "genérico, sin marca ni modelo identificados"
MIXED_MODELS = "varios modelos (el cliente no los detalló)"
_UNKNOWN_MODEL_RE = re.compile(
    r"\bno\s+(?:se|sabemos|sabria|conozco|tengo|tenemos|recuerdo|me\s+acuerdo\s+de)\s+(?:cual\s+es\s+)?"
    r"(?:el|la|los|las|su|sus)?\s*(?:marca|modelo)s?\b"
    r"|\bno\s+(?:se|sabemos|sabria\s+decirte|sabria)\s+(?:que|cual|de\s+que)\s+(?:modelo|marca)"
    r"|\b(?:no|sin)\s+(?:tiene|tienen|traen?|vienen?|viene|tienen\s+ninguna)?\s*(?:la\s+|el\s+|su\s+)?"
    r"(?:etiquetas?|placa|serie|modelo|marca)\b"
    r"|\bno\s+(?:se\s+)?(?:ve|ven|aparece|aparecen|viene|vienen|tienen|tiene|trae|traen)\s+(?:la\s+|el\s+|su\s+|ninguna\s+)?"
    r"(?:etiqueta|placa|modelo|marca)\b"
    r"|\bdesconozco\s+(?:el|la)\s+(?:marca|modelo)")
_GENERIC_MODEL_RE = re.compile(r"\b(?:genericas?|genericos?|sin\s+marca|marca\s+(?:generica|patito)|patito|chinas?|"
                               r"chinos?)\b")
_MIXED_MODELS_RE = re.compile(r"\b(?:varios|varias|distintos|distintas|diferentes|muchos|muchas)\s+(?:modelos|marcas)\b"
                              r"|\b(?:modelos|marcas)\s+(?:variad[oa]s|mixt[oa]s|surtid[oa]s|diferentes|distint[oa]s)\b")
# "Son mixtos" o "de todo tipo" sin decir de qué: solo cuenta como modelos variados si lo que se pidió fue el modelo
# (si se pidió el tipo, es un lote mixto de tipos).
_MIXED_BARE_RE = re.compile(r"\bde\s+todo\s+tipo\b|\bsurtid[oa]s\b|\bmixt[oa]s\b|\bvariad[oa]s\b")
_DONT_KNOW_RE = re.compile(r"^(?:(?:pues|la\s+verdad|este|mmm++|uy|no)\s*+,?\s*)*(?:no\s+(?:lo\s+|la\s+)?(?:se|sabemos|"
                           r"sabria\s+decirte|sabria|tengo\s+idea|estoy\s+segur[oa]|recuerdo|me\s+acuerdo)|ni\s+idea|"
                           r"desconozco|quien\s+sabe)\b")


def sanitize_value(v: Any) -> Any:
    """Un dato del cliente en una sola línea: sin saltos ni caracteres de control (no puede falsificar líneas del
    resumen para ventas), sin comillas angulares (las usa el resumen) y con longitud máxima."""
    if not isinstance(v, str):
        return v
    v = "".join(" " if unicodedata.category(c)[0] in "CZ" and c != " " else c for c in v)
    v = v.replace("«", '"').replace("»", '"')
    return " ".join(v.split())[:MAX_FIELD_CHARS]


def is_cancel(text: str) -> bool:
    """¿El mensaje entero es una orden de cancelar? ('cancelar', 'Cancela mi solicitud por favor, ya no la necesito',
    'Quiero cancelar mi solicitud', 'Ya no necesito la cotización', 'Por favor den de baja mi solicitud', 'no gracias,
    ya lo resolvimos'). Un síntoma que empieza con 'ya no' ('Ya no encienden') no lo es. Un motivo ('ya conseguimos
    quien las repare') acompaña a la orden, pero por sí solo no cancela. 'No, gracias' y 'no gracias' son lo mismo."""
    return _cancel_parse(text)[0]


def _cancel_parse(text: str) -> tuple[bool, bool]:
    """(es_cancelación, es_explícita). Ver is_cancel e is_explicit_cancel."""
    t = norm(text)
    if not t or len(t.split()) > 20:
        return False, False
    t = re.sub(r"\bno\s*[,.;:!]+\s*gracias\b", "no gracias", re.sub(r"[*_\"'«»]", " ", t))
    clauses = [c.strip() for c in re.split(r"[,.;:!¡?¿\n]+|\s+y\s+", t) if c.strip()]
    if not clauses:
        return False, False
    found = reason = explicit = False
    for c in clauses:
        if _CANCEL_CLAUSE_RE.match(c):
            found = True
            explicit = explicit or bool(_EXPLICIT_CANCEL_RE.search(c))
        elif _CANCEL_REASON_RE.match(c):
            reason = True
        elif reason:
            continue  # lo que sigue al motivo es parte del motivo ("ya conseguimos quien las repare y salió barato")
        elif not _POLITE_CLAUSE_RE.match(c):
            return False, False
    return found, found and (explicit or reason)


def is_explicit_cancel(text: str) -> bool:
    """¿Es una orden explícita de cancelar la solicitud ('cancelar', 'Anula mi solicitud', 'Ya no me interesa la
    cotización', 'Ya no la necesito', 'No gracias, ya lo resolvimos')? 'No gracias', 'mejor no', 'ya no' o 'siempre
    no' solos son cancelaciones ambiguas: con una solicitud registrada se pide confirmación."""
    return _cancel_parse(text)[1]


_WITHDRAW_HUMAN_RE = re.compile(
    r"\bno\s+(?:queria|quise|quiero|queriamos|necesito|necesitaba|necesitamos|ocupo|ocupaba|pedi|era\s+para\s+pedir|"
    r"buscaba)\s+(?:(?:hablar|platicar|tratar)\s+con\s+)?(?:(?:un|una|al|el|la|a\s+un|a\s+una)\s+)?(?:asesor\w*|"
    r"vendedor\w*|ejecutiv\w*|persona|humano|agente)\b"
    r"|\bme\s+equivoque\s+de\s+(?:boton|opcion|tecla|palabra|mensaje)\b"
    r"|\b(?:lo|la)\s+(?:del|de)\s+(?:asesor\w*|vendedor\w*|ejecutiv\w*)\s+(?:fue|era)\s+(?:un\s+)?(?:error|equivocacion)\b")


def withdraws_human_request(text: str) -> bool:
    """Ronda 7 (README-03): ¿retira la petición de asesor que acaba de hacer ('Perdón, me equivoqué, no quería un
    asesor', 'Me equivoqué de botón, no necesito asesor')? El 'me equivoqué' se refiere al asesor, no a la cancelación:
    no es una retractación (retracts_cancel), y después de una baja la restablece."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_WITHDRAW_HUMAN_RE.search(t)) and not asks_reactivation(text)


# Ronda 8 (r7v-int-09): lo único que puede acompañar al retiro para que restablezca una baja ('Perdón, me equivoqué, no
# quería un asesor', 'No necesito asesor, gracias'). Con otra petición ('…, solo quiero saber el precio', '…, prefiero que
# me escriban por aquí', '…, ¿tienen garantía?', '…, con el bot está bien') no se restablece: se atiende esa petición.
_WITHDRAW_COURTESY_RE = re.compile(
    r"(?:\b(?:perdon|perdona|perdone|perdonen|disculpa|disculpe|disculpen|una\s+disculpa|lo\s+siento|sorry|ups|oops|"
    r"ay|ah|oh|no|nel|ok|okey|okay|ya|era\s+(?:un\s+)?error|fue\s+(?:un\s+)?(?:error|equivocacion)|me\s+equivoque|"
    r"(?:muchas\s+)?gracias|de\s+(?:boton|opcion|tecla|palabra|mensaje)|eso\s+es\s+todo|es\s+todo|nada\s+mas|"
    r"olvidalo|olvidenlo|ignoralo|ignorenlo)\b|[\s,.;:()-])*+")


def withdraws_human_request_only(text: str) -> bool:
    """Ronda 8 (r7v-int-09): ¿el mensaje es solo el retiro de la petición de asesor, con cortesías ('Me equivoqué de
    botón, no necesito asesor')? Solo así restablece la baja que levantó el *asesor*."""
    if not withdraws_human_request(text):
        return False
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_WITHDRAW_COURTESY_RE.fullmatch(_WITHDRAW_HUMAN_RE.sub(" ", t).strip()))


def retracts_cancel(text: str) -> bool:
    """¿El prospecto se retracta de una cancelación ('no espera, no quería cancelar', 'no la canceles', 'sí, sigue',
    'siempre sí', 'reactívala')? Una pregunta ('¿sigue activa?') no lo es, salvo que pida reactivar. Ronda 7: tampoco
    si retira la petición de asesor ('me equivoqué, no quería un asesor'; withdraws_human_request)."""
    t = norm(text)
    if (is_question(text) and "reactiv" not in t) or withdraws_human_request(text):
        return False
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", t).strip()
    # Ronda 4: "Sí, que siga cancelada", "No la reactiven", "No fue error" no reactivan nada.
    if _KEEP_CANCELLED_RE.search(t) or _RETRACT_DOUBT_RE.search(t) or _NEW_LOT_HINT_RE.search(t):
        return False
    return any(not _retract_negated(t, m.start()) for rx in (_RETRACT_RE, _RETRACT_MORE_RE) for m in rx.finditer(t))


def _retract_negated(t: str, start: int) -> bool:
    """¿Una negación de la misma cláusula precede a la retractación ('No la reactiven', 'no quiero reactivarla')?"""
    clause = _CLAUSE_BREAK_RE.split(t[:start])[-1]
    if t.startswith("no ", start):
        # Ronda 5: "no no cancelen", "NO NO CANCELEN", "No no quiero cancelar": el "no" repetido justo antes de una
        # retractación que ya empieza con "no" es enfático (como "no, no cancelen"), no la niega. "no no la reactiven"
        # sigue negada: ahí la retractación ("reactiv…") no empieza con "no".
        words = clause.split()
        while words and words[-1] == "no":
            words.pop()
        clause = " ".join(words)
    return bool(_RETRACT_NEG_RE.search(clause))


def doubts_retraction(text: str) -> bool:
    """¿Respuesta a la cancelación que puede ser retractarse o lo contrario? 'No fue error', 'no me equivoqué', 'No, me
    equivoqué': sin la coma se escriben igual. Se pregunta antes de reactivar."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_RETRACT_DOUBT_RE.search(t)) and not _KEEP_CANCELLED_RE.search(t)


def keeps_cancelled(text: str) -> bool:
    """¿Pide que la solicitud siga cancelada? ('Sí, que siga cancelada', 'No la reactiven', 'no quiero reactivarla')."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    if _KEEP_CANCELLED_RE.search(t):
        return True
    return any(_retract_negated(t, m.start()) for rx in (_RETRACT_RE, _RETRACT_MORE_RE) for m in rx.finditer(t))


def asks_reactivation(text: str) -> bool:
    """¿Pide reactivar con la palabra que ofrece el bot ('reactivar', 'reactívala por favor'), sin negarla?"""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return any(not _retract_negated(t, m.start()) for m in re.finditer(r"\breactiv\w*", t))


def confirms_reactivation(text: str) -> bool:
    """Respuesta afirmativa a '¿Quieres reactivar tu solicitud?': 'sí', 'sí, por favor', 'claro', 'reactívala'."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_YES_REACTIVATE_RE.match(t)) and not keeps_cancelled(text)


def confirms_cancel(text: str) -> bool:
    """Respuesta afirmativa a '¿Quieres cancelar tu solicitud?': 'sí', 'sí, por favor', 'así es', 'confirmo', 'sí, ya
    no', 'exacto', 'simón'."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_YES_CANCEL_RE.match(t) or _YES_CANCEL_MORE_RE.match(t))


def maybe_cancel(text: str) -> bool:
    """¿Cancelación probable pero no explícita? ('Ya no la vamos a necesitar', 'Al final no las vamos a reparar',
    'Siempre no las vamos a mandar', 'Gracias pero ya no', 'Ya conseguimos quien las repare'). Con una solicitud
    registrada se pregunta si la cancela. Una pregunta no cuenta. Ronda 6: también 'Ya no quiero nada', 'Ya lo
    resolvimos', 'Ya las reparó otro', 'Ya no siga con la cotización' y 'Déjenlo así' (leaves_as_is)."""
    if is_question(text):
        return False
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_MAYBE_CANCEL_RE.search(t) or _LEAVE_AS_IS_RE.search(t))


def leaves_as_is(text: str) -> bool:
    """Ronda 6: ¿'Déjenlo así', 'Mejor déjenlo ahí'? Retira la solicitud o la deja como quedó: se pregunta, salvo que
    responda a 'desde aquí no puedo modificarla' (ahí la conserva)."""
    return bool(_LEAVE_AS_IS_RE.search(re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()))


def keeps_request(text: str) -> bool:
    """Respuesta negativa a '¿Quieres cancelar tu solicitud?': 'no', 'no, gracias', 'mejor no', 'que siga'. Con
    'Déjenlo' o 'Déjala' al inicio, el flujo consulta antes leave_answer (ronda 7)."""
    return bool(_KEEP_REQUEST_RE.match(re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()))


# Ronda 8 (r7v-int-03): el mensaje entero es un "no" a '¿Quieres cancelar la cotización en curso?' ('No', 'No gracias',
# 'No, seguimos', 'Que siga'). A diferencia de keeps_request, no basta con que empiece con "no": a media captura, 'No
# encienden' es la falla. Las alternativas largas van primero: la repetición es posesiva.
_KEEP_CAPTURE_RE = re.compile(
    r"^(?:(?:no\s+(?:la\s+|lo\s+)?cancel\w*|claro\s+que\s+no|para\s+nada|no\s+gracias|mejor\s+no|que\s+siga|"
    r"no|nop|nel|sigue|siga|sigan|seguimos|sigamos|continua|continue|continuen|continuemos|continuamos|adelante)\b"
    r"[\s,.!]*+)++(?:(?:gracias|muchas\s+gracias|por\s+favor|porfa)\b[\s,.!]*+)*+$")


def keeps_capture(text: str) -> bool:
    """Ronda 8 (r7v-int-03): ¿responde que no a '¿Quieres cancelar la cotización en curso?' sin dar otro dato?"""
    return bool(_KEEP_CAPTURE_RE.match(re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()))


_NOTHING_MORE_RE = re.compile(r"\bya\s+no\s+(?:quiero|queremos|necesito|necesitamos|ocupo|ocupamos|requiero|"
                              r"requerimos)\s+nada\b")
# Ronda 8 (r7v-int-12): el rechazo alcanza a la solicitud, no solo a la oferta de otro lote: con la empresa ('nada con
# ustedes'), olvidarlo todo ('olvídenlo') o el problema ya resuelto por su lado ('ya lo resolvimos', 'ya las reparó
# otro'). Ahí se pregunta si cancela.
_REJECTS_ALL_RE = re.compile(
    r"\bcon\s+ustedes\b|\bolvid(?:a|e|en)(?:lo|la|los|las)\b|\bya\s+no\s+(?:me|nos)\s+interes\w*"
    rf"|\bya\s+(?:(?:lo|la|los|las|se|nos)\s+)?{_SOLVED}\b"
    r"|\bya\s+(?:conseguimos|encontramos|tenemos|hay)\s+(?:quien|otr[oa]|proveedor)\b|\botro\s+proveedor\b"
    r"|\bya\s+(?:(?:lo|la|los|las)\s+)?(?:mandamos|llevamos|enviamos|dimos)\s+(?:a\s+\w+\s+)?(?:con|a)\s+otr[oa]s?\b")


def declines_offer(text: str) -> bool:
    """Ronda 7: ¿rechaza algo más sin retomar la solicitud ('Ya no quiero nada, gracias', 'No, ya no necesito nada',
    'Déjenlo así, gracias')? Justo después de la oferta de cotizar otro lote, rechaza la oferta: no se pregunta si
    cancela. Con un pronombre o un objeto que retoma la solicitud ('ya no la necesito', 'cancelen') no cuenta. Ronda 8:
    tampoco si rechaza todo ('Ya no quiero nada con ustedes', 'Ya no quiero nada, ya lo resolvimos'; _REJECTS_ALL_RE)."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    if is_question(text) or _EXPLICIT_CANCEL_RE.search(t) or _REJECTS_ALL_RE.search(t):
        return False
    return bool(_NOTHING_MORE_RE.search(t) or _LEAVE_AS_IS_RE.search(t))


def leave_answer(text: str) -> str | None:
    """Ronda 7: respuesta a '¿Quieres cancelar tu solicitud?' que empieza con 'Déjenlo', 'Déjala' o 'Déjelo'.
    'conservar' si va sola o con 'así' y cortesías ('Déjenlo así', 'Déjenlo, gracias') o se retracta ('Déjenla, sí la
    quiero'); 'cancelar' si lo que sigue es una orden explícita ('Déjenlo, ya no la necesito', 'Déjenlo, cancélenla',
    'Déjenla, ya no la vamos a mandar'); 'preguntar' si es otra cosa ('Déjenlo, ya no'). None si no empieza así o si lo
    que sigue pide otra cosa que el flujo ya atiende ('Déjenla, mejor llámenme', 'Déjenlo, ¿cuánto tardan?')."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    head = _LEAVE_HEAD_RE.match(t)
    if not head:
        return None
    tail = t[head.end():].strip(" ,.;:!")
    if _LEAVE_KEEP_TAIL_RE.match(tail):
        return "conservar"
    if is_explicit_cancel(tail):
        return "cancelar"
    if keeps_request(tail) or retracts_cancel(tail):
        return "conservar"
    if asks_for_human(tail) or is_question(text) or is_opt_out(tail):
        return None
    return "preguntar"


def is_question(text: str) -> bool:
    """Pregunta explícita (con '?' o '¿') o que empieza con un interrogativo, con o sin acento ('cuanto tardan', 'que
    garantia dan', 'donde estan ubicados', 'y la garantia'), o con 'ustedes/reparan/tienen oficina...'."""
    if QUESTION_MARK_RE.search(text or ""):
        return True
    t = re.sub(r"^[^a-z0-9]+", "", norm(text))
    if _INTERROGATIVE_RE.match(t) or _CONDITIONAL_Q_RE.search(re.sub(r"[.!]+$", "", t).strip()):
        return True
    # Ronda 4: "como les mando las ont", "si fallan otra vez las cubre la garantia", preguntas cortas sobre garantía,
    # factura, recolección o pago sin signos ("la garantia cuanto es", "es con factura", "las pueden recoger") y una
    # pregunta después de una disculpa o un saludo ("Perdón la tardanza, reciben STB").
    if _HOW_SEND_RE.match(t) or _CONDITIONAL_TOPIC_RE.match(t):
        return True
    if (len(t.split()) <= 8 and not re.search(r"\d", t) and _SERVICE_TOPIC_RE.search(t) and not SYMPTOM_HINTS.search(t)
            and not _FIRST_PERSON_RE.search(t) and "cotiz" not in t):
        return True
    # Ronda 7: pregunta indirecta de una sola oración ('Quisiera saber si hacen envíos a Monterrey', 'Mi duda es si
    # tienen factura'): se contesta como la directa y no se lee como un dato distinto del registrado.
    if _INDIRECT_Q_RE.match(t) and not re.search(r"[.;!\n]\s*+\S", t):
        return True
    if _HOURS_ASK_RE.match(t) or _TOPIC_ASK_RE.match(t):  # Ronda 8 (r7v-readme-06): 'Quisiera saber su horario'
        return True
    # Ronda 8 (integración, r7v-readme-02): un 'si' que abre el mensaje y pregunta por un envío a un lugar ('si envían a
    # Mérida', 'Oiga, si mandan a Guadalajara') se contesta como pregunta, no como el dato que falta. Solo con el
    # mensaje de una oración: 'Estamos en Mérida, si envían a Monterrey mejor' trae la ciudad del cliente.
    if _BARE_SHIP_Q_RE.match(t) and not re.search(r"[.;!\n]\s*+\S", t) and _asks_shipping_to(text):
        return True
    rest = _LEAD_IN_RE.sub("", t)
    return rest != t and bool(rest.strip()) and is_question(rest)


def is_correction(text: str) -> bool:
    """¿El cliente corrige un dato que ya dio? ('perdón, son 30', 'me equivoqué', 'no son 20, son 30', 'mejor 30').
    'Perdón la tardanza, ¿reciben STB?' no: una pregunta o una disculpa de cortesía no corrigen nada."""
    if is_question(text):
        return False
    t = norm(text)
    if _ADDITIVE_RE.search(t) and not _EXPLICIT_CORRECTION_RE.search(t):
        return False  # "Perdón, es que también tenemos 50 STB": otro lote, no una corrección
    if additive_quantity(text) is not None:
        return False  # Ronda 6: "Perdón, tengo 30 más", "súmale 30", "me faltaron 30": se suman, no corrigen
    son_not = _SON_NOT_RE.search(t)
    return bool(_CORRECTION_RE.search(t) or _CORRECTION_MORE_RE.search(t)
                or (son_not and not SYMPTOM_HINTS.search(son_not.group(1))))


def correction_quantity(text: str) -> int | None:
    """Cantidad de una corrección: 'perdón, son 30 no 20' -> 30, 'corrijo: 30' -> 30, 'no son 20, son 30' -> 30.
    Solo si, quitando el marcador de corrección, el mensaje habla nada más de la cantidad; el número precedido de
    'no' es el valor viejo."""
    t = norm(strip_campaign_codes(text))
    # Ronda 4: "fueron 30" es "eran 30", "oops" es "ups" y la disculpa al final no es otro dato ("Son 30, me
    # equivoqué", "son 30 no 20 jeje").
    t = re.sub(r"\boops\b", "ups", re.sub(r"\bfueron\b", "eran", t))
    t = _TRAILING_APOLOGY_RE.sub("", t) or t
    rest = _CORRECTION_MARKERS_RE.sub("", re.sub(r"^[^a-z0-9]+", "", t))
    words = re.findall(r"[a-z]+", re.sub(r"\d[\d.,]*", " ", rest))
    if any(w not in _QTY_CORRECTION_WORDS and w not in NUMBER_WORDS for w in words):
        return None
    candidates = quantity_candidates(rest) | {v for _, _, v, art in number_phrases(rest) if not art}
    values: list[int] = []
    for start, _end, value, article in number_phrases(rest):
        if article or value not in candidates:
            continue
        if re.search(r"\b(?:no|en\s+vez\s+de)\s+(?:(?:son|eran|es|era|fueron|serian|tengo|tenemos)\s+)?$",
                     rest[:start]):
            continue  # "no 20", "no son 20", "no tengo 20", "en vez de 20": el valor que se corrige
        values.append(value)
    return values[0] if len(set(values)) == 1 else None


# Petición de cambiar un dato de una solicitud ya registrada: verbo de cambio + dato ("Quiero cambiar la cantidad a
# 50", "¿Me puedes cambiar la ciudad?", "Cambia la ciudad a Zapopan"), "al final son N", "ahora son N", "ya no son N",
# o agregar o quitar unidades ("agrégale 10 más").
_CHANGE_REQUEST_RE = re.compile(
    r"\b(?:cambi(?:ar|a|en|o|e|alo|ala|amos|arle|ale|enle|arla|arlo|ar[ií]a)|modific\w*|actualiz\w*|corregi\w*|"
    r"corrig\w*|edit(?:ar|a|en|alo|ala)|ajust(?:ar|a|en|alo|ala)|reemplaz\w*|sustitu\w*)\b(?:\s+\w+){0,4}?\s+"
    r"(?:(?:la|el|los|las|mi|mis)\s+)?(?:cantidad|ciudad|modelo|marca|tipo|falla|sintomas?|ubicacion|direccion|datos?|"
    r"numero|lote|estado|solicitud|registro|folio|\d+|a\s+\w+)\b"
    r"|^(?:(?:oye|pues|bueno|ah|perdon|disculpa|no)\s*+,?\s*+)*(?:al\s+final|ahora|siempre\s+si|en\s+realidad|ya\s+no)"
    r"\s+(?:son|seran|serian|eran|es|sera|seria|tenemos|tengo|van|iran|estan|estamos)\b"
    r"|\b(?:agreg|anad|sum|aument|quit|rest|reduc)\w*\s+(?:\w+\s+){0,2}?(?:\d+|otr[oa]s?)\b")
# Ronda 4: "Ponle 50", "pon 50 por favor", "Fíjate que son 50", "En lugar de 40 pon 50" también piden el cambio.
_CHANGE_MORE_RE = re.compile(
    r"\b(?:ponle|ponles|ponlo|ponla|ponme|pon)\s+(?:(?:mejor|nada\s+mas|solo|unos?|unas|como)\s+)?\d"
    r"|^(?:(?:oye|pues|bueno|ah|perdon|disculpa|no)\b[\s,]*+)*+(?:fijate|fijese|fijense)\s+que\s+(?:son|eran|es|seran|"
    r"serian|tenemos|tengo|van|estan|estamos)\b"
    r"|\ben\s+lugar\s+de\s+\S+")
# El mensaje dice que es "el mismo lugar" o "la misma ciudad" del lote anterior.
_SAME_PLACE_RE = re.compile(r"^(?:(?:es|son|en|estan|estamos|igual|tambien|ok|si)\s*+,?\s*+)*"
                            r"(?:(?:el|la|en\s+el|en\s+la)\s+)?(?:mism[oa]\s+(?:lugar|ciudad|lado|direccion|sitio|ubicacion)|"
                            r"mismo|misma|igual\s+que\s+(?:antes|el\s+otro|la\s+otra|el\s+anterior)|"
                            r"donde\s+mismo|ahi\s+mismo)(?:\s+que\s+(?:antes|el\s+otro|la\s+otra|el\s+anterior))?[\s.!]*$")
# Ronda 4: "mismo lugar" o "la misma ciudad" en cualquier parte del mensaje ("20 STB que no encienden, mismo lugar").
_SAME_PLACE_ANY_RE = re.compile(r"\b(?:en\s+)?(?:el\s+)?mismo\s+(?:lugar|domicilio|sitio)\b"
                                r"(?!\s+(?:de|del|que)\s+(?!antes|el\s+otro|la\s+otra|el\s+anterior))"
                                r"|\b(?:en\s+)?la\s+misma\s+(?:ciudad|direccion|ubicacion)\b"
                                r"(?!\s+(?:de|del|que)\s+(?!antes|el\s+otro|la\s+otra|el\s+anterior))")
# Afirmación de que una solicitud sigue activa o registrada ("tu solicitud sigue activa", "no la cancelé"): con la
# solicitud cancelada o sin solicitud, el modelo no puede decirlo.
_CLAIMS_ACTIVE_RE = re.compile(
    r"\b(?:solicitud|folio|cotizacion|registro|ram\s*-?\s*\d+)\b[^.]{0,60}?\b(?:sigue|continua|esta|queda|quedo|"
    r"permanece|se\s+mantiene)\s+(?:activa|activo|vigente|registrad[ao]|en\s+proceso|en\s+pie|abierta|abierto)\b"
    r"|\b(?:sigue|continua|permanece)\s+(?:activa|vigente|en\s+proceso|en\s+pie)\b"
    r"|\bno\s+(?:la\s+|lo\s+)?(?:cancele|se\s+cancelo|fue\s+cancelada)\b")


def is_change_request(text: str) -> bool:
    """¿El mensaje pide cambiar un dato ('Quiero cambiar la cantidad a 50', '¿Me puedes cambiar la ciudad?', 'Al final
    son 50 equipos', 'Ahora son 50', 'Cambia la ciudad a Zapopan, Jalisco', 'Ponle 50', 'Fíjate que son 50', 'En
    lugar de 40 pon 50')? Aunque sea pregunta."""
    t = norm(text)
    return bool(_CHANGE_REQUEST_RE.search(t) or _CHANGE_MORE_RE.search(t))


def adds_another_lot(text: str) -> bool:
    """¿El mensaje habla de un lote adicional ('también tenemos 50 STB', 'además hay unas OLT', 'Y 30 ONT ZTE…')?"""
    return bool(_ADDITIVE_RE.search(norm(text)))


def same_place(text: str) -> bool:
    """'Mismo lugar', 'la misma ciudad', 'igual que antes': la ubicación del lote anterior. También dentro de un mensaje
    con otros datos ('20 STB que no encienden, en el mismo lugar')."""
    t = re.sub(r"[*_\"'«»¡!¿?]", " ", norm(text)).strip()
    return bool(_SAME_PLACE_RE.match(t) or _SAME_PLACE_ANY_RE.search(t))


def claims_active_request(text: str) -> bool:
    """¿La respuesta afirma que una solicitud sigue activa o registrada?"""
    return bool(_CLAIMS_ACTIVE_RE.search(norm(text)))


# Ronda 5: el prospecto pide su folio ('¿Cuál es mi folio?', '¿qué folio me tocó?', '¿me recuerdas el número de
# folio?', '¿y mi folio?', 'no encuentro mi folio'). Va sobre el texto normalizado.
_FOLIO_ASK_RE = re.compile(
    r"\b(?:cual|cuales|que)\s+(?:(?:es|era|seria|son|eran|fue)\s+)?(?:(?:el|la|mi|mis|los|las|su|sus)\s+)?"
    r"(?:numero\s+de\s+)?folios?\b"
    r"|\bfolios?\s+(?:me|nos)\s+(?:toco|tocaron|dieron|asignaron|quedo|quedaron)\b"
    r"|\b(?:recuerdas|recuerda|recuerdan|pasas|pasa|pasan|das|da|dan|dices|dice|dicen|confirmas|confirma|confirman|"
    r"mandas|manda|mandan|compartes|comparte|repites|repite)\s+(?:(?:el|mi|mis|los|tu|su)\s+)?(?:numero\s+de\s+)?"
    r"folios?\b"
    r"|\b(?:y|cual)\s+(?:es\s+)?mi\s+(?:numero\s+de\s+)?folio\b|\bmi\s+(?:numero\s+de\s+)?folio\s*+\?"
    r"|\bno\s+(?:tengo|encuentro|veo|ubico|se)\s+(?:cual\s+es\s+)?(?:el|mi)\s+(?:numero\s+de\s+)?folio\b")
_FOLIO_MENTION_RE = re.compile(r"\bfolios?\b|\bram\s*+-?\s*+\d{3,}", re.I)


def asks_for_folio(text: str) -> bool:
    """Ronda 5: ¿el prospecto pide que le recuerden su folio? '¿Cuál es mi folio?' sí; '¿El folio sirve para rastrear?'
    no (pregunta otra cosa)."""
    return bool(_FOLIO_ASK_RE.search(norm(text)))


def mentions_folio(text: str) -> bool:
    """Ronda 5: ¿el mensaje del prospecto habla de un folio ('mi folio es RAM-000777', 'el folio')?"""
    return bool(_FOLIO_MENTION_RE.search(strip_accents(text or "")))


def is_acknowledgment(text: str) -> bool:
    """'Sí', 'ok', 'gracias', 'buenas tardes' o solo emojis."""
    t = norm(text)
    return not re.search(r"[a-z0-9]", t) or bool(_ACK_RE.match(t))


def is_filler(text: str) -> bool:
    """Saludos, agradecimientos, muletillas y evasivas ('Gracias', 'Hola', 'No estoy seguro', 'déjame ver'): no son
    la respuesta a ningún dato. Un mensaje sin letras ni dígitos (solo emojis) también cuenta."""
    t = norm(text)
    if not re.search(r"[a-z0-9]", t):
        return True
    return bool(_FILLER_RE.match(re.sub(r"[*_\"'«»()]", " ", t)))


def is_evasive(text: str) -> bool:
    """¿El mensaje aplaza o evade el dato? ('Déjame ver con mi jefe', 'Lo checo y te aviso', 'Te confirmo mañana',
    'No sé qué tienen', 'Pues no sé, el técnico sabe'). Solo en mensajes cortos: en uno largo, la evasiva puede ser una
    parte menor."""
    t = re.sub(r"[^a-z0-9ñ ]+", " ", norm(text)).strip()
    if not t or len(t.split()) > 14:
        return is_filler(text)
    if is_filler(text):
        return True
    # Ronda 4: "No se prenden" o "No se conectan" son la falla, no el "no sé" evasivo: una evasiva que queda dentro de
    # un síntoma reconocido no cuenta.
    return (any(not _inside_symptom(t, m) for m in _EVASIVE_RE.finditer(t))
            or (bool(_DELEGATE_RE.search(t)) and not SYMPTOM_HINTS.search(t)))


def _inside_symptom(t: str, m: re.Match[str] | None) -> bool:
    """¿La coincidencia `m` (sobre el texto normalizado `t`) queda dentro de un síntoma reconocido ('no se prenden')?"""
    return bool(m) and any(s.start() <= m.start() and m.end() <= s.end() for s in SYMPTOM_HINTS.finditer(t))


def asks_about_lab(text: str) -> bool:
    """¿El mensaje pregunta o comenta sobre la ubicación del laboratorio? ('¿Ustedes están en CDMX?', 'tienen oficina
    en Guadalajara', 'me queda lejos CDMX')."""
    t = re.sub(r"^[^a-z0-9]+", "", norm(text))  # Ronda 6: también con '¿' al inicio ('¿Cubren Monterrey?')
    if _ABOUT_LAB_RE.search(t):
        return True
    # Ronda 7: el lugar va justo después del verbo ('Cubren Monterrey', 'Llegan a Mérida'); antes bastaba un lugar en
    # cualquier parte ('¿Atienden ONT de Megacable en Monterrey?')
    cov = _COVERAGE_RE.match(t)
    if cov and _place_next(t[cov.end():]):
        return True
    for m in _ASK_IF_RE.finditer(t):
        rest = t[m.end():]
        verb = _ASK_IF_PLACE_VERB_RE.match(rest)
        if _ASK_IF_SITE_RE.match(rest) or (verb and _place_next(rest[verb.end():])):
            return True
        # Ronda 8 (r7v-q2-ubic-01): presencia del laboratorio en un lugar ('si tienen técnicos en Monterrey', 'si hay
        # alguien en Monterrey', 'si tienen un punto de recepción en…', 'si trabajan con ISPs de Monterrey'). El envío
        # ('si tienen paquetería a Monterrey') va en _asks_shipping_to.
        presence = _ASK_IF_PRESENCE_RE.match(rest)
        if presence and not _ASK_IF_SHIP_RE.match(rest) and _presence_place(rest[presence.end():]):
            return True
    return False


# Ronda 8 (r7v-q2-ubic-01): verbos de presencia tras 'saber si' y lo que corta la cláusula de la pregunta: una coma o
# un punto, 'que' ('si tienen refacciones para las ONT que tenemos en Puebla') o lo que dice el cliente de sí.
_ASK_IF_PRESENCE_RE = re.compile(r"(?:tienen|hay|cuentan\s++con|trabajan)\s++")
_PRESENCE_STOP_RE = re.compile(r"[,.;:!?¿]|\b(?:que|tengo|tenemos|traigo|traemos|estoy|estamos|somos|soy|mis?|"
                               r"nuestr[oa]s?)\b")


def _presence_place(rest: str) -> bool:
    """Ronda 8 (r7v-q2-ubic-01): ¿la cláusula que sigue al verbo de presencia nombra un lugar en sus primeras seis
    palabras ('técnicos en Monterrey', 'un punto de recepción en Monterrey')? 'garantía', 'refacciones para ZTE' no."""
    stop = _PRESENCE_STOP_RE.search(rest)
    words = (rest[:stop.start()] if stop else rest).split()[:6]
    return bool(words) and find_location(" ".join(words)) is not None


def speaks_own_data(text: str) -> bool:
    """¿El mensaje da datos del propio cliente? No si es una pregunta sin primera persona ('¿También reparan OLT?')."""
    return not is_question(text) or bool(_FIRST_PERSON_RE.search(norm(text))) or _asks_in_first_person(text)


def _asks_in_first_person(text: str) -> bool:
    """Ronda 8 (r7v-q2-ubic-02): ¿el mensaje abre con una pregunta indirecta del propio cliente ('Quería saber si
    reparan 40 ONT … que no encienden', 'Me gustaría saber si…', 'Les pregunto si…', 'Buen día, les quería preguntar
    si…')? Habla en primera persona como 'Quisiera saber si…': lo que cuenta de su lote es dato suyo. El lugar por el
    que pregunta sigue fuera (asks_about_lab y _asks_shipping_to)."""
    t = re.sub(r"^[^a-z0-9]+", "", norm(text))
    return bool(_INDIRECT_Q_RE.match(t) or _INDIRECT_Q_RE.match(_LEAD_IN_RE.sub("", t)))


def split_numbered_answers(text: str) -> dict[int, str]:
    """Respuesta en lista numerada ('1. ONT', '2) Huawei HG8245H', '3.- 200', '4: no encienden') -> {1: 'ONT', ...}.
    También '1 ONT\\n2 Huawei HG8245H\\n3 200' (número y espacio) si TODAS las líneas siguen esa forma, numeradas 1, 2,
    3... Vacío si no hay al menos dos líneas numeradas."""
    out: dict[int, str] = {}
    for line in (text or "").splitlines():
        m = _NUMBERED_LINE_RE.match(line)
        if m and m.group(2):
            n = int(m.group(1))
            if 1 <= n <= 20 and n not in out:
                out[n] = m.group(2)
    if len(out) >= 2:
        return out
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    spaced = [_SPACED_LINE_RE.match(ln) for ln in lines]
    if len(lines) >= 2 and all(spaced) and [int(m.group(1)) for m in spaced if m] == list(range(1, len(lines) + 1)):
        return {int(m.group(1)): m.group(2) for m in spaced if m}
    return _inline_numbered(text or "")


# Marcadores de una lista numerada escrita en una sola línea: "1. ONT, 2. Huawei HG8245H, 3. 40" o "1) ONT 2) Huawei".
_INLINE_MARK_RE = re.compile(r"(?:^|(?<=[\s,;]))([1-9])\s*(?:\.-|\)|\.(?=\s)|:(?=\s)|-(?=\s))\s*")
_LOOSE_MARK_RE = re.compile(r"(?:^|(?<=[\s,;]))([1-9])(?:\.(?=\S)|\s+)")


def _inline_numbered(text: str) -> dict[int, str]:
    """Lista numerada en una sola línea: los marcadores deben empezar en 1 al inicio del mensaje e ir en orden (1, 2,
    3…); el texto de cada dato llega hasta el siguiente marcador. Vacío si no hay al menos dos marcadores."""
    if "\n" in text.strip():
        return {}
    marks: list[re.Match[str]] = []
    for m in _INLINE_MARK_RE.finditer(text):
        if int(m.group(1)) == len(marks) + 1 and (marks or not text[:m.start()].strip()):
            marks.append(m)
    if len(marks) < 2:
        # Ronda 4: marcadores sin signo ("1 ONT, 2 Huawei HG8245H, 3 40, 4 no encienden, 5 Puebla") o con el punto
        # pegado ("1.ONT 2.Huawei HG8245H 3.40"): solo con al menos cuatro, en orden desde el inicio del mensaje.
        loose: list[re.Match[str]] = []
        for m in _LOOSE_MARK_RE.finditer(text):
            if int(m.group(1)) == len(loose) + 1 and (loose or not text[:m.start()].strip()):
                loose.append(m)
        if len(loose) < 4:
            return {}
        marks = loose
    out: dict[int, str] = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        value = text[m.end():end].strip().rstrip(",;").strip()
        if value:
            out[i + 1] = value
    return out if len(out) >= 2 else {}


def single_numbered_answer(text: str) -> tuple[int, str] | None:
    """Una sola línea con el número de la lista que mostró el bot ('3. 200', '3.- 200', '4) no encienden') -> (3,
    '200'). '1.200' (mil doscientos) no: después del punto debe ir un espacio."""
    if "\n" in (text or "").strip():
        return None
    m = _SINGLE_NUMBERED_RE.match(text or "")
    if not m:
        return None
    n = int(m.group(1))
    return (n, m.group(2)) if 1 <= n <= 20 else None


def _singular(word: str) -> str:
    """Singular aproximado de una palabra ya normalizada. Se aplica igual al texto y a los sinónimos de la KB, así que
    basta con que sea consistente: decodificadores -> decodificador, boxes -> box, tarjetas -> tarjeta, onts -> ont."""
    if len(word) > 4 and word.endswith("es") and word[-3] in "rlndzxj":
        return word[:-2]
    if len(word) > 2 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [_singular(w) for w in re.findall(r"[a-z0-9]+", norm(text))]


def equipment_types_mentioned(text: str, kb: KnowledgeBase) -> list[str]:
    """Tipos (OLT/ONT/STB) que el texto menciona por sigla o sinónimo de la KB, en singular o plural. Los códigos de
    campaña (ONT-02) no cuentan: el código dice de qué video viene el cliente, no qué equipo tiene."""
    words = _words(strip_campaign_codes(text, kb.campaigns()))
    hits: list[str] = []
    for code, et in kb.data.get("equipment_types", {}).items():
        for term in [code.lower(), *[norm(x) for x in et.get("synonyms", [])]]:
            tw = _words(term)
            if tw and any(words[i:i + len(tw)] == tw for i in range(len(words) - len(tw) + 1)):
                hits.append(code)
                break
    return hits


_GENERIC_UNITS = {"equipo", "equipos", "pieza", "piezas", "pz", "pzs", "pza", "pzas", "unidad", "unidades", "aparato",
                  "aparatos", "dispositivo", "dispositivos"}


def quantities_by_type(text: str, kb: KnowledgeBase) -> dict[str, int]:
    """Cantidad escrita junto a cada tipo en un mensaje con varios tipos: '20 ONT y 30 STB' -> {'ONT': 20, 'STB': 30}.
    '40 equipos ONT y STB' no asigna nada (40 es el total del lote). Sirve para no tomar la cantidad de un sublote
    como la del lote completo."""
    clean = _mask_model_suffixes(strip_campaign_codes(text, kb.campaigns()))
    out: dict[str, int] = {}
    generic: dict[str, int] = {}  # Ronda 6: '20 piezas de ONT', '20 equipos ONT'
    for m in re.finditer(r"(?<![\w.,])(\d{1,6})\s+((?:[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+\s*){1,4})", clean):
        words = m.group(2).split()
        target = out
        if words and norm(words[0]) in _GENERIC_UNITS:
            words = words[2:] if len(words) > 1 and norm(words[1]) == "de" else words[1:]
            target = generic
        if not words:
            continue
        # Ronda 4: el número no pasa de una conjunción al tipo siguiente ("ONT 20 y STB 30": el 20 no es de las STB).
        cut = next((i for i, w in enumerate(words) if norm(w) in ("y", "e", "o", "mas")), len(words))
        for n in range(1, cut + 1):
            hits = equipment_types_mentioned(" ".join(words[:n]), kb)
            if hits:
                if len(hits) == 1:
                    target.setdefault(hits[0], int(m.group(1)))
                break
    if not out:
        # Ronda 6: '20 de cada una' (o 'de cada tipo') con varios tipos: esa cantidad es de cada uno.
        each = re.search(r"(?<![\w.,])(\d{1,6})\s+(?:[a-z]+\s+){0,2}?de\s+cada\s+(?:una|uno|tipo|clase)\b", norm(clean))
        types = equipment_types_mentioned(clean, kb)
        if each and len(types) > 1:
            out = {t: int(each.group(1)) for t in types}
    if not out:
        # Ronda 4: el número después del tipo ("ONT 20 y STB 30", "ONT: 20, STB: 30", "ONT (20) y STB (30)"). Ronda 6:
        # también "ONT x20 y STB x30"; no una especificación ("ONT 4 puertos", "STB 4K", "ONT 2 bocas").
        for m in re.finditer(r"\b([A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)\s*(?::\s*|\(\s*|[xX×]\s*|\s+)(\d{1,6})(?!\d)(?![\w.,]\d)"
                             r"(?!\s*+(?i:k|puertos?|bocas?|gb|mb|mbps|gbps|lineas?|líneas?|hilos?|v|w|hz|ghz|mhz|"
                             r"pulgadas?|antenas?|canales)\b)", clean):
            hits = equipment_types_mentioned(m.group(1), kb)
            if len(hits) == 1:
                out.setdefault(hits[0], int(m.group(2)))
    # Ronda 6: la cantidad con una unidad genérica ('20 piezas de ONT y 30 de STB', 'Tengo 20 equipos ONT y 30 STB')
    # vale por tipo solo si otro tipo trae la suya: '40 equipos ONT y STB' sigue siendo el total del lote.
    if len(generic) > 1 or any(t not in generic for t in out):
        for t, v in generic.items():
            out.setdefault(t, v)
    return out


def describes_lot(text: str, kb: KnowledgeBase) -> bool:
    """¿El mensaje describe un lote del cliente (tipo de equipo o modelo junto con otro dato: cantidad, modelo o falla)?
    'Tengo unos módems de fibra dañados', '45 ONT ZTE F660', '20 ONT y 30 STB'. Una pregunta sobre el servicio sin
    primera persona ('¿Reparan ONT Huawei?') no."""
    if not speaks_own_data(text):
        return False
    det = deterministic_extract(text, kb, None)
    lot = {k for k in ("equipment_type", "brand_model", "quantity", "symptoms") if k in det}
    if len(equipment_types_mentioned(text, kb)) > 1:
        lot.add("equipment_type")
    return bool(lot & {"equipment_type", "brand_model"}) and len(lot) >= 2


def detect_equipment_type(text: str, kb: KnowledgeBase) -> str | None:
    """OLT/ONT/STB a partir de siglas o sinónimos de la KB. Si hay más de uno ('ONT y STB'), devuelve None (ambiguo):
    el sistema pregunta cuál cotizar primero en lugar de elegir."""
    hits = equipment_types_mentioned(text, kb)
    return hits[0] if len(hits) == 1 else None


_BOTH_RE = re.compile(r"\b(?:ambos|ambas|los\s+dos|las\s+dos|los\s+tres|las\s+tres|todos|todas|de\s+los\s+dos|"
                      r"de\s+las\s+dos|mixtos?|mixtas?|revueltos?|revueltas?)\b")


def says_both(text: str) -> bool:
    """'Ambos', 'son las dos', 'los dos', 'mixto': el cliente insiste en un lote con varios tipos."""
    return bool(_BOTH_RE.search(norm(text)))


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
    """'Huawei HG8245H' si el texto trae una marca y/o un modelo reconocible. Un modelo de la KB tiene prioridad; si
    no hay, se toman los tokens de modelo no listados consecutivos ('ZXV10 B860H'). La marca puede ser de la KB o
    cualquier marca del sector que escribió el cliente ('Nokia G-240W-A', 'V-SOL V1600D'): se conserva tal cual."""
    text = strip_campaign_codes(text, kb.campaigns())
    brand = kb.find_brand(text) or find_sector_brand(text)
    found = kb.analyze_models(text)
    known = found["confirmed"] + found["unconfirmed"]
    model = known[0] if known else _adjacent_span(text, found["unlisted"])
    if not model:
        return None
    if brand and not norm(model).startswith(norm(brand)):
        return sanitize_value(f"{brand} {model}")
    return sanitize_value(model)


def brand_models_mentioned(text: str, kb: KnowledgeBase) -> list[str]:
    """Modelos distintos que nombra el mensaje, en orden: 'Huawei HG8245H y Huawei EC6108V9' -> ['Huawei HG8245H',
    'Huawei EC6108V9']. En un lote mixto (ONT y STB) cada tipo suele traer su propio modelo y no se debe perder
    ninguno."""
    out: list[str] = []
    seen: set[str] = set()
    # Un separador no empieza a la mitad de una racha de espacios ((?!(?<=\s)\s)): si no lo hay desde el primer espacio,
    # tampoco desde los demás, y probar desde cada uno era cuadrático.
    for part in re.split(r"(?!(?<=\s)\s)\s*+(?:[,;/+]|\by\b|\be\b|\bmas\b|\bmás\b)\s*", text or ""):
        bm = detect_brand_model(part, kb) if part.strip() else None
        codes = {norm_code(t) for t in extract_model_tokens(bm)} if bm else set()
        if bm and codes and not codes <= seen:
            out.append(bm)
            seen |= codes
    return out


def models_by_type(text: str, kb: KnowledgeBase) -> dict[str, str]:
    """Ronda 4. Modelo escrito junto a cada tipo en un lote mixto: '20 ONT Huawei HG8245H y 30 STB Huawei EC6108V9' ->
    {'ONT': 'Huawei HG8245H', 'STB': 'Huawei EC6108V9'}. Cada tipo toma el modelo que lo sigue hasta el tipo siguiente.
    El último tipo puede no traer modelo ('ONT Huawei HG8245H 20 y STB 30' -> {'ONT': 'Huawei HG8245H', 'STB': ''}):
    el modelo de en medio es del tipo anterior. Vacío si otro tramo no trae exactamente un modelo ('ONT 20 y STB 30
    Huawei HG8245H': el modelo del final puede ser de los dos): no se adivina."""
    clean = strip_campaign_codes(text, kb.campaigns())
    spans: list[tuple[str, int]] = []
    for m in re.finditer(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", clean):
        hits = equipment_types_mentioned(m.group(0), kb)
        if len(hits) == 1 and (not spans or spans[-1][0] != hits[0]):
            spans.append((hits[0], m.start()))
    if len(spans) < 2 or len({t for t, _ in spans}) != len(spans):
        return {}
    out: dict[str, str] = {}
    for i, (etype, start) in enumerate(spans):
        end = spans[i + 1][1] if i + 1 < len(spans) else len(clean)
        found = brand_models_mentioned(clean[start:end], kb)
        if not found and i == len(spans) - 1:
            out[etype] = ""
        elif len(found) != 1:
            return {}
        else:
            out[etype] = found[0]
    return out


def brand_without_model(text: str, kb: KnowledgeBase) -> str | None:
    """Ronda 4. La marca de un mensaje que no trae modelo ('Quiero cotizar 20 ONT y 30 STB Huawei' -> 'Huawei'): se
    recuerda para no perderla cuando después llegue solo el modelo."""
    clean = strip_campaign_codes(text, kb.campaigns())
    if detect_brand_model(clean, kb):
        return None
    return kb.find_brand(clean) or find_sector_brand(clean)


def is_model_placeholder(value: object) -> bool:
    """Ronda 6 (B2-12): ¿el valor dice que el cliente no sabe o no detalló el modelo, con o sin la marca delante
    ('varios modelos (…)', 'Huawei, varios modelos (…)')? Un modelo real lo reemplaza y no choca con él."""
    v = str(value or "")
    return any(v == p or v.endswith(f", {p}") for p in (UNKNOWN_MODEL, GENERIC_MODEL, MIXED_MODELS))


# Ronda 7 (r6v-Q2-03): la marca dicha de una parte del lote, con negación o de otra cosa ('ninguno es Huawei', 'no
# todos son Huawei', 'algunos ZTE', 'unas son ZTE', 'también hay ZTE', 'ni idea si son Huawei', 'la mayoría Huawei',
# 'compatibles con Huawei', 'para OLT Huawei') no es la marca de todo el lote.
_PARTIAL_BRAND_RE = re.compile(
    r"\b(?:no|ni|ningun[oa]?s?|algun[oa]s?|un[oa]s\s++(?:son|es|de)|otr[oa]s?|tambien|ademas|mayoria|mitad|parte)\b")
# Ronda 8 (r7v-q2-marca-02): 'para', 'tipo' y 'compatibles' acotan la marca solo antes de ella ('para OLT Huawei',
# 'tipo Huawei', 'compatibles con Huawei'); después describen el equipo ('Huawei para fibra', 'Son Huawei tipo
# router').
_PARTIAL_BEFORE_BRAND_RE = re.compile(r"\b(?:compatibles?|para|tipo)\b")
_BRAND_CLAUSE_RE = re.compile(r"[,;.:!?\n]|\s(?:y|e|pero|aunque)\s")
# La negación que va sobre el modelo y no sobre la marca ('Huawei no sé el modelo', 'ZTE ni idea del modelo').
# Ronda 8 (r7v-q2-marca-02): también con 'qué' ('Son Huawei no sé de qué modelo', 'Huawei no sé qué modelo son').
_UNKNOWN_MODEL_NEG_RE = re.compile(
    r"\b(?:no|ni)\s++(?:(?:se|sabemos|sabria|conozco|tengo|tenemos|recuerdo|me\s++acuerdo|traen|tienen|trae|tiene|veo|"
    r"vemos|idea)\s++)?(?:(?:de|del|cual|que|es|el|la|los|las|su|sus)\s++){0,3}(?:modelos?|etiquetas?|numeros?|"
    r"series?)\b")


def _brands_in(text: str, kb: KnowledgeBase) -> dict[str, str]:
    """Marcas que nombra el texto: {forma normalizada: como se escribe ('Huawei', 'TP-Link')}."""
    return {norm(b): b for tok in TOKEN_RE.findall(text) if (b := kb.find_brand(tok) or find_sector_brand(tok))}


def _lot_brands(text: str, kb: KnowledgeBase, lot_type: str | None = None) -> tuple[dict[str, str], set[str], bool]:
    """Ronda 7 (r6v-Q2-03): (marcas que el cliente afirma, marcas que menciona aunque las niegue, ¿alguna mención es
    parcial?). Es parcial la marca en una cláusula con negación o cuantificador (_PARTIAL_BRAND_RE) o con otro tipo de
    equipo que el del lote ('No sé el modelo, la OLT es Huawei' en un lote de ONT)."""
    affirmed: dict[str, str] = {}
    partial = False
    for clause in _BRAND_CLAUSE_RE.split(_mask_negated_models(text)[0]):
        found = _brands_in(clause, kb)
        if not found:
            continue
        other_type = lot_type and any(t not in lot_type for t in equipment_types_mentioned(clause, kb))
        n = _UNKNOWN_MODEL_NEG_RE.sub(" ", norm(clause))
        first = next((m.start() for m in TOKEN_RE.finditer(n) if kb.find_brand(m.group(0))
                      or find_sector_brand(m.group(0))), len(n))
        before = any(m.start() < first for m in _PARTIAL_BEFORE_BRAND_RE.finditer(n))  # Ronda 8 (r7v-q2-marca-02)
        partial = partial or bool(_PARTIAL_BRAND_RE.search(n) or before or other_type)
        affirmed.update(found)
    return affirmed, set(_brands_in(text, kb)), partial


def _placeholder_with_brand(value: str, text: str, kb: KnowledgeBase, lot_type: str | None = None) -> str:
    """Ronda 6 (B2-12): 'Huawei, varios modelos', 'Son de varios modelos, todos Huawei' o 'Huawei, no sé el modelo'
    guardan la marca con el marcador ('Huawei, varios modelos (…)'). Con dos marcas o 'varias marcas' no se elige
    una; la marca negada ('no son Huawei') no cuenta. Ronda 7 (r6v-Q2-03): tampoco la dicha de una parte del lote
    ('Varios modelos, ninguno es Huawei', 'algunos ZTE') ni la de otro equipo ('la OLT es Huawei')."""
    if value not in (MIXED_MODELS, UNKNOWN_MODEL) or re.search(r"\bmarcas?\b", norm(text)):
        return value
    affirmed, _, partial = _lot_brands(text, kb, lot_type)
    return sanitize_value(f"{next(iter(affirmed.values()))}, {value}") if len(affirmed) == 1 and not partial else value


def with_brand(value: str, brand: str | None, kb: KnowledgeBase, text: str = "") -> str:
    """Antepone la marca recordada a un modelo que llegó sin ella ('HG8245H' + 'Huawei' -> 'Huawei HG8245H'). Los
    valores que dicen que el cliente no sabe el modelo y los que ya traen una marca no cambian.
    Ronda 6 (B2-12): 'varios modelos' o 'no sé el modelo' después de 'Quiero cotizar 40 ONT Huawei' guardan la marca
    ('Huawei, varios modelos (…)'), salvo que el mensaje hable de marcas ('son de varias marcas'). Ronda 7
    (r6v-Q2-03): ni si el mensaje nombra otra marca ('Varios modelos, también hay ZTE'), niega la recordada ('no son
    Huawei') o la dice de una parte del lote ('no todos son Huawei'): se guarda el marcador sin marca."""
    if brand and value in (UNKNOWN_MODEL, MIXED_MODELS) and not re.search(r"\bmarcas?\b", norm(text)):
        # Ronda 8 (r7v-q2-marca-02): 'Varios modelos, también Huawei' con Huawei recordada la confirma.
        same = re.sub(rf"\b(?:tambien|ademas)\s++(?=(?:(?:son|es)\s++)?{re.escape(norm(brand))}\b)", " ", norm(text))
        affirmed, mentioned, partial = _lot_brands(same, kb)
        if partial or mentioned - {norm(brand)} or (mentioned and norm(brand) not in affirmed):
            return value
        return sanitize_value(f"{brand}, {value}")
    if (not brand or not value or value in (UNKNOWN_MODEL, GENERIC_MODEL, MIXED_MODELS)
            or kb.find_brand(value) or find_sector_brand(value) or not extract_model_tokens(value)):
        return value
    return sanitize_value(f"{brand} {value}")


def looks_like_brand_model(text: str, kb: KnowledgeBase) -> bool:
    """Marca (de la KB o del sector) o un token alfanumérico con letras y dígitos (HG8245H, C320, MA5800-X7). Un
    número con multiplicador o unidad pegados ('2mil', '1.5mil', '50pzs', '2k') es una cantidad, no un modelo."""
    text = strip_campaign_codes(text, kb.campaigns())
    return (bool(kb.find_brand(text) or find_sector_brand(text))
            or any(MODEL_LIKE_RE.fullmatch(tok) and not _NUMBER_TOKEN_RE.fullmatch(norm(tok))
                   for tok in TOKEN_RE.findall(text)))


# Ronda 7 (r6v-README-07): un código de la KB escrito con o sin separador ('ONT-05', 'ont 05', 'ONT05').
_CODE_SHAPE_RE = re.compile(r"(?<![A-Za-z0-9])(OLT|ONT|STB)[ \t_-]{0,2}+(\d{2,3})(?![A-Za-z0-9])", re.IGNORECASE)


def _model_answer(answer: str, kb: KnowledgeBase) -> str | None:
    """Ronda 7 (r6v-README-07): la respuesta libre a la pregunta de marca y modelo sin lo que no es modelo: un código
    de campaña de la KB ('Huawei ONT-05', 'Huawei, vengo del video ont 05') o jerga de chat ('Huawei BRICK', 'Son
    Huawei ROUTERS'). Si fuera de eso no queda un token con dígitos, queda solo la marca; sin marca, None (el bot vuelve
    a preguntar). Lo demás se guarda tal cual ('Huawei TOPA', 'Huawei 2mil', 'Sagemcom FAST 5366')."""
    stripped = answer.strip()
    known = {norm_code(c) for c in kb.campaigns()}
    plain = _CODE_SHAPE_RE.sub(lambda m: " " * len(m.group(0)) if norm_code(m.group(1) + m.group(2)) in known
                               else m.group(0), stripped)
    if plain == stripped and not any(is_chat_jargon(w) for w in TOKEN_RE.findall(stripped)):
        return stripped
    if extract_model_tokens(plain) or re.search(r"\d", plain):
        return " ".join(plain.split()).strip(" ,.;:") or None
    return kb.find_brand(plain) or find_sector_brand(plain)


def unknown_model_value(text: str, awaiting: str | None) -> str | None:
    """Valor explícito cuando el cliente dice que no sabe la marca y el modelo ('no sé el modelo', 'son genéricas',
    'de varios modelos', 'no tienen etiqueta'). Un 'no sé' suelto solo cuenta si lo que se pidió fue la marca y el
    modelo."""
    t = norm(text)
    if _MIXED_MODELS_RE.search(t) or (awaiting == "brand_model" and _MIXED_BARE_RE.search(t)):
        return MIXED_MODELS
    if _GENERIC_MODEL_RE.search(t):
        return GENERIC_MODEL
    if _UNKNOWN_MODEL_RE.search(t):
        return UNKNOWN_MODEL
    if awaiting == "brand_model" and len(t.split()) <= 8:
        bare = re.sub(r"^[^a-z0-9]+", "", t)
        dont_know = _DONT_KNOW_RE.match(bare)
        if dont_know and not _inside_symptom(bare, dont_know):  # ronda 4: "No se prenden" no es "no sé"
            return UNKNOWN_MODEL
    return None


_LOCATION_LEAD_RE = re.compile(
    r"^\s*(?:(?:nosotros\s+)?(?:estamos|estoy|somos|soy|vivimos|radicamos|nos\s+ubicamos|me\s+ubico|ubicad[oa]s?|"
    r"los\s+equipos\s+est[aá]n|est[aá]n|est[aá])\s+(?:en|de)\s+|(?:en|desde|de)\s+)", re.I)
_NOT_TOPONYM_RE = re.compile(
    r"\b(?:no|s[ií]|se|s[eé]|estoy|estamos|est[aá]|sabe\w*|saber|dec\w+|dig\w+|tengo|tenemos|tiene\w*|quiero|queremos|"
    r"gracias|hola|creo|pienso|todav[ií]a|a[uú]n|luego|despu[eé]s|ahorita|equipos?|onts?|olts?|stbs?|decos?|falla\w*|"
    r"enciende\w*|prende\w*|precio|cu[aá]nto|cotiz\w*|necesito|necesitamos|porque|pero|cuando|donde|como)\b", re.I)
# Palabras comunes que no forman nombres de lugar: pronombres, deícticos, verbos de aplazamiento, tiempo, personas y
# lugares genéricos ("Déjame ver con mi jefe", "Es en el norte", "Aquí mismo", "En mi casa", "Te confirmo mañana").
_NON_PLACE_WORDS = {
    "me", "te", "se", "le", "les", "lo", "nos", "mi", "mis", "tu", "tus", "su", "sus", "yo", "usted", "ustedes",
    "aqui", "aca", "alla", "alli", "ahi", "cerca", "lejos", "mismo", "misma", "norte", "sur", "oriente", "poniente",
    "este", "oeste", "centro", "zona", "rumbo", "lado", "por", "es", "son", "era", "eran", "espera", "esperame",
    "espereme", "dejame", "deja", "dejeme", "checo", "checa", "checar", "aviso", "avisa", "avisar", "confirmo",
    "confirma", "confirmar", "digo", "dice", "dijo", "paso", "pasa", "veo", "ve", "ver", "reviso", "revisar",
    "pregunto", "preguntar", "pregunta", "voy", "vamos", "ando", "andamos", "mando", "mandamos", "llevo", "ocupo",
    "puedo", "puede", "manana", "hoy", "ayer", "rato", "tantito", "momento", "segundo", "semana", "tarde", "noche",
    "temprano", "pronto", "jefe", "jefa", "tecnico", "ingeniero", "encargado", "encargada", "casa", "oficina",
    "trabajo", "bodega", "empresa", "almacen", "sucursal", "local", "taller", "lugar", "domicilio", "negocio",
    "planta", "laboratorio", "ok", "nada", "todo", "todos", "bien", "mal", "verdad", "idea", "seguro", "segura",
    "bueno", "pues", "ya", "tambien", "igual", "otra", "otro", "cosa", "eso", "esto", "ese", "esa", "que", "y",
    "porfa", "favor", "ahorita", "orita", "luego", "despues", "aprox", "aproximadamente", "unos", "unas", "dato",
    "datos", "ciudad", "estado", "info", "informacion", "direccion", "perdon", "disculpa", "disculpe", "tardanza",
    "demora", "retraso", "junta", "reunion", "foto", "fotos", "manejando", "ocupado", "ocupada", "lugares",
    # ronda 3: lugares genéricos de una empresa ("En nuestras oficinas", "En el nodo", "En la matriz")
    "oficinas", "instalaciones", "nodo", "nodos", "corporativo", "central", "site", "sitio", "matriz", "sucursales",
    "bodegas", "almacenes", "plantas", "cliente", "clientes", "torre", "caseta", "rack", "cuarto", "edificio", "noc",
    # varios lugares a la vez: no es una ciudad ("En varios lados", "En diferentes ciudades", "Nacional")
    "varios", "varias", "diferentes", "distintos", "distintas", "lados", "ciudades", "estados", "nacional", "pais",
    "republica",
    # ronda 4 (B2-01): lugares de operación sin ciudad ("En campo", "En el CEDIS", "En el data center", "En el POP")
    "campo", "cedis", "pop", "hub", "telepuerto", "data", "center", "datacenter",
    # Ronda 6 (B1-03): una despedida con firma no es la ubicación ("Saludos, Juan Hidalgo", "Atte. Ana Morelos")
    "saludos", "saludo", "atentamente", "atte", "cordialmente", "bendiciones", "antemano", "atento", "atenta",
    "quedo"}
_PLACE_CONNECTORS = {"de", "del", "la", "las", "el", "los", "san", "santa", "santo", "y"}
# Presentación de una persona como respuesta ('Soy Juan Pérez', 'Me llamo Ana', 'Habla el Ing. Ruiz', 'Somos
# Telecable'): no es una ubicación. 'Soy de Tehuacán' y 'Somos de Tlaxcoapan' sí lo son.
_PERSON_ANSWER_RE = re.compile(
    r"^\W*(?:(?:hola|buen[oa]s(?:\s+(?:dias|tardes|noches))?|buen\s+dia|que\s+tal)\W+)*"
    r"(?:soy|somos|me\s+llamo|mi\s+nombre\s+es|habla|le\s+escribe|les\s+escribe|te\s+escribe|atte|atentamente)\b"
    r"(?!\s+(?:de|del|desde|en)\b)")


def _toponym(text: str) -> str | None:
    """Ciudad no listada escrita como respuesta a la pregunta de ubicación ('En Tehuacán', 'Tlaxcoapan, Hgo').
    None si no parece un nombre de lugar: verbos, saludos, evasivas, deícticos ('aquí mismo', 'por allá'), pronombres
    ('en mi casa'), dígitos, solo números escritos con letra ('mil'), una presentación ('Soy Juan Pérez') o una marca
    del sector ('Huawei ASAP')."""
    t = _LOCATION_LEAD_RE.sub("", text.strip()).strip(" .,;")
    if (not t or re.search(r"\d", t) or _NOT_TOPONYM_RE.search(t) or is_evasive(text)
            or _PERSON_ANSWER_RE.match(norm(text)) or find_sector_brand(t)
            or starts_with_sign_off(t)):  # Ronda 6 (B1-03): 'Excelente día, Pedro Guerrero' es una firma
        return None
    words = t.split()
    if not 1 <= len(words) <= 6 or not re.fullmatch(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ.,' -]+", t):
        return None
    plain = [w for w in re.findall(r"[a-zñ]+", norm(t))]
    if any(w in _NON_PLACE_WORDS for w in plain):
        return None
    content = [w for w in plain if w not in _PLACE_CONNECTORS]
    if not content or all(w in NUMBER_WORDS for w in content) or max(len(w) for w in content) < 3:
        return None
    return t


_AMBIGUOUS_STATE_ABBR = {"son": "Sonora", "sin": "Sinaloa", "ver": "Veracruz", "mor": "Morelos", "col": "Colima",
                         "tab": "Tabasco", "camp": "Campeche", "zac": "Zacatecas", "nay": "Nayarit",
                         "gro": "Guerrero", "pue": "Puebla"}
_LISTED_CITIES = set(MX_CITIES.values())


def _client_location(text: str) -> str | None:
    """find_location, sin tomar como estado una abreviatura que en realidad es una palabra ('perdón, son 30' no es
    Sonora; 'ok, sin señal' no es Sinaloa): sin punto y seguida de otra palabra, es la palabra."""
    loc = find_location(text)
    if not loc or loc in _LISTED_CITIES:
        return loc
    t = norm(text)
    for abbr, state in _AMBIGUOUS_STATE_ABBR.items():
        if (loc.endswith(state) and not re.search(rf"\b{norm(state)}\b", t)
                and re.search(rf",\s*{abbr}\s+[a-z0-9¿?]", t) and not re.search(rf"\b{abbr}\.", t)):
            return None
    return loc


# Negación de un modelo o una marca: 'no es F660, es F670L', 'son F670L, no F660', 'no son ZTE F660', 'en vez del
# F660'. Lo que sigue (marca y modelo, sin cruzar una coma) es el valor que el cliente descarta.
_MODEL_NEGATION_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:no|ni|en\s+vez\s+del?|en\s+lugar\s+del?)\s+(?:(?:es|son|era|eran|fue|fueron|tengo|tenemos|"
    r"ser[ií]an?)\s+)?(?:(?:el|la|los|las|un|una|unos|unas)\s+)?(?:modelos?\s+)?", re.I)


def _mask_negated_models(text: str) -> tuple[str, list[str]]:
    """(texto con la marca y el modelo negados en blanco, marcas y modelos negados). 'no es F660, es F670L' -> ('no es
    , es F670L' con F660 en blanco, ['F660']): el modelo que el cliente descarta no es su modelo ni respalda lo que
    extraiga el modelo de lenguaje. 'No encienden' o 'no sé el modelo' no tocan nada."""
    text = text or ""
    out, negated = text, []
    for m in _MODEL_NEGATION_RE.finditer(text):
        pos = m.end()
        span = re.match(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*(?:[ \t]+[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*){0,2}",
                        text[pos:])
        if not span:
            continue
        models = {norm_code(t) for t in extract_model_tokens(span.group(0))}
        for tok in TOKEN_RE.finditer(span.group(0)):
            code = norm_code(tok.group(0))
            if code not in models and not find_sector_brand(tok.group(0)):
                break
            negated.append(tok.group(0))
            out = out[:pos + tok.start()] + " " * len(tok.group(0)) + out[pos + tok.end():]
    # Ronda 6 (B1-17): la negación pospuesta ('F660 no, son F670L', 'Las F660 no, son F670L', 'F660 no sino F670L').
    # 'Las F660 no encienden' no niega nada: al 'no' le sigue la falla, no una pausa.
    models = {norm_code(t) for t in extract_model_tokens(text)}
    for tok in TOKEN_RE.finditer(text):
        if norm_code(tok.group(0)) in models and _POST_NEGATION_RE.match(text, tok.end()):
            negated.append(tok.group(0))
            out = out[:tok.start()] + " " * len(tok.group(0)) + out[tok.end():]
    return out, negated


# 'F660 no' al final queda fuera: puede ser una muletilla de pregunta ('son F660 no').
_POST_NEGATION_RE = re.compile(r"[ \t]++no\b[ \t]*+(?:[,.;:!]|sino\b)", re.I)
# Ronda 7 (r6v-Q2-04): la negación que acompaña una suma de modelos no es una corrección: 'No es el F660 solamente,
# también el F670L', 'No son F660 nada más, hay F670L', 'F660 no, también F670L', 'No todas son F660, algunas son
# F670L', 'Las F660 no, pero las F670L tampoco encienden'. Va sobre el texto normalizado (con sus signos).
_ADDED_MODEL_RE = re.compile(
    r"\bno\s++(?:[a-z0-9-]++\s++){0,3}?(?:solo|solamente|nada\s++mas|nomas|unicamente|puros?|puras?)\b"
    r"|\bno\s++(?:son\s++)?tod[oa]s\b")
# Ronda 8 (r7v-q2-marca-01): 'también', 'además', 'aparte' o 'tampoco' solo suman un modelo junto al modelo nuevo
# ('también el F670L', 'también hay F670L', 'las F670L tampoco encienden', 'F670L también'); 'es el F670L, también
# ZTE' o '… Además estamos en Saltillo' hablan de otro dato.
_ADDED_CUE_RE = re.compile(r"\b(?:tambien|tampoco|ademas|aparte|igual\s++hay)\b")


def _adds_model(t: str, new_codes: set[str]) -> bool:
    """Ronda 8 (r7v-q2-marca-01): ¿una señal de suma va junto a un modelo nuevo en la misma cláusula (`t`, texto
    normalizado)? Antes del modelo, a lo más tres palabras; después, 'tampoco' o un 'también' que cierra la cláusula."""
    for m in _ADDED_CUE_RE.finditer(t):
        after = re.split(r"[,.;:!?]", t[m.end():], maxsplit=1)[0].split()[:3]
        if any(norm_code(w) in new_codes for w in after):
            return True
        before = re.split(r"[,.;:!?]", t[:m.start()])[-1].split()[-2:]
        closes = m.group(0) == "tampoco" or not re.split(r"[,.;:!?]", t[m.end():], maxsplit=1)[0].strip()
        if closes and m.group(0) in ("tampoco", "tambien") and any(norm_code(w) in new_codes for w in before):
            return True
    return False


def corrects_brand_model(text: str, old: str, kb: KnowledgeBase) -> bool:
    """Ronda 6 (B1-17): ¿el mensaje niega el modelo guardado y afirma otro, aunque no diga 'corrijo' ni 'perdón'? ('No
    es el F660, es el F670L', 'El modelo es F670L, no F660', 'No F660, F670L', 'Son ZTE F670L, no F660', 'F660 no,
    son F670L'). Es una corrección del modelo: el nuevo reemplaza al guardado. Una pregunta no corrige nada."""
    old_codes = {norm_code(t) for t in extract_model_tokens(old or "")}
    if not old_codes or is_question(text) or _ADDED_MODEL_RE.search(norm(text)):  # Ronda 7 (r6v-Q2-04): suma
        return False
    masked, negated = _mask_negated_models(strip_campaign_codes(text, kb.campaigns()))
    if not old_codes & {norm_code(x) for x in negated}:
        return False
    new_codes = {norm_code(t) for t in extract_model_tokens(detect_brand_model(masked, kb) or "")}
    return bool(new_codes) and not new_codes & old_codes and not _adds_model(norm(text), new_codes)


# Número de un sufijo de modelo o de un código escrito con espacio ('AN5516 01', 'ONT 02', 'GE 1'): no es cantidad.
_MODEL_SUFFIX_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9])((?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{3,}|OLT|ONT|STB|ONU)(\s+)(0\d)\b"
    r"|(?<![A-Za-z0-9])((?:GE|FE|XGE|PON|GPON|EPON|ETH|LAN|WAN))(\s+)(\d{1,2})\b", re.I)


def _mask_model_suffixes(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        head, sep, num = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(4), m.group(5), m.group(6))
        return head + sep + " " * len(num)
    return _MODEL_SUFFIX_NUM_RE.sub(repl, text or "")


_LEADING_QTY_RE = re.compile(
    # Ronda 8 (r7v-cantidad-04): también 'Ya son 30 y …' y 'Son 30 pero …'.
    rf"^\s*(?:(?:ya|son|serian|unos|unas|como|aprox(?:imadamente)?|tenemos|tengo)\s+)*"
    rf"(\d{{1,3}}(?:[.,]\d{{3}})+|\d+|(?:(?:{_NUMBER_WORDS_RE})(?:\s+y\s+|\s+))*(?:{_NUMBER_WORDS_RE}))"
    r"\s*(?:(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|olts?|stbs?|decos?|tarjetas?)\s*)?"
    r"(?:,\s*|\s+que\s+|\s+y\s+|\s+pero\s+|\s+(?=(?:no|ya|se)\s))")
_BARE_OWN_QTY_RE = re.compile(
    r"^\s*(?:tengo|tenemos|traigo|traemos|son|serian|seran)\s+(?:unos?\s+|unas\s+|como\s+|aprox(?:imadamente)?\s+)?"
    r"\d{1,6}\s*(?:pzs?|pzas?|piezas?|unidades?|equipos?)?\s*(?:aprox(?:imadamente)?)?"
    # Ronda 6: una risa o una muletilla al final ('Son 30 jaja', 'Son 30 eh') no es otro dato.
    # Ronda 7 (Q1-04): también con la coma que la separa de otra cláusula ('Son 30, no encienden' sin la falla).
    r"(?:[\s,]*+(?:j[aej]{3,}+|eh|we|wey|guey)\b)?[\s.,;!]*+$")
# Ronda 7 (Q1-04): la cantidad propia en su propia cláusula, junto con otro dato ('Son 30. No encienden', 'Tengo 30.
# Puebla, Puebla', 'Son 30, no encienden'). Con otra cantidad guardada, el calificador pregunta cuál vale en lugar de
# ignorarla en silencio, como con 'Son 30 ONTs'.
_OWN_QTY_CLAUSE_SPLIT_RE = re.compile(r"(?:[.;!](?!\d)|\n|,(?!\d))++")


def _own_qty_clause(text: str, strict: bool = False) -> int | None:
    """'Son 30. No encienden' -> 30: una sola cláusula del mensaje es 'son/tengo/tenemos N' (con su unidad o una risa
    a lo más). None con una sola cláusula (eso ya lo lee find_quantity), si el resto del mensaje trae otra cifra que
    podría ser la cantidad o si el mensaje es una corrección ('Ay perdón, son 30': la resuelve la captura). `strict`
    (sin dato pendiente): el resto no trae ningún número ('Es un lote de 2018, son 40' sigue sin cantidad)."""
    if len(text) > 300:
        return None
    parts = [p for p in _OWN_QTY_CLAUSE_SPLIT_RE.split(text) if p.strip()]
    if len(parts) < 2:
        return None
    own = [p for p in parts if _BARE_OWN_QTY_RE.match(norm(p))]
    if len(own) != 1:
        return None
    rest = text.replace(own[0], " ", 1)
    value = find_quantity(own[0], awaiting=True)
    if value is None or is_correction(text) or not _lot_beside_part(value, rest):
        return None
    if strict and any(not art for *_, art in number_phrases(norm(rest))):
        return None
    return value


# Ronda 8 (r7v-cantidad-12): el resto del lote ('Son 5, las demás bien', 'Son 5 y el resto parpadea'): la cifra es
# una parte del lote, no su cantidad.
_REST_OF_LOT_RE = re.compile(r"\b(?:(?:las|los)\s++(?:demas|restantes|otr[oa]s)|el\s++resto|lo\s++demas)\b")
# Una segunda cifra con su propio verbo ('Son 30. Tengo 10 que no encienden') es otra cláusula de cantidad: la
# resuelve la captura (ronda 7), no se toma como parte del lote.
_OWN_VERB_NUMBER_RE = re.compile(r"\b(?:tengo|tenemos|traigo|traemos|son|eran|serian|seran|hay)\s++"
                                 r"(?:(?:como|unos|unas)\s++)?\d")


def _lot_beside_part(value: int, rest: str) -> bool:
    """Ronda 8 (r7v-cantidad-04, r7v-cantidad-12): ¿`value` puede ser la cantidad del lote junto con lo que dice el
    resto del mensaje? Sí si el resto no trae otra cifra ni habla del resto del lote ('Son 30. No encienden'), o si
    sus cifras son menores y cuentan los que fallan ('Son 30 y 5 no encienden', 'Son 30. 5 no encienden'). No si el
    resto trae una cifra igual o mayor ('Son 3 y 30 no encienden'), una cifra con su propio verbo ('Son 30. Tengo 10
    que no encienden') ni si habla del resto ('Son 5, las demás bien')."""
    others = quantity_candidates(rest)
    nrest = norm(rest)
    if not others:
        return not _REST_OF_LOT_RE.search(nrest)
    return (all(v < value for v in others) and bool(SYMPTOM_HINTS.search(rest))
            and not _OWN_VERB_NUMBER_RE.search(nrest) and not _REST_OF_LOT_RE.search(nrest))


# Ronda 5: la cantidad al final, después de otro dato ('ZTE F670L, son 80', 'Huawei, tenemos 80', 'Huawei son 80'): es
# del cliente aunque el mensaje no empiece con ella. Lo que va antes es la respuesta al dato que se pidió. 'no son 80'
# no cuenta.
_TRAILING_OWN_QTY_RE = re.compile(
    r"(?:[,;]\s*+|(?<!\bno)\s++)(?:y\s+)?(?:son|tenemos|tengo|traigo|traemos|hay|ser[ií]an|ser[aá]n)\s++"
    r"(?:unos?\s++|unas\s++|como\s++|aprox(?:imadamente)?\s++)?(\d{1,6})\s*+"
    r"(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|olts?|stbs?|decos?|tarjetas?)?\s*+(?:aprox(?:imadamente)?)?"
    r"[\s.!]*+$", re.I)
_SYMPTOM_PREFIX_QTY_RE = re.compile(
    rf"^\s*(?:(?:son|serian|unos|unas|como|aprox(?:imadamente)?|tenemos|tengo)\s+)*"
    rf"(?:\d[\d.,]*|(?:(?:{_NUMBER_WORDS_RE})(?:\s+y\s+|\s+))*(?:{_NUMBER_WORDS_RE}))"
    r"\s*(?:(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|olts?|stbs?|decos?|tarjetas?)\s*)?(?:,\s*|que\s+|y\s+)?$")
# Ronda 7 (c052, ronda 5): 'son 30 y no encienden', 'serían 30, no encienden': la cantidad de todo el lote, dicha con
# 'son' y seguida de 'y' o de coma, es un dato aunque no sea la ya tomada ('3 que no encienden' sí puede ser una
# parte del lote y se queda en la falla).
# Ronda 8 (r7v-cantidad-04): también 'Tengo 30 y …', 'Tenemos 30 y …', 'Ya son 30 y …' y 'Son 30 pero …'; 'tengo 3 que
# no encienden' sigue siendo una posible parte del lote.
_SYMPTOM_PREFIX_LOT_QTY_RE = re.compile(
    rf"^\s*+(?:ya\s++)?(?:(?:en\s++total|total)\s++)?(?:son|serian|eran|fueron|tengo|tenemos)\s++"
    rf"(?:(?:como|unos|unas|aprox(?:imadamente)?)\s++)?(?:\d{{1,3}}(?:[.,]\d{{3}})++|\d++|(?:{_NUMBER_WORDS_RE}))"
    r"\s*+(?:(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|olts?|stbs?|decos?|tarjetas?)\s*+)?(?:,|\by|\bpero)\s*+$")
# Ronda 8 (r7v-cantidad-04): la cantidad del lote y, en seguida, cuántos fallan ('Son 30 y 5 no encienden', 'son 30, 5
# no encienden'): la falla empieza en la parte ('5 no encienden'). Va sobre el texto original (sin normalizar).
_LOT_THEN_PART_RE = re.compile(
    r"^\s*+(?:ya\s++)?(?:son|ser[ií]an|eran|fueron|tengo|tenemos)\s++(?:(?:como|unos|unas)\s++)?"
    r"(?P<n>\d{1,3}(?:[.,]\d{3})++|\d++)\s*+"
    r"(?:(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|olts?|stbs?|decos?|tarjetas?)\s*+)?(?:,|\by\b|\bpero\b)\s*+(?=\d)",
    re.I)
# Ronda 7 (README-10, propuesta de Q1): 'Me falló, son 30' corrige la cantidad; 'falló' ahí no es la falla del equipo.
# Se borra (con espacios, para conservar las posiciones) antes de buscar el síntoma; 'Me falló la fuente' sí es falla.
_MISCOUNT_RE = re.compile(
    r"\bme\s++fall[oó](?:\s++(?:la\s++cuenta|el\s++conteo))?\s*+[,.;:!]?\s*+"
    r"(?:(?:son|eran|ser[ií]an|fueron|tengo|tenemos)\s++)?(?:(?:como|unos|unas)\s++)?\d[\d,]*+"
    r"(?:\s*+(?:pzs?|pzas?|piezas?|unidades?|equipos?|onts?|olts?|stbs?|decos?|tarjetas?)\b)?"
    # Ronda 8 (r7v-cantidad-03): solo el recuento que cierra su cláusula; en 'La ONT me falló, 3 no encienden' o 'Ya me
    # falló, son 3 las que no encienden' la cifra cuenta los equipos que fallan y se queda en la falla.
    r"(?=\s*+(?:[,.;:!?]|$|(?:y|e|pero)\b))", re.I)
# Ronda 8 (integración, r7v-cantidad-03): 'Ya me falló, son 3 las que no encienden': el 'me falló' que abre el mensaje
# y va seguido de una cuenta es la disculpa de quien escribe, no la falla; la cuenta con la falla se queda.
_MISCOUNT_LEAD_RE = re.compile(
    r"^\W*+(?:(?:ya|ay|uy|ups|perd[oó]n)\b[\s,]*+)?me\s++fall[oó]\s*+[,.;:!]\s*+"
    r"(?=(?:(?:son|eran|ser[ií]an|fueron|tengo|tenemos)\s++)?(?:(?:como|unos|unas)\s++)?\d)", re.I)


def _without_miscount(text: str) -> str:
    """El texto con 'Me falló, son 30' (y el 'Ya me falló,' que abre una cuenta) borrado con espacios (misma
    longitud)."""
    blank = lambda m: " " * len(m.group(0))  # noqa: E731
    return _MISCOUNT_LEAD_RE.sub(blank, _MISCOUNT_RE.sub(blank, text or ""))


# Cláusula que habla de quien escribe y no del equipo: dónde está o qué hace ('estoy con un cliente', 'andaba
# ocupado', 'no estoy en la oficina'), lo que tiene que hacer ('lo tengo que checar', 'lo veo con el ingeniero') o que
# no vio el mensaje ('se me pasó', 'no había visto el mensaje'). 'Estoy teniendo cortes' sí describe la falla.
_SPEAKER_CLAUSE_RE = re.compile(
    r"^(?:(?:ahorita|orita|ahora|todavia|aun|ya|perdon|disculpa|disculpe|sorry|es\s+que|pues|y|oye|mira|apenas|"
    r"recien|hasta\s+(?:ahorita|ahora))\s+)*(?:no\s+)?"
    r"(?:(?:estoy|estaba|ando|andaba|andamos|andabamos|sigo|seguia|voy|iba|vengo|me\s+encuentro)\b"
    r"(?!\s+(?:teniendo|viendo|notando|detectando|presentando|recibiendo))"
    r"|(?:(?:lo|la|los|las)\s+)?(?:tengo|tenemos|tendria|tendriamos)\s+que\b"
    r"|(?:lo|la|los|las)\s+(?:veo|vemos|checo|checamos|reviso|revisamos|consulto|consultamos|pregunto|preguntamos)\b"
    r"|se\s+me\s+(?:paso|olvido|fue|cruzo)\b|(?:habia|he|hemos)\s+(?:visto|leido)\b"
    # Ronda 6 (B1-06): 'no las he revisado', 'es que no las he visto' (sin nada después: 'No las he visto encender'
    # sí es la falla), 'apenas vi el mensaje'
    r"|(?:(?:lo|la|los|las)\s+)?(?:habia|he|hemos|habiamos)\s+(?:visto|leido|revisado|checado|abierto|probado)\s*+$"
    r"|(?:vi|lei)\s+(?:el|tu|su)\s+mensaje\b"
    # Ronda 5: que ahora no puede atender ('ahorita no puedo contestar', 'Ahorita no puedo'); 'No puedo hablar por el
    # puerto de voz' sigue siendo la falla.
    r"|(?:puedo|podemos)(?:\s+(?:contestar|hablar|atender|responder))?\s*+$"
    # Ronda 6 (B1-06): dónde están los equipos, sin decir qué les pasa ('Están en bodega', 'Las tenemos en el
    # almacén'); 'Están en bodega y ya no prenden' sí trae la falla.
    r"|(?:(?:estan|siguen)\s+(?:guardad[oa]s\s+)?|(?:las|los)\s+(?:tenemos|tengo)\s+)en\s+(?:(?:la|el|una|un|nuestra|"
    r"nuestro|mi)\s+)?(?:bodega|almacen|oficina|sucursal|matriz|planta|site|nodo|taller|cuarto)\s*+$)")
# Ronda 7 (r6v-Q2-02): el verbo de quien escribe seguido de la falla describe la falla y no es una evasiva: 'pero ando
# sin servicio', 'pero sigo sin poder entrar', 'y voy perdiendo la configuración', 'y tengo que reiniciarlas'. 'Ando
# sin tiempo', 'Lo tengo que checar' o el pasado ('andaba sin señal', una disculpa) siguen siendo de quien escribe.
# Ronda 8 (r7v-q2-sint-02): tras 'sin', solo lo que le falta al equipo ('sin servicio', 'sin poder entrar', 'sin
# acceso a la configuración'); 'pero estoy sin técnico esta semana' o 'sin la info completa' son de quien escribe.
_SPEAKER_FAILURE_RE = re.compile(
    r"^(?:(?:ahorita|orita|ahora|todavia|aun|ya|pues)\s++)*+"
    r"(?:(?:estoy|estamos|ando|andamos|sigo|seguimos|seguia|seguiamos|voy|vamos)\s++(?:"
    r"sin\s++(?:(?:el|la|los|las|nada\s++de)\s++)?(?:servicio|senal|internet|conexion|conectividad|navegacion|navegar|"
    r"red|wifi|linea|tono|voz|imagen|video|audio|sonido|canales|television|tv|datos|ip|enlace|sincron[a-z]*+|luz|"
    r"luces|energia|corriente|respuesta|funcionar|levantar|registrar|autenticar|prender|encender|conectar|"
    r"poder\s++[a-z]++|acceso\s++(?:a\s++)?(?:la\s++|el\s++|los\s++|las\s++)?(?:configuracion|gestion|pagina|web|"
    r"interfaz|internet|red|equipos?|onts?|olts?|stbs?|router|modem))\b"
    r"|con\s++(?:(?:el|la|los|las)\s++)?(?:mism[oa]s?\s++)?(?:problemas?|fallas?|errore?s?|detalles?)\b"
    r"|perdiendo\b|batallando\b)"
    r"|(?:(?:lo|la|los|las|les)\s++)?(?:tengo|tenemos)\s++que\s++(?:volver\s++a\s++)?(?:reinici|resete|apag|prend|"
    r"encend|desconect|reconect|conect|configur|reconfigur|dar(?:les|las|los)?\s++(?:reset|de\s++alta)))")
# En la cola de una cláusula ('Las reinicio pero sigo igual'), 'sigo igual' también es la falla. Ronda 8
# (r7v-q2-sint-02): 'y ando igual de ocupado' no ('igual de mal' sí).
_SPEAKER_SAME_RE = re.compile(r"^(?:(?:todavia|aun|pues)\s++)*+(?:sigo|seguimos|siguen|sigue|ando|andamos|estoy|"
                              r"estamos)\s++igual\b(?!\s++de\s++(?!mal\b))")
# Ronda 7 (r6v-Q2-02): 'no sale video', 'no se ven las fotos', 'sin imagen' hablan de la imagen del equipo, no de las
# fotos que manda quien escribe.
_MEDIA_FAILURE_RE = re.compile(
    r"\b(?:no|ni)\s++(?:(?:se|le|les|me|nos)\s++)?(?:sale|salen|ve|ven|hay|da|dan|muestra|muestran|aparece|aparecen|"
    r"carga|cargan|reproduce|reproducen|pasa|pasan|transmite|transmiten)\b|\bsin\s++(?:video|imagen|imagenes)\b")
# Palabras que no describen ninguna falla: artículos, pronombres, muletillas y respuestas vagas ('varias cosas', 'lo
# normal', 'lo de siempre', 'un poco de todo'). Ronda 5: también cortesías, medios de contacto y momentos ('muy
# amable', 'WhatsApp', 'mañana sí'): solos no describen la falla ('Se apagan en la noche' sí, por 'apagan').
_NON_SYMPTOM_WORDS = frozenset("""
a al de del el la los las lo un una unos unas y e o u en con por para que se su sus mi mis le les me te nos es son
esta estan este esto eso esa ese estos esas ahi aqui alla ya pues bueno mas menos como pero si no ni muy verdad poco
cosa cosas normal normales tipico tipica tipicos tipicas comun comunes usual usuales general siempre detalle detalles
varias varios muchas muchos algunas algunos todo toda todos todas nada algo mismo misma mismos mismas tal asi otra
otras otro otros sorry ok oye mira mire fijate hola buenas okay va sale listo claro perdon disculpa disculpe gracias
encargo amable amables atento atenta atentos atentas
whatsapp whats wa correo mail email telefono tel cel celular numero hoy manana mananas tarde tardes noche noches
luego despues rato ahorita orita ahora
""".split())
# Una cláusula sobre las fotos ('Ahí van las fotos', 'En las fotos se ve', 'Te mando foto de la etiqueta') no
# describe la falla si solo dice eso.
_MEDIA_WORDS = frozenset("""
foto fotos video videos imagenes adjunto adjuntos archivo archivos etiqueta etiquetas van va mando manda envio paso
ve ven mira checa revisa
mande mandamos mandaron envie enviamos enviaron pase pasamos acabo
""".split())  # Ronda 6 (B1-06): también en pasado ('Ya te mandé las fotos', 'Te mandé fotos')
# Ronda 5: una presentación de quien escribe ('Mi nombre es Laura', 'Soy Juan Pérez de ISP Ejemplo', 'Habla el Ing.
# Ruiz', 'Atentamente, Juan Hidalgo') no describe ninguna falla. Va sobre las palabras normalizadas de la cláusula.
_INTRO_CLAUSE_RE = re.compile(
    r"^(?:(?:hola|buen[oa]s|buen|dias?|tardes|noches|que|tal|y|pues|bueno|ok|mucho|gusto)\s++)*+"
    r"(?:soy|somos|me\s+llamo|nos\s+llamamos|mi\s+nombre\s+es|nuestro\s+nombre\s+es|habla|hablas\s+con|"
    r"(?:le|les|te)\s+(?:escribe|saluda)|atte|atentamente|saludos|de\s+parte\s+de|trabaj(?:o|amos)\s+(?:en|para))\b")
# Lo que completa la presentación en la cláusula siguiente: el área o la empresa ('Mi nombre es Laura, de compras'),
# el puesto ('…, encargada de sistemas') o una cortesía ('…, a sus órdenes').
_INTRO_TAIL_RE = re.compile(
    r"^(?:y\s+)?(?:(?:soy|somos|estoy|trabajo|trabajamos)\s+)?(?:de|del|desde|en|para)\s"
    r"|^(?:(?:el|la|tu|su)\s+)?(?:encargad[oa]|gerente|jef[ea]|responsable|coordinador[a]?|ingenier[oa]|ing|lic|"
    r"licenciad[oa]|tecnic[oa]|supervisor[a]?|director[a]?|comprador[a]?|administrador[a]?|area|departamento|depto|"
    r"compras|sistemas|soporte|operaciones|almacen|a\s+(?:sus|tus)\s+ordenes|para\s+servir\w*|un\s+gusto)\b")
_NAME_CONNECTORS = frozenset({"de", "del", "la", "las", "los", "y"})
# Datos o preferencia de contacto ('No me llamen', 'Prefiero que me escriban por WhatsApp', 'mejor por correo',
# 'escríbanme', 'mi correo es …', 'mi cel …'): ventas debe conocerlos y no son la falla. Va sobre el texto normalizado.
_CONTACT_PREF_CLAUSE_RE = re.compile(
    r"\b(?:llam|marqu|marc|escrib|contact|busqu)(?:enme|eme|ame|anme|anos|enos|ennos)\b"
    # 'prefiero que me escriban', 'mejor por correo', 'mejor en la tarde'; no 'Prefiero repararlas', 'Mejor que me las
    # reparen' ni 'Mejor por paquetería'
    r"|\b(?:prefiero|preferimos|preferiria|preferible|mejor)\s+(?:que\s+)?(?:(?:me|nos)\s+"
    r"(?:llam|marqu|marc|habl|escrib|contact|busqu|mand|envi)\w*+|(?:por|al|a\s+mi|en\s+(?:la|mi)|a\s+la)\s+"
    r"(?:correo|e?mail|whats\w*+|wa|telefono|tel|cel|celular|numero|llamada|mensaje|aqui|este\s+medio|escrito|oficina|"
    r"manana|tarde|noche|\d++)|correo|e?mail|whats\w*+|mensajes?|llamadas?)\b"
    r"|\bpor\s+(?:correo|e?mail|whats\w*+|wa|este\s+medio|escrito|inbox|dm)\b"
    r"|\b(?:mi|nuestro|nuestra)\s+(?:correo|e?mail|telefono|tel|cel|celular|numero|whats\w*+)\b")
# Otras cláusulas que no son la falla: piden algo del trámite ('mándenme la cotización', 'envíenme la factura').
_ERRAND_CLAUSE_RE = re.compile(r"\b(?:mand|envi)(?:enme|eme|ame|anme|anos|enos|ennos)\b"
                               r"|\b(?:cotizacion|presupuesto|propuesta|factura)\b")
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]++@[\w-]++(?:\.[\w-]++)++")
# Un teléfono: de 10 a 13 dígitos seguidos o separados por espacios, guiones o paréntesis ('55 1234 5678', '+52 1 55
# 1234 5678'); una IP ('192.168.100.1'), una versión ('20230115') o un número de serie con letras no lo son.
_PHONE_RE = re.compile(r"(?<![\w.+])\+?\d[\d\s()-]{6,18}\d(?![\w.])")
# Lo que sigue a una presentación en la misma cláusula ('Soy nuevo en esto pero no encienden') ya no es presentación.
_INTRO_JOIN_RE = re.compile(r"\s++(?:pero|y|e|aunque)\s++", re.I)
# Cláusulas de la falla: se corta en comas, punto y coma, dos puntos, signos y saltos, y en el punto que termina una
# oración ('no encienden. Se calientan'); el punto dentro de un correo o de una URL no corta. Las abreviaturas de un
# título ('Ing.', 'Lic.') tampoco.
_SYMPTOM_SPLIT_RE = re.compile(r"(?:[,;:!\n]|\.{2,}+|\.(?![\w-]))++")
_TITLE_ABBR_RE = re.compile(r"\b(Ing|Lic|Sr|Sra|Srta|Dr|Dra|Arq|Mtro|Mtra|Profr?|Cp)\.", re.I)


def _name_like(part: str) -> bool:
    """¿La cláusula es solo un nombre propio ('Juan Hidalgo', 'Ruiz de Cable Ejemplo')? Para la firma tras
    'Atentamente'."""
    words = part.split()
    return (1 <= len(words) <= 5 and any(w[:1].isupper() for w in words)
            and all(w[:1].isupper() or norm(w) in _NAME_CONNECTORS for w in words))


def _contact_clause(part: str) -> bool:
    """¿La cláusula da un dato o una preferencia de contacto ('No me llamen', 'mejor por correo', 'mi cel es …', un
    correo, un teléfono)?"""
    t = norm(part)
    return bool(_OPT_OUT_RE.search(t) or _CONTACT_PREF_CLAUSE_RE.search(t) or _contact_data(part))


def _contact_data(part: str) -> bool:
    """¿La cláusula trae un correo o un teléfono?"""
    return bool(_EMAIL_RE.search(part)
                or any(10 <= sum(ch.isdigit() for ch in m.group()) <= 13 for m in _PHONE_RE.finditer(part)))


def _speaker_parts(text: str) -> tuple[list[str], list[str]]:
    """(cláusulas, las que hablan de quien escribe y no del equipo): su presentación y lo que la completa, sus datos
    o su preferencia de contacto, o un trámite ('mándenme la cotización')."""
    parts: list[str] = []
    for part in _SYMPTOM_SPLIT_RE.split(_TITLE_ABBR_RE.sub(r"\1", text or "")):
        if _INTRO_CLAUSE_RE.match(" ".join(re.findall(r"[a-z0-9ñ]+", norm(part)))):
            parts += [p.strip() for p in _INTRO_JOIN_RE.split(part) if p.strip()]
        elif part.strip():
            parts.append(part.strip())
    speaker: list[str] = []
    intro = False
    for part in parts:
        joined = " ".join(re.findall(r"[a-z0-9ñ]+", norm(part)))
        intro = bool(_INTRO_CLAUSE_RE.match(joined) or (intro and (_INTRO_TAIL_RE.match(joined) or _name_like(part))))
        # un trámite o un canal junto con un síntoma ('mándenme la cotización de las que no encienden') es la falla
        t = norm(part)
        errand = (_ERRAND_CLAUSE_RE.search(t) or _CONTACT_PREF_CLAUSE_RE.search(t)) and not SYMPTOM_HINTS.search(t)
        if intro or errand or _OPT_OUT_RE.search(t) or _contact_data(part):
            speaker.append(part)
    return parts, speaker


def contact_preference_text(text: str) -> str | None:
    """Ronda 5: el mensaje (en una línea, hasta 300 caracteres) si trae una preferencia o un dato de contacto ('No me
    llamen, mándenme la cotización por correo a compras@example.com', 'Prefiero que me escriban por WhatsApp', 'mi cel
    es …'); None si no. Durante la captura se anota y viaja en el resumen del lead para ventas."""
    if not text or not (prefers_contact_channel(text) or any(_contact_clause(p) for p in _speaker_parts(text)[1])):
        return None
    return sanitize_value(" ".join(text.split())[:300])


def speaks_about_self_only(text: str) -> bool:
    """Ronda 5: ¿el mensaje solo habla de quien escribe (presentación, datos o preferencia de contacto, un trámite) y
    nada del equipo? 'Mi nombre es Laura, de compras', 'No me llamen, mándenme la cotización por correo'."""
    parts, speaker = _speaker_parts(text)
    return bool(speaker) and all(p in speaker or is_filler(p) for p in parts)


def _symptom_answer(text: str) -> str | None:
    """La falla en una respuesta libre: las cláusulas que describen el equipo, sin las que hablan de quien escribe
    ('Disculpa, andaba ocupado', 'Estoy con un cliente', 'Lo tengo que checar'), las evasivas ('La luz PON parpadea,
    el técnico te explica mejor' -> 'La luz PON parpadea'), los rellenos ni las que solo hablan de las fotos ('Ahí van
    las fotos'). Ronda 5: tampoco su presentación ('Mi nombre es Laura, de compras'), sus datos o su preferencia de
    contacto ('No me llamen, mándenme la cotización por correo'). None si no queda una descripción con contenido
    ('varias cosas', 'lo normal'). Ronda 7 (README-10): sin 'Me falló, son 30' ('Me falló, son 30. No encienden' ->
    'No encienden')."""
    if _MISCOUNT_RE.search(text or ""):
        text = re.sub(r"^(?:(?:y|e|pero)\s++)?", "", _without_miscount(text).strip(" ,.;:!"), flags=re.I)
        if not text:
            return None
    parts, speaker = _speaker_parts(text)
    kept: list[str] = []
    cut_any = False
    for part in parts:
        if part not in speaker and not is_filler(part):
            head = _evasive_tail_cut(part)  # Ronda 6 (B1-15): 'parpadea y el técnico te explica', 'y te mando fotos'
            if head:
                part, cut_any = head, True
        p = norm(part)
        words = re.findall(r"[a-z0-9ñ]+", p)
        joined = " ".join(words)
        content = [w for w in words if w not in _NON_SYMPTOM_WORDS]
        media_failure = bool(_MEDIA_FAILURE_RE.search(joined))  # Ronda 7: 'No sale video' sí es la falla
        if any(w in ("foto", "fotos", "video", "videos", "imagenes") for w in words) and not media_failure:
            content = [w for w in content if w not in _MEDIA_WORDS]
        # Ronda 7 (r6v-Q2-02): tras una cláusula de la falla, 'ando sin servicio' la continúa ('Encienden, ando sin
        # servicio'); sola ('Perdón, ando sin señal') sigue siendo de quien escribe.
        speaker_clause = _SPEAKER_CLAUSE_RE.match(joined) and not (kept and _SPEAKER_FAILURE_RE.match(joined))
        # Ronda 7: 'revisa', 'checa' o 'mira' solos (tras 'Ya te envié fotos') piden ver las fotos; no son la falla.
        look_only = not media_failure and all(w in _MEDIA_WORDS for w in content)
        if not content or look_only or part in speaker or is_filler(part) or is_evasive(part) or speaker_clause:
            continue
        kept.append(part)
    if not kept:
        return None
    return text.strip() if len(kept) == len(parts) and not cut_any else ", ".join(kept)


_CLAUSE_JOIN_RE = re.compile(r"\s++(?:y|e|pero|aunque)\s++", re.I)
# Oraciones para ubicar la falla reconocida.
_SYMPTOM_SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+|\n|,\s+(?=\D)")
# Ronda 6 (B2-25): 'tienen luz los, sin señal': la alarma LOS en minúsculas antes de la coma y otra falla después; la
# falla sigue en el fragmento siguiente y no se trunca en 'tienen luz los'.
_LOS_BEFORE_COMMA_RE = re.compile(r"\blos\s*+$", re.I)


def _symptom_sentence(clean: str, hit: str) -> str:
    """La oración (o el fragmento entre comas) que contiene la falla `hit`; si termina en 'los' y el siguiente
    fragmento también es una falla ('tienen luz los, sin señal'), los dos."""
    sentences = _SYMPTOM_SENTENCE_RE.split(clean)
    i = next((k for k, x in enumerate(sentences) if hit.lower() in x.lower()), None)
    if i is None:
        return hit
    sentence = sentences[i]
    if (i + 1 < len(sentences) and _LOS_BEFORE_COMMA_RE.search(sentence)
            and clean.find(sentence + ",") >= 0 and SYMPTOM_HINTS.search(sentences[i + 1])):
        sentence = f"{sentence}, {sentences[i + 1]}"
    return sentence


def _evasive_tail_cut(part: str) -> str | None:
    """Ronda 6 (B1-15): la parte de la cláusula antes de un 'y' (o 'pero') que introduce una evasiva o algo de quien
    escribe: 'La luz PON parpadea y el técnico te explica mejor' -> 'La luz PON parpadea'. None si no hay ese corte."""
    for j in reversed(list(_CLAUSE_JOIN_RE.finditer(part))):
        head, tail = part[:j.start()].strip(), part[j.end():]
        if len(tail) > 300:
            break  # Ronda 8 (r7v-cantidad-08): una cola así no es una evasiva; normalizar cada cola era cuadrático
        words = re.findall(r"[a-z0-9ñ]+", norm(tail))
        joined = " ".join(words)
        # 'y ahorita te mando fotos', 'y luego te paso el video': solo habla de las fotos. Ronda 7 (r6v-Q2-02): 'pero
        # no sale video' o 'pero no se ven las fotos' hablan de la imagen del equipo.
        media_only = (any(w in ("foto", "fotos", "video", "videos", "imagenes") for w in words)
                      and not _MEDIA_FAILURE_RE.search(joined)
                      and not [w for w in words if w not in _NON_SYMPTOM_WORDS and w not in _MEDIA_WORDS])
        # Ronda 7 (r6v-Q2-02): 'pero ando sin servicio', 'pero sigo igual', 'y voy perdiendo la configuración' o una
        # falla reconocida en la cola ('y no dan señal') describen la falla: no se corta.
        hint = SYMPTOM_HINTS.search(tail)
        media_failure = (any(w in ("foto", "fotos", "video", "videos", "imagen", "imagenes") for w in words)
                         and _MEDIA_FAILURE_RE.search(joined))
        failure_tail = (_SPEAKER_FAILURE_RE.match(joined) or _SPEAKER_SAME_RE.match(joined) or media_failure
                        or (hint and norm(hint.group(0)) not in _WEAK_SYMPTOMS) or LOS_ALARM_RE.search(tail))
        if (head and (is_evasive(tail) or _SPEAKER_CLAUSE_RE.match(joined) or media_only)
                and not is_evasive(head) and not failure_tail):
            return head
    return None


def _free_text_ok(text: str, awaiting: str, consumed: set[str], kb: KnowledgeBase) -> bool:
    """¿Se puede tomar el mensaje completo como respuesta al dato pedido? No si es una pregunta, un relleno ('gracias',
    'no sé'), una evasiva ('lo checo y te aviso'), una corrección, una cancelación, un intento de manipulación, una
    petición de precio o de asesor, solo una cantidad ('unas 40 aprox'), ni si trae otros datos nuevos (en ese caso no
    es la respuesta a lo pedido). Para la falla, lo que cuenta es la parte que la describe (_symptom_answer)."""
    stripped = text.strip()
    if awaiting == "symptoms":
        # Ronda 5: una preferencia de contacto ('No me llamen, mejor en la tarde') tampoco es la falla.
        evasive = _symptom_answer(stripped) is None or prefers_contact_channel(stripped)
    else:
        evasive = is_filler(stripped) or is_evasive(stripped)
    if (len(stripped) < 3 or consumed or is_question(stripped) or is_cancel(stripped) or evasive
            or is_correction(stripped) or looks_like_injection(stripped)
            or PRICE_RE.search(stripped) or HUMAN_RE.search(stripped) or asks_about_lab(stripped)
            or (awaiting == "location" and _asks_shipping_to(stripped))  # Ronda 8 (r7v-readme-02): 'si envían a…'
            or re.search(r"[<>]", stripped)):
        return False
    words = len(stripped.split())
    if awaiting == "brand_model":  # Ronda 5: 'Huawei son 80 de esos' no es la marca y el modelo
        return (words <= 12 and looks_like_brand_model(stripped, kb)
                and not re.search(r"\b(?:son|tenemos|tengo|hay)\s+\d", norm(stripped)))
    if awaiting == "symptoms":
        return 2 <= words <= 60 and find_quantity(stripped, awaiting=True) is None
    if awaiting == "location":
        return words <= 8 and _toponym(stripped) is not None
    return False


def _symptom_prefix_is_data(prefix: str, out: dict[str, Any], known: dict[str, Any] | None,
                            kb: KnowledgeBase) -> bool:
    """¿Lo que va antes de la falla son otros datos y no parte de ella? Una frase larga ('quiero cotizar 40 decos ZTE
    que no encienden'), el tipo o el modelo ('Las ONT se reinician') o la cantidad ya tomada ('200 que no encienden').
    Una cantidad que no es la del lote se queda en la falla ('3 que no encienden y 2 que se reinician')."""
    if len(prefix.split()) >= 4 or equipment_types_mentioned(prefix, kb):
        return True
    # Ronda 7 (r6v-Q2-01): 'STB 03 no prende': fuera del mensaje, 'STB 03' parecería solo el código de campaña.
    if out.get("equipment_type") and _CODE_SHAPE_RE.search(prefix):
        return True
    if _SYMPTOM_PREFIX_LOT_QTY_RE.match(norm(prefix)):  # Ronda 7 (c052): 'son 30 y no encienden'
        return True
    if re.fullmatch(r"[\s,;.]*+(?:(?:y|e|pero)\s*+)?", norm(prefix)):  # lo que queda de 'Me falló, son 30 y …'
        return True
    model = out.get("brand_model") or (known or {}).get("brand_model")
    if model and any(norm_code(t) == norm_code(w) for t in extract_model_tokens(str(model)) for w in prefix.split()):
        return True
    if _SYMPTOM_PREFIX_QTY_RE.match(norm(prefix) + " "):
        number = re.sub(r"(?:[\s,]+(?:que|y))?[\s,]*$", "", norm(prefix))
        n = find_quantity(number, awaiting=True)
        return n is not None and n in (out.get("quantity"), (known or {}).get("quantity"))
    return False


def deterministic_extract(text: str, kb: KnowledgeBase, awaiting: str | None,
                          known: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lo que se puede extraer sin modelo. `awaiting` es el dato que se le acaba de pedir al cliente y `known`, los
    datos ya capturados (un dato repetido igual no impide tomar el texto libre como respuesta a lo pedido).

    Los códigos de campaña no cuentan como tipo, modelo ni cantidad. De una pregunta ('¿Ustedes están en CDMX?',
    '¿También reparan OLT?') no se toman tipo, ubicación, modelo, cantidad ni síntomas, salvo que hable en primera
    persona ('Estamos en Puebla, ¿recogen?') o pregunte el precio de su equipo ('¿Cuánto cuesta reparar 200 ONT
    HG8245H?'). Una evasiva ('mañana te digo cuál es la falla') no da síntomas ni ubicación."""
    out: dict[str, Any] = {}
    clean = strip_campaign_codes(text, kb.campaigns())
    own_data = speaks_own_data(text)  # Ronda 8 (r7v-q2-ubic-02): también 'Quería saber si reparan 40 ONT…'
    model_ok = own_data or bool(PRICE_RE.search(text) or QUOTE_INTENT_RE.search(text))
    evasive = is_evasive(text)
    # Un mensaje con datos Y una pregunta ("Son 5 OLT en Puebla, no encienden. ¿La garantía...?"): los datos salen de
    # las oraciones que no son pregunta.
    if not own_data:
        statements = strip_campaign_codes(without_questions(text), kb.campaigns())
        if statements.strip():
            clean, own_data, model_ok = statements, True, True
    if model_ok:
        et = detect_equipment_type(clean, kb)
        if et:
            out["equipment_type"] = et
        # 'no es F660, es F670L': el modelo negado no cuenta; si era el guardado, la marca guardada se conserva.
        masked, negated = _mask_negated_models(clean)
        bm = detect_brand_model(masked, kb)
        old_bm = str((known or {}).get("brand_model") or "")
        if (bm and negated and old_bm and not find_sector_brand(bm) and find_sector_brand(old_bm)
                and not any(find_sector_brand(x) for x in negated)
                and {norm_code(x) for x in negated} & {norm_code(x) for x in extract_model_tokens(old_bm)}):
            bm = sanitize_value(f"{find_sector_brand(old_bm)} {bm}")
        if bm:
            out["brand_model"] = bm
        qty_text = _mask_model_suffixes(clean)
        qty = find_quantity(qty_text, awaiting=(awaiting == "quantity"))
        if not qty and awaiting == "quantity":
            m = _LEADING_QTY_RE.match(norm(qty_text))
            if m and SYMPTOM_HINTS.search(norm(qty_text)[m.end():]):
                qty = find_quantity(m.group(1), awaiting=True) or parse_int(m.group(1))
                if qty and not 0 < qty <= 1_000_000:  # una corrida enorme de dígitos no es una cantidad
                    qty = None
        if not qty and awaiting != "quantity":
            # Ronda 7 (integrador, c052): 'Son 30 y no encienden' con la falla pendiente: 'son 30' es la cantidad de
            # todo el lote (la misma forma que _symptom_prefix_is_data saca de la falla). Con otra cantidad guardada,
            # el calificador pregunta cuál vale en lugar de registrar la anterior sin avisar. '3 que no encienden' y
            # 'tengo 3 que no encienden' pueden ser una parte del lote: no cuentan.
            nq = norm(qty_text)
            m = _LEADING_QTY_RE.match(nq)
            if m and _SYMPTOM_PREFIX_LOT_QTY_RE.match(nq[:m.end()]) and SYMPTOM_HINTS.search(nq[m.end():]):
                qty = find_quantity(m.group(1), awaiting=True) or parse_int(m.group(1))
                # Ronda 8 (r7v-cantidad-04): 'Son 30 y 5 no encienden' también; la cifra menor cuenta los que fallan.
                if qty and not (0 < qty <= 1_000_000 and _lot_beside_part(qty, nq[m.end():])):
                    qty = None
        if not qty and _BARE_OWN_QTY_RE.match(norm(qty_text)):
            qty = find_quantity(qty_text, awaiting=True)  # "tengo 40", "son 45" aunque no se haya pedido la cantidad
        if not qty and awaiting == "quantity":
            qty = reported_quantity(qty_text)  # Ronda 7 (Q1-09): 'Me pidieron 40', 'Mi jefe dijo que es 40'
        if not qty:
            qty = _own_qty_clause(qty_text, strict=not awaiting)  # Ronda 7 (Q1-04): 'Son 30. No encienden'
        # Ronda 5: "ZTE F670L, son 80", "Huawei, tenemos 80": solo si lo que va antes es la marca o el modelo, nunca
        # con un precio de por medio ("Con IVA serían 522", "Por equipo son 450").
        trailing = (None if qty or PRICE_RE.search(qty_text)
                    or re.search(r"\$|\b(?:iva|pesos?|mxn|dolares|usd)\b", norm(qty_text))
                    else _TRAILING_OWN_QTY_RE.search(qty_text))
        if (trailing and trailing.start() > 0 and 0 < int(trailing.group(1)) <= 1_000_000
                and (bm or awaiting == "brand_model") and looks_like_brand_model(clean[:trailing.start()], kb)):
            qty = int(trailing.group(1))
        if qty:
            out["quantity"] = qty
    if own_data and not out.get("brand_model"):
        # "ONT y STB, son mixtos": lo mixto son los tipos, no los modelos
        unknown = unknown_model_value(clean, awaiting if len(equipment_types_mentioned(clean, kb)) < 2 else None)
        if unknown:
            # Ronda 6 (B2-12): con su marca. Ronda 7 (r6v-Q2-03): solo la de todo el lote del tipo capturado.
            out["brand_model"] = _placeholder_with_brand(unknown, clean, kb, (known or {}).get("equipment_type"))
    if own_data:
        if not asks_about_lab(clean) and not _asks_shipping_to(clean):  # ronda 7 (integrador): 'si hacen envíos a…'
            loc = _client_location(clean)
        else:  # "Estamos en Puebla, me queda lejos CDMX": solo cuenta lo que sigue a "estamos en"
            # Ronda 7 (r6v-Q2-05): por oración; la que afirma dónde están los equipos ('Quisiera saber si tienen
            # garantía. Tengo 40 ONT … en Puebla, Puebla') aporta la ubicación aunque otra pregunte.
            loc = _client_location(_without_lab_questions(clean)) or _deictic_own_place(clean)
        if loc:
            out["location"] = loc
        sym_text = _without_miscount(clean)  # Ronda 7 (README-10): 'Me falló, son 30' no es la falla
        m = SYMPTOM_HINTS.search(sym_text) or (LOS_ALARM_RE.search(sym_text) if not clean.isupper() else None)
        if m and not (evasive and norm(m.group(0)) in _WEAK_SYMPTOMS):
            # la oración que contiene el síntoma
            sentence = _symptom_sentence(sym_text, m.group(0))
            # Ronda 6 (B1-15): 'No prenden y ahorita te mando fotos', 'Se calientan y el técnico te explica': la cola
            # que habla de las fotos o de quien escribe no es la falla.
            head = _evasive_tail_cut(sentence)
            if head and m.group(0).lower() in head.lower():
                sentence = head
            # Si la falla viene al final de una frase con otros datos ("quiero cotizar 40 decos ZTE que no
            # encienden") o después de la cantidad ("200 que no encienden"), se guarda desde la falla.
            start = sentence.lower().find(m.group(0).lower())
            lot_part = _LOT_THEN_PART_RE.match(sentence[:start]) if start > 0 else None
            lot_n = find_quantity(lot_part.group("n"), awaiting=True) if lot_part else None
            if lot_n is None or lot_n not in (out.get("quantity"), (known or {}).get("quantity")):
                lot_part = None  # 'Son 3 y 30 no encienden': el 3 no es la cantidad del lote
            if lot_part:  # Ronda 8 (r7v-cantidad-04): 'Son 30 y 5 no encienden' -> '5 no encienden'
                sentence = sentence[lot_part.end():]
            elif start > 0 and _symptom_prefix_is_data(sentence[:start], out, known, kb):
                sentence = sentence[start:]
            # "no encienden en Monterrey": la ubicación ya se tomó; no se repite dentro de la falla.
            if out.get("location"):
                # Revisión final: 'no encienden en Puebla, Puebla' parte la oración en la coma y aquí solo queda 'en
                # Puebla': basta con que coincida la ciudad de la ubicación tomada.
                city = norm(str(out["location"]).split(",")[0]).strip()
                for cut in re.finditer(r"\s+(?:en|desde)\s+", sentence, re.I):
                    here = _client_location(sentence[cut.end():]) if cut.start() > 0 else None
                    if here and (here == out["location"] or norm(here.split(",")[0]).strip() == city):
                        sentence = sentence[:cut.start()]
                        break
            # Nada de etiquetas ni instrucciones dentro de un dato: se corta en el primer '<'.
            sentence = sentence.split("<", 1)[0].split(">", 1)[0]
            if sentence.strip(" .,;") and not looks_like_injection(sentence):
                out["symptoms"] = sentence.strip(" .,;")
    # Respuesta directa al dato que se pidió y que no se reconoció por patrón.
    if awaiting and awaiting not in out and awaiting in ("brand_model", "symptoms", "location"):
        consumed = {k for k, v in out.items()
                    if not known or norm(str(known.get(k) or "")) != norm(str(v))}
        answer = text
        # Ronda 5: 'Huawei, son 80' con la marca pendiente: la respuesta es lo que va antes de la cantidad. Solo con
        # la marca (que exige forma de marca o modelo): con la falla o la ciudad pendientes, lo que va antes suele ser
        # una corrección ('Ay perdón, son 30', 'oops son 30', 'en vez de 20 son 30').
        trailing = (_TRAILING_OWN_QTY_RE.search(text)
                    if awaiting == "brand_model" and out.get("quantity") else None)
        if trailing and trailing.start() > 0 and str(out["quantity"]) == trailing.group(1):
            answer = text[:trailing.start()]
            consumed.discard("quantity")
        if _free_text_ok(answer, awaiting, consumed, kb):
            value = (_toponym(answer) if awaiting == "location"
                     else _symptom_answer(answer) if awaiting == "symptoms" else _model_answer(answer, kb))
            if value:
                out[awaiting] = value
    return {k: sanitize_value(v) for k, v in out.items()}


# ------------------------------------------------------------------------------------------- validación del modelo
_STOPWORDS = {"de", "del", "la", "las", "el", "los", "y", "e", "en", "con", "por", "para", "un", "una", "unos", "unas",
              "que", "se", "a", "al", "o", "u", "lo", "su", "sus", "mi", "mis", "le", "les", "es", "son", "muy"}


def _grounded(value: str, user_text: str) -> bool:
    """¿Cada palabra del valor que extrajo el modelo (salvo artículos y preposiciones) está escrita, como palabra
    completa, en lo que escribió el cliente? Los tokens de modelo (MA5800-X7) se comparan sin separadores, también
    contra 2 o 3 tokens seguidos del cliente ('ma5800 x7'). Evita guardar datos alucinados o parafraseados."""
    user_tokens = TOKEN_RE.findall(strip_accents(user_text or ""))
    user_words = {norm(t) for t in re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+", user_text or "")}
    codes = {norm_code(t) for t in user_tokens}
    for width in (2, 3):
        for i in range(len(user_tokens) - width + 1):
            codes.add("".join(norm_code(t) for t in user_tokens[i:i + width]))
    checked = 0
    for tok in TOKEN_RE.findall(strip_accents(value or "")):
        if norm(tok) in _STOPWORDS:
            continue
        checked += 1
        if tok.isalpha():
            if norm(tok) not in user_words:
                return False
        elif norm_code(tok) not in codes:
            return False
    return checked > 0


def without_questions(text: str, lot_kb: KnowledgeBase | None = None) -> str:
    """El texto del cliente sin sus preguntas ('¿La garantía es de 6 meses y tarda 3 días?'): lo que pregunta no es un
    dato suyo y no puede respaldar lo que dice haber extraído el modelo. Con `lot_kb`, la pregunta indirecta del propio
    cliente sin signos que nombra su equipo ('Quería saber si reparan 40 ONT … que no encienden') se conserva; 'Quisiera
    saber si tienen garantía' no."""
    t = re.sub(r"¿[^?\n]*\??", " ", text or "")
    parts = re.split(r"(?<=[.!?;])\s+|\n", t)
    # Ronda 7 (integrador): la pregunta indirecta de una sola oración ya es pregunta (grupo I); lo que sigue a una coma
    # con sujeto propio ('Quisiera saber si tienen garantía, las ONT están en Querétaro') es otra cláusula y se
    # conserva (grupo Q2), igual que en _without_lab_questions.
    # Ronda 8 (r7v-q2-ubic-02): con `lot_kb`, la pregunta indirecta del propio cliente sobre su equipo respalda la
    # marca, el modelo y la falla que cuenta de su lote, como en deterministic_extract.
    return " ".join(c for p in parts if p.strip() and "?" not in p
                    for c in _own_subject_clauses(p)
                    if c.strip() and (not is_question(c) or (
                        lot_kb is not None and _asks_in_first_person(c)
                        and bool(equipment_types_mentioned(c, lot_kb) or extract_model_tokens(c)))))


def _without_lab_questions(text: str) -> str:
    """Ronda 6 (B1-20): el texto sin las oraciones que preguntan por la ubicación o la cobertura del laboratorio
    ('Quisiera saber si están en Puebla', 'Me gustaría saber si cubren Monterrey'): ese lugar no es el del cliente. De
    una oración que también dice dónde está el cliente ('Estamos en Toluca, me queda lejos CDMX') queda lo que sigue
    a 'estamos en'. Ronda 7 (r6v-Q2-05): lo que sigue a una coma con su propio sujeto ('Quisiera saber si tienen
    garantía, tengo 40 ONT … aquí en Monterrey', '…, las ONT están en Querétaro') es otra oración y se conserva."""
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?;])\s+|\n", text or ""):
        for part in _own_subject_clauses(sentence):
            if not asks_about_lab(part) and not _asks_shipping_to(part):
                out.append(part)
                continue
            m = _OWN_LOCATION_RE.search(norm(part))
            if m:
                out.append(part[m.start():])
    return " ".join(out)


# Ronda 7 (r6v-Q2-05): una coma seguida de un sujeto propio del cliente ('tengo', 'tenemos', 'estamos', 'las ONT
# están', 'los equipos se encuentran', 'las tenemos') empieza otra oración. Va sobre el texto sin acentos y en
# minúsculas, que conserva las posiciones.
_OWN_SUBJECT_COMMA_RE = re.compile(
    r",\s*+(?=(?:y\s++|pero\s++)?(?:tengo|tenemos|traigo|traemos|estamos|estoy|somos|soy|(?:las|los)\s++(?:tengo|tenemos)"
    r"|(?:las|los|mis|nuestr[oa]s)\s++(?:[a-z0-9]++\s++){0,2}?(?:estan|se\s++encuentran|tengo|tenemos))\b)")
# El lugar desde donde escribe, al inicio y antes de una coma ('Desde Monterrey, …', 'Hola, aquí en Mérida, …').
_OWN_LEAD_CLAUSE_RE = re.compile(
    r"^(?:(?:hola|buenas|buen\s++dia|buenos\s++dias|buenas\s++tardes|buenas\s++noches)[\s,!.]*+)?"
    r"(?:desde|aqui\s++en|aca\s++en)\s++[^,?¿]{1,40}?(?=,)")


# Ronda 7 (integrador): 'Quisiera saber si hacen envíos a Monterrey' ya no pregunta por el laboratorio (grupo I: recibe
# la FAQ de envíos), pero el lugar tampoco es del cliente: pregunta por la cobertura, como 'si cubren Monterrey'.
# Ronda 8 (r7v-int-envio-01): también con un modal y sus pronombres ('si pueden enviar a Monterrey', 'si me las pueden
# regresar a Monterrey', 'si pueden hacer envíos a…', 'si pueden recoger en…'), con artículo ('si hacen el envío
# hasta…'), la paquetería ('si tienen paquetería a…') y el regreso ('si me las regresan a…').
_ASK_IF_SHIP_RE = re.compile(
    r"(?:(?:me|nos|se)\s++)?(?:(?:las|los|lo|la)\s++)?"
    r"(?:(?:pueden|podrian|podran)\s++(?:(?:enviar|mandar|regresar|devolver|recoger|recolectar|entregar|llevar)"
    r"(?:me|nos|se)?(?:las|los|lo|la)?|hacer\s++(?:el\s++|los\s++|un\s++)?(?:envios?|entregas?))"
    r"|(?:hacen|tienen|manejan)\s++(?:el\s++|los\s++|la\s++|las\s++)?(?:envios?|entregas?|recolecci\w++|paqueteria|"
    r"mensajeria)"
    r"|envian|mandan|entregan|reparten|regresan|devuelven)\b")
# Ronda 8 (r7v-readme-02): un 'si' que abre la cláusula sin verbo introductorio ('si envían a Mérida', 'Pregunta: si
# mandan a Guadalajara', 'Oiga, si envían a Mérida'). Solo para el envío: 'Si, están en Puebla' puede ser un sí.
_BARE_ASK_IF_RE = re.compile(r"(?:^|[,:;.!?\n]\s*+)(?:(?:oiga|oigan|oye|(?:una|otra)\s++(?:pregunta|duda)|pregunta|"
                             r"duda|y)\s*+[,:;]?\s*+)?si\s++(?:ustedes\s++)?(?:tambien\s++)?")
# Ronda 8 (r7v-int-envio-01): el costo del envío a un lugar ('cuánto cuesta el envío a Monterrey').
_SHIP_COST_TO_RE = re.compile(r"\b(?:cuanto\s++(?:cuesta|costaria|sale|saldria|cobran|cobrarian)|costo|precio|tarifa)"
                              r"\s++(?:de\s++|del\s++|por\s++)?(?:el\s++|los\s++|un\s++)?(?:envios?|flete|paqueteria)\b")


def _asks_shipping_to(text: str) -> bool:
    """¿Pregunta por un envío, una recolección o un regreso a un lugar ('Quisiera saber si hacen envíos a Monterrey',
    'si envían a Mérida', 'cuánto cuesta el envío a Monterrey')? Ese lugar no es el que afirma el cliente."""
    t = norm(text)
    for m in [*_ASK_IF_RE.finditer(t), *_BARE_ASK_IF_RE.finditer(t)]:
        verb = _ASK_IF_SHIP_RE.match(t[m.end():])
        if verb and _place_next(t[m.end() + verb.end():]):
            return True
    return any(_place_next(t[m.end():]) for m in _SHIP_COST_TO_RE.finditer(t))


def asks_about_place(text: str) -> bool:
    """Ronda 8 (r7v-readme-02): ¿el mensaje pregunta por el laboratorio o por un envío a un lugar ('Quisiera saber si
    tienen técnicos en Monterrey', 'si envían a Mérida')? Ese lugar no es el del cliente."""
    return asks_about_lab(text) or _asks_shipping_to(text)


# Ronda 8 (r7v-int-envio-02): el cliente afirma que está en el lugar por el que pregunta ('…, ahí estamos', 'porque
# somos de allá', 'allá tenemos los equipos'). Al final de la cláusula: 'ahí estamos cerca' no lo afirma.
_DEICTIC_OWN_RE = re.compile(
    r"\b(?:(?:ahi|alla|aca|aqui)\s++(?:mero\s++|mismo\s++)?(?:estamos|estoy|vivimos|vivo|nos\s++ubicamos|me\s++ubico"
    r"|(?:(?:los|las)\s++)?(?:tenemos|tengo)(?:\s++(?:los|las|mis|nuestr[oa]s)\s++[a-z]++)?)"
    r"|(?:somos|soy)\s++de\s++(?:ahi|alla|aca|aqui)|(?:estamos|estoy)\s++(?:ahi|alla)(?:\s++mismo)?)"
    r"(?=\s*+(?:[,.;!)]|$|y\b|con\b|tambien\b|todos\b|nosotros\b))")


def _deictic_own_place(text: str) -> str | None:
    """Ronda 8 (r7v-int-envio-02): el lugar de la oración en la que el cliente dice que está ahí ('Quisiera saber si
    mandan a Guadalajara, ahí estamos' -> Guadalajara). None si ninguna oración lo afirma."""
    for sentence in re.split(r"(?<=[.!?;])\s+|\n", text or ""):
        if _DEICTIC_OWN_RE.search(norm(sentence)):
            loc = _client_location(sentence)
            if loc:
                return loc
    return None


def _own_subject_clauses(sentence: str) -> list[str]:
    """La oración partida en las comas que abren una cláusula con sujeto propio del cliente (_OWN_SUBJECT_COMMA_RE).
    Si quitar los acentos cambia la longitud, no se parte."""
    plain = strip_accents(sentence).lower()
    if len(plain) != len(sentence):
        return [sentence]
    cuts = [m.start() for m in _OWN_SUBJECT_COMMA_RE.finditer(plain)]
    lead = _OWN_LEAD_CLAUSE_RE.match(plain)  # 'Desde Monterrey, quisiera saber si tienen garantía'
    if lead:
        cuts = sorted({lead.end(), *cuts})
    bounds = [0, *cuts, len(sentence)]
    return [sentence[a:b].lstrip(", ") for a, b in zip(bounds, bounds[1:]) if sentence[a:b].strip(", ")]


def validate_llm_extraction(extracted: dict[str, Any], user_text: str,
                            kb: KnowledgeBase | None = None) -> dict[str, Any]:
    """Acepta del modelo solo valores bien formados y escritos por el cliente:
    - tipo: solo si el cliente mencionó ese tipo (sigla o sinónimo de la KB);
    - cantidad: solo un número que el cliente escribió como cantidad (no el 660 de F660, ni un año, ni un puerto, ni
      el sufijo de un modelo como 'AN5516 01');
    - marca y modelo, síntomas y ubicación: solo si todas sus palabras están en lo que el cliente AFIRMÓ (sin sus
      preguntas: '¿la garantía es de 6 meses?' no respalda un síntoma 'garantía de 6 meses' ni '¿Ustedes están en
      Puebla?' una ubicación 'Puebla'). Un modelo que el cliente niega ('no es F660, es F670L') no respalda 'F660'."""
    out: dict[str, Any] = {}
    et = extracted.get("equipment_type")
    if et in ("OLT", "ONT", "STB") and (kb is None or et in equipment_types_mentioned(user_text, kb)):
        out["equipment_type"] = et
    q = extracted.get("quantity")
    if (isinstance(q, int) and not isinstance(q, bool) and 0 < q <= 1_000_000
            and q in quantity_candidates(_mask_model_suffixes(user_text))):
        out["quantity"] = q
    statements = without_questions(user_text)
    # Ronda 8 (r7v-q2-ubic-02): 'Quería saber si reparan 40 ONT Huawei HG8245H que no encienden' respalda la marca, el
    # modelo y la falla; la ciudad, solo una cláusula que la afirma (en esa oración puede ser el lugar preguntado).
    own_asks = without_questions(user_text, kb) if kb is not None else statements
    for key in ("brand_model", "symptoms", "location"):
        v = extracted.get(key)
        if not isinstance(v, str) or not v.strip():
            continue
        if looks_like_injection(v) or QUESTION_MARK_RE.search(v) or re.search(r"[<>]", v):
            continue
        ground = (_mask_negated_models(own_asks)[0] if key == "brand_model"
                  else _without_lab_questions(statements) if key == "location"
                  else _without_miscount(own_asks))  # Ronda 7 (README-10): 'Me falló, son 30' no respalda 'Me falló'
        if not _grounded(v, ground) and not (key == "location" and find_location(ground) == v.strip()):
            continue
        if key == "brand_model" and kb is not None and not looks_like_brand_model(v, kb):
            continue
        if key == "brand_model" and kb is not None:  # Ronda 7 (r6v-README-07): sin código de campaña ni jerga
            v = _model_answer(v, kb) or ""
            if not v:
                continue
        out[key] = sanitize_value(v.strip())
    return out


def merge_slots(current: dict[str, Any], *updates: dict[str, Any], overwrite: Any = ()) -> dict[str, Any]:
    """Fusiona datos del lead. Un campo vacío toma el valor del último update que lo trae (orden de prioridad); un
    campo que ya tiene valor solo se reemplaza si su clave está en `overwrite` (el dato que se acaba de pedir o una
    corrección explícita). Así, al describir la falla, mencionar 'la OLT' o la tarjeta 'GPBD' no cambia el tipo ni el
    modelo ya capturados."""
    allowed = set(overwrite or ())
    merged = dict(current)
    for k in FIELD_ORDER:
        if merged.get(k) not in (None, "") and k not in allowed:
            continue
        new = None
        for upd in updates:
            v = upd.get(k)
            if v not in (None, ""):
                new = v
        if new is not None:
            merged[k] = sanitize_value(new)
    return merged


def missing_fields(slots: dict[str, Any]) -> list[str]:
    return [k for k in FIELD_ORDER if slots.get(k) in (None, "")]


# ------------------------------------------------------------------------------------------- campañas
def detect_campaign(text: str, kb: KnowledgeBase) -> tuple[str | None, bool]:
    """(código, existe_en_kb). Prefiere un código que exista en la KB."""
    codes = find_campaign_codes(text, kb.campaigns())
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


_INTL_PHONE_RE = re.compile(r"^\d{11,15}$")
_BSUID_RE = re.compile(r"^[A-Z]{2}\.[A-Za-z0-9]{1,128}$")  # igual que whatsapp_client.BSUID_RE


def _wa_link(lead: dict[str, Any]) -> str:
    """Enlace wa.me solo con un teléfono internacional válido en lead['phone'] (11 a 15 dígitos, con lada de país).
    Nunca desde contact_id: puede ser un BSUID (MX.1349...) o un número nacional de 10 dígitos."""
    phone = str(lead.get("phone") or "").strip().lstrip("+")
    contact = str(lead.get("contact_id") or "")
    if _BSUID_RE.match(contact) or _BSUID_RE.match(phone) or not _INTL_PHONE_RE.match(phone):
        return ""
    return f"https://wa.me/{phone}"


def _q(value: Any) -> str:
    """Valor escrito por el cliente, en una línea y entre comillas angulares: no se confunde con texto del sistema."""
    if value in (None, ""):
        return "sin dato"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return f"«{sanitize_value(str(value))}»"


def build_summary(lead: dict[str, Any], kb: KnowledgeBase, folio_txt: str) -> str:
    """Resumen en texto para que un humano cierre la venta. Lo que escribió el cliente va entre «…» y en una sola
    línea, para que no pueda agregar líneas con el formato del resumen ('Modelo: CONFIRMADO')."""
    campaign = lead.get("campaign_code")
    camp_txt = "sin código de campaña"
    if campaign:
        info = kb.campaigns().get(campaign)
        camp_txt = f"{campaign} · {info['name']}" if info else f"{_q(campaign)} (código no registrado en la KB)"
    contact = lead.get("contact_id") or lead.get("phone") or "sin dato"
    link = _wa_link(lead)
    reach = f" · {link}" if link else (" · responder en el mismo chat de WhatsApp"
                                        if lead.get("channel") == "whatsapp" else "")
    lines = [
        f"NUEVO LEAD {folio_txt} · canal: {lead.get('channel')} · campaña: {camp_txt}",
        f"Contacto: {_q(lead.get('contact_name')) if lead.get('contact_name') else 'sin nombre'} · "
        f"{sanitize_value(str(contact))}{reach}",
    ]
    if lead.get("company"):
        lines.append(f"Empresa: {_q(lead['company'])}")
    if lead.get("email"):
        lines.append(f"Correo: {_q(lead['email'])}")
    for key in FIELD_ORDER:
        lines.append(f"{FIELD_LABELS[key]}: {_q(lead.get(key))}")
    confirmed, pending = lead_model_confirmed(str(lead.get("brand_model") or ""), kb)
    lines.append("Modelo: CONFIRMADO en la base de conocimiento" if confirmed
                 else f"Modelo: NO confirmado en la base de conocimiento "
                      f"({sanitize_value(', '.join(pending)) or 'sin modelo reconocible'}); "
                      "requiere evaluación técnica antes de comprometer la reparación")
    if lead.get("contact_preference"):  # Ronda 5: lo que escribió sobre cómo contactarlo, tal cual
        lines.append(f"Preferencia o dato de contacto que escribió el prospecto: {_q(lead['contact_preference'])}")
    if lead.get("referral_json"):
        lines.append(f"Anuncio de origen (Click-to-WhatsApp): {sanitize_value(str(lead['referral_json']))}")
    lines.append("Siguiente paso sugerido: contactar al prospecto, pedir fotos de etiquetas y placas, confirmar logística "
                 "(recepción en CDMX o envío) y preparar la cotización formal.")
    return "\n".join(lines)
