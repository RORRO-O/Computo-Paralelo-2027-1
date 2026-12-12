"""Quinta ronda, grupo B: la captura de los cinco datos del lead. Cubre el texto libre que no es la falla
(presentaciones, preferencias y datos de contacto), la respuesta del modelo en el turno que registra la solicitud, el
folio inventado a media captura, '¿Cuál es mi folio?' sin modelo y los huecos de la captura local que volvían a pedir
datos ya dados. Cada prueba cita el hallazgo (`_origen`) que cubre."""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import (asks_for_folio, contact_preference_text, deterministic_extract, mentions_folio,
                       speaks_about_self_only)
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_guardrail_ronda4_kb import TOTAL, _with

WHO = "5215550000501"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
QUOTE_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True)
DATA_TURN = agent_turn("Gracias.", intent="dar_datos")
OTHER_TURN = agent_turn("Gracias.", intent="otro")
LOT_NO_SYMPTOM = "Hola, quiero cotizar 50 ONT Huawei HG8245H en Querétaro, Querétaro"
CONFIRMATION = "Listo, registré tu solicitud con folio"


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any, default: Any = None) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite `default` (o el último)."""
    it = itertools.chain(turns, itertools.repeat(default if default is not None else turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def talk(c: Any, *msgs: str, who: str = WHO) -> list[Any]:
    return [c.agent.handle_message(who, m) for m in msgs]


def conv(c: Any, who: str = WHO) -> Any:
    return c.db.get_conversation(who, "whatsapp")


def leads(c: Any) -> list[dict[str, Any]]:
    with c.db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM leads ORDER BY id").fetchall()]


def lead_notice(c: Any) -> str:
    files = sorted(c.settings.notifications_dir.glob("lead_*.md"))
    return files[-1].read_text(encoding="utf-8") if files else ""


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base y su propia carpeta de avisos; `kb` elige la KB: 'fab' (la entregada), 'llena'
    (filled_kb_data) o 'total' (todos los datos del negocio llenos)."""
    counter = itertools.count()

    def _make(llm: Any = None, kb: str = "fab") -> Any:
        d = tmp_path / f"c{next(counter)}"
        d.mkdir(parents=True)
        kb_path = KB_PATH
        if kb != "fab":
            kb_path = d / "kb.json"
            data = filled_kb_data(_RAW) if kb == "llena" else _with(_RAW, TOTAL)
            kb_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return make_container(llm=llm, kb_path=kb_path, db_path=d / "leads.db", notifications_dir=d / "notificaciones")
    return _make


def both_modes(fresh: Any, *llm_turns: Any, kb: str = "fab") -> list[Any]:
    """Un contenedor sin modelo (KB local) y otro con el modelo simulado (por defecto: cotizar y después 'otro')."""
    llm = scripted(*llm_turns) if llm_turns else scripted(QUOTE_TURN, default=OTHER_TURN)
    return [fresh(kb=kb), fresh(llm=llm, kb=kb)]


# ================================================================ conversaciones#6: texto libre que no es la falla
PRESENTATIONS = [
    "Mi nombre es Laura, de compras", "Soy Juan Pérez de ISP Ejemplo", "Me llamo Ana, soy de compras",
    "Habla el Ing. Ruiz de Cable Ejemplo", "Buenas tardes, soy Laura de compras, encargada de sistemas",
    "Atentamente, Juan Hidalgo", "Me llamo Ana y soy de compras", "le escribe el Lic. Morales",
]
CONTACT_TEXTS = [
    "No me llamen, mándenme la cotización por correo a compras@example.com", "mi correo es compras@example.com",
    "Mi teléfono es 55 1234 5678", "Prefiero que me escriban por WhatsApp", "Escríbanme al correo ventas@example.org",
    "No me llamen en la mañana, mejor en la tarde", "Mejor por correo", "mi cel 5512345678",
    "No me llamen, estoy manejando", "no me llamen mañana",
]


@pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["fab", "llena"])
@pytest.mark.parametrize("text", PRESENTATIONS + CONTACT_TEXTS)
def test_presentacion_o_contacto_no_es_la_falla(text: str, kb: KnowledgeBase) -> None:  # conversaciones#6
    assert "symptoms" not in deterministic_extract(text, kb, "symptoms"), text
    assert speaks_about_self_only(text), text


