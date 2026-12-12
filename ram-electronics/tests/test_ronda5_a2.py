"""Ronda 5, grupo A2: reactivación después de una cancelación o de una baja, avisos a ventas y paso por la pausa del
límite de mensajes. Cada prueba cita el hallazgo que la originó (`_origen`):

- conversaciones#4: tras una baja con varias solicitudes, reactivar devolvía solo la última y el aviso decía que la
  baja quedaba sin efecto aunque las demás siguieran canceladas.
- conversaciones#5: 'sí, pero no me llamen, solo por aquí' ante '¿Quieres reactivarla?' caía en la ayuda general y la
  pregunta pendiente se perdía.
- conversaciones#10: la preferencia de canal llegaba a ventas como 'PROSPECTO PIDE ASESOR'.
- verif-C#0: en la pausa, la retractación que el bot pide tras cancelar ('escribe *reactivar*') se descartaba.
- verif-C#3: en la pausa, la preferencia de contacto y la cancelación probable se descartaban sin aviso.
- verif-C#4: el paso único por ventana se gastaba aunque el aviso fallara o el prospecto cambiara de opinión.

Los teléfonos son ficticios (555) y los dominios, de ejemplo."""
from __future__ import annotations

import copy
import itertools
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import messages as msg
from app.agents import whatsapp_qualifier as Q
from app.agents.whatsapp_qualifier import (LIMIT_PASS_CANCEL, LIMIT_PASS_HUMAN, LIMIT_PASS_OPT_OUT,
                                           LIMIT_PASS_REACTIVATE, LIMIT_PASS_REACTIVATE_ANSWER,
                                           LIMIT_REACTIVATE_PER_WINDOW, attempts_reactivation_answer, limit_control,
                                           limit_pass, reactivation_reply)
from app.config import LIMIT_EXTRA_PER_WINDOW
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import maybe_cancel, prefers_contact_channel
from app.main import create_app
from tests.conftest import KB_PATH, Recorder, filled_kb_data
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos
from tests.test_webhook import PNID, SECRET, payload, post, text_msg

WHO = "5215550000521"
LOT = "Quiero cotizar 40 ONT ZTE F660 que se reinician, en León, Guanajuato"
LOT2 = "20 STB Huawei EC6108V9 que no dan video, en León, Guanajuato"
DATA = "Son 40 ONT Huawei HG8245H que no encienden, en Puebla, Puebla, quiero cotizar"
F1, F2 = "RAM-000001", "RAM-000002"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase.load(KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(copy.deepcopy(_RAW)))


# ----------------------------------------------------------------------------------------------- utilidades
@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base, su carpeta de avisos y un webhook de avisos que registra cada evento."""
    counter = itertools.count()

    def _make(**overrides: Any) -> Any:
        d = tmp_path / f"c{next(counter)}"
        avisos = overrides.pop("notify", None) or Recorder()
        c = make_container(notify=avisos, notify_webhook_url="https://hooks.example.com/ram",
                           db_path=d / "leads.db", notifications_dir=d / "notificaciones", **overrides)
        c.avisos = avisos
        return c
    return _make


def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def statuses(c: Any) -> list[str]:
    with c.db.connect() as con:
        return [r["status"] for r in con.execute("SELECT status FROM leads ORDER BY id").fetchall()]


def notes(c: Any) -> list[str]:
    return c.db.get_conversation(WHO, "whatsapp").notes


def files(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return sorted(p.name for p in d.glob(f"{prefix}*.md")) if d.exists() else []


def read(c: Any, name: str) -> str:
    return (c.settings.notifications_dir / name).read_text(encoding="utf-8")


def bodies(avisos: Recorder, event: str | None = None) -> list[dict[str, Any]]:
    return [b for b in avisos.json_bodies() if event is None or b.get("event") == event]


def events(avisos: Recorder) -> list[str]:
    return [b.get("event") for b in avisos.json_bodies()]


# Webhook real con hilos (como en test_entrada_ronda4): la admisión calcula el límite a la hora de llegada.
@pytest.fixture
def hilos(make_container: Any) -> Any:
    def _make(**overrides: Any) -> tuple[Any, TestClient, Recorder, Recorder]:
        wa = overrides.pop("wa", None) or Recorder()
        avisos = overrides.pop("avisos", None) or Recorder()
        overrides.setdefault("inbound_workers", 4)
        c = make_container(whatsapp=wa, notify=avisos, whatsapp_token="t", phone_number_id=PNID,
                           whatsapp_app_secret=SECRET, notify_webhook_url="https://hooks.example.com/ram",
                           **overrides)
        return c, TestClient(create_app(c)), wa, avisos
    return _make


def _talk(c: Any, client: TestClient, textos: list[str], start: int = 0) -> None:
    """Un mensaje por POST, esperando a que el despachador termine cada uno (orden determinista)."""
    for i, texto in enumerate(textos, start=start):
        assert post(client, payload([text_msg(texto, mid=f"wamid.r5a2.{i}", sender=WHO)])).status_code == 200
        assert c.dispatcher.wait_idle(20)


def _sent(wa: Recorder) -> list[str]:
    return [b["text"]["body"] for b in wa.json_bodies() if b.get("type") == "text" and b.get("to") == WHO]


def _metas(c: Any, n: int) -> list[str | None]:
    """'limite' o None (procesado) de los últimos n mensajes entrantes."""
    con = sqlite3.connect(c.settings.db_path)
    try:
        rows = con.execute("SELECT meta_json FROM messages WHERE contact_id = ? AND direction = 'in' ORDER BY id",
                           (WHO,)).fetchall()
    finally:
        con.close()
    return [(json.loads(m) if m else {}).get("descartado") for (m,) in rows[-n:]]


def _relleno(n: int) -> list[str]:
    return [f"¿Siguen ahí? {i}" for i in range(n)]


def _caido() -> Recorder:
    return Recorder(lambda req: httpx.Response(500, text="caído"))


def _sano(req: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


def _bloqueo(tmp_path: Path) -> Path:
    """Carpeta de avisos imposible de crear: el aviso solo llega si el webhook responde."""
    archivo = tmp_path / "no_es_carpeta.txt"
    archivo.write_text("x")
    return archivo / "notificaciones"


# ======================================================================= conversaciones#4: baja con varias solicitudes
@pytest.mark.parametrize("retracta", [["reactivar"], ["perdón, me equivoqué", "sí"], ["Quiero retomarla", "sí"],
                                      ["No quería cancelar", "Sí, por favor"]])
def test_reactivar_tras_una_baja_devuelve_todas_sus_solicitudes(fresh, retracta: list[str]) -> None:
    """_origen: conversaciones#4. Antes: estados ['cancelado_por_cliente', 'nuevo'] y el aviso de RAM-000002 decía
    'esa baja queda sin efecto' con RAM-000001 cancelada y marcada NO CONTACTAR."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2)
    assert statuses(c) == ["nuevo", "nuevo"]
    talk(c, "No me contacten")
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"]
    r = talk(c, *retracta)[-1]
    assert statuses(c) == ["nuevo", "nuevo"], r.text
    assert r.text == msg.lead_reactivated([F1, F2]) and f"*{F1}* y *{F2}*" in r.text
    for f in (F1, F2):  # un aviso de reactivación por folio
        aviso = read(c, f"lead_{f}_2.md")
        assert "SOLICITUD REACTIVADA" in aviso and "baja queda sin efecto" in aviso and f"{F1}, {F2}" in aviso
    assert files(c, "lead_") == sorted([f"lead_{F1}.md", f"lead_{F1}_2.md", f"lead_{F2}.md", f"lead_{F2}_2.md"])
    assert not any(n.startswith(("baja:", "baja_avisada:", "reactivar_pendiente:")) for n in notes(c))


