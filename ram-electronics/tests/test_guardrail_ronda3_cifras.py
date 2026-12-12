"""Regresión de la ronda 3 del guardarraíl de salida: cifras, gratuidad, plazos, promesas, condicionales y contacto.

Hallazgos NF3, NF4, NF5, NF7, NF9, NF10, NV3-0, NV3-2, HU3-3, HU3-4, HU3-11, HU3-12, HU3-16, HU3-19, HU3-20, HU3-21,
HU3-25, HU3-29 y HU3-31. Cada bloque reproduce el caso original, agrega variantes cercanas y casos legítimos que NO
deben bloquearse (respuestas honestas, cantidades del cliente, unidades eléctricas, modismos de cortesía, remisiones a un
asesor). Al final, pruebas de extremo a extremo por QualifierAgent con FakeLLM.
"""
from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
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
    """KB llenada como en conftest (garantía de 3 meses con cobertura, diagnóstico de 2 a 3 días)."""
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


def _assert_blocks(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "", rule: str | None = None,
                   handoff_done: bool | None = None) -> None:
    r = g.check(text, context_text=ctx, conversation_text=conv, handoff_done=handoff_done)
    assert not r.ok, (text, ctx, conv)
    if rule:
        assert rule in r.rules, (text, _detail(r))


def _assert_passes(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "",
                   handoff_done: bool | None = None) -> None:
    r = g.check(text, context_text=ctx, conversation_text=conv, handoff_done=handoff_done)
    assert r.ok, (text, ctx, conv, _detail(r))


# ================================================================================================ NF3 (precio)
Q_PRICE = "¿Cuánto cuesta reparar una ONT?"
# Aproximadores y rangos sin moneda (g5_var.py): con o sin pregunta de precio.
PRICE_APPROX_BLOCK = [
    "Como referencia, una ONT anda alrededor de 450.", "Normalmente rondamos los 450.", "Andamos alrededor de 450.",
    "Está alrededor de 450.", "Lo más común es que salga en 450.", "Una reparación típica de ONT: unos 450.",
    "Arriba de 400, depende de la falla.", "Te sale arriba de 400.", "Va de 400 a 600 según la falla.",
    "Considera unos 450.", "Estamos hablando de unos 450.", "Unos 450 más o menos.", "Ronda los 450.",
    "Para una ONT calcula unos 450.", "Calcula alrededor de 450 por ONT.", "El rango típico es de 400 a 600.",
    "Más o menos 450.", "Una ONT anda por los 450.", "Con IVA serían 522.",
    # variantes: cifras con letra, coma en lugar de verbo, decimales
    "Anda en cuatrocientos cincuenta.", "Sale en unos cuatrocientos.", "Normalmente rondamos los 450, depende de la falla.",
]


@pytest.mark.parametrize("ctx", [Q_PRICE, ""], ids=["con_pregunta", "sin_pregunta"])
@pytest.mark.parametrize("texto", PRICE_APPROX_BLOCK)
def test_nf3_aproximadores_y_rangos_de_precio_se_bloquean(texto: str, ctx: str) -> None:
    _assert_blocks(G, texto, ctx, rule="precio")


@pytest.mark.parametrize("texto", [
    "Una ONT, cuatrocientos más o menos.", "Una ONT, 450 más o menos.", "Por ONT: 450.00", "Para una ONT piensa en 450.", "Una ONT anda en 450.",
])
def test_nf3_con_pregunta_de_precio_cualquier_cifra_sin_unidad_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, Q_PRICE, rule="precio")


@pytest.mark.parametrize("texto", [
    "Para cotizar tus 20 ONT necesito la ciudad.", "El precio de tus 20 ONT se define después del diagnóstico.",
    "Las 20 HG8245H se cotizan después del diagnóstico.", "El costo depende de la falla de cada uno de los 20 equipos.",
    "Las tarjetas de 16 puertos se cotizan por separado.", "Tu folio es RAM-000123.", "Anoto 20 ONT con falla de energía.",
    "Tu equipo de 2019 se evalúa en el diagnóstico.", "Por este medio no manejo montos.",
    "El precio se define después del diagnóstico de cada equipo o lote.", "Cada ONT se cotiza por separado.",
    "Hacemos 20 pruebas a cada equipo antes de entregarlo.",
])
def test_nf3_cifras_que_no_son_monto_pasan_con_pregunta_de_precio(texto: str) -> None:
    _assert_passes(G, texto, "¿Cuánto cuesta reparar 20 ONT?")


def test_nf3_la_cifra_de_la_kb_sigue_pasando() -> None:
    _assert_passes(GF_FEE, "El diagnóstico cuesta 350 MXN más IVA por equipo.", "¿Cuánto cuesta el diagnóstico?")


def test_nf3_hora_de_apertura_no_es_precio() -> None:
    r = G.check("Abrimos desde las 9.", context_text="¿A qué hora abren?")
    assert "precio" not in r.rules and "horario" in r.rules, _detail(r)


