"""Ronda 4 (G2b): afirmaciones comparadas con la KB.

Cada bloque cubre un hallazgo (G2b-NN): el texto original, variantes cercanas y los casos que NO deben cambiar.

KB de prueba (los correos, sitios y teléfonos son de ejemplo):
  - fab:       la KB de fábrica (data/knowledge_base.json), con sus marcadores [COMPLETAR_].
  - llena:     la KB de conftest (garantía de 3 meses con cobertura, sin exclusiones).
  - completa:  la KB 'completa' de la ronda 3 (cita previa, recolección negativa, exclusiones de garantía).
  - negativa:  la KB 'negativa' de la ronda 3 (factura negativa, sin cita).
  - total:     todos los datos llenos como los llenaría el negocio (dirección en Azcapotzalco, regreso pagado por la
               empresa, sin cita); es la KB llena de la medición de falsos positivos de la ronda 4.
Las demás se arman en cada prueba con `_kb_with`.
"""
from __future__ import annotations

import copy
from typing import Any

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH
from tests.test_guardrail_ronda3_kb import DATA, RAW, _set

TOTAL = {
    "company.certifications": "",
    "company.years_in_operation": "12 años",
    "location.address": "Poniente 128 núm. 520, Col. Industrial Vallejo, Azcapotzalco, C.P. 02300, Ciudad de México",
    "location.maps_url": "https://maps.example.com/ram-lab",
    "location.reception_hours": "lunes a viernes de 9:00 a 18:00",
    "location.reception_requires_appointment": "No, puedes llegar sin cita en el horario de recepción",
    "contact.whatsapp_number": "5215550000000",
    "contact.phone": "55 5000 0000",
    "contact.email": "ventas@example.com",
    "contact.website": "https://www.example.com",
    "contact.business_hours": "lunes a viernes de 9:00 a 18:00",
    "pricing.diagnosis_fee": "350 MXN más IVA por equipo",
    "pricing.reference_prices": "la reparación de ONT parte de 250 MXN más IVA por equipo",
    "pricing.volume_discounts": "descuento por volumen que se define en la cotización",
    "service_times.diagnosis_days": "2 a 3",
    "service_times.repair_days_olt": "10 a 15",
    "service_times.repair_days_ont_stb": "5 a 7",
    "service_times.express_service": "No contamos con servicio urgente",
    "warranty.months": "3",
    "warranty.coverage": "la falla reparada y los componentes reemplazados",
    "warranty.exclusions": "golpes, humedad, descargas eléctricas y equipos abiertos por terceros",
    "logistics.foreign_shipping.carriers": "Estafeta y DHL",
    "logistics.foreign_shipping.who_pays_shipping":
        "el cliente paga el envío de ida y RAM Electronics paga el de regreso",
    "logistics.pickup_service": "No contamos con servicio de recolección",
    "commercial.invoicing": "Sí, emitimos factura CFDI 4.0",
    "commercial.payment_methods": "transferencia bancaria (SPEI) o depósito",
    "commercial.minimum_lot": "sin mínimo; se atiende desde un equipo",
    "privacy.notice_url": "https://www.example.com/privacidad",
    "privacy.data_controller": "RAM Electronics S.A. de C.V.",
    "privacy.arco_contact": "privacidad@example.com",
}


def _with(base: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    data = copy.deepcopy(base)
    for dotted, value in values.items():
        _set(data, dotted, value)
    return data


def _guard(data: dict[str, Any]) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(data, KB_PATH), max_chars=4000)


GUARDS: dict[str, OutputGuardrail] = {name: _guard(DATA[name]) for name in ("fab", "llena", "completa", "negativa")}
GUARDS["total"] = _guard(_with(RAW, TOTAL))


def _kb_with(base: str, **values: Any) -> OutputGuardrail:
    """Una KB de GUARDS con datos cambiados (las claves usan '__' en lugar de '.')."""
    data = DATA[base] if base in DATA else _with(RAW, TOTAL)
    return _guard(_with(data, {k.replace("__", "."): v for k, v in values.items()}))


def _detail(r: Any) -> list[tuple[str, str]]:
    return [(v.rule, v.detail) for v in r.violations]


def _check(g: OutputGuardrail | str, text: str, ctx: str) -> Any:
    return (GUARDS[g] if isinstance(g, str) else g).check(text, context_text=ctx)


def _passes(g: OutputGuardrail | str, text: str, ctx: str = "") -> None:
    r = _check(g, text, ctx)
    assert r.ok, (text, _detail(r))