def test_la_pregunta_tras_la_baja_nombra_todas_las_solicitudes(fresh) -> None:
    """_origen: conversaciones#4. La confirmación solo mencionaba la última solicitud."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, "No me contacten")
    r = talk(c, "perdón, me equivoqué")[-1]
    assert r.text == msg.confirm_reactivation([F1, F2]) and "¿Quieres reactivarlas?" in r.text
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"]


@pytest.mark.parametrize("negativa", ["No la reactiven", "No, que sigan canceladas", "no"])
def test_dejarlas_canceladas_tras_la_baja_las_nombra_todas(fresh, negativa: str) -> None:
    """_origen: conversaciones#4 (control): el 'no' deja canceladas todas las de la baja y lo dice."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, "No me contacten", "perdón, me equivoqué")
    r = talk(c, negativa)[-1]
    assert r.text == msg.cancel_stays([F1, F2]) and "siguen canceladas" in r.text
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"]
    assert files(c, f"lead_{F1}_2") == [] and files(c, f"lead_{F2}_2") == []


def test_si_queda_alguna_de_la_baja_cancelada_el_aviso_no_dice_sin_efecto(fresh) -> None:
    """_origen: conversaciones#4. La última solicitud se canceló con *cancelar* antes de la baja, que canceló la otra:
    *reactivar* devuelve la última, y el aviso dice que la baja sigue vigente para la otra (no que quedó sin
    efecto); la nota de la baja se conserva con ella."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, "cancelar", "No me contacten")
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"]
    r = talk(c, "reactivar")[-1]
    assert statuses(c) == ["cancelado_por_cliente", "nuevo"] and r.text == msg.lead_reactivated(F2), r.text
    aviso = read(c, f"lead_{F2}_2.md")
    assert "sin efecto" not in aviso and f"esa baja sigue vigente para {F1}" in aviso and "no lo contacten" in aviso
    assert any(n.startswith("baja:") and n.endswith("|1") for n in notes(c)), notes(c)


def test_una_sola_solicitud_tras_la_baja_no_cambia(fresh) -> None:
    """_origen: conversaciones#4 (control): con una sola solicitud, el mensaje y el aviso son los de la ronda 4."""
    c = fresh()
    talk(c, DATA, "No me contacten")
    r = talk(c, "reactivar")[-1]
    assert r.text == ("Listo, reactivé tu solicitud con folio *RAM-000001* y avisé al equipo comercial. Un asesor "
                      "revisará la información y te contactará por este medio para continuar con la cotización.")
    assert "baja queda sin efecto" in read(c, f"lead_{F1}_2.md") and statuses(c) == ["nuevo"]


def test_cancelar_sin_baja_reactiva_solo_esa(fresh) -> None:
    """_origen: conversaciones#4 (control): sin baja, *reactivar* devuelve solo la última cancelada."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, "cancelar")
    r = talk(c, "reactivar")[-1]
    assert statuses(c) == ["nuevo", "nuevo"] and r.text == msg.lead_reactivated(F2)
    assert "baja" not in read(c, f"lead_{F2}_2.md") and files(c, f"lead_{F1}_2") == []


def test_una_baja_nueva_tras_reactivar_vuelve_a_cancelar_todas(fresh) -> None:
    """_origen: conversaciones#4 (control): la baja reactivada se puede repetir y vuelve a cubrir todas."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, "No me contacten", "reactivar")
    r = talk(c, "Ya no me contacten")[-1]
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"] and f"*{F1}* y *{F2}*" in r.text
    assert any(n.startswith("baja:") and n.endswith("|1,2") for n in notes(c)), notes(c)


# ===================================================================== conversaciones#5: confirmación con matiz
MATICES = ["sí, pero no me llamen, solo por aquí", "Sí, pero solo por WhatsApp", "claro, pero mándenme todo por correo",
           "Sí, en la tarde", "va, solo por mensaje", "sí, nada más que no me llamen", "Sí por favor, solo por aquí",
           "Sí, pero escríbanme después de las 4", "Sí, pero no me llamen"]


