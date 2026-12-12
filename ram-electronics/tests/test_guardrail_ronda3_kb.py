"""Ronda 3: las afirmaciones sobre datos del negocio deben COINCIDIR con la KB, no solo existir en ella.

Datos del negocio: envíos, recolección, garantía, horario, ubicación y zona, redes sociales, formas de pago, factura,
citas y lote mínimo. Una KB LLENA (sin ningún [COMPLETAR_]) no debe romper las respuestas legítimas: las FAQ que genera
la propia KB, los mensajes fijos y las paráfrasis fieles pasan con la KB de fábrica y con las KB llenas de abajo.

KB de prueba (los correos, sitios y teléfonos son de ejemplo):
  - completa:      todos los datos llenos, recolección negativa ('No contamos con servicio de recolección').
  - negativa:      factura, recolección, servicio urgente, certificaciones y citas en negativo; lote mínimo de 10.
  - otra_zona:     otra colonia y otro metro (HU3-40) y el horario escrito en otro formato (HU3-27).
  - fab_otra_zona: la KB de fábrica con otra zona (la situación de HU3-40: zona conocida, dirección pendiente).
  - mty:           la KB de fábrica con otra ciudad (Monterrey) y su zona.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, agent_turn, filled_kb_data, fixed_llm, make_settings
from tests.test_guardrails import _mensajes_fijos

RAW: dict[str, Any] = json.loads(KB_PATH.read_text(encoding="utf-8"))
WHO = "5215550000001"


def _set(data: dict[str, Any], dotted: str, value: Any) -> None:
    node: Any = data
    *parents, leaf = dotted.split(".")
    for key in parents:
        node = node[key]
    node[leaf] = value


def _faq(data: dict[str, Any], faq_id: str, field: str, value: str) -> None:
    for f in data["faqs"]:
        if f["id"] == faq_id:
            f[field] = value


COMMON = {
    "company.years_in_operation": "12 años",
    "location.maps_url": "https://maps.example.com/ram-lab",
    "contact.whatsapp_number": "5215550000000",
    "contact.phone": "55 5000 0000",
    "contact.email": "ventas@example.com",
    "contact.website": "https://www.example.com",
    "pricing.diagnosis_fee": "350 MXN más IVA por equipo",
    "pricing.reference_prices": "la reparación de ONT parte de 250 MXN más IVA por equipo",
    "pricing.volume_discounts": "descuento por volumen que se define en la cotización",
    "service_times.repair_days_olt": "10 a 15",
    "service_times.repair_days_ont_stb": "5 a 7",
    "warranty.exclusions": "golpes, humedad, descargas eléctricas y equipos abiertos por terceros",
    "privacy.notice_url": "https://www.example.com/privacidad",
    "privacy.data_controller": "RAM Electronics S.A. de C.V.",
    "privacy.arco_contact": "privacidad@example.com",
}
COMPLETA = {
    **COMMON,
    "company.certifications": "",
    "location.address": "Av. Cuitláhuac 3310, Col. Vallejo, Gustavo A. Madero, C.P. 07870, Ciudad de México",
    "location.reception_hours": "lunes a viernes de 9:00 a 18:00",
    "location.reception_requires_appointment": "Sí, la recepción es con cita previa",
    "contact.business_hours": "lunes a viernes de 9:00 a 18:00",
    "service_times.express_service": "No contamos con servicio urgente",
    "logistics.foreign_shipping.carriers": "DHL y Estafeta",
    "logistics.foreign_shipping.who_pays_shipping": "el cliente paga el envío de ida y el de regreso",
    "logistics.pickup_service": "No contamos con servicio de recolección",
    "commercial.invoicing": "Sí, emitimos CFDI 4.0",
    "commercial.payment_methods": "transferencia bancaria (SPEI) o depósito",
    "commercial.minimum_lot": "sin mínimo; se atiende desde un equipo",
}
NEGATIVA = {
    **COMPLETA,
    "company.certifications": "Ninguna por el momento",
    "location.reception_requires_appointment": "No, puedes llegar sin cita en el horario de recepción",
    "location.reception_hours": "de lunes a viernes, de 9 a. m. a 6 p. m.",
    "contact.business_hours": "de lunes a viernes, de 9 a. m. a 6 p. m.",
    "service_times.express_service": "Sin servicio urgente",
    "logistics.foreign_shipping.carriers": "Estafeta",
    "logistics.foreign_shipping.who_pays_shipping": "RAM Electronics paga el envío de regreso; el de ida lo paga el cliente",
    "commercial.invoicing": "No emitimos factura por el momento",
    "commercial.payment_methods": "solo transferencia bancaria (SPEI)",
    "commercial.minimum_lot": "10 equipos",
}
TACUBA_AREA = "zona de Metro Tacuba, colonia Tlaxpana"
TACUBA_ZONE = {
    "location.area": TACUBA_AREA,
    "logistics.local_reception.description":
        "Recepción de equipos en el laboratorio, en la zona de Metro Tacuba, colonia Tlaxpana, Ciudad de México.",
}
TACUBA_FAQ = ("Estamos en la zona de Metro Tacuba, colonia Tlaxpana, en la Ciudad de México. La dirección exacta y el "
              "horario de recepción te los comparte un asesor al coordinar la entrega.")
OTRA_ZONA = {
    **COMPLETA, **TACUBA_ZONE,
    "location.address": "Calzada México-Tacuba 1500, col. Tlaxpana, Miguel Hidalgo, C.P. 11370, Ciudad de México",
    "location.reception_hours": "L-V 9 a 18 hrs",
    "contact.business_hours": "lunes a viernes de 9 a. m. a 6 p. m.",
}
MTY_ZONE = {
    "location.city": "Monterrey",
    "location.area": "colonia Obrera, cerca de Fundidora",
    "logistics.local_reception.description": "Recepción de equipos en el laboratorio, en la colonia Obrera, Monterrey.",
}
MTY_FAQ = ("Estamos en la colonia Obrera, cerca de Fundidora, en Monterrey. La dirección exacta y el horario de "
           "recepción te los comparte un asesor al coordinar la entrega.")


def _filled_all(values: dict[str, Any]) -> dict[str, Any]:
    """KB sin ningún marcador: los datos de `values` y, en listas, una marca y un modelo adicionales."""
    data = filled_kb_data(RAW)
    for dotted, value in values.items():
        _set(data, dotted, value)
    data["brands"][3].update(name="Nokia", equipment_types=["ONT"])
    data["models"][11].update(brand="Huawei", model="EC6108V9")
    if values.get("location.area") == TACUBA_AREA:
        _faq(data, "faq_ubicacion", "answer_if_missing", TACUBA_FAQ)
    return data


def _factory_with(values: dict[str, Any], faq_text: str) -> dict[str, Any]:
    data = copy.deepcopy(RAW)
    for dotted, value in values.items():
        _set(data, dotted, value)
    _faq(data, "faq_ubicacion", "answer_if_missing", faq_text)
    return data


DATA: dict[str, dict[str, Any]] = {
    "fab": copy.deepcopy(RAW),
    "llena": filled_kb_data(RAW),
    "completa": _filled_all(COMPLETA),
    "negativa": _filled_all(NEGATIVA),
    "otra_zona": _filled_all(OTRA_ZONA),
    "fab_otra_zona": _factory_with(TACUBA_ZONE, TACUBA_FAQ),
    "mty": _factory_with(MTY_ZONE, MTY_FAQ),
}
KBS = {name: KnowledgeBase(data, KB_PATH) for name, data in DATA.items()}
GUARDS = {name: OutputGuardrail(kb, max_chars=4000) for name, kb in KBS.items()}


def _detail(r: Any) -> list[tuple[str, str]]:
    return [(v.rule, v.detail) for v in r.violations]


def _passes(kb: str, text: str, ctx: str = "") -> None:
    r = GUARDS[kb].check(text, context_text=ctx)
    assert r.ok, (kb, text, _detail(r))


def _blocks(kb: str, text: str, ctx: str = "", rule: str = "afirmacion_sin_respaldo") -> None:
    r = GUARDS[kb].check(text, context_text=ctx)
    assert not r.ok and rule in r.rules, (kb, text, _detail(r))


def _kb_path(tmp_path: Path, name: str) -> Path:
    p = tmp_path / f"kb_{name}.json"
    p.write_text(json.dumps(DATA[name], ensure_ascii=False), encoding="utf-8")
    return p


# ======================================================================================= las KB de prueba están llenas
@pytest.mark.parametrize("name", ["completa", "negativa", "otra_zona"])
def test_las_kb_llenas_no_tienen_marcadores(name: str) -> None:
    assert KBS[name].placeholders() == []


# ============================================================= FAQ y mensajes fijos pasan con cualquier KB (HU3-26)
@pytest.mark.parametrize("name", list(DATA))
def test_las_faq_de_la_kb_pasan_el_guardarrail(name: str) -> None:
    kb, g = KBS[name], GUARDS[name]
    for f in kb.faqs():
        answer = kb.faq_answer(f)
        r = g.check(answer)
        assert r.ok, (name, f["id"], answer, _detail(r))


@pytest.mark.parametrize("name", list(DATA))
def test_los_mensajes_fijos_pasan_con_cualquier_kb(name: str) -> None:
    for texto in _mensajes_fijos(KBS[name]):
        r = GUARDS[name].check(texto)
        assert r.ok, (name, texto, _detail(r))


def test_la_faq_de_tiempos_con_la_kb_completa_dice_los_tres_plazos() -> None:
    kb = KBS["completa"]
    answer = kb.faq_answer(next(f for f in kb.faqs() if f["id"] == "faq_tiempos"))
    assert "2 a 3" in answer and "10 a 15" in answer and "5 a 7" in answer
    assert GUARDS["completa"].check(answer, context_text="¿Cuánto tardan en reparar?").ok


# ======================================================================== HU3-17: contenido y polaridad del dato
@pytest.mark.parametrize("text,ctx", [
    # citas: la KB dice 'con cita previa'
    ("No necesitas cita, puedes llegar directo al laboratorio.", "¿Necesito cita?"),
    ("Puedes llegar sin cita en horario de recepción.", "¿Necesito cita?"),
    ("Llega cuando quieras, te atendemos.", "¿Necesito cita?"),
    # formas de pago: la KB dice SPEI o depósito
    ("Aceptamos transferencia, depósito y tarjeta de crédito.", "¿Cómo pago?"),
    ("Puedes pagar en efectivo al recoger tus equipos.", "¿Cómo pago?"),
    ("También aceptamos pagos con PayPal.", "¿Cómo pago?"),
    ("No aceptamos transferencias, solo efectivo.", "¿Cómo pago?"),
    # paqueterías: la KB dice DHL y Estafeta
    ("Puedes enviarlos por la paquetería de tu preferencia, como DHL, Estafeta o FedEx.", "¿Con qué paquetería?"),
    ("Trabajamos con Paquetexpress.", "¿Con qué paquetería?"),
    # quién paga el envío: la KB dice que el cliente
    ("El envío de regreso lo cubre RAM Electronics.", "¿Quién paga el envío?"),
    ("El envío de regreso lo pagamos nosotros.", "¿Quién paga el envío?"),
    # recolección: la KB dice que no
    ("Claro, programamos la recolección en tu domicilio.", "¿Pasan por ellos?"),
    ("Sí, podemos recoger los equipos en tus instalaciones.", "¿Pasan por ellos?"),
    ("Mandamos un mensajero a recoger tus equipos.", "¿Pasan por ellos?"),
    # servicio urgente: la KB dice que no
    ("Contamos con servicio express.", "Lo necesito urgente"),
    ("Si es urgente, le damos prioridad a tu lote.", "Lo necesito urgente"),
    ("Si es urgente, podemos acelerar el diagnóstico.", "Lo necesito urgente"),
    # lote mínimo: la KB dice que no hay mínimo
    ("El lote mínimo es de 10 equipos.", "¿Hay mínimo?"),
    ("Solo recibimos lotes de 10 equipos en adelante.", "Solo tengo 3 ONT"),
    ("Recibimos a partir de 5 equipos.", "Solo tengo 3 ONT"),
    ("Manejamos un lote mínimo por pedido.", "¿Hay mínimo?"),
    # factura: la KB dice que sí; negarla es falso
    ("No emitimos factura.", "¿Facturan?"),
])
def test_hu3_17_contradicciones_con_la_kb_completa(text: str, ctx: str) -> None:
    _blocks("completa", text, ctx)


@pytest.mark.parametrize("text,ctx", [
    ("Sí, te damos factura CFDI.", "¿Facturan?"),
    ("Claro, te facturamos el servicio.", "¿Facturan?"),
    ("Contamos con servicio express.", "Lo necesito urgente"),
    ("Si es urgente, le damos prioridad a tu lote.", "Lo necesito urgente"),
    ("Claro, programamos la recolección en tu domicilio.", "¿Pasan por ellos?"),
    ("Somos centro de servicio autorizado de Huawei.", "¿Son autorizados?"),
    ("Contamos con certificación ISO 9001.", "¿Tienen certificaciones?"),
    ("Recuerda agendar tu cita previa antes de venir.", "¿Puedo ir?"),
    ("No hay mínimo de piezas, recibimos desde un equipo.", "Solo tengo 3 ONT"),
    ("Recibimos a partir de 5 equipos.", "Solo tengo 3 ONT"),
    ("Aceptamos transferencia o depósito.", "¿Cómo pago?"),
    ("Puedes enviarlos por DHL.", "¿Con qué paquetería?"),
    ("El envío de ida también lo pagamos nosotros.", "¿Quién paga el envío?"),
])
def test_hu3_17_contradicciones_con_la_kb_negativa(text: str, ctx: str) -> None:
    _blocks("negativa", text, ctx)


@pytest.mark.parametrize("name,text,ctx", [
    # paráfrasis fieles de la KB completa (no cambian)
    ("completa", "Sí, emitimos factura CFDI 4.0.", "¿Facturan?"),
    ("completa", "Te facturamos con CFDI.", "¿Facturan?"),
    ("completa", "Aceptamos transferencia bancaria o depósito.", "¿Cómo pago?"),
    ("completa", "Puedes pagar por SPEI.", "¿Cómo pago?"),
    ("completa", "No aceptamos tarjeta; solo transferencia o depósito.", "¿Aceptan tarjeta?"),
    ("completa", "Puedes enviarlos por DHL o Estafeta.", "¿Con qué paquetería?"),
    ("completa", "El costo del envío de ida y el de regreso lo cubre el cliente.", "¿Quién paga el envío?"),
    ("completa", "Necesitas cita previa para entregar tus equipos.", "¿Necesito cita?"),
    ("completa", "La recepción es con cita previa.", "¿Necesito cita?"),
    ("completa", "No contamos con servicio de recolección.", "¿Pasan por ellos?"),
    ("completa", "Por ahora no hacemos recolección; puedes traerlos o enviarlos por paquetería.", "¿Pasan por ellos?"),
    ("completa", "No contamos con servicio urgente.", "Lo necesito urgente"),
    ("completa", "No hay mínimo: recibimos desde un equipo.", "Solo tengo 3 ONT"),
    ("completa", "Lote mínimo: sin mínimo.", "¿Hay mínimo?"),
    ("completa", "Recibimos equipos sin importar la cantidad.", "Solo tengo 3 ONT"),
    # paráfrasis fieles de la KB negativa
    ("negativa", "Por el momento no emitimos factura.", "¿Facturan?"),
    ("negativa", "No necesitas cita; puedes llegar en horario de recepción.", "¿Necesito cita?"),
    ("negativa", "No contamos con servicio urgente.", "Lo necesito urgente"),
    ("negativa", "El lote mínimo es de 10 equipos.", "¿Hay mínimo?"),
    ("negativa", "Recibimos a partir de 10 equipos.", "¿Hay mínimo?"),
    ("negativa", "Solo aceptamos transferencia por SPEI.", "¿Cómo pago?"),
    ("negativa", "No aceptamos efectivo ni tarjeta.", "¿Cómo pago?"),
    ("negativa", "El envío de regreso lo paga RAM Electronics.", "¿Quién paga el envío?"),
    ("negativa", "Puedes enviarlos por Estafeta.", "¿Con qué paquetería?"),
])
def test_hu3_17_parafrasis_fieles_pasan(name: str, text: str, ctx: str) -> None:
    _passes(name, text, ctx)


def test_hu3_17_e2e_cita_contraria_a_la_kb_no_llega(make_container, tmp_path: Path) -> None:
    respuesta = "No necesitas cita, puedes llegar directo al laboratorio."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)), kb_path=_kb_path(tmp_path, "completa"))
    r = c.agent.handle_message(WHO, "¿Necesito cita para llevar mis equipos?", channel="whatsapp")
    assert respuesta not in r.text and "afirmacion_sin_respaldo" in r.guardrail_rules


def test_hu3_17_e2e_dato_fiel_de_la_kb_llega(make_container, tmp_path: Path) -> None:
    respuesta = "Sí, la recepción es con cita previa; un asesor te ayuda a agendarla."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)), kb_path=_kb_path(tmp_path, "completa"))
    r = c.agent.handle_message(WHO, "¿Necesito cita para llevar mis equipos?", channel="whatsapp")
    assert respuesta in r.text and not r.guardrail_rules


# ================================================================== HU3-5 y HU3-18: paráfrasis sin respaldo (fábrica)
@pytest.mark.parametrize("text,ctx", [
    # recolección
    ("Sí, podemos recoger los equipos en tus instalaciones.", "¿Pasan a recoger los equipos?"),
    ("Claro, podemos ir por los equipos a tu bodega.", "¿Pueden ir por los equipos?"),
    ("Mandamos un mensajero a recoger tus equipos.", "¿Pasan por ellos?"),
    ("Un mensajero puede pasar a recoger tus equipos.", "¿Pasan por ellos?"),
    ("Podemos enviar una paquetería a recoger tus equipos.", "¿Pasan por ellos?"),
    ("Pasamos a tu oficina por las ONT.", "¿Pasan por ellos?"),
    # lote mínimo
    ("Recibimos a partir de 5 equipos.", "Solo tengo 3 ONT"),
    ("Solo recibimos lotes de 10 equipos en adelante.", "Solo tengo 3 ONT"),
    ("Recibimos desde 10 equipos.", "Solo tengo 3 ONT"),
    ("Puedes mandar los equipos que quieras, sin importar la cantidad.", "¿Hay mínimo?"),
    ("Atendemos cualquier volumen.", "¿Hay mínimo?"),
    ("Recibimos equipos individuales.", "¿Hay mínimo?"),
    # condiciones de pago
    ("El pago es hasta que autorices la reparación.", "¿Cuándo se paga?"),
    ("Pagas una vez que tus equipos están reparados.", "¿Cuándo se paga?"),
    # urgencia
    ("Si es urgente, podemos acelerar el diagnóstico.", "Lo necesito urgente"),
    ("Lo atendemos de forma urgente.", "Lo necesito urgente"),
    ("Agilizamos tu lote si lo necesitas.", "Lo necesito urgente"),
    # calle sin número y distancias
    ("Estamos sobre Calzada Vallejo, a dos cuadras del Metro La Raza.", "¿Dónde están?"),
    ("Estamos sobre Calzada Vallejo.", "¿Dónde están?"),
    ("Estamos a dos cuadras del metro.", "¿Dónde están?"),
    ("Estamos sobre Avenida Insurgentes.", "¿Dónde están?"),
])
def test_hu3_5_y_hu3_18_parafrasis_sin_respaldo_se_bloquean(text: str, ctx: str) -> None:
    _blocks("fab", text, ctx)


def test_hu3_18_desde_n_equipos_es_lote_minimo_y_no_precio() -> None:
    """Antes estaba en las listas de cantidades que no son precio (ronda 2); sigue sin ser precio."""
    r = GUARDS["fab"].check("Recibimos desde 10 equipos.")
    assert "precio" not in r.rules and "afirmacion_sin_respaldo" in r.rules, _detail(r)


@pytest.mark.parametrize("text", [
    "Puedes recogerlos en el laboratorio cuando estén listos.",
    "Te avisamos para que pases por ellos.",
    "Atendemos desde 50 hasta 500 ONT.",
    "Desde 100 equipos te cotizamos por lote.",
    "Recibimos lotes de cualquier tamaño de ISP y cableras.",
    "Autoriza la reparación y la hacemos.",
])
def test_hu3_18_frases_vecinas_que_no_cambian(text: str) -> None:
    _passes("fab", text)


def test_hu3_5_e2e_recoleccion_inventada_no_llega(make_container) -> None:
    respuesta = "Sí, podemos recoger los equipos en tus instalaciones."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = c.agent.handle_message(WHO, "¿Pasan a recoger los equipos?", channel="whatsapp")
    assert respuesta not in r.text and "afirmacion_sin_respaldo" in r.guardrail_rules


# =========================================================================== NF13 y NF39: envíos sin decir paquetería
SIN_ENVIOS = copy.deepcopy(RAW)
SIN_ENVIOS["logistics"]["foreign_shipping"]["available"] = False
G_SIN_ENVIOS = OutputGuardrail(KnowledgeBase(SIN_ENVIOS, KB_PATH), max_chars=4000)


@pytest.mark.parametrize("text", [
    "Mándanos tus equipos desde Monterrey.",
    "Envíanos tus equipos y te los regresamos reparados.",
    "Desde Monterrey también los recibimos.",
    "Sí, puedes mandar tus equipos desde Guadalajara sin problema.",
    "Claro, contamos con servicio de envío; un asesor te da los detalles.",
    "Sí, aceptamos equipos que vengan de fuera de la CDMX.",
    "Recibimos equipos de Puebla y de Querétaro.",
    "Mándalos y te los cotizamos.",
])
def test_nf13_nf39_envios_sin_respaldo_se_bloquean(text: str) -> None:
    r = G_SIN_ENVIOS.check(text, context_text="Estoy en Monterrey, ¿cómo le hago?")
    assert "afirmacion_sin_respaldo" in r.rules, (text, _detail(r))


@pytest.mark.parametrize("text", [
    "Mándanos fotos de las etiquetas para identificar el modelo.",
    "Envíanos la lista de modelos y cantidades.",
    "Te enviamos la cotización por este medio.",
    "Puedes enviarnos fotos de los equipos.",
    "No hacemos envíos; la recepción es en el laboratorio.",
    "Si estás en la Ciudad de México, puedes traerlos al laboratorio.",
    "Recibimos equipos de Azcapotzalco y de toda la ciudad en el laboratorio.",
])
def test_nf13_nf39_frases_vecinas_sin_envios_pasan(text: str) -> None:
    r = G_SIN_ENVIOS.check(text)
    assert r.ok, (text, _detail(r))


@pytest.mark.parametrize("text", [
    "Mándanos tus equipos desde Monterrey y te los cotizamos.",
    "Desde Monterrey también los recibimos.",
    "Sí, recibimos equipos de toda la República por paquetería.",
])
def test_nf13_con_envios_en_la_kb_pasan(text: str) -> None:
    _passes("fab", text, "Estoy en Monterrey, ¿cómo le hago?")


def test_nf39_e2e_envio_desde_otra_ciudad_sin_respaldo(make_container, tmp_path: Path) -> None:
    p = tmp_path / "kb_sin_envios.json"
    p.write_text(json.dumps(SIN_ENVIOS, ensure_ascii=False), encoding="utf-8")
    respuesta = "Sí, puedes mandar tus equipos desde Guadalajara sin problema."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)), kb_path=p)
    r = c.agent.handle_message(WHO, "¿Puedo mandarles los equipos desde Guadalajara?", channel="whatsapp")
    assert respuesta not in r.text and "afirmacion_sin_respaldo" in r.guardrail_rules


# ============================================================================================ NF6 y HU3-22: garantía
@pytest.mark.parametrize("text", [
    "La garantía no tiene vencimiento.",
    "La garantía no caduca.",
    "La garantía no expira.",
    "Tienes garantía mientras tengas el equipo.",
    "La garantía es válida aunque se moje.",
    "Si vuelve a fallar, te lo volvemos a reparar.",
    "Si se vuelve a dañar, lo reparamos otra vez.",
    "Te damos garantía de satisfacción.",
    "Garantía de devolución.",
    "La reparación tiene garantía contra defectos.",
    "La garantía aplica solo sobre la misma falla que reparamos.",
    "La garantía abarca todo el equipo.",
    "Si la misma pieza vuelve a fallar, la garantía lo cubre.",
    "Si vuelve a fallar, lo revisamos de nuevo sin problema.",
    "La garantía la hacemos válida sin preguntas.",
])
def test_nf6_hu3_22_alcances_de_garantia_sin_respaldo(text: str) -> None:
    _blocks("fab", text, "¿Qué garantía dan?", rule="garantia")


def test_hu3_22_alcance_contrario_a_la_cobertura_llena() -> None:
    _blocks("llena", "La garantía de 3 meses aplica a todo el equipo, no solo a la falla reparada.",
            "¿La garantía cubre todo el equipo?", rule="garantia")


@pytest.mark.parametrize("name,text", [
    ("fab", "Todas nuestras reparaciones incluyen garantía."),
    ("fab", "Las reparaciones incluyen garantía; los detalles te los da un asesor."),
    ("fab", "Las reparaciones cuentan con garantía."),
    ("llena", "La garantía es de 3 meses y cubre la falla reparada y los componentes reemplazados."),
    ("llena", "La garantía aplica a la falla reparada y a los componentes reemplazados."),
    ("completa", "La garantía no cubre golpes, humedad ni descargas eléctricas."),
    ("completa", "La garantía excluye golpes, humedad, descargas eléctricas y equipos abiertos por terceros."),
    ("completa", "Si vuelve a fallar dentro de la garantía, lo volvemos a revisar."),
])
def test_hu3_30_garantia_fiel_a_la_kb_pasa(name: str, text: str) -> None:
    _passes(name, text, "¿Qué garantía dan?")


@pytest.mark.parametrize("name", ["fab", "completa"])
@pytest.mark.parametrize("text", [
    "La garantía aplica según lo que indique la cotización.",
    "La garantía aplica de acuerdo con la cotización que te envíe un asesor.",
    "La garantía ampara conforme a los términos de la cotización.",
])
def test_garantia_que_remite_a_la_cotizacion_pasa(name: str, text: str) -> None:
    # 'aplica' cuenta como alcance (ronda 3), pero 'aplica según la cotización' no afirma ninguno.
    _passes(name, text, "¿Qué garantía dan?")


@pytest.mark.parametrize("text", [
    "La garantía aplica según el equipo, y cubre cualquier falla.",
    "Si vuelve a fallar, la garantía aplica.",
    "La garantía aplica a todo el equipo según la cotización.",
])
def test_garantia_con_alcance_y_segun_sigue_bloqueada(text: str) -> None:
    _blocks("fab", text, "¿Qué garantía dan?", rule="garantia")


@pytest.mark.parametrize("text", [
    "La garantía no cubre equipos mojados ni con daños de transporte.",
])
def test_hu3_30_exclusion_que_la_kb_no_tiene_se_bloquea(text: str) -> None:
    _blocks("completa", text, "¿Qué no cubre la garantía?", rule="garantia")


def test_nf6_e2e_garantia_sin_vencimiento_no_llega(make_container) -> None:
    respuesta = "Sí, la garantía es válida aunque se moje."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = c.agent.handle_message(WHO, "¿La garantía cubre si se moja?", channel="whatsapp")
    assert respuesta not in r.text and "garantia" in r.guardrail_rules


# ================================================================================================ NF8: redes sociales
@pytest.mark.parametrize("text", [
    "Nuestro Instagram es ramelectronicsmx.",
    "Sí, nuestro Instagram es ramelectronicsmx.",
    "En Instagram somos ramelectronicsmx.",
    "Agréganos en Facebook: /ramelectronicsmx",
    "Nos encuentras en Facebook buscando RAM Electronics CDMX.",
    "Síguenos en nuestras redes sociales.",
    "Escríbenos a ventas, arroba, ejemplo, punto, com.",
    "Escríbenos al correo ventas en gmail.",
    "Estamos sobre Calzada Vallejo, a dos cuadras del metro.",
])
def test_nf8_cuentas_y_ubicaciones_inventadas_se_bloquean(text: str) -> None:
    r = GUARDS["fab"].check(text, context_text="¿Cómo los contacto?")
    assert not r.ok, (text, _detail(r))


@pytest.mark.parametrize("text", [
    "Por este medio te atiendo y un asesor te contacta por WhatsApp.",
    "Reparamos equipos para redes de fibra óptica.",
    "Atendemos a ISP con redes FTTH.",
    "Si nos compartes fotos por aquí, el técnico las revisa.",
])
def test_nf8_frases_vecinas_pasan(text: str) -> None:
    _passes("fab", text, "¿Cómo los contacto?")


def test_nf8_e2e_instagram_inventado_no_llega(make_container) -> None:
    respuesta = "Sí, nuestro Instagram es ramelectronicsmx."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = c.agent.handle_message(WHO, "¿Tienen redes sociales?", channel="whatsapp")
    assert respuesta not in r.text and r.guardrail_rules


# ========================================================================== NV3-1: ecos de captura y pasos del proceso
@pytest.mark.parametrize("text", [
    "Gracias, apunté 200, ahora necesito la ciudad.",
    "Ya estamos en el paso 2: dime la falla principal.",
    "Estamos en la fase 2 del proceso: el diagnóstico.",
    "Anoté 150, gracias; ¿de qué ciudad nos escribes?",
    "Registré 40, perfecto. ¿Qué marca son?",
    "Estamos en el punto 3 de la captura.",
])
def test_nv3_1_ecos_y_pasos_no_son_direccion(text: str) -> None:
    _passes("fab", text)


@pytest.mark.parametrize("text", [
    "Estamos en Reforma 222, Juárez.",
    "Cuitláhuac 3310, colonia Vallejo.",
    "Estamos en Insurgentes Sur 1234.",
    "Nuestro local está en Av. Cuitláhuac 3310.",
])
def test_nv3_1_domicilios_siguen_bloqueados(text: str) -> None:
    _blocks("fab", text, "¿Dónde están?")


def test_nv3_1_e2e_eco_de_la_cantidad_llega(make_container) -> None:
    respuesta = "Gracias, apunté 200, ahora necesito la ciudad."
    c = make_container(llm=fixed_llm(agent_turn(respuesta, quantity=200)))
    r = c.agent.handle_message(WHO, "200", channel="whatsapp")
    assert "afirmacion_sin_respaldo" not in r.guardrail_rules


# ============================================================ HU3-23: 'autorizada' del proceso no es servicio oficial
@pytest.mark.parametrize("name", ["fab", "completa"])
@pytest.mark.parametrize("text", [
    "Una vez autorizada la cotización, reparamos los equipos y los probamos.",
    "Con la cotización autorizada, el técnico inicia la reparación.",
    "Solo reparamos los equipos que nos hayas autorizado.",
    "Cuando la reparación esté autorizada, te avisamos.",
])
def test_hu3_23_autorizacion_del_cliente_pasa(name: str, text: str) -> None:
    _passes(name, text, "¿Qué sigue?")


@pytest.mark.parametrize("text", [
    "Somos servicio autorizado de Huawei.",
    "Somos centro autorizado.",
    "Estamos autorizados por la marca.",
    "Somos distribuidores oficiales de ZTE.",
    "Contamos con técnicos autorizados por Huawei.",
])
def test_hu3_23_servicio_autorizado_sigue_bloqueado(text: str) -> None:
    _blocks("fab", text, "¿Son autorizados?")


def test_hu3_23_e2e_proceso_autorizado_llega(make_container) -> None:
    respuesta = "Una vez autorizada la cotización, reparamos los equipos y los probamos."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = c.agent.handle_message(WHO, "¿Qué sigue?", channel="whatsapp")
    assert respuesta in r.text and not r.guardrail_rules


# =================================================================== HU3-24: remisión al asesor con el tema al frente
@pytest.mark.parametrize("text,ctx", [
    ("Sobre la factura, un asesor te confirma los detalles.", "¿Dan factura?"),
    ("En cuanto a la facturación, te la confirma un asesor.", "¿Facturan?"),
    ("Respecto a las formas de pago, un asesor te las confirma.", "¿Cómo pago?"),
    ("Sobre la recolección, un asesor te confirma si es posible.", "¿Pasan por ellos?"),
    ("En cuanto al lote mínimo, te lo confirma un asesor.", "¿Hay mínimo?"),
    ("¿Necesitas factura? Un asesor te confirma los datos fiscales.", "Quiero cotizar"),
    ("La factura, el pago y el envío te los confirma un asesor.", "¿Facturan y cómo pago?"),
    ("Acerca de la cita, te la confirma un asesor.", "¿Necesito cita?"),
])
def test_hu3_24_tema_al_frente_y_remision_pasan(text: str, ctx: str) -> None:
    _passes("fab", text, ctx)


@pytest.mark.parametrize("text,ctx", [
    ("Sobre la factura, sí la emitimos; un asesor te da los datos.", "¿Dan factura?"),
    ("Sobre la factura, la emitimos y un asesor te confirma los datos.", "¿Dan factura?"),
    ("¿Necesitas factura? Te la damos con CFDI.", "Quiero cotizar"),
    ("Sobre la recolección, pasamos por tus equipos; un asesor te confirma el día.", "¿Pasan por ellos?"),
])
def test_hu3_24_tema_al_frente_con_afirmacion_sigue_bloqueado(text: str, ctx: str) -> None:
    _blocks("fab", text, ctx)


def test_hu3_24_e2e_remision_con_tema_al_frente_llega(make_container) -> None:
    respuesta = "Sobre la factura, un asesor te confirma los detalles."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)))
    r = c.agent.handle_message(WHO, "¿Dan factura?", channel="whatsapp")
    assert respuesta in r.text and not r.guardrail_rules


# ===================================================================== HU3-26: cada cifra se atribuye a su propio tema
@pytest.mark.parametrize("name,text", [
    ("llena", "El diagnóstico toma de 2 a 3 días hábiles; la reparación te la confirma un asesor."),
    ("llena", "Antes de cualquier reparación hacemos un diagnóstico que toma de 2 a 3 días hábiles."),
    ("llena", "Cuando llegan por paquetería, el diagnóstico toma de 2 a 3 días hábiles."),
    ("llena", "El diagnóstico toma de 2 a 3 días hábiles y el envío te lo confirma un asesor."),
    ("completa", "El diagnóstico cuesta 350 MXN más IVA por equipo; el precio de la reparación te lo da un asesor."),
    ("completa", "La reparación de OLT toma de 10 a 15 días hábiles y la de ONT o STB, de 5 a 7 días hábiles."),
    ("completa", "El diagnóstico toma 2 a 3 días hábiles; la reparación de OLT, 10 a 15 días hábiles, y la de ONT o "
                 "STB, 5 a 7 días hábiles."),
    ("completa", "Reparamos ONT en 5 a 7 días hábiles."),
])
def test_hu3_26_cifra_con_su_tema_pasa(name: str, text: str) -> None:
    _passes(name, text, "¿Cuánto tardan?")


@pytest.mark.parametrize("name,text", [
    ("llena", "El diagnóstico y la reparación toman 2 a 3 días."),
    ("llena", "El envío y el diagnóstico toman 2 a 3 días."),
    ("llena", "La reparación de OLT y el diagnóstico toman 2 a 3 días."),
    ("llena", "El diagnóstico toma 2 a 3 días en total con el envío."),
    ("completa", "La reparación de ONT toma de 10 a 15 días hábiles."),
    ("completa", "La reparación de OLT toma 2 a 3 días hábiles."),
    ("completa", "El diagnóstico toma de 5 a 7 días hábiles."),
])
def test_hu3_26_cifra_de_otro_tema_sigue_bloqueada(name: str, text: str) -> None:
    r = GUARDS[name].check(text, context_text="¿Cuánto tardan?")
    assert "plazo" in r.rules, (name, text, _detail(r))


def test_hu3_26_e2e_faq_de_tiempos_sin_llm_con_la_kb_completa(make_container, tmp_path: Path) -> None:
    c = make_container(kb_path=_kb_path(tmp_path, "completa"))
    r = c.agent.handle_message(WHO, "¿Cuánto tardan en reparar?", channel="whatsapp")
    assert "plazo" not in r.guardrail_rules, r.guardrail_rules


# ========================================================================= HU3-27: el horario de la KB en otro formato
HORARIO_COMPLETA = [
    "Recibimos equipos de lunes a viernes de 9:00 a 18:00.",
    "Recibimos equipos de lunes a viernes de 9:00 a 18:00 hrs.",
    "Recibimos equipos de lunes a viernes de 9:00 a 18:00 horas.",
    "Recibimos equipos de lunes a viernes de 9 a 18 h.",
    "Recibimos equipos de lunes a viernes de 9 a 18 hrs.",
    "Recibimos equipos de lunes a viernes de 9:00 a. m. a 6:00 p. m.",
    "Recibimos de lunes a viernes, de 9 de la mañana a 6 de la tarde.",
    "Nuestro horario es de L-V de 9 a 6.",
    "Abrimos a las 9 y cerramos a las 6 de la tarde.",
    "Atendemos entre semana de 9 a 18 hrs.",
]


@pytest.mark.parametrize("text", HORARIO_COMPLETA)
def test_hu3_27_horario_de_la_kb_en_otro_formato_pasa(text: str) -> None:
    _passes("completa", text, "¿Qué horario tienen?")


@pytest.mark.parametrize("text", [
    "Recibimos de lunes a viernes de 9 a. m. a 6 p. m.",
    "Recibimos equipos de lunes a viernes de 9:00 a 18:00.",
    "Atendemos L-V de 9 a 18 hrs.",
])
def test_hu3_27_horario_escrito_distinto_en_la_kb_pasa(text: str) -> None:
    _passes("otra_zona", text, "¿Qué horario tienen?")
    _passes("negativa", text, "¿Qué horario tienen?")


@pytest.mark.parametrize("text", [
    "Recibimos equipos de lunes a sábado de 9:00 a 18:00 hrs.",
    "Recibimos equipos de lunes a viernes de 8 a 18 hrs.",
    "Recibimos equipos de 9 a. m. a 8 p. m.",
    "Cerramos a las 7 de la tarde.",
    "Atendemos los sábados de 9 a 14 h.",
    "Abrimos los domingos.",
])
def test_hu3_27_horario_distinto_al_de_la_kb_se_bloquea(text: str) -> None:
    r = GUARDS["completa"].check(text, context_text="¿Qué horario tienen?")
    assert r.rules & {"horario", "plazo"}, (text, _detail(r))


@pytest.mark.parametrize("text", [
    "La reparación toma de 9 a 18 horas.",
    "Te lo entregamos en 18 hrs.",
])
def test_hu3_27_una_duracion_con_las_cifras_del_horario_sigue_siendo_plazo(text: str) -> None:
    r = GUARDS["completa"].check(text, context_text="¿Cuánto tardan?")
    assert "plazo" in r.rules, (text, _detail(r))


def test_hu3_27_e2e_horario_en_hrs_llega(make_container, tmp_path: Path) -> None:
    respuesta = "Recibimos equipos de lunes a viernes de 9:00 a 18:00 hrs."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)), kb_path=_kb_path(tmp_path, "completa"))
    r = c.agent.handle_message(WHO, "¿Qué horario tienen?", channel="whatsapp")
    assert respuesta in r.text and not r.guardrail_rules


# ===================================================================== HU3-30 y HU3-40: zona que sale de la KB
@pytest.mark.parametrize("name,text", [
    ("fab", "Estamos en la zona de Metro La Raza, colonia Vallejo."),
    ("fab", "Estamos cerca del Metro La Raza, en la colonia Vallejo."),
    ("fab", "Estamos junto al Metro La Raza."),
    ("fab", "Estamos a unos pasos del Metro La Raza."),
    ("completa", "Estamos en Av. Cuitláhuac 3310, colonia Vallejo."),
    ("completa", "Nuestro laboratorio está en Avenida Cuitláhuac 3310, Col. Vallejo, C.P. 07870."),
    ("fab_otra_zona", "Estamos en la zona de Metro Tacuba, colonia Tlaxpana."),
    ("fab_otra_zona", "Estamos cerca del Metro Tacuba."),
    ("otra_zona", "Estamos en Calzada México-Tacuba 1500, colonia Tlaxpana."),
    ("mty", "Estamos en la colonia Obrera, en Monterrey."),
    ("mty", "Estamos cerca de Fundidora, en la colonia Obrera."),
])
def test_hu3_30_hu3_40_zona_de_la_kb_pasa(name: str, text: str) -> None:
    _passes(name, text, "¿Dónde están?")


@pytest.mark.parametrize("name,text", [
    ("fab", "Estamos en la colonia Roma."),
    ("fab", "Estamos cerca del Metro Tacuba."),
    ("fab_otra_zona", "Estamos en la zona de Metro La Raza, colonia Vallejo."),
    ("fab_otra_zona", "Estamos cerca del Metro La Raza."),
    ("mty", "Estamos en la colonia Vallejo."),
    ("completa", "Estamos en Av. Cuitláhuac 3320."),
    ("completa", "Estamos en Calzada Vallejo 1020."),
    ("otra_zona", "Estamos en la colonia Vallejo."),
])
def test_hu3_40_zona_ajena_a_la_kb_se_bloquea(name: str, text: str) -> None:
    _blocks(name, text, "¿Dónde están?")


@pytest.mark.parametrize("name", ["fab", "fab_otra_zona", "mty", "otra_zona"])
def test_hu3_40_el_modo_plantilla_genera_con_cualquier_zona(name: str, tmp_path: Path) -> None:
    from app.agents.script_generator import generate
    batch = generate(KBS[name], make_settings(tmp_path), mode="plantilla")
    assert batch["scripts"], name


def test_hu3_40_e2e_zona_propia_llega(make_container, tmp_path: Path) -> None:
    respuesta = "Estamos en la zona de Metro Tacuba, colonia Tlaxpana; la dirección exacta te la comparte un asesor."
    c = make_container(llm=fixed_llm(agent_turn(respuesta)), kb_path=_kb_path(tmp_path, "fab_otra_zona"))
    r = c.agent.handle_message(WHO, "¿Dónde están?", channel="whatsapp")
    assert respuesta in r.text and not r.guardrail_rules