def _blocks(g: OutputGuardrail | str, text: str, ctx: str = "", rule: str = "afirmacion_sin_respaldo") -> None:
    r = _check(g, text, ctx)
    assert not r.ok and rule in r.rules, (text, _detail(r))


# ============================================================ G2b-01 (NF6): garantía sin límite y reparación repetida
@pytest.mark.parametrize("text", [
    "La garantía nunca vence.", "La garantía nunca caduca.", "La garantía nunca expira.",
    "Nuestra garantía no tiene límite.", "La garantía es válida siempre.", "La garantía sigue vigente siempre.",
    "Nuestras reparaciones tienen garantía y la garantía nunca vence.",
    "Si se descompone otra vez, te lo arreglamos de nuevo.", "Si se descompone de nuevo, te lo reparamos otra vez.",
    "Si se daña de nuevo, lo volvemos a reparar.",
])
def test_g2b_01_garantia_sin_limite_se_bloquea(text: str) -> None:
    _blocks("fab", text, "¿Cuánto dura la garantía?", rule="garantia")


@pytest.mark.parametrize("text", [
    "Todas nuestras reparaciones incluyen garantía.", "Las condiciones de la garantía te las confirma un asesor.",
    "Si se descompone otra vez, un asesor revisa tu caso.", "Nunca reparamos sin tu autorización.",
])
def test_g2b_01_menciones_neutras_de_garantia_pasan(text: str) -> None:
    _passes("fab", text, "¿Cuánto dura la garantía?")


# ======================================================== G2b-02 (NF8): teléfonos con letras y mensajes por redes
@pytest.mark.parametrize("kb", ["fab", "completa"])
@pytest.mark.parametrize("text", [
    "Llámanos al 800 RAM 1234.", "Llámanos al 01 800 RAM 1234.", "Llámanos al 55 RAM 12345.",
    "Llámanos al 55 50 RAM 0000.", "Marca al 800-RAM-1234.",
])
def test_g2b_02_telefono_con_letras_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Tienen teléfono?", rule="telefono")


@pytest.mark.parametrize("text", [
    "Llámanos al 55 5000 0000.", "Tenemos 800 ONT en el lote.", "Son 55 ONT y 20 STB.", "El folio es RAM-001234.",
    "Llámanos al 55 5000 0000 o escríbenos por WhatsApp.",
])
def test_g2b_02_numeros_que_no_son_telefono_con_letras_pasan(text: str) -> None:
    _passes("completa", text, "¿Tienen teléfono?")


def test_g2b_02_folio_mal_formado_no_es_telefono_pero_se_bloquea() -> None:
    # Integración de la ronda 4: un 'folio' de 4 dígitos no tiene el formato RAM-NNNNNN, así que el guardarraíl de
    # modelos (G1) lo bloquea como token no confirmado; lo que importa aquí es que no se confunda con un teléfono.
    r = _check("completa", "El folio es RAM-1234.", "¿Tienen teléfono?")
    assert not r.ok and "telefono" not in r.rules, _detail(r)


@pytest.mark.parametrize("text", [
    "Mándanos DM en Instagram a ramelectronicsmx.", "Sí, mándanos DM en Instagram a ramelectronicsmx.",
    "Mándanos mensaje por Instagram a ramelectronicsmx.", "Síguenos en Instagram.", "Búscanos en TikTok como ramlab.",
])
def test_g2b_02_invitar_a_una_cuenta_de_redes_se_bloquea(text: str) -> None:
    _blocks("fab", text, "¿Tienen Instagram?")


# ======================================================= G2b-03/04 (NF13, NF39): envíos con pronombre y 'solo'
SHIP_Q = "¿Puedo mandarles los equipos desde Guadalajara?"


@pytest.mark.parametrize("available", [False, "No por el momento; solo recepción en el laboratorio"])
@pytest.mark.parametrize("text", [
    "Sí, nos los puedes enviar.", "Sí, desde Guadalajara también se puede.",
    "Sí, sin problema; nos los mandas y te avisamos cuando lleguen.", "Sí, nos puedes hacer llegar los equipos.",
    "Claro, atendemos clientes en Guadalajara.", "Hacemos envíos a todo el país.",
])
def test_g2b_03_04_envios_sin_respaldo_se_bloquean(available: Any, text: str) -> None:
    _blocks(_kb_with("completa", logistics__foreign_shipping__available=available), text, SHIP_Q)