@pytest.mark.parametrize("text", ["No me hablen orita", "no me contacten esta semana", "Ahorita no puedo contestar",
                                  "Ahorita no puedo contestar, ando en carretera", "Ahorita no puedo",
                                  "No me llamen todavía"])
def test_pedir_que_esperen_no_es_la_falla(text: str) -> None:  # conversaciones#6 (esperas de asks_to_wait, A1)
    for kb in (KB, KB_FILLED):
        assert "symptoms" not in deterministic_extract(text, kb, "symptoms"), text
    # control: 'no puedo hablar' con el equipo de por medio sí describe la falla
    assert deterministic_extract("No puedo hablar por el puerto de voz", KB, "symptoms").get("symptoms")


@pytest.mark.parametrize("text", CONTACT_TEXTS)
def test_preferencia_o_dato_de_contacto_se_reconoce(text: str) -> None:  # conversaciones#6
    assert contact_preference_text(text) == " ".join(text.split()), text


@pytest.mark.parametrize("text, expected", [
    ("Soy Juan, no encienden", "no encienden"),
    ("Mi nombre es Laura. No encienden desde la tormenta", "No encienden desde la tormenta"),
    ("Soy nuevo en esto pero no encienden", "no encienden"),
    ("Soy Juan, las pantallas se ven rayadas", "las pantallas se ven rayadas"),
    ("No encienden", "No encienden"), ("Se reinician solos cada rato", "Se reinician solos cada rato"),
    ("El puerto de teléfono no da tono", "El puerto de teléfono no da tono"),
    ("Se reinician en la tarde", "Se reinician en la tarde"), ("Se apagan en la noche", "Se apagan en la noche"),
    ("Las luces parpadean raro", "Las luces parpadean raro"),
    ("Se cuelgan en la IP 192.168.100.1", "Se cuelgan en la IP 192.168.100.1"),
])
def test_la_falla_real_se_conserva(text: str, expected: str) -> None:  # conversaciones#6 (controles)
    for kb in (KB, KB_FILLED):
        assert deterministic_extract(text, kb, "symptoms").get("symptoms") == expected, text
    assert not speaks_about_self_only(text) and contact_preference_text(text) is None, text


@pytest.mark.parametrize("text", ["Prefiero repararlas que comprar nuevas", "Mejor que me las reparen",
                                  "Mejor por paquetería", "Mejor las mando por paquetería", "Prefiero no decir",
                                  "Se reinician en la tarde", "No dan tono en el puerto de teléfono",
                                  "Se traban con el firmware 20230115"])
def test_no_toda_preferencia_es_de_contacto(text: str) -> None:  # conversaciones#6 (controles)
    assert contact_preference_text(text) is None, text


@pytest.mark.parametrize("text", PRESENTATIONS[:5])
def test_presentacion_a_media_captura_no_registra_ni_cuenta_como_fallo(fresh: Any, text: str) -> None:
    # conversaciones#6: en los dos modos, la presentación no se guarda como falla ni se agradece como dato
    for c in both_modes(fresh):
        r = talk(c, LOT_NO_SYMPTOM, text)[-1]
        assert not leads(c) and r.lead_id is None, r.text
        assert "falla principal o síntomas" in r.text and "lo anoto" not in r.text, r.text
        assert not any(n.startswith("fallos:") for n in conv(c).notes), conv(c).notes
        r = talk(c, "no encienden")[-1]
        assert r.text.startswith(CONFIRMATION) and leads(c)[0]["symptoms"] == "no encienden", r.text


