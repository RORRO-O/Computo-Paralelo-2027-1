"""Agente guionista: 5 guiones de hasta 40 segundos (90-103 palabras) para videos de avatar en HeyGen (Nivel 1).

Estructura de cada guion:
  Bloque 1 (0-5 s)   gancho directo al dolor del ISP u operador
  Bloque 2 (5-28 s)  la solución en RAM Electronics, solo con los servicios que la KB da para el equipo de la campaña
                     (reparación a nivel componente; reacondicionamiento solo donde la KB lo tiene: ONT y STB)
  Bloque 3 (28-40 s) llamado a WhatsApp con el código de seguimiento de la campaña; termina con la divulgación de IA

Modos:
  llm        Claude redacta con la base de conocimiento como única fuente; cada guion se valida y, si falla, se pide
             una corrección; si vuelve a fallar se usa la plantilla de esa campaña. Todo el proceso tiene un plazo
             total (ANTHROPIC_SCRIPT_TIMEOUT_S): al vencer se cierra el stream y lo que falte sale de las plantillas.
  plantilla  guiones escritos a mano; empresa, ciudad, zona, servicios, marcas y logística salen de la KB.
  auto       llm si hay ANTHROPIC_API_KEY; si no, plantilla.
En los dos modos solo se generan las campañas de la KB (`campaigns`) que tienen plantilla y cuyo tipo de equipo tiene
servicios en la KB; las demás se omiten con un AVISO (batch["skipped"]) sin tumbar el lote.

Uso:
    python -m app.agents.script_generator                       # 5 guiones en output/guiones/
    python -m app.agents.script_generator --modo plantilla
    python -m app.agents.script_generator --heygen              # además arma los payloads de HeyGen (dry-run)
    python -m app.agents.script_generator --heygen --enviar-heygen   # envía a HeyGen (pide confirmación)
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.config import Settings, load_settings
from app.guardrails import OutputGuardrail
from app.integrations.heygen_client import (SEND_OPTIONS_KEY, HeyGenClient, print_retry_hints, retry_hints,
                                            send_scripts)
from app.knowledge import KnowledgeBase, is_known
from app.llm import LLMClient, LLMError, build_llm
from app.textnorm import NON_MODEL_TOKENS, NUMBER_WORDS, norm, word_count

log = logging.getLogger(__name__)

BLOCK_TIMES = {"hook": (0, 5), "solution": (5, 28), "cta": (28, 40)}
WORDS_PER_SECOND = 2.6  # ritmo natural de locución en español para un avatar (≈156 palabras por minuto)
MAX_SECONDS = 40
# Máximo por bloque = duración de su ventana × ritmo (5 s → 13, 23 s → 59, 12 s → 31): cada bloque cabe en su ventana.
WORDS_BLOCK = {"hook": (8, 13), "solution": (44, 59), "cta": (20, 31)}
# El formato pide de 90 a 110 palabras, pero el máximo real es el menor entre 110, lo que cabe en MAX_SECONDS al ritmo
# de locución (104) y la suma de los máximos por bloque (103). El prompt, el esquema y el validador usan este rango.
WORDS_TOTAL = (90, min(110, math.floor(MAX_SECONDS * WORDS_PER_SECOND + 1e-9),
                       sum(hi for _, hi in WORDS_BLOCK.values())))
# Palabras libres que dejan las plantillas, con la KB entregada, en los bloques que llevan datos de la KB: un nombre de
# empresa o una zona más largos no deben tumbar el guion. Si aun así no cabe, template_scripts quita frases opcionales.
TEMPLATE_MARGIN = 4
AI_LABEL = "Avatar IA"
# Frases de divulgación aceptadas: el bloque 3 TERMINA con una de ellas, tal cual (evita "no usa un Avatar IA" o
# matizarla después).
AI_DISCLOSURES = ("Este video usa un Avatar IA.", "Este contenido usa un Avatar IA.", "Video creado con Avatar IA.")
N_SCRIPTS = 5

# --------------------------------------------------------------------------------------------- plantillas
# Las piezas entre llaves salen de la KB (_template_variants): empresa, ciudad, área, servicios, marcas frecuentes y
# logística. Si un dato o un servicio no está en la KB, la frase correspondiente cambia o se omite, y validate_script
# comprueba además que lo que queda (servicios, recepción, envíos, ubicación) siga respaldado por la KB. Ningún texto
# afirma precios, plazos, garantías ni modelos específicos.
TEMPLATES: list[dict[str, str]] = [
    {
        "campaign_code": "OLT-01",
        "angle": "Tarjetas OLT fuera de servicio = dinero detenido",
        "hook": "¿Tienes {olt01_unit}s de OLT fuera de servicio en tu bodega? Es dinero detenido.",
        "solution": ("En {company} reparamos a nivel componente {olt_items}. Diagnosticamos cada {olt01_unit}, "
                     "localizamos la pieza dañada y la reemplazamos{olt01_tail}. Recibes una "
                     "cotización formal antes de cualquier reparación y solo trabajamos con tu autorización."),
        "cta": ("Escríbenos por WhatsApp con el código OLT-01, cuéntanos marca, modelo, cantidad y falla, y un asesor "
                "revisa tu caso. Este video usa un Avatar IA."),
    },
    {
        "campaign_code": "ONT-02",
        "angle": "ONTs dañadas acumuladas en bodega",
        "hook": "¿Cuántas ONTs dañadas tienes apiladas en tu bodega en este momento?",
        "solution": ("{ont02_intro}En {company} diagnosticamos tus ONTs{ont_work}. Atendemos lotes de ISPs, cableras "
                     "e integradores{ont_logistics}."),
        "cta": ("Mándanos un WhatsApp con el código ONT-02, la marca, el modelo y cuántos equipos tienes; un asesor te "
                "prepara la cotización. Este video usa un Avatar IA."),
    },
    {
        "campaign_code": "STB-03",
        "angle": "Decodificadores (STB) en desuso",
        "hook": "Esos decodificadores que se quedaron sin uso todavía pueden volver a operar.",
        "solution": "En {company}{in_city}, {stb_work}{stb_refurbish}{stb_logistics}",
        "cta": ("Escríbenos por WhatsApp con el código STB-03, dinos la marca, el modelo y cuántos decodificadores "
                "tienes, y un asesor te responde. Este contenido usa un Avatar IA."),
    },
    {
        "campaign_code": "OLT-04",
        "angle": "Fuentes y tarjetas de control de OLT",
        "hook": "{olt04_hook}",
        "solution": ("En {company} diagnosticamos y reparamos a nivel componente {olt04_items}, para que recuperes esas "
                     "piezas como repuesto{olt04_tail}.{olt_brands} Recibes una cotización formal y "
                     "reparamos solo con tu autorización."),
        "cta": ("Envíanos un WhatsApp con el código OLT-04, la marca y el modelo de tu equipo, y un asesor revisa tu "
                "caso. Este video usa un Avatar IA."),
    },
    {
        "campaign_code": "ONT-05",
        "angle": "Lotes de ONT de retiro y bajas de suscriptores",
        "hook": "Cada baja de suscriptor te deja una ONT más guardada en la bodega.",
        "solution": ("En {company} {ont05_work} Primero diagnosticamos y te entregamos una cotización formal; "
                     "{ont05_auth} solo con tu autorización.{ont05_close}"),
        "cta": ("Escríbenos por WhatsApp con el código ONT-05 y cuéntanos cuántos equipos tienes, su marca y su "
                "modelo; un asesor te contacta. Video creado con Avatar IA."),
    },
]
# Frases que template_scripts puede acortar u omitir (en este orden) si un dato largo de la KB (el nombre de la
# empresa, la zona…) deja un bloque fuera de límite. Cada una tiene variantes de la preferida a "" (ver
# _template_variants y STATIC_OPTIONAL).
OPTIONAL_PHRASES = ("olt_brands", "stb_logistics", "ont_logistics", "olt01_tail", "olt04_tail", "ont05_close",
                    "ont02_intro", "in_city")
STATIC_OPTIONAL: dict[str, list[str]] = {
    "olt01_tail": [", en lugar de darla de baja o comprar una nueva", ", en lugar de darla de baja", ""],
    "olt04_tail": [" en lugar de desecharlas", ""],
    "ont05_close": [" Así ese inventario puede volver a tu red y no terminar como desecho.", ""],
    "ont02_intro": ["Cada ONT que regresa de campo es inventario detenido. ", ""],
}
# Servicios de OLT que las plantillas nombran, con el id de la KB que los respalda.
OLT_SERVICE_PHRASES = (("olt_pon", "tarjetas PON"), ("olt_control", "tarjetas de control"),
                       ("olt_power", "fuentes de poder"), ("olt_chasis", "chasis"))
# Frases de relleno siempre ciertas según la KB (process y value_proposition), para cuando omitir datos o servicios
# que no están en la KB deja el guion corto: (marcador que indica que ya está, frase).
FILLER_SENTENCES = [
    ("cotizacion formal", "Recibes una cotización formal antes de cualquier reparación."),
    ("se prueba", "Cada equipo reparado se prueba antes de entregarse."),
    ("lotes", "Atendemos lotes de equipos para operadores."),
    ("seguimiento", "Un asesor te da seguimiento."),
    ("como desecho", "Así esos equipos pueden volver a tu red y no terminar como desecho."),
]


# --------------------------------------------------------------------------------------------- validación
# Un anuncio es publicidad (LFPC art. 32): más estricto que el chat. Ni cifras ni palabras de precio, plazo, garantía,
# promesa, acreditación o clientes, aunque la KB tuviera el dato; esos temas los confirma un asesor por escrito. Los
# patrones van sobre el texto normalizado (minúsculas, sin acentos) y usan raíces para cubrir las variantes.
# Ronda 6 (reverif-D-04): "centro de servicio de/del/para" + hasta dos palabras + una marca o "la marca/el fabricante".
# Ronda 7: o una enumeración de equipos más larga ("de OLT, ONT y STB de Huawei", "de equipos de fibra de Huawei"),
# solo con palabras de equipo y conectores: "de Vallejo, donde atendemos equipos Huawei" sigue siendo la ubicación.
_SC_EQUIPMENT_WORD = (r"(?:olt|ont|onu|stb|decos?|decodificador\w*|modem\w*|router\w*|equipos?|tarjetas?|fuentes?|"
                      r"chasis|fibra|optica|redes|red|telecomunicaciones|g?pon|epon|xgs?-?pon|cpe|de|del|y|e|o|la|las|"
                      r"los|el|tus?|sus?)")
# Ronda 8 (r7v-guion-07): también con la marca pegada ("nuestro centro de servicio Huawei", "… ZTE y Huawei") o tras
# "especializado/exclusivo/dedicado en" ("centro de servicio especializado en Huawei").
_SERVICE_CENTER_OF = (r"\bcentros? de servicio (?:(?:de|del|para) (?:(?:\w++ ){0,2}?|(?:" + _SC_EQUIPMENT_WORD
                      + r",?+ ){1,8}?)|(?:(?:especializad|exclusiv|dedicad|enfocad)[oa]s? (?:en|a|de|para) )?)"
                      r"(?:(?:la|las|los|el|una|cada|tus?|sus?) )?")
_MAKERS = (r"marcas?|fabricantes?|fabrica|huawei|zte|fiber ?home|nokia|alcatel\w*|cisco|calix|adtran|ubiquiti|"
           r"mikrotik|tp-?link|v-?sol|c-?data|parks|furukawa|arris|technicolor|sagemcom|motorola|kaon|skyworth|"
           r"intelbras|dasan|raisecom|ericsson|juniper|samsung")
# Ronda 8 (r7v-guion-06): la acreditación como sustantivo ("autorización de Huawei", "la autorización del fabricante",
# "el aval de Huawei", "licencia de Huawei") o la capacitación del fabricante ("capacitados por Huawei"); "con tu
# autorización" es la del prospecto.
_ACCREDITATION_OF = (r"\b(?:(?:autorizacion|aval|acreditacion|licencia|homologacion)(?:es)?(?: oficial(?:es)?)? "
                     r"(?:de|del|por parte de)|(?:capacitad|entrenad|instruid|formad)[oa]s? (?:por|directamente por)) "
                     r"(?:(?:la|las|los|el) )?")
# Ronda 6 (reverif-D-01): el estado como resultado ("regresan en óptimas condiciones", "en excelente estado"). Solo tras
# un verbo de regreso: "envíalas en buenas condiciones de empaque" no promete nada.
_GOOD_STATE = (r"en (?:optimas|excelentes|perfectas|buenas|mejores|inmejorables) condiciones|"
               r"en condiciones (?:optimas|excelentes|perfectas|inmejorables)|"
               r"en (?:excelente|optimo|perfecto|buen|mejor|inmejorable) (?:estado|funcionamiento)")
# Ronda 7 (r6v-GV-11): el verbo del servicio que hace de plazo junto a "en un abrir y cerrar de ojos": primera persona
# del plural ("regresamos", "respondemos"), el regreso al prospecto con clítico ("te las devuelven") o "recibes".
# Ronda 8 (r7v-guion-01): el servicio en cualquier forma (sustantivo, participio, tercera persona: "diagnóstico y
# cotización", "reparada", "de regreso", "regresan"); solo "responder", "contestar" y "recibir" se limitan a la primera
# del plural y a "recibes", y nada cuenta tras "sin", "nadie", "deja de" o "necesita", ni el regreso desde campo: esas
# formas describen la falla ("deja de responder", "nadie te responde", "deja de recibir señal", "nadie la repara").
_SERVICE_ROOTS = r"(?:regres|devolv|devuel|devoluc|entreg|repar|arregl|diagnostic|revis|atend|atiend|cotiz)"
_NOT_SERVICE_BEFORE = "".join(
    rf"(?<!\b{w} )" for w in ("sin", "nadie", "deja de", "dejan de", "dejas de", "necesita", "necesitan", "necesitas",
                              "requiere", "requieren", "requieres",
                              *(f"nadie {c}" for c in ("la", "lo", "las", "los", "le", "les", "te", "se"))))
_FROM_FIELD_AFTER = (r"(?! (?:de|del|desde) (?:(?:tus?|sus?|l[oa]s|la|el) )?(?:campo|suscriptor\w*+|clientes?|"
                     r"usuarios?|calle|instalacion\w*+|retiros?|bajas?|domicilios?)\b)")
_SERVICE_VERB_1PL = (r"(?:\b(?=" + _SERVICE_ROOTS + r")" + _NOT_SERVICE_BEFORE + _SERVICE_ROOTS + r"\w*+"
                     + _FROM_FIELD_AFTER + r"|\b(?:respond|contest|recib)(?:emos|imos|eremos|iremos)\b|"
                     r"\brecib(?:es|iras)\b|\bde vuelta\b|\bqued\w*+ list[oa]s?\b|"
                     r"\bvuelv\w*+ a (?:ti|tus manos|tu (?:red|operacion))\b)")
# Ronda 8 (r7v-guion-10): la elección de terceros en una relativa ("el laboratorio que prefieren los ISPs").
_CHOOSING_VERB = (r"(?:eligen|eligieron|escogen|escogieron|prefieren|prefirieron|recomiendan|recomendaron|buscan|"
                  r"contratan)")
_THIRD_GROUP = (r"(?:(?:l[oa]s|much[oa]s|vari[oa]s|cientos de|miles de|decenas de|tod[oa]s l[oa]s|cada vez mas) )?"
                r"(?:isps?|wisps?|operador\w*|cableras?|carriers?|integrador\w*|telefonicas?|empresas|clientes)")
_AD_TERMS: list[tuple[str, str, str]] = [
    # (etiqueta, ejemplos que se citan en el prompt, patrón)
    # Las formas en pasado ("pagaste", "lo que pagaron") hablan de lo que el prospecto ya compró, no de un precio; "lo
    # pagado" lo cubre "devolución de dinero".
    ("precio o pago", "precio, tarifa, cobro, pagas", r"\bprecios?\b|\btarifa\w*|\bcobr(?:o|os|amos|ar|aremos)\b|"
     r"\bpag(?:o|os|as|amos|an|ue|ues|uen|ar\w*|ando)\b|\bprices?\b"),
    ("moneda o monto", "pesos, dólares, monto", r"\bpesos?\b|\bdolar\w*|\bmxn\b|\busd\b|\bmontos?\b"),
    ("costo", "costo, cuesta, costaría", r"\bcost(?:o|os|e|es|ar|aria|arian|ara|aran|aba|aban|ando|osa|oso|osas|osos)\b"
     r"|\bcuest(?:a|an|e|en)\b"),
    ("a partir de", "a partir de", r"\ba partir de\b"),
    ("IVA", "IVA", r"\biva\b"),
    # "Incluido" (diagnóstico, envío, revisión…) da a entender que no se cobra aparte: es precio aunque no diga cuánto.
    ("gratis o cortesía", "gratis, sin cargo, incluido, por nuestra cuenta, corre por nosotros",
     r"\bgratis\b|\bgratuit\w*|\bsin cargo\b|\bcortesia\w*|\bpor nuestra cuenta\b|\bcorren? por nosotros\b|"
     r"\bnosotros (?:pagamos|cubrimos)\b|\bregal(?:o|os|amos|ar)\b|\bfree\b|\bincluid[oa]s?\b|"
     r"\bincluye\w* (?:el |la |los |las |tu |su )?(?:diagnostico|revision|evaluacion|envio|flete|recoleccion|"
     r"mano de obra)\b"),
    ("descuento", "descuento, rebaja", r"\bdescuentos?\b|\brebaj\w*|\bdiscount\w*"),
    ("promoción", "promoción", r"\bpromocion\w*"),
    ("oferta", "oferta", r"\bofert\w*"),
    ("días u horas", "días, horas, minutos", r"\bdias?\b|\bhoras?\b|\bminutos?\b"),
    ("semana", "semana", r"\bsemanas?\b"),
    ("quincena", "quincena", r"\bquincenas?\b"),
    ("mes", "mes", r"\bmes(?:es)?\b"),
    # "Puntual" solo como plazo ("entrega puntual"); "un diagnóstico puntual" (preciso) es válido.
    ("plazo", "récord, mismo día, a la brevedad, sin esperas, al momento, hoy mismo, mañana, pronto, a tiempo, "
     "en tiempo y forma, en poco tiempo, en el menor tiempo posible, cuanto antes, al toque, veloz, ágil, sin hacerte "
     "esperar, en un abrir y cerrar de ojos",
     r"\brecord\b|\bmismo dia\b|\bal instante\b|\ben minutos\b|\bya mismo\b|\ba la brevedad\b|\bbrevedad\b|"
     r"\ben breve\b|\bsin esperas?\b|\bal momento\b|\bhoy mismo\b|\bmanana\b|\bpront\w*|\benseguida\b|"
     r"\bde volada\b|\bal toque\b|\ba tiempo\b|\bpuntualidad\b|\b(?:entregas?|respuestas?|tiempos?) puntual\w*|"
     r"\b(?:poco|menos|corto) tiempo\b|\ben tiempo y forma\b|\blo antes posible\b|\bsin (?:demoras?|retrasos?)\b|"
     # El plazo como superlativo ("en el menor tiempo posible", "el plazo más corto") y "cuanto antes".
     r"\b(?:menor|minimo|mas (?:corto|breve)) (?:tiempo|plazo)\b|\b(?:tiempo|plazo) (?:minimo|mas (?:corto|breve))\b|"
     r"\bcuanto antes\b|"
     r"\btiempos? de (?:entrega|respuesta)\b|\bvelo[zc]\w*|\bagil\w*|\bprisa\b|\bfast\w*|\bquick\w*|"
     # Ronda 6 (reverif-D-01): la rapidez como modismo. "En un abrir y cerrar de ojos" solo junto a un verbo del
     # servicio ("te las regresamos en un abrir y cerrar de ojos"); en un gancho describe una falla ("en un abrir y
     # cerrar de ojos tu OLT se cae").
     # Ronda 7 (r6v-GV-11): el verbo del servicio en primera persona del plural ("te las regresamos", "respondemos") o
     # el regreso al prospecto ("te las devuelven", "recibes"); "tu OLT deja de responder" y "nadie te responde"
     # describen la falla.
     r"\bsin hacer(?:te|le|les|los)? esperar\b|"
     + _SERVICE_VERB_1PL + r"[^.;:!?]{0,40}?\ben un (?:abrir y cerrar de ojos|santiamen|parpadeo)\b|"
     r"\ben un (?:abrir y cerrar de ojos|santiamen|parpadeo)\b[^.;:!?]{0,40}?" + _SERVICE_VERB_1PL),
    # Garantía implícita: reparar otra vez si vuelve a fallar (la KB no tiene garantía confirmada).
    ("garantía", "garantía, si vuelve a fallar la reparamos otra vez",
     r"\bgarant\w*|\bwarrant\w*|\bguarant\w*|"
     r"\bsi (?:\w+ ){0,4}?(?:vuelve|vuelven|volviera|volvieran|regresa|regresan) a (?:fallar|danarse|descomponerse)\b|"
     r"\b(?:la|lo|las|los) (?:reparamos|arreglamos|revisamos|cambiamos) (?:otra vez|de nuevo|nuevamente)\b"),
    # "Cobertura" y "cubrimos" solo junto a garantía, fallas o costos: "deja sin cobertura a tus suscriptores" y
    # "cubrimos OLT, ONT y STB" son válidos.
    ("garantía permanente", "de por vida, para siempre, permanente, respaldo, cobertura contra fallas",
     r"\bde por vida\b|\btoda la vida\b|\bpara siempre\b|\bde por siempre\b|\bpermanente\w*|\bvitalici\w*|"
     r"\brespald\w*|\bcobertura (?:contra|total|completa|extendida|garantizada|permanente|de (?:por vida|garantia|"
     r"fallas?|reparacion\w*))\b|\bcubiert[oa]s? (?:contra|por|de por|para)\b|"
     r"\bcubrimos (?:\w+ ){0,2}?(?:fallas?|garantias?|reparacion\w*|danos?|costos?|gastos?|envios?)\b|\blifetime\b"),
    ("duración o antigüedad", "semestre, años, anual, década, desde hace, trayectoria, amplia experiencia",
     r"\bsemestr\w*|\btrimestr\w*|\bbimestr\w*|\banos?\b|\banual\w*|\bdecadas?\b|\blustros?\b|\bdesde hace\b|"
     r"\btrayectoria\w*|\bfundad[oa]s? en\b|\b(?:amplia|gran|mucha|larga|vasta|probada|solida) experiencia\b|"
     r"\bexperiencia (?:comprobada|probada|de sobra)\b"),
    ("rápido", "rápido", r"\brapid\w*"),
    ("exprés", "exprés", r"\bexpres\w*|\bexpress\b"),
    ("urgente", "urgente", r"\burgen\w*"),
    ("inmediato", "inmediato", r"\binmediat\w*"),
    # "Restablecimiento (a valores) de fábrica" es un servicio de la KB; "calidad de fábrica" es "como nuevo".
    ("como nuevo", "como nuevo, como si fueran nuevas, nuevecito, calidad de fábrica, quedan prácticamente nuevas",
     r"\bcomo nuev[oa]s?\b|\bnuev(?:ecit|it)[oa]s?\b|\bde paquete\b|\b(?:calidad|condiciones|estado) de fabrica\b|"
     r"\bcomo (?:de fabrica|el primer dia|recien salid\w*)\b|\bsalid[oa]s? de fabrica\b|"
     # "Como si fueran nuevas", "como si estuvieran recién comprados": la comparación con lo nuevo, en cualquier forma.
     r"\bcomo si (?:\w+ ){1,2}?(?:nuev[oa]s?|recien \w+)\b|\bcomo recien (?:comprad|estrenad)\w*|"
     # Ronda 6 (reverif-D-01): "quedan prácticamente nuevas", "te las regresamos casi nuevas": lo nuevo como resultado
     # del servicio. Sin el verbo, "¿ONTs casi nuevas guardadas en tu bodega?" describe el inventario del prospecto.
     r"\b(?:(?:qued|regres|vuelv|volv|dej|entreg|devolv|luc)\w*+|sal(?:e|en|dran?)|recib(?:es|iras))(?: \w++){0,3}? "
     r"(?:(?:practicamente|casi|virtualmente|totalmente|completamente) (?:como )?nuev[oa]s?|renovad[oa]s?)\b"),
    # Tres familias: certeza ("tenlo por seguro", "seguro que queda"; "seguro tienes ONTs en bodega" es válido),
    # universalidad (todo se repara: cualquier / todas las / sin importar la marca o la falla) y promesa de resultado
    # (devolver o entregar el equipo "funcionando": la KB dice que no todo equipo es reparable).
    ("promesa o certeza", "prometer, sin falla, tenlo por seguro, sin duda, lo que sea, sin letras chiquitas, "
     "cualquier falla, todas las marcas, sin importar la falla, te la devolvemos funcionando",
     r"\bpromet\w*|\bpromesa\w*|\bsin fallas?\b|\bten(?:lo|la|los|las)? por (?:seguro|hecho)\b|\bsin duda\w*|"
     r"\b(?:es|esta|queda) segur[oa] que\b|\ba lo seguro\b|\bsegurisim\w*|"
     r"\b(?:seguro|segura|seguramente)(?: que)? (?:(?:la|lo|las|los|tu|tus|se|te|ya) )?(?:qued|funcion|repar|vuelv|"
     r"regres|recuper|arregl|sirv|oper|rescat|levant|enciend|prend)\w*|"
     r"\b(?:reparacion|resultado|exito|solucion|arreglo)(?:es)? segur[oa]s?\b|"
     r"\blo que sea\b|\bletras? (?:chiquitas?|pequenas?)\b|"
     r"\bcualquier (?:falla|equipo|marca|modelo|dano)\b|\btodo (?:se repara|tiene (?:arreglo|reparacion|solucion))\b|"
     r"\btod[oa]s (?:las |los )?(?:marcas|modelos|fallas|danos|averias|problemas)\b|\bsin importar\b|"
     r"\bno importa (?:la|el|los|las|que|cual|si)\b|\bsean? cual(?:es)? sean?\b|\btodo tipo de\b|\bde todo tipo\b|"
     r"\btoda clase de\b|\b(?:devolv|regres|entreg|dej)\w*\b[^.;:!?]{0,40}?\b(?:funcionando|operando|"
     r"en perfecto estado|al cien|listas? para (?:operar|usar|funcionar))\b|\bsin riesgo\w*|\bcero riesgo\w*"),
    # Promesa de resultado por su estructura y no por un verbo: el equipo (sujeto expreso o elíptico) vuelve, regresa,
    # sale o queda, en indicativo, en un estado de operación ("vuelven a operar", "regresan operativos", "vuelve a tu
    # red funcionando", "salen del laboratorio funcionando"). El modal y el subjuntivo no afirman ("pueden volver a
    # operar", "para que vuelvan a tu inventario"); _hedged quita además la negación ("no siempre vuelven a operar"),
    # la condición ("si la reparación es viable, vuelven a operar") y la pregunta.
    ("promesa de resultado", "vuelven a operar, regresan operativos, vuelve a tu red funcionando, salen funcionando, "
     "regresan en óptimas condiciones; di «pueden volver a operar»",
     r"\b(?:vuelv(?:e|en)|volver(?:a|an)|regres(?:a|an|ara|aran)|sal(?:e|en|dra|dran)|qued(?:a|an|ara|aran)|"
     r"(?:va|van) a (?:volver|regresar|salir|quedar))\b(?: [^ .;:!?¿¡,]+){0,4}? "
     r"(?:a (?:operar|trabajar|servir|funcionar|jalar|dar servicio|estar en servicio)|al servicio|"
     r"a (?:tu|su|la) (?:red|inventario|operacion)|operativ[oa]s?|funcionando|operando|jalando|funcionales?|"
     + _GOOD_STATE + r")\b|"
     # Ronda 6 (reverif-D-01): el estado como resultado, también en primera persona ("te las regresamos en óptimas
     # condiciones"); como promesa de resultado, la condición y la pregunta indirecta la matizan (_hedged).
     r"\b(?:regresamos|devolvemos|entregamos|dejamos)\b(?: [^ .;:!?¿¡,]+){0,4}? (?:" + _GOOD_STATE + r")\b"),
    ("asegurar", "asegurar", r"\basegur\w*"),
    ("cien", "cien, cientos", r"\bcien\b|\bcientos?\b"),
    ("devolución de dinero", "reembolso, dinero de vuelta, te regresamos lo pagado",
     r"\breembols\w*|\bdinero de vuelta\b|\bdevolucion (?:de|del) (?:tu |su )?dinero\b|"
     r"\b(?:regres|devolv|reintegr)\w* (?:tu |el |su )?(?:dinero|pago)\b|\blo pagado\b|"
     r"\b(?:regres|devolv|reintegr)\w*\b[^.;:!?]{0,20}?\blo que (?:\w+ )?(?:pagaste|pagaron|pagas|invertiste|"
     r"gastaste)\b"),
    ("comparación de precio", "ahorro, accesible, económico, barato, la mitad, una fracción, menos que uno nuevo, "
     "inversión, competitivo, más rentable",
     r"\bahorr\w*|\baccesibles?\b|\beconomic\w*|\bbarat\w*|\bmitad\b|\bfraccion\w*|"
     r"\bmenos que (?:por |uno|una|un equipo|comprar|reemplaz\w*|lo que)|\binversion\w*|\bcompetitiv\w*|"
     r"\bmodic\w*|\bmas rentab\w*|\brentabilidad\b|\bcheap\w*"),
    # "Centro de servicio" solo como acreditación (autorizado, oficial, de una marca); "nuestro centro de servicio en
    # Vallejo" es válido.
    ("acreditación", "distribuidor autorizado, personal o reparación autorizada, certificado, oficial, representante, "
     "exclusivo, socio, avalado, autorización o aval de la marca, centro de servicio <marca>",
     r"\bdistribuidor\w*|\bcertificad\w*|\bcertificaci\w*|\boficial\w*|\bpartner\w*|"
     # Ronda 7 (README-04): "autorizado" con cualquier sujeto ("reparación autorizada", "personal autorizado",
     # "autorizados por Huawei"); la autorización del prospecto la excusa _excused ("lo autorizado", "una vez
     # autorizada la cotización", "la reparación autorizada por ti").
     r"\bautorizad[oa]s?(?: por)?\b|"
     r"\brepresentant\w*|\bexclusiv\w*|\bsocios?\b|\bavalad\w*|\bacreditad\w*|\bhomologad\w*|"
     r"\bcentros? de servicio (?:autorizad\w*|certificad\w*|avalad\w*|acreditad\w*)\b|"
     # Ronda 6 (reverif-D-04): "centro de servicio de/del/para" solo es acreditación con una marca, "la marca" o "el
     # fabricante" ("centro de servicio de Huawei"); "nuestro centro de servicio de Vallejo" o "del norte de la
     # ciudad" es la ubicación. Las marcas de la KB que no estén aquí las agrega ad_content_errors(brands=…).
     + _SERVICE_CENTER_OF + r"(?:" + _MAKERS + r")\b|" + _ACCREDITATION_OF + r"(?:" + _MAKERS + r")\b|"
     r"\bsomos (?:un )?centro de servicio\b|\bservicio (?:tecnico )?autorizad\w*|\bconcesionari\w*|"
     r"\baliad[oa]s? (?:de|oficial\w*|estrategic\w*)\b"),
    # Superlativo por su forma, no por una lista de frases: "el/la más", "más <cualidad>" (sin artículo pegado) y
    # "más <algo> de México / del país". "Lo más importante: …" es una forma de hablar, no un superlativo de la empresa.
    ("superlativo", "el mejor, el mayor, el más grande, el más confiable, de referencia, número uno, líder, primer "
     "lugar, primera opción, primera elección, pioneros, de los primeros, el preferido de, elegido por, el laboratorio "
     "de confianza de, reconocido en, único en, de primer nivel, de excelencia, de primera",
     r"\b(?:el|la|los|las|lo) (?:mejor(?:es)?|mayor(?:es)?)\b|\b(?:el|la|los|las) mas\b|\bmejores\b|\bnumero uno\b|"
     r"\blider\w*|\bunic[oa]s? (?:en|del?)\b|\bmas grandes?\b|\bprimer lugar\b|\binigualabl\w*|\bincomparabl\w*|"
     r"\bsin (?:igual|competencia|comparacion)\b|\bmejor (?:que|opcion|calidad|servicio)\b|"
     r"(?<!lo )\bmas (?:confiabl\w*|complet[oa]s?|important\w*|experimentad\w*|reconocid\w*|capacitad\w*|"
     r"profesional\w*|seri[oa]s?|solid[oa]s?|preparad\w*|especializad\w*|eficaz\w*|eficient\w*|avanzad\w*|"
     r"modern[oa]s?|precis[oa]s?|recomendad\w*|conocid\w*|buscad\w*|solicitad\w*|calificad\w*|equipad\w*)\b|"
     r"\bmas \w+ (?:de|del|en) (?:mexico|el pais|todo el pais|la republica|la region|latinoamerica|el mercado|"
     r"la industria|el sector)\b|\b(?:laboratorio|taller|empresa|centro|proveedor|opcion|nombre)(?:es|s)?"
     # Ronda 7 (r6v-GV-09): también "centro de servicio de referencia / de primer nivel" y "el centro de servicio del
     # sector" (la excepción de "centro de servicio de…" es solo para la ubicación).
     r"(?: de servicio)? de (?:referencia|primer nivel|clase mundial|talla mundial|excelencia)\b|"
     # Ronda 8 (r7v-guion-08): "de primer nivel", "de excelencia", "de clase / talla mundial" y "de primera" califican
     # cualquier sustantivo ("reparación de primer nivel", "técnicos de primer nivel", "un servicio de primera"); "de
     # primera mano" o "de primera necesidad" no son elogios.
     r"\b(?:\w++ )?de (?:primer nivel|clase mundial|talla mundial|excelencia|primerisim[oa]|"
     r"primera(?! (?:mano|necesidad|vez|instancia|impresion)\b))\b|"
     # Ronda 8 (r7v-guion-09): también "el laboratorio de la industria".
     r"\b(?:el|la) (?:laboratorio|taller|empresa|centro|proveedor)(?: de servicio| de reparacion)?"
     r" (?:del (?:sector|ramo|gremio|medio|mercado)|de la industria)\b|\breferentes?\b|"
     # El primer lugar en la preferencia o en el tiempo ("la primera opción de los ISPs", "pioneros", "el laboratorio
     # preferido de…", "reconocido en el sector"); "tu primera opción" habla del prospecto.
     r"(?<!\btu )(?<!\bsu )\bprimera (?:opcion|eleccion)\b|\bpioner[oa]s?\b|"
     r"\b(?:preferid|favorit|consentid)[oa]s? (?:de|del|por|en|entre)\b|"
     r"\breconocid[oa]s? (?:en|por|como|entre|a nivel)\b|"
     # Ronda 6 (reverif-D-02): la elección de terceros y el primer lugar en el tiempo, anclados a la empresa: "el
     # laboratorio elegido por muchos ISPs" (ver la última alternativa), "somos de los primeros", "uno de los primeros
     # laboratorios" (no "una de las primeras fallas"), "el laboratorio de confianza / de cabecera de muchos ISPs" (no
     # "tu laboratorio de confianza").
     r"\b(?:somos|fuimos|seremos)(?: \w++){0,2}? (?:(?:uno |una )?(?:de|entre) )?l[oa]s primer[oa]s\b|"
     r"\b(?:de|entre) l[oa]s primer[oa]s (?:laboratorio|empresa|taller|proveedor|centro|especialista)(?:e?s)?\b|"
     r"\b(?:laboratorio|empresa|taller|proveedor|socio|opcion|centro|nombre|equipo)(?:es|s)?(?: de servicio)? de "
     r"(?:confianza|cabecera) (?:de|del|entre|para) (?:los|las|muchos|muchas|varios|varias|cientos|miles|decenas|"
     r"isps?|wisps?|operadores|cableras|empresas|clientes|integradores|carriers?)\b|"
     # Ronda 7 (r6v-GV-10, r6v-GV-13): "elegido/escogido por" cuenta con cualquier complemento; _excused decide por lo
     # elegido: la empresa ("Somos el laboratorio elegido por tus colegas") o el equipo del prospecto ("Diagnosticamos
     # los equipos elegidos por el operador").
     r"\b(?:elegid|escogid)[oa]s? (?:por|entre)\b"),
    # Volumen del laboratorio; "¿montones de decodificadores en tu bodega?" habla del inventario del prospecto.
    ("volumen", "miles de, decenas de, montones",
     r"\bmiles\b|\bmillar\w*|\bcentenar\w*|\bincontables\b|\binnumerables\b|\bmuchisim[oa]s\b|"
     r"(?<!tienes )\b(?:montones|decenas)\b(?![^.?!]*\b(?:en|de) tus?\b)"),
    ("cliente o testimonio", "nombres de clientes, testimonios, confían en nosotros, con la confianza de, gozamos de "
     "la confianza de, los principales operadores, el laboratorio de muchos ISPs, el laboratorio que prefieren los "
     "ISPs, nos han elegido",
     r"\btelmex\b|\btotalplay\b|\bizzi\b|\bmegacable\b|\baxtel\b|\btelcel\b|\bdish\b|\bsky\b|\bstarlink\b|"
     r"\bat ?& ?t\b|\bcablemas\b|\btelnor\b|\bbestel\b|\bmaxcom\b|\bcablevision\b|\bmovistar\b|\btestimoni\w*|"
     # La confianza de otros en la empresa; "tus suscriptores confían en tu red" y "la confianza de tus suscriptores"
     # hablan del prospecto.
     r"\bclientes como\b|\bconfian en nosotros\b|\bconfiaron en nosotros\b|\bya confian\b|"
     r"\bconfi(?:an|aron)\b(?! en (?:tu|tus)\b)|\bcon la confianza de\b(?! (?:tu|tus)\b)|"
     # Ronda 6 (reverif-D-02): "gozamos de la confianza de muchos ISPs", "nos hemos ganado la confianza de…".
     r"\b(?:gozamos|tenemos|disfrutamos|nos (?:hemos )?ganado|hemos ganado|nos ganamos) (?:de |con )?la confianza\b"
     # Ronda 7 (r6v-GV-13): "tenemos la confianza de que tu equipo puede volver a operar" es certeza, no clientes.
     r"(?! de (?:tu|tus|que)\b)|"
     # Ronda 7 (r6v-GV-09): "el centro de servicio de los ISPs de la región" (los clientes implícitos).
     r"\bcentros? de servicio (?:de|del) (?:(?:l[oa]s|much[oa]s|vari[oa]s|cientos de|miles de|decenas de) )?(?:isps?|"
     r"wisps?|operador\w*|cableras?|carriers?|integrador\w*|telefonicas?)\b|"
     # Ronda 8 (r7v-guion-09): lo mismo con laboratorio, taller, empresa o proveedor, con determinante ("el laboratorio
     # de muchos ISPs", "el taller de los operadores", "el laboratorio de reparación de muchos ISPs").
     r"\b(?:laboratorio|taller|empresa|proveedor)(?:es|s)?(?: de (?:servicio|reparacion|diagnostico))? (?:de|del) "
     r"(?:l[oa]s|much[oa]s|vari[oa]s|cientos de|miles de|decenas de|tod[oa]s l[oa]s|diversos|numerosos) (?:isps?|"
     r"wisps?|operador\w*|cableras?|carriers?|integrador\w*|telefonicas?)\b|"
     # Ronda 8 (r7v-guion-10): la elección de terceros en forma verbal: compuesta ("nos han elegido", "nos han
     # confiado") o en una relativa sobre la empresa ("el laboratorio que prefieren los ISPs", "que muchos ISPs
     # eligen").
     r"\bnos (?:(?:han|habian|hemos) )?(?:eligen|eligieron|elegido|escogen|escogieron|escogido|prefieren|prefirieron|"
     r"preferido|recomiendan|recomendaron|recomendado|confiado|contratado)\b|"
     r"\b(?:(?:laboratorio|taller|empresa|proveedor|centro|opcion|nombre|especialista)(?:es|s)?(?: de (?:servicio|"
     r"reparacion|diagnostico|confianza))?|somos (?:l[oa]s?|el)|(?:somos|nuestro) (?:el |un )?equipo(?: \w++)?) "
     r"(?:a )?que (?:(?:ya|mas|siempre) )?(?:"
     + _CHOOSING_VERB + r" " + _THIRD_GROUP + r"|" + _THIRD_GROUP + r" (?:(?:ya|mas|siempre) )?" + _CHOOSING_VERB
     + r")\b|\bsomos (?:a )?quienes (?:(?:ya|mas) )?" + _CHOOSING_VERB + r" " + _THIRD_GROUP + r"\b|"
     r"\bprincipales (?:operadores|isps?|wisps?|empresas|cableras|clientes|proveedores|compan\w+|carriers?|"
     r"integradores|telefonicas)\b|\bgrandes (?:operadores|isps?|empresas|cableras|carriers?|telefonicas|"
     r"compan\w+)\b|\bcada vez mas (?:isps?|wisps?|operadores|empresas|cableras|clientes|integradores)\b|"
     r"\boperadores (?:mas )?important\w*|\bya (?:\w+ ){1,4}?con nosotros\b"),
]
FORBIDDEN_AD_TERMS: list[tuple[str, re.Pattern[str]]] = [(label, re.compile(rx)) for label, _, rx in _AD_TERMS]
_ARTICLES = {"un", "una", "uno"}
# "medio", "media" y "par" solo son números antes de una unidad ("medio año", "par de días"); "por medio de", "a la
# par" y "media escala" no lo son.
_FRACTION_WORDS = {"medio", "media", "par"}
_UNITS = (r"(?:anos?|mes(?:es)?|semanas?|dias?|horas?|minutos?|segundos?|quincenas?|jornadas?|docenas?|decenas?|"
          r"centenas?|centenar(?:es)?|millon(?:es)?|mil|siglos?|decadas?|lustros?|pesos?|dolar(?:es)?)")
_AD_CODE_RE = re.compile(r"\b(?:OLT|ONT|STB)[-_ ]?\d{2,3}\b", re.I)
_NUMBER_WORDS_RE = re.compile(
    r"\b(" + "|".join(sorted((w for w in NUMBER_WORDS if w not in _ARTICLES | _FRACTION_WORDS),
                             key=len, reverse=True)) + r")\b")
_FRACTION_RE = re.compile(r"\b(medio|media|par)\s+(?:de\s+)?" + _UNITS + r"\b")
# El avatar no se presenta como persona ni como empleado (autopresentación en primera persona o con nombre). Habla en
# nombre de la empresa, en primera persona del PLURAL: "escríbeme", "dime", "yo reviso" lo presentan como una persona.
# "Te saluda el equipo de…" es un saludo de la empresa; "un asesor revisa personalmente tu caso" es un hecho del
# proceso.
_PERSONA_RE = re.compile(
    r"\bsoy\b(?!\s+(?:un|una)\s+avatar)|\bme llamo\b|\bmi nombre\b|\b(?:les|te|los|las)\s+habla\b|"
    r"\b(?:les|te|los|las)\s+saluda\b(?!\s+(?:el|todo el|nuestro) equipo\b)|"
    r"\b(?:te|les|los|las)\s+atiendo\b|\batiendo yo\b|\bsu servidora?\b|\byo mism[oa]\b|\byo\b|"
    r"\bpersonas? (?:real|reales|de verdad)\b|\bser(?:es)? human[oa]s?\b|\bde carne y hueso\b|"
    r"\b(?:escrib[ea]|mand[ae]|envi[ae]|llam[ae]|cuent[ae]|marca|marque|habl[ae]|contact[ae]|pregunt[ae]|avis[ae]|"
    r"busca|busque|sigue|siga|coment[ae]|platic[ae]|platique|deja|deje|comparte|comparta|confirm[ae]|consult[ae]|"
    r"di|da|de|diga)me\b|"
    r"\b(?:reviso|atiendo|recomiendo|respondo|contesto|ayudo|espero|invito|explico|cotizo|ofrezco)\b|"
    # Primera persona del singular sin pronombre: verbos que no son sustantivos ("estoy aquí para ayudarte"), el
    # posesivo ("mi equipo", "en mi laboratorio") y "trabajo en/para…" como verbo (sin artículo: "un trabajo en equipo"
    # es sustantivo).
    r"\b(?:estoy|estare|tengo|puedo|quiero|voy|hago|doy|digo|creo|conozco|necesito|conmigo|formo parte)\b|"
    r"\bmis?\b|(?<!\bun )(?<!\bel )(?<!\bsu )(?<!\btu )(?<!\bde )(?<!\bcada )(?<!\beste )(?<!\bese )(?<!\bnuestro )"
    r"\btrabajo (?:en|para|con|como)\b|"
    # Ronda 6 (reverif-D-03): la primera persona con "me" ("me encantará ayudarte", "me da gusto atenderte") y el
    # adjetivo en singular ("encantada de ayudarte"); "estaremos encantados de…" es plural.
    r"\bme (?:encant|gust|alegr|complac|emocion|fascin)\w*|\bme da(?:ra|ria)? (?:mucho )?gusto\b|"
    r"\bencantad[oa] de\b", re.I)
# Ronda 6 (reverif-D-03): la voz del prospecto en una pregunta que abre con el interrogativo ("¿Y ahora qué hago con
# tantas ONTs dañadas?", "¿Qué puedo hacer con…?") no presenta al avatar como persona; "¿Sabes qué hago con tus ONTs?"
# (la pregunta no abre con el interrogativo) sigue siendo primera persona del singular.
_PROSPECT_VERBS = {"estoy", "tengo", "puedo", "quiero", "voy", "hago", "doy", "digo", "necesito"}
_PROSPECT_QUESTION_RE = re.compile(
    r"¿\s*+(?:y\s+)?(?:ahora\s+|entonces\s+|luego\s+)?(?:que|como|donde|a donde|cuando|cuanto|cuantas|cuantos|a quien|"
    r"con quien|para que|por que)\s+(?:mas\s+|ya\s+)?$")
# Primera persona del singular con pronombre ("te recomiendo", "te espero", "les ofrezco"): se busca sobre el texto
# CON acentos, porque "¿te pasó?" (pretérito, válido) y "te paso" (yo) solo se distinguen por el acento. Se excluyen
# los pretéritos irregulares sin acento, también los compuestos ("te dijo", "le dio", "se te descompuso", "le
# mantuvo"), y "se te/se le" + verbo, que es impersonal o de tercera persona ("¿se te descompuso…?").
_FIRST_PERSON_RE = re.compile(
    r"(?<!\bse )\b(?:te|le|les)(?:\s+(?:lo|la|los|las))?\s+(?!(?:lo|la|los|las|dio|vio|fue|pudo|supo|cupo|hubo|"
    r"\w*(?:hizo|puso|quiso|tuvo|anduvo|trajo|dijo|dujo|vino))\b)[a-záéíóúñü]{2,}o\b")
# El avatar como empleado: "como ingeniera de <empresa>", "como técnico de nuestro laboratorio". "Como técnico, sabes…"
# (le habla al prospecto) es válido: se exige que el cargo sea de la empresa.
_ROLE_RE = (r"\bcomo (?:el |la |un |una |tu |su )?(?:ingenier[oa]|tecnic[oa]|asesor[a]?|especialista|gerente|"
            r"director[a]?|encargad[oa]|emplead[oa]|expert[oa]|fundador[a]?|duen[oa]|vendedor[a]?|ejecutiv[oa]|"
            r"jef[ea]|representante)\s+(?:de|del|en)\s+(?:{company}|nuestr[oa]s?\b|est[ea]\b|el laboratorio\b|"
            r"la empresa\b)")
# Negar o matizar la divulgación de IA ("no usa un Avatar IA", "nada de IA", "es broma").
_AI_DENIAL_RE = re.compile(
    r"\bno\s+(?:\w+\s+){0,3}?(?:avatar|ia|inteligencia artificial|bot|robot)\b|\bnada de (?:avatar|ia)\b|"
    r"\bsin (?:avatar|ia)\b|\bbroma\b|\bmentira\b|\bno es (?:cierto|verdad)\b", re.I)
# Cobertura fuera del país: solo si la KB lo dice (se busca la misma palabra en la KB), no contra una lista de países.
_ABROAD_RE = re.compile(r"\bextranjer\w*|\binternacional\w*|\botros paises\b|\bcualquier pais\b|"
                        r"\bfuera (?:de mexico|del pais)\b|\btodo el mundo\b|\b(?:del|el|al) mundo\b|\bmundial\w*|"
                        r"\bcontinent\w*|\bultramar\b|\b(?:latino|centro|norte|sud|sur)america\w*|\bglobal\w*")
_WORD_RE = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+(?:[-'][A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+)*")
_ALWAYS_OK_NAMES = {"whatsapp", "avatar", "ia"}
# Afirmaciones de servicio que exigen el servicio en la KB: (patrón, ids que la respaldan, descripción).
_SERVICE_CLAIMS = [
    (re.compile(r"\bchasis\b"), {"olt_chasis"}, "chasis"),
    (re.compile(r"\bfuentes?\b"), {"olt_power"}, "fuentes de poder"),
    (re.compile(r"\btarjetas? (?:de )?control\w*|\btarjetas? controlador\w*|\bcontroladoras?\b"), {"olt_control"},
     "tarjetas de control"),
    (re.compile(r"\btarjetas? (?:de servicio )?(?:g|e|xg|xgs)?pon\b"), {"olt_pon"}, "tarjetas PON"),
]
_EQUIPMENT_MENTIONS = {"ONT": re.compile(r"\bont\w*|\bonu\w*|\bmodem\w*"),
                       "STB": re.compile(r"\bstb\w*|\bdecodificador\w*|\bdecos?\b"),
                       "OLT": re.compile(r"\bolt\w*")}


def _quote(m: re.Match[str]) -> str:
    """La frase que violó una regla, para que la corrección diga qué cambiar (texto normalizado: sin acentos)."""
    return f"«{' '.join(m.group(0).split())}»"


def _cite(items: Any) -> str:
    """Cada dato que violó una regla (cifra, número escrito, nombre, código…) entre « », separados por comas."""
    return ", ".join(f"«{' '.join(str(x).split())}»" for x in items)


# Etiquetas de _AD_TERMS cuyo patrón solo cuenta si la afirmación no está negada, condicionada ni en pregunta.
_HEDGED_TERMS = {"promesa de resultado"}
_CONDITION_RE = re.compile(r"\bsi (?:la|el|los|las|lo|es|son|su|sus|tu|tus|tiene|tienen|hay|se|un|una|al|tras|"
                           r"despues|con|cada|todo|procede|aplica|resulta)\b|\bsiempre que\b|\bsolo si\b")


# Ronda 6 (reverif-new-D#26): la condición después del verbo, en su cláusula ("regresa a tu red solo si la reparación es
# viable", "vuelven a operar siempre que…"); la cláusula termina en "y", "pero"… ("vuelven a operar y, si la reparación
# no es viable, te avisamos" sí promete).
# Ronda 7 (r6v-GV-02): y solo si la condición abre la cláusula y habla de la viabilidad del servicio ("solo si la
# reparación es viable", "siempre que el diagnóstico lo confirme", "cuando tiene arreglo"). No matizan "siempre que las
# reparamos" (cada vez), "cuando la reparación termina" (tiempo), "como si…" (comparación) ni el "si" de otra
# subordinada (", cosa que no pasa si las tiras").
# Ronda 8 (r7v-guion-13): entre la promesa y la condición caben dos complementos cortos ("vuelven a operar en tu red
# solo si…", "… con tus suscriptores siempre que…"). Ronda 8 (r7v-guion-02): el predicado de viabilidad va en la
# cláusula del "si/cuando": la ventana no cruza una causal ni una relativa ("cuando nos las mandas, porque aquí se pueden
# reparar", "…, pues nuestro diagnóstico lo permite", "…, que lo permite", "… donde se pueden reparar").
_TAIL_HEDGE_RE = re.compile(
    r"(?:\s++(?:en|con|a|al|para|de|del|desde)\s++(?:(?:tu|tus|su|sus|la|las|el|los|nuestr[oa]s?)\s++)?\w++){0,2}"
    r"\s*+,?\s*+(?:(?:solo|solamente|unicamente)\s++)?(?:si|siempre que|siempre y cuando|cuando|en caso de que)\b"
    r"(?:(?!\b(?:porque|pues|ya que|puesto que|dado que|donde)\b|,\s*+(?:que|lo que|lo cual|cosa que|como|"
    r"(?:la|el|las|los) cual(?:es)?)\b)[^.;:!?]){0,60}?(?:"
    r"\b(?:es|sea|son|sean|resulta|resulte|resultan|resulten) (?:viables?|reparables?|posibles?|favorables?|"
    r"recuperables?|costeables?)\b|"
    r"\b(?:procede|proceda|proceden|procedan|aplica|aplique|aplican|apliquen)\b|"
    r"\b(?:tiene|tienen|tenga|tengan|hay|haya) (?:arreglo|reparacion|solucion|remedio)\b|"
    r"\blo (?:permite|permita|permiten|permitan|confirma|confirme|confirman|confirmen|amerita|amerite|indica|indique|"
    r"determina|determine|valida|valide|recomienda|recomiende)\b|"
    r"\bse (?:puede|pueda)\b|\b(?:puede|pueden|pueda|puedan) (?:reparar|recuperar|arreglar)\w*+)")
_CLAUSE_END_RE = re.compile(r"[.;:!?]|(?<!\bsiempre )\b(?:y|e|pero|aunque|mientras)\b")  # "siempre y cuando" no corta
# Ronda 6 (reverif-new-D#26): la pregunta indirecta ("te decimos cuáles vuelven a operar", "qué tarjetas vuelven a
# operar", "solo cobra sentido si vuelven a operar"). Se busca en el texto CON acentos: "qué" (interrogativo) frente a
# "que" (te confirmamos que todas vuelven…) y "si" frente a "sí vuelven a operar". "Las tarjetas, las cuales vuelven a
# operar" afirma; "¡qué bien vuelven a operar!" también.
# Ronda 7 (r6v-GV-03): "por qué" presupone el resultado ("te explicamos por qué tus ONTs regresan a tu red"), y
# "cuántas" solo deja abierto el resultado tras un verbo de informar ("te decimos cuántas regresan"; no "te sorprenderá
# / verás / te mostramos cuántas regresan", que prometen una tasa alta).
_INDIRECT_QUESTION_RE = re.compile(
    r"(?:(?<!\bpor )\b(?:qué|cuál|cuáles)(?!\s+(?:bien|rápido|rapido|fácil|facil|pronto|tan|tant[oa]s?|más|mas|gusto|"
    r"alivio|alegría|alegria|maravilla|padre)\b)(?:\s+\w++){0,4}|"
    r"\b(?:decimos|diremos|confirmamos|confirmaremos|informamos|informaremos|indicamos|indicaremos|sabrás|sabras|"
    r"sabes|saber)\b(?:\s+\w++){0,2}?\s+(?:cuántas|cuántos|cuánto|cuánta)(?:\s+\w++){0,4}|"
    r"(?<!\blas )(?<!\blos )\bcuales|\bsi)\s+$")
# Ronda 8 (r7v-guion-04): la negación retórica ("no te imaginas", "ni te imaginas", "no vas a creer", "no sabes") no
# niega el resultado, y tras ella o tras un verbo de sorpresa o agrado ("te sorprenderá saber cuántas…", "te alegrará
# saber cuáles…", "imagina qué…") la pregunta indirecta tampoco lo deja abierto: las dos prometen una tasa alta.
_RHETORICAL_NEG_RE = re.compile(r"\b(?:no|ni|nunca|jamas)\s++(?:(?:te|se|lo|me)\s++){0,2}(?:imagin\w*+|creeri\w*+|"
                                r"(?:vas|va|van) a creer|sabes|tienes (?:idea|una idea)|te das (?:una )?idea)\b")
_EMOTIVE_HEAD_RE = re.compile(r"\b(?:sorprend|alegr|encant|asombr|impresion|maravill|fascin|emocion|imagin)\w*+")
# Ronda 8 (r7v-guion-12): la pregunta indirecta respondida (": la gran mayoría", "y son casi todas") y la condición
# afirmada ("…, y la gran mayoría lo es", "y casi todas lo tienen", "que es casi siempre", "y lo es en la mayoría de
# los casos") no matizan: el validador de anuncios lo reconoce por su cuenta, como el guardarraíl con ": todas".
_HIGH_SHARE = (r"(?:(?:casi|practicamente)\s++)?(?:tod[oa]s|siempre|la\s++(?:gran\s++)?mayoria(?:\s++de\s++(?:los\s++"
               r"casos|las\s++veces))?)")
_HEDGE_ANSWERED_RE = re.compile(
    r"[:;](?:\s++(?:casi|practicamente|normalmente|generalmente|son)){0,2}+\s++(?:tod[oa]s|la\s++(?:gran\s++)?"
    r"mayoria|siempre)\b(?!\s++(?:l[oa]s\s++)?que\b|\s++de\s++l[oa]s\s++que\b)|"
    r"\b(?:son|sean|seran|resultan)\s++(?:(?:casi|practicamente)\s++)?(?:tod[oa]s|la\s++(?:gran\s++)?mayoria)\b"
    r"(?!\s++(?:l[oa]s\s++)?que\b|\s++de\s++l[oa]s\s++que\b)|"
    r"\b(?:y|e)\s++" + _HIGH_SHARE + r"\s++(?:(?:la|lo|las|los)\s++)?(?:tienen?|son|es|hay)\b|"
    r"\b(?:y|e)\s++(?:la|lo|las|los)\s++(?:tienen?|son|es|hay)\s++(?:en\s++)?" + _HIGH_SHARE + r"\b|"
    r"\b(?:y|e)\s++(?:la|lo|las|los)\s++(?:tienen?|son|es|hay)\s*+(?=[.;,!?)]|$)|"
    r"\b(?:que|lo que|cosa que)\s++(?:es|son|pasa|ocurre|sucede)\s++(?:en\s++)?" + _HIGH_SHARE + r"\b|"
    r"\b(?:siempre|tod[oa]s)\s++lo\s++(?:es|son|sera|seran|tienen)\b|"
    r"\bo\s++sea\s*+,?\s*+(?:(?:casi|practicamente)\s++)?(?:siempre|tod[oa]s)\b")
_SENTENCE_REST_RE = re.compile(r"[^.!?]*+")  # el resto de la oración
_TWO_SENTENCES_REST_RE = re.compile(r"[^.!?]*+(?:[.!?]++[^.!?]*+)?")  # y la siguiente (donde suele ir la respuesta)


def _hedged(t: str, start: int, end: int, ta: str | None = None) -> bool:
    """La afirmación de t[start:end] (texto normalizado) no promete: está negada en su cláusula ("no siempre vuelven a
    operar"), condicionada en su oración ("si la reparación es viable, vuelven a operar"; "vuelven a operar solo si la
    reparación es viable"), es una pregunta o una pregunta indirecta ("te decimos cuáles vuelven a operar"). `ta` es el
    mismo texto con acentos (misma longitud que `t`), para reconocer "qué" y "si"."""
    head_start = max(t.rfind(c, 0, start) for c in ".;:!?¡") + 1
    head = t[head_start:start]
    clause = re.split(r"[,¿]", head)[-1]
    rhetorical = _RHETORICAL_NEG_RE.search(clause) is not None
    if re.search(r"\b(?:no|nunca|jamas|ni)\b", _RHETORICAL_NEG_RE.sub(" ", clause)):
        return True
    if _CONDITION_RE.search(head) or _TAIL_HEDGE_RE.match(_CLAUSE_END_RE.split(t[end:], maxsplit=1)[0]):
        return not _HEDGE_ANSWERED_RE.search(_SENTENCE_REST_RE.match(t, end).group(0))
    if (ta is not None and t[head_start - 1:head_start] != "¡" and not rhetorical
            and not _EMOTIVE_HEAD_RE.search(clause)
            and _INDIRECT_QUESTION_RE.search(re.split(r"[,¿]", ta[head_start:start])[-1])):
        return not _HEDGE_ANSWERED_RE.search(_TWO_SENTENCES_REST_RE.match(t, end).group(0))
    return "¿" in head or re.match(r"[^.;:!?]*\?", t[end:]) is not None


# Ronda 6 (reverif-D-02): "primera opción" como recomendación y no como primacía de la empresa: con un modal ("reparar
# puede ser la primera opción"), con una acción de sujeto ("la reparación es la primera opción") o seguida de "no" ("la
# primera opción no tiene que ser comprar").
# Ronda 7 (r6v-GV-01): sin "suele ser la" (lo habitual afirma la primacía: "nuestro laboratorio suele ser la primera
# opción"); la recomendación no puede tener a la empresa por sujeto (_COMPANY_SUBJECT_RE) ni un complemento de terceros
# (_THIRD_PARTY_AFTER_RE: "de los ISPs", "de muchos operadores"), y el "no" que sigue debe ir con verbo ("no tiene que
# ser comprar"; no "no por casualidad").
_ADVICE_HEAD_RE = re.compile(
    r"\b(?:puede|pueden|podria|podrian|debe|deben|deberia|deberian|tiene que|tienen que) ser "
    r"(?:la |tu |su )?$|"
    r"\b(?:reparar\w*+|reparacion|reacondicionar\w*+|reacondicionamiento|diagnosticar\w*+|diagnostico|recuperar\w*+|"
    r"revisar\w*+)(?: \w++){0,4}? (?:es|sea|seria|son) (?:la |tu |su )?$")
# Ronda 8 (r7v-guion-11): "aquí" y el nombre corto de la empresa ("Reparar aquí / en RAM es la primera opción", ver
# _excused) también señalan a la empresa, y "de cada ISP" o "de cualquier operador" es un complemento de terceros.
_COMPANY_SUBJECT_RE = re.compile(r"\b(?:somos|fuimos|seremos|nosotros|nos|nuestr[oa]s?|laboratorios?|talleres?|"
                                 r"empresas?|proveedor(?:es)?|aqui|aca)\b")
_THIRD_PARTIES = (r"(?:isps?|wisps?|operador\w*|cableras?|carriers?|integrador\w*|telefonicas?|empresas|clientes|"
                  r"proveedores|la industria|el sector|el mercado)")
_THIRD_PARTY_AFTER_RE = re.compile(
    r" (?:(?:de|del|entre) (?:(?:l[oa]s|much[oa]s|vari[oa]s|tod[oa]s l[oa]s|la mayoria de(?: l[oa]s)?|cada|"
    r"cualquier|cualquiera de l[oa]s) )?"
    + _THIRD_PARTIES + r"\b|(?:de|del|entre|para) (?:much[oa]s|vari[oa]s|la mayoria|cientos|miles|decenas|tod[oa]s)\b)")
_PRIMERA_NO_RE = re.compile(r" no (?:tiene|tienen|tendria|tendrian|debe|deben|deberia|deberian|es|son|siempre|"
                            r"necesariamente|sera|seria|puede|pueden)\b")
# Ronda 7 (r6v-GV-10, r6v-GV-13): "elegido/escogido por" es superlativo si lo elegido es la empresa ("Somos el
# laboratorio elegido por tus colegas", "Elegidos por la industria del cable") y no lo es si es el equipo del
# prospecto ("Diagnosticamos los equipos elegidos por el operador", "las tarjetas escogidas entre las que tengas"):
# decide la palabra más cercana antes del participio.
_CHOSEN_COMPANY_RE = re.compile(r"\b(?:somos|fuimos|seremos|nosotros|nos|nuestr[oa]s?|laboratorios?|talleres?|"
                                r"empresas?|proveedor(?:es)?|centros?|opcion(?:es)?|nombres?|socios?|aliad[oa]s?)\b")
_CHOSEN_EQUIPMENT_RE = re.compile(r"\b(?:equipos?|tarjetas?|modelos?|piezas?|refacciones|componentes?|olt|ont|onu|stb|"
                                  r"decos?|decodificador|modem|fuentes?|chasis|unidades|lotes?)\w*")
_COMPLEMENT_BEFORE_RE = re.compile(r"\b(?:de|del|para|en|con)\s+(?:(?:la|las|los|el|tus?|sus?|nuestr[oa]s?)\s+)?$")
_PROSPECT_CHOOSER_RE = re.compile(r" (?:tu|tus|su|sus|ti|usted|ustedes)\b|"
                                  r" (?:el|la|nuestr[oa]) (?:tecnic|ingenier|especialista|encargad|responsable)[oa]?s?\b")
# Ronda 8 (r7v-guion-03): "equipo" es la empresa (el grupo de trabajo, no un aparato) tras "somos / nuestro (el|un)" o
# con un calificativo de personas ("Somos el equipo elegido por muchos ISPs", "nuestro equipo de ingenieros, elegido
# por…"), y al abrir la oración si lo eligen terceros ("Un equipo elegido por muchos ISPs revisa tus tarjetas").
_TEAM_RE = re.compile(r"\b(?:(?:somos|fuimos|seremos|nosotros|nuestro)(?: (?:el|un|todo el|todo un))? equipo|"
                      r"equipo (?:tecnico|humano|de (?:ingenieros|tecnicos|especialistas|expertos|trabajo|soporte|"
                      r"profesionales|reparacion)))\b")
_TEAM_OPENING_RE = re.compile(r"\s*+(?:un|el|este|ese) equipo(?: \w++){0,2},?\s*+")
_THIRD_CHOOSER_RE = re.compile(r" (?:(?:l[oa]s|much[oa]s|vari[oa]s|tod[oa]s l[oa]s|cientos de|miles de|decenas de|"
                               r"cada vez mas|la mayoria de(?: l[oa]s)?) )?" + _THIRD_PARTIES + r"\b")
# Ronda 7 (r6v-README-04): "autorizado" es la autorización del prospecto, no una acreditación, tras "lo", "una vez",
# "ya" o "la cotización (está)" ("Reparamos solo lo autorizado", "cuando la cotización está autorizada") o seguido de
# quién autoriza o qué ("autorizada por ti", "autorizada la cotización"). "Autorizados por Huawei" sí es acreditación.
# Ronda 8 (r7v-guion-14): también con un auxiliar de segunda persona ("lo que nos hayas autorizado", "una vez que la
# tengas autorizada"), con la orden o la solicitud del prospecto ("tu orden de trabajo autorizada") o con "sin estar".
_PROSPECT_AUTH_BEFORE_RE = re.compile(r"(?:\b(?:lo|vez|ya|sin (?:estar|ser|haber sido|quedar))|"
                                      r"\b(?:hayas|hayan|haya|hubieras|hubieran|tengas|tengan|tenga)"
                                      r"(?: (?:ya|tu|usted))?|"
                                      r"\b(?:cotizacion|presupuesto|orden(?: de (?:trabajo|servicio|reparacion))?|"
                                      r"solicitud)(?: (?:esta|este|queda|quede|sea|es|fue))?(?: ya)?) $")
_PROSPECT_AUTH_AFTER_RE = re.compile(r"\s++(?:(?:por )?(?:ti|usted(?:es)?|el cliente|tu (?:parte|empresa|area|equipo|"
                                     r"encargad\w*|responsable))|la (?:cotizacion|reparacion)|el presupuesto)\b")
# Ronda 7 (r6v-GV-12): el regreso desde campo describe el inventario del prospecto ("Muchas ONTs regresan de campo en
# buen estado"), no el resultado del servicio ("Tus ONTs regresan del laboratorio en buen estado").
_FROM_FIELD_RE = re.compile(r"\S++ (?:de|del|desde) (?:(?:tus?|sus?|l[oa]s|la|el) )?(?:campo|suscriptor\w*|clientes?|"
                            r"usuarios?|calle|instalacion\w*|retiros?|bajas?|domicilios?)\b")


def _chosen_is_company(t: str, m: re.Match[str], company: str) -> bool:
    """`m` ("elegido por…") califica a la empresa: la palabra más cercana antes del participio es de la empresa, o la
    oración abre con el participio, o no se sabe qué se eligió y lo eligen terceros (no el prospecto)."""
    head = t[max(t.rfind(c, 0, m.start()) for c in ".;:!?¡¿") + 1:m.start()]
    teams = [x.span() for x in _TEAM_RE.finditer(head)]
    marks = [x.end() for x in _CHOSEN_COMPANY_RE.finditer(head)] + [end for _, end in teams]
    if company:
        marks += [x.end() for x in re.finditer(re.escape(company), head)]
    last_company = max(marks, default=-1)
    # El equipo como complemento ("el laboratorio de reparación de OLT elegido por…") no es lo elegido.
    # Ronda 8 (r7v-guion-15): el complemento se busca solo justo antes del equipo (el patrón mide a lo más 15
    # caracteres): buscarlo desde el inicio de la oración, por cada equipo, costaba O(n³) en una oración larga.
    last_thing = max((x.end() for x in _CHOSEN_EQUIPMENT_RE.finditer(head)
                      if not any(s <= x.start() < e for s, e in teams)
                      and not _COMPLEMENT_BEFORE_RE.search(head, max(0, x.start() - 40), x.start())), default=-1)
    if last_company > last_thing:
        return True
    if last_thing >= 0:
        return _TEAM_OPENING_RE.fullmatch(head) is not None and _THIRD_CHOOSER_RE.match(t, m.end()) is not None
    return not head.strip() or _PROSPECT_CHOOSER_RE.match(t, m.end()) is None


def _excused(label: str, t: str, m: re.Match[str], ta: str | None, company: str = "") -> bool:
    """La coincidencia de `label` no cuenta: promesa negada, condicionada o en pregunta (_hedged), el regreso desde
    campo, "primera opción" como recomendación, lo "elegido por" que no es la empresa o la autorización del prospecto.
    `company` es el nombre normalizado de la empresa."""
    if label in _HEDGED_TERMS:
        if _FROM_FIELD_RE.match(m.group(0)) and not re.search(r"\b(?:y|e|pero)\b", m.group(0)):
            return True
        return _hedged(t, m.start(), m.end(), ta)
    if label == "superlativo" and m.group(0).startswith("primera "):
        head = t[max(t.rfind(c, 0, m.start()) for c in ".;:!?¡¿,") + 1:m.start()]
        short = company.split()[0] if company else ""  # Ronda 8 (r7v-guion-11): "en RAM" por "RAM Electronics"
        if (_COMPANY_SUBJECT_RE.search(head) or (company and company in head)
                or (len(short) >= 3 and re.search(r"\b" + re.escape(short) + r"\b", head))
                or _THIRD_PARTY_AFTER_RE.match(t, m.end())):
            return False
        return _ADVICE_HEAD_RE.search(head) is not None or _PRIMERA_NO_RE.match(t, m.end()) is not None
    if label == "superlativo" and m.group(0).startswith(("elegid", "escogid")):
        return not _chosen_is_company(t, m, company)
    if label == "acreditación" and m.group(0).startswith("autorizad"):
        return (_PROSPECT_AUTH_AFTER_RE.match(t, m.end()) is not None
                or (not m.group(0).endswith(" por")
                    and _PROSPECT_AUTH_BEFORE_RE.search(t, max(0, m.start() - 40), m.start()) is not None))
    return False


def _prospect_question(t: str, m: re.Match[str]) -> bool:
    """La primera persona de `m` es la voz del prospecto en una pregunta que abre con el interrogativo (ver
    _PROSPECT_QUESTION_RE)."""
    return (m.group(0) in _PROSPECT_VERBS and _PROSPECT_QUESTION_RE.search(t[max(0, m.start() - 40):m.start()])
            is not None and re.match(r"[^.;:!¡¿]*\?", t[m.end():]) is not None)


# Ronda 7 (r6v-GV-06): una pregunta con la forma de la voz del prospecto es del avatar si se dirige al prospecto
# ("¿Cómo puedo ayudarte?", "¿Qué puedo hacer por tu red?", "¿Qué tengo para ti?", "¿Por qué quiero que nos
# escribas?") o termina en un verbo de servicio sin objeto ("¿Cómo puedo ayudar?"). "¿Cómo puedo atender a tantos
# suscriptores?" sigue siendo del prospecto.
# Ronda 8 (r7v-guion-05): también de usted ("¿Cómo puedo ayudarle con sus tarjetas?", "¿Qué puedo hacer por su red?",
# "¿Cómo puedo servirle?", "¿Cómo puedo ayudarlos?") y "echarte la mano".
_ADDRESSES_PROSPECT_RE = re.compile(
    r"\b(?:te|ti|tu|tus|contigo|usted|ustedes)\b|\bnos \w+(?:as|es)\b|"
    r"\b(?:ayudar|atender|apoyar|asesorar|servir|ofrecer|dar|decir|mostrar|explicar|recibir|cotizar|orientar|"
    r"contactar|llamar|escribir|responder|enviar|mandar|ensenar|recomendar)(?:te|le|les)(?:l[oa]s?)?\b|"
    r"\b(?:ayudar|asesorar|orientar|servir|apoyar)(?:l[oa]s?)\b|\bechar(?:te|le|les) (?:la|una) mano\b|"
    r"\b(?:su|sus) (?:red|redes|operacion|empresa|negocio|caso|inventario|bodega|equipos?|tarjetas?|olts?|onts?|"
    r"stbs?|decodificadores|lotes?|proyecto)\b|"
    r"\b(?:ayudar|atender|apoyar|asesorar|servir)\s*+$")


def _avatar_question(t: str, m: re.Match[str]) -> bool:
    """`m` tiene la forma de la voz del prospecto (_prospect_question), pero la pregunta se dirige al prospecto."""
    q = re.match(r"[^?]*", t[m.end():]).group(0)  # type: ignore[union-attr]
    return _prospect_question(t, m) and _ADDRESSES_PROSPECT_RE.search(q) is not None


def ad_content_errors(text: str, company: str = "", brands: Iterable[str] = ()) -> list[str]:
    """Cifras, números escritos (salvo un/una/uno), símbolos de dinero o porcentaje, términos prohibidos en un
    anuncio, autopresentación del avatar como persona y negación de la divulgación de IA. El código de campaña
    (OLT-01…) es la única cifra permitida. Cada error cita la frase que lo causó y su motivo, para que la petición de
    corrección le diga al modelo exactamente qué cambiar. `company` (el nombre de la empresa) sirve para reconocer
    "como ingeniera de <empresa>"; `brands` (las marcas de la KB), para reconocer "centro de servicio de <marca>"."""
    errors: list[str] = []
    stripped = _AD_CODE_RE.sub(" ", text)
    digits = re.findall(r"\d+", stripped)
    if digits:
        errors.append(f"cifras no permitidas en un anuncio: {_cite(sorted(set(digits)))}")
    if symbols := re.findall(r"[$%€¢]", stripped):
        errors.append(f"símbolos de dinero o porcentaje no permitidos: {_cite(sorted(set(symbols)))}")
    t = norm(stripped)
    # El mismo texto con acentos, posición por posición (si algún carácter cambia de longitud, no se usa).
    ta: str | None = re.sub(r"\s+", " ", unicodedata.normalize("NFC", stripped).lower()).strip()
    if len(ta) != len(t):
        ta = None
    words = {m.group(1) for m in _NUMBER_WORDS_RE.finditer(t)} | {m.group(1) for m in _FRACTION_RE.finditer(t)}
    if words:
        errors.append(f"números escritos no permitidos: {_cite(sorted(words))}")
    # Ronda 6 (reverif-D-04): las marcas de la KB que no estén en _MAKERS también hacen de "centro de servicio de…"
    # una acreditación.
    kb_makers = sorted({b for b in (norm(x) for x in brands) if b}, key=len, reverse=True)
    extra = {"acreditación": re.compile(r"(?:" + _SERVICE_CENTER_OF + r"|" + _ACCREDITATION_OF + r")(?:"
                                        + "|".join(map(re.escape, kb_makers)) + r")\b")
             } if kb_makers else {}
    company_n = norm(company)
    terms = []
    for label, rx in FORBIDDEN_AD_TERMS:
        m = next((m for m in rx.finditer(t) if not _excused(label, t, m, ta, company_n)), None)
        if m is None and label in extra:
            m = extra[label].search(t)
        if m:
            terms.append(f"{label} {_quote(m)}")
    if terms:
        errors.append(f"términos no permitidos en un anuncio: {', '.join(terms)}")
    role_rx = _ROLE_RE.format(company=re.escape(company_n) if company_n else r"(?!x)x")
    # "Te saluda <empresa>" es un saludo de la empresa, como "te saluda el equipo de…".
    persona_ms = [m for m in _PERSONA_RE.finditer(t) if not (company_n and m.group(0).endswith("saluda")
                                                            and t[m.end():].lstrip().startswith(company_n))]
    # Ronda 7 (r6v-GV-06): la pregunta del avatar con forma de voz del prospecto se cita al final, para que la cita
    # siga siendo la primera persona explícita cuando la hay ("¿Qué hago yo con tus ONTs?" cita «yo»).
    persona = (next((m for m in persona_ms if not _prospect_question(t, m)), None)
               or re.search(role_rx, t) or _FIRST_PERSON_RE.search(re.sub(r"\s+", " ", stripped.lower()))
               or next((m for m in persona_ms if _avatar_question(t, m)), None))
    if persona:
        errors.append(f"el avatar no se presenta como una persona real ni como empleado y habla en primera persona "
                      f"del plural, en nombre de la empresa (publicidad veraz): {_quote(persona)}")
    if m := _AI_DENIAL_RE.search(t):
        errors.append(f"no se permite negar ni matizar la divulgación de IA: {_quote(m)}")
    if "\n" in text or "|" in text:
        errors.append("sin saltos de línea ni '|' dentro de un bloque")
    return errors


def _kb_strings(kb: KnowledgeBase) -> list[str]:
    """Todos los textos de la KB saneada (sin marcadores): lo que la KB dice."""
    out: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif isinstance(node, str):
            out.append(node)

    walk(kb.sanitized())
    return out


def unsupported_names(text: str, kb: KnowledgeBase) -> list[str]:
    """Nombres propios (palabras con mayúscula inicial fuera del inicio de una oración) que no aparecen en la KB:
    clientes, países, ciudades o personas inventados. Las siglas técnicas, la empresa, sus marcas, su ciudad y su zona
    están en la KB; los modelos con cifras los revisa analyze_models."""
    vocab = {norm(w) for s in _kb_strings(kb) for w in _WORD_RE.findall(s)} | _ALWAYS_OK_NAMES
    found: list[str] = []
    for m in _WORD_RE.finditer(text):
        word = m.group(0)
        if not word[0].isupper() or any(ch.isdigit() for ch in word):
            continue
        before = text[:m.start()].rstrip(" \t¿¡«\"'“(")
        if not before or before[-1] in ".?!:;…\n":
            continue  # inicio de oración o de bloque
        if norm(word) in vocab or word.upper() in NON_MODEL_TOKENS:
            continue
        if all(norm(p) in vocab for p in re.split(r"[-']", word)):
            continue
        if word not in found:
            found.append(word)
    return found


def _kb_brand_names(kb: KnowledgeBase) -> list[str]:
    """Nombres y alias de las marcas de la KB (sin marcadores [COMPLETAR_…])."""
    brands = kb.data.get("brands")
    out: list[str] = []
    for b in brands if isinstance(brands, list) else []:
        if isinstance(b, dict):
            aliases = b.get("aliases")
            out += [str(x) for x in [b.get("name"), *(aliases if isinstance(aliases, list) else [])]
                    if isinstance(x, str) and is_known(x)]
    return out


def _kb_service_ids(kb: KnowledgeBase) -> dict[str, set[str]]:
    """Ids de servicio por tipo de equipo, tal como están en la KB."""
    out: dict[str, set[str]] = {}
    types = kb.data.get("equipment_types")
    for et, info in (types.items() if isinstance(types, dict) else []):
        services = info.get("services") if isinstance(info, dict) else None
        out[et] = {sv.get("id") for sv in services or [] if isinstance(sv, dict) and sv.get("id")}
    return out


def _kb_service_kinds(kb: KnowledgeBase) -> tuple[set[str], set[str]]:
    """(tipos con reparación, tipos con "tarjetas") según el texto de sus servicios en la KB: un servicio repara si su
    id termina en _repair o su nombre o descripción dice "reparación" (los de OLT); las tarjetas de OLT las respaldan
    los servicios que las nombran (PON, control y "tarjetas de alimentación"), no el chasis."""
    repair: set[str] = set()
    cards: set[str] = set()
    types = kb.data.get("equipment_types")
    for et, info in (types.items() if isinstance(types, dict) else []):
        for sv in (info.get("services") or []) if isinstance(info, dict) else []:
            if not isinstance(sv, dict):
                continue
            text = norm(f"{sv.get('name') or ''} {sv.get('description') or ''}")
            if str(sv.get("id") or "").endswith("_repair") or "reparacion" in text:
                repair.add(et)
            if "tarjeta" in text:
                cards.add(et)
    return repair, cards


# Verbos de servicio que cierran el alcance de una afirmación ("reacondicionamos ONT y STB y reparamos OLT").
_SERVICE_VERB_RE = re.compile(r"\b(?:repar|reacondicion|diagnostic|arregl|recuper|reemplaz)\w*")
# Un equipo excluido ("es para ONT y STB, no para OLT", "salvo OLT") no está en el alcance de la afirmación.
_NEGATED_MENTION_RE = re.compile(r"\b(?:no|ni|salvo|excepto|menos)\s+(?:(?:para|de|en|a|con)\s+)?"
                                 r"(?:(?:la|las|los|el|tus?|sus?)\s+)?(?:olt|ont|onu|modem|stb|decodificador|deco)\w*")


# Ronda 6 (reverif-new-D#25): el servicio negado antes del sustantivo o del verbo ("no ofrecemos reacondicionamiento de
# OLT", "en OLT no hacemos reacondicionamiento", "no contamos con reacondicionamiento", "no las reacondicionamos") o
# después del sustantivo ("el reacondicionamiento no aplica a OLT", "reacondicionar una OLT no es un servicio que
# ofrezcamos", "el reacondicionamiento de OLT no lo ofrecemos"). Solo con verbos de oferta, pegados: "no solo las
# reparamos, también reacondicionamos tus OLT", "no te preocupes, reacondicionamos tu OLT" y "reacondicionar tu OLT no
# tiene costo" siguen siendo afirmaciones.
_OFFER_VERBS = (r"(?:ofrecemos|ofrece|ofrecen|hacemos|hace|hacen|realizamos|realiza|realizan|brindamos|brinda|"
                r"brindan|damos|manejamos|maneja|manejan|tenemos|contamos con|cuenta con|incluimos|incluye|aplicamos|"
                r"prestamos)")
_NEGATED_BEFORE_RE = re.compile(
    r"\b(?:no|ni|sin|nunca|jamas|tampoco)\s+(?:(?:se|lo|la|los|las|les|le)\s+)?"
    r"(?:" + _OFFER_VERBS + r"\s+(?:(?:el|la|los|las|un|una|servicio|servicios|de|del|con)\s+){0,3})?$")
_NEGATED_AFTER_RE = re.compile(
    r"(?:\s+(?:(?:de|del|para|a|en)\s+)?(?:(?:la|las|los|el|una|un|tus?|sus?)\s+)?\w++(?:\s+\w++)?)?(?:\s*+,)?\s++"
    r"(?:no|nunca|jamas|tampoco)\s+(?:(?:(?:lo|la|los|las)\s+)?(?:ofrecemos|hacemos|realizamos|brindamos|manejamos|"
    r"incluimos|tenemos)|se\s+(?:ofrece|hace|realiza|maneja|aplica)|aplican?\b(?!\s+(?:cargos?|costos?|cobros?|"
    r"recargos?)\b)|esta disponible|forma parte|es parte|(?:es|son) (?:un |una )?(?:servicio|opcion)\b)")
# Formas que pueden ser sujeto u objeto de la negación de después: el sustantivo y el infinitivo.
_CLAIM_NOUN_RE = re.compile(r"(?:reacondicionamientos?|reacondicionar\w*|reparacion(?:es)?|reparar\w*)$")
# Ronda 6 (reverif-new-D#25): el equipo topicalizado ("las ONT las reacondicionamos y las OLT las reparamos", "tus ONT,
# las reacondicionamos", "las ONT y STB además las reacondicionamos"): el que va justo antes del clítico es el del
# verbo, y el que abre la cláusula siguiente ("… y las OLT las reparamos") es del verbo de esa cláusula.
_EQ_TOKEN = r"(?:(?:a\s+)?(?:la|las|los|el|tus?|sus?)\s+)?(?:olt|ont|onu|modem|stb|decodificador|deco)\w*+"
_TOPIC = _EQ_TOKEN + r"(?:\s*+(?:,|\by\b|\be\b)\s*+" + _EQ_TOKEN + r"){0,3}"
_CLITIC_TAIL = r"\s*+,?\s*+(?:(?:ademas|tambien|solo|si|ya|nosotros)\s+){0,2}(?:la|las|lo|los)\s+"
_TOPIC_BEFORE_RE = re.compile(r"(" + _TOPIC + r")" + _CLITIC_TAIL + r"$")
_NEXT_TOPIC_RE = re.compile(r"(?:,|\by\b|\be\b|\bpero\b|\bmientras que\b)\s*+(" + _TOPIC + r")" + _CLITIC_TAIL
                            + r"(?=(?:repar|reacondicion|diagnostic|arregl|recuper|reemplaz)\w*)")
# Ronda 7 (r6v-GV-07): la lista de equipos que sigue al verbo ("reacondicionamos la ONT y la OLT") y el clítico que la
# retoma tras ", también / además" ("…, también la reparamos"): no abren un tema nuevo.
_OBJECT_LIST_RE = re.compile(r"\s*+" + _TOPIC)
_ADDITIVE_TAIL_RE = re.compile(r"\s*+,\s*+(?:ademas|tambien)\b")
# Ronda 7 (r6v-GV-04, r6v-GV-05): la negación cae sobre el modo y no sobre el servicio si su cláusula lleva un
# modificador ("no hacemos un reacondicionamiento cualquiera", "nunca hacemos el reacondicionamiento sin tu
# autorización", "no lo hacemos a medias", "no está disponible en cualquier laboratorio", "no es parte del catálogo de
# otros laboratorios"), o si va seguida de "solo" ("no aplica solo a ONT, también a OLT" = "no solo aplica"): ahí se
# afirma el reacondicionamiento.
_MANNER_RE = re.compile(
    r"\bsin\b(?! (?:excepcion\w*|embargo)\b)|"
    r"\b(?:a medias|cualquier\w*|generic\w*|comun(?:es)?|corriente|superficial\w*|con prisas?|a la ligera|"
    r"al aire|improvisad\w*|a la carrera|al vapor)\b|"
    r"\b(?:de|en|que|como|igual que) (?:(?:l[oa]s )?otr[oa]s|l[oa]s demas) (?:laboratorios?|talleres?|empresas?|"
    r"proveedor(?:es)?|centros?|lugares?)\b")
_ONLY_AFTER_RE = re.compile(r"\s++(?:solo|solamente|unicamente|nada mas|exclusivamente)\b")


def _negated_claim(sentence: str, m: re.Match[str]) -> bool:
    """La afirmación `m` de la oración está negada (ver _NEGATED_BEFORE_RE y _NEGATED_AFTER_RE) y la negación es del
    servicio, no de su modo (_MANNER_RE)."""
    if before := _NEGATED_BEFORE_RE.search(sentence[:m.start()]):
        clause_after = re.match(r"[^,.;:!?]*", sentence[m.end():]).group(0)  # type: ignore[union-attr]
        clause_before = re.split(r"[,.;:!?]", sentence[:before.start()])[-1]
        return not (_MANNER_RE.search(clause_after) or _MANNER_RE.search(clause_before))
    if not _CLAIM_NOUN_RE.match(m.group(0)) or (after := _NEGATED_AFTER_RE.match(sentence[m.end():])) is None:
        return False
    rest = sentence[m.end() + after.end():]
    clause = after.group(0) + re.match(r"[^,.;:!?]*", rest).group(0)  # type: ignore[union-attr]
    return _ONLY_AFTER_RE.match(rest) is None and _MANNER_RE.search(clause) is None


def _claim_scope(sentence: str, m: re.Match[str], last: set[str], whole: set[str]) -> set[str]:
    """Equipos de los que habla la afirmación `m` de la oración: el topicalizado justo antes ("las ONT las
    reacondicionamos") y los que nombra después, hasta el siguiente verbo de servicio o la siguiente cláusula con su
    propio equipo topicalizado ("reparamos y reacondicionamos OLT, ONT y STB"; "… y las OLT las reparamos"); si no
    nombra ninguno ahí, los del resto de la oración (hasta esa cláusula) y luego los de antes ("tus ONTs, además, las
    reacondicionamos"); si la oración no nombra ninguno, los de la última oración que sí lo hizo ("¿Tu OLT falló? La
    reparamos."), y si tampoco, los de todo el texto."""
    rest = sentence[m.end():]
    obj = _OBJECT_LIST_RE.match(rest)
    for nxt in _NEXT_TOPIC_RE.finditer(rest):
        if obj and nxt.start() < obj.end() and _ADDITIVE_TAIL_RE.match(rest, nxt.end(1)):
            continue  # Ronda 7 (r6v-GV-07): retoma la lista del verbo, no abre una cláusula
        rest = rest[:nxt.start()]
        break
    cut = _SERVICE_VERB_RE.search(rest)
    topic = _TOPIC_BEFORE_RE.search(sentence[:m.start()])
    named = {et for et, rx in _EQUIPMENT_MENTIONS.items()
             if rx.search(rest[:cut.start()] if cut else rest) or (topic and rx.search(topic.group(1)))}
    # Ronda 7 (r6v-GV-08): el tema antepuesto suma y no reemplaza: "Tu OLT, igual que tus ONT, la reacondicionamos"
    # habla también de la OLT, salvo que antes haya otro verbo de servicio ("Las OLT las reparamos y las ONT las…").
    if topic and not _SERVICE_VERB_RE.search(sentence[:topic.start()]):
        named |= {et for et, rx in _EQUIPMENT_MENTIONS.items() if rx.search(sentence[:topic.start()])}
    if named:
        return named
    for part in (rest, sentence[:m.start()]):
        if found := {et for et, rx in _EQUIPMENT_MENTIONS.items() if rx.search(part)}:
            return found
    return last or whole


def kb_claim_errors(text: str, kb: KnowledgeBase) -> list[str]:
    """Afirmaciones de servicio, ubicación, logística, cobertura y nombres propios que deben estar en la KB (las
    plantillas tienen frases fijas y el modelo puede inventarlas). El nombre de la empresa no es una afirmación
    ("… Reparación y Reacondicionamiento S.A." no afirma reacondicionar el equipo del guion)."""
    t = norm(text)
    if company := norm(kb.company_name or ""):
        t = t.replace(company, "la empresa")
    errors: list[str] = []
    by_type = _kb_service_ids(kb)
    services = set().union(*by_type.values()) if by_type else set()
    for rx, ids, label in _SERVICE_CLAIMS:
        if (m := rx.search(t)) and not ids & services:
            errors.append(f"menciona {label} {_quote(m)} y la KB no tiene ese servicio ({', '.join(sorted(ids))})")
    # Reacondicionamiento, reparación y tarjetas de OLT, por equipo: cada afirmación vale para los equipos de los que
    # habla (_claim_scope), no para cualquiera del guion ("reacondicionamos OLT, ONT y STB" afirma el de OLT aunque ONT
    # y STB lo tengan). Lo negado ("no reacondicionamos OLT", "sin reparación") no afirma nada.
    repair, cards = _kb_service_kinds(kb)
    refurbish = {et for et, ids in by_type.items() if any(sid.endswith("_refurbish") for sid in ids)}
    # Un equipo sin ningún servicio ya lo reporta la revisión de abajo ("afirma un servicio para…"): aquí no se repite.
    no_services = {et for et in _EQUIPMENT_MENTIONS if not by_type.get(et)}
    unmasked = t
    t = _NEGATED_MENTION_RE.sub(lambda m: " " * len(m.group(0)), t)  # misma longitud: las citas no cambian
    whole = {et for et, rx in _EQUIPMENT_MENTIONS.items() if rx.search(t)}
    last: set[str] = set()
    found: dict[str, tuple[re.Match[str], list[str]]] = {}
    # Ronda 6 (reverif-new-D#25): los dos puntos no cortan "no solo aplica a ONT: también a OLT" (la lista sigue).
    for sentence in re.split(r"[.!?;\n]+|:(?!\s*+(?:tambien|sino|ademas)\b)", t):
        mentions = {et for et, rx in _EQUIPMENT_MENTIONS.items() if rx.search(sentence)}
        for kind, rx, allowed in (("reacondicionamiento", r"\breacondicion\w*", refurbish),
                                  ("reparación", r"\brepar\w*", repair | no_services),
                                  ("tarjetas", r"\btarjetas?\b", cards | no_services | {"ONT", "STB"})):
            for m in re.finditer(rx, sentence):
                if kind in found or _negated_claim(sentence, m):
                    continue
                scope = _claim_scope(sentence, m, last, whole) if kind != "tarjetas" else (mentions or last)
                if not scope and kind == "reacondicionamiento" and not refurbish:
                    found[kind] = (m, sorted(by_type) or ["ningún equipo"])  # sin equipo: basta con que alguno lo tenga
                elif bad := sorted(scope - allowed):
                    found[kind] = (m, bad)
        if mentions:
            last = mentions
    t = unmasked
    if "reacondicionamiento" in found:
        m, bad = found["reacondicionamiento"]
        errors.append(f"menciona reacondicionamiento {_quote(m)} y la KB no tiene ese servicio para {', '.join(bad)}: "
                      "en ese guion habla solo de reparación")
    if "reparación" in found:
        m, bad = found["reparación"]
        errors.append(f"afirma reparación {_quote(m)} para {', '.join(bad)} y la KB no tiene un servicio de reparación "
                      f"de {', '.join(bad)}: habla solo de los servicios que la KB le da a ese equipo")
    if "tarjetas" in found:
        m, _ = found["tarjetas"]
        errors.append(f"menciona {_quote(m)} de OLT y ningún servicio de OLT de la KB habla de tarjetas: nombra solo "
                      "los servicios de OLT que tiene la KB")
    # Un tipo de equipo sin ningún servicio en la KB no se puede anunciar como reparable. Se revisa por oración
    # ("reparamos tus ONTs" no se invalida porque otra oración nombre la OLT); si la oración de la afirmación no nombra
    # ningún equipo, se refiere al de la oración anterior ("¿Tu OLT falló? La reparamos.").
    without_services: dict[str, str] = {}
    previous: dict[str, re.Match[str]] = {}
    for sentence in re.split(r"[.!?;:\n]+", t):
        mentions = {et: m for et, rx in _EQUIPMENT_MENTIONS.items() if (m := rx.search(sentence))}
        claim = re.search(r"\b(?:repar|reacondicion|diagnostic|arregl|recuper)\w*", sentence)
        for et, m in (mentions or previous).items():
            if claim and not by_type.get(et) and et not in without_services:
                without_services[et] = (f"afirma un servicio para {et} ({_quote(claim)} … {_quote(m)}) y la KB no "
                                        f"tiene servicios de {et}")
        if sentence.strip():
            previous = mentions
    errors += without_services.values()
    shipping = kb.get("logistics.foreign_shipping.available") is True
    if ((m := re.search(r"\botros estados\b|\bpaqueteria\b|\benvios?\b|\btodo el pais\b|\btoda la republica\b|"
                        r"\btodo mexico\b|\bcualquier (?:estado|ciudad|parte)\b|\bnacional\w*", t)) and not shipping):
        errors.append(f"menciona envíos o cobertura fuera de la ciudad {_quote(m)} y la KB no los tiene disponibles")
    if ((m := re.search(r"\brecibimos equipos en\b|\brecepcion\b|\bnuestro laboratorio\b", t))
            and kb.get("logistics.local_reception.available") is not True):
        errors.append(f"menciona recepción en laboratorio {_quote(m)} y la KB no la tiene disponible")
    pickup = norm(str(kb.known("logistics.pickup_service") or ""))
    if ((m := re.search(r"\brecoleccion\b|\brecogemos\b|\bpasamos por\b|\ba domicilio\b|\ben sitio\b|"
                        r"\ben tus instalaciones\b", t)) and (not pickup or pickup.startswith("no"))):
        errors.append(f"menciona recolección o servicio en sitio {_quote(m)} y la KB no lo tiene")
    city = norm(kb.known("location.city") or "")
    if (m := re.search(r"\bciudad de mexico\b|\bcdmx\b", t)) and city not in ("ciudad de mexico", "cdmx"):
        errors.append(f"menciona la Ciudad de México {_quote(m)} y la KB tiene otra ciudad")
    area = norm(kb.known("location.area") or "")
    for place in ("metro la raza", "vallejo"):
        if place in t and place not in area:
            errors.append(f"menciona «{place}» y no está en location.area de la KB")
    kb_text = norm(" ".join(_kb_strings(kb)))
    abroad = sorted({m.group(0) for m in _ABROAD_RE.finditer(t) if m.group(0) not in kb_text})
    if abroad:
        errors.append(f"cobertura no permitida: la KB no dice {_cite(abroad)}")
    names = unsupported_names(text, kb)
    if names:
        errors.append(f"nombres propios no permitidos (no están en la KB: clientes, lugares o personas): "
                      f"{_cite(names)}")
    return errors


def _ends_with_disclosure(cta: str) -> bool:
    """El bloque 3 termina con una frase de AI_DISCLOSURES, como oración propia (el punto final es opcional)."""
    c = norm(cta)
    for d in AI_DISCLOSURES:
        phrase = re.escape(norm(d).rstrip("."))
        if re.search(r"(?:^|[.!?;:]\s*)" + phrase + r"[.!]?$", c):
            return True
    return False


def validate_script(s: dict[str, Any], kb: KnowledgeBase, guardrail: OutputGuardrail) -> list[str]:
    errors: list[str] = []
    code = s.get("campaign_code", "")
    if code not in kb.campaigns():
        errors.append(f"código de campaña desconocido: {code!r}")
    for block, (lo, hi) in WORDS_BLOCK.items():
        n = word_count(s.get(block, ""))
        if not lo <= n <= hi:
            errors.append(f"{block}: {n} palabras (debe tener {lo}-{hi})")
    total = sum(word_count(s.get(b, "")) for b in WORDS_BLOCK)
    if not WORDS_TOTAL[0] <= total <= WORDS_TOTAL[1]:
        errors.append(f"total: {total} palabras (debe tener {WORDS_TOTAL[0]}-{WORDS_TOTAL[1]})")
    if total / WORDS_PER_SECOND > MAX_SECONDS:
        errors.append(f"dura ≈{total / WORDS_PER_SECOND:.1f} s a {WORDS_PER_SECOND} palabras/s (máximo {MAX_SECONDS})")
    cta_raw = s.get("cta", "")
    cta = norm(cta_raw)
    if "whatsapp" not in cta:
        errors.append("el bloque 3 debe mencionar WhatsApp")
    if code and norm(code) not in cta:
        errors.append(f"el bloque 3 debe incluir el código {code}")
    codes = {re.sub(r"[-_ ]", "-", c.upper()) for c in _AD_CODE_RE.findall(" ".join(s.get(b, "") for b in WORDS_BLOCK))}
    if code and codes - {code}:
        errors.append(f"solo debe aparecer el código de su campaña ({code}); también trae "
                      f"{_cite(sorted(codes - {code}))}")
    if not _ends_with_disclosure(cta_raw):
        errors.append(f"el bloque 3 debe terminar con una divulgación exacta: {' | '.join(AI_DISCLOSURES)}")
    full = " ".join(s.get(b, "") for b in WORDS_BLOCK)
    errors += ad_content_errors(" ".join([full, s.get("angle", "")]), company=kb.company_name or "",
                                brands=_kb_brand_names(kb))
    errors += kb_claim_errors("\n".join(s.get(b, "") for b in WORDS_BLOCK), kb)  # \n: cada bloque abre oración
    check = guardrail.check(full)
    if not check.ok:
        errors.append("guardarraíl: " + "; ".join(f"{v.rule} {_cite([v.detail])}" for v in check.violations))
    models = kb.analyze_models(full)
    if models["confirmed"] + models["unconfirmed"] + models["unlisted"]:
        errors.append("no menciones modelos específicos en anuncios: "
                      + _cite(models["confirmed"] + models["unconfirmed"] + models["unlisted"]))
    return errors


# --------------------------------------------------------------------------------------------- prompt
# El prompt y el esquema se generan con las mismas constantes que usa el validador: piden exactamente lo que se acepta.
def _block_rule(block: str) -> str:
    (t0, t1), (lo, hi) = BLOCK_TIMES[block], WORDS_BLOCK[block]
    return f"({t0}-{t1} s) de {lo} a {hi} palabras"


_DISCLOSURES_TEXT = " | ".join(f"«{d}»" for d in AI_DISCLOSURES)
_SERVICES_TITLE = "SERVICIOS POR EQUIPO"


def services_for_prompt(kb: KnowledgeBase) -> str:
    """Servicios por tipo de equipo, de la misma fuente que usa el validador (_kb_service_ids): lo único que el bloque
    2 puede afirmar. Dice explícitamente qué equipos NO tienen reacondicionamiento, porque la descripción general de la
    empresa no basta para afirmar un servicio de cada equipo."""
    lines = [f"{_SERVICES_TITLE} (lo único que el bloque 2 puede afirmar de cada equipo):"]
    by_type = _kb_service_ids(kb)
    types = kb.data.get("equipment_types")
    for et in ("OLT", "ONT", "STB"):
        ids = by_type.get(et, set())
        if not ids:
            lines.append(f"- {et}: sin servicios; no escribas guiones que ofrezcan servicio de {et}.")
            continue
        info = types.get(et) if isinstance(types, dict) else None
        services = info.get("services") or [] if isinstance(info, dict) else []
        names = [str(sv["name"]) for sv in services if isinstance(sv, dict) and is_known(sv.get("name"))]
        refurbish = any(sid.endswith("_refurbish") for sid in ids)
        lines.append(f"- {et}: {'; '.join(names) or ', '.join(sorted(ids))}."
                     + ("" if refurbish else f" Sin reacondicionamiento: no lo menciones en guiones de {et}."))
    return "\n".join(lines)


_TOTAL_RULE = (f"Total de {WORDS_TOTAL[0]} a {WORDS_TOTAL[1]} palabras por guion (a {WORDS_PER_SECOND} palabras por "
               f"segundo dura {MAX_SECONDS} s como máximo)")


class ScriptDraft(BaseModel):
    campaign_code: str = Field(description="Código de campaña asignado, p. ej. OLT-01")
    angle: str = Field(description="Ángulo o dolor que ataca el guion, en pocas palabras")
    hook: str = Field(description=f"Bloque 1 {_block_rule('hook')}")
    solution: str = Field(description=f"Bloque 2 {_block_rule('solution')}")
    cta: str = Field(description=f"Bloque 3 {_block_rule('cta')}, con WhatsApp y solo el código de su campaña; "
                                 f"termina con una de estas frases, tal cual: {_DISCLOSURES_TEXT}")


class ScriptBatch(BaseModel):
    scripts: list[ScriptDraft]


# Solo {company} y {facts} quedan como campos de str.format(); lo demás se fija aquí con las constantes.
SYSTEM = (
    "Eres guionista de anuncios B2B en video para {company}. Escribes guiones para un avatar digital (HeyGen) que "
    f"habla a cámara durante {MAX_SECONDS} segundos como máximo, en español de México, con tono directo y profesional, "
    "dirigido a dueños y gerentes técnicos de ISPs, cableras e integradores.\n\n"
    "Reglas de contenido (obligatorias; un validador automático rechaza el guion que no las cumpla):\n"
    "- Usa solo datos de HECHOS: servicios, ciudad, zona, marcas y logística tal como aparecen ahí. No menciones "
    "precios, montos, descuentos, plazos, tiempos de entrega, garantías, horarios, teléfonos, direcciones exactas, "
    "modelos específicos de equipo, clientes, testimonios, certificaciones, países ni nombres propios que no estén en "
    "HECHOS. Nada de promesas de que todo se repara.\n"
    "- No escribas cifras ni números con letra (solo \"un\" o \"una\" como artículo; \"medio\", \"media\" y \"par\" "
    "antes de una unidad de tiempo o cantidad también cuentan como número); la única cifra permitida es el código de "
    "campaña.\n"
    "- No uses estas palabras ni sus variantes o sinónimos: "
    + "; ".join(f"{label} ({examples})" for label, examples, _ in _AD_TERMS) + ".\n"
    "- El avatar habla en nombre de {company}, siempre en primera persona del plural (\"reparamos\", \"escríbenos\", "
    "\"te respondemos\"); no se presenta como persona ni como empleado: nada de \"soy\", \"me llamo\", \"les habla\", "
    "\"como ingeniero de…\", \"te atiendo yo\", \"yo\", \"escríbeme\", \"te recomiendo\", \"estoy aquí\", "
    "\"trabajo en…\", \"mi equipo\", \"¿cómo puedo ayudarte?\", \"¿cómo puedo ayudarle?\" ni nombres de personas.\n"
    f"- Estructura y longitud: hook (bloque 1) {_block_rule('hook')} con un gancho directo al dolor del operador "
    f"(dinero detenido en bodega, equipo fuera de servicio, inventario perdido); solution (bloque 2) "
    f"{_block_rule('solution')} con la solución de {{company}} para el equipo de su campaña, solo con los servicios "
    f"que {_SERVICES_TITLE} (al final de HECHOS) da para ESE equipo: reparación a nivel componente y, solo si ese "
    "equipo tiene un servicio de reacondicionamiento en esa lista, reacondicionamiento (la descripción general de la "
    "empresa no basta para afirmar un servicio); cta (bloque 3) "
    f"{_block_rule('cta')} que invite a escribir por WhatsApp mencionando solo el código de su campaña. Las palabras "
    "se cuentan una por una; el código de campaña cuenta como una.\n"
    f"- {_TOTAL_RULE}. Texto para ser dicho en voz alta: sin emojis, sin hashtags, sin acotaciones, sin saltos de "
    "línea ni el carácter \"|\".\n"
    f"- El cta termina, como última oración y tal cual, con una de estas frases de divulgación de IA: "
    f"{_DISCLOSURES_TEXT}. Nada después de ella y nada que la niegue o la matice.\n"
    "- Cada guion ataca un ángulo distinto, el de su campaña.\n\n"
    "HECHOS:\n{facts}\n"
)


# --------------------------------------------------------------------------------------------- generación
def finalize(s: dict[str, Any], source: str) -> dict[str, Any]:
    """Guion listo para guardar. Cada bloque lleva su ventana máxima del formato (start_s/end_s, BLOCK_TIMES) y su
    tiempo estimado de locución (est_start_s/est_end_s, acumulado a WORDS_PER_SECOND), que es cuando el avatar lo dice
    de verdad: el video dura lo que dura la locución, no los 40 s de la ventana."""
    blocks = []
    elapsed = 0.0
    for b, (t0, t1) in BLOCK_TIMES.items():
        text = " ".join(str(s[b]).split())  # sin saltos de línea: el texto va a una tabla Markdown y a HeyGen
        words = word_count(text)
        start, elapsed = elapsed, elapsed + words / WORDS_PER_SECOND
        blocks.append({"block": list(BLOCK_TIMES).index(b) + 1, "start_s": t0, "end_s": t1, "text": text,
                       "words": words, "est_start_s": round(start, 1), "est_end_s": round(elapsed, 1)})
    full = " ".join(x["text"] for x in blocks)
    words = word_count(full)
    return {
        "campaign_code": s["campaign_code"], "angle": s["angle"], "source": source, "blocks": blocks,
        "full_text": full, "word_count": words, "estimated_seconds": round(words / WORDS_PER_SECOND, 1),
        "on_screen": [f"Etiqueta fija «{AI_LABEL}» visible durante todo el video",
                      f"Bloque 3: «WhatsApp · código {s['campaign_code']}» y el número de WhatsApp"],
        "whatsapp_prefill": f"Hola, vengo del video {s['campaign_code']}. Quiero cotizar.",
    }


def _join_es(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " y " + items[-1]


def _template_variants(kb: KnowledgeBase) -> dict[str, list[str]]:
    """Piezas de las plantillas a partir de la KB. Cada pieza tiene variantes de la preferida a la más corta; las de
    OPTIONAL_PHRASES terminan en "" (se pueden omitir). Un dato o un servicio que no está en la KB no se menciona."""
    city = kb.known("location.city")
    area = kb.known("location.area")
    local = kb.get("logistics.local_reception.available") is True
    shipping = kb.get("logistics.foreign_shipping.available") is True
    by_type = _kb_service_ids(kb)
    olt, ont, stb = by_type.get("OLT", set()), by_type.get("ONT", set()), by_type.get("STB", set())
    olt_names = [name for sid, name in OLT_SERVICE_PHRASES if sid in olt]
    focus = [name for sid, name in (("olt_power", "fuentes de poder"), ("olt_control", "tarjetas de control"))
             if sid in olt]
    brands = [b["name"] for b in kb.data.get("brands", []) if isinstance(b, dict) and b.get("frequent")
              and is_known(b.get("name")) and "OLT" in (b.get("equipment_types") or [])]

    # Las tarjetas de OLT solo se nombran si algún servicio de OLT de la KB las respalda (con solo el chasis, no).
    olt_cards = "OLT" in _kb_service_kinds(kb)[1]
    if "olt_power" in olt and "olt_control" in olt:
        olt04_hook = "Una fuente o una tarjeta de control dañada puede dejar fuera tu OLT."
    elif "olt_power" in olt:
        olt04_hook = "Una fuente de poder dañada puede dejar fuera de servicio tu OLT."
    elif "olt_control" in olt:
        olt04_hook = "Una tarjeta de control dañada puede dejar fuera de servicio tu OLT."
    elif olt_cards:
        olt04_hook = "Una tarjeta dañada puede dejar fuera de servicio a tu OLT."
    else:
        olt04_hook = "Un chasis dañado puede dejar fuera de servicio a tu OLT."

    if "ont_repair" in ont and "ont_refurbish" in ont:
        ont_work = (", las reparamos a nivel componente y las reacondicionamos con limpieza, pruebas funcionales y "
                    "restablecimiento de fábrica, para que vuelvan a tu inventario")
    elif "ont_refurbish" in ont:
        ont_work = (" y las reacondicionamos con limpieza, pruebas funcionales y restablecimiento de fábrica, para que "
                    "vuelvan a tu inventario")
    elif "ont_repair" in ont:
        ont_work = (", las reparamos a nivel componente y las probamos antes de devolverlas, para que vuelvan a tu "
                    "inventario")
    else:
        ont_work = " y te entregamos el resultado por escrito"
    if "ont_refurbish" in ont:
        # Sin reparación, el lugar de "y reparación a nivel componente…" lo toma el fin del reacondicionamiento según
        # la KB ("para reintegrar el equipo al inventario"): el guion no queda corto ni afirma una reparación.
        ont05_work = ("reacondicionamos lotes de ONTs de retiro: revisión, limpieza, pruebas funcionales y "
                      "restablecimiento de fábrica" + (", y reparación a nivel componente cuando el equipo lo requiere"
                                                       if "ont_repair" in ont else
                                                       ", para reintegrarlas a tu inventario") + ".")
    elif "ont_repair" in ont:
        ont05_work = "reparamos a nivel componente lotes de ONTs de retiro, equipo por equipo, según el diagnóstico."
    else:
        ont05_work = "diagnosticamos lotes de ONTs de retiro, equipo por equipo."

    if "stb_repair" in stb:
        stb_work = ("reparamos tus STB a nivel componente: diagnosticamos la tarjeta, reemplazamos la pieza dañada y "
                    "los probamos antes de devolverlos.")
    else:
        stb_work = "diagnosticamos tus STB y te entregamos el resultado por escrito."
    stb_refurbish = (" También reacondicionamos lotes para cableras y operadores de TV de paga."
                     if "stb_refurbish" in stb else "")

    if local and city and shipping:
        ont_logistics = [f", con recepción en {city} y envíos desde otros estados", ", con envíos desde otros estados"]
    elif local and city:
        ont_logistics = [f", con recepción en {city}"]
    elif shipping:
        ont_logistics = [", con envíos desde otros estados"]
    else:
        ont_logistics = []
    if local and shipping:
        stb_logistics = ([f" Recibimos equipos en nuestro laboratorio, {area}, o por paquetería desde otros estados."]
                         if area else [])
        stb_logistics.append(" Recibimos equipos en nuestro laboratorio o por paquetería desde otros estados.")
    elif local:
        stb_logistics = [f" Recibimos equipos en nuestro laboratorio, {area}."] if area else []
        stb_logistics.append(" Recibimos equipos en nuestro laboratorio.")
    elif shipping:
        stb_logistics = [" Recibimos equipos por paquetería desde otros estados."]
    else:
        stb_logistics = []
    olt_brands = ([f" Trabajamos frecuentemente con {_join_es(brands)}; cada modelo se confirma con diagnóstico."]
                  if brands else [])
    olt_brands.append(" Cada modelo se confirma con diagnóstico antes de cualquier compromiso.")
    variants = {
        **{k: list(v) for k, v in STATIC_OPTIONAL.items()},
        "company": [kb.company_name],
        "olt_items": [f"{_join_es(olt_names)} de OLT" if olt_names else "equipo de OLT"],
        "olt04_items": [f"{_join_es(focus or olt_names)} de OLT" if (focus or olt_names) else "equipo de OLT"],
        "olt04_hook": [olt04_hook],
        "olt01_unit": ["tarjeta" if olt_cards else "equipo"],
        "ont_work": [ont_work],
        "ont05_work": [ont05_work],
        # Sin reparación de ONT en la KB, el proceso de ONT-05 no dice "reparamos".
        "ont05_auth": ["reparamos" if "ont_repair" in ont else "trabajamos"],
        "stb_work": [stb_work],
        "stb_refurbish": [stb_refurbish],
        "in_city": ([f", en {city}"] if city else []) + [""],
        "ont_logistics": ont_logistics + [""],
        "stb_logistics": stb_logistics + [""],
        "olt_brands": olt_brands + [""],
    }
    if not olt_cards:  # "cada equipo": el final concuerda en masculino
        variants["olt01_tail"] = [", en lugar de darlo de baja o comprar uno nuevo", ", en lugar de darlo de baja", ""]
    # Un anuncio no lleva cifras, números escritos ni términos prohibidos: una frase opcional armada con un dato de la
    # KB que no pasa las reglas del anuncio (p. ej. una zona "cerca de 16 de Septiembre" o "a dos cuadras del Metro")
    # se descarta y queda la variante siguiente, en lugar de invalidar el guion (y, en modo plantilla, el lote).
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    for k in OPTIONAL_PHRASES:
        variants[k] = [v for v in variants[k] if not v or _clean_phrase(v, kb, guardrail)]
    return variants


def _clean_phrase(phrase: str, kb: KnowledgeBase, guardrail: OutputGuardrail) -> bool:
    """La frase sola pasa las reglas de contenido del anuncio, las afirmaciones contra la KB y el guardarraíl."""
    return (not ad_content_errors(phrase, kb.company_name or "") and not kb_claim_errors(phrase, kb)
            and guardrail.check(phrase).ok)


def _render(t: dict[str, str], variants: dict[str, list[str]], choice: dict[str, int]) -> dict[str, str]:
    values = {k: v[min(choice.get(k, 0), len(v) - 1)] for k, v in variants.items()}
    return {k: v.format(**values) for k, v in t.items()}


def _too_long(s: dict[str, str]) -> bool:
    total = sum(word_count(s[b]) for b in WORDS_BLOCK)
    return (any(word_count(s[b]) > hi for b, (_, hi) in WORDS_BLOCK.items()) or total > WORDS_TOTAL[1]
            or total / WORDS_PER_SECOND > MAX_SECONDS)


def template_skips(kb: KnowledgeBase) -> list[dict[str, str]]:
    """Guiones que no se generan con esta KB, con el motivo: plantillas cuya campaña no está en `campaigns` (se quitó o
    se renombró), plantillas de un tipo de equipo sin ningún servicio en la KB (el anuncio ofrecería un servicio que no
    existe) y campañas de video de la KB sin plantilla. No son guiones inválidos: se omiten con aviso, sin tumbar el
    lote, en los dos modos."""
    campaigns = kb.campaigns()
    by_type = _kb_service_ids(kb)
    out: list[dict[str, str]] = []
    for t in TEMPLATES:
        code = t["campaign_code"]
        et = code.split("-", 1)[0]
        if code not in campaigns:
            out.append({"campaign_code": code, "reason": "la campaña no está en campaigns de la KB (se quitó o se "
                                                         "renombró); no se genera su guion"})
        elif not by_type.get(et):
            out.append({"campaign_code": code, "reason": f"la KB no tiene servicios de {et}; el anuncio ofrecería un "
                                                         "servicio que no está en la KB"})
    known = {t["campaign_code"] for t in TEMPLATES}
    for code, c in campaigns.items():
        if code not in known and c.get("channel", "video_avatar") == "video_avatar":
            out.append({"campaign_code": code, "reason": "campaña de la KB sin plantilla de guion (el guionista conoce "
                                                         f"{', '.join(sorted(known))}); no se genera"})
    return out


def _adds_no_claim_error(s: dict[str, str], solution: str, kb: KnowledgeBase) -> bool:
    """Cambiar el bloque 2 de `s` por `solution` no agrega errores de afirmación contra la KB."""
    def claims(sol: str) -> set[str]:
        return set(kb_claim_errors("\n".join(sol if b == "solution" else s[b] for b in WORDS_BLOCK), kb))
    return claims(solution) <= claims(s["solution"])


def template_scripts(kb: KnowledgeBase) -> list[dict[str, Any]]:
    """Las plantillas con los datos de la KB, salvo las de template_skips (campaña que no está en la KB o equipo sin
    servicios). Nunca lanza: si un dato largo (p. ej. el nombre de la empresa) deja un bloque fuera de límite, se
    acortan u omiten frases opcionales; si aun así no cabe, validate_script lo reporta."""
    variants = _template_variants(kb)
    skipped = {s["campaign_code"] for s in template_skips(kb)}
    out = []
    for t in TEMPLATES:
        if t["campaign_code"] in skipped:
            continue
        choice = {k: 0 for k in variants}
        s = _render(t, variants, choice)
        used = [k for k in OPTIONAL_PHRASES if "{" + k + "}" in "".join(t.values())]
        for k in used:
            while _too_long(s) and choice[k] + 1 < len(variants[k]):
                choice[k] += 1
                s = _render(t, variants, choice)
        # Si al omitir frases sin dato el guion quedó corto, se completa con el proceso (siempre cierto en la KB):
        # primero sin gastar el margen del bloque; solo si aun así no llega al mínimo, hasta el máximo del bloque. Una
        # frase de relleno que afirmaría un servicio que la KB no da a ese equipo ("antes de cualquier reparación" sin
        # reparación de STB) se salta.
        hi = WORDS_BLOCK["solution"][1]
        for limit, target in ((hi - TEMPLATE_MARGIN, WORDS_TOTAL[0] + 4), (hi, WORDS_TOTAL[0])):
            for marker, sentence in FILLER_SENTENCES:
                total = sum(word_count(s[b]) for b in WORDS_BLOCK)
                if (total < target and marker not in norm(s["solution"])
                        and word_count(s["solution"]) + word_count(sentence) <= limit
                        and total + word_count(sentence) <= WORDS_TOTAL[1]
                        and _adds_no_claim_error(s, f"{s['solution']} {sentence}", kb)):
                    s["solution"] = f"{s['solution']} {sentence}"
        out.append(s)
    return out


def _ask(llm: LLMClient, system: str, user: str, effort: str, max_tokens: int, timeout: float | None,
         deadline: float | None = None) -> ScriptBatch:
    """Una petición al modelo. Salida larga: streaming, timeout de lectura amplio, un reintento acotado y el plazo
    total del guionista."""
    return llm.structured(system, user, ScriptBatch, effort=effort, max_tokens=max_tokens, timeout=timeout,
                          max_retries=1, stream=True, deadline=deadline)


def llm_scripts(kb: KnowledgeBase, llm: LLMClient, guardrail: OutputGuardrail, effort: str,
                timeout: float | None = None) -> list[tuple[dict[str, Any], str]]:
    """Guiones del modelo, validados. `timeout` es el plazo TOTAL del guionista (petición, reintento y correcciones):
    al vencer se dejan de pedir correcciones y lo que falte sale de las plantillas."""
    deadline = time.monotonic() + timeout if timeout else None
    templates = {s["campaign_code"]: s for s in template_scripts(kb)}  # sin las de template_skips
    # Solo las campañas que tienen plantilla de respaldo aplicable (las demás están en template_skips).
    campaigns = [c for c in kb.data.get("campaigns", []) if c["code"] in templates]
    if not campaigns:
        return []
    # Los HECHOS terminan con los servicios por equipo: el prompt pide lo mismo que acepta el validador.
    system = SYSTEM.format(company=kb.company_name, facts=kb.facts_for_prompt() + "\n\n" + services_for_prompt(kb))
    # validate() solo exige el código: sin nombre o sin equipo, el brief usa el código y su prefijo (no un KeyError).
    brief = "\n".join(f"- {c['code']}: {c.get('name') or c['code']} (equipo: "
                      f"{c.get('equipment_focus') or c['code'].split('-')[0]})" for c in campaigns)
    user = f"Escribe {len(campaigns)} guiones, uno por campaña, en este orden:\n{brief}"
    try:
        batch = _ask(llm, system, user, effort, 16000, timeout, deadline)
        drafts = {d.campaign_code.strip().upper(): d.model_dump() for d in batch.scripts}
    except LLMError as exc:
        log.error("El modelo no generó guiones (%s); uso plantillas", exc)
        return [(templates[c["code"]], "plantilla") for c in campaigns]
    except Exception as exc:  # noqa: BLE001 - cualquier falla del cliente termina en plantillas, no en traceback
        log.error("Falla inesperada al pedir guiones (%s); uso plantillas", type(exc).__name__)
        return [(templates[c["code"]], "plantilla") for c in campaigns]
    results: list[tuple[dict[str, Any], str]] = []
    for c in campaigns:
        code = c["code"]
        draft = drafts.get(code)
        errors = validate_script(draft, kb, guardrail) if draft else ["el modelo no entregó este guion"]
        if errors and draft:
            if deadline is not None and time.monotonic() >= deadline:
                errors.append("plazo total del guionista agotado: no se pidió corrección")
            else:
                fix = (f"Corrige este guion de la campaña {code}. Errores encontrados: {'; '.join(errors)}.\n"
                       + ("Cambia o quita las frases citadas entre « » (los términos vienen sin acentos; los nombres "
                          "y las cifras, como están escritos) y conserva lo demás.\n"
                          if "«" in "".join(errors) else "")
                       +
                       f"Guion actual (JSON): {json.dumps(draft, ensure_ascii=False)}\n"
                       "Devuelve la lista 'scripts' con un solo guion corregido.")
                try:
                    fixed = _ask(llm, system, fix, effort, 8000, timeout, deadline).scripts
                    if fixed:
                        draft = fixed[0].model_dump() | {"campaign_code": code}
                        errors = validate_script(draft, kb, guardrail)
                except LLMError as exc:
                    errors.append(str(exc))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"falla inesperada al corregir ({type(exc).__name__})")
        if errors or not draft:
            log.warning("Guion %s del modelo descartado (%s); uso la plantilla", code, "; ".join(errors))
            results.append((templates[code], "plantilla"))
        else:
            results.append((draft, "llm"))
    return results


def generate(kb: KnowledgeBase, settings: Settings, mode: str = "auto", llm: LLMClient | None = None) -> dict[str, Any]:
    """Lote de guiones validados. En modo plantilla, una plantilla inválida (p. ej. por un dato de la KB demasiado
    largo) es un error de la KB: lanza ValueError. En modo llm no tumba el lote: ese guion se omite y queda en
    batch["omitted"] con sus errores. En los dos modos, los guiones que no aplican a la KB (template_skips: campaña
    quitada o renombrada, equipo sin servicios) no se generan y quedan en batch["skipped"] con el motivo."""
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    skipped = template_skips(kb)
    for sk in skipped:
        log.warning("Guion %s no se genera: %s", sk["campaign_code"], sk["reason"])
    if mode == "auto":
        mode = "llm" if (llm is not None or settings.llm_enabled) else "plantilla"
    if mode == "llm":
        llm = llm or build_llm(settings)
        if llm is None:
            raise SystemExit("--modo llm requiere ANTHROPIC_API_KEY")
        pairs = llm_scripts(kb, llm, guardrail, settings.anthropic_script_effort,
                            timeout=settings.anthropic_script_timeout_s)
    else:
        pairs = [(s, "plantilla") for s in template_scripts(kb)]
    scripts, omitted = [], []
    for s, source in pairs:
        errors = validate_script(s, kb, guardrail)
        if errors:
            if mode != "llm":  # una plantilla inválida es un error de la KB o del código: se reporta, no se oculta
                raise ValueError(f"Guion {s.get('campaign_code')} inválido: {'; '.join(errors)}")
            log.error("Guion %s omitido: la plantilla de respaldo tampoco es válida (%s)", s.get("campaign_code"),
                      "; ".join(errors))
            omitted.append({"campaign_code": s.get("campaign_code"), "errors": errors})
            continue
        scripts.append(finalize(s, source))
    batch: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kb_version": kb.get("_meta.kb_version"),
        "mode": mode,
        "model": settings.anthropic_model if mode == "llm" else None,
        "format": {"duration_s": MAX_SECONDS, "words": list(WORDS_TOTAL),
                   "words_per_block": {b: list(r) for b, r in WORDS_BLOCK.items()},
                   "words_per_second": WORDS_PER_SECOND, "blocks": BLOCK_TIMES, "ai_label": AI_LABEL,
                   "ai_disclosures": list(AI_DISCLOSURES)},
        "scripts": scripts,
    }
    if omitted:
        batch["omitted"] = omitted
    if skipped:
        batch["skipped"] = skipped
    return batch


def _block_time(b: dict[str, Any]) -> str:
    """"≈5.0-25.4 s (máx. 5-28 s)": cuándo dice el avatar el bloque, a WORDS_PER_SECOND, y la ventana del formato. Un
    lote guardado antes de la ronda 4 no trae el estimado: queda solo la ventana."""
    window = f"máx. {b['start_s']}-{b['end_s']} s"
    if "est_start_s" not in b or "est_end_s" not in b:
        return window
    return f"≈{b['est_start_s']}-{b['est_end_s']} s ({window})"


def to_markdown(batch: dict[str, Any], kb: KnowledgeBase) -> str:
    lines = [f"# Guiones de video con avatar · {kb.company_name}", "",
             f"Generados: {batch['generated_at']} · modo: {batch['mode']} · KB: {batch['kb_version']}", "",
             "Notas de producción para todos los videos:",
             f"- Mostrar la etiqueta «{AI_LABEL}» (o «Video con avatar generado por IA») en pantalla durante todo el "
             "video, legible en celular.",
             "- Al publicar, declarar el contenido de IA en cada plataforma: TikTok Ads Manager, casilla «This ad "
             "contains AI-generated content» (sin ella el anuncio se rechaza o restringe); YouTube Studio, responder "
             "«Sí» a contenido alterado o sintético; Meta, conservar los metadatos del archivo (C2PA) para la etiqueta "
             "«AI info» y usar la etiqueta de IA si el video se publica también como orgánico.",
             "- El avatar no se presenta como cliente, empleado ni testimonio real (publicidad veraz, LFPC art. 32). "
             "Usar un avatar de catálogo con licencia comercial (plan de pago de HeyGen; lo generado en el plan "
             "gratuito no es para uso comercial) o un avatar propio con consentimiento expreso y por escrito de la "
             "persona cuya imagen o voz se usa.",
             "- El código de campaña del bloque 3 es el que permite atribuir cada lead al video correcto.",
             "- Formato vertical 9:16 (Reels, TikTok, Shorts).", ""]
    for o in batch.get("omitted") or []:
        lines += [f"**Guion {o.get('campaign_code')} no generado:** {'; '.join(o.get('errors') or [])}", ""]
    for o in batch.get("skipped") or []:
        lines += [f"**Guion {o.get('campaign_code')} omitido (no aplica a la KB):** {o.get('reason')}", ""]
    for i, s in enumerate(batch["scripts"], 1):
        lines += [f"## {i}. {s['campaign_code']} · {s['angle']}", "",
                  f"{s['word_count']} palabras · ≈{s['estimated_seconds']} s de locución · origen: {s['source']}", "",
                  "| Bloque | Tiempo estimado (ventana máxima) | Texto |", "|---|---|---|"]
        for b in s["blocks"]:
            text = " ".join(b["text"].split()).replace("|", "\\|")
            lines.append(f"| {b['block']} | {_block_time(b)} | {text} |")
        lines += ["", "En pantalla: " + " · ".join(s["on_screen"]),
                  f"Mensaje prellenado de WhatsApp: «{s['whatsapp_prefill']}»", ""]
    return "\n".join(lines)


def write_outputs(batch: dict[str, Any], kb: KnowledgeBase, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    jpath = out_dir / f"guiones_{stamp}.json"
    mpath = out_dir / f"guiones_{stamp}.md"
    jpath.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
    mpath.write_text(to_markdown(batch, kb), encoding="utf-8")
    return jpath, mpath


def output_dir_problem(out_dir: Path) -> str | None:
    """Por qué no se podrá escribir en `out_dir` (o None), sin crear nada: se revisa antes de generar para no pagar
    una generación del modelo que luego no se puede guardar. Si la carpeta no existe, revisa la primera carpeta
    existente hacia arriba, donde write_outputs la crearía."""
    try:
        if out_dir.exists():
            if not out_dir.is_dir():
                return f"{out_dir} existe y no es una carpeta"
            if not os.access(out_dir, os.W_OK | os.X_OK):
                return f"sin permiso de escritura en {out_dir}"
            return None
        parent = out_dir.parent
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if not parent.is_dir():
            return f"no se puede crear {out_dir}: {parent} no es una carpeta"
        if not os.access(parent, os.W_OK | os.X_OK):
            return f"no se puede crear {out_dir}: sin permiso de escritura en {parent}"
    except OSError as exc:
        return f"{out_dir}: {exc}"
    return None


def save_backup(batch: dict[str, Any]) -> Path | None:
    """Respaldo del lote en la carpeta temporal del sistema cuando no se pudo escribir en la salida: en modo llm la
    generación ya se pagó. None si tampoco se pudo."""
    try:
        fd, name = tempfile.mkstemp(prefix="guiones_respaldo_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(batch, fh, ensure_ascii=False, indent=2)
        return Path(name)
    except OSError:
        return None


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Genera 5 guiones de 40 s para videos de avatar (HeyGen).")
    p.add_argument("--modo", choices=["auto", "llm", "plantilla"], default="auto")
    p.add_argument("--salida", type=Path, default=None, help="carpeta de salida (por defecto output/guiones)")
    p.add_argument("--heygen", action="store_true", help="armar los payloads de HeyGen (dry-run, sin gastar créditos)")
    p.add_argument("--enviar-heygen", action="store_true", help="con --heygen: enviar de verdad a la API de HeyGen")
    p.add_argument("--si", action="store_true", help="no pedir confirmación al enviar a HeyGen")
    p.add_argument("--subtitulos", action="store_true", help="con --heygen: pedir el archivo de subtítulos (SRT)")
    args = p.parse_args(argv)
    args.heygen = args.heygen or args.enviar_heygen  # --enviar-heygen implica --heygen
    settings = load_settings()
    if args.enviar_heygen:
        missing = HeyGenClient.from_settings(settings, dry_run=False).missing_config()
        if missing:  # antes de generar y de pedir confirmación
            print(f"ERROR: faltan variables para enviar a HeyGen: {', '.join(missing)}", file=sys.stderr)
            return 2
    out_dir = args.salida or settings.scripts_output_dir
    problem = output_dir_problem(out_dir)
    if problem:  # antes de generar: en modo llm no se paga una generación que no se podría guardar
        print(f"ERROR: no se puede escribir en la carpeta de salida: {problem}. Indica otra con --salida; no se "
              "generó nada.", file=sys.stderr)
        return 2
    try:
        kb = KnowledgeBase.load(settings.kb_path)
        batch = generate(kb, settings, args.modo)
    except (ValueError, OSError) as exc:  # KB inválida o una plantilla que no cabe: mensaje claro, sin traceback
        print(f"ERROR: no se generaron los guiones: {exc}\nRevisa en la KB el dato que menciona el error (por "
              "ejemplo, un nombre de empresa o una zona demasiado largos) y vuelve a correr el guionista.",
              file=sys.stderr)
        return 2
    for sk in batch.get("skipped") or []:
        print(f"AVISO: el guion {sk['campaign_code']} no se generó: {sk['reason']}", file=sys.stderr)
    omitted = batch.get("omitted") or []
    for o in omitted:
        print(f"ERROR: el guion {o['campaign_code']} no se generó: {'; '.join(o['errors'])}", file=sys.stderr)
    if not batch["scripts"]:
        print("ERROR: ningún guion es válido; no se escribió nada.", file=sys.stderr)
        return 2
    if args.heygen:
        # Las opciones que entran al payload quedan en el JSON: heygen_client las reutiliza al reenviar, así que la
        # Idempotency-Key no cambia aunque se omita --subtitulos.
        batch[SEND_OPTIONS_KEY] = {"caption": bool(args.subtitulos)}
    try:
        jpath, mpath = write_outputs(batch, kb, out_dir)
    except OSError as exc:  # p. ej. la carpeta cambió de permisos o se llenó el disco después de revisarla
        print(f"ERROR: no se pudieron guardar los guiones en {out_dir} ({type(exc).__name__}: {exc}).",
              file=sys.stderr)
        backup = save_backup(batch)
        if backup:
            print(f"Los guiones generados se guardaron en un archivo de respaldo: {backup}\nCópialo a una carpeta con "
                  "permiso de escritura; sirve tal cual para python -m app.integrations.heygen_client --guiones.",
                  file=sys.stderr)
        else:
            print("Tampoco se pudo guardar un respaldo: el lote completo (JSON) va en la salida estándar; guárdalo "
                  "en un archivo .json para no generarlo otra vez.", file=sys.stderr)
            print(json.dumps(batch, ensure_ascii=False, indent=2))
        if args.heygen:
            print("No se envió nada a HeyGen: primero guarda el archivo de guiones.", file=sys.stderr)
        return 2
    for i, s in enumerate(batch["scripts"], 1):
        print(f"\n[{i}] {s['campaign_code']} · {s['angle']} ({s['word_count']} palabras, ≈{s['estimated_seconds']} s, "
              f"{s['source']})")
        for b in s["blocks"]:
            print(f"   {_block_time(b)}  {b['text']}")
    print(f"\nGuiones guardados en:\n  {jpath}\n  {mpath}")
    if args.heygen:
        dry = not args.enviar_heygen
        if not dry and not args.si:
            from app.integrations.heygen_client import _confirm
            if not _confirm(f"Se enviarán {len(batch['scripts'])} guiones a HeyGen y se gastarán créditos."):
                print("Cancelado: no se envió nada a HeyGen.")
                return 1
        results: list[dict[str, Any]] = []
        hpath = jpath.with_name(jpath.stem + "_heygen.json")
        try:
            # send_scripts no lanza: cada error queda en el resultado de su guion.
            results = send_scripts(batch["scripts"], HeyGenClient.from_settings(settings, dry_run=dry),
                                   caption=args.subtitulos)
        except Exception as exc:  # noqa: BLE001 - defensa extra: nunca perder lo ya enviado
            print(f"ERROR HeyGen: {exc}", file=sys.stderr)
            results.append({"error": f"{type(exc).__name__}: {exc}"})
        finally:
            # Se guarda siempre, también con errores, para no perder los video_id de los guiones que sí se enviaron.
            hpath.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        estado = "DRY-RUN: no se llamó a la API" if dry else "enviados"
        print(f"HeyGen ({estado}): {hpath}")
        errors = [r for r in results if r.get("error")]
        for r in errors:
            print(f"ERROR HeyGen {r.get('campaign_code', '')}: {r['error']}", file=sys.stderr)
        if errors and not dry:
            # Un comando por guion fallido (con su --indice): seguir la pista no envía los que ya se crearon bien.
            n = len(batch["scripts"])
            print_retry_hints(retry_hints(jpath, results, list(range(1, n + 1)), n, caption=args.subtitulos,
                                          assume_yes=args.si))
        if errors:
            return 2
    return 2 if omitted else 0


if __name__ == "__main__":
    sys.exit(main())