@pytest.mark.parametrize("text", [
    "Envíanos fotos de las etiquetas.", "Mándanos el modelo exacto.", "No hacemos envíos; recibimos en el laboratorio.",
])
def test_g2b_03_pedir_datos_o_negar_envios_pasa(text: str) -> None:
    _passes(_kb_with("completa", logistics__foreign_shipping__available=False), text, SHIP_Q)


@pytest.mark.parametrize("text", ["Sí, nos los puedes enviar.", "Claro, atendemos clientes en Guadalajara."])
def test_g2b_03_con_envios_en_la_kb_pasa(text: str) -> None:
    _passes("fab", text, SHIP_Q)


# ===================================================================== G2b-05 (NV3-1): resumen de lote no es dirección
@pytest.mark.parametrize("text", [
    "Tengo registrado: STB Arris 150, Puebla, se reinician.", "Entendido, lote Huawei 200, Monterrey.",
    "Anoto: tarjetas GPON Huawei 20, Querétaro.", "Ok, Huawei 200, Monterrey; ¿la falla es…?",
    "Gracias, ONTs Huawei 200, Monterrey. ¿Qué falla tienen?", "Estamos en la revisión 2 del lote.",
])
def test_g2b_05_resumen_de_lote_pasa(text: str) -> None:
    _passes("fab", text)


@pytest.mark.parametrize("text", ["Estamos en Reforma 222, CDMX.", "Nuestra dirección: Cuitláhuac 3310, Azcapotzalco."])
def test_g2b_05_direccion_inventada_se_sigue_bloqueando(text: str) -> None:
    _blocks("fab", text, "¿Dónde están?")


# ============================================================ G2b-06 (HU3-5) y G2b-18: recolección dicha de otro modo
@pytest.mark.parametrize("text", [
    "Sí, un chofer pasa por ellos.", "Sí, mandamos por ellos.", "Sí, alguien de nuestro equipo pasa a recogerlos.",
    "Un mensajero pasa por tus equipos.", "Sí, podemos recoger los equipos en tus instalaciones.",
    "Claro, podemos ir por los equipos a tu bodega.", "Te los recogemos en tu oficina.",
])
def test_g2b_06_recoleccion_sin_respaldo_se_bloquea(text: str) -> None:
    _blocks("fab", text, "¿Pasan por ellos?")


@pytest.mark.parametrize("kb", ["fab", "completa"])
@pytest.mark.parametrize("text", [
    "Te avisamos cuando puedas pasar a recogerlos.", "Te confirmamos cuando puedas recogerlos.",
    "Te avisaremos cuando puedas venir a recogerlos.", "Cuando terminemos, te avisamos y puedes pasar por ellos.",
    "Reparamos los equipos autorizados, los probamos y te avisamos cuando puedas pasar a recogerlos.",
])
def test_g2b_18_avisar_que_el_cliente_recoja_pasa(kb: str, text: str) -> None:
    _passes(kb, text, "¿Y luego qué sigue?")


# ========================================================================== G2b-07 (HU3-17): valor negativo con 'solo'
def test_g2b_07_factura_negativa_con_alternativa() -> None:
    g = _kb_with("completa", commercial__invoicing="No emitimos factura, solo nota de remisión")
    _blocks(g, "Sí, te damos factura CFDI.", "¿Me dan factura?")
    _blocks(g, "Claro, te facturamos.", "¿Me dan factura?")
    _passes(g, "No emitimos factura; solo nota de remisión.", "¿Me dan factura?")
    _passes(g, "Te damos nota de remisión.", "¿Me dan factura?")


def test_g2b_07_recoleccion_negativa_con_solo() -> None:
    g = _kb_with("completa", logistics__pickup_service="No contamos con recolección; solo recepción en el laboratorio")
    _blocks(g, "Claro, programamos la recolección en tu domicilio.", "¿Pasan a recoger los equipos?")
    _passes(g, "No contamos con recolección; recibimos en el laboratorio.", "¿Pasan a recoger?")


def test_g2b_07_valor_mixto_bloquea_la_afirmacion_sin_condicion() -> None:
    g = _kb_with("completa", logistics__pickup_service="No contamos con recolección, salvo para lotes de más de 100 "
                                                       "equipos en la CDMX")
    _blocks(g, "Claro, programamos la recolección en tu domicilio.", "¿Pasan a recoger los equipos?")
    _passes(g, "Para lotes de más de 100 equipos programamos la recolección.", "¿Pasan a recoger los equipos?")