@pytest.mark.parametrize("text", CONTACT_TEXTS[:6])
def test_preferencia_a_media_captura_viaja_en_el_resumen(fresh: Any, text: str) -> None:  # conversaciones#6
    for c in both_modes(fresh):
        r = talk(c, LOT_NO_SYMPTOM, text)[-1]
        assert not leads(c), r.text
        assert msg.contact_preference_captured() in r.text and "falla principal o síntomas" in r.text, r.text
        r = talk(c, "Se reinician solos cada rato")[-1]
        assert r.text.startswith(CONFIRMATION), r.text
        assert msg.contact_preference_captured(registered=True) in r.text, r.text
        assert leads(c)[0]["symptoms"] == "Se reinician solos cada rato"
        notice = lead_notice(c)
        assert "Preferencia o dato de contacto que escribió el prospecto: «" in notice, notice
        assert " ".join(text.split()) in notice, notice


def test_preferencia_y_falla_en_el_mismo_mensaje(fresh: Any) -> None:  # conversaciones#6 (control)
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN):
        r = talk(c, LOT_NO_SYMPTOM, "No encienden. Mejor escríbanme por WhatsApp")[-1]
        assert r.text.startswith(CONFIRMATION) and leads(c)[0]["symptoms"] == "No encienden", r.text
        assert "Mejor escríbanme por WhatsApp" in lead_notice(c)


def test_el_modelo_no_cuela_la_presentacion_como_falla(fresh: Any) -> None:  # conversaciones#6, modo LLM
    # el modelo extrae la presentación como síntoma: no se guarda
    llm = scripted(QUOTE_TURN, agent_turn("Mucho gusto, Laura.", intent="dar_datos",
                                          symptoms="Mi nombre es Laura, de compras"))
    c = fresh(llm=llm)
    r = talk(c, LOT_NO_SYMPTOM, "Mi nombre es Laura, de compras")[-1]
    assert not leads(c) and "falla principal o síntomas" in r.text, r.text
    # control: con la intención 'otro' y sin síntoma extraído, una falla libre sí se toma
    c = fresh(llm=scripted(QUOTE_TURN, default=OTHER_TURN))
    r = talk(c, LOT_NO_SYMPTOM, "Se reinician solos cada rato")[-1]
    assert leads(c) and leads(c)[0]["symptoms"] == "Se reinician solos cada rato", r.text


# =========================================== integracion#3: la respuesta del modelo en el turno que registra
@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("reply", ["¡Gracias! Con estos datos un asesor te contactará en breve.",
                                   "¡Listo! Tu folio es RAM-000001.", "¡Listo! Tu folio es RAM-004512.",
                                   "Gracias. Un asesor te llamará hoy mismo.", "Gracias. La garantía es de por vida."])
def test_el_registro_no_lleva_una_plantilla_que_lo_contradiga(fresh: Any, kb: str, reply: str) -> None:
    # integracion#3: el cliente solo da su ciudad; lo que el guardarraíl bloqueó no se sustituye por una plantilla
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn(reply, intent="dar_datos")), kb=kb)
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", "Puebla, Puebla")[-1]
    assert r.text.startswith(CONFIRMATION + " *RAM-000001*"), r.text
    for bad in ("No encuentro una solicitud", "no tengo un tiempo de respuesta", "escribe *asesor*", "RAM-004512",
                "de por vida", "hoy mismo"):
        assert bad not in r.text, (bad, r.text)


@pytest.mark.parametrize("kb", ["fab", "total"])
def test_el_registro_con_pregunta_conserva_la_respuesta_segura(fresh: Any, kb: str) -> None:  # integracion#3
    # control: si el cliente preguntó algo, la respuesta segura a su pregunta sí va, antes de la confirmación
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn("Tardamos 2 días y un asesor te llamará hoy.",
                                                  intent="pregunta_tiempo")), kb=kb)
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", "Puebla, Puebla. ¿Cuánto tardan?")[-1]
    assert r.text.startswith(msg.safe_reply({"plazo"}, KB, lead_registered=True)), r.text
    assert CONFIRMATION in r.text and "2 días" not in r.text and "hoy" not in r.text, r.text
    # y una respuesta válida ya con la solicitud registrada ('Tu folio es RAM-000001') se conserva
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn("Tu folio es RAM-000001.", intent="otro")), kb=kb)
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden", "Puebla, Puebla. ¿Me pasas mi folio?")[-1]
    assert r.text.startswith("Tu folio es RAM-000001.\n\n" + CONFIRMATION), r.text