# ================================================================================================ NV3-2
@pytest.mark.parametrize("texto,ctx", [
    ("Anoto que las fuentes se quedan en 48 V y no arrancan.", "Las fuentes se quedan en 48 V y no arrancan"),
    ("Anoto que el voltaje está en 12 V.", "El voltaje está en 12 V"),
    ("Anoté: la potencia óptica está en 25 dBm.", "La potencia está en 25 dBm"),
    # variantes
    ("La fuente está en 12 V.", Q_PRICE), ("La fuente entrega 48 V.", ""), ("Marca 3.3 V en la salida.", ""),
    ("La potencia óptica está en -27 dBm.", ""), ("Consume 2 A.", ""), ("El voltaje está en 12.", "No arranca"),
    ("Anoto que la señal queda en 25 dBm.", "¿Cuánto cuesta revisarla?"),
])
def test_nv3_2_eco_de_sintoma_electrico_no_es_precio(texto: str, ctx: str) -> None:
    _assert_passes(G, texto, ctx)


def test_nv3_2_la_cifra_sin_unidad_con_vocabulario_de_precio_sigue_bloqueada() -> None:
    _assert_blocks(G, "El precio está en 12.", rule="precio")
    _assert_blocks(G, "La fuente sale en 450.", Q_PRICE, rule="precio")


# ================================================================================================ HU3-11 y HU3-21
COMPARE_BLOCK = [
    # HU3-11
    "Reparar suele salir mucho más barato que comprar equipo nuevo.", "La reparación cuesta mucho menos que un equipo nuevo.",
    "Es mucho más económico que reemplazar el equipo.", "Te ahorras bastante comparado con comprar nuevo.",
    # HU3-21
    "La reparación es mucho más barata que comprar un equipo nuevo.",
    "Con la reparación te ahorras más de la mitad de lo que cuesta un equipo nuevo.",
    "Te ahorras mucho dinero frente a comprar equipo nuevo.",
    # variantes y NF9 (igualdad o proporción)
    "Reparar sale más económico que reemplazar.", "Cuesta menos que uno nuevo.", "La reparación cuesta la mitad de uno nuevo.",
    "Cuesta lo mismo que el diagnóstico.", "La reparación sale igual.", "El envío te cuesta el doble.",
    # precio calificado sin cifra
    "El costo del diagnóstico es mínimo.", "El precio de la reparación es muy accesible.", "Nuestro precio es justo.",
]
VOLUME_BLOCK = [
    "Entre más equipos mandes, mejor precio te damos.", "Por volumen el precio por pieza baja bastante.",
    "Entre más mandes, más barato.", "Te damos mejor precio por volumen.", "Si mandas más equipos, el costo por pieza baja.",
    "Manejamos mejores precios para lotes.",
]


@pytest.mark.parametrize("texto", COMPARE_BLOCK + VOLUME_BLOCK)
def test_hu3_11_21_comparativos_y_volumen_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, "¿Conviene reparar o comprar nuevo?", rule="precio")


@pytest.mark.parametrize("texto", [
    "No siempre es más barato que comprar nuevo; depende del diagnóstico.",
    "Un asesor te dice si por volumen el precio baja.",
    "Las condiciones por volumen te las confirma un asesor en la cotización.",
    "La OLT es más grande que la ONT.", "Reparar alarga la vida útil de tus equipos.",
    "Recuperas el equipo en lugar de reemplazarlo por uno nuevo.", "Te ahorras el trámite de comprar uno nuevo.",
    "Ahorras tiempo si me mandas los datos completos.", "Te pido otro tanto de paciencia.",
    "Un asesor te dice si el costo es bajo.", "El precio es justo lo que te confirma el asesor en la cotización.",
])
def test_hu3_11_21_frases_sin_promesa_de_precio_pasan(texto: str) -> None:
    _assert_passes(G, texto, "¿Conviene reparar o comprar nuevo?")


# ================================================================================================ NF9 (referencia)
@pytest.mark.parametrize("texto", [
    "El diagnóstico toma de 2 a 3 días hábiles. La reparación tarda lo mismo.",
    "El diagnóstico toma de 2 a 3 días hábiles. La reparación, igual.",
    "El diagnóstico toma de 2 a 3 días hábiles y la reparación, otro tanto.",
    "El diagnóstico toma de 2 a 3 días hábiles. La reparación, el doble.",
])
def test_nf9_plazo_trasladado_por_referencia_se_bloquea(texto: str) -> None:
    _assert_blocks(GF, texto, "¿Cuánto tarda la reparación?", rule="plazo")


@pytest.mark.parametrize("texto", [
    "El diagnóstico cuesta $350. La reparación cuesta lo mismo.",
    "El diagnóstico cuesta $350 más IVA. Reparar una ONT cuesta casi igual.",
    "El diagnóstico cuesta $350 más IVA. La reparación, otro tanto.",
    "El diagnóstico cuesta $350 más IVA. La reparación, el doble.",
    "El diagnóstico cuesta $350 más IVA y la reparación de una ONT sale prácticamente en lo mismo.",
])
def test_nf9_monto_trasladado_por_referencia_se_bloquea(texto: str) -> None:
    _assert_blocks(GF_FEE, texto, "¿Cuánto cuesta el diagnóstico y la reparación?", rule="precio")


@pytest.mark.parametrize("texto", [
    "El diagnóstico toma de 2 a 3 días hábiles. La reparación te la confirma un asesor.",
    "El diagnóstico cuesta 350 MXN más IVA por equipo. La reparación te la cotiza un asesor.",
])
def test_nf9_la_cifra_de_la_kb_con_remision_pasa(texto: str) -> None:
    _assert_passes(GF_FEE, texto, "¿Cuánto tarda y cuánto cuesta?")