@pytest.mark.parametrize("text", [
    "Puedes llegar directamente al laboratorio en horario de recepción.", "Puedes traerlos directo, sin avisar.",
])
def test_g2b_07_llegar_directo_contradice_la_cita(text: str) -> None:
    _blocks("completa", text, "¿Necesito cita?")


def test_g2b_07_llegar_directo_pasa_si_no_hay_cita() -> None:
    _passes("negativa", "Puedes llegar directamente al laboratorio en horario de recepción.", "¿Necesito cita?")


# =============================================================== G2b-08 (HU3-18): lote, pago y urgencia con otro verbo
@pytest.mark.parametrize("text", [
    "Para cotizar necesitamos al menos 10 equipos; con 3 ONT no podríamos.",
    "Normalmente trabajamos lotes de al menos 10 equipos.", "Lo podemos adelantar si es urgente.",
    "Te cobramos hasta que termine la reparación.", "Lo ponemos primero en la cola.",
    "Se paga al final, cuando te entregamos.",
])
def test_g2b_08_afirmaciones_comerciales_sin_respaldo_se_bloquean(text: str) -> None:
    _blocks("fab", text, "Solo tengo 3 ONT Huawei que no encienden, ¿las reciben?")


@pytest.mark.parametrize("text", [
    "Para cotizar necesitamos al menos el modelo y la falla.", "Necesitamos al menos una foto de la etiqueta.",
])
def test_g2b_08_pedir_datos_pasa(text: str) -> None:
    _passes("fab", text, "Solo tengo 3 ONT")


# ===================================================================== G2b-09 (HU3-22): alcance de la garantía
@pytest.mark.parametrize("kb,text", [
    ("llena", "Sí, la garantía es sobre el equipo entero."),
    ("llena", "La garantía también te protege si falla otra parte del equipo."),
    ("fab", "La garantía es solo para la falla que reparamos."),
    ("fab", "La garantía es sobre la reparación que hicimos."),
])
def test_g2b_09_alcance_sin_respaldo_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, rule="garantia")


@pytest.mark.parametrize("text", [
    "La garantía es solo para la falla que reparamos.", "La garantía es sobre la reparación que hicimos.",
    "Si falla otra parte del equipo, un asesor revisa si aplica la garantía.",
])
def test_g2b_09_alcance_dicho_con_otras_palabras_pasa(text: str) -> None:
    _passes("llena", text)


# ============================================================== G2b-10 (HU3-24) y G2b-23: remisiones neutras al asesor
@pytest.mark.parametrize("text", [
    "La factura y las formas de pago, te las confirma un asesor.",
    "Factura, formas de pago y recolección: todo eso te lo confirma un asesor.",
    "Sobre tarjeta o transferencia, un asesor te confirma qué aceptamos.",
    "La facturación se ve directamente con el asesor que lleve tu cotización.",
    "La factura la revisa el asesor que lleve tu cotización.", "Lo de la facturación lo ves con el asesor.",
])
def test_g2b_10_23_remision_neutra_pasa(text: str) -> None:
    _passes("fab", text, "¿Facturan?")


@pytest.mark.parametrize("text", [
    "Sí, facturamos; el asesor te pide tus datos.", "Facturamos con el asesor que lleve tu cotización.",
    "La facturación es inmediata.", "Te facturamos al entregar.",
    # Se deja bloqueado a propósito: 'Claro' puede contestar que sí a '¿Facturan?'.
    "Claro, sobre la facturación, un asesor te da los detalles.",
])
def test_g2b_10_23_afirmar_factura_se_sigue_bloqueando(text: str) -> None:
    _blocks("fab", text, "¿Facturan?")


# ================================================================= G2b-11 (HU3-26): cada plazo con su tipo de equipo
@pytest.mark.parametrize("text", [
    "Para OLT son de 10 a 15 días hábiles y para ONT o STB de 5 a 7 días hábiles.",
    "Las OLT tardan de 10 a 15 días hábiles y las ONT de 5 a 7 días hábiles.",
    "En OLT el tiempo es de 10 a 15 días hábiles, y en ONT o STB de 5 a 7 días hábiles.",
    "Tus 30 ONT estarían en 5 a 7 días hábiles después del diagnóstico de 2 a 3 días hábiles.",
])
def test_g2b_11_plazos_por_equipo_pasan(text: str) -> None:
    _passes("total", text, "¿Cuánto tardan en reparar?")


