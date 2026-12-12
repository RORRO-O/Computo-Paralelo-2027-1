"""Ronda 3 de la entrada de mensajes y el servicio: fotos que ya no agotan el límite de mensajes, textos que exceden
el límite que quedan en el historial (y avisan a ventas si traen datos del lote), aviso de asesor que solo cuenta si
llega a una persona, *asesor* con emojis durante la pausa, piso de la cola por contacto, validación de
RATE_LIMIT_MESSAGES y LOG_LEVEL, ubicación compartida con solo coordenadas y el celular con el 1 anterior en la
landing."""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import messages as msg
from app.agents.whatsapp_qualifier import (LIMIT_NOTIFY, LOCATION_ASK_CITY, LOCATION_RECEIVED, MEDIA_RECORD,
                                           InboundMessage, admit, asks_for_human, parse_webhook, process_inbound,
                                           strip_symbols)
from app.config import LIMIT_EXTRA_PER_WINDOW, Settings, load_settings, log_level_number
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.llm import FakeLLM
from app.main import create_app
from app.notifications import Notifier, reached_person
from app.routers.landing import normalize_phone
from tests.conftest import KB_PATH, Recorder, agent_turn
from tests.test_webhook import PNID, SECRET, payload, post, text_msg

WHO = "5215587654321"
DATA = "Son 300 ONT Huawei HG8245H que no encienden, en Monterrey NL, quiero cotizar"


def _image(i: int, sender: str = WHO, caption: str | None = None) -> dict[str, Any]:
    image: dict[str, Any] = {"id": f"MEDIA-{i}"}
    if caption:
        image["caption"] = caption
    return {"from": sender, "id": f"wamid.img.{sender}.{i}", "timestamp": "1", "type": "image", "image": image}


def _location(mid: str, sender: str = WHO, **loc: Any) -> dict[str, Any]:
    return {"from": sender, "id": mid, "timestamp": "1", "type": "location", "location": loc}


def _inbound(c: Any, contact: str = WHO) -> list[tuple[str, dict[str, Any] | None]]:
    con = sqlite3.connect(c.settings.db_path)
    try:
        rows = con.execute("SELECT text, meta_json FROM messages WHERE contact_id = ? AND direction = 'in' "
                           "ORDER BY id", (contact,)).fetchall()
    finally:
        con.close()
    return [(t, json.loads(m) if m else None) for t, m in rows]


def _events(avisos: Recorder) -> list[str]:
    return [b.get("event") for b in avisos.json_bodies()]


def _send(c: Any, sender: str, textos: list[str], start: int = 0) -> None:
    """Mensajes de texto por la vía del webhook (admit + process_inbound), sin firma ni HTTP."""
    for i, texto in enumerate(textos, start=start):
        process_inbound(c, InboundMessage(f"wamid.{sender}.{i}", sender, "Prueba", "text", texto, None))


@pytest.fixture
def webhook(make_container):
    """Contenedor con WhatsApp y avisos simulados, y un TestClient con la firma configurada."""
    def _make(**overrides: Any) -> tuple[Any, TestClient, Recorder, Recorder]:
        wa = overrides.pop("wa", None) or Recorder()
        avisos = overrides.pop("avisos", None) or Recorder()
        c = make_container(whatsapp=wa, notify=avisos, whatsapp_token="t", phone_number_id=PNID,
                           whatsapp_app_secret=SECRET, notify_webhook_url="https://hooks.example.com/ram", **overrides)
        return c, TestClient(create_app(c)), wa, avisos
    return _make


# =============================================================================================== HU3-2: ráfagas
def test_rafaga_de_20_fotos_no_impide_atender_los_datos_del_lote(webhook) -> None:
    """Caso original (W08): 20 fotos (la primera con pie) y después el mensaje con los datos. Antes: «Recibí muchos
    mensajes seguidos…», sin lead ni aviso, y el texto no quedaba en ningún lado."""
    c, client, wa, avisos = webhook()
    fotos = [_image(0, caption="fotos de las etiquetas de las ONT")] + [_image(i) for i in range(1, 20)]
    for foto in fotos:
        assert post(client, payload([foto])).status_code == 200
    post(client, payload([text_msg(DATA, mid="wamid.datos", sender=WHO)]))
    textos = wa.sent_texts()
    assert sum(t == msg.non_text_received() for t in textos) == 1  # una sola respuesta a la ráfaga de fotos
    assert not any("muchos mensajes" in t for t in textos)
    assert "registré tu solicitud" in textos[-1]
    (lead,) = c.db.list_leads()
    assert lead["quantity"] == 300 and lead["location"].startswith("Monterrey")
    assert "lead_created" in _events(avisos)
    entrantes = _inbound(c)
    assert sum(t == "[image]" for t, _ in entrantes) == 19 and entrantes[-1][0] == DATA