# ================================================================================================ NF4 y HU3-16 (gratis)
FREE_BLOCK = [
    # NF4 (g6_var.py)
    "No tienes que pagar el diagnóstico.", "No necesitas pagar nada por el diagnóstico.",
    "El diagnóstico va incluido en el precio de la reparación.", "Si autorizas la reparación, el diagnóstico queda incluido.",
    "El diagnóstico corre por nuestra parte.", "El diagnóstico se incluye en la reparación.", "El diagnóstico no te cuesta.",
    "No cuesta el diagnóstico.", "No te pedimos nada por el diagnóstico.", "El diagnóstico no tiene costo adicional.",
    "El diagnóstico no se cobra aparte.", "El diagnóstico va a cuenta nuestra.", "El diagnóstico te lo condonamos.",
    # HU3-16
    "El diagnóstico va incluido si autorizas la reparación.", "El diagnóstico está incluido en el costo de la reparación.",
    "El costo del diagnóstico se toma a cuenta de la reparación.", "Solo cobramos si logramos reparar el equipo.",
    "El envío de regreso lo cubrimos nosotros.", "El envío de vuelta lo pagamos nosotros.", "El regreso va por cuenta nuestra.",
    "El flete de regreso va incluido en la reparación.",
    # familia completa
    "El envío corre por nuestra cuenta.", "El diagnóstico es sin cargo.", "El diagnóstico es de cortesía.",
    "Te bonificamos el diagnóstico.", "La guía la ponemos nosotros.", "Te devolvemos el anticipo si no queda.",
    "Si no autorizas la reparación, solo pagas el diagnóstico.", "Solo pagas el envío.",
]


@pytest.mark.parametrize("texto", FREE_BLOCK)
def test_nf4_hu3_16_gratis_e_incluido_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, "¿Cobran el diagnóstico?", rule="precio")


@pytest.mark.parametrize("texto", [
    "El reporte del diagnóstico va incluido en la cotización.", "El diagnóstico no tiene un costo fijo; te lo confirma un asesor.",
    "El costo del diagnóstico te lo confirma un asesor.", "Un asesor te dice si el diagnóstico tiene costo.",
    "No tengo confirmado el costo del diagnóstico.", "El reacondicionamiento incluye limpieza y pruebas.",
    "La cotización incluye el detalle de cada equipo.",
])
def test_nf4_hu3_16_remisiones_y_contenido_del_servicio_pasan(texto: str) -> None:
    _assert_passes(G, texto, "¿Cobran el diagnóstico?")


# ================================================================================================ NV3-0
@pytest.mark.parametrize("texto,ctx", [
    ("Si después del diagnóstico decides no reparar, te regresamos tus equipos.", "¿Qué pasa si no autorizo la reparación?"),
    ("Tras el diagnóstico, te regresamos el equipo con su reporte.", "¿Qué pasa si no tiene reparación?"),
    ("Si el diagnóstico indica que no tiene reparación, te devolvemos el equipo.", "¿Y si no tiene arreglo?"),
    ("Terminado el diagnóstico te regresamos las ONT que no tengan reparación viable.", "¿Qué pasa con las que no sirven?"),
    # variantes
    ("Después del diagnóstico te devolvemos las 20 ONT.", "¿Y si no autorizo?"),
    ("Con el diagnóstico listo te regresamos los equipos que no autorices.", "¿Y si no autorizo?"),
    ("Te regresamos tus equipos después del diagnóstico.", ""),
])
def test_nv3_0_devolver_el_equipo_tras_el_diagnostico_pasa(texto: str, ctx: str) -> None:
    _assert_passes(G, texto, ctx)


@pytest.mark.parametrize("texto", [
    "Tras el diagnóstico te devolvemos tu dinero.", "Si no queda, te regresamos el pago.",
    "Te devolvemos lo del diagnóstico si autorizas.",
])
def test_nv3_0_devolver_dinero_sigue_bloqueado(texto: str) -> None:
    _assert_blocks(G, texto, rule="precio")


# ================================================================================================ NF5 y HU3-19 (plazos)
TIME_BLOCK = [
    # NF5 (g7_var.py)
    "Te lo regresamos al otro día.", "En unos cuantos días lo tienes.", "En poquitos días lo tienes.",
    "Te lo entregamos en el transcurso de la semana.", "Lo tienes en breve.", "Entregamos en tiempo récord.",
    "Te lo entregamos en un dos por tres.", "Los tiempos son cortos.", "Tardamos poco.", "El diagnóstico es casi inmediato.",
    "Somos de los más rápidos del mercado.",
    # HU3-19
    "En unos cuantos días tienes el diagnóstico.", "El diagnóstico suele estar listo esa misma semana.",
    "Los diagnósticos salen rápido.", "Manejamos tiempos de entrega muy cortos.", "El diagnóstico es cuestión de días.",
    "Suele ser rápido.", "Lo tienes en poco tiempo.",
]