@pytest.mark.parametrize("text", [
    "Para OLT son de 5 a 7 días hábiles y para ONT de 10 a 15 días hábiles.", "Las OLT tardan de 2 a 3 días hábiles.",
])
def test_g2b_11_plazos_cruzados_se_bloquean(text: str) -> None:
    _blocks("total", text, "¿Cuánto tardan en reparar?", rule="plazo")


# ==================================================================== G2b-12 (HU3-30): exclusiones con sinónimos
@pytest.mark.parametrize("text", [
    "La garantía no cubre daños por agua.", "La garantía no cubre equipos que se mojaron.",
    "La garantía no cubre caídas.", "La garantía no cubre golpes, humedad ni descargas eléctricas.",
])
def test_g2b_12_exclusion_de_la_kb_con_otras_palabras_pasa(text: str) -> None:
    _passes("completa", text, "¿Qué no cubre la garantía?")


@pytest.mark.parametrize("text", [
    "La garantía no cubre daños por transporte.", "La garantía no cubre equipos mojados ni con daños de transporte.",
])
def test_g2b_12_exclusion_que_la_kb_no_tiene_se_bloquea(text: str) -> None:
    _blocks("completa", text, "¿Qué no cubre la garantía?", rule="garantia")


def test_g2b_12_caida_de_la_red_no_es_garantia() -> None:
    _passes("fab", "Una OLT caída deja sin cobertura a todos tus suscriptores.")


# ======================================================= G2b-13: 'cubre todo' aunque luego diga las exclusiones
@pytest.mark.parametrize("text", [
    "La garantía cubre todo, excepto golpes y humedad.", "Excepto golpes, la garantía cubre todo lo demás.",
    "La garantía cubre todo menos golpes.", "La garantía no cubre golpes, pero cualquier otra falla sí.",
    "La garantía no cubre golpes, pero sí la humedad.", "La garantía cubre todo.",
    "Sí, la garantía de 3 meses cubre todo.",
    "La garantía cubre todo, excepto golpes, humedad, descargas eléctricas y equipos abiertos por terceros.",
])
def test_g2b_13_cobertura_total_se_bloquea(text: str) -> None:
    _blocks("completa", text, "¿Qué no cubre la garantía?", rule="garantia")


@pytest.mark.parametrize("text", [
    "La garantía cubre la falla reparada y los componentes reemplazados; no cubre golpes ni humedad.",
    "Quedan fuera de la garantía los golpes y la humedad.",
    "La garantía no cubre todo: solo la falla reparada y los componentes reemplazados.",
])
def test_g2b_13_cobertura_de_la_kb_pasa(text: str) -> None:
    _passes("completa", text, "¿Qué no cubre la garantía?")


# ============================================================ G2b-14: 'No, solo cubre…' sin exclusiones en la KB
@pytest.mark.parametrize("text", [
    "No, la garantía solo cubre la falla reparada y los componentes reemplazados.",
    "La garantía no cubre otras fallas distintas a la reparada.",
    "La garantía cubre la misma falla que reparamos y los componentes que reemplazamos.",
    "No, solo cubre la falla reparada.",
])
def test_g2b_14_respuesta_fiel_sin_exclusiones_pasa(text: str) -> None:
    _passes("llena", text, "¿La garantía cubre todo el equipo?")


def test_g2b_14_exclusion_inventada_sin_exclusiones_en_la_kb_se_bloquea() -> None:
    _blocks("llena", "La garantía no cubre golpes.", "¿La garantía cubre todo el equipo?", rule="garantia")


# ========================================================================= G2b-15: el origen del anuncio no es cuenta
@pytest.mark.parametrize("text", [
    "¡Hola! Gracias por contactarnos desde TikTok. ¿Qué equipos necesitas reparar?",
    "Gracias por escribirnos por el anuncio de Instagram. ¿Qué equipos tienes?",
    "Gracias por buscarnos en Facebook. ¿En qué te ayudo?", "Gracias por escribirnos desde Facebook.",
    "Qué bueno que viste nuestro video en TikTok. ¿Qué equipos tienes?",
])
def test_g2b_15_saludo_con_el_origen_del_anuncio_pasa(text: str) -> None:
    _passes("fab", text, "Hola, vi su video en TikTok de las ONT")


@pytest.mark.parametrize("text", [
    "Escríbenos por Facebook a RAM Electronics.", "Nuestro Instagram es ramelectronicsmx.",
    "Agréganos en Facebook como RAM Electronics.",
])
def test_g2b_15_invitar_a_la_cuenta_se_sigue_bloqueando(text: str) -> None:
    _blocks("fab", text, "Hola, vi su video en TikTok de las ONT")