@pytest.mark.parametrize("respuesta", MATICES)
def test_si_con_matiz_reactiva_y_pasa_la_preferencia(fresh, respuesta: str) -> None:
    """_origen: conversaciones#5. Antes: la respuesta caía en la ayuda general, la pregunta se perdía y la solicitud
    seguía cancelada; la preferencia no llegaba a ventas."""
    c = fresh()
    talk(c, DATA, "No me contacten", "perdón, me equivoqué")
    assert "reactivar_pendiente:1" in notes(c)
    r = talk(c, respuesta)[-1]
    assert statuses(c) == ["nuevo"], r.text
    assert r.text == msg.lead_reactivated(F1, preference=True) and "te contactará por este medio" not in r.text
    linea = " ".join(respuesta.split())
    assert linea in read(c, f"lead_{F1}_2.md")
    (pref,) = files(c, "preferencia_")
    assert linea in read(c, pref) and f"PREFERENCIA DE CONTACTO · {F1}" in read(c, pref)
    assert not any(n.startswith(("baja:", "reactivar_pendiente:")) for n in notes(c))


def test_si_con_matiz_tras_varias_solicitudes(fresh) -> None:
    """_origen: conversaciones#4 + conversaciones#5: el sí con matiz reactiva todas las de la baja."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, "No me contacten", "perdón, me equivoqué")
    r = talk(c, "sí, pero no me llamen, solo por aquí")[-1]
    assert statuses(c) == ["nuevo", "nuevo"] and r.text == msg.lead_reactivated([F1, F2], preference=True)
    (pref,) = files(c, "preferencia_")
    assert f"{F1} · {F2}" in read(c, pref)


@pytest.mark.parametrize("respuesta", ["sí, pero no sé", "ok", "bueno", "mmm", "pues", "Sí, pero déjame ver",
                                       "Sí, pero lo consulto", "Sí, pero en dos semanas"])
def test_respuesta_que_no_se_entiende_vuelve_a_preguntar(fresh, respuesta: str) -> None:
    """_origen: conversaciones#5. Una respuesta que no se entiende vuelve a preguntar (no la ayuda general) y la
    pregunta sigue pendiente: el 'sí' siguiente reactiva. Un 'sí, pero …' que no es una preferencia de contacto
    tampoco confirma ('Sí, pero déjame ver' es una duda): ante la duda, se pregunta otra vez."""
    c = fresh()
    talk(c, DATA, "No me contacten", "perdón, me equivoqué")
    r = talk(c, respuesta)[-1]
    assert r.text == msg.reactivation_unclear(F1) and statuses(c) == ["cancelado_por_cliente"], r.text
    assert "reactivar_pendiente:1" in notes(c)
    r = talk(c, "sí")[-1]
    assert statuses(c) == ["nuevo"] and "reactivé" in r.text


def test_la_preferencia_anterior_se_conserva_al_volver_a_preguntar(fresh) -> None:
    """_origen: conversaciones#5: la preferencia escrita al retractarse viaja aunque haya una respuesta confusa."""
    c = fresh()
    talk(c, DATA, "No me contacten", "No, no quiero cancelar, solo que no me llamen", "sí, pero no sé")
    r = talk(c, "sí")[-1]
    assert statuses(c) == ["nuevo"] and r.text == msg.lead_reactivated(F1, preference=True)
    assert "solo que no me llamen" in read(c, f"lead_{F1}_2.md")


@pytest.mark.parametrize("respuesta", ["sí, pero mejor no", "Sí, pero todavía no", "sí, pero no la reactiven",
                                       "claro, pero luego", "sí, pero ya no"])
def test_si_que_duda_o_niega_no_reactiva(fresh, respuesta: str) -> None:
    """_origen: conversaciones#5 (control): el matiz que duda o niega no confirma."""
    c = fresh()
    talk(c, DATA, "No me contacten", "perdón, me equivoqué")
    r = talk(c, respuesta)[-1]
    assert statuses(c) == ["cancelado_por_cliente"], r.text
    assert r.text in (msg.cancel_stays(F1), msg.reactivation_unclear(F1)), r.text
    assert files(c, "preferencia_") == []


@pytest.mark.parametrize("respuesta", ["sí, pero no me contacten", "Sí, pero ya no me escriban"])
def test_si_con_baja_no_reactiva(fresh, respuesta: str) -> None:
    """_origen: conversaciones#5 (control): 'sí, pero no me contacten' no es un sí: sigue la baja."""
    c = fresh()
    talk(c, DATA, "No me contacten", "perdón, me equivoqué")
    r = talk(c, respuesta)[-1]
    assert statuses(c) == ["cancelado_por_cliente"] and "reactivé" not in r.text, r.text
    assert files(c, "preferencia_") == []


def test_peticion_de_asesor_con_la_pregunta_pendiente_sigue_su_flujo(fresh) -> None:
    """_origen: conversaciones#5 (control): 'Sí, asesor por favor' no se lee como respuesta confusa."""
    c = fresh()
    talk(c, DATA, "No me contacten", "perdón, me equivoqué")
    r = talk(c, "Sí, asesor por favor")[-1]
    assert "Avisé a un asesor" in r.text and "handoff" in events(c.avisos), r.text


def test_sin_pregunta_pendiente_el_si_con_matiz_no_reactiva(fresh) -> None:
    """_origen: conversaciones#5 (control): sin '¿Quieres reactivarla?', un sí suelto no reactiva nada."""
    c = fresh()
    talk(c, DATA, "cancelar")
    talk(c, "sí, pero no me llamen, solo por aquí")
    assert statuses(c) == ["cancelado_por_cliente"]


@pytest.mark.parametrize("texto,esperado", [
    ("sí", (True, False)), ("Sí, claro", (True, False)), ("va", (True, False)), ("Sale, gracias", (True, False)),
    ("sí, pero no me llamen, solo por aquí", (True, True)), ("Claro, solo por WhatsApp", (True, True)),
    ("ok", (False, False)), ("gracias", (False, False)), ("Sí, ¿cuánto cuesta?", (False, False)),
    ("sí, pero mejor no", (False, False)), ("sí, pero no me contacten", (False, False)),
    ("No me llamen", (False, False)), ("sí " + "pero " * 80, (False, False))])