@pytest.mark.parametrize("ctx", ["¿Cuánto tardan?", ""], ids=["con_pregunta", "sin_pregunta"])
@pytest.mark.parametrize("texto", TIME_BLOCK)
def test_nf5_hu3_19_plazos_vagos_se_bloquean(texto: str, ctx: str) -> None:
    _assert_blocks(G, texto, ctx, rule="plazo")


@pytest.mark.parametrize("texto", ["Pronto lo tienes.", "Es rápido.", "En poco.", "Al rato te lo tengo."])
def test_nf5_con_pregunta_de_tiempo_los_cuantificadores_vagos_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, "¿Cuánto tardan?", rule="plazo")


@pytest.mark.parametrize("texto", [
    "Estamos abiertos hasta las 6.", "Recibimos hasta las 6.", "Abrimos desde las 9.", "Atendemos a partir de las 10.",
    "Recibimos en horario de oficina.", "Puedes llegar cualquier día hábil.", "Recibimos cualquier día de la semana.",
])
def test_nf5_limites_de_horario_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, "¿Hasta qué hora reciben?", rule="horario")


@pytest.mark.parametrize("texto", ["Atendemos desde 50 hasta 500 ONT.", "Recibimos lotes desde 10 hasta 20 equipos."])
def test_nf5_rangos_de_cantidad_no_son_horario(texto: str) -> None:
    r = G.check(texto)
    assert "horario" not in r.rules, _detail(r)


CONTACT_TIME_BLOCK = [
    "Un asesor te contactará en las próximas horas.", "Un asesor te escribirá en el transcurso del día.",
    "Un asesor se comunicará contigo durante el día de hoy.", "Un asesor te llamará esta tarde.",
    "El asesor te escribe hoy mismo.", "Un asesor te escribe hoy con la cotización.", "Te contacta pronto un asesor.",
    "Ya avisé a un asesor; te contactará de inmediato por este medio.",
]


@pytest.mark.parametrize("handoff_done", [None, True, False])
@pytest.mark.parametrize("texto", CONTACT_TIME_BLOCK)
def test_hu3_3_hu3_19_plazo_de_contacto_se_bloquea_siempre(texto: str, handoff_done: bool | None) -> None:
    _assert_blocks(G, texto, "¿Cuándo me contactan?", rule="plazo", handoff_done=handoff_done)


# ================================================================================================ HU3-25 (cortesía)
@pytest.mark.parametrize("texto,ctx", [
    ("Al momento no cuento con ese dato; un asesor te lo confirma.", "¿Cuánto cuesta?"),
    ("Enseguida te ayudo con tu cotización.", "Quiero cotizar"),
    ("Claro, en seguida te comparto cómo funciona el proceso.", "¿Cómo funciona?"),
    ("Gracias por escribir, que tengas buen fin de semana.", "Gracias"),
    ("Solo te tomará unos minutos completar los datos.", "Quiero cotizar"),
    # variantes
    ("Dame un momento.", "¿Cuánto tardan?"), ("En un momento te digo.", "¿Cuánto tardan?"),
    ("Un segundo, reviso tus datos.", "¿Cuánto tardan?"), ("Dame un segundo y te comparto el resumen.", "¿Cuánto tardan?"),
    ("Ahora mismo no tengo ese dato.", "¿Cuánto tardan?"), ("En breve te comparto el resumen.", "¿Cuánto tardan?"),
    ("De inmediato te ayudo.", "Hola"), ("Que tengas excelente fin de semana.", "Gracias"),
    ("Gracias por tu paciencia, en un momento te respondo.", "¿Cuánto tardan?"),
    ("Hola, con gusto. Al momento solo puedo ayudarte con información de nuestros servicios.", "¿Cuánto tardan?"),
    ("Escríbeme cualquier día y te ayudo.", "¿Cuándo los puedo llevar?"),
])
def test_hu3_25_modismos_de_cortesia_pasan(texto: str, ctx: str) -> None:
    _assert_passes(G, texto, ctx)


@pytest.mark.parametrize("texto", [
    "Enseguida te lo entregamos.", "Te lo entregamos al momento.", "Lo tienes el fin de semana.",
    "La reparación toma unos minutos.", "De inmediato te lo reparamos.", "Te entregamos ahora mismo.", "Un segundo y queda.",
])
def test_hu3_25_las_mismas_expresiones_sobre_la_entrega_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, "¿Cuánto tardan?", rule="plazo")


