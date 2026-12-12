"""Ronda 4 de la entrada de mensajes y el servicio: *asesor* con muletillas y cortesías durante la pausa (NF33), un
aviso de asesor que no llegó a nadie ya no deja pasar promesas de contacto, la baja y la cancelación cruzan el límite
de mensajes una vez por ventana, el historial queda en orden de llegada bajo cola, la advertencia del tope de la cola
solo si el operador lo definió, Python 3.11 o superior y la ubicación por encima del límite."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import threading
import time
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import messages as msg
from app.agents.whatsapp_qualifier import (LIMIT_PASS_CANCEL, LIMIT_PASS_OPT_OUT, InboundDispatcher, InboundMessage,
                                           _bare_person_request, admit, asks_for_human, limit_pass, process_inbound)
from app.config import LIMIT_EXTRA_PER_WINDOW, Settings, load_settings
from app.llm import FakeLLM
from app.main import build_container, create_app
from tests.conftest import ROOT, Recorder, agent_turn
from tests.test_webhook import PNID, SECRET, payload, post, text_msg

WHO = "5215587650004"
DATA = "Son 40 ONT Huawei HG8245H que no encienden, en Puebla, Puebla, quiero cotizar"


def _image(i: int, sender: str = WHO) -> dict[str, Any]:
    return {"from": sender, "id": f"wamid.img4.{sender}.{i}", "timestamp": "1", "type": "image",
            "image": {"id": f"MEDIA-{i}"}}


def _rows(c: Any, contact: str = WHO, direction: str = "in") -> list[tuple[str, dict[str, Any] | None]]:
    con = sqlite3.connect(c.settings.db_path)
    try:
        rows = con.execute("SELECT text, meta_json FROM messages WHERE contact_id = ? AND direction = ? ORDER BY id",
                           (contact, direction)).fetchall()
    finally:
        con.close()
    return [(t, json.loads(m) if m else None) for t, m in rows]


def _events(avisos: Recorder) -> list[str]:
    return [b.get("event") for b in avisos.json_bodies()]


def _mensaje(user: str) -> str:
    return user.split("<mensaje>")[-1].split("</mensaje>")[0].strip()


@pytest.fixture
def hilos(make_container):
    """Webhook real: TestClient con la firma, despachador con hilos (INBOUND_WORKERS > 0) y avisos por webhook."""
    def _make(**overrides: Any) -> tuple[Any, TestClient, Recorder, Recorder]:
        wa = overrides.pop("wa", None) or Recorder()
        avisos = overrides.pop("avisos", None) or Recorder()
        overrides.setdefault("inbound_workers", 4)
        c = make_container(whatsapp=wa, notify=avisos, whatsapp_token="t", phone_number_id=PNID,
                           whatsapp_app_secret=SECRET, notify_webhook_url="https://hooks.example.com/ram",
                           **overrides)
        return c, TestClient(create_app(c)), wa, avisos
    return _make


def _talk(c: Any, client: TestClient, textos: list[str], start: int = 0, sender: str = WHO) -> None:
    """Un mensaje por POST, esperando a que el despachador termine cada uno (orden determinista)."""
    for i, texto in enumerate(textos, start=start):
        assert post(client, payload([text_msg(texto, mid=f"wamid.r4.{sender}.{i}", sender=sender)])).status_code == 200
        assert c.dispatcher.wait_idle(20)


def _sent(wa: Recorder, contact: str = WHO) -> list[str]:
    return [b["text"]["body"] for b in wa.json_bodies() if b.get("type") == "text" and b.get("to") == contact]


def _relleno(n: int) -> list[str]:
    return [f"¿Siguen ahí? {i}" for i in range(n)]


# =============================================================================================== C-01: NF33
@pytest.mark.parametrize("texto", ["Sí, asesor", "Ok, asesor", "asesor gracias", "asesor porfavor", "Hola, asesor",
                                   "ok asesor", "si asesor", "Va, asesor", "Asesor gracias 🙏", "Asesor ya",
                                   "Asesor urgente", "Sí, un asesor por favor", "Buenas tardes, asesor de ventas",
                                   "Ok, con un asesor por favor gracias", "Sí, una persona por favor",
                                   "Claro, asesor humano"])
def test_asesor_con_muletillas_o_cortesias_es_peticion(texto: str) -> None:
    """Caso original (NF33): tras el aviso de pausa, 'Sí, asesor' u 'Ok, asesor' daban asks_for_human=False."""
    assert asks_for_human(texto)


@pytest.mark.parametrize("texto", ["No, asesor no", "Ok gracias", "Sí", "Ok", "Hola, buenas tardes", "Sí, son 40 ONT",
                                   "Va, gracias", "Ok, ya quedó", "Sí, en Puebla"])
def test_muletillas_sin_peticion_no_cuentan(texto: str) -> None:
    assert not _bare_person_request(texto) and not asks_for_human(texto)


@pytest.mark.parametrize("texto", ["Gracias asesor", "asesor 2", "Ok, el asesor", "hola " * 40 + "asesor"])
def test_la_regla_corta_es_conservadora(texto: str) -> None:
    """La regla del sustantivo suelto no decide fuera de su forma (cortesía al inicio, cifras, artículo 'el', mensajes
    largos): ahí manda HUMAN_RE, cuya semántica no cambia esta ronda."""
    assert not _bare_person_request(texto)


@pytest.mark.parametrize("texto", ["Ya me llamó el asesor", "Ok, el asesor me dijo que escribiera",
                                   "Sí, ya hablé con el asesor"])
def test_la_regla_corta_no_acepta_verbos(texto: str) -> None:
    """Con un verbo, la regla del sustantivo suelto no decide (lo hace HUMAN_RE, con su negación y su pretérito)."""
    assert not _bare_person_request(texto)


@pytest.mark.parametrize("texto", ["Sí, asesor", "Ok, asesor", "asesor gracias", "asesor porfavor"])
def test_asesor_con_muletilla_pasa_la_pausa_por_el_webhook(hilos, texto: str) -> None:
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21))
        assert "pausar mis respuestas" in _sent(wa)[-1]
        _talk(c, client, [texto], start=100)
    assert "Avisé a un asesor" in _sent(wa)[-1]
    assert _events(avisos) == ["handoff"]
    assert c.db.get_conversation(WHO, "whatsapp").handoff is True


def test_asesor_con_muletilla_pasa_una_sola_vez_por_ventana(hilos) -> None:
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21))
        _talk(c, client, ["Sí, asesor", "Ok, asesor", "asesor gracias"], start=100)
    assert sum("asesor" in t.lower() and "Avisé" in t for t in _sent(wa)) == 1
    assert _events(avisos) == ["handoff"]
    assert [m.get("descartado") if m else None for _, m in _rows(c)[-2:]] == ["limite", "limite"]


@pytest.mark.parametrize("texto", ["Ok, gracias", "Sí", "Hola, buenas tardes"])
def test_muletillas_solas_siguen_silenciadas_en_la_pausa(hilos, texto: str) -> None:
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21))
        antes = len(_sent(wa))
        _talk(c, client, [texto], start=100)
    assert len(_sent(wa)) == antes and avisos.requests == []


# =============================================================================================== C-02 / C-05
PROMESAS = ["Claro, un asesor te contactará por este medio para darte seguimiento.",
            "Gracias. Un asesor se pondrá en contacto contigo por aquí.",
            "Sí, ya tenemos tu mensaje; un asesor del equipo comercial te escribirá por aquí."]


def _bloqueo(tmp_path: Path) -> Path:
    archivo = tmp_path / "no_es_carpeta.txt"
    archivo.write_text("x")
    return archivo / "notificaciones"


def _promete(promesa: str) -> FakeLLM:
    def responder(system: str, user: str, schema: Any) -> Any:
        if "asesor" in _mensaje(user).lower():
            return agent_turn("Con gusto.", intent="hablar_con_humano", wants_human=True)
        return agent_turn(promesa, intent="otro")
    return FakeLLM(responder)


@pytest.mark.parametrize("promesa", PROMESAS)
@pytest.mark.parametrize("siguiente", ["Ok, gracias", "¿Sí les llegó mi mensaje?"])
def test_tras_un_aviso_fallido_la_promesa_de_contacto_se_bloquea(hilos, tmp_path: Path, promesa: str,
                                                                 siguiente: str) -> None:
    """Caso original: carpeta de avisos no escribible y webhook con 500. El bot decía «No pude avisar a un asesor…» y
    en el turno siguiente dejaba pasar «Claro, un asesor te contactará…» (conv.handoff quedaba en True)."""
    caido = Recorder(lambda req: httpx.Response(500, text="caído"))
    c, client, wa, avisos = hilos(llm=_promete(promesa), avisos=caido, notifications_dir=_bloqueo(tmp_path))
    with client:
        _talk(c, client, ["Quiero hablar con un asesor", siguiente])
    primera, segunda = _sent(wa)
    assert msg.handoff_failed() in primera
    assert promesa not in segunda and "escribe *asesor*" in segunda
    assert "promesa_contacto" in (_rows(c, direction="out")[-1][1] or {}).get("guardrail", [])
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.handoff is False and not any(n.startswith("asesor_avisado:") for n in conv.notes)


def test_con_el_aviso_entregado_la_promesa_sigue_pasando(hilos) -> None:
    """Lo que NO cambia: si ventas sí recibió el aviso, «un asesor te contactará» es cierto y pasa."""
    c, client, wa, avisos = hilos(llm=_promete(PROMESAS[0]))
    with client:
        _talk(c, client, ["Quiero hablar con un asesor", "Ok, gracias"])
    assert "Avisé a un asesor" in _sent(wa)[0] and _sent(wa)[1] == PROMESAS[0]
    assert c.db.get_conversation(WHO, "whatsapp").handoff is True and _events(avisos) == ["handoff"]


def test_el_aviso_que_se_recupera_marca_handoff(hilos, tmp_path: Path) -> None:
    caido = Recorder(lambda req: httpx.Response(500, text="caído"))
    c, client, wa, _ = hilos(llm=_promete(PROMESAS[1]), avisos=caido, notifications_dir=_bloqueo(tmp_path))
    with client:
        _talk(c, client, ["asesor"])
        assert c.db.get_conversation(WHO, "whatsapp").handoff is False
        caido.handler = lambda req: httpx.Response(200, json={"ok": True})
        _talk(c, client, ["asesor", "Ok, gracias"], start=1)
    assert "Avisé a un asesor" in _sent(wa)[1] and _sent(wa)[2] == PROMESAS[1]
    assert c.db.get_conversation(WHO, "whatsapp").handoff is True


def test_sin_webhook_y_con_la_carpeta_rota_tampoco_marca_handoff(make_container, tmp_path: Path) -> None:
    c = make_container(notifications_dir=_bloqueo(tmp_path))
    r = c.agent.handle_message(WHO, "Quiero hablar con un asesor")
    assert msg.handoff_failed() in r.text
    assert c.db.get_conversation(WHO, "whatsapp").handoff is False


def test_una_falla_al_reavisar_no_borra_un_aviso_que_si_llego(make_container, tmp_path: Path) -> None:
    """Ventas recibió un aviso hace más de 24 h; el nuevo intento falla: ventas sí tiene un aviso, handoff sigue."""
    c = make_container(notifications_dir=_bloqueo(tmp_path))
    conv = c.db.get_conversation(WHO, "whatsapp")
    conv.handoff = True
    hace = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat(timespec="seconds")
    conv.notes.append(f"asesor_avisado:{hace}")
    c.db.save_conversation(conv)
    r = c.agent.handle_message(WHO, "asesor")
    assert msg.handoff_failed() in r.text
    assert c.db.get_conversation(WHO, "whatsapp").handoff is True


def test_aviso_reciente_cuenta_como_handoff(make_container) -> None:
    """Petición repetida dentro de las 24 h (resultado None): ventas ya tiene el aviso."""
    avisos = Recorder()
    c = make_container(notify=avisos, notify_webhook_url="https://hooks.example.com/ram")
    c.agent.handle_message(WHO, "asesor")
    r = c.agent.handle_message(WHO, "quiero hablar con un asesor")
    assert "ya está registrada" in r.text and _events(avisos) == ["handoff"]
    assert c.db.get_conversation(WHO, "whatsapp").handoff is True


# =============================================================================================== C-03 / C-06 / C-07
@pytest.mark.parametrize("texto,paso", [("Ya no me contacten, gracias", LIMIT_PASS_OPT_OUT),
                                        ("No me contacten", LIMIT_PASS_OPT_OUT),
                                        ("Mejor no, ya no me contacten por favor", LIMIT_PASS_OPT_OUT),
                                        ("Dejen de escribirme", LIMIT_PASS_OPT_OUT),
                                        ("Cancela mi solicitud por favor", LIMIT_PASS_CANCEL),
                                        ("cancelar", LIMIT_PASS_CANCEL),
                                        ("Quiero cancelar mi solicitud", LIMIT_PASS_CANCEL)])
def test_limit_pass(texto: str, paso: str) -> None:
    assert limit_pass(texto) == paso


@pytest.mark.parametrize("texto", ["mejor no", "no gracias", "ya no", "Hola", "No me llamen todavía",
                                   "No me llamen, mejor escríbanme por aquí", "Ya no encienden", "", "asesor"])
def test_sin_paso_por_el_limite(texto: str) -> None:
    """Lo que NO cambia: una negativa ambigua, una preferencia de canal o un síntoma no cruzan el límite."""
    assert limit_pass(texto) is None


def test_baja_tras_asesor_durante_la_pausa_avisa_a_ventas(hilos) -> None:
    """Caso original: 'Quiero hablar con un asesor', 20 mensajes y 'Ya no me contacten, gracias'. La baja quedaba
    {'descartado': 'limite'}; ventas solo tenía el aviso de asesor y handoff seguía en True."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, ["Quiero hablar con un asesor"] + _relleno(20) + ["Ya no me contacten, gracias"])
    assert _events(avisos)[0] == "handoff" and "opt_out" in _events(avisos)
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.handoff is False and any(n.startswith("baja:") for n in conv.notes)
    assert _rows(c)[-1] == ("Ya no me contacten, gracias", None)  # procesada, no descartada
    assert "no quieres que te contacten" in _sent(wa)[-1]