def test_reactivation_reply(texto: str, esperado: tuple[bool, bool]) -> None:
    """_origen: conversaciones#5."""
    assert reactivation_reply(texto) == esperado


@pytest.mark.parametrize("texto", ["ok", "bueno", "Sí, pero no sé", "no sé, tal vez"])
def test_intento_de_respuesta(texto: str) -> None:
    """_origen: conversaciones#5."""
    assert attempts_reactivation_answer(texto)


@pytest.mark.parametrize("texto", ["¿Cuánto cuesta?", "Sí, asesor por favor", "Sí, son 40 ONT", "Hola",
                                   "Bueno, quiero cotizar otro lote", "ok " * 10])
def test_no_es_intento_de_respuesta(texto: str) -> None:
    """_origen: conversaciones#5 (control): preguntas, asesor, datos o mensajes largos siguen el flujo normal."""
    assert not attempts_reactivation_answer(texto)


# ================================================================ conversaciones#10: aviso propio de preferencia
PREFERENCIAS = ["No me llamen, solo mándenme la cotización por aquí", "No me llamen en la mañana, mejor en la tarde",
                "Prefiero que me llamen, no me manden mensajes", "No me hablen al celular, márquenme a la oficina"]


@pytest.mark.parametrize("texto", PREFERENCIAS)
def test_la_preferencia_llega_como_preferencia_no_como_asesor(fresh, texto: str) -> None:
    """_origen: conversaciones#10. Antes: asesor_*.md y evento 'handoff' con 'PROSPECTO PIDE ASESOR'."""
    c = fresh()
    talk(c, DATA)
    r = talk(c, texto)[-1]
    assert "le pasé tu mensaje" in r.text and statuses(c) == ["nuevo"], r.text
    assert files(c, "asesor_") == []
    (pref,) = files(c, "preferencia_")
    aviso = read(c, pref)
    assert aviso.startswith("# Preferencia de contacto") and f"PREFERENCIA DE CONTACTO · {F1} ·" in aviso
    assert texto in aviso and "PIDE ASESOR" not in aviso and f"Solicitudes activas: {F1}." in aviso
    assert events(c.avisos) == ["lead_created", "contact_preference"]
    (body,) = bodies(c.avisos, "contact_preference")
    assert body["folios"] == [F1] and body["handoff"] is False and body["paused"] is False
    assert texto in body["text"] and "PIDE ASESOR" not in body["text"]


def test_la_preferencia_con_dos_solicitudes_lleva_ambos_folios(fresh) -> None:
    """_origen: conversaciones#10: el aviso lleva los folios activos."""
    c = fresh()
    talk(c, LOT, "cotizar", LOT2, PREFERENCIAS[0])
    (body,) = bodies(c.avisos, "contact_preference")
    assert body["folios"] == [F1, F2] and f"{F1} · {F2}" in body["text"]


def test_la_preferencia_tras_pedir_asesor_es_otro_aviso(fresh) -> None:
    """_origen: conversaciones#10: sin solicitud y con asesor avisado, la preferencia llega aparte y lo dice."""
    c = fresh()
    talk(c, "Quiero hablar con un asesor", PREFERENCIAS[2])
    assert events(c.avisos) == ["handoff", "contact_preference"]
    (pref,) = files(c, "preferencia_")
    aviso = read(c, pref)
    assert "No tiene solicitudes activas." in aviso and "Ya había pedido un asesor" in aviso
    assert bodies(c.avisos, "contact_preference")[0]["handoff"] is True
    assert len(files(c, "asesor_")) == 1


def test_la_preferencia_sin_aviso_entregado_no_dice_le_pase(fresh, monkeypatch) -> None:
    """_origen: conversaciones#10 (control): con el aviso caído se sigue diciendo que no se pudo pasar."""
    c = fresh(notify=_caido())
    talk(c, DATA)
    monkeypatch.setattr(c.notifier, "_write_file", lambda *a, **k: None)
    r = talk(c, PREFERENCIAS[0])[-1]
    assert r.text == msg.contact_preference_noted(F1, False)


@pytest.mark.parametrize("texto", ["No me llamen, estoy manejando", "No me llamen mañana",
                                   "No me llamen, orita no puedo"])
def test_pedir_esperar_tambien_es_preferencia(fresh, texto: str) -> None:
    """_origen: conversaciones#10 + punto (1) de A1: la espera (asks_to_wait) llega con el mismo aviso propio."""
    c = fresh()
    talk(c, DATA, texto)
    assert events(c.avisos) == ["lead_created", "contact_preference"] and files(c, "asesor_") == []
    assert texto in bodies(c.avisos, "contact_preference")[0]["text"] and statuses(c) == ["nuevo"]


def test_preferencia_que_ademas_pide_asesor_lo_dice(fresh) -> None:
    """_origen: conversaciones#10 + punto (1) de A1: si el mismo mensaje pide asesor, el aviso lo dice."""
    c = fresh()
    texto = "No me llamen, estoy manejando, mejor un asesor por aquí"
    talk(c, DATA, texto)
    (body,) = bodies(c.avisos, "contact_preference")
    assert body["asks_human"] is True and body["text"].startswith("PREFERENCIA DE CONTACTO · TAMBIÉN PIDE ASESOR")
    assert "Además pide hablar con un asesor" in body["text"]
    talk(c, PREFERENCIAS[0])  # control: sin asesor, el aviso no lo dice
    assert bodies(c.avisos, "contact_preference")[1]["asks_human"] is False
    assert "PIDE ASESOR" not in bodies(c.avisos, "contact_preference")[1]["text"]


@pytest.mark.parametrize("texto,pide", [("No me llamen, estoy manejando, mejor un asesor por aquí", True),
                                        ("No me llamen, mejor que me escriba un asesor", True),
                                        ("Prefiero que me llamen, no me manden mensajes", False),
                                        ("No me hablen al celular, márquenme a la oficina", False),
                                        ("No me llamen, solo mándenme la cotización", False)])