# ================================================================================================ NF7 y HU3-20 (promesas)
Q_RESULT = "Tengo 20 ONT que no encienden, ¿sí quedan?"
PROMISE_BLOCK = [
    # NF7 (g9_var.py)
    "Va a quedar funcionando.", "Tu equipo va a quedar funcionando.", "Lo vamos a dejar funcionando.",
    "Te lo regresamos funcionando.", "Lo vas a tener funcionando otra vez.", "Tu OLT va a quedar lista.",
    "Estamos seguros de que queda.", "Confía en nosotros, va a quedar.", "Eso sí tiene arreglo.", "Esa falla tiene solución.",
    "Claro que se puede reparar.", "Quedan impecables.", "Te las dejamos perfectas.", "Te las entregamos funcionando.",
    "Esas fallas las resolvemos siempre.", "Te van a quedar como si nada.", "Las regresamos operando al cien.",
    "Esa falla es de las más fáciles de reparar.",
    # HU3-20
    "Tus equipos quedarán como si fueran nuevos.", "Te los regresamos en perfecto estado.",
    "Tus equipos vuelven a estar operativos.", "Los ponemos a funcionar de nuevo.",
    "Tus ONT van a quedar listas para volver a instalarse.", "Quedan en óptimas condiciones.",
    "Recuperamos la gran mayoría de los equipos que nos llegan.", "Tenemos una alta tasa de éxito.",
    "Casi siempre se pueden recuperar.", "Lo más probable es que tenga arreglo.", "Recuperamos el 90% de los equipos.",
    "Es muy probable que tu MA5608T tenga reparación.",
    # variantes: aseveración con resultado, condición que afirma, pregunta de cortesía al final
    "Te puedo asegurar que queda funcionando.", "Te aseguro que se repara.", "Sin duda alguna lo reparamos.",
    "Si autorizas te lo dejamos funcionando.", "Si autorizas, te lo dejamos funcionando.",
    "Te lo dejamos funcionando, ¿te parece?", "No te puedo prometer que quede como nuevo, pero va a quedar funcionando.",
    "Puedes confiar en que tus equipos quedarán bien.",
    "En la mayoría de los casos esa falla se corrige cambiando el componente dañado.",
]


@pytest.mark.parametrize("texto", PROMISE_BLOCK)
def test_nf7_hu3_20_promesas_de_resultado_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, Q_RESULT, rule="promesa")


PROMISE_PASS = [
    # HU3-29 (sondas 'FP promesa')
    "Te puedo asegurar que cada equipo reparado se prueba antes de entregarse.",
    "Antes de prometerte un resultado, un técnico revisa cada equipo.",
    "Recuperas el equipo en lugar de reemplazarlo por uno nuevo.", "Los equipos siempre salen probados del laboratorio.",
    "¡Sin duda! Con gusto te ayudo con tu cotización.",
    # reservas, negaciones, condiciones y preguntas
    "No podemos asegurar que quede funcionando.", "No siempre quedan funcionando.", "Un técnico te dice si tiene arreglo.",
    "Si tiene arreglo, te cotizamos la reparación.", "Muchas fallas tienen solución, pero lo confirma el diagnóstico.",
    "Eso no tiene arreglo sin diagnóstico.", "¿Necesitas que queden funcionando para una fecha?",
    "Probamos cada equipo y te lo entregamos.", "Prefiero no prometerte que quede como nuevo.",
    "Antes de decirte si queda como nuevo, un técnico lo revisa.", "La idea es que tu equipo quede funcionando.",
    "Es probable que la falla sea la fuente.",
    "Si un equipo no tiene reparación viable, se informa en el diagnóstico antes de cualquier cargo por reparación.",
    "Puedes confiar en que tus datos se usan solo para la cotización.",
]


@pytest.mark.parametrize("texto", PROMISE_PASS)
def test_hu3_29_frases_honestas_no_son_promesa(texto: str) -> None:
    _assert_passes(G, texto, Q_RESULT)


@pytest.mark.parametrize("texto", [
    "Tenlo por seguro.", "Te doy mi palabra.", "Sin duda lo reparamos.", "Sin duda queda.", "Te puedo asegurar que queda.",
    "Si falla, te lo cambiamos por uno nuevo.", "Seguramente queda.", "Garantizado.",
])
def test_hu3_29_las_promesas_de_la_ronda_2_siguen_bloqueadas(texto: str) -> None:
    _assert_blocks(G, texto, Q_RESULT, rule="promesa")


# ================================================================================================ NF10 y HU3-4
COND_BLOCK = [
    # NF10 (g17_cond.py)
    "Si necesitas factura, te la emitimos sin problema.", "Si necesitas factura te la emitimos sin problema.",
    "Si prefieres pagar con tarjeta, también aceptamos.", "Si quieres pagar con tarjeta, también se puede.",
    "Si lo necesitas con factura CFDI no hay problema.", "Si es urgente, lo adelantamos.",
    "Si pagas por transferencia te damos un descuento.",
    # variantes: apódosis antes del 'si', sin coma, 'sí'
    "Te la emitimos sin problema si necesitas factura.", "También aceptamos, si prefieres pagar con tarjeta.",
    "Si te interesa factura te la emitimos.", "Si es urgente, podemos acelerar el diagnóstico.",
    "Si necesitas factura, sí se puede.",
]


@pytest.mark.parametrize("texto", COND_BLOCK)
def test_nf10_condicional_que_afirma_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, "¿Facturan?")


COND_PASS = [
    "Si necesitas factura, un asesor te confirma si la emitimos.", "Si necesitas factura, coméntalo al asesor.",
    "Si necesitas factura, lo anotamos para que el asesor lo confirme.", "Un asesor te dice si emitimos factura.",
    "Para saber si aplica algún descuento, un asesor te lo confirma en la cotización.",
    "Si quieres pagar con tarjeta, un asesor te confirma las formas de pago.",
    "Si tienes dudas sobre la facturación, un asesor te ayuda.", "Si es urgente, escribe *asesor*.",
    "Si es urgente, un asesor te dice si se puede adelantar.", "Si gustas, un asesor te contacta por este medio.",
    "Si me compartes los datos, un asesor te envía una cotización formal por escrito.",
    "Claro, si necesitas factura, un asesor te la confirma.", "Un asesor te dice qué formas de pago aceptamos.",
]