def test_baja_justo_al_exceder_el_limite_se_procesa(hilos) -> None:
    """Si la baja es el mensaje 21 (el primero que excede), antes recibía el aviso de pausa."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, ["Quiero hablar con un asesor"] + _relleno(19) + ["No me contacten"])
    assert "pausar mis respuestas" not in _sent(wa)[-1] and "no quieres que te contacten" in _sent(wa)[-1]
    assert "opt_out" in _events(avisos)


def test_cancelacion_durante_la_pausa_cancela_el_lead(hilos) -> None:
    """Caso original: lead registrado, 20 mensajes y 'Cancela mi solicitud por favor': el lead seguía en 'nuevo'."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Cancela mi solicitud por favor"])
    (lead,) = c.db.list_leads()
    assert lead["status"] == "cancelado_por_cliente"
    assert _events(avisos)[0] == "lead_created" and "lead_cancelled" in _events(avisos)
    assert "cancelé tu solicitud" in _sent(wa)[-1].lower()


def test_cancelacion_y_baja_tienen_pasos_distintos(hilos) -> None:
    """Cancelar y después darse de baja en la misma pausa: los dos se procesan (pasos separados)."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA, "Quiero hablar con un asesor"] + _relleno(19)
              + ["Cancela mi solicitud por favor", "Ya no me contacten"])
    assert c.db.list_leads()[0]["status"] == "cancelado_por_cliente"
    assert "lead_cancelled" in _events(avisos)
    assert any(n.startswith("baja:") for n in c.db.get_conversation(WHO, "whatsapp").notes)
    assert [m for _, m in _rows(c)[-2:]] == [None, None]


def test_baja_por_consola_tambien_cruza_el_limite(make_container) -> None:
    """Ruta sin webhook (handle_message calcula el límite): el mensaje 21 'Ya no me interesa, no me contacten'
    recibía solo el aviso de pausa."""
    c = make_container()
    for t in _relleno(20):
        c.agent.handle_message(WHO, t)
    r = c.agent.handle_message(WHO, "Ya no me interesa, no me contacten")
    assert "pausar mis respuestas" not in r.text and "no quieres que te contacten" in r.text
    assert any(n.startswith("baja:") for n in c.db.get_conversation(WHO, "whatsapp").notes)


@pytest.mark.parametrize("frase", ["No me contacten", "cancelar"])
def test_repetir_la_frase_no_abre_el_limite(hilos, frase: str) -> None:
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21))
        antes = len(_sent(wa))
        _talk(c, client, [frase] * 5, start=100)
    assert len(_sent(wa)) == antes + 1
    assert [m.get("descartado") if m else None for _, m in _rows(c)[-5:]] == [None] + ["limite"] * 4


def test_rate_check_cada_paso_una_vez_por_ventana(make_container) -> None:
    agent = make_container(rate_limit_messages=1).agent
    assert agent.rate_check(WHO) is None
    assert agent.rate_check(WHO) == "first"
    assert agent.rate_check(WHO, human=True) is None
    assert agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT) is None
    assert agent.rate_check(WHO, control=LIMIT_PASS_CANCEL) is None
    assert [agent.rate_check(WHO, human=True), agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT),
            agent.rate_check(WHO, control=LIMIT_PASS_CANCEL), agent.rate_check(WHO)] == ["silent"] * 4
    assert agent.rate_check("otro", control=LIMIT_PASS_OPT_OUT) is None  # por contacto


def test_el_paso_se_renueva_con_la_ventana(make_container) -> None:
    agent = make_container(rate_limit_messages=1, rate_limit_window_s=0.3).agent
    agent.rate_check(WHO)
    agent.rate_check(WHO)
    assert agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT) is None
    assert agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT) == "silent"
    time.sleep(0.35)
    agent.rate_check(WHO)
    agent.rate_check(WHO)
    assert agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT) is None


def test_admit_deja_pasar_la_baja_sin_gastar_el_paso_de_asesor(make_container) -> None:
    c = make_container(rate_limit_messages=1)
    c.agent.rate_check(WHO)
    c.agent.rate_check(WHO)
    assert admit(c, InboundMessage("wamid.k1", WHO, None, "text", "No me contacten", None)) == (True, None)
    assert admit(c, InboundMessage("wamid.k2", WHO, None, "text", "asesor", None)) == (True, None)
    assert admit(c, InboundMessage("wamid.k3", WHO, None, "text", "No me contacten!!", None)) == (False, "silent")


@pytest.mark.parametrize("texto", ["mejor no", "no gracias", "No me llamen todavía"])
def test_negativas_ambiguas_siguen_silenciadas(hilos, texto: str) -> None:
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(21))
        antes = len(_sent(wa))
        _talk(c, client, [texto], start=100)
    assert len(_sent(wa)) == antes and c.db.list_leads()[0]["status"] == "nuevo"


def test_la_cola_cabe_la_baja_y_la_cancelacion_con_el_hilo_ocupado(make_container) -> None:
    """Con el único hilo ocupado por otro contacto: 20 mensajes, pausa, asesor, datos, foto, cancelar y baja caben
    en la cola (el piso es RATE_LIMIT_MESSAGES + LIMIT_EXTRA_PER_WINDOW); nada se descarta por cola llena."""
    gate = threading.Event()

    def responder(system: str, user: str, schema: Any) -> Any:
        if "lento" in _mensaje(user):
            gate.wait(10)
        return agent_turn("Gracias por escribir.", wants_human="asesor" in _mensaje(user))

    wa, avisos = Recorder(), Recorder()
    c = make_container(llm=FakeLLM(responder), whatsapp=wa, notify=avisos, whatsapp_token="t", phone_number_id=PNID,
                       whatsapp_app_secret=SECRET, notify_webhook_url="https://hooks.example.com/ram",
                       inbound_workers=1, rate_limit_messages=20)
    assert LIMIT_EXTRA_PER_WINDOW == 6 and c.settings.effective_max_pending == 26
    client = TestClient(create_app(c))
    post(client, payload([text_msg("mensaje lento", mid="wamid.lento4", sender="5215500000001")]))
    time.sleep(0.1)
    rafaga = [text_msg(f"Hola {i}", mid=f"wamid.q{i}", sender=WHO) for i in range(21)]
    rafaga += [text_msg("asesor", mid="wamid.q-asesor", sender=WHO), text_msg(DATA, mid="wamid.q-datos", sender=WHO),
               _image(1), text_msg("cancelar", mid="wamid.q-cancelar", sender=WHO),
               text_msg("Ya no me contacten", mid="wamid.q-baja", sender=WHO)]
    post(client, payload(rafaga))
    assert c.dispatcher.pending()[WHO] == 26
    gate.set()
    assert c.dispatcher.wait_idle(20)
    c.dispatcher.shutdown()
    assert not any(m and m.get("descartado") == "cola_llena" for _, m in _rows(c))
    assert {"handoff", "unattended"} <= set(_events(avisos))
    conv = c.db.get_conversation(WHO, "whatsapp")
    assert conv.handoff is False and any(n.startswith("baja:") for n in conv.notes)


# =============================================================================================== C-04
_VARS = ("APP_ENV", "RATE_LIMIT_MESSAGES", "INBOUND_MAX_PENDING_PER_CONTACT", "INBOUND_WORKERS", "LOG_LEVEL")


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


@pytest.mark.parametrize("limite,esperado", [("22", 28), ("30", 36), ("100", 106), ("20", 26), ("5", 25)])
def test_sin_la_variable_el_tope_sube_en_silencio(entorno, limite: str, esperado: int) -> None:
    """Caso original: con RATE_LIMIT_MESSAGES=22, /health culpaba a INBOUND_MAX_PENDING_PER_CONTACT=25, que nadie
    había definido."""
    s = entorno(RATE_LIMIT_MESSAGES=limite)
    assert s.inbound_max_pending_per_contact == s.effective_max_pending == esperado
    assert not any("INBOUND_MAX_PENDING_PER_CONTACT" in w for w in s.config_warnings)
    assert "advertencias_config" not in s.describe()


@pytest.mark.parametrize("limite,tope,esperado", [("22", "25", 28), ("20", "10", 26), ("30", "0", 36)])
def test_con_la_variable_debajo_del_piso_si_advierte(entorno, limite: str, tope: str, esperado: int) -> None:
    s = entorno(RATE_LIMIT_MESSAGES=limite, INBOUND_MAX_PENDING_PER_CONTACT=tope)
    assert s.effective_max_pending == esperado
    assert any(w.startswith(f"INBOUND_MAX_PENDING_PER_CONTACT={tope} ") for w in s.config_warnings)
    assert "INBOUND_MAX_PENDING_PER_CONTACT" in s.describe()["advertencias_config"]


@pytest.mark.parametrize("tope,esperado", [("40", 40), ("26", 26), (" ", 26)])
def test_con_la_variable_valida_no_advierte(entorno, tope: str, esperado: int) -> None:
    s = entorno(INBOUND_MAX_PENDING_PER_CONTACT=tope)
    assert s.effective_max_pending == esperado
    assert not any("INBOUND_MAX_PENDING_PER_CONTACT" in w for w in s.config_warnings)


def test_tope_invalido_advierte_una_sola_vez(entorno) -> None:
    s = entorno(INBOUND_MAX_PENDING_PER_CONTACT="abc")
    avisos = [w for w in s.config_warnings if "INBOUND_MAX_PENDING_PER_CONTACT" in w]
    assert avisos == ["INBOUND_MAX_PENDING_PER_CONTACT='abc' no es un número entero; se usa 26"]
    assert s.effective_max_pending == 26


@pytest.mark.parametrize("tope,advierte", [(None, False), ("25", True)])
def test_health_con_limite_22(entorno, tmp_path: Path, tope: str | None, advierte: bool) -> None:
    """/health (desde el propio servidor) solo muestra la advertencia si el operador definió la variable."""
    extra = {"INBOUND_MAX_PENDING_PER_CONTACT": tope} if tope else {}
    s = entorno(RATE_LIMIT_MESSAGES="22", DB_PATH=str(tmp_path / "leads.db"),
                NOTIFICATIONS_DIR=str(tmp_path / "avisos"), **extra)
    c = build_container(s, llm=None, whatsapp_http=Recorder().client(), notify_http=Recorder().client())
    body = TestClient(create_app(c), client=("127.0.0.1", 50000)).get("/health").json()
    texto = body["config"].get("advertencias_config", "")
    assert ("INBOUND_MAX_PENDING_PER_CONTACT" in texto) is advierte
    assert c.dispatcher is not None and c.settings.effective_max_pending == 28


# =============================================================================================== C-08: orden
def test_historial_en_orden_de_llegada_bajo_cola(make_container) -> None:
    """Caso original: con el hilo ocupado, lo descartado por el límite (y los archivos sin respuesta) se guardaba al
    recibirlo y lo aceptado al procesarlo: el historial quedaba invertido y los primeros turnos veían en su contexto
    mensajes que llegaron después."""
    gate = threading.Event()
    prompts: dict[str, str] = {}

    def responder(system: str, user: str, schema: Any) -> Any:
        mensaje = _mensaje(user)
        prompts[mensaje] = user
        if "lento" in mensaje:
            gate.wait(10)
        return agent_turn("Gracias por escribir.")

    c = make_container(llm=FakeLLM(responder), whatsapp=Recorder(), whatsapp_token="t", phone_number_id=PNID,
                       whatsapp_app_secret=SECRET, inbound_workers=1, rate_limit_messages=3)
    client = TestClient(create_app(c))
    textos = ["primero lento", "segundo", "tercero", "cuarto excede", "tardío uno", "tardío dos"]
    rafaga = [text_msg(t, mid=f"wamid.o{i}", sender=WHO) for i, t in enumerate(textos)]
    rafaga += [_image(1), _image(2), text_msg("tardío tres", mid="wamid.o9", sender=WHO)]
    post(client, payload(rafaga))
    assert c.dispatcher.pending()[WHO] == 4  # segundo, tercero, cuarto (aviso de pausa) y la primera foto
    gate.set()
    assert c.dispatcher.wait_idle(20)
    c.dispatcher.shutdown()
    entrantes = _rows(c)
    assert [t for t, _ in entrantes] == textos + ["[image]", "[image]", "tardío tres"]
    assert [bool(m and m.get("descartado")) for _, m in entrantes] == [False] * 3 + [True] * 3 + [False, False, True]
    for temprano in ("primero lento", "segundo", "tercero"):
        assert "tardío" not in prompts[temprano]


def test_sin_cola_activa_el_descarte_se_registra_en_el_acto(make_container) -> None:
    """Lo que NO cambia: sin mensajes en espera (o sin pool), admit registra el descarte de inmediato."""
    c = make_container(rate_limit_messages=1, inbound_workers=2)
    c.agent.rate_check(WHO)
    c.agent.rate_check(WHO)
    assert admit(c, InboundMessage("wamid.s1", WHO, None, "text", "hola otra vez", None)) == (False, "silent")
    assert _rows(c)[-1] == ("hola otra vez", {"descartado": "limite", "message_id": "wamid.s1"})
    c.dispatcher.shutdown()


def _ev(i: int, sender: str = "A") -> InboundMessage:
    return InboundMessage(f"wamid.d{sender}{i}", sender, None, "text", f"m{i}", None)


def test_defer_record_va_detras_de_los_pendientes_y_no_cuenta_en_el_tope() -> None:
    gate = threading.Event()
    log: list[str] = []

    def handler(ev: InboundMessage, limited: str | None) -> None:
        if ev.text == "m0":
            gate.wait(5)
        log.append(ev.text)

    d = InboundDispatcher(handler, workers=1, max_pending_per_contact=2)
    assert d.defer_record("A", lambda: log.append("antes")) is False  # sin nada delante: se registra en el acto
    assert d.submit(_ev(0))
    time.sleep(0.05)
    assert d.submit(_ev(1)) and d.submit(_ev(2))
    assert d.defer_record("A", lambda: log.append("registro"))
    assert d.pending() == {"A": 2}  # el registro no cuenta
    assert d.submit(_ev(3)) is False  # el tope cuenta solo mensajes
    gate.set()
    assert d.wait_idle(5)
    d.shutdown()
    assert log == ["m0", "m1", "m2", "registro"]


def test_cola_llena_se_registra_en_orden() -> None:
    gate = threading.Event()
    log: list[str] = []

    def handler(ev: InboundMessage, limited: str | None) -> None:
        if ev.text == "m0":
            gate.wait(5)
        log.append(ev.text)

    d = InboundDispatcher(handler, workers=1, max_pending_per_contact=1,
                          on_drop=lambda ev, reason: log.append(f"{reason}:{ev.text}"))
    d.submit(_ev(0))
    time.sleep(0.05)
    d.submit(_ev(1))
    assert d.submit(_ev(2)) is False
    assert log == []  # todavía no: va detrás de m0 y m1
    gate.set()
    assert d.wait_idle(5)
    d.shutdown()
    assert log == ["m0", "m1", "cola_llena:m2"]


def test_registros_formados_tienen_tope_por_contacto() -> None:
    gate = threading.Event()
    log: list[str] = []
    d = InboundDispatcher(lambda ev, _l: (gate.wait(5), log.append(ev.text)), workers=1, max_records_per_contact=2)
    d.submit(_ev(0))
    time.sleep(0.05)
    assert [d.defer_record("A", lambda i=i: log.append(f"r{i}")) for i in range(3)] == [True, True, False]
    gate.set()
    assert d.wait_idle(5)
    d.shutdown()
    assert log == ["m0", "r0", "r1"]


def test_un_registro_que_falla_no_detiene_la_cola() -> None:
    gate = threading.Event()
    log: list[str] = []
    d = InboundDispatcher(lambda ev, _l: (gate.wait(5), log.append(ev.text)), workers=1)
    d.submit(_ev(0))
    time.sleep(0.05)
    d.defer_record("A", lambda: 1 / 0)
    d.submit(_ev(1))
    gate.set()
    assert d.wait_idle(5)
    d.shutdown()
    assert log == ["m0", "m1"]


def test_apagado_registra_en_el_acto() -> None:
    d = InboundDispatcher(lambda ev, _l: None, workers=1)
    d.shutdown()
    assert d.defer_record("A", lambda: None) is False


# =============================================================================================== C-09: Python 3.11
def test_requires_python_311() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["requires-python"] == ">=3.11"


@pytest.mark.skipif(shutil.which("make") is None, reason="sin make")
def test_make_falla_con_un_mensaje_claro_si_python_es_viejo(tmp_path: Path) -> None:
    """Con un intérprete viejo o inexistente, `make` no crea el entorno y explica qué hacer."""
    for nombre in ("Makefile", "requirements.txt", "requirements-dev.txt"):
        shutil.copy(ROOT / nombre, tmp_path / nombre)
    falso = tmp_path / "python3.10"
    falso.write_text("#!/bin/sh\nif [ \"$1\" = \"-V\" ]; then echo 'Python 3.10.20'; exit 0; fi\nexit 1\n")
    falso.chmod(0o755)
    for py in (str(falso), "python-inexistente-9.9"):
        r = subprocess.run(["make", f"PY={py}", "all"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
        assert r.returncode != 0
        assert "se requiere Python 3.11 o superior" in r.stderr and "make PY=python3.12" in r.stderr
        assert not (tmp_path / ".venv").exists()
    assert "Python 3.10.20" in subprocess.run(["make", f"PY={falso}", "all"], cwd=tmp_path, capture_output=True,
                                              text=True, timeout=60).stderr


# =============================================================================================== C-10: ubicación
def test_ubicacion_por_encima_del_limite_queda_en_el_historial_sin_respuesta(make_container) -> None:
    """Documenta el límite: la ubicación cuenta como texto; por encima del límite no se responde (README)."""
    wa = Recorder()
    c = make_container(whatsapp=wa, whatsapp_token="t", phone_number_id=PNID, rate_limit_messages=1)
    for i, t in enumerate(["Hola", "Hola otra vez"]):
        process_inbound(c, InboundMessage(f"wamid.u{i}", WHO, None, "text", t, None))
    loc = {"latitude": 19.4326, "longitude": -99.1332}
    ev = InboundMessage("wamid.u9", WHO, None, "location",
                        "Ubicación compartida por WhatsApp (latitud 19.4326, longitud -99.1332)", None, location=loc)
    antes = len(wa.sent_texts())
    process_inbound(c, ev)
    assert len(wa.sent_texts()) == antes
    texto, meta = _rows(c)[-1]
    assert "19.4326" in texto and meta["descartado"] == "limite" and meta["latitude"] == 19.4326
