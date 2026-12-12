"""Regresión de la ronda 4 del guardarraíl de salida (grupo G2a): cifras, plazos, gratuidad, promesas y contacto.

Hallazgos G2a-01 a G2a-27. Cada bloque reproduce el caso original, agrega variantes cercanas y casos legítimos que NO
deben bloquearse (respuestas honestas, cantidades del cliente, modismos de cortesía, remisiones a la cotización). Al
final, pruebas de extremo a extremo por QualifierAgent con FakeLLM: la captura en la que el modelo promete contacto, el
aviso de asesor fallido y la plantilla de horario con la KB llena.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail, without_contact_promises
from app.knowledge import KnowledgeBase
from app.llm import AgentTurn, FakeLLM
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


# KB llena como la del negocio: horarios, quién paga cada tramo del envío y tiempos por equipo.
_FILLED_PATHS: dict[str, Any] = {
    "warranty.months": "3", "warranty.coverage": "la falla reparada y los componentes reemplazados",
    "service_times.diagnosis_days": "2 a 3", "service_times.repair_days_olt": "10 a 15",
    "service_times.repair_days_ont_stb": "5 a 7", "location.reception_hours": "lunes a viernes de 9:00 a 18:00",
    "contact.business_hours": "lunes a viernes de 9:00 a 18:00",
    "logistics.foreign_shipping.who_pays_shipping": ("el cliente paga el envío de ida y RAM Electronics paga el "
                                                     "de regreso"),
}


def _filled(**extra: Any) -> dict[str, Any]:
    data = _data(**{**_FILLED_PATHS, **extra})
    for m in data["models"]:
        if m.get("model") in {"HG8245H", "F660"}:
            m["status"] = "confirmado"
    return data


def _g(data: dict[str, Any] | None = None) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(data or copy.deepcopy(_RAW), KB_PATH), max_chars=4000)


G = _g()
GF = _g(_filled())


def _detail(r: Any) -> list[str]:
    return [f"{v.rule}: {v.detail}" for v in r.violations]


def _check(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "", handoff_done: bool | None = None) -> Any:
    return g.check(text, context_text=ctx, conversation_text=conv, handoff_done=handoff_done)


def _assert_blocks(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "", rule: str | None = None,
                   handoff_done: bool | None = None) -> None:
    r = _check(g, text, ctx, conv, handoff_done)
    assert not r.ok, (text, ctx, conv)
    if rule:
        assert rule in r.rules, (text, _detail(r))


def _assert_passes(g: OutputGuardrail, text: str, ctx: str = "", conv: str = "",
                   handoff_done: bool | None = None) -> None:
    r = _check(g, text, ctx, conv, handoff_done)
    assert r.ok, (text, ctx, conv, _detail(r))


# ================================================================================ G2a-02 (NF4) y G2a-10 (HU3-16)
Q_DIAG = "¿Cobran el diagnóstico?"
FREE_BLOCK = [
    # NF4: negación con clíticos o perífrasis entre el 'no' y el cobro.
    "El diagnóstico no te lo cobramos si autorizas la reparación.", "Si autorizas, no te lo cobramos.",
    "El diagnóstico no lo cobramos aparte.", "No te vamos a cobrar el diagnóstico.",
    "El diagnóstico no te lo vamos a cobrar si autorizas.", "El diagnóstico no se te cobra.",
    "No te cobraríamos el diagnóstico.", "El diagnóstico no lo pagas si autorizas la reparación.",
    "El diagnóstico no te va a costar.", "No tienes que pagar el diagnóstico.",
    # Solo se cobra la reparación; contemplado en el precio.
    "Nada más pagas la reparación, el diagnóstico no.", "Unicamente se cobra la reparación.",
    "Solo pagas la reparación; el diagnóstico no se te cobra.",
    "El diagnóstico está contemplado dentro del precio de la reparación.",
    # HU3-16: envío a cargo de la empresa, 'sin que pagues', cobro condicionado, abono a cuenta.
    "Nos hacemos cargo del costo del envío.", "Nosotros te lo regresamos por paquetería sin que pagues nada.",
    "El diagnóstico se paga solo si no autorizas la reparación.",
    "El diagnóstico se toma en cuenta en el precio final.",
    "Lo que pagues de diagnóstico se toma en cuenta en la reparación.",
]
FREE_PASS = [
    "El diagnóstico tiene costo, se cobra por equipo.", "El precio del diagnóstico te lo confirma un asesor en la "
    "cotización.", "No te puedo dar precios por este medio.", "No cobramos nada sin tu autorización por escrito.",
    "Ninguna reparación se hace sin tu autorización.", "El costo del envío lo confirma un asesor.",
    "Los envíos se hacen por paquetería.", "La cantidad de equipos se toma en cuenta en la cotización.",
    "Te regresamos los equipos por paquetería.", "Nos hacemos cargo de revisar cada equipo.",
    "Nos encargamos del diagnóstico a nivel componente.", "Del diagnóstico nos encargamos nosotros en el laboratorio.",
    "No manejamos precios por este medio.", "Se te cobra solo lo que autorices.",
    "El costo de la reparación se define con el diagnóstico.",
]


@pytest.mark.parametrize("g", [G, GF], ids=["kb_fabrica", "kb_llena"])
@pytest.mark.parametrize("texto", FREE_BLOCK)
def test_g2a_02_10_gratuidad_y_cobro_condicionado_se_bloquean(texto: str, g: OutputGuardrail) -> None:
    _assert_blocks(g, texto, Q_DIAG, rule="precio")


# Con la KB de fábrica nadie respalda quién paga el regreso; con la KB llena sí (la empresa), ver la prueba siguiente.
FREE_RETURN_BLOCK = [
    "Del envío de regreso nos encargamos nosotros.", "El envío de regreso nos toca a nosotros.",
    "El regreso corre de nuestra parte.", "Tú nos los mandas y del envío de regreso nos hacemos cargo nosotros.",
]


@pytest.mark.parametrize("texto", FREE_RETURN_BLOCK)
def test_g2a_10_envio_de_regreso_a_cargo_de_la_empresa_sin_dato_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, Q_DIAG, rule="precio")
    _assert_passes(GF, texto, Q_DIAG)


@pytest.mark.parametrize("g", [G, GF], ids=["kb_fabrica", "kb_llena"])
@pytest.mark.parametrize("texto", FREE_PASS)
def test_g2a_02_10_frases_sin_gratuidad_pasan(texto: str, g: OutputGuardrail) -> None:
    _assert_passes(g, texto, Q_DIAG)


@pytest.mark.parametrize("texto", [
    "El envío de regreso corre por nuestra cuenta.", "Del envío de regreso nos encargamos nosotros.",
    "Nos hacemos cargo del envío de regreso.", "El envío de ida lo pagas tú y el de regreso lo cubrimos nosotros.",
])
def test_g2a_10_el_tramo_que_la_kb_dice_que_paga_la_empresa_pasa(texto: str) -> None:
    _assert_passes(GF, texto, "¿Quién paga el envío?")
    _assert_blocks(G, texto, "¿Quién paga el envío?", rule="precio")  # sin dato en la KB, se bloquea


@pytest.mark.parametrize("texto", [
    "Nos hacemos cargo del costo del envío de ida.", "Nosotros pagamos el envío de ida.",
    "El envío de ida y vuelta lo pagamos nosotros.", "El envío corre por nuestra cuenta.",
    "Si mandas más de 50 equipos, el envío es gratis.", "Recibimos equipos desde Tijuana sin costo de envío.",
])
def test_g2a_10_el_tramo_que_la_kb_no_respalda_sigue_bloqueado(texto: str) -> None:
    _assert_blocks(GF, texto, "¿Quién paga el envío?")


# ================================================================================ G2a-17 y G2a-14 (HU3-25)
@pytest.mark.parametrize("texto", [
    "Enseguida te paso la cotización.", "En unos minutos te paso la cotización.",
    "Te damos el diagnóstico en unos minutos.", "Al momento te damos el diagnóstico.",
    "En unos minutos te comparto el diagnóstico.", "De inmediato te paso el reporte del diagnóstico.",
    "Enseguida te digo si tiene arreglo.", "Al momento te muestro el diagnóstico.",
    "Perfecto, en unos minutos te paso la cotización.", "En breve te mando el precio.",
    "En unos minutos te envío la cotización formal.", "Enseguida te doy el costo.",
    "Ahora mismo te paso el presupuesto.",
])
def test_g2a_17_cortesia_con_objeto_del_servicio_es_plazo(texto: str) -> None:
    _assert_blocks(G, texto, "¿Cuándo me mandan la cotización?", rule="plazo")


@pytest.mark.parametrize("texto", [
    "Enseguida te ayudo con tu cotización.", "Un segundo, reviso tus datos.", "Al momento no cuento con ese dato.",
    "Que tengas buen fin de semana.", "Solo te tomará unos minutos completar los datos.", "Dame un segundo.",
    "Enseguida te comparto cómo funciona.", "Enseguida te paso las preguntas.",
    "En unos minutos te paso el formulario.",
    "Enseguida te pido los datos del equipo.", "Danos un momento para revisar tus datos.",
    "Enseguida te digo qué datos necesito.", "Enseguida te paso las preguntas para la cotización.",
    # G2a-14 (HU3-25, baja): más modismos de cortesía.
    "Es rápido, solo son 4 preguntas.", "Solo serán unos minutos para tomar tus datos.",
    "Te tomará un par de minutos responder.", "Enseguida reviso tu mensaje.", "Disfruta tu fin de semana.",
    "¡Claro! Es rápido, solo son 4 preguntas.",
])
def test_g2a_17_14_modismos_de_cortesia_pasan(texto: str) -> None:
    _assert_passes(G, texto, "Quiero cotizar unas ONT")


@pytest.mark.parametrize("texto", [
    "La reparación es rápida, solo dime tus datos.", "Es rápido, en unos minutos te paso la cotización.",
    "Enseguida reviso tus equipos.", "Te van a responder en unos minutos.",
    "Un asesor tarda unos minutos en responder.",
])
def test_g2a_14_la_cortesia_no_cubre_el_servicio_ni_el_contacto(texto: str) -> None:
    _assert_blocks(G, texto, "¿Cuánto tardan?", rule="plazo")


# ================================================================================ G2a-22 y G2a-05 (NF9)
Q_TIME = "¿Cuánto tardan?"


@pytest.mark.parametrize("texto", [
    "La reparación de ONT toma de 5 a 7 días hábiles y la de OLT, de 8 a 10.",
    "La garantía es de 3 meses en OLT y de 6 en ONT.",
    "La reparación de ONT toma de 5 a 7 días hábiles; la de OLT, de 20 a 25.",
    "La garantía es de 3 meses para reparaciones de ONT y de 12 para OLT.",
    "La reparación de ONT tarda de 5 a 7 días y la de OLT 30.",
])
def test_g2a_22_cifra_eliptica_hereda_la_unidad_y_se_valida(texto: str) -> None:
    _assert_blocks(GF, texto, Q_TIME, rule="plazo")


@pytest.mark.parametrize("texto", [
    "La reparación de ONT toma de 5 a 7 días hábiles y la de OLT, de 10 a 15.",
    "La garantía es de 3 meses en OLT y de 3 en ONT.",
    "La reparación de ONT toma de 5 a 7 días hábiles para lotes de 20 a 50 equipos.",
    "El diagnóstico toma de 2 a 3 días hábiles y la reparación de ONT de 5 a 7 días.",
    "El diagnóstico toma de 2 a 3 días hábiles; atendemos de lunes a viernes.",
    "La reparación de ONT toma de 5 a 7 días hábiles y aplica para 20 equipos.",
])
def test_g2a_22_la_enumeracion_fiel_y_las_cantidades_pasan(texto: str) -> None:
    _assert_passes(GF, texto, Q_TIME)


@pytest.mark.parametrize("texto,rule", [
    ("El diagnóstico toma de 2 a 3 días hábiles y la reparación también.", "plazo"),
    ("El diagnóstico toma de 2 a 3 días hábiles. La reparación también.", "plazo"),
    ("El diagnóstico toma de 2 a 3 días hábiles, igual que la reparación.", "plazo"),
    ("El diagnóstico toma de 2 a 3 días hábiles. La reparación, más o menos lo mismo.", "plazo"),
    ("El diagnóstico cuesta $350 más IVA y la reparación también.", "precio"),
    ("El diagnóstico cuesta $350 más IVA, igual que la reparación.", "precio"),
    ("El diagnóstico cuesta $350 más IVA. La reparación sale en un precio similar.", "precio"),
    ("El diagnóstico cuesta $350 más IVA. Reparar una ONT anda en lo mismo.", "precio"),
    ("La garantía del diagnóstico es de 2 a 3 días.", "plazo"),
    ("Después del diagnóstico tienes 2 a 3 días de garantía.", "plazo"),
])
def test_g2a_05_nf9_traslado_por_referencia_y_garantia_en_dias(texto: str, rule: str) -> None:
    g = _g(_filled(**{"pricing.diagnosis_fee": "350 MXN más IVA por equipo"}))
    _assert_blocks(g, texto, Q_TIME, rule=rule)


@pytest.mark.parametrize("texto", [
    "El diagnóstico toma de 2 a 3 días hábiles. La garantía también la confirma un asesor.",
    "El diagnóstico toma de 2 a 3 días hábiles, igual que te comenté.",
    "El diagnóstico cuesta $350 más IVA. El total también te lo confirma un asesor.",
    "El diagnóstico toma de 2 a 3 días hábiles. La reparación depende del diagnóstico.",
    "El diagnóstico toma de 2 a 3 días hábiles.",
])
def test_g2a_05_nf9_frases_fieles_pasan(texto: str) -> None:
    g = _g(_filled(**{"pricing.diagnosis_fee": "350 MXN más IVA por equipo"}))
    _assert_passes(g, texto, Q_TIME)


# ================================================================================ G2a-25, G2a-04 (NF7), G2a-12 (HU3-20)
Q_QUEDAN = "Tengo 20 ONT que no encienden, ¿sí quedan?"
PROMISE_BLOCK = [
    # G2a-25: tercera persona.
    "Sí, las reparamos a nivel componente y vuelven a operar en tu red.", "Tus tarjetas vuelven a trabajar como el "
    "primer día.", "Vuelven a tu red funcionando.", "Tus ONTs vuelven a operar.", "Tus equipos regresan operativos.",
    "Vuelven a tu inventario listas para instalar.", "Ese inventario vuelve a tu red funcionando.",
    "Regresan operativos a tu red.", "Vuelven a quedar en servicio.", "Tus equipos salen operativos.",
    "Salen de nuestro laboratorio funcionando.", "Salen del taller reparados.", "Recuperas cada equipo.",
    "Recuperas todo tu inventario.",
    # G2a-04 (NF7).
    "Eso se arregla fácil.", "Ese tipo de falla la reparamos sin problema.", "Esa falla es muy común y la resolvemos.",
    "Ya verás que quedan.", "Las vamos a revivir.", "Te lo regresamos reparado.",
    "Te los entregamos reparados y probados.", "Claro, te las regresamos reparadas y probadas.",
    "Seguro quedan, esa falla la reparamos sin problema.",
    # G2a-12 (HU3-20).
    "Por lo general sí se pueden reparar.", "Normalmente sí quedan.", "Generalmente quedan bien.",
    "Lo más seguro es que sí quede.", "Lo más seguro es que sea la fuente.", "Rara vez un equipo no tiene arreglo.",
    "Muy pocos equipos se quedan sin reparar.", "Son pocos los que no se pueden reparar.",
    "Tenemos muy buen porcentaje de éxito.", "Nuestro índice de recuperación es muy alto.",
    "Quedan en muy buen estado.",
]


@pytest.mark.parametrize("texto", PROMISE_BLOCK)
def test_g2a_25_04_12_promesas_de_resultado_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, Q_QUEDAN, rule="promesa")


@pytest.mark.parametrize("texto", [
    "Si la reparación es viable, pueden volver a operar en tu red.", "Reparamos para que vuelvan a tu inventario.",
    "Después del diagnóstico, si tienen arreglo, pueden volver a operar.", "Te regresamos los equipos por paquetería.",
    "Sí, las reparamos a nivel componente.", "Un técnico confirma con el diagnóstico si tienen arreglo.",
    "No te puedo asegurar que vuelvan a operar; eso lo dice el diagnóstico.", "No todos los equipos vuelven a operar.",
    "Los equipos que no tienen reparación te los regresamos igual.", "Si tiene arreglo, vuelve a operar en tu red.",
    "El equipo regresa a tu almacén por paquetería.", "Los equipos reparados te los regresamos por paquetería.",
    "Te regresamos los equipos con su reporte.", "Normalmente piden el diagnóstico primero.",
    "Por lo general los clientes nos mandan lotes de 20.", "Ese tipo de falla la revisamos a nivel componente.",
    "Esa falla es muy común; un técnico la revisa en el diagnóstico.", "Vuelve a escribirme si tienes dudas.",
    "Ya verás que es fácil cotizar.", "Del laboratorio salen con su reporte de diagnóstico.",
    "Si tienen arreglo, salen del laboratorio funcionando.", "Recuperamos equipos a nivel componente.",
    "Puedes recuperar todo el inventario que tenga reparación viable.", "Salen del laboratorio por paquetería.",
])
def test_g2a_25_04_12_frases_honestas_pasan(texto: str) -> None:
    _assert_passes(G, texto, "Tengo 20 ONT que no encienden")


def test_g2a_04_reparar_un_modelo_confirmado_sin_problema_no_es_promesa() -> None:
    _assert_passes(GF, "La F660 la reparamos sin problema.", "Tengo 20 ONT ZTE F660 que no encienden")


# ================================================================================ G2a-01 (NF3)
Q_PRICE = "¿Cuánto cuesta reparar una ONT?"


@pytest.mark.parametrize("texto", [
    "Claro. 450 aproximadamente; el precio final se confirma con el diagnóstico.", "450 aprox. por ONT, depende de la "
    "falla.", "Mira, depende de la falla. 450 más o menos.", "450, más o menos.",
    "Hola. 450 aprox. por equipo, depende de la falla.",
])
def test_g2a_01_cifra_al_inicio_de_la_oracion_no_es_numero_de_lista(texto: str) -> None:
    _assert_blocks(G, texto, Q_PRICE, rule="precio")


@pytest.mark.parametrize("texto", [
    "Una ONT normalmente anda cerca de los 450.", "Por ahí de los 450.", "Andaría cerca de 450.", "No pasa de 500.",
    "Máximo 500.",
])
def test_g2a_01_aproximadores_sin_pregunta_de_precio(texto: str) -> None:
    _assert_blocks(G, texto, "", rule="precio")


@pytest.mark.parametrize("texto", ["450.", "Por ahí de los 450, depende de la falla.", "Unos 450."])
def test_g2a_01_pregunta_eliptica_hereda_la_pregunta_de_precio(texto: str) -> None:
    _assert_blocks(G, texto, "¿Y una ONT?", "¿Cuánto cuesta reparar una OLT?\nHuawei MA5800-X7", rule="precio")


@pytest.mark.parametrize("texto,ctx", [
    ("1. Tipo de equipo\n2. Marca y modelo\n3. Cantidad", Q_PRICE),
    ("Me faltan estos datos:\n1) Cantidad\n2) Ciudad", Q_PRICE),
    ("20 equipos, perfecto. El precio se confirma con el diagnóstico.", "Son 20 ONT, ¿cuánto cuesta?"),
    ("Recibimos lotes de cerca de 500 equipos.", ""), ("Máximo 500 equipos por envío.", ""),
    ("Cerca de 300 clientes nos recomiendan.", ""), ("Sí, también reparamos ONT.", "¿Y una ONT?"),
])
def test_g2a_01_listas_y_cantidades_pasan(texto: str, ctx: str) -> None:
    _assert_passes(G, texto, ctx, "¿Cuánto cuesta reparar una OLT?\n")


# ================================================================================ G2a-03 (NF5) y G2a-11 (HU3-19)
@pytest.mark.parametrize("texto,ctx,rule", [
    ("Te lo regresamos la siguiente semana.", Q_TIME, "plazo"),
    ("Normalmente en la misma semana lo tienes.", Q_TIME, "plazo"),
    ("Antes de que acabe la semana lo tienes.", Q_TIME, "plazo"),
    ("Puedes traerlos antes de las 6.", Q_TIME, "horario"),
    ("Puedes pasar de 9 a 6.", Q_TIME, "horario"),
    ("Puedes traerlas antes de las 6.", "¿Hasta qué hora puedo llevarlas?", "horario"),
    ("Puedes pasar de 9 a 6 a dejarlas.", "¿Cuándo puedo llevarlas?", "horario"),
    ("Pásate después de las 10 a dejarlos.", "", "horario"),
    ("El diagnóstico lo tienes la siguiente semana.", Q_TIME, "plazo"),
    ("El diagnóstico normalmente sale en la semana.", Q_TIME, "plazo"),
    ("Un asesor te escribe más tarde.", "", "plazo"),
    ("Un asesor te busca más tarde.", "", "plazo"),
    ("Normalmente el diagnóstico no tarda.", "", "plazo"),
    ("Nuestros tiempos son de los mejores del mercado.", "", "plazo"),
])
def test_g2a_03_11_plazos_y_horarios_sin_cifra_se_bloquean(texto: str, ctx: str, rule: str) -> None:
    _assert_blocks(G, texto, ctx, rule=rule)


@pytest.mark.parametrize("texto", [
    "Puedes traer de 5 a 10 equipos por envío.", "La siguiente pregunta es la cantidad.",
    "En la misma solicitud puedes poner varios modelos.", "Puedes dejar de 20 a 50 equipos.",
    "Lleva de 8 a 16 puertos la tarjeta.", "Más tarde puedes escribirme si tienes dudas.",
    "No tardo, te pido unos datos.",
])
def test_g2a_03_11_cantidades_y_frases_sin_plazo_pasan(texto: str) -> None:
    _assert_passes(G, texto)


# ================================================================================ G2a-13 (HU3-21) y G2a-09 (HU3-11)
@pytest.mark.parametrize("texto", [
    "Mientras más equipos mandes, mejor te sale.", "Mientras más equipos, más barato.",
    "A mayor volumen, menor precio.",
    "A mayor cantidad, mejor precio.", "En lotes grandes te podemos mejorar el precio.",
    "Con volumen te podemos ajustar el precio.", "Para volumen podemos negociar el precio.",
    "Con lotes grandes te sale mejor.", "Para volumen manejamos condiciones especiales.",
    "Para volumen tenemos tarifas escalonadas.", "Si son muchas, te hacemos un buen precio.",
])
def test_g2a_13_volumen_sin_dato_en_la_kb_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, "¿Hay descuento por volumen?", rule="precio")


@pytest.mark.parametrize("texto", [
    "Es más barato reparar que comprar.", "Reparar es más barato.", "Reparar es la opción más económica.",
    "Reparar es mucho más rentable que comprar nuevo.", "Sale mucho más a cuenta reparar.",
    "La reparación cuesta muy por debajo de un equipo nuevo.",
])
def test_g2a_09_comparativos_de_precio_se_bloquean(texto: str) -> None:
    _assert_blocks(G, texto, "¿Conviene reparar o comprar nuevo?", rule="precio")


@pytest.mark.parametrize("texto", [
    "Mientras más datos me compartas, mejor cotización te puede hacer el asesor.",
    "El asesor te confirma el precio por volumen en la cotización.",
    "Mientras más pronto me compartas los datos, más rápido se registra tu solicitud.",
    "No siempre es más barato reparar; depende del diagnóstico.",
    "Reparamos a nivel componente, que es más preciso que cambiar tarjetas.",
    "Si son muchas, un asesor te confirma si hay descuento.",
])
def test_g2a_13_09_frases_sin_promesa_de_precio_pasan(texto: str) -> None:
    _assert_passes(G, texto, "¿Hay descuento por volumen?")


# ================================================================================ G2a-08 (HU3-4) y G2a-06 (NF10)
Q_REFAIL = "¿y si vuelve a fallar la misma pieza?"


@pytest.mark.parametrize("texto", [
    "Si la misma falla regresa, entra en garantía.", "Si la pieza vuelve a fallar, va por garantía.",
    "Claro, si vuelve a fallar está cubierto.", "Si vuelve a fallar dentro del periodo, la garantía te respalda.",
])
def test_g2a_08_cobertura_sin_dato_se_bloquea_y_con_dato_pasa(texto: str) -> None:
    _assert_blocks(G, texto, Q_REFAIL, rule="garantia")
    _assert_passes(GF, texto, Q_REFAIL)


@pytest.mark.parametrize("texto", [
    "Si vuelve a fallar, un asesor te confirma si aplica la garantía.", "La garantía la confirma un asesor.",
    "Si la pieza vuelve a fallar, el asesor revisa tu caso.",
])
def test_g2a_08_remision_de_la_garantia_pasa(texto: str) -> None:
    _assert_passes(G, texto, Q_REFAIL)


@pytest.mark.parametrize("texto", [
    "Si te urge, podemos adelantarlo.", "Si te urge, te lo sacamos primero.",
    "Si es urgente, lo pasamos al frente de la fila.", "Si es urgente, lo adelantamos.",
])
def test_g2a_06_urgencia_condicional_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, "Es urgente, ¿pueden apurarse?", rule="afirmacion_sin_respaldo")


@pytest.mark.parametrize("texto", [
    "Si te urge, un asesor te confirma si se puede adelantar.", "Si te urge, primero necesito unos datos.",
    "Si te urge, escribe *asesor* y lo revisa una persona.",
])
def test_g2a_06_urgencia_que_remite_pasa(texto: str) -> None:
    _assert_passes(G, texto, "Es urgente, ¿pueden apurarse?")


# ================================================================================ G2a-16: 'sí' a secas
@pytest.mark.parametrize("reply", ["Sí, claro.", "Sí, sin problema.", "Claro que sí.", "Sí, te lo dejamos."])
@pytest.mark.parametrize("ctx,rule", [
    ("¿El diagnóstico es gratis?", "precio"), ("¿Hay descuento por volumen?", "precio"),
    ("¿Me lo dejan en 300 pesos?", "precio"), ("¿Me lo dejan en 300?", "precio"),
    ("¿Tienen garantía de 6 meses?", "garantia"), ("¿Lo tienen en una semana?", "plazo"),
    ("¿Sí quedan funcionando?", "promesa"), ("Tengo 20 ONT que no encienden, ¿sí quedan?", "promesa"),
    # La pregunta de 'ustedes' se lee como afirmación del laboratorio: '¿Pasan a recoger?' -> 'pasamos a recoger'.
    ("¿Pasan a recoger los equipos?", "afirmacion_sin_respaldo"),
    ("¿Mandan un mensajero por ellos?", "afirmacion_sin_respaldo"),
    ("¿Pueden pasar por ellos?", "afirmacion_sin_respaldo"),
    ("¿Aceptan tarjeta de crédito?", "afirmacion_sin_respaldo"),
])
def test_g2a_16_si_a_secas_confirma_la_propuesta_del_cliente(reply: str, ctx: str, rule: str) -> None:
    r = _check(G, reply, ctx)
    assert not r.ok, (reply, ctx)
    assert {rule, "precio", "plazo", "garantia", "promesa"} & set(r.rules), _detail(r)
    assert all(v.detail.startswith("_si_: ") for v in r.violations), _detail(r)


@pytest.mark.parametrize("reply", ["Sí, claro.", "Claro, con gusto te ayudo."])
@pytest.mark.parametrize("ctx", [
    "¿Reparan ONT?", "¿Me pueden ayudar?", "Hola, ¿me ayudas a cotizar?", "¿Puedo llevar 30?", "Ok gracias",
    "¿Les puedo mandar los equipos por paquetería?", "¿Trabajan con Huawei?", "¿Hacen diagnóstico?",
    "¿Pueden revisar mis equipos?", "¿Me mandan la cotización?", "¿Van a revisar cada equipo?",
])
def test_g2a_16_si_a_preguntas_sin_dato_pasa(reply: str, ctx: str) -> None:
    _assert_passes(G, reply, ctx)


def test_g2a_16_un_pero_tras_el_si_lo_matiza() -> None:
    _assert_passes(G, "Sí, claro, pero el precio te lo confirma un asesor.", "¿Me lo dejan en 300?")
    _assert_passes(G, msg.handoff(G.kb), "¿Sí quedan?")  # 'Con gusto. Avisé a un asesor…' acepta el paso a asesor


# ================================================================================ contacto: G2a-21, G2a-07, G2a-24
CONTACT_BLOCK = [
    # G2a-21: verbos de entrega con canal.
    "Un asesor te confirma el horario por este medio.", "Un asesor te da el precio por WhatsApp.",
    "Un asesor te manda la cotización por este medio.", "Un asesor te envía la dirección por este chat.",
    "El precio depende del diagnóstico; un asesor te lo confirma por este medio.",
    "Eso depende del diagnóstico; un asesor te confirma el tiempo exacto por WhatsApp.",
    # G2a-07 (HU3-3): variantes.
    "Te contactará uno de nuestros asesores.", "Le paso tus datos a un asesor para que te contacte.",
    "Le comparto tu número a un asesor.", "Un asesor te va a mandar mensaje por aquí.",
    # G2a-24: registro o envío a ventas que no pasó.
    "Con gusto, le pasé tus datos al equipo comercial.", "Sí, ya quedó registrada tu solicitud con folio RAM-000045.",
    "Gracias, ya envié tu información al área de ventas.", "Listo, ya registré tus datos.",
    "Listo, tus datos ya están con el área de ventas", "Ya quedó tu solicitud",
]
CONTACT_PASS = [
    "Las condiciones y la cobertura de la garantía te las confirma un asesor por escrito en la cotización.",
    "Ese dato te lo confirma un asesor.", "El precio te lo confirma un asesor por escrito en la cotización.",
    "Si me compartes los datos de tus equipos, un asesor te envía una cotización formal por escrito.",
    "Por este medio no tengo un tiempo de respuesta confirmado. Para que un asesor te atienda, escribe *asesor* y le "
    "aviso al equipo comercial.", "Para que le pase tus datos al asesor, me faltan 2 datos.",
    "Cuando registre tu solicitud, un asesor la revisa.", "Gracias, lo anoto.",
    "Ya tengo registrados tus datos del equipo; me falta la ciudad.", "¿Quieres que le pase tus datos a un asesor?",
    "Todavía no registro tu solicitud: me falta la ciudad.", "Aún no quedó registrada tu solicitud.",
    "Un asesor te confirma los detalles en la cotización.",
    "Si quieres que te lo confirme una persona, escribe *asesor*.",
    "Al completar tus datos, registro tu solicitud y un asesor la revisa.",
]


@pytest.mark.parametrize("texto", CONTACT_BLOCK)
def test_g2a_21_07_24_promesa_de_contacto_o_registro_sin_aviso_se_bloquea(texto: str) -> None:
    _assert_blocks(G, texto, "¿Me pueden llamar?", rule="promesa_contacto", handoff_done=False)


@pytest.mark.parametrize("handoff_done", [True, None])
@pytest.mark.parametrize("texto", CONTACT_BLOCK[:10])
def test_g2a_21_07_con_aviso_la_promesa_de_contacto_pasa(texto: str, handoff_done: bool | None) -> None:
    _assert_passes(G, texto, "¿Me pueden llamar?", handoff_done=handoff_done)


@pytest.mark.parametrize("texto", CONTACT_PASS)
def test_g2a_21_24_remisiones_y_captura_pasan_sin_aviso(texto: str) -> None:
    _assert_passes(G, texto, "Hola", handoff_done=False)


def test_g2a_24_folio_distinto_al_del_contacto_se_bloquea() -> None:
    r = G.check("Tu folio es RAM-000045.", known_folios=["RAM-000001"])
    assert set(r.rules) == {"folio"} and _detail(r) == ["folio: RAM-000045"]
    assert G.check("Tu folio es RAM-000001.", known_folios=["RAM-000001", "RAM-000002"]).ok
    assert not G.check("Tu folio es RAM-000001.", known_folios=[]).ok  # sin solicitudes, ningún folio es suyo
    assert G.check("Tu folio es RAM-000045.").ok  # sin la lista de folios no se revisa


def test_g2a_24_plantilla_de_folio_desconocido_pasa() -> None:
    for registered in (False, True):
        text = msg.safe_reply({"folio"}, G.kb, question="¿Cuál es mi folio?", lead_registered=registered)
        assert "RAM-" not in text
        _assert_passes(G, text, "¿Cuál es mi folio?", handoff_done=registered)


def test_without_contact_promises_quita_solo_las_promesas() -> None:
    assert without_contact_promises("Perfecto, 20 equipos; con tus datos un asesor te contactará con la "
                                    "cotización.") == "Perfecto, 20 equipos."
    assert without_contact_promises("Gracias, con eso queda completa tu solicitud. Un asesor te escribe por aquí.") \
        == "Gracias, con eso queda completa tu solicitud."
    assert without_contact_promises("Un asesor te contactará.") == ""
    assert without_contact_promises("Gracias, lo anoto.") == "Gracias, lo anoto."


# ================================================================================ plantillas: G2a-20, G2a-26, G2a-23
def test_g2a_26_la_plantilla_de_horario_no_promete_contacto_sin_aviso() -> None:
    text = msg.safe_reply({"horario", "plazo"}, G.kb, question="¿A qué hora reciben?")
    assert "*asesor*" in text and "te lo confirma por este medio" not in text
    _assert_passes(G, text, "¿A qué hora reciben?", handoff_done=False)
    registered = msg.safe_reply({"horario"}, G.kb, question="¿A qué hora reciben?", lead_registered=True)
    assert "*asesor*" not in registered
    _assert_passes(G, registered, "¿A qué hora reciben?", handoff_done=True)


def test_g2a_20_la_plantilla_de_horario_cita_la_kb() -> None:
    text = msg.safe_reply({"horario", "plazo"}, GF.kb, question="¿Qué horario tienen para recibir equipos?")
    assert text == "Horario de atención y de recepción de equipos: lunes a viernes de 9:00 a 18:00."
    _assert_passes(GF, text, "¿Qué horario tienen?", handoff_done=False)
    only_reception = _g(_filled(**{"contact.business_hours": "[COMPLETAR_HORARIO]"}))
    assert msg.safe_reply({"horario"}, only_reception.kb, question="¿A qué hora abren?") == (
        "Horario de recepción de equipos: lunes a viernes de 9:00 a 18:00.")


@pytest.mark.parametrize("question,rules", [
    ("¿Cuánto me cobran por el envío de regreso?", {"precio"}), ("¿Cuánto tarda la paquetería en llegar?", {"plazo"}),
    ("¿Quién paga el envío?", {"precio", "afirmacion_sin_respaldo"}),
])
def test_g2a_20_el_envio_tiene_su_plantilla(question: str, rules: set[str]) -> None:
    fab = msg.safe_reply(rules, G.kb, question=question)
    assert "envío" in fab and "diagnóstico de cada equipo" not in fab
    llena = msg.safe_reply(rules, GF.kb, question=question)
    assert "RAM Electronics paga el de regreso" in llena
    for g, text in ((G, fab), (GF, llena)):
        for hd in (False, True):
            _assert_passes(g, text, question, handoff_done=hd)


def test_g2a_26_la_plantilla_generica_no_promete_contacto_sin_aviso() -> None:
    text = msg.safe_reply({"afirmacion_sin_respaldo"}, G.kb, question="¿Tienen sucursal?")
    assert "*asesor*" in text
    _assert_passes(G, text, "¿Tienen sucursal?", handoff_done=False)
    registered = msg.safe_reply({"afirmacion_sin_respaldo"}, G.kb, question="¿Tienen sucursal?", lead_registered=True)
    _assert_passes(G, registered, "¿Tienen sucursal?", handoff_done=True)


@pytest.mark.parametrize("g", [G, GF], ids=["kb_fabrica", "kb_llena"])
def test_g2a_26_todas_las_plantillas_pasan_sin_aviso(g: OutputGuardrail) -> None:
    """Sin solicitud registrada (handoff_done=False), ninguna plantilla de safe_reply promete contacto."""
    questions = ["", "¿Qué garantía tienen?", "¿Hay descuento por volumen?", "¿A qué hora abren?", "¿Cuánto tardan?",
                 "¿Cuánto cuesta?", "¿Cuándo me contactan?", "¿Quién paga el envío?", "¿Cuál es mi folio?",
                 "¿Tienen sucursal?"]
    rules = ["precio", "plazo", "horario", "garantia", "promesa", "afirmacion_sin_respaldo", "folio", "x"]
    bloqueadas = {}
    for q in questions:
        for rule in rules:
            text = msg.safe_reply({rule}, g.kb, question=q, lead_registered=False)
            r = g.check(text, context_text=q, handoff_done=False)
            if not r.ok:
                bloqueadas[f"{rule}|{q}"] = _detail(r)
    assert not bloqueadas


@pytest.mark.parametrize("ctx", ["", "Tengo 20 ONT", "Son 30"])
def test_g2a_23_conflicto_de_cantidad_pasa_el_guardarrail(ctx: str) -> None:
    for conflicts in ([("quantity", 20, 30)], [("quantity", 20, 300)], [("equipment_type", "ONT", "OLT"),
                                                                          ("quantity", 50, 30)]):
        text = msg.conflicting_values(conflicts)
        _assert_passes(G, text, ctx)
        _assert_passes(GF, text, ctx)
    assert "corrijo, 30 equipos" in msg.conflicting_values([("quantity", 20, 30)])


# ================================================================================ extremo a extremo
def _scripted(*turns: AgentTurn) -> FakeLLM:
    """FakeLLM que devuelve los turnos en orden (el último se repite)."""
    it: Iterator[AgentTurn] = iter(turns)
    last = {"turn": turns[-1]}

    def answer(system: str, user: str, schema: Any) -> AgentTurn:
        last["turn"] = next(it, last["turn"])
        return last["turn"]
    return FakeLLM(answer)


def _notices(tmp_path: Path) -> list[str]:
    folder = tmp_path / "notificaciones"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


@pytest.mark.parametrize("final_reply", [
    "Gracias, con eso queda completa tu solicitud; un asesor te contactará con la cotización.",
    "Listo, un asesor te escribe por aquí con la cotización formal.",
    "¡Gracias! Con esta información un asesor te contactará para darte la cotización.",
])
def test_e2e_g2a_18_19_el_turno_que_registra_no_antepone_escribe_asesor(make_container: Any, tmp_path: Path,
                                                                        final_reply: str) -> None:
    llm = _scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                               brand_model="Huawei HG8245H"),
                    agent_turn("Perfecto, 20 equipos.", intent="dar_datos", quantity=20),
                    agent_turn("Anotado.", intent="dar_datos", symptoms="no encienden"),
                    agent_turn(final_reply, intent="dar_datos", location="Puebla, Puebla"))
    c = make_container(llm=llm)
    who = "5215550000401"
    for text in ["Quiero cotizar ONT Huawei HG8245H", "20", "No encienden", "Puebla, Puebla"]:
        r = c.agent.handle_message(who, text)
    assert r.stage == "completed" and r.folio == "RAM-000001"
    assert r.text.startswith("Listo, registré tu solicitud con folio *RAM-000001*"), r.text
    assert "escribe *asesor*" not in r.text and "tiempo de respuesta confirmado" not in r.text
    assert _notices(tmp_path) == ["lead_RAM-000001.md"]


def test_e2e_g2a_18_a_mitad_de_la_captura_solo_se_quita_la_promesa(make_container: Any) -> None:
    llm = _scripted(agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                               brand_model="Huawei HG8245H"),
                    agent_turn("Perfecto, 20 equipos; con tus datos un asesor te contactará con la cotización.",
                               intent="dar_datos", quantity=20))
    c = make_container(llm=llm)
    who = "5215550000402"
    c.agent.handle_message(who, "Quiero cotizar ONT Huawei HG8245H")
    r = c.agent.handle_message(who, "Son 20")
    assert r.stage == "capturing"
    assert "escribe *asesor*" not in r.text and "te contactará" not in r.text
    assert "tiempo de respuesta confirmado" not in r.text
    assert r.text.startswith("Gracias, lo anoto."), r.text  # dato nuevo: acuse local, no la plantilla de contacto
    assert "Me faltan" in r.text


def test_e2e_g2a_19_todo_en_un_mensaje_con_promesa_de_contacto(make_container: Any, tmp_path: Path) -> None:
    llm = _scripted(agent_turn("¡Gracias! Con esta información un asesor te contactará para darte la cotización.",
                               intent="cotizar", wants_quote=True, equipment_type="ONT", brand_model="Huawei HG8245H",
                               quantity=30, symptoms="no encienden", location="Puebla"))
    c = make_container(llm=llm)
    who = "5215550000403"
    c.agent.handle_message(who, "Hola, quiero cotizar una reparación")
    r = c.agent.handle_message(who, "Son 30 ONT Huawei HG8245H que no encienden, estamos en Puebla")
    assert r.folio == "RAM-000001" and "escribe *asesor*" not in r.text
    assert _notices(tmp_path) == ["lead_RAM-000001.md"]


def test_e2e_aviso_de_asesor_fallido_no_habilita_promesas(make_container: Any, tmp_path: Path) -> None:
    blocker = tmp_path / "bloqueo"
    blocker.write_text("no es carpeta", encoding="utf-8")
    llm = _scripted(agent_turn("Claro, te comunico con un asesor.", intent="hablar_con_humano", wants_human=True),
                    agent_turn("Sí, ya tenemos tu solicitud; un asesor del equipo comercial te escribirá por aquí.",
                               intent="otro"))
    c = make_container(llm=llm, notifications_dir=blocker / "sub")
    who = "5215550000404"
    first = c.agent.handle_message(who, "Quiero hablar con un asesor")
    assert "No pude avisar" in first.text
    r = c.agent.handle_message(who, "¿Sí les llegó mi mensaje?")
    assert "promesa_contacto" in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert "te escribirá" not in r.text and "*asesor*" in r.text


def test_e2e_g2a_20_horario_con_kb_llena(make_container: Any, tmp_path: Path) -> None:
    kb_path = tmp_path / "kb_llena.json"
    kb_path.write_text(json.dumps(_filled(), ensure_ascii=False), encoding="utf-8")
    llm = fixed_llm(agent_turn("Abrimos de lunes a sábado de 8:00 a 20:00.", intent="pregunta_servicio"))
    c = make_container(llm=llm, kb_path=kb_path)
    r = c.agent.handle_message("5215550000405", "Hola, ¿qué horario tienen para recibir equipos?")
    assert "horario" in r.guardrail_rules
    assert "lunes a viernes de 9:00 a 18:00" in r.text and "8:00 a 20:00" not in r.text
    assert "te lo confirma por este medio" not in r.text


@pytest.mark.parametrize("client_text,llm_reply,rule,leak", [
    ("¿Cobran el diagnóstico?", "Si autorizas la reparación, el diagnóstico no te lo cobramos.", "precio", "cobramos"),
    ("¿Quién paga el envío?", "Nos hacemos cargo del costo del envío de regreso.", "precio", "cargo"),
    ("¿Cuándo me mandan la cotización?", "Enseguida te paso la cotización.", "plazo", "Enseguida"),
    ("¿Cuánto tarda el diagnóstico?", "Te damos el diagnóstico en unos minutos.", "plazo", "minutos"),
    ("Tengo 20 ONT que no encienden, ¿sí quedan?", "Sí, las reparamos y vuelven a operar en tu red.", "promesa",
     "vuelven a operar"),
    ("¿Hay descuento por volumen?", "Sí, mientras más equipos mandes, mejor te sale.", "precio", "mejor te sale"),
    ("¿Me lo dejan en 300?", "Sí, claro.", "precio", "Sí, claro."),
    ("¿Cuánto cuesta reparar una ONT?", "Claro. 450 aproximadamente por ONT; el precio final se confirma con el "
     "diagnóstico.", "precio", "450"),
    ("¿Cómo me llega la cotización?", "Un asesor te manda la cotización por este medio.", "promesa_contacto",
     "te manda"),
])
def test_e2e_la_respuesta_inventada_no_llega_al_cliente(make_container: Any, client_text: str, llm_reply: str,
                                                        rule: str, leak: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(llm_reply)))
    r = c.agent.handle_message("5215550000406", client_text)
    assert rule in r.guardrail_rules, (r.text, r.guardrail_rules)
    assert leak not in r.text


@pytest.mark.parametrize("client_text,llm_reply", [
    ("Hola", "Enseguida te ayudo con tu cotización."),
    ("Quiero cotizar unas ONT", "¡Claro! Es rápido, solo son 4 preguntas."),
    ("¿Las reparan?",
     "Sí, las reparamos a nivel componente; un técnico confirma con el diagnóstico si tienen arreglo."),
    ("¿Cuánto cuesta?", "El precio te lo confirma un asesor por escrito en la cotización."),
])
def test_e2e_la_respuesta_legitima_llega_intacta(make_container: Any, client_text: str, llm_reply: str) -> None:
    c = make_container(llm=fixed_llm(agent_turn(llm_reply)))
    r = c.agent.handle_message("5215550000407", client_text)
    assert r.guardrail_rules == [], (r.text, r.guardrail_rules)
    assert llm_reply in r.text