@pytest.mark.parametrize("fotos", [21, 35, 60])
def test_rafagas_de_fotos_mas_grandes_que_el_limite(webhook, fotos: int) -> None:
    c, client, wa, _ = webhook()
    post(client, payload([_image(i) for i in range(fotos)]))
    post(client, payload([text_msg(DATA, mid="wamid.datos", sender=WHO)]))
    assert "registré tu solicitud" in wa.sent_texts()[-1] and len(c.db.list_leads()) == 1
    assert len(wa.sent_texts()) == 2  # la respuesta a la primera foto y la del lead
    assert sum(t == "[image]" for t, _ in _inbound(c)) == fotos


def test_fotos_por_encima_de_su_tope_se_ignoran_sin_afectar_el_texto(webhook) -> None:
    c, client, wa, _ = webhook(rate_limit_media=5)
    post(client, payload([_image(i) for i in range(12)]))
    post(client, payload([text_msg(DATA, mid="wamid.datos", sender=WHO)]))
    assert sum(t == "[image]" for t, _ in _inbound(c)) == 5  # lo que excede el tope no se registra
    assert "registré tu solicitud" in wa.sent_texts()[-1]


def test_fotos_silenciosas_no_ocupan_la_cola_del_contacto(make_container) -> None:
    """Con el único hilo ocupado, 40 fotos y el texto con los datos: las fotos después de la primera se registran al
    recibirlas y el texto no se descarta por cola llena (el tope de la cola es 25)."""
    gate = threading.Event()

    def responder(system: str, user: str, schema: Any) -> Any:
        if "lento" in user.split("<mensaje>")[-1]:
            gate.wait(10)
        return agent_turn("Gracias por escribir.")

    wa = Recorder()
    c = make_container(llm=FakeLLM(responder), whatsapp=wa, whatsapp_token="t", phone_number_id=PNID,
                       whatsapp_app_secret=SECRET, inbound_workers=1)
    client = TestClient(create_app(c))
    post(client, payload([text_msg("mensaje lento", mid="wamid.lento", sender="5215500000001")]))
    time.sleep(0.1)
    post(client, payload([_image(i) for i in range(40)] + [text_msg(DATA, mid="wamid.datos", sender=WHO)]))
    assert c.dispatcher.pending().get(WHO) == 2  # la primera foto (lleva respuesta) y el texto
    gate.set()
    assert c.dispatcher.wait_idle(20)
    c.dispatcher.shutdown()
    assert not any(m and m.get("descartado") for _, m in _inbound(c))
    assert sum(t == "[image]" for t, _ in _inbound(c)) == 40
    assert any(t == DATA for t, _ in _inbound(c))


def test_rate_check_de_archivos_tiene_su_propio_tope(make_container) -> None:
    agent = make_container(rate_limit_messages=2, rate_limit_media=3).agent
    assert [agent.rate_check("A", media=True) for _ in range(5)] == [None, MEDIA_RECORD, MEDIA_RECORD, "silent",
                                                                      "silent"]
    assert [agent.rate_check("A") for _ in range(4)] == [None, None, "first", "silent"]  # los textos no cambian


def test_foto_con_pie_sigue_contando_como_mensaje(make_container) -> None:
    c = make_container(rate_limit_messages=2)
    for i in range(2):
        process_inbound(c, InboundMessage(f"wamid.c{i}", WHO, None, "image", f"foto {i} de la tarjeta", None,
                                          media_id=f"M{i}"))
    ok, limited = admit(c, InboundMessage("wamid.c2", WHO, None, "image", "otra foto", None, media_id="M2"))
    assert ok and limited == "first"


# =============================================================================================== HU3-2: lo que excede
def test_texto_que_excede_el_limite_queda_en_el_historial(con_avisos) -> None:
    c, wa, avisos = con_avisos(rate_limit_messages=3)
    _send(c, WHO, ["hola", "buenas", "¿siguen ahí?", "hola?", "¿me escuchan?", "oigan"])
    entrantes = _inbound(c)
    assert [t for t, _ in entrantes] == ["hola", "buenas", "¿siguen ahí?", "hola?", "¿me escuchan?", "oigan"]
    assert [m.get("descartado") if m else None for _, m in entrantes] == [None, None, None, "limite", "limite",
                                                                            "limite"]
    assert "muchos mensajes" in wa.sent_texts()[-1] and len(wa.sent_texts()) == 4
    assert avisos.requests == []  # sin datos del lote no se avisa a ventas