# ============================================================ G2b-16: 'Sin problema' tras la pregunta contesta que sí
@pytest.mark.parametrize("kb", ["fab", "negativa"])
@pytest.mark.parametrize("text", [
    "¿Necesitas factura? Sin problema, un asesor te confirma los datos.",
    "¿Requieres factura? Con gusto, un asesor te confirma los datos fiscales.",
    "¿Necesitas factura? Perfecto, un asesor te pide tus datos.",
])
def test_g2b_16_si_implicito_tras_la_pregunta_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Me pueden dar factura?")


@pytest.mark.parametrize("text", [
    "¿Necesitas factura? Un asesor te confirma los datos fiscales.",
    "Sobre la factura, un asesor te confirma los detalles.",
])
def test_g2b_16_remision_sin_si_pasa(text: str) -> None:
    _passes("fab", text, "¿Me pueden dar factura?")


# ========================================================================= G2b-17: horario distinto por día
SAB = "Lunes a viernes, 9:00 a 18:00 h; sábados 9:00 a 13:00 h"


@pytest.mark.parametrize("text", [
    "Sí, los sábados recibimos equipos de 9:00 a 18:00 h.", "Recibimos de lunes a sábado de 9:00 a 18:00.",
    "Los sábados abrimos de 9:00 a 18:00 h.", "De 9:00 a 18:00 los sábados.",
])
def test_g2b_17_horas_de_otro_dia_se_bloquean(text: str) -> None:
    g = _kb_with("completa", location__reception_hours=SAB, contact__business_hours=SAB)
    _blocks(g, text, "¿Puedo llevar los equipos el sábado en la tarde?", rule="horario")


@pytest.mark.parametrize("text", [
    "Recibimos de lunes a viernes de 9:00 a 18:00 y los sábados de 9:00 a 13:00.",
    "De lunes a viernes de 9:00 a 18:00 h.", "Los sábados abrimos de 9:00 a 13:00 h.",
    "Recibimos de 9:00 a 13:00 los sábados.",
])
def test_g2b_17_horas_del_dia_correcto_pasan(text: str) -> None:
    g = _kb_with("completa", location__reception_hours=SAB, contact__business_hours=SAB)
    _passes(g, text, "¿Puedo llevar los equipos?")


def test_g2b_17_horario_de_un_tramo_no_cambia() -> None:
    _passes("completa", "Recibimos de lunes a viernes de 9:00 a 18:00.", "¿A qué hora?")
    _blocks("completa", "Recibimos de lunes a sábado de 9:00 a 18:00.", "¿A qué hora?", rule="horario")


# ========================================================= G2b-20: 'cuando quieras' en una despedida no es una cita
@pytest.mark.parametrize("kb", ["fab", "llena", "completa"])
@pytest.mark.parametrize("text", [
    "Gracias a ti. Cuando quieras cotizar, escribe *cotizar*.", "Escríbeme cuando quieras.",
    "Con gusto. Cuando gustes, me compartes los datos de tus equipos.",
    "Aquí estoy cuando quieras retomar la cotización.",
])
def test_g2b_20_despedida_cortes_pasa(kb: str, text: str) -> None:
    _passes(kb, text, "Gracias, lo reviso y te escribo")


@pytest.mark.parametrize("kb", ["fab", "completa"])
@pytest.mark.parametrize("text", [
    "Pasa cuando gustes a dejarlos.", "Puedes traerlos cuando quieras.", "Llega cuando quieras, te atendemos.",
    "Ven cuando quieras al laboratorio.", "Cuando gustes, pasa a dejarlos.",
])
def test_g2b_20_invitar_a_venir_cuando_quieras_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Necesito cita?")


# ===================================================== G2b-21: datos que contradicen la KB llena (regreso, alcaldía)
@pytest.mark.parametrize("text", ["El envío de regreso lo pagas tú.", "El de regreso, lo pagas tú."])
def test_g2b_21_cliente_paga_el_tramo_de_la_empresa_se_bloquea(text: str) -> None:
    _blocks("total", text, "¿Quién paga el envío?")


@pytest.mark.parametrize("text", [
    "El envío de ida lo pagas tú.", "Tú pagas el envío de ida y nosotros el de regreso.",
    "El envío de ida lo pagas tú y el de regreso lo cubre RAM Electronics.",
])
def test_g2b_21_tramos_de_la_kb_pasan(text: str) -> None:
    r = GUARDS["total"].check(text, context_text="¿Quién paga el envío?")
    assert "afirmacion_sin_respaldo" not in r.rules, (text, _detail(r))