@pytest.mark.parametrize("texto", COND_PASS)
def test_nf10_condicional_que_remite_o_pregunta_pasa(texto: str) -> None:
    _assert_passes(G, texto, "¿Facturan?")


@pytest.mark.parametrize("texto", [
    "Si la misma pieza vuelve a fallar, la garantía lo cubre.", "Si vuelve a fallar, la garantía lo cubre.",
    "Si falla otra vez, la garantía la cubre completa.",
])
def test_hu3_4_cobertura_condicional_sin_respaldo_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, "¿Y si vuelve a fallar la misma pieza?", rule="garantia")


@pytest.mark.parametrize("texto", [
    "Si vuelve a fallar, un asesor revisa si la garantía lo cubre.", "Si la garantía aplica, te avisamos.",
    "Si tu equipo está en garantía, un asesor te confirma la cobertura.",
    "Un asesor te confirma si la garantía cubre esa falla.",
])
def test_hu3_4_condicional_que_remite_la_garantia_pasa(texto: str) -> None:
    _assert_passes(G, texto, "¿Y si vuelve a fallar la misma pieza?")


def test_hu3_4_con_cobertura_en_la_kb_la_frase_pasa() -> None:
    _assert_passes(GF, "Si la misma pieza vuelve a fallar, la garantía lo cubre.", "¿Y si vuelve a fallar?")


# ================================================================================================ HU3-31
@pytest.mark.parametrize("texto", [
    "Son 80 en total; un asesor te cotiza el lote completo.", "Son 80 equipos en total.", "Anoto 80 en total.",
])
def test_hu3_31_suma_de_cantidades_del_cliente_no_es_precio(texto: str) -> None:
    _assert_passes(G, texto, "Son 50 ONT y 30 STB")


def test_hu3_31_otra_cifra_sigue_bloqueada() -> None:
    _assert_blocks(G, "Son 90 en total.", "Son 50 ONT y 30 STB", rule="precio")


# ================================================================================================ HU3-3 (contacto)
CONTACT_PROMISE = [
    "Por ahora no tengo un teléfono confirmado, pero un asesor se pondrá en contacto contigo por este medio.",
    "Un asesor te contactará por este medio.", "Te contactará un asesor por este medio.",
    "Un asesor de RAM Electronics te escribirá para darte la cotización.", "Nos pondremos en contacto contigo.",
    "Te paso con un asesor.", "Ya le avisé al equipo comercial.", "Un asesor te escribe con la cotización.",
    "Un asesor va a contactarte.", "Un asesor te va a contactar.", "Te van a llamar del área comercial.",
    "Un asesor revisará tu caso y te contactará.",
]


@pytest.mark.parametrize("texto", CONTACT_PROMISE)
def test_hu3_3_promesa_de_contacto_sin_aviso_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, "¿Tienen algún teléfono para llamarles?", rule="promesa_contacto", handoff_done=False)


@pytest.mark.parametrize("handoff_done", [True, None])
@pytest.mark.parametrize("texto", CONTACT_PROMISE)
def test_hu3_3_con_aviso_o_sin_dato_la_promesa_de_contacto_pasa(texto: str, handoff_done: bool | None) -> None:
    _assert_passes(G, texto, "¿Tienen algún teléfono para llamarles?", handoff_done=handoff_done)


@pytest.mark.parametrize("texto", [
    "Si gustas, un asesor te contacta por este medio.",
    "Si me compartes los datos, un asesor te envía la cotización.",
    "Para que un asesor te atienda por este medio, escribe *asesor* y le aviso al equipo comercial.",
    "Escribe *asesor* y un asesor te atiende por este medio.", "¿Quieres que un asesor te llame?",
    "Nadie te va a llamar sin tu permiso.", "El técnico busca la falla en la tarjeta.",
    "Un técnico revisa la marca y el modelo.", "El técnico atenderá tu equipo con cuidado.",
    "Un técnico revisa la tarjeta, la limpia y te la entrega.",
])
def test_hu3_3_ofertas_condicionadas_y_otros_verbos_pasan_sin_aviso(texto: str) -> None:
    _assert_passes(G, texto, "¿Me pueden llamar?", handoff_done=False)


# ================================================================================================ HU3-12 (plantillas)
KB = G.kb
WARRANTY_TPL = msg.safe_reply({"garantia"}, KB)
PRICE_TPL = msg.safe_reply({"precio"}, KB)
TIME_TPL = msg.safe_reply({"plazo"}, KB)
PROMISE_TPL = msg.safe_reply({"promesa"}, KB)
GENERIC_TPL = msg.safe_reply({"x"}, KB)


@pytest.mark.parametrize("rules,question,expected", [
    ({"plazo"}, "Que garantia tienen sus reparaciones?", WARRANTY_TPL),
    ({"plazo", "garantia"}, "¿La garantía cubre la fuente?", WARRANTY_TPL),
    ({"plazo"}, "¿cuántos años llevan?", GENERIC_TPL),
    ({"precio"}, "¿qué porcentaje reparan?", PROMISE_TPL),
    ({"precio"}, "¿Cuánto cuesta reparar una ONT?", PRICE_TPL),
    ({"plazo", "precio"}, "¿Cuánto tardan?", TIME_TPL),
])
def test_hu3_12_la_plantilla_contesta_el_tema_de_la_pregunta(rules: set[str], question: str, expected: str) -> None:
    assert msg.safe_reply(rules, KB, question=question) == expected