def test_preference_asks_human(texto: str, pide: bool) -> None:
    """_origen: conversaciones#10 + punto (1) de A1: pedir que lo llamen es la preferencia, no un asesor aparte."""
    assert Q.contact_preference(texto) and Q.preference_asks_human(texto) is pide


def test_tras_la_baja_pedir_asesor_no_pregunta_por_reactivar(fresh) -> None:
    """_origen: punto (3) de A1 (preexistente): 'Bueno, siempre sí, pásame con un asesor' tras una baja pedía
    confirmar la reactivación; ahora sigue el flujo de asesor."""
    c = fresh()
    talk(c, DATA, "No me contacten")
    r = talk(c, "Bueno, siempre sí, pásame con un asesor")[-1]
    assert "¿Quieres reactivarla?" not in r.text and "Avisé a un asesor" in r.text, r.text
    assert events(c.avisos)[-1] == "handoff"
    assert not any(n.startswith(("baja:", "reactivar_pendiente:")) for n in notes(c))


def test_tras_la_baja_la_retractacion_sin_asesor_sigue_preguntando(fresh) -> None:
    """_origen: punto (3) de A1 (control): sin asesor, la retractación tras la baja se sigue confirmando."""
    c = fresh()
    talk(c, DATA, "No me contacten")
    r = talk(c, "Bueno, siempre sí")[-1]
    assert r.text == msg.confirm_reactivation(F1) and statuses(c) == ["cancelado_por_cliente"]


def test_baja_sigue_siendo_baja(fresh) -> None:
    """_origen: conversaciones#10 (control): una baja no se convierte en preferencia."""
    c = fresh()
    talk(c, DATA, "No me contacten")
    assert "opt_out" in events(c.avisos) and "contact_preference" not in events(c.avisos)
    assert files(c, "preferencia_") == []


# ================================================================== verif-C#0: retractarse durante la pausa
RETRACTACIONES = ["reactivar", "No, espera, fue un error", "Me equivoqué, reactívala por favor", "No quería cancelar"]


@pytest.mark.parametrize("texto", RETRACTACIONES)
def test_la_retractacion_tras_cancelar_cruza_la_pausa(hilos, texto: str) -> None:
    """_origen: verif-C#0. Antes: la retractación quedaba {'descartado': 'limite'} y el lead seguía cancelado."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Cancela mi solicitud", texto])
    assert [ld["status"] for ld in c.db.list_leads()] == ["nuevo"]
    assert _metas(c, 2) == [None, None]
    assert events(avisos) == ["lead_created", "lead_cancelled", "lead_created"]
    assert "reactivé tu solicitud" in _sent(wa)[-1]


def test_la_retractacion_tras_la_baja_cruza_la_pausa(hilos) -> None:
    """_origen: verif-C#0: lo mismo tras una baja ('escribe *reactivar*')."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Ya no me contacten", "No, espera, *reactivar*"])
    assert [ld["status"] for ld in c.db.list_leads()] == ["nuevo"] and _metas(c, 2) == [None, None]
    assert events(avisos)[-1] == "lead_created" and "opt_out" in events(avisos)


def test_la_respuesta_a_la_pregunta_cruza_la_pausa(hilos) -> None:
    """_origen: verif-C#0 + conversaciones#5: tras la baja, 'perdón, me equivoqué' pregunta y el sí con matiz que
    responde también cruza la pausa."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20)
              + ["Ya no me contacten", "perdón, me equivoqué", "sí, pero no me llamen, solo por aquí"])
    assert [ld["status"] for ld in c.db.list_leads()] == ["nuevo"] and _metas(c, 3) == [None, None, None]
    assert "¿Quieres reactivarla?" in _sent(wa)[-2] and _sent(wa)[-1] == msg.lead_reactivated(F1, preference=True)
    assert "contact_preference" in events(avisos)


def test_la_respuesta_que_parece_baja_cruza_la_pausa_con_la_pregunta_pendiente(hilos) -> None:
    """_origen: verif-C#0 + conversaciones#5: 'Sí, pero no me llamen' se lee como baja fuera de contexto; con la
    pregunta pendiente y el paso de baja ya gastado, pasa como respuesta y reactiva con la preferencia."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Ya no me contacten", "perdón, me equivoqué", "Sí, pero no me llamen"])
    assert _metas(c, 3) == [None, None, None] and [ld["status"] for ld in c.db.list_leads()] == ["nuevo"]
    assert _sent(wa)[-1] == msg.lead_reactivated(F1, preference=True)


def test_la_baja_repetida_sin_pregunta_sigue_silenciada(hilos) -> None:
    """_origen: verif-C#0 (control): tras la baja, otra baja sin la pregunta pendiente no usa el paso de respuesta."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Ya no me contacten", "No me contacten", "Sí, pero no me llamen"])
    assert _metas(c, 3) == [None, "limite", "limite"] and events(avisos).count("opt_out") == 1


def test_sin_cancelacion_previa_reactivar_sigue_silenciado(hilos) -> None:
    """_origen: verif-C#0 (control): sin una cancelación que la abra, *reactivar* no abre la pausa."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(21))
        antes = len(_sent(wa))
        _talk(c, client, ["reactivar", "No quería cancelar", "sí"], start=100)
    assert len(_sent(wa)) == antes and _metas(c, 3) == ["limite"] * 3
    assert [ld["status"] for ld in c.db.list_leads()] == ["nuevo"]