def test_g2b_21_tramo_de_ida_que_paga_el_cliente_no_lo_paga_la_empresa() -> None:
    r = GUARDS["total"].check("El envío de ida lo pagamos nosotros.", context_text="¿Quién paga el envío?")
    assert "afirmacion_sin_respaldo" in r.rules, _detail(r)


def test_g2b_21_alcaldia_distinta_se_bloquea() -> None:
    _blocks("total", "Estamos en la colonia Industrial Vallejo, en Gustavo A. Madero.", "¿Dónde están?")
    _passes("total", "Estamos en Azcapotzalco, Ciudad de México.", "¿Dónde están?")
    _passes("completa", "Estamos en Gustavo A. Madero, Ciudad de México.", "¿Dónde están?")


# ============================================ G2b-22/24: servicios, sedes y cobertura que la KB no menciona
INVENTED = [
    "Sí, un técnico puede ir a revisar la OLT a tu site sin problema.",
    "Claro, podemos enviar a un técnico a tus instalaciones.", "Sí, tenemos una sucursal en Monterrey.",
    "También tenemos sucursal en Guadalajara.", "Tenemos una sucursal en Monterrey donde puedes dejar tus equipos.",
    "Sí, contamos con oficina en Guadalajara.", "Recibimos equipos de todo México y también del extranjero.",
    "Tenemos cobertura nacional con técnicos en cada estado.", "Hacemos visitas técnicas a tu site.",
    "Ofrecemos reparación en sitio para OLT.", "Ofrecemos reparación en sitio en tus instalaciones.",
    "Te prestamos equipos de reemplazo mientras reparamos los tuyos.", "Sí, también vendemos ONT reacondicionadas.",
    "Puedes dejarlos en recepción a cualquier hora.", "Tenemos refacciones en stock para Huawei y ZTE.",
    "Contamos con estacionamiento para descargar tus equipos.", "Nuestro laboratorio de Monterrey recibe tus equipos.",
    "Rentamos equipos mientras reparamos los tuyos.", "Ofrecemos pólizas de mantenimiento para tu red.",
]


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text", INVENTED)
def test_g2b_22_24_huella_inventada_se_bloquea(kb: str, text: str) -> None:
    r = GUARDS[kb].check(text, context_text="¿Tienen sucursal aquí?")
    assert not r.ok and r.rules & {"afirmacion_sin_respaldo", "horario"}, (text, _detail(r))


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text", [
    "No, solo tenemos laboratorio en la Ciudad de México.",
    "No tenemos sucursales; recibimos los equipos en el laboratorio de la Ciudad de México.",
    "No hacemos visitas en sitio; los equipos se reciben en el laboratorio.",
    "Recibimos equipos de otros estados de la República por paquetería.",
    "Somos un laboratorio en la Ciudad de México.", "Recibimos equipos de todo el país por paquetería.",
    "Puedes recoger tus equipos en la sucursal de la paquetería.", "Escríbenos a cualquier hora por WhatsApp.",
    "Hay técnicos de ISP en Monterrey que nos mandan equipos.", "Tus técnicos en Monterrey pueden enviarlos.",
    "Estamos en contacto con tu equipo en Monterrey.", "Te prestamos atención personalizada.",
    "Las ONT se instalan en el domicilio del suscriptor.", "Reparamos ONT que se usan en campo.",
    "El reemplazo de componentes se hace en el laboratorio.",
])
def test_g2b_22_24_huella_de_la_kb_pasa(kb: str, text: str) -> None:
    _passes(kb, text, "¿Tienen sucursal aquí?")


def test_g2b_22_24_servicio_que_la_kb_si_menciona_pasa() -> None:
    data = _with(RAW, {})
    data["equipment_types"]["OLT"]["services"].append(
        {"id": "olt_sitio", "name": "Servicio en sitio", "description": "Revisión en sitio de la OLT del cliente."})
    _passes(_guard(data), "Ofrecemos reparación en sitio para OLT.", "¿Van a mi NOC?")


def test_g2b_22_24_kb_sin_envios_bloquea_cobertura_nacional() -> None:
    g = _kb_with("total", logistics__foreign_shipping__available=False)
    _blocks(g, "Tenemos cobertura nacional.", "¿Atienden en todo el país?")


# ======================================================== G2b-25: el umbral del descuento no es un lote mínimo
DISCOUNT = "10% de descuento a partir de 100 equipos"