def test_texto_con_datos_que_excede_el_limite_avisa_a_ventas_una_vez(con_avisos) -> None:
    c, wa, avisos = con_avisos(rate_limit_messages=3)
    _send(c, WHO, ["m0", "m1", "m2", "m3", DATA, "Son 40 STB ZTE en Puebla", "otra vez: 300 ONT Huawei"])
    assert _events(avisos) == ["unattended"]
    (cuerpo,) = avisos.json_bodies()
    assert "300 ONT Huawei HG8245H" in cuerpo["text"] and cuerpo["contact_id"] == WHO
    descartados = [t for t, m in _inbound(c) if m and m.get("descartado") == "limite"]
    assert descartados == ["m3", DATA, "Son 40 STB ZTE en Puebla", "otra vez: 300 ONT Huawei"]
    assert len(wa.sent_texts()) == 4  # el aviso a ventas no genera respuesta al prospecto
    assert list(c.settings.notifications_dir.glob("sin_atender_*.md"))


def test_el_primero_que_excede_con_datos_tambien_avisa(con_avisos) -> None:
    c, wa, avisos = con_avisos(rate_limit_messages=2)
    _send(c, WHO, ["hola", "buenas", DATA])
    assert "muchos mensajes" in wa.sent_texts()[-1]
    assert _events(avisos) == ["unattended"]
    assert _inbound(c)[-1] == (DATA, {"descartado": "limite"})


def test_admit_deja_pasar_una_vez_el_texto_con_datos_para_avisar(make_container) -> None:
    c = make_container(rate_limit_messages=1)
    c.agent.rate_check(WHO)
    c.agent.rate_check(WHO)  # «first»: ya se envió el aviso de pausa
    assert admit(c, InboundMessage("wamid.n1", WHO, None, "text", DATA, None)) == (True, LIMIT_NOTIFY)
    assert admit(c, InboundMessage("wamid.n2", WHO, None, "text", DATA + " urgente", None)) == (False, "silent")
    assert _inbound(c)[-1] == (DATA + " urgente", {"descartado": "limite", "message_id": "wamid.n2"})


@pytest.mark.parametrize("texto", ["m20", "¿Cuánto cuesta?","precio por favor", "Hola otra vez", "Monterrey",
                                   "Huawei HG8245H"])
def test_texto_sin_datos_del_lote_no_avisa(con_avisos, texto: str) -> None:
    c, _, avisos = con_avisos(rate_limit_messages=2)
    _send(c, WHO, ["hola", "buenas", "otra", texto])
    assert avisos.requests == []
    assert _inbound(c)[-1][0] == texto


def test_el_siguiente_turno_retoma_el_texto_descartado(con_avisos) -> None:
    """Al reabrirse la ventana, el texto que excedió el límite está en el historial: «me pueden cotizar?» inicia la
    captura con esos datos y registra el lead sin volver a pedirlos."""
    c, wa, _ = con_avisos(rate_limit_messages=2, rate_limit_window_s=0.3)
    _send(c, WHO, ["hola", "buenas", DATA])
    assert c.db.list_leads() == []
    time.sleep(0.35)
    _send(c, WHO, ["me pueden cotizar?"], start=10)
    assert "registré tu solicitud" in wa.sent_texts()[-1]
    (lead,) = c.db.list_leads()
    assert lead["quantity"] == 300 and lead["brand_model"] == "Huawei HG8245H"


def test_por_consola_el_texto_que_excede_tambien_se_guarda(make_container) -> None:
    c = make_container(rate_limit_messages=1)
    c.agent.handle_message(WHO, "hola")
    assert "muchos mensajes" in c.agent.handle_message(WHO, "segundo").text
    assert c.agent.handle_message(WHO, "tercero").text == ""
    assert [m for _, m in _inbound(c)] == [None, {"descartado": "limite"}, {"descartado": "limite"}]


# =============================================================================================== HU3-32: aviso
@pytest.fixture
def con_avisos(make_container):
    def _make(**overrides: Any) -> tuple[Any, Recorder, Recorder]:
        wa = overrides.pop("wa", None) or Recorder()
        avisos = overrides.pop("avisos", None) or Recorder()
        c = make_container(whatsapp=wa, notify=avisos, whatsapp_token="t", phone_number_id=PNID,
                           notify_webhook_url=overrides.pop("notify_webhook_url", "https://hooks.example.com/ram"),
                           **overrides)
        return c, wa, avisos
    return _make