# ================================ verif-G2a-new#5 y conversaciones#14: folio inventado a media captura
def test_plantilla_de_folio_a_media_captura_sin_cotizar() -> None:  # verif-G2a-new#5
    for kb in (KB, KB_FILLED):
        text = msg.safe_reply({"folio"}, kb, [], capturing=True)
        assert "*cotizar*" not in text and text == msg.folio_not_found_in_capture()
        # control: fuera de la captura la plantilla sigue ofreciendo *cotizar*
        assert "*cotizar*" in msg.safe_reply({"folio"}, kb, [])


def test_folio_que_menciona_el_cliente_a_media_captura(fresh: Any) -> None:  # verif-G2a-new#5
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn("Tu folio es RAM-000777.", intent="otro")))
    r = talk(c, "Quiero cotizar ONT Huawei HG8245H que no encienden", "¿me das mi folio RAM-000777?")[-1]
    assert r.text.startswith(msg.folio_not_found_in_capture()), r.text
    assert "*cotizar*" not in r.text and "RAM-000777" not in r.text and conv(c).stage == "capturing", r.text


@pytest.mark.parametrize("reply", ["Listo. Tu folio es RAM-004512 y el diagnóstico es gratis.",
                                   "Tu folio es RAM-004512.", "Perfecto, ya quedó tu folio RAM-000123."])
def test_folio_inventado_sin_que_el_cliente_lo_mencione(fresh: Any, reply: str) -> None:  # conversaciones#14
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn(reply, intent="dar_datos")))
    r = talk(c, "Quiero cotizar ONT Huawei HG8245H que no encienden", "Querétaro, Querétaro")[-1]
    assert "folio" not in r.text.lower() and "*cotizar*" not in r.text, r.text
    assert r.text.startswith("Gracias, lo anoto.") and "cantidad de unidades" in r.text, r.text
    assert conv(c).slots["location"] == "Querétaro, Querétaro"


@pytest.mark.parametrize("kb", ["fab", "llena"])
def test_plantilla_ajena_al_mensaje_no_se_antepone(fresh: Any, kb: str) -> None:  # conversaciones#14
    # 'tengo 40' y un modelo que inventa garantía: ni la garantía ni una plantilla de otro tema
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn("Perfecto, 40 equipos. La garantía es de por vida.",
                                                  intent="dar_datos")), kb=kb)
    r = talk(c, "Quiero cotizar ONT Huawei HG8245H que no encienden", "tengo 40")[-1]
    assert r.text.startswith("Gracias, lo anoto.") and "garant" not in r.text.lower(), r.text
    assert "tiempos" not in r.text.lower() and conv(c).slots["quantity"] == 40, r.text


def test_pregunta_a_media_captura_conserva_la_plantilla(fresh: Any) -> None:  # conversaciones#14 (control)
    c = fresh(llm=scripted(QUOTE_TURN, agent_turn("Sí, la garantía es de por vida.", intent="pregunta_garantia")))
    r = talk(c, "Quiero cotizar ONT Huawei HG8245H que no encienden", "¿Tienen garantía?")[-1]
    assert r.text.startswith(msg.safe_reply({"garantia"}, KB, question="¿Tienen garantía?")), r.text
    assert "de por vida" not in r.text, r.text


# ======================================================= conversaciones#11: '¿Cuál es mi folio?' sin modelo
FOLIO_ASKS = ["¿Cuál es mi folio?", "cual es mi folio", "¿qué folio me tocó?", "¿me recuerdas el número de folio?",
              "me pasas mi folio porfa", "¿Cuál es el folio de mi solicitud?", "¿y mi folio?", "no encuentro mi folio"]
LOT = "Quiero cotizar 40 ONT ZTE F660 que se reinician, en León, Guanajuato"


@pytest.mark.parametrize("text", FOLIO_ASKS)
def test_cual_es_mi_folio_en_kb_local(fresh: Any, text: str) -> None:  # conversaciones#11
    assert asks_for_folio(text), text
    c = fresh()
    r = talk(c, LOT, text)[-1]
    assert r.text == msg.folios_reminder(["RAM-000001"]), r.text