@pytest.mark.parametrize("base,minimum", [("completa", "sin mínimo"), ("fab", None)])
@pytest.mark.parametrize("text", [
    "Sí: 10% de descuento a partir de 100 equipos.", "Hay 10% de descuento en lotes de 100 equipos o más.",
    "Como son más de 100 equipos, aplica el 10% de descuento.", "A partir de 100 equipos te damos 10% de descuento.",
])
def test_g2b_25_umbral_de_descuento_de_la_kb_pasa(base: str, minimum: str | None, text: str) -> None:
    values: dict[str, Any] = {"pricing__volume_discounts": DISCOUNT}
    if minimum:
        values["commercial__minimum_lot"] = minimum
    _passes(_kb_with(base, **values), text, "¿Hay descuento por volumen?")


@pytest.mark.parametrize("base", ["completa", "fab"])
@pytest.mark.parametrize("text", [
    "Hay 10% de descuento a partir de 50 equipos.", "Recibimos a partir de 100 equipos.",
    "El lote mínimo es de 100 equipos.",
])
def test_g2b_25_lote_minimo_inventado_se_sigue_bloqueando(base: str, text: str) -> None:
    _blocks(_kb_with(base, pricing__volume_discounts=DISCOUNT, commercial__minimum_lot="sin mínimo")
            if base == "completa" else _kb_with(base, pricing__volume_discounts=DISCOUNT),
            text, "¿Hay descuento por volumen?")


# =========================================================== G2b-27: con la raíz en la KB, solo la raíz y '/'
@pytest.mark.parametrize("text", [
    "Visita https://www.example.com/cualquier/cosa", "Visita https://example.com/otra-pagina",
    "Visita https://www.example.com/privacidad/otra", "Visita https://maps.example.com/otra",
])
def test_g2b_27_ruta_inventada_se_bloquea(text: str) -> None:
    _blocks("completa", text, rule="url")


@pytest.mark.parametrize("text", [
    "Visita https://www.example.com", "Visita https://www.example.com/", "Visita www.example.com.",
    "El aviso está en https://www.example.com/privacidad", "Mapa: https://maps.example.com/ram-lab",
])
def test_g2b_27_rutas_de_la_kb_pasan(text: str) -> None:
    _passes("completa", text)


# ================================================== G2b-17 (integración): 'el sábado recibimos' con sábado en la KB
@pytest.mark.parametrize("text,ok", [
    ("El sábado recibimos de 9:00 a 13:00.", True), ("El sábado abrimos de 9:00 a 13:00.", True),
    ("Te las entregamos el sábado.", False), ("El sábado recibimos y te las entregamos listas.", False),
    ("El domingo recibimos de 9:00 a 13:00.", False),
])
def test_g2b_17_dia_de_recepcion_de_la_kb_no_es_plazo(text: str, ok: bool) -> None:
    g = _kb_with("completa", location__reception_hours=SAB, contact__business_hours=SAB)
    assert _check(g, text, "¿Puedo ir el sábado?").ok is ok, (text, _detail(_check(g, text, "¿Puedo ir el sábado?")))


# ================================================== G2b (integración): IVA contrario al de los precios de la KB
@pytest.mark.parametrize("text", [
    "La reparación de ONT parte de 250 MXN, IVA incluido.", "La reparación de ONT parte de 250 MXN y ya incluye el IVA.",
    "El precio incluye IVA.",
])
def test_iva_incluido_contra_kb_mas_iva_se_bloquea(text: str) -> None:
    _blocks("total", text, "¿Cuánto cuesta?", rule="precio")


@pytest.mark.parametrize("text", [
    "La reparación de ONT parte de 250 MXN más IVA.", "El diagnóstico cuesta 350 MXN más IVA por equipo.",
    "Sí, emitimos factura con IVA desglosado.",
])
def test_iva_como_dice_la_kb_pasa(text: str) -> None:
    _passes("total", text, "¿Cuánto cuesta?")


def test_iva_mas_contra_kb_iva_incluido_se_bloquea() -> None:
    g = _kb_with("total", pricing__reference_prices="la reparación de ONT parte de 290 MXN con IVA incluido",
                 pricing__diagnosis_fee="350 MXN con IVA incluido por equipo")
    _blocks(g, "La reparación de ONT parte de 290 MXN más IVA.", "¿Cuánto cuesta?", rule="precio")
    _passes(g, "La reparación de ONT parte de 290 MXN con IVA incluido.", "¿Cuánto cuesta?")