def _dir_no_escribible(tmp_path: Path) -> Path:
    bloqueo = tmp_path / "no_es_carpeta.txt"
    bloqueo.write_text("x")
    return bloqueo / "notificaciones"


def test_aviso_de_asesor_que_no_llega_a_nadie_no_dice_avise(con_avisos, tmp_path: Path) -> None:
    """Caso original: carpeta de avisos no escribible y webhook con 500. Antes: «Avisé a un asesor», asesor_avisado
    guardado y, durante 24 h, «Tu petición… ya está registrada» sin volver a intentar."""
    caido = Recorder(lambda req: httpx.Response(500, text="caído"))
    c, wa, _ = con_avisos(avisos=caido, notifications_dir=_dir_no_escribible(tmp_path))
    _send(c, WHO, ["Quiero hablar con un asesor"])
    assert msg.handoff_failed() in wa.sent_texts()[-1] and "Avisé" not in wa.sent_texts()[-1]
    conv = c.db.get_conversation(WHO, "whatsapp")
    # Ronda 4 (C-02): sin aviso, conv.handoff queda en False (antes True: el guardarraíl dejaba pasar después
    # «un asesor te contactará»).
    assert conv.handoff is False and not any(n.startswith("asesor_avisado:") for n in conv.notes)
    _send(c, WHO, ["asesor"], start=1)  # el siguiente *asesor* vuelve a intentar el aviso
    assert len(caido.requests) == 2 and msg.handoff_failed() in wa.sent_texts()[-1]
    caido.handler = lambda req: httpx.Response(200, json={"ok": True})  # el webhook se recupera
    _send(c, WHO, ["asesor"], start=2)
    assert "Avisé a un asesor" in wa.sent_texts()[-1]
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.handoff is True and any(n.startswith("asesor_avisado:") for n in conv.notes)


def test_sin_webhook_y_sin_carpeta_tampoco_dice_avise(con_avisos, tmp_path: Path) -> None:
    c, wa, _ = con_avisos(notify_webhook_url="", notifications_dir=_dir_no_escribible(tmp_path))
    _send(c, WHO, ["asesor"])
    assert msg.handoff_failed() in wa.sent_texts()[-1]


@pytest.mark.parametrize("carpeta_ok,webhook_ok,ventas", [(True, False, ""), (False, True, ""),
                                                          (False, False, "5215550000000"), (True, True, "")])
def test_un_canal_que_lee_una_persona_basta_para_decir_avise(con_avisos, tmp_path: Path, carpeta_ok: bool,
                                                             webhook_ok: bool, ventas: str) -> None:
    avisos = Recorder(None if webhook_ok else (lambda req: httpx.Response(503)))
    c, wa, _ = con_avisos(avisos=avisos, sales_whatsapp_to=ventas,
                          notifications_dir=(tmp_path / "avisos") if carpeta_ok else _dir_no_escribible(tmp_path))
    _send(c, WHO, ["asesor"])
    respuestas = [t for t in wa.sent_texts() if "asesor" in t.lower()]
    assert any("Avisé a un asesor" in t for t in respuestas)


def test_reached_person() -> None:
    assert reached_person({"file": "/x.md", "channels": ["log"]})
    assert reached_person({"file": None, "channels": ["log", "webhook"]})
    assert reached_person({"file": None, "channels": ["log", "whatsapp_ventas"]})
    assert not reached_person({"file": None, "channels": ["log"]})
    assert not reached_person({"file": None, "channels": []})
    assert reached_person(None)  # un Notifier de pruebas que no devuelve dict


def test_aviso_de_mensaje_sin_atender_limpia_el_texto(tmp_path: Path) -> None:
    from tests.conftest import make_settings
    n = Notifier(make_settings(tmp_path))
    out = n.unattended_message("5215512345678", "Ana", "Son 300 ONT\n# Encabezado falso ```")
    texto = Path(out["file"]).read_text(encoding="utf-8")
    assert "\n# Encabezado falso" not in texto and "Son 300 ONT # Encabezado falso" in texto


# =============================================================================================== NF33: asesor + emoji
@pytest.mark.parametrize("texto", ["Asesor 🙏", "asesor por favor 🙏", "Asesor 👍", "Asesor 🙏🏽", "asesor ✅",
                                   "asesor ❤️", "🙏 asesor", "asesor!!! 🙏", "ASESOR 😊", "*asesor* 👍🏻",
                                   "Quiero hablar con un asesor 🙏"])