def test_cual_es_mi_folio_con_varias_solicitudes_y_una_cancelada(fresh: Any) -> None:  # conversaciones#11
    c = fresh()
    talk(c, LOT, "cotizar", "Quiero cotizar 10 OLT Huawei MA5800 que no encienden, en Puebla, Puebla")
    r = talk(c, "¿Cuál es mi folio?")[-1]
    assert r.text == msg.folios_reminder(["RAM-000001", "RAM-000002"]), r.text
    with c.db.connect() as con:
        con.execute("UPDATE leads SET status = 'cancelado_por_cliente' WHERE id = 1")
    r = talk(c, "¿Cuál es mi folio?")[-1]
    assert "RAM-000002" in r.text and "RAM-000001" not in r.text, r.text


def test_cual_es_mi_folio_con_modelo_que_inventa_otro(fresh: Any) -> None:  # conversaciones#11
    c = fresh(llm=scripted(QUOTE_TURN, DATA_TURN, agent_turn("Tu folio es RAM-009999.", intent="otro")))
    talk(c, LOT)
    r = talk(c, "¿Cuál es mi folio?")[-1]
    assert "RAM-000001" in r.text and "RAM-009999" not in r.text, r.text


@pytest.mark.parametrize("text", ["¿El folio sirve para rastrear el envío?", "¿Para qué sirve el folio?",
                                  "Gracias, ya tengo el folio", "Quiero cotizar otro lote"])
def test_otras_menciones_del_folio_no_piden_el_recordatorio(text: str) -> None:  # conversaciones#11 (controles)
    assert not asks_for_folio(text), text


def test_menciones_de_folio() -> None:  # conversaciones#14
    assert mentions_folio("mi folio es RAM-000777") and mentions_folio("¿y el folio?") and mentions_folio("ram 000777")
    assert not mentions_folio("Querétaro, Querétaro") and not mentions_folio("tengo 40")


# ======================================================= conversaciones#13: huecos de la captura local
@pytest.mark.parametrize("text, awaiting, expected", [
    ("ZTE F670L, son 80", None, {"brand_model": "ZTE F670L", "quantity": 80}),
    ("Huawei HG8245H, son 80", "quantity", {"brand_model": "Huawei HG8245H", "quantity": 80}),
    ("ZTE F670L, tenemos 80", "brand_model", {"brand_model": "ZTE F670L", "quantity": 80}),
    ("Huawei, son 80", "brand_model", {"brand_model": "Huawei", "quantity": 80}),
    ("Huawei son 80", "brand_model", {"brand_model": "Huawei", "quantity": 80}),
    # controles: una corrección, un precio, una negación o algo que no es marca antes de la cantidad
    ("Huawei son 80 de esos", "brand_model", {}),
    ("Ay perdón, son 30", "symptoms", {}),  # la corrección la resuelve la captura, no es la falla
    ("oops son 30", "location", {}),  # ni la ciudad
    ("Ya no son 80", "brand_model", {}),
    ("Por equipo son 450.", "brand_model", {}),
    ("Con IVA serían 522.", None, {}),
    ("Es un lote de 2018, son 40", None, {}),
])
def test_cantidad_al_final_tras_la_marca(text: str, awaiting: str | None, expected: dict[str, Any]) -> None:
    # conversaciones#13 (1) y (2)
    for kb in (KB, KB_FILLED):
        out = deterministic_extract(text, kb, awaiting)
        assert {k: v for k, v in out.items() if k in ("brand_model", "quantity", "symptoms", "location")} == expected, \
            (text, out)


@pytest.mark.parametrize("answer", ["ZTE F670L, son 80", "Huawei, son 80"])
def test_marca_y_cantidad_en_la_captura_local(fresh: Any, answer: str) -> None:  # conversaciones#13 (1) y (2)
    c = fresh()
    r = talk(c, "Quiero cotizar ONT", answer)[-1]
    slots = conv(c).slots
    assert slots["quantity"] == 80 and slots["brand_model"] == answer.split(",")[0], slots
    assert "cantidad de unidades" not in r.text, r.text


