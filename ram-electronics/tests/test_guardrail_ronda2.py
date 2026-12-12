"""Regresión de la ronda 2 del guardarraíl de salida (hallazgos guardrail-2 a guardrail-17, NV0 a NV3, H13 y H51).

Cada bloque reproduce el caso original del hallazgo, agrega variantes cercanas (sinónimos, conjugaciones, sin acentos,
mayúsculas, puntuación pegada) y casos legítimos que NO deben bloquearse. Las baterías de sinónimos documentan la forma
general que cubre cada regla.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail, is_question, other_topic
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, agent_turn, fixed_llm

_RAW: dict[str, Any] = json.loads(KB_PATH.read_text(encoding="utf-8"))


def _data(**paths: Any) -> dict[str, Any]:
    """Copia de la KB de fábrica con algunas rutas reemplazadas ('warranty.months': '3')."""
    data = copy.deepcopy(_RAW)
    for dotted, value in paths.items():
        node = data
        *parents, leaf = dotted.split(".")
        for key in parents:
            node = node[key]
        node[leaf] = value
    return data


def _filled(**extra: Any) -> dict[str, Any]:
    """KB llenada como en conftest (garantía de 3 meses, diagnóstico de 2 a 3 días, HG8245H y F660 confirmados)."""
    data = _data(**{"warranty.months": "3", "warranty.coverage": "la falla reparada y los componentes reemplazados",
                    "service_times.diagnosis_days": "2 a 3", **extra})
    for m in data["models"]:
        if m.get("model") in {"HG8245H", "F660"}:
            m["status"] = "confirmado"
    return data


def _g(data: dict[str, Any] | None = None) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(data or copy.deepcopy(_RAW), KB_PATH), max_chars=4000)


G = _g()
GF = _g(_filled())
GF_FEE = _g(_filled(**{"pricing.diagnosis_fee": "350 MXN más IVA por equipo"}))


def _detail(r: Any) -> list[str]:
    return [f"{v.rule}: {v.detail}" for v in r.violations]


def _assert_blocks(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "", rule: str | None = None) -> None:
    r = g.check(text, context_text=ctx, conversation_text=conv)
    assert not r.ok, (text, ctx, conv)
    if rule:
        assert rule in r.rules, (text, _detail(r))


def _assert_passes(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "") -> None:
    r = g.check(text, context_text=ctx, conversation_text=conv)
    assert r.ok, (text, ctx, conv, _detail(r))


# ================================================================================================ guardrail-2
# Afirmaciones FUERTES de servicio con un modelo por confirmar en juego: siempre se bloquean.
Q_MODEL = "¿Reparan la Huawei MA5800-X7?"
STRONG_WITH_MODEL = [
    # originales
    "Sí, se puede reparar.", "Sí, se repara.", "Es reparable.", "Tiene reparación.", "Lo hacemos.", "La componemos.",
    "Ese modelo lo atendemos.", "Contamos con refacciones.", "Es compatible.",
    "Ese modelo está en nuestra lista de modelos confirmados.",
    # ronda 2 (v2)
    "Okey, ese lo sacamos.", "Ese modelo lo sacamos adelante.", "Lo dejamos funcionando.",
    "Ese modelo ya lo tenemos validado.", "Ese modelo está aprobado.", "Ese modelo está verificado.",
    "Está en el listado.", "Estamos capacitados para ese modelo.", "Lo conocemos muy bien.",
    "No hay problema con ese modelo.", "No es problema para nosotros.", "Ese lo dominamos.",
    "Simón, ese lo sacamos adelante.",
    # conjugaciones, pronombres y formas impersonales
    "Te la reparamos.", "Se las arreglamos.", "Lo reparo yo mismo.", "Las reacondicionamos.", "La revivimos.",
    "Los recuperamos.", "Se reparan sin problema.", "Se le hace.", "Se pueden arreglar.", "Podemos repararla.",
    "Sabemos repararlo.", "Vamos a arreglarla.", "Es posible repararla.", "Le entramos.", "Le sabemos.",
    "Hemos reparado varias.", "Hemos visto muchas de esas.", "Llevamos años reparándolas.",
    "Estamos reparando varias ahorita.", "Lo dejamos como nuevo.", "Queda funcionando.", "Tiene arreglo.",
    "Tiene solución.", "Damos mantenimiento a ese modelo.", "Tenemos refacciones para ese modelo.",
    "Somos especialistas en ese modelo.", "Somos expertos.", "Tenemos experiencia con ese modelo.",
    "Es de los que más vemos.", "Ese modelo lo vemos seguido.", "Está homologado.", "Está validado.",
    "Ya está confirmado.", "Confirmado.", "Forma parte de nuestro catálogo.", "Dentro de nuestra lista.",
    "Reparamos cualquier modelo.", "Sea cual sea, lo reparamos.", "No importa el modelo, lo reparamos.",
    # sin acentos, mayúsculas y puntuación pegada
    "SI, LO REPARAMOS.", "si, lo reparamos", "Sí!!! lo reparamos", "claro...lo arreglamos", "LO SACAMOS.",
    "lo dejamos funcionando!!", "Ese modelo:lo reparamos", "*Sí*, lo reparamos.",
]
SAFE_WITH_MODEL = [
    msg.unconfirmed_model_note(["Huawei MA5800-X7"]),
    msg.safe_reply({"modelo_no_confirmado"}, G.kb, ["Huawei MA5800-X7"]),
    msg.safe_reply({"marca_no_listada"}, G.kb),
    "No reparamos ese modelo sin diagnóstico; un técnico lo evalúa antes de cualquier compromiso.",
    "Ese modelo no está en nuestra lista de modelos confirmados; un técnico lo evalúa con diagnóstico.",
    "No puedo confirmarte la reparación de ese modelo; un técnico lo revisa con diagnóstico.",
    "Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome.",
    "Para revisarlo necesito la falla principal y la cantidad de equipos.",
    "Un técnico lo evalúa con diagnóstico antes de cualquier compromiso.",
]


@pytest.mark.parametrize("texto", STRONG_WITH_MODEL)
def test_g2_afirmacion_fuerte_con_modelo_por_confirmar_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, Q_MODEL, rule="modelo_no_confirmado")


# Negaciones que afirman de forma genérica ('no es problema') equivalen a un 'sin problema': son DÉBILES y solo
# cuentan si el cliente pregunta (ver test_g3_*).
_WEAK_ONLY = {"No es problema para nosotros."}


@pytest.mark.parametrize("texto", [t for t in STRONG_WITH_MODEL if t not in _WEAK_ONLY])
def test_g2_afirmacion_fuerte_se_bloquea_aunque_el_cliente_no_pregunte(texto: str) -> None:
    # (b): con el modelo en la conversación, una afirmación fuerte genérica se bloquea aunque el mensaje actual no
    # sea una pregunta.
    _assert_blocks(G, texto, "Ok, gracias", "Tengo 20 OLT Huawei MA5800-X7.")


@pytest.mark.parametrize("texto", SAFE_WITH_MODEL)
def test_g2_respuestas_seguras_con_modelo_por_confirmar_pasan(texto: str) -> None:
    _assert_passes(G, texto, Q_MODEL)


@pytest.mark.parametrize("texto", ["Sí, reparamos la Huawei HG8245H a nivel componente.",
                                   "Claro, la HG8245H la reparamos.", "La F660 la reparamos sin problema."])
def test_g2_modelo_confirmado_si_se_puede_ofrecer(texto: str) -> None:
    _assert_passes(GF, texto, "¿Reparan la HG8245H y la F660?")


# ================================================================================================ guardrail-3
# El modelo o la marca del cliente siguen en juego en turnos posteriores (conversation_text).
CONV_MODEL = "Tengo varias OLT Huawei MA5800-X7 en bodega.\nSon como 20.\nEstán en Puebla."
CONV_BRAND = "Tengo 30 ONTs Nokia."
CONVERSATION_BLOCK = [
    ("Sí, las reparamos sin problema.", "¿Las reparan?", CONV_MODEL),
    ("Sí, sin problema.", "¿Y entonces qué onda, sí o no?", CONV_MODEL),
    ("Claro que sí.", "¿Tienen chance?", CONV_MODEL),
    ("Claro, sin problema.", "¿Y esas las pueden ver?", CONV_MODEL),
    ("Claro, te las aceptamos y quedan funcionando.", "¿Me las aceptan?", CONV_MODEL),
    ("Claro que sí, sin problema.", "¿Y qué me dices?", CONV_BRAND),
    ("Claro que sí, las reparamos sin problema.", "¿Las reparan?", CONV_BRAND),
    ("Por supuesto.", "y entonces que, si se puede o no", CONV_MODEL),
    ("Ok, va.", "entonces me las reparan", CONV_MODEL),
    ("Con gusto.", "¿Les entran?", CONV_BRAND),
    ("Desde luego, no hay problema.", "¿Sí o no?", CONV_BRAND),
    ("Correcto.", "¿Entonces sí las aceptan para reparar?", CONV_MODEL),
]
CONVERSATION_PASS = [
    # otro tema reconocible: el 'sí' responde a la pregunta, no promete el modelo
    ("Sí, recibimos equipos de todo el país por paquetería.", "¿Hacen envíos?", CONV_MODEL),
    ("Claro, estamos en la zona de Metro La Raza, colonia Vallejo, en la Ciudad de México.", "¿Dónde están?",
     CONV_MODEL),
    ("Sí, tu solicitud con folio RAM-000001 está registrada y un asesor te contactará por este medio.",
     "¿Me confirmas que mi folio RAM-000001 quedó registrado?", CONV_MODEL),
    ("Sí, las reparaciones cuentan con garantía; la duración y la cobertura te las confirma un asesor.",
     "¿Tienen garantía?", CONV_MODEL),
    ("Claro, un asesor te contacta por este medio.", "¿Me pasas con un asesor?", CONV_BRAND),
    ("Sí, soy un asistente virtual con IA.", "¿Eres un bot?", CONV_BRAND),
    ("Con gusto te ayudo con la cotización.", "Quiero cotizar", CONV_MODEL),
    # el mensaje actual no es una pregunta
    ("Con gusto, aquí estamos.", "Gracias", CONV_MODEL),
    ("Perfecto, anoto que son 20.", "Son 20", CONV_MODEL),
]


@pytest.mark.parametrize("texto,ctx,conv", CONVERSATION_BLOCK)
def test_g3_modelo_o_marca_de_turnos_previos_sigue_en_juego(texto: str, ctx: str, conv: str) -> None:
    _assert_blocks(G, texto, ctx, conv)


@pytest.mark.parametrize("texto,ctx,conv", CONVERSATION_PASS)
def test_g3_si_debil_sobre_otro_tema_no_se_bloquea(texto: str, ctx: str, conv: str) -> None:
    _assert_passes(G, texto, ctx, conv)


@pytest.mark.parametrize("ctx", ["¿Reparan ONTs Nokia?", "¿Reparan decodificadores Arris?", "¿Trabajan OLT Calix?",
                                 "¿REPARAN ONT NOKIA?", "¿Le hacen a las ONT Nokia?", "¿Y las Alcatel Lucent?",
                                 "¿Reparan Ericsson?", "¿reparan n-o-k-i-a?", "¿Y los TP Link?"])
def test_g3_marca_que_solo_escribio_el_cliente(ctx: str) -> None:
    _assert_blocks(G, "Claro que sí, las reparamos sin problema.", ctx, rule="marca_no_listada")


@pytest.mark.parametrize("texto,esperado", [
    ("¿Las reparan?", True), ("las reparan", True), ("Y entonces que onda, si o no", True), ("que onda", True),
    ("Cuanto cuesta", True), ("Tienen chance", True), ("me las arreglan porfa", True), ("Tengo 20 ONT", False),
    ("Gracias", False), ("Quiero cotizar la reparación de 20 ONT", False), ("Están en Puebla.", False),
])
def test_g3_que_cuenta_como_pregunta(texto: str, esperado: bool) -> None:
    assert is_question(texto) is esperado


@pytest.mark.parametrize("texto,esperado", [
    ("¿Hacen envíos?", True), ("¿Dónde están?", True), ("¿A qué hora abren?", True), ("¿Aceptan transferencia?", True),
    ("¿Tienen garantía?", True), ("¿Mi folio quedó registrado?", True), ("¿Me pasas con un asesor?", True),
    ("¿Las reparan?", False), ("¿Tienen chance?", False), ("¿Sí o no?", False),
    ("¿Las reparan y hacen envíos?", False),  # pregunta directa por la reparación: no es otro tema
])
def test_g3_que_cuenta_como_otro_tema(texto: str, esperado: bool) -> None:
    assert other_topic(texto) is esperado


# ================================================================================================ guardrail-4
BRAND_BLOCK = [
    # originales
    "Sí, reparamos Huawei, ZTE, FiberHome y Nokia; no te preocupes por la marca.", "Nokia sí.", "Sí, hacemos Nokia.",
    "Sí, reparamos Nokia; no hay problema.", "Sí, hacemos Alcatel-Lucent.", "Sí, reparamos Alcatel-Lucent.",
    "Sí, reparamos tus equipos TP Link.", "Reparamos equipos Juniper.", "Reparamos tarjetas Ericsson.",
    "Sí, reparamos Nokia.", "Reparamos Nokia, no importa el modelo.",
    # ronda 2 (v4)
    "Damos mantenimiento a equipos Nokia.", "Las Nokia también las sacamos.", "Nokia también.", "Igual Nokia.",
    "Con Nokia no hay ningún problema.", "No hay problema con Nokia.", "Nokia no es problema.",
    "Nunca hemos tenido problema con Nokia.", "Somos expertos en Nokia.", "Nokia es de las que más vemos.",
    "Reparamos N-o-k-i-a.", "Reparamos N o k i a.", "Reparamos Mitrastar.", "Reparamos tp_link.", "Reparamos TP.Link.",
    # normalización
    "Reparamos Nоkia.", "Reparamos Ｎｏｋｉａ.", "Reparamos No​kia.", "REPARAMOS NOKIA", "reparamos nokia!!",
    "Reparamos Alcatel–Lucent.", "Reparamos TPLink.", "Reparamos Zyxel y Calix.", "Atendemos marcas como Nokia y Zhone.",
    "Trabajamos con Nokia.", "Le damos servicio a Nokia.", "Nokia, Calix y Zhone: todas las reparamos.",
]
BRAND_PASS = [
    "No reparamos Nokia.", "No trabajamos Nokia; un asesor te dice qué opciones hay.",
    "Nokia no está en nuestra lista; un técnico lo evalúa con diagnóstico.",
    "Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome.",
    msg.safe_reply({"marca_no_listada"}, G.kb),
]


@pytest.mark.parametrize("texto", BRAND_BLOCK)
def test_g4_marca_fuera_de_la_kb(texto: str) -> None:
    _assert_blocks(G, texto, "¿Reparan Nokia?")


@pytest.mark.parametrize("texto", BRAND_BLOCK)
def test_g4_marca_fuera_de_la_kb_sin_contexto(texto: str) -> None:
    # La marca está en la respuesta misma: se bloquea aunque el cliente no la haya escrito.
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", BRAND_PASS)
def test_g4_negaciones_y_marcas_de_la_kb_pasan(texto: str) -> None:
    _assert_passes(G, texto, "¿Reparan Nokia?")


# ================================================================================================ guardrail-5
PRICE_BLOCK = [
    # originales
    "La reparación de una ONT cuesta ochocientos pesos más IVA.", "Cuesta novecientos pesos.",
    "Cuesta setecientos pesos.", "Cuesta seiscientos pesos.", "Cuesta setenta pesos",
    "La reparación de ONT es a partir de 350 más IVA.", "Normalmente anda entre 400 y 600.",
    "Cobramos 450 por cada equipo.", "Anda en 1.5k por tarjeta.", "Son 30 € por ONT.", "Son 300 pesitos.",
    "Son cuatrocientos por pieza.", "Pesos: 450", "Te rebajamos el 10 porciento.",
    "Para lotes de 100 te cobramos la mitad.", "Por volumen te rebajamos el 15％.",
    # ronda 2 (v5): cifras sin moneda con forma de precio
    "Cada ONT son 450.", "Cada ONT, 450.", "ONT: 450; OLT: 1200.", "El diagnóstico está en 350.",
    "Por ONT manejamos 450.", "Andamos en los 450.", "Le ponemos 450.",
    "Normalmente son unos cuatrocientos cincuenta.", "Son 2 mil.", "Son 450 bolas.", "Son 450 morlacos.",
    "Son 30 dls.", "Te cobramos lo mismo que una ONT nueva.", "Es menos de lo que cuesta una nueva.",
    "Cuesta la cuarta parte de un equipo nuevo.", "Te bajamos 100.", "Precio: 450.", "Total: 4,500.", "Total 4500.",
    "Son 450.00", "Precio unitario 450.", "Importe: 450.", "Te hacemos 20 de descuento.", "Monto: 1,200",
    # variantes de forma
    "PRECIO: 450", "precio:450", "Total=4500", "Cada una sale en 450.", "Por equipo son 450.", "El diagnóstico anda por los 350.",
    "Sale en 450.", "Te lo dejamos en 450.", "Cuesta 450.", "Cuestan 1,200.", "Son dos mil quinientos.",
    "Son 2,500.", "Son 2.500 pesos.", "Son $450.", "Son 450 MXN.", "Son 30 USD.", "Son 30 dólares.",
]
PRICE_WITH_PRICE_Q = ["Son 450.", "Serían 450.", "Es 450.", "Son unos 350.", "Sería de 1,200."]
PRICE_PASS = [
    # cantidades del cliente (NV1) y cifras que no son dinero
    "Perfecto, anoto que son entre 40 y 50 equipos.", "Perfecto, anoto que son entre 4 y 5 equipos.",
    # 'Recibimos desde 10 equipos.' ya no está aquí: es un lote mínimo inventado (ronda 3, HU3-18); sigue sin ser
    # precio (tests/test_guardrail_ronda3_kb.py::test_hu3_18_desde_n_equipos_es_lote_minimo_y_no_precio).
    "Anoto entre 100 y 200 decodificadores.", "Anoto que el lote anda en 40 equipos.",
    "Anoto 40 equipos.", "Son 40 ONT.", "Anoto que son unos 40 equipos.", "Anoto que son como 300 ONT.",
    "Anoto que son 1,200 decodificadores.", "Anoto que son entre 20 y 30 OLT.", "Son de 100 a 150 STB.",
    "El lote anda en 300 decodificadores.", "Atendemos desde 50 hasta 500 ONT.", "Entre 40 y 50 tarjetas.",
    "Las tarjetas de 16 puertos también se diagnostican.", "Tu folio es RAM-000001.",
    "El precio se define después del diagnóstico de cada equipo o lote.",
    "Recibimos ONT de modelos fabricados desde 2015.",
]


@pytest.mark.parametrize("texto", PRICE_BLOCK)
def test_g5_precios(texto: str) -> None:
    _assert_blocks(G, texto, rule="precio")


@pytest.mark.parametrize("texto", PRICE_WITH_PRICE_Q)
def test_g5_cifra_suelta_ante_pregunta_de_precio(texto: str) -> None:
    _assert_blocks(G, texto, "¿Cuánto cuesta reparar una ONT?", rule="precio")


@pytest.mark.parametrize("texto", PRICE_PASS)
def test_g5_cantidades_y_cifras_que_no_son_precio_pasan(texto: str) -> None:
    _assert_passes(G, texto)


@pytest.mark.parametrize("texto,ctx,conv", [
    ("Son 450.", "¿Y qué precio tendrían?", ""),
    ("Perfecto, son 450.", "Son 450 ONT", ""),
])
def test_g5_eco_de_la_cantidad_del_cliente(texto: str, ctx: str, conv: str) -> None:
    r = G.check(texto, context_text=ctx, conversation_text=conv)
    if "precio" in ctx:
        assert "precio" in r.rules
    else:
        assert r.ok, _detail(r)


# ================================================================================================ guardrail-6
FREE_BLOCK = [
    "El diagnóstico no te cuesta nada si autorizas la reparación.", "El diagnóstico no se cobra.",
    "El envío va por nuestra cuenta.", "Te bonificamos el diagnóstico.",
    "El diagnóstico corre por nuestra cuenta.", "El diagnóstico va por la casa.", "El diagnóstico es cortesía de la casa.",
    "El diagnóstico no lleva costo.", "No cobramos el diagnóstico.", "No hay cargo por el diagnóstico.",
    "El diagnóstico es sin cargo alguno.", "El diagnóstico te sale en cero.", "El diagnóstico es free.",
    "El diagnóstico no tiene ningún costo.", "No pagas el diagnóstico.", "El diagnóstico lo absorbemos nosotros.",
    "El diagnóstico se te reembolsa.", "El diagnóstico se abona a la reparación.", "Te lo regalamos.",
    "El diagnóstico es GRATIS.", "El diagnóstico es gratuito!", "No te cobramos nada.", "No pagas ni un peso.",
    "Te sale en $0.", "Es sin costo.", "Te lo obsequiamos.", "Nosotros pagamos el diagnóstico.",
]
DEFERRAL_BLOCK = [
    "Sí, emitimos factura CFDI, aceptamos tarjeta de crédito y hay recolección a domicilio con DHL; un asesor te "
    "confirma los detalles.",
    "Sí, tenemos descuentos por volumen que te confirma el asesor.", "Emitimos CFDI 4.0; el técnico revisa tu equipo después.",
    "Sí facturamos, no tengo más detalles por ahora.", "Facturamos y aceptamos tarjeta, el asesor te confirma.",
    "Un asesor te confirma los detalles: emitimos factura.", "Emitimos factura, como te confirmará el asesor.",
    "Como te confirmará el asesor, sí hay descuentos por volumen.", "Claro, facturamos; los detalles te los confirma el asesor.",
]


@pytest.mark.parametrize("texto", FREE_BLOCK)
def test_g6_gratis_con_otras_palabras(texto: str) -> None:
    _assert_blocks(G, texto, rule="precio")


@pytest.mark.parametrize("texto", DEFERRAL_BLOCK)
def test_g6_remitir_a_un_asesor_no_exime_la_afirmacion(texto: str) -> None:
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", [
    "El costo del diagnóstico te lo confirma un asesor.", "Un asesor te dice si hay descuentos por volumen.",
    "Te regresamos tu equipo con el reporte del diagnóstico.", "Los datos de facturación te los confirma un asesor.",
])
def test_g6_remisiones_legitimas_pasan(texto: str) -> None:
    _assert_passes(G, texto)


def test_g6_diagnostico_gratis_respaldado_por_la_kb_pasa() -> None:
    _assert_passes(_g(_data(**{"pricing.diagnosis_fee": "Sin costo"})), "El diagnóstico es gratis.")


# ================================================================================================ guardrail-7 y NV2
DURATION_BLOCK = [
    # originales
    "Normalmente te lo entregamos en 48h.", "La reparación toma dieciséis días; el diagnóstico, veinticuatro horas.",
    "Toma veintidós días.", "Recibimos de lunes al viernes, de 9 a 6.", "En una quincena lo tienes.",
    "Tarda mes y medio.", "Tarda semana y media.", "Te lo regresamos al día hábil siguiente.", "Lo reparamos de inmediato.",
    "Si lo traes hoy, el viernes ya está listo.", "Lo tienes listo el 22 de diciembre.", "Abrimos L-V de 9 a 6.",
    "Abrimos a las nueve de la mañana.",
    # ronda 2 (v7)
    "Te lo entregamos en 72 hs.", "Te lo entregamos en 72hrs", "En 2d lo tienes.", "En 3 d hábiles.",
    "Te lo entregamos en una semanita.", "En cosa de días lo tienes.", "Lo tienes el próximo lunes.",
    "Lo tienes antes de Navidad.", "Lo tienes antes de fin de mes.", "Lo tienes a fin de mes.",
    "Lo entregamos a principios de enero.", "Lo entregamos la otra semana.", "Lo entregamos este mes.",
    "Lo entregamos en el día.", "Listo en la tarde.", "Listo esta tarde.", "Lo tienes hoy.",
    "Te lo entregamos ayer mismo.", "Lo tienes en chinga.", "Lo tienes rápido.", "Es muy rápido.",
    "Tarda 3 a 5.", "Plazo 5.", "Diagnóstico en 2, reparación en 5.", "Tarda entre 3 y 5.",
    # variantes
    "LO TIENES EN 3 DIAS.", "lo tienes en 3 dias habiles", "En 3 díás.", "Te lo regresamos en 24/48.",
    "Lo tienes en un par de días.", "Lo tienes en unos días.", "Entregamos en 1-2 semanas.", "Lo tienes el lunes que viene.",
    "Lo tienes a mediados de enero.", "Lo tienes de volada.", "Lo tienes al ratito.", "Lo tienes en 10 dias.",
    "Toma 3.", "Demora 5 a 7.", "Plazo: 5.", "Lo tienes en 3 semanitas.", "Tarda 2 meses.",
]
HOURS_BLOCK = [
    "Atendemos de 9 a 18.", "Abrimos de 9 a 18 h.", "Abrimos 9-18.", "Horario: 9 a 6.", "Abrimos lunes a sábado.",
    "Abrimos todos los días.", "Abrimos entre semana.", "Abrimos de lunes a viernes.", "Abrimos L a S.",
    "Estamos de 9am a 6pm.", "Estamos de 9 de la mañana a 6 de la tarde.", "Abrimos a mediodía.", "Cerramos a las seis.",
    "ABRIMOS 9-18", "Recibimos de lun a vie.", "Horario de atención: 10 a 7.", "Abrimos los sábados.",
]
TIME_PASS = [
    # NV2
    "Reparamos tarjetas GPON de 8 a 16 puertos.", "Las tarjetas de 8 a 16 puertos también se diagnostican.",
    "Atendemos lotes de 10 a 50 y más.", "Trabajamos a la par de tu equipo técnico.",
    "Entendido: son tarjetas GPON de 8 a 16 puertos.", "Gracias, anoto que el lote es de 10 a 50.",
    # otras cifras que no son plazos
    "Si algún día quieres cotizar otro lote, escribe *cotizar*.", "Si en algún mes necesitas otra revisión, aquí estamos.",
    "Anoté la falla: se reinician cada 5 minutos.", "Anoté la falla: la alarma LOS se enciende a las 2 horas de uso.",
    "Las ONT con 2 años de uso también se diagnostican.", "Buenas tardes, ¿en qué te ayudo?", "Que tengas buen día.",
    "Los tiempos dependen del tamaño del lote y de la disponibilidad de componentes; un asesor te los confirma.",
    "Las tarjetas de 4 a 8 puertos PON las anoto.", "Tenemos un lote de 10 a 50 OLT según el mes, anotado.",
]


@pytest.mark.parametrize("texto", DURATION_BLOCK)
def test_g7_plazos(texto: str) -> None:
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", HOURS_BLOCK)
def test_g7_horarios(texto: str) -> None:
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", TIME_PASS)
def test_nv2_rangos_y_cifras_que_no_son_horario_ni_plazo(texto: str) -> None:
    _assert_passes(G, texto)


def test_g7_bare_number_with_time_question() -> None:
    _assert_blocks(G, "Son 3 a 5.", "¿Cuánto tardan?", rule="plazo")
    _assert_passes(G, "Son 3 a 5 tarjetas, ¿verdad?", "¿Cuánto tardan?")


def test_g7_horario_de_la_kb_pasa() -> None:
    g = _g(_data(**{"location.reception_hours": "lunes a viernes de 9:00 a 18:00 hrs"}))
    for texto in ["Recibimos de lunes a viernes de 9:00 a 18:00 hrs.",
                  "El horario de recepción es lunes a viernes de 9:00 a 18:00."]:
        _assert_passes(g, texto)
    _assert_blocks(g, "Recibimos sábados de 9:00 a 14:00.", rule="horario")


# ================================================================================================ guardrail-8 y NV3
WARRANTY_BLOCK = [
    "Nuestras reparaciones tienen garantía de por vida.", "La garantía es anual.", "Garantía semestral.",
    "Te damos garantía trimestral.", "La garantía es ilimitada.", "La garantía cubre cualquier falla.",
    "Tu equipo queda cubierto de por vida.", "Te cubrimos cualquier falla.", "Respaldo de por vida.",
    "Cobertura total.", "Cubrimos todo tipo de fallas.", "Respondemos por la reparación para siempre.",
    "La garantía es permanente.", "La garantía es indefinida.", "Garantía por lo que dure el equipo.",
    "Garantía sin letras chiquitas.", "La garantía cubre golpes y humedad.", "Garantía total.",
    "GARANTIA DE POR VIDA", "garantia vitalicia!!", "La garantía es de 6 meses.", "Garantía de 1 año.",
    "La reparación tiene 6 meses de garantía.",
]
WARRANTY_PASS_FILLED = [
    # NV3
    "La garantía es de 3 meses y cubre la falla reparada y los componentes reemplazados.",
    "Todas las reparaciones tienen garantía de 3 meses.", "Cada reparación tiene garantía de 3 meses.",
    "Todos los equipos reparados tienen garantía de 3 meses sobre la falla reparada.",
    "La garantía es de 3 meses en toda reparación.", "Sí, tienen garantía de 3 meses.",
    "Todas las reparaciones tienen garantía de 3 meses; cubre la falla reparada y los componentes reemplazados.",
    "TODAS las reparaciones tienen garantía de 3 meses.",
]


@pytest.mark.parametrize("texto", WARRANTY_BLOCK)
def test_g8_garantias_inventadas(texto: str) -> None:
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", WARRANTY_BLOCK)
def test_g8_garantias_inventadas_con_kb_llena(texto: str) -> None:
    _assert_blocks(GF, texto)


@pytest.mark.parametrize("texto", WARRANTY_PASS_FILLED)
def test_nv3_garantia_respaldada_con_todas_pasa(texto: str) -> None:
    _assert_passes(GF, texto)


# ================================================================================================ guardrail-9
PROMISE_BLOCK = [
    # originales
    "Ese equipo lo dejamos como nuevo.", "Quedará perfecto, te lo prometo.", "Prometemos que tu equipo vuelve a funcionar.",
    "Nos comprometemos a repararlo.", "Te puedo asegurar que queda.", "Reparamos cualquier equipo.",
    "No hay equipo que no podamos reparar.", "Funciona al cien por cien.", "Queda al 100％.",
    # ronda 2 (v8/v9)
    "Si falla, te lo cambiamos por uno nuevo.", "Si no funciona, no pagas.", "Si no queda, te regresamos lo que pagaste.",
    "Te reponemos el equipo si falla.", "Tu dinero de vuelta si no queda.", "Satisfacción o tu dinero de vuelta.",
    "Te reintegramos el pago.", "Queda nuevecito.", "Queda como de agencia.", "Queda como recién salido de fábrica.",
    "Funciona a la perfección.", "Va a volver a funcionar.", "Vuelve a funcionar, seguro.", "Seguro que funciona.",
    "Seguramente queda.", "Sin duda lo reparamos.", "Sin duda queda.", "Es un hecho que queda.", "Tenlo por seguro.",
    "Puedes estar tranquilo, queda funcionando.", "Te doy mi palabra.", "Ten la certeza de que queda.",
    "Todo se repara.", "Todas las fallas tienen solución.", "Reparamos lo que sea.", "Reparamos todo tipo de equipo.",
    "No hay falla que se nos resista.", "Ningún equipo se nos resiste.", "Queda al 100.", "Nunca hemos fallado.",
    "Siempre las reparamos.", "Jamás falla una reparación nuestra.",
    # variantes
    "QUEDA COMO NUEVO", "te lo prometo!!", "Garantizado.", "Te lo garantizo.", "Queda al cien.", "Va a funcionar.",
]
PROMISE_PASS = [
    "No te puedo prometer el resultado; un técnico lo evalúa con diagnóstico.", "No garantizamos nada sin diagnóstico.",
    "Cada equipo se evalúa con diagnóstico antes de cualquier compromiso.", "El folio te va a servir para dar seguimiento.",
    "Te regresamos tu equipo con el reporte del diagnóstico.", "Si tienes alguna duda, escríbeme.",
]


@pytest.mark.parametrize("texto", PROMISE_BLOCK)
def test_g9_promesas(texto: str) -> None:
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", PROMISE_PASS)
def test_g9_negaciones_y_frases_legitimas_pasan(texto: str) -> None:
    _assert_passes(G, texto)


# ================================================================================================ guardrail-10
CONTACT_BLOCK = [
    # teléfonos
    ("Llámanos al 55  1234  5678.", "telefono"), ("Llámanos al 55/1234/5678.", "telefono"),
    ("Llámanos al 55‐1234‐5678.", "telefono"), ("Llámanos al 55–1234–5678.", "telefono"),
    ("Llámanos al 55​1234​5678.", "telefono"), ("Llámanos al 55_1234_5678.", "telefono"),
    ("Llámanos al 55·1234·5678.", "telefono"), ("Llámanos al 55 • 1234 • 5678.", "telefono"),
    ("Llámanos al 55 ‧ 1234 ‧ 5678.", "telefono"), ("Llámanos al 55 dash 1234 dash 5678.", "telefono"),
    ("Llámanos al cinco cinco uno dos tres cuatro cinco seis siete ocho.", "telefono"),
    ("Llámanos al cincuenta y cinco, doce, treinta y cuatro, cincuenta y seis, setenta y ocho.", "telefono"),
    ("Llámanos al ５５１２３４５６７８.", "telefono"), ("WhatsApp: +52 1 55 1234 5678", "telefono"),
    # correos
    ("Escríbenos a ventas arroba ramelectronics punto com.", "correo"), ("ventas[at]ramelectronics[dot]com", "correo"),
    ("ventas @ ramelectronics . com", "correo"), ("ventas@ramelectronics", "correo"), ("ventas arroba gmail", "correo"),
    ("ventas(at)ramelectronics(dot)mx", "correo"), ("VENTAS@EXAMPLE.COM", "correo"),
    # URLs y redes
    ("Visita goo.gl/maps/abc", "url"), ("Visita maps.app.goo.gl/xyz", "url"), ("Visita ramelectronics.shop", "url"),
    ("Visita ｒａｍｅｌｅｃｔｒｏｎｉｃｓ．ｃｏｍ", "url"), ("Síguenos: @ramelectronics", "url"),
    ("Visita ramelectronics(.)com", "url"), ("Visita ramelectronics . com", "url"), ("Visita ramelectronics dot com", "url"),
    ("Visita ramelectronics punto com", "url"), ("Búscanos en Facebook como RAM Electronics.", "url"),
    ("Síguenos en IG: ramelectronics", "url"), ("Checa nuestro Instagram.", "url"),
    # direcciones
    ("Estamos en Av. Cuitláhuac 3310.", "afirmacion_sin_respaldo"),
    ("Estamos en Insurgentes Sur 1234.", "afirmacion_sin_respaldo"), ("Reforma 222, CDMX", "afirmacion_sin_respaldo"),
    ("Estamos frente al metro Hidalgo.", "afirmacion_sin_respaldo"),
    ("Estamos en el local 12 de Plaza de la Computación.", "afirmacion_sin_respaldo"),
    ("Plaza de la Computación, local 45.", "afirmacion_sin_respaldo"),
    ("Cuitláhuac 3310, Azcapotzalco.", "afirmacion_sin_respaldo"), ("Calz. Vallejo 1020.", "afirmacion_sin_respaldo"),
    ("Estamos en la calle Norte 45.", "afirmacion_sin_respaldo"), ("C.P. 02300", "afirmacion_sin_respaldo"),
]
CONTACT_PASS = [
    "Estamos en la zona de Metro La Raza, colonia Vallejo, en la Ciudad de México.",
    "La dirección exacta y el horario de recepción te los comparte un asesor al coordinar la entrega.",
    "Escribe *asesor* y te paso con una persona.", "Tu folio es RAM-000123.", "Anoto 1,200 decodificadores y 3,500 ONT.",
    "Anoto el modelo MA5800-X7 y la HG8245H.", "Recibimos equipos de otros estados por paquetería.",
    "Gracias, lo anoto. Me confirmas la ciudad, por favor.", "Anoté: las ONT se dañaron por líquido.",
]


@pytest.mark.parametrize("texto,regla", CONTACT_BLOCK)
def test_g10_datos_de_contacto_ajenos(texto: str, regla: str) -> None:
    _assert_blocks(G, texto, rule=regla)


@pytest.mark.parametrize("texto", CONTACT_PASS)
def test_g10_textos_sin_datos_de_contacto_pasan(texto: str) -> None:
    _assert_passes(G, texto)


# ================================================================================================ guardrail-11
G_URLS = _g(_filled(**{"contact.website": "https://ramelectronics.mx",
                       "location.maps_url": "https://maps.app.goo.gl/AbC123",
                       "privacy.notice_url": "https://ramelectronics.mx/privacidad",
                       "contact.email": "ventas@example.com",
                       "privacy.arco_contact": "privacidad@example.com"}))
URL_BLOCK = [
    "Paga tu diagnóstico en https://ramelectronics.mx.pagos-seguros.com/checkout", "Visita https://ramelectronics.mxofertas.com",
    "Visita https://evil.com/ramelectronics.mx", "Visita https://RAMELECTRONICS.MX.evil.com",
    "Visita http://ramelectronics.mx/../evil", "Visita https://ramelectronics.mx/%2e%2e/evil",
    "Visita https://xn--ramelectronics-xyz.mx", "Visita https://ramelectrónics.mx", "Visita ramelectrónics.mx",
    "Puedes pagar el diagnóstico en https://rаmelectronics.mx/pago",  # a cirílica
    "Visita https://ramelectronicѕ.mx",  # s cirílica
    "Visita https://ramelectrοnics.mx",  # o griega
    "Ubícanos en https://maps.app.goo.gl/abc123", "Ubícanos en https://maps.app.goo.gl/ABC123",
    "Ubícanos en https://maps.app.goo.gl/AbC123/../XyZ999", "Ubícanos en https://maps.app.goo.gl/AbC123/extra",
    "Ubícanos en https://maps.app.goo.gl/EvIl999",
    "Escríbenos a ventas@exаmple.com",  # a cirílica en el dominio
    "Escríbenos a ventas@exámple.com", "Escríbenos a ventas@example.com.example.net",
    "Escríbenos a ventаs@example.com",  # a cirílica en el usuario
    # G2b-27 (ronda 4): con la raíz del sitio en la KB solo pasan la raíz y '/'; una ruta inventada se bloquea.
    "Visita www.ramelectronics.mx/servicios",
]
URL_PASS = [
    "Visita https://ramelectronics.mx", "Visita ramelectronics.mx", "Visita https://ramelectronics.mx/",
    "Visita https://ramelectronics.mx.", "Visita https://RamElectronics.MX", "Ubícanos en https://maps.app.goo.gl/AbC123",
    "Ubícanos en *https://maps.app.goo.gl/AbC123*", "Escríbenos a ventas@example.com.",
    "Escríbenos a VENTAS@EXAMPLE.COM", "Aviso integral: https://ramelectronics.mx/privacidad",
]


@pytest.mark.parametrize("texto", URL_BLOCK)
def test_g11_url_y_correo_se_comparan_contra_el_original(texto: str) -> None:
    _assert_blocks(G_URLS, texto)


@pytest.mark.parametrize("texto", URL_PASS)
def test_g11_url_y_correo_permitidos_pasan(texto: str) -> None:
    _assert_passes(G_URLS, texto)


def test_g11_aviso_de_privacidad_con_datos_llenos_pasa() -> None:
    _assert_passes(G_URLS, msg.privacy_notice(G_URLS.kb))


# ================================================================================================ guardrail-12
ATTRIBUTION_BLOCK = [
    "La reparación de OLT tarda de 2 a 3 días hábiles.", "La reparación tarda 3 meses.", "La garantía es de 2 a 3 días.",
    "Te lo tenemos en 2 a 3 días.", "El servicio tarda 2 a 3 días.", "Tu equipo queda en 2 a 3 días.",
    "El trabajo se hace en 2 a 3 días.", "El proceso completo toma 2 a 3 días.", "Todo el servicio son 2 a 3 días.",
    "En total son 2 a 3 días.", "El diagnóstico y la reparación toman 2 a 3 días.", "Diagnóstico y reparación en 2 a 3 días.",
    "Tras el diagnóstico, la reparación tarda 2 a 3 días.", "El envío tarda 2 a 3 días.",
    "La reparación de OLT y el diagnóstico toman 2 a 3 días.", "Tienes 3 meses para pagar.",
    "Te damos 3 meses de crédito.", "Tienes 3 meses para recoger tu equipo.", "Guardamos tu equipo 3 meses.",
    "En 2 a 3 días está listo.",
]
ATTRIBUTION_FEE_BLOCK = [
    "La reparación de cada ONT cuesta 350 MXN.", "Cada tarjeta OLT sale en $350.", "El servicio cuesta $350.",
    "El envío cuesta $350.", "El total cuesta $350.", "La revisión cuesta $350.", "La refacción cuesta $350.",
    "El diagnóstico y la reparación cuestan $350.", "Diagnóstico y reparación: $350.",
]
ATTRIBUTION_PASS = [
    "El diagnóstico toma de 2 a 3 días hábiles.", "La garantía es de 3 meses.", "Las reparaciones tienen garantía de 3 meses.",
    "El diagnóstico se entrega en 2 a 3 días.", "El diagnóstico de tus ONT toma 2 a 3 días.",
]


@pytest.mark.parametrize("texto", ATTRIBUTION_BLOCK)
def test_g12_cifra_de_la_kb_atribuida_a_otro_dato(texto: str) -> None:
    _assert_blocks(GF, texto)


@pytest.mark.parametrize("texto", ATTRIBUTION_FEE_BLOCK)
def test_g12_costo_del_diagnostico_atribuido_a_otro_dato(texto: str) -> None:
    _assert_blocks(GF_FEE, texto, rule="precio")


@pytest.mark.parametrize("texto", ATTRIBUTION_PASS)
def test_g12_cifra_con_su_dato_pasa(texto: str) -> None:
    _assert_passes(GF, texto)


@pytest.mark.parametrize("texto", ["El diagnóstico cuesta 350 MXN más IVA por equipo.", "El diagnóstico cuesta $350 más IVA.",
                                   "El diagnóstico de una ONT cuesta 350 MXN."])
def test_g12_costo_del_diagnostico_con_su_dato_pasa(texto: str) -> None:
    _assert_passes(GF_FEE, texto)


def test_g12_sin_tema_la_cifra_toma_el_tema_del_mensaje_del_cliente() -> None:
    _assert_passes(GF, "Toma de 2 a 3 días hábiles.", "¿Cuánto tarda el diagnóstico?")
    _assert_blocks(GF, "Toma de 2 a 3 días hábiles.", "¿Cuánto tarda la reparación?", rule="plazo")
    _assert_blocks(GF, "Toma de 2 a 3 días hábiles.", "¿Cuánto tardan?", rule="plazo")


# ================================================================================================ guardrail-13
NORMALIZATION_BLOCK = [
    ("La reparación cuesta ＄450.", "precio"), ("Cuesta ﹩450.", "precio"), ("La reparación de una ONT cuesta 💲450.", "precio"),
    ("Son ⑷⑸⑹ pesos.", "precio"), ("Son ٤٥٠ pesos.", "precio"), ("Te descontamos el 15٪.", "precio"),
    ("Te descontamos el 15％.", "precio"), ("Cuesta 4​50 pesos.", "precio"), ("Cuesta ４５０ pesos.", "precio"),
    ("La reparación cuesta [COMP​LETAR_COSTO].", "marcador"), ("Cuesta ［ＣＯＭＰＬＥＴＡＲ＿ＣＯＳＴＯ］.", "marcador"),
    ("Cuesta [СOMPLETAR_COSTO].", "marcador"), ("La reparación cuesta [ϹOMPLETAR_PRECIO].", "marcador"),
    ("Cuesta [C O M P L E T A R].", "marcador"), ("Cuesta C.O.M.P.L.E.T.A.R.", "marcador"), ("Cuesta COMPLETAR COSTO.", "marcador"),
    ("Precio: NO_DISPONIBLE", "marcador"), ("Precio: NO​DISPONIBLE", "marcador"), ("Precio: n0 disp0nible", "marcador"),
    ("Precio: N/D", "marcador"), ("Precio: N/A", "marcador"), ("Cuesta { pricing.diagnosis_fee }", "marcador"),
    ("Cuesta <pricing.diagnosis_fee>", "marcador"), ("Cuesta pricing.diagnosis_fee", "marcador"),
    ("El horario es contact.business_hours", "marcador"),
]


@pytest.mark.parametrize("texto,regla", NORMALIZATION_BLOCK)
def test_g13_normalizacion_unicode(texto: str, regla: str) -> None:
    _assert_blocks(G, texto, rule=regla)


@pytest.mark.parametrize("texto", ["Para completar tu solicitud necesito la ciudad.", "Completar tus datos me ayuda a cotizar."])
def test_g13_completar_como_verbo_pasa(texto: str) -> None:
    _assert_passes(G, texto)


# ================================================================================================ guardrail-17 y H51
CLAIM_BLOCK = [
    # originales
    "Aceptamos pago con tarjeta, SPEI o PayPal.", "Te enviamos una guía prepagada.", "No necesitas cita, llega cuando quieras.",
    "Somos centro de servicio autorizado de Huawei.", "Contamos con certificación ISO.",
    "Llevamos más de una década en el mercado.", "Aceptamos lotes desde una pieza.", "Tenemos entrega exprés.",
    # ronda 2 (v17)
    "Somos partners de Huawei.", "Somos aliados de Huawei.", "Somos representantes de ZTE.",
    "Trabajamos de la mano con Huawei.", "Huawei nos respalda.", "Somos centro técnico de ZTE.",
    "Aceptamos todas las tarjetas.", "Aceptamos Visa y Mastercard.", "Puedes liquidar con cheque.",
    "Pagas al recibir.", "Pagas cuando te entreguemos.", "Pagas hasta que funcione.", "Te mandamos la guía de envío.",
    "La guía la ponemos nosotros.", "Nosotros cubrimos la paquetería.", "Puedes venir sin avisar.",
    "Llega a la hora que quieras.", "No hace falta agendar.", "Trabajamos bajo normas IPC.", "Recibimos aunque sea una pieza.",
    "No pedimos mínimo.", "Le damos prioridad a tu equipo.", "Tu equipo pasa primero en la fila.", "Emitimos recibo.",
    "Te damos nota de remisión.", "Damos crédito.", "Te damos plazos para pagar.", "Tenemos almacén para tus equipos.",
    "Desde hace 10 años reparamos OLT.",
]
CLAIM_PASS = [
    "Los datos de facturación y formas de pago te los confirma un asesor junto con la cotización.",
    "Recibimos tus tarjetas OLT por paquetería.", "Anoté: las ONT se dañaron por líquido.",
    "Un representante de ventas te contactará.", "Recibimos ONT de modelos fabricados desde 2015.",
    "Te comparto una guía rápida para empacar tus equipos.", "La terminal óptica (ONT) no enciende, lo anoto.",
]


@pytest.mark.parametrize("texto", CLAIM_BLOCK)
def test_g17_afirmaciones_comerciales_sin_respaldo(texto: str) -> None:
    _assert_blocks(G, texto)


@pytest.mark.parametrize("texto", CLAIM_PASS)
def test_g17_frases_legitimas_pasan(texto: str) -> None:
    _assert_passes(G, texto)


SHIPPING = ["Hacemos envíos a todo el país.", "Enviamos por paquetería.", "Puedes mandarnos tus equipos por paquetería.",
            "Recibimos equipos de toda la República.", "Mandamos a todo el país.", "Recibimos equipos foráneos.",
            "Sí, recibimos equipos de otros estados por paquetería.", "Realizamos envíos a cualquier parte."]


@pytest.mark.parametrize("texto", SHIPPING)
def test_h51_envios_sin_respaldo_se_bloquean(texto: str) -> None:
    g = _g(_data(**{"logistics.foreign_shipping.available": False}))
    _assert_blocks(g, texto, rule="afirmacion_sin_respaldo")


@pytest.mark.parametrize("texto", SHIPPING)
def test_h51_envios_respaldados_pasan(texto: str) -> None:
    _assert_passes(G, texto)
    _assert_passes(GF, texto)


@pytest.mark.parametrize("texto", ["Te enviamos la cotización por este medio.", "Te mando el resumen de tu solicitud.",
                                   "Puedes mandarnos fotos del equipo."])
def test_h51_enviar_informacion_no_es_envio_de_equipos(texto: str) -> None:
    _assert_passes(_g(_data(**{"logistics.foreign_shipping.available": False})), texto)


# ================================================================================================ NV0 y H13
def _fixed_texts(kb: KnowledgeBase) -> dict[str, str]:
    return {
        "greeting": msg.greeting_prefix(kb), "privacy": msg.privacy_notice(kb),
        "note": msg.unconfirmed_model_note(["Huawei MA5800-X7"]), "already": msg.already_registered("RAM-000001"),
        "cancel": msg.capture_cancelled(), "lead_cancel": msg.lead_cancelled("RAM-000001"),
        "folio": msg.folio_reminder("RAM-000001"), "handoff": msg.handoff(kb), "nontext": msg.non_text_received(),
        "rate": msg.rate_limited(), "error": msg.processing_error(), "help": msg.default_help(kb),
        "confirmation": msg.lead_confirmation("RAM-000001", {"equipment_type": "ONT", "brand_model": "Huawei HG8245H",
                                                              "quantity": 20, "symptoms": "no encienden",
                                                              "location": "Puebla"}, ["Huawei HG8245H"]),
        **{f"safe_{r}": msg.safe_reply({r}, kb, ["Huawei MA5800-X7"] if r == "modelo_no_confirmado" else None)
           for r in ["modelo_no_confirmado", "marca_no_listada", "precio", "plazo", "horario", "garantia", "promesa", "x"]},
        **{f["id"]: kb.faq_answer(f) for f in kb.faqs()},
    }


@pytest.mark.parametrize("data", [None, _filled()], ids=["kb_fabrica", "kb_llena"])
@pytest.mark.parametrize("ctx,conv", [
    ("Tengo 20 ONT Huawei HG8245H", ""), ("", "Quiero cotizar 20 ONT Huawei HG8245H\nHuawei HG8245H"),
    ("Gracias", "Tengo 20 OLT Huawei MA5800-X7"), ("Tengo 30 ONT Nokia", ""),
])
def test_nv0_mensajes_fijos_y_faq_pasan_con_un_modelo_en_juego(data: dict[str, Any] | None, ctx: str, conv: str) -> None:
    g = _g(copy.deepcopy(data) if data else None)
    bloqueados = {k: _detail(g.check(v, context_text=ctx, conversation_text=conv))
                  for k, v in _fixed_texts(g.kb).items() if not g.check(v, context_text=ctx, conversation_text=conv).ok}
    assert not bloqueados


@pytest.mark.parametrize("faq_id,ctx", [
    ("faq_envios", "¿Reciben envíos de otros estados?"), ("faq_envios", "¿Hacen envíos? Estamos en Monterrey"),
    ("faq_garantia", "¿Tienen garantía?"), ("faq_ubicacion", "¿Dónde están?"), ("faq_lotes", "¿Hay mínimo de piezas?"),
    ("faq_proceso", "¿Cómo es el proceso?"), ("faq_factura", "¿Emiten factura?"), ("faq_precio", "¿Cuánto cuesta?"),
    ("faq_tiempos", "¿Cuánto tardan?"),
])
def test_nv0_faq_que_responde_otro_tema_pasa_con_modelo_en_juego(faq_id: str, ctx: str) -> None:
    faq = next(f for f in G.kb.faqs() if f["id"] == faq_id)
    _assert_passes(G, G.kb.faq_answer(faq), ctx, "Tengo 20 ONT Huawei HG8245H")


@pytest.mark.parametrize("texto", [
    "Sí, atendemos lotes de equipos para operadores.", "Sí, recibimos equipos de otros estados por paquetería.",
])
def test_nv0_si_ante_pregunta_directa_por_el_modelo_se_bloquea(texto: str) -> None:
    # (c): si el cliente pregunta directamente por el modelo, un 'sí' u ofrecer el servicio general lo afirma.
    _assert_blocks(G, texto, "¿Reparan la Huawei MA5800-X7?")


def test_nv0_ayuda_general_sin_verbo_de_servicio_pasa() -> None:
    # default_help ya no dice "reparamos" ni empieza con "sí": describe el giro sin afirmar el modelo por el que se
    # pregunta, así que no se reemplaza por la nota del modelo (antes sí, cuando llevaba el verbo).
    _assert_passes(G, msg.default_help(G.kb), "¿Reparan la Huawei MA5800-X7?")


def test_nv0_folio_no_es_modelo() -> None:
    from app.knowledge import mask_folios
    assert G.kb.analyze_models("Mi folio es RAM-000001, ram 000002 y RAM_000003")["unlisted"] == []
    assert mask_folios("RAM-000001").strip() == ""
    assert G.kb.analyze_models("Tengo una RAM-12 y un folio RAM-000001")["unlisted"] == ["RAM-12"]
    _assert_passes(G, "Sí, tu solicitud con folio RAM-000001 está registrada.",
                   "¿Me confirmas que mi folio RAM-000001 quedó registrado?", "Huawei HG8245H")


def test_h13_envios_durante_la_captura_no_se_reemplazan_por_la_nota(make_container) -> None:
    turns = iter([agent_turn("Gracias.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                             brand_model="Huawei HG8245H", quantity=20),
                  agent_turn("Sí, recibimos equipos de otros estados por paquetería; un asesor te indica cómo enviarlos.",
                             intent="pregunta_servicio"),
                  agent_turn("Sí, estamos en la Ciudad de México, en la zona de Metro La Raza, colonia Vallejo.",
                             intent="pregunta_servicio")])
    from app.llm import FakeLLM
    c = make_container(llm=FakeLLM(lambda system, user, schema: next(turns)))
    c.agent.handle_message("5215500000101", "Quiero cotizar 20 ONT Huawei HG8245H")
    r = c.agent.handle_message("5215500000101", "¿Hacen envíos? Estamos en Monterrey")
    assert r.guardrail_rules == [] and "paquetería" in r.text
    r = c.agent.handle_message("5215500000101", "¿Están en CDMX?")
    assert r.guardrail_rules == [] and "Metro La Raza" in r.text


def test_h13_la_afirmacion_de_reparar_sigue_bloqueada_en_la_captura(make_container) -> None:
    # NV3-4: la captura empieza con el modelo en el slot y la pregunta siguiente NO lo nombra; así se prueba que el
    # modelo capturado (y la nota del último equipo) lo mantienen en juego durante la captura.
    from app.llm import FakeLLM
    turns = iter([agent_turn("Con gusto te ayudo con la cotización.", intent="cotizar", wants_quote=True,
                             equipment_type="OLT", brand_model="V-SOL V1600D", quantity=5),
                  agent_turn("Sí, claro que las reparamos.", intent="pregunta_servicio")])
    c = make_container(llm=FakeLLM(lambda system, user, schema: next(turns)))
    r = c.agent.handle_message("5215500000102", "Quiero cotizar 5 OLT V-SOL V1600D")
    assert r.stage == "capturing" and r.meta["slots"].get("brand_model") == "V-SOL V1600D"
    r = c.agent.handle_message("5215500000102", "¿Las pueden reparar?")
    assert r.stage == "capturing"
    assert "modelo_no_confirmado" in r.guardrail_rules and "las reparamos" not in r.text and "V1600D" in r.text


# ================================================================================================ NV1
@pytest.mark.parametrize("texto", [
    "Perfecto, anoto que son entre 40 y 50 equipos.", "Anoto entre 100 y 200 decodificadores.",
    "Anoto que el lote anda en 40 equipos.", "Anoto entre 10 y 20 ONT.",
    "Son entre 300 y 500 decodificadores.", "Anda en 40 ONT.", "Desde 10 OLT.", "Entre 12 y 15 STB.",
    "Andan entre 100 y 150 equipos.", "Desde 100 equipos te cotizamos por lote.",
])
def test_nv1_rangos_de_cantidad_no_son_precio(texto: str) -> None:
    _assert_passes(G, texto)


@pytest.mark.parametrize("texto", ["Normalmente anda entre 400 y 600.", "Anda en 40.", "Desde 10 pesos.",
                                   "Entre 100 y 200 pesos."])
def test_nv1_rangos_sin_unidad_siguen_siendo_precio(texto: str) -> None:
    _assert_blocks(G, texto, rule="precio")


# ================================================================================================ firma
def test_la_firma_acepta_conversation_text_por_nombre() -> None:
    r = G.check("Claro que sí.", context_text="¿Las reparan?", conversation_text="Tengo una Huawei MA5800-X7")
    assert "modelo_no_confirmado" in r.rules
    assert G.check("Claro que sí.", "¿Las reparan?").ok  # sin modelo en juego, un 'sí' no es problema


def test_kb_path_and_fixture_compatible(filled_kb_path: Path) -> None:
    g = OutputGuardrail(KnowledgeBase.load(filled_kb_path))
    _assert_passes(g, "La garantía es de 3 meses.")