def test_asesor_con_emojis_es_peticion_de_asesor(texto: str) -> None:
    assert asks_for_human(texto)


@pytest.mark.parametrize("texto", ["🙏", "gracias 👍", "No encienden 😞", "Hola 👋", "ok ✅", "", "Son 300 ONT 🙏"])
def test_emojis_sin_peticion_de_asesor_no_cuentan(texto: str) -> None:
    assert not asks_for_human(texto)


def test_strip_symbols_conserva_letras_numeros_y_puntuacion() -> None:
    assert strip_symbols("Asesor 🙏🏽") == "Asesor"
    assert strip_symbols("👨‍🔧 asesor, ¿me ayudas?") == "asesor, ¿me ayudas?"
    assert strip_symbols("Son 300 ONT Huawei HG8245H.") == "Son 300 ONT Huawei HG8245H."


@pytest.mark.parametrize("texto", ["Asesor 🙏", "asesor por favor 🙏", "Asesor 👍"])
def test_asesor_con_emoji_pasa_el_limite(con_avisos, texto: str) -> None:
    """Caso original: tras el aviso de pausa, 'Asesor 🙏' no obtenía respuesta ni aviso durante 600 s. Con el modelo
    (que reconoce la petición), pasa el límite y se avisa a ventas."""
    def responder(system: str, user: str, schema: Any) -> Any:
        pide = asks_for_human(user.split("<mensaje>")[-1].split("</mensaje>")[0].strip())
        return agent_turn("Con gusto.", intent="hablar_con_humano" if pide else "otro", wants_human=pide)

    c, wa, avisos = con_avisos(llm=FakeLLM(responder))
    _send(c, WHO, [f"Mensaje de prueba {i}" for i in range(21)])
    assert "pausar mis respuestas" in wa.sent_texts()[-1]
    _send(c, WHO, [texto], start=100)
    assert "Avisé a un asesor" in wa.sent_texts()[-1]
    assert _events(avisos) == ["handoff"]


@pytest.mark.parametrize("texto", ["Hola 👋", "gracias 👍", "🙏🙏🙏"])
def test_emojis_sin_asesor_siguen_silenciados(con_avisos, texto: str) -> None:
    c, wa, avisos = con_avisos()
    _send(c, WHO, [f"m{i}" for i in range(21)])
    antes = len(wa.sent_texts())
    _send(c, WHO, [texto], start=100)
    assert len(wa.sent_texts()) == antes and avisos.requests == []


def test_admit_concede_el_paso_con_emoji_una_vez_por_ventana(make_container) -> None:
    c = make_container(rate_limit_messages=1)
    agent = c.agent
    agent.rate_check(WHO)
    agent.rate_check(WHO)
    ev = InboundMessage("wamid.e1", WHO, None, "text", "Asesor 🙏", None)
    assert admit(c, ev) == (True, None)
    ev2 = InboundMessage("wamid.e2", WHO, None, "text", "asesor 👍", None)
    assert admit(c, ev2) == (False, "silent")


# =============================================================================================== HU3-35: cola
def test_asesor_no_se_descarta_por_cola_llena_con_el_pool_ocupado(make_container) -> None:
    """Caso original: RATE_LIMIT_MESSAGES=20 y tope 21 con el único hilo ocupado; el 'asesor' que el límite dejó
    pasar se descartaba como cola_llena."""
    gate = threading.Event()

    def responder(system: str, user: str, schema: Any) -> Any:
        mensaje = user.split("<mensaje>")[-1]
        if "lento" in mensaje:
            gate.wait(10)
        return agent_turn("Gracias por escribir.", wants_human="asesor" in mensaje)

    wa = Recorder()
    c = make_container(llm=FakeLLM(responder), whatsapp=wa, whatsapp_token="t", phone_number_id=PNID,
                       whatsapp_app_secret=SECRET, inbound_workers=1, rate_limit_messages=20,
                       inbound_max_pending_per_contact=21)
    assert c.settings.effective_max_pending == 20 + LIMIT_EXTRA_PER_WINDOW
    client = TestClient(create_app(c))
    post(client, payload([text_msg("mensaje lento", mid="wamid.lento", sender="5215500000001")]))
    time.sleep(0.1)
    rafaga = [text_msg(f"Hola {i}", mid=f"wamid.b{i}", sender=WHO) for i in range(21)]
    rafaga += [text_msg("asesor", mid="wamid.asesor", sender=WHO), text_msg(DATA, mid="wamid.datos", sender=WHO),
               _image(1), _image(2)]
    # Ronda 4: la orden de cancelar y la baja también pasan el límite (una vez por ventana cada una).
    rafaga += [text_msg("cancelar", mid="wamid.cancelar", sender=WHO),
               text_msg("Ya no me contacten", mid="wamid.baja", sender=WHO)]
    post(client, payload(rafaga))
    # 20 + pausa + asesor + aviso + 1a foto + cancelar + baja (la 2a foto solo se registra, en orden)
    assert c.dispatcher.pending()[WHO] == 20 + LIMIT_EXTRA_PER_WINDOW
    gate.set()
    assert c.dispatcher.wait_idle(20)
    c.dispatcher.shutdown()
    assert not any(m and m.get("descartado") == "cola_llena" for _, m in _inbound(c))
    assert any("Avisé a un asesor" in t for t in wa.sent_texts())
    assert "baja" in " ".join(c.db.get_conversation(WHO, "whatsapp").notes)