@pytest.mark.parametrize("answer", ["50", "unos 50", "50 piezas", "son 50"])
def test_numero_suelto_con_la_lista_a_la_vista(fresh: Any, answer: str) -> None:  # conversaciones#13 (3)
    c = fresh()
    r = talk(c, "Quiero cotizar", answer)[-1]
    assert conv(c).slots.get("quantity") == 50 and r.text.startswith("Gracias, lo anoto."), r.text
    assert not any(n.startswith("fallos:") for n in conv(c).notes)


def test_numero_suelto_no_es_cantidad_si_ya_la_dio(fresh: Any) -> None:  # conversaciones#13 (3), control
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT", "2018")
    assert conv(c).slots["quantity"] == 20


@pytest.mark.parametrize("next_msg, expected", [
    ("cotizar", {"equipment_type": "STB", "quantity": 50}),
    ("Quiero cotizar las STB", {"equipment_type": "STB", "quantity": 50}),
    ("Quiero cotizar 30 OLT Huawei MA5800 que no encienden", {"equipment_type": "OLT", "quantity": 30}),
])
def test_el_otro_lote_llena_la_siguiente_captura(fresh: Any, next_msg: str, expected: dict[str, Any]) -> None:
    # conversaciones#13 (4): el otro lote que mencionó a media captura no se vuelve a pedir
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN, DATA_TURN, DATA_TURN, QUOTE_TURN):
        talk(c, "Quiero cotizar 20 ONT Huawei HG8245H", "Perdón, igual tengo 50 STB", "no encienden", "Puebla, Puebla")
        assert leads(c) and leads(c)[0]["equipment_type"] == "ONT" and leads(c)[0]["quantity"] == 20
        talk(c, next_msg)
        slots = conv(c).slots
        assert conv(c).stage == "capturing" and {k: slots.get(k) for k in expected} == expected, slots


def test_otro_lote_con_dos_tipos_no_se_adivina(fresh: Any) -> None:  # conversaciones#13 (4), control
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H", "Perdón, igual tengo 50 STB y 10 OLT", "no encienden",
         "Puebla, Puebla", "cotizar")
    assert "equipment_type" not in conv(c).slots and "quantity" not in conv(c).slots, conv(c).slots


def test_pregunta_que_abre_la_captura_conserva_el_equipo(fresh: Any) -> None:  # conversaciones#13 (5)
    c = fresh(llm=scripted(agent_turn("Sí, con gusto te ayudo a cotizar.", intent="pregunta_servicio",
                                      wants_quote=True), default=OTHER_TURN))
    talk(c, "¿Reparan ONT Huawei HG8245H?")
    assert conv(c).slots == {"equipment_type": "ONT", "brand_model": "Huawei HG8245H"}
    # sin modelo: la pregunta y después 'quiero cotizar'
    c = fresh()
    r = talk(c, "¿Reparan ONT Huawei HG8245H?", "quiero cotizar")[-1]
    assert conv(c).slots == {"equipment_type": "ONT", "brand_model": "Huawei HG8245H"}, r.text
    assert "Tipo de equipo" not in r.text, r.text


def test_pregunta_sin_modelo_concreto_no_llena_el_tipo(fresh: Any) -> None:  # conversaciones#13 (5), control
    c = fresh()
    talk(c, "¿También reparan OLT?", "quiero cotizar")
    assert "equipment_type" not in conv(c).slots, conv(c).slots


# ================================================================= los mensajes nuevos pasan el guardarraíl
def test_mensajes_nuevos_pasan_el_guardarrail() -> None:  # integracion#3, conversaciones#6, #11, verif-G2a-new#5
    texts = [msg.folios_reminder(["RAM-000001"]), msg.folios_reminder(["RAM-000001", "RAM-000002"]),
             msg.contact_preference_captured(), msg.contact_preference_captured(registered=True),
             msg.folio_not_found_in_capture()]
    for kb in (KB, KB_FILLED, KnowledgeBase(_with(_RAW, TOTAL), KB_PATH)):
        g = OutputGuardrail(kb, max_chars=4000)
        for text in texts:
            r = g.check(text, known_folios=["RAM-000001", "RAM-000002"])
            assert r.ok, (text, r.violations)
            assert "[COMPLETAR_" not in text