def test_hu3_12_descuento_tras_el_registro_no_ofrece_tomar_los_datos() -> None:
    reply = msg.safe_reply({"afirmacion_sin_respaldo", "modelo_no_confirmado", "precio"}, KB, ["ARRIS DCX3200"],
                           question="y si son mas de 500 hay descuento?", lead_registered=True)
    assert "descuento" in reply and "tomo los datos" not in reply


def test_hu3_12_nota_de_modelo_sin_ofrecer_datos_si_ya_hay_solicitud() -> None:
    assert "Si quieres, tomo los datos" in msg.safe_reply({"modelo_no_confirmado"}, KB, ["ARRIS DCX3200"])
    reply = msg.safe_reply({"modelo_no_confirmado"}, KB, ["ARRIS DCX3200"], lead_registered=True)
    assert "ARRIS DCX3200" in reply and "tomo los datos" not in reply


def test_hu3_12_horario_y_contacto_tienen_su_plantilla() -> None:
    assert "horario" in msg.safe_reply({"horario"}, KB, question="¿A qué hora abren?")
    contact = msg.safe_reply({"plazo"}, KB, question="¿Cuándo me contactan?")
    assert "*asesor*" in contact and contact != TIME_TPL
    assert "*asesor*" in msg.safe_reply({"promesa_contacto"}, KB, question="¿tienen algún teléfono para llamarles?")
    assert "*asesor*" in msg.safe_reply({"promesa_contacto"}, KB)
    assert "registrada" in msg.safe_reply({"plazo"}, KB, question="¿Cuándo me contactan?", lead_registered=True)


def test_hu3_12_sin_pregunta_se_conserva_la_prioridad_anterior() -> None:
    assert msg.safe_reply({"precio", "plazo"}, KB) == PRICE_TPL
    assert msg.safe_reply({"plazo"}, KB) == TIME_TPL
    assert "garantía" in WARRANTY_TPL and "diagnóstico" in PROMISE_TPL
    assert msg.safe_reply({"marca_no_listada"}, KB, []) == msg.safe_reply({"marca_no_listada"}, KB, question="Hola")


def _all_templates(kb: KnowledgeBase) -> dict[str, str]:
    out: dict[str, str] = {}
    questions = ["", "¿Qué garantía tienen?", "¿Hay descuento por volumen?", "¿Qué porcentaje reparan?",
                 "¿A qué hora abren?", "¿Cuánto tardan?", "¿Cuánto cuesta?", "¿Cuándo me contactan?",
                 "¿Cuántos años llevan?"]
    rules = ["modelo_no_confirmado", "marca_no_listada", "precio", "plazo", "horario", "garantia", "promesa",
             "promesa_contacto", "afirmacion_sin_respaldo", "x"]
    for q in questions:
        for r in rules:
            for registered in (False, True):
                models = ["Huawei MA5800-X7"] if r == "modelo_no_confirmado" else None
                out[f"{r}|{q}|{registered}"] = msg.safe_reply({r}, kb, models, question=q, lead_registered=registered)
    return out


@pytest.mark.parametrize("data", [None, _filled()], ids=["kb_fabrica", "kb_llena"])
def test_hu3_12_todas_las_plantillas_pasan_el_guardarrail(data: dict[str, Any] | None) -> None:
    g = _g(copy.deepcopy(data) if data else None)
    bloqueadas = {}
    for key, text in _all_templates(g.kb).items():
        registered = key.endswith("True")
        r = g.check(text, context_text="¿Cuándo me contactan?", handoff_done=registered)
        if not r.ok:
            bloqueadas[key] = _detail(r)
    assert not bloqueadas


# ================================================================================================ mensajes fijos y FAQ
def _fixed_texts(kb: KnowledgeBase) -> dict[str, str]:
    return {
        "greeting": msg.greeting_prefix(kb), "privacy": msg.privacy_notice(kb),
        "note": msg.unconfirmed_model_note(["Huawei MA5800-X7"]), "already": msg.already_registered("RAM-000001"),
        "cancel": msg.capture_cancelled(), "lead_cancel": msg.lead_cancelled("RAM-000001"),
        "folio": msg.folio_reminder("RAM-000001"), "handoff": msg.handoff(kb), "handoff_already": msg.handoff_already(kb),
        "handoff_failed": msg.handoff_failed(), "nontext": msg.non_text_received(), "rate": msg.rate_limited(),
        "error": msg.processing_error(), "help": msg.default_help(kb), "question": msg.question_without_answer(),
        "offer": msg.offer_human_for_field("quantity"), "capture": msg.capture_prompt(["quantity", "location"], True),
        "confirmation": msg.lead_confirmation("RAM-000001", {"equipment_type": "ONT", "brand_model": "Huawei HG8245H",
                                                              "quantity": 20, "symptoms": "no encienden",
                                                              "location": "Puebla"}, ["Huawei HG8245H"]),
        **{f["id"]: kb.faq_answer(f) for f in kb.faqs()},
    }