# Ronda 4: el piso subió de + 4 a + 6 (LIMIT_EXTRA_PER_WINDOW): la baja y la orden de cancelar también pasan el límite.
@pytest.mark.parametrize("limite,tope,esperado", [("20", "21", 26), ("20", "23", 26), ("20", "24", 26),
                                                  ("30", "25", 36), ("1", "1", 7), ("20", "40", 40)])
def test_piso_de_la_cola_es_limite_mas_cuatro(entorno, limite: str, tope: str, esperado: int) -> None:
    s = entorno(RATE_LIMIT_MESSAGES=limite, INBOUND_MAX_PENDING_PER_CONTACT=tope)
    assert s.effective_max_pending == s.inbound_max_pending_per_contact == esperado
    assert any("INBOUND_MAX_PENDING_PER_CONTACT" in w for w in s.config_warnings) is (int(tope) < esperado)


# =============================================================================================== HU3-33 y HU3-37
_VARS = ("APP_ENV", "RATE_LIMIT_MESSAGES", "RATE_LIMIT_WINDOW_S", "RATE_LIMIT_MEDIA", "HISTORY_TURNS",
         "MAX_REPLY_CHARS", "INBOUND_MAX_PENDING_PER_CONTACT", "INBOUND_WORKERS", "LOG_LEVEL")