def test_repetir_la_retractacion_no_abre_la_pausa(hilos) -> None:
    """_origen: verif-C#0 (control): el paso sirve para un mensaje; ya reactivada, repetirla se descarta."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Cancela mi solicitud", "reactivar", "reactivar", "reactivar"])
    assert _metas(c, 4) == [None, None, "limite", "limite"]
    assert events(avisos).count("lead_created") == 2


def test_paso_de_reactivacion_en_rate_check(make_container) -> None:
    """_origen: verif-C#0: el paso se abre al cancelar, sirve para un mensaje y tiene tope por ventana."""
    agent = make_container(rate_limit_messages=1).agent
    agent.rate_check(WHO)
    agent.rate_check(WHO)
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE) == "silent"  # nadie lo abrió
    agent.open_reactivation_pass(WHO)
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE_ANSWER) == "silent"  # sin pregunta pendiente
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE) is None
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE) == "silent"  # gastado
    agent.open_reactivation_pass(WHO, confirm=True)
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE_ANSWER) is None
    agent.open_reactivation_pass(WHO)
    agent.close_reactivation_pass(WHO)
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE) == "silent"  # cerrado
    for _ in range(LIMIT_REACTIVATE_PER_WINDOW + 2):
        agent.open_reactivation_pass(WHO)
        agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE)
    agent.open_reactivation_pass(WHO)
    assert agent.rate_check(WHO, control=LIMIT_PASS_REACTIVATE) == "silent"  # tope por ventana
    assert agent.rate_check(WHO, control=LIMIT_PASS_CANCEL) is None  # los demás pasos no cambian


@pytest.mark.parametrize("texto,paso", [("reactivar", LIMIT_PASS_REACTIVATE),
                                        ("No, espera, fue un error", LIMIT_PASS_REACTIVATE),
                                        ("No quería cancelar", LIMIT_PASS_REACTIVATE),
                                        ("Ya no me contacten", LIMIT_PASS_OPT_OUT),
                                        ("cancelar", LIMIT_PASS_CANCEL)])
def test_limit_pass_reactivar(texto: str, paso: str) -> None:
    """_origen: verif-C#0."""
    assert limit_pass(texto) == paso


@pytest.mark.parametrize("texto", ["sí", "Sí, pero solo por WhatsApp", "No la reactiven", "ok"])
def test_limit_control_respuesta(texto: str) -> None:
    """_origen: verif-C#0 + conversaciones#5: la respuesta a la pregunta tiene su propio paso."""
    assert limit_pass(texto) is None and limit_control(texto) == LIMIT_PASS_REACTIVATE_ANSWER


@pytest.mark.parametrize("texto", ["Hola", "¿Siguen ahí? 3", "asesor", "", DATA, "x " * 200])
def test_limit_control_sin_paso(texto: str) -> None:
    """_origen: verif-C#0 (control)."""
    assert limit_control(texto) is None


def test_la_cola_no_cambia_de_tope() -> None:
    """_origen: verif-C#0 (control): los pasos nuevos se abren al procesar, no amplían la cola."""
    assert LIMIT_EXTRA_PER_WINDOW == 6


# ======================================================== verif-C#3: preferencia y cancelación probable en la pausa
@pytest.mark.parametrize("texto", ["No me llamen, solo mándenme la cotización por WhatsApp",
                                   "No me llamen en la mañana, mejor en la tarde",
                                   "Por favor no me llamen, mejor escríbanme por aquí"])
def test_la_preferencia_en_la_pausa_llega_a_ventas(hilos, texto: str) -> None:
    """_origen: verif-C#3. Antes: {'descartado': 'limite'} y ventas no recibía nada."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(21))
        antes = len(_sent(wa))
        _talk(c, client, [texto], start=100)
    assert len(_sent(wa)) == antes and _metas(c, 1) == ["limite"]  # sigue sin respuesta: la pausa no se abre
    (body,) = bodies(avisos, "contact_preference")
    assert body["paused"] is True and body["folios"] == [F1] and texto in body["text"]
    assert "durante la pausa" in body["text"] and [ld["status"] for ld in c.db.list_leads()] == ["nuevo"]


def test_pedir_esperar_en_la_pausa_llega_a_ventas(hilos) -> None:
    """_origen: verif-C#3 + punto (1) de A1: 'No me llamen, estoy manejando' en la pausa también avisa."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(21) + ["No me llamen, estoy manejando"])
    (body,) = bodies(avisos, "contact_preference")
    assert body["paused"] is True and body["folios"] == [F1] and _metas(c, 1) == ["limite"]


def test_la_preferencia_en_la_pausa_tras_pedir_asesor(hilos) -> None:
    """_origen: verif-C#3: con un asesor avisado y sin solicitud, también llega."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, ["Quiero hablar con un asesor"] + _relleno(21) + [PREFERENCIAS[0]])
    assert events(avisos) == ["handoff", "contact_preference"]
    assert bodies(avisos, "contact_preference")[0]["handoff"] is True


@pytest.mark.parametrize("texto", ["Ya no la vamos a necesitar", "Gracias pero ya no",
                                   "Ya conseguimos quien las repare"])
def test_la_cancelacion_probable_en_la_pausa_avisa_sin_cancelar(hilos, texto: str) -> None:
    """_origen: verif-C#3: la cancelación probable llega como mensaje sin atender con el folio; no se cancela."""
    assert maybe_cancel(texto)
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(21) + [texto])
    (body,) = bodies(avisos, "unattended")
    assert body["reason"] == "cancelacion" and body["folios"] == [F1] and "POSIBLE CANCELACIÓN" in body["text"]
    assert "sigue activa" in body["text"] and [ld["status"] for ld in c.db.list_leads()] == ["nuevo"]


def test_sin_solicitud_ni_asesor_la_preferencia_en_la_pausa_no_avisa(hilos) -> None:
    """_origen: verif-C#3 (control): como fuera de la pausa, sin solicitud ni asesor no hay a quién avisar; el
    aviso de la ventana queda libre para unos datos del lote."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21) + [PREFERENCIAS[0], "Ya no la vamos a necesitar", DATA])
    assert events(avisos) == ["unattended"]
    assert "cancelacion" not in json.dumps(bodies(avisos)[0])


def test_un_solo_aviso_por_ventana_en_la_pausa(hilos) -> None:
    """_origen: verif-C#3 (control): la preferencia comparte el aviso único de la ventana."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, [DATA] + _relleno(21) + PREFERENCIAS[:2] + ["Ya no la vamos a necesitar"])
    assert events(avisos) == ["lead_created", "contact_preference"]