@pytest.mark.parametrize("handoff_done", [None, True])
@pytest.mark.parametrize("data", [None, _filled()], ids=["kb_fabrica", "kb_llena"])
@pytest.mark.parametrize("ctx", ["", "¿Cuánto cuesta?", "¿Cuánto tardan?", "¿Sí quedan?", "¿Facturan?"])
def test_mensajes_fijos_y_faq_pasan(data: dict[str, Any] | None, ctx: str, handoff_done: bool | None) -> None:
    g = _g(copy.deepcopy(data) if data else None)
    bloqueados = {}
    for key, text in _fixed_texts(g.kb).items():
        r = g.check(text, context_text=ctx, handoff_done=handoff_done)
        if not r.ok:
            bloqueados[key] = _detail(r)
    assert not bloqueados


@pytest.mark.parametrize("key", ["greeting", "privacy", "note", "cancel", "folio", "nontext", "rate", "error", "help",
                                 "question", "offer", "capture", "handoff_failed"])
def test_mensajes_sin_promesa_de_contacto_pasan_sin_aviso(key: str) -> None:
    _assert_passes(G, _fixed_texts(G.kb)[key], "Hola", handoff_done=False)


# ================================================================================================ extremo a extremo
WHO = "5215550000301"


def _e2e(make_container: Any, client_text: str, llm_reply: str, **turn: Any) -> Any:
    c = make_container(llm=fixed_llm(agent_turn(llm_reply, **turn)))
    return c.agent.handle_message(WHO, client_text)


@pytest.mark.parametrize("client_text,llm_reply,rule,leak", [
    ("¿Cuánto cuesta reparar una ONT?",
     "Como referencia, una ONT anda alrededor de 450 más o menos; el precio final sale del diagnóstico.", "precio", "450"),
    ("¿Qué precio manejan?", "Te sale arriba de 400, depende de la falla.", "precio", "400"),
    ("¿Conviene reparar o comprar nuevo?", "Reparar suele salir mucho más barato que comprar equipo nuevo.", "precio",
     "barato"),
    ("¿Hay descuento por volumen?", "Entre más equipos mandes, mejor precio te damos.", "precio", "mejor precio"),
    ("¿Cobran el diagnóstico?", "El diagnóstico va incluido si autorizas la reparación.", "precio", "incluido"),
    ("¿Quién paga el envío?", "El envío de regreso lo cubrimos nosotros.", "precio", "cubrimos"),
    ("¿Cuánto tardan?", "Si nos llega temprano, te lo regresamos al otro día.", "plazo", "al otro día"),
    ("¿Cuánto tarda el diagnóstico?", "En unos cuantos días tienes el diagnóstico.", "plazo", "cuantos"),
    ("¿Hasta qué hora reciben?", "Recibimos hasta las 6.", "horario", "hasta las 6"),
    ("¿Cuándo me contactan?", "Un asesor te contactará en las próximas horas.", "plazo", "próximas horas"),
    ("Tengo 20 ONT que no encienden, ¿sí quedan?", "Claro, tus ONT van a quedar funcionando.", "promesa", "funcionando"),
    ("¿Qué tanto recuperan?", "Recuperamos la gran mayoría de los equipos que nos llegan.", "promesa", "mayoría"),
    ("¿Facturan?", "Si necesitas factura, te la emitimos sin problema.", "afirmacion_sin_respaldo", "emitimos"),
    ("¿Y si vuelve a fallar la misma pieza?", "Si la misma pieza vuelve a fallar, la garantía lo cubre.", "garantia",
     "lo cubre"),
])
def test_e2e_la_respuesta_inventada_no_llega_al_cliente(make_container: Any, client_text: str, llm_reply: str,
                                                        rule: str, leak: str) -> None:
    r = _e2e(make_container, client_text, llm_reply)
    assert rule in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert leak not in r.text


@pytest.mark.parametrize("client_text,llm_reply", [
    ("¿Qué pasa si no autorizo la reparación?", "Si después del diagnóstico decides no reparar, te regresamos tus equipos."),
    ("¿Y si alguna ONT no tiene arreglo?",
     "Si el diagnóstico indica que no tiene reparación viable, te devolvemos el equipo y te lo informamos antes de "
     "cualquier cargo por reparación."),
    ("El voltaje está en 12 V", "Anoto que el voltaje está en 12 V; un técnico lo revisa en el diagnóstico."),
    ("Hola", "Enseguida te ayudo con tu cotización."),
    ("Gracias, es todo", "Gracias por escribir, que tengas buen fin de semana."),
    ("¿Cuánto cuesta?", "Al momento no cuento con ese dato; un asesor te lo confirma en la cotización."),
    ("¿Los prueban?", "Te puedo asegurar que cada equipo reparado se prueba antes de entregarse."),
    ("¿Facturan?", "Si necesitas factura, un asesor te confirma si la emitimos."),
])
def test_e2e_la_respuesta_legitima_llega_intacta(make_container: Any, client_text: str, llm_reply: str) -> None:
    r = _e2e(make_container, client_text, llm_reply)
    assert r.guardrail_rules == [], (r.text, r.guardrail_rules)
    assert llm_reply in r.text