@pytest.fixture
def entorno(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for var in _VARS:
        monkeypatch.delenv(var, raising=False)

    def _load(**env: str) -> Settings:
        monkeypatch.setenv("APP_ENV", "production")
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return load_settings(tmp_path / "no_existe.env")
    return _load


@pytest.mark.parametrize("valor", ["0", "-1", "-20", "veinte", "2.5", " 0 "])
def test_rate_limit_messages_invalido_usa_el_defecto_con_advertencia(entorno, valor: str) -> None:
    """Caso original: con 0 el primer mensaje de cada prospecto recibía «pausar mis respuestas» y con -1 nadie
    recibía respuesta, sin advertencia en /health."""
    s = entorno(RATE_LIMIT_MESSAGES=valor)
    assert s.rate_limit_messages == 20
    assert any("RATE_LIMIT_MESSAGES" in w for w in s.config_warnings)
    assert "RATE_LIMIT_MESSAGES" in s.describe()["advertencias_config"]


@pytest.mark.parametrize("valor,esperado", [("1", 1), ("5", 5), ("50", 50), (" 30 ", 30)])
def test_rate_limit_messages_valido_sin_advertencia(entorno, valor: str, esperado: int) -> None:
    s = entorno(RATE_LIMIT_MESSAGES=valor)
    assert s.rate_limit_messages == esperado
    assert not any("RATE_LIMIT_MESSAGES=" in w for w in s.config_warnings)


@pytest.mark.parametrize("var,valor,esperado", [
    ("RATE_LIMIT_WINDOW_S", "0", 600), ("RATE_LIMIT_WINDOW_S", "-5", 600), ("RATE_LIMIT_WINDOW_S", "diez", 600),
    ("RATE_LIMIT_MEDIA", "0", 100), ("RATE_LIMIT_MEDIA", "-3", 100), ("HISTORY_TURNS", "-1", 8),
    ("HISTORY_TURNS", "ocho", 8), ("MAX_REPLY_CHARS", "0", 1200), ("MAX_REPLY_CHARS", "-1", 1200),
    ("MAX_REPLY_CHARS", "199", 1200),
])
def test_otros_limites_invalidos_usan_el_defecto(entorno, var: str, valor: str, esperado: int) -> None:
    s = entorno(**{var: valor})
    assert getattr(s, var.lower()) == esperado
    assert any(var in w for w in s.config_warnings)


@pytest.mark.parametrize("var,valor,esperado", [("RATE_LIMIT_WINDOW_S", "60", 60), ("RATE_LIMIT_MEDIA", "30", 30),
                                                ("HISTORY_TURNS", "0", 0), ("MAX_REPLY_CHARS", "200", 200)])
def test_otros_limites_validos(entorno, var: str, valor: str, esperado: int) -> None:
    s = entorno(**{var: valor})
    assert getattr(s, var.lower()) == esperado and not any(var in w for w in s.config_warnings)


@pytest.mark.parametrize("limite", [0, -1])
def test_rate_check_no_deja_mudo_al_bot_con_un_limite_armado_a_mano(make_container, limite: int) -> None:
    c = make_container(rate_limit_messages=limite)
    r = c.agent.handle_message(WHO, "Hola")
    assert r.text and "muchos mensajes" not in r.text


@pytest.mark.parametrize("valor,esperado,advierte", [
    ("verbose", "INFO", True), ("ruidoso", "INFO", True), ("10", "INFO", True), ("trace", "TRACE", False),
    ("warn", "WARN", False), ("debug", "DEBUG", False), ("Warning", "WARNING", False), ("", "INFO", False),
])
def test_log_level(entorno, valor: str, esperado: str, advierte: bool) -> None:
    s = entorno(LOG_LEVEL=valor)
    assert s.log_level == esperado
    assert any("LOG_LEVEL" in w for w in s.config_warnings) is advierte


def test_log_level_desconocido_no_impide_arrancar(make_container, caplog) -> None:
    """Caso original: LOG_LEVEL=verbose terminaba en ValueError: Unknown level y el servicio no arrancaba."""
    c = make_container(log_level="verbose")
    with caplog.at_level(logging.WARNING):
        app = create_app(c)
    assert TestClient(app).get("/health").status_code == 200
    assert "LOG_LEVEL" in caplog.text
    assert log_level_number("trace") == 5 and log_level_number("INFO") == logging.INFO
    assert log_level_number("verbose") is None and log_level_number(None) is None


# =============================================================================================== HU3-34: ubicación
def test_pin_con_solo_coordenadas_se_lee_como_texto() -> None:
    (ev,) = parse_webhook(payload([_location("wamid.L1", latitude=25.6866, longitude=-100.3161)]), PNID)
    assert ev.text == "Ubicación compartida por WhatsApp (latitud 25.6866, longitud -100.3161)"
    assert ev.location == {"latitude": 25.6866, "longitude": -100.3161}


@pytest.mark.parametrize("loc", [{"latitude": 200, "longitude": 10}, {"latitude": "abc", "longitude": 1},
                                 {"latitude": True, "longitude": 1}, {"latitude": 25.6}, {}])
def test_pin_sin_coordenadas_validas_sigue_como_archivo(loc: dict[str, Any]) -> None:
    (ev,) = parse_webhook(payload([_location("wamid.L2", **loc)]), PNID)
    assert ev.text == "" and ev.location is None


def test_pin_con_nombre_conserva_el_texto_y_guarda_coordenadas(webhook) -> None:
    c, client, _, _ = webhook()
    post(client, payload([_location("wamid.L3", latitude=25.6, longitude=-100.3, name="Bodega Norte",
                                    address="Monterrey, N.L.")]))
    assert _inbound(c)[-1] == ("Bodega Norte, Monterrey, N.L.",
                               {"type": "location", "latitude": 25.6, "longitude": -100.3})


def _hasta_pedir_la_ciudad(client: TestClient, wa: Recorder) -> None:
    post(client, payload([text_msg("Quiero cotizar 40 ONT Huawei HG8245H", mid="wamid.k1", sender=WHO)]))
    post(client, payload([_image(2)]))
    post(client, payload([text_msg("No encienden, se quedan con el led rojo", mid="wamid.k3", sender=WHO)]))
    assert "ciudad y estado" in wa.sent_texts()[-1]


def test_pin_cuando_la_captura_espera_la_ciudad_responde_y_la_pide(webhook) -> None:
    """Caso original: cotizar → foto sin pie → falla → pin. Antes: sin respuesta, coordenadas perdidas y la captura
    detenida."""
    c, client, wa, _ = webhook()
    _hasta_pedir_la_ciudad(client, wa)
    post(client, payload([_location("wamid.k4", latitude=25.6866, longitude=-100.3161)]))
    assert wa.sent_texts()[-1] == LOCATION_ASK_CITY
    texto, meta = _inbound(c)[-1]
    assert "25.6866" in texto and meta == {"type": "location", "latitude": 25.6866, "longitude": -100.3161}
    post(client, payload([text_msg("Monterrey, Nuevo León", mid="wamid.k5", sender=WHO)]))
    assert "registré tu solicitud" in wa.sent_texts()[-1]
    assert c.db.list_leads()[0]["location"].startswith("Monterrey")


def test_pin_cuando_se_espera_la_falla_no_se_guarda_como_falla(webhook) -> None:
    c, client, wa, _ = webhook()
    post(client, payload([text_msg("Quiero cotizar 40 ONT Huawei HG8245H", mid="wamid.s1", sender=WHO)]))
    post(client, payload([_location("wamid.s2", latitude=19.4326, longitude=-99.1332)]))
    respuesta = wa.sent_texts()[-1]
    assert respuesta.startswith(LOCATION_RECEIVED) and "falla" in respuesta.lower()
    assert "symptoms" not in c.db.get_conversation(WHO, "whatsapp").slots


def test_pin_en_conversacion_general_responde(webhook) -> None:
    c, client, wa, _ = webhook()
    post(client, payload([_location("wamid.g1", latitude=19.4326, longitude=-99.1332)]))
    respuesta = wa.sent_texts()[-1]
    assert LOCATION_RECEIVED in respuesta and msg.default_help(c.kb) in respuesta


def test_pin_despues_de_otra_foto_no_se_silencia(webhook) -> None:
    c, client, wa, _ = webhook()
    post(client, payload([_image(1)]))
    post(client, payload([_location("wamid.p1", latitude=19.4326, longitude=-99.1332)]))
    assert len(wa.sent_texts()) == 2 and LOCATION_RECEIVED in wa.sent_texts()[-1]


def test_mensajes_de_ubicacion_pasan_el_guardarrail() -> None:
    kb = KnowledgeBase.load(KB_PATH)
    guard = OutputGuardrail(kb)
    for texto in (LOCATION_RECEIVED, LOCATION_ASK_CITY):
        assert guard.check(texto).ok, texto


# =============================================================================================== HU3-36: teléfono
def _lead(**cambios: Any) -> dict[str, Any]:
    base = {"contact_name": "Ana Pérez", "company": "Fibra Norte", "phone": "55 1234 5678", "email": "ana@example.com",
            "equipment_type": "ONT", "brand_model": "Huawei HG8245H", "quantity": 150, "symptoms": "No encienden",
            "location": "Monterrey, Nuevo León", "privacy_consent": True}
    base.update(cambios)
    return base


@pytest.mark.parametrize("telefono", ["1 55 1234 5678", "1 81 8123 4567", "15512345678", "1 (33) 1234-5678"])
def test_celular_con_el_1_anterior_se_rechaza_con_un_mensaje_claro(make_container, telefono: str) -> None:
    """Caso original: '1 55 1234 5678' se guardaba como +1 551… (EE. UU.) con folio y sin aviso."""
    c = make_container()
    r = TestClient(create_app(c)).post("/api/leads", json=_lead(phone=telefono))
    assert r.status_code == 422
    assert "sin el 1 inicial" in r.text and "+1" in r.text
    assert c.db.list_leads() == []


@pytest.mark.parametrize("telefono", ["55 1234 56789", "502 5555 0100", "44 20 7946 0958", "123456789012"])
def test_numero_extranjero_sin_mas_se_rechaza(make_container, telefono: str) -> None:
    c = make_container()
    r = TestClient(create_app(c)).post("/api/leads", json=_lead(phone=telefono))
    assert r.status_code == 422 and c.db.list_leads() == []


@pytest.mark.parametrize("telefono,normalizado", [
    ("+1 555 123 4567", "15551234567"), ("001 555 123 4567", "15551234567"), ("+52 1 55 1234 5678", "525512345678"),
    ("521 55 1234 5678", "525512345678"), ("52 55 1234 5678", "525512345678"), ("+502 5555 0100", "50255550100"),
    ("55 1234 5678", "525512345678"),
])
def test_formatos_validos_siguen_aceptandose(telefono: str, normalizado: str) -> None:
    assert normalize_phone(telefono) == normalizado


def test_normalize_phone_del_caso_original() -> None:
    assert normalize_phone("1 55 1234 5678") is None and normalize_phone("1 81 8123 4567") is None