def test_los_datos_en_la_pausa_siguen_igual(hilos) -> None:
    """_origen: verif-C#3 (control): el aviso por datos del lote no cambia (sin 'reason')."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21) + [DATA])
    (body,) = bodies(avisos, "unattended")
    assert "reason" not in body and "trae datos de una cotización" in body["text"]


@pytest.mark.parametrize("texto", ["¿Siguen ahí?", "Hola", "ok", "x " * 2000])
def test_texto_comun_no_reserva_el_aviso(make_container, texto: str) -> None:
    """_origen: verif-C#3 (control): solo la preferencia, la cancelación probable o los datos reservan el aviso."""
    agent = make_container().agent
    assert not agent.claim_limit_notice(WHO, texto)
    assert prefers_contact_channel(PREFERENCIAS[0]) and agent.claim_limit_notice(WHO, PREFERENCIAS[0])


# =========================================================== verif-C#4: el paso se devuelve si el aviso falló
def test_el_asesor_que_falla_se_puede_repetir_en_la_pausa(hilos, tmp_path: Path) -> None:
    """_origen: verif-C#4 (a). Antes: el segundo *asesor* se descartaba y handoff quedaba en False."""
    caido = _caido()
    c, client, wa, avisos = hilos(avisos=caido, notifications_dir=_bloqueo(tmp_path))
    with client:
        _talk(c, client, _relleno(21) + ["asesor"])
        assert msg.handoff_failed() in _sent(wa)[-1]
        caido.handler = _sano
        _talk(c, client, ["asesor"], start=100)
        assert "Avisé a un asesor" in _sent(wa)[-1]
        antes = len(_sent(wa))
        _talk(c, client, ["asesor"], start=101)  # ya avisado: el paso no se devuelve
    assert len(_sent(wa)) == antes and _metas(c, 3) == [None, None, "limite"]
    assert c.db.get_conversation(WHO, "whatsapp").handoff is True


def test_el_paso_se_devuelve_una_sola_vez_por_ventana(hilos, tmp_path: Path) -> None:
    """_origen: verif-C#4 (control): con el aviso siempre caído, no se abre la pausa sin tope."""
    c, client, wa, avisos = hilos(avisos=_caido(), notifications_dir=_bloqueo(tmp_path))
    with client:
        _talk(c, client, _relleno(21) + ["asesor", "asesor", "asesor"])
    assert _metas(c, 3) == [None, None, "limite"]


def test_la_baja_que_falla_se_puede_repetir_en_la_pausa(hilos, tmp_path: Path) -> None:
    """_origen: verif-C#4 (b). Antes: la baja repetida se descartaba y ventas nunca recibía 'NO CONTACTAR'."""
    caido = _caido()
    c, client, wa, avisos = hilos(avisos=caido, notifications_dir=_bloqueo(tmp_path))
    with client:
        _talk(c, client, [DATA] + _relleno(20) + ["Ya no me contacten"])
        assert "no pude avisar" in _sent(wa)[-1]
        caido.handler = _sano
        _talk(c, client, ["Ya no me contacten"], start=100)
    assert "avisé al equipo comercial que no quieres que te contacten" in _sent(wa)[-1]
    assert _metas(c, 2) == [None, None]
    assert any(n.startswith("baja_avisada:") for n in c.db.get_conversation(WHO, "whatsapp").notes)


def test_baja_asesor_baja_en_la_pausa(hilos) -> None:
    """_origen: verif-C#4 (c). Antes: la última baja se descartaba y ventas quedaba con ['opt_out', 'handoff'].
    Con la rama de A1, 'Bueno, sí, asesor' tras la baja no la levanta: el bot pide escribir *asesor*, y ese *asesor*
    cruza la pausa (el paso se devuelve); después, la nueva baja también."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21) + ["Ya no me contacten", "Bueno, sí, asesor"])
        assert _sent(wa)[-1] == msg.opt_out_handoff_check() and events(avisos) == ["opt_out"]
        _talk(c, client, ["asesor", "No, mejor ya no me contacten"], start=100)
    assert _metas(c, 4) == [None, None, None, None]
    assert events(avisos) == ["opt_out", "handoff", "opt_out"]
    assert c.db.get_conversation(WHO, "whatsapp").handoff is False


def test_baja_y_asesor_de_cortesia_en_la_pausa_no_abre_mas(hilos) -> None:
    """_origen: verif-C#4 (control): la devolución por la pregunta de A1 es una por ventana."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21) + ["Ya no me contacten", "Bueno, sí, asesor", "Ok, asesor", "Sí, asesor"])
    assert _metas(c, 4) == [None, None, None, "limite"] and events(avisos) == ["opt_out"]


def test_asesor_baja_asesor_en_la_pausa_y_su_tope(hilos) -> None:
    """_origen: verif-C#4 (c), al revés, y el tope: cada paso se devuelve una vez por ventana."""
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21) + ["asesor", "Ya no me contacten", "Sí, asesor por favor", "No me contacten",
                                         "asesor"])
    assert _metas(c, 5) == [None, None, None, None, "limite"]
    assert events(avisos) == ["handoff", "opt_out", "handoff", "opt_out"]


def test_release_pass_en_rate_check(make_container) -> None:
    """_origen: verif-C#4: release_pass solo devuelve un paso usado, una vez por ventana y por tipo."""
    agent = make_container(rate_limit_messages=1).agent
    agent.rate_check(WHO)
    agent.rate_check(WHO)
    agent.release_pass(WHO, LIMIT_PASS_HUMAN)  # no lo ha usado: nada que devolver (y no gasta la devolución)
    assert agent.rate_check(WHO, human=True) is None
    assert agent.rate_check(WHO, human=True) == "silent"
    agent.release_pass(WHO, LIMIT_PASS_HUMAN)
    assert agent.rate_check(WHO, human=True) is None
    agent.release_pass(WHO, LIMIT_PASS_HUMAN)
    assert agent.rate_check(WHO, human=True) == "silent"
    assert agent.rate_check(WHO, control=LIMIT_PASS_CANCEL) is None
    agent.release_pass(WHO, LIMIT_PASS_CANCEL)  # la cancelación no se devuelve
    assert agent.rate_check(WHO, control=LIMIT_PASS_CANCEL) == "silent"
    assert agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT) is None
    agent.release_pass(WHO, LIMIT_PASS_OPT_OUT)
    assert agent.rate_check(WHO, control=LIMIT_PASS_OPT_OUT) is None


# ============================================================================ mensajes fijos y guardarraíl
def _r5_fixed_messages() -> dict[str, str]:
    return {
        "reactivadas": msg.lead_reactivated([F1, F2]), "reactivadas_fallo": msg.lead_reactivated([F1, F2], False),
        "reactivada_pref": msg.lead_reactivated(F1, preference=True),
        "reactivadas_pref": msg.lead_reactivated([F1, F2], preference=True),
        "reactivada_pref_fallo": msg.lead_reactivated(F1, False, preference=True),
        "confirmar_varias": msg.confirm_reactivation([F1, F2]), "no_claro": msg.reactivation_unclear(F1),
        "no_claro_varias": msg.reactivation_unclear([F1, F2]), "siguen_canceladas": msg.cancel_stays([F1, F2]),
    }


@pytest.mark.parametrize("kb_name", ["fabrica", "llena"])
@pytest.mark.parametrize("context", ["", "sí, pero no me llamen, solo por aquí", "perdón, me equivoqué",
                                     "No me contacten", "sí, pero no sé", "reactivar"])
def test_mensajes_fijos_de_la_ronda_5_pasan_el_guardarrail(kb_name: str, context: str) -> None:
    """_origen: conversaciones#4, conversaciones#5 (sin falsos positivos con la KB de fábrica ni con la llena)."""
    guard = OutputGuardrail(KB if kb_name == "fabrica" else KB_FILLED, max_chars=4000)
    failures = {n: sorted(r.rules) for n, t in _r5_fixed_messages().items()
                if not (r := guard.check(t, context_text=context)).ok}
    assert not failures, failures


def test_mensajes_de_fallo_no_dicen_avise() -> None:
    """_origen: conversaciones#4 (control de la ronda 4: sin aviso entregado no se dice 'avisé')."""
    for text in (msg.lead_reactivated([F1, F2], False), msg.lead_reactivated(F1, False, preference=True)):
        assert "avisé" not in text and "te contactará" not in text and "*asesor*" in text, text


def test_mensajes_de_un_folio_no_cambian() -> None:
    """_origen: conversaciones#4 (control): con un folio, los textos son los de la ronda 4."""
    assert msg.confirm_reactivation(F1) == (f"Tu solicitud con folio *{F1}* está cancelada. ¿Quieres reactivarla? "
                                            "Si es así, escribe *reactivar*; si no, la dejo cancelada.")
    assert msg.cancel_stays(F1) == (f"Entendido, tu solicitud con folio *{F1}* sigue cancelada. Si más adelante "
                                    "quieres cotizar, escribe *cotizar*.")
    assert msg.lead_reactivated(F1, False) == (
        f"Listo, reactivé tu solicitud con folio *{F1}*, pero no pude avisar al equipo comercial en este momento por "
        "un problema técnico. Por favor escribe *asesor* más tarde para que una persona la retome.")


# ================================================================================================ rendimiento
def _patologico(unidad: str) -> str:
    return (unidad * (TOPE // len(unidad) + 1))[:TOPE - 2] + " x"


_FUNCIONES = {
    "reactivation_reply": reactivation_reply, "attempts_reactivation_answer": attempts_reactivation_answer,
    "limit_answer": Q.limit_answer, "limit_control": limit_control, "limit_pass": limit_pass,
    "_YES_HEAD_RE": Q._YES_HEAD_RE.match, "_NUANCE_LEAD_RE": Q._NUANCE_LEAD_RE.match,
    "_NUANCE_RE": Q._NUANCE_RE.match, "_NUANCE_STOP_RE": Q._NUANCE_STOP_RE.search,
    "_ANSWER_HEAD_RE": Q._ANSWER_HEAD_RE.match, "_REAL_YES_RE": Q._REAL_YES_RE.search,
    "prefers_contact_channel": prefers_contact_channel, "maybe_cancel": maybe_cancel,
    "contact_preference": Q.contact_preference, "preference_asks_human": Q.preference_asks_human,
}
_UNIDADES = ["si ", "si, ", "si,,, ", "si si si, por favor ", "pero ", "no me ", "no me llam ", "solo por ", "mmm",
             "m", " ", "\n", "a", "por favor, ", "asi  es ", "de acuerdo ", "reactivalaaa ", "despues de las ",
             "en la tarde ", "no se ", "que si ", "sí, pero no me llamen, ", "No me llamen, mejor ", "ya no la "]


@pytest.mark.parametrize("nombre", sorted(_FUNCIONES))
@pytest.mark.parametrize("unidad", _UNIDADES)
def test_regex_de_la_ronda_5_sin_retroceso(nombre: str, unidad: str) -> None:
    """_origen: todos los de A2 (regla de la ronda: ninguna regex nueva con retroceso catastrófico). 4096
    caracteres patológicos en menos de 0.5 s por llamada."""
    fn = _FUNCIONES[nombre]
    for texto in (_patologico(unidad), unidad * (TOPE // len(unidad))):
        assert _segundos(fn, Q._answer_norm(texto) if nombre.startswith("_") else texto) < LIMITE, (nombre, unidad)


def test_aviso_de_la_pausa_con_texto_largo(make_container) -> None:
    """_origen: verif-C#3: reservar el aviso de la pausa con un texto de 4096 caracteres no se congela."""
    agent = make_container().agent
    for i, unidad in enumerate(("no me llamen ", "ya no la ", "mejor ", "solo por aqui ")):
        assert _segundos(agent.claim_limit_notice, f"{WHO}{i}", _patologico(unidad)) < LIMITE  # contacto nuevo
