"""Ronda 5, grupo A1: clasificación de baja, cancelación y petición de asesor. Cada prueba cita el hallazgo que cubre:

- conversaciones#0: "No me llamen, estoy manejando", "No me llamen mañana", "No me hablen orita" o "No me llamen, mejor
  que un asesor me escriba" no son baja (indisponibilidad temporal, preferencia de canal o petición de asesor por
  escrito); la baja real ("Ya no me contacten", "No me vuelvan a llamar", "Bórrenme") sigue igual.
- conversaciones#2: la doble negación enfática ("no no cancelen", "NO NO CANCELEN") es una retractación.
- verif-C#1: "Gracias asesor", "Ok, gracias asesor" o "Muchas gracias, asesor" no son petición de asesor, y con una baja
  vigente solo una petición inequívoca la levanta.
- verif-C#6: más cortesías de *asesor* ("Asesor por fa", "asesor x favor", "Mejor sí, asesor", "Sí, a un asesor").
"""
from __future__ import annotations

import copy
import itertools
import json
import time
from typing import Any

import pytest

from app import messages as msg
from app.agents.whatsapp_qualifier import asks_for_human, limit_pass
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import (HUMAN_RE, asks_to_wait, courtesy_human_request, declines_human, is_opt_out, keeps_cancelled,
                       prefers_contact_channel, retracts_cancel)
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_entrada_ronda4 import _events, _relleno, _sent, _talk, hilos  # noqa: F401 (hilos es fixture)

WHO = "5215550000501"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase.load(KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(copy.deepcopy(_RAW)))
LOT1 = "Quiero cotizar 40 ONT ZTE F660 que se reinician, en León, Guanajuato"
LOT2 = "20 STB Huawei EC6108V9 que no dan video, en León, Guanajuato"
QUOTE_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True)
OTHER_TURN = agent_turn("Gracias.", intent="otro")
HUMAN_TURN = agent_turn("Con gusto, le aviso a un asesor.", intent="hablar_con_humano", wants_human=True)


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any, default: Any = None) -> FakeLLM:
    it = itertools.chain(turns, itertools.repeat(default if default is not None else turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def talk(c: Any, *msgs: str, who: str = WHO) -> list[Any]:
    return [c.agent.handle_message(who, m) for m in msgs]


def conv(c: Any, who: str = WHO) -> Any:
    return c.db.get_conversation(who, "whatsapp")


def files(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return sorted(p.name for p in d.glob(f"{prefix}*.md")) if d.exists() else []


def notified_text(c: Any, needle: str) -> bool:
    """¿Algún aviso a ventas lleva este texto? No depende del nombre del archivo (asesor_, reactivación…)."""
    d = c.settings.notifications_dir
    return any(needle in p.read_text(encoding="utf-8") for p in d.glob("*.md"))


def statuses(c: Any) -> list[str]:
    with c.db.connect() as con:
        return [r["status"] for r in con.execute("SELECT status FROM leads ORDER BY id").fetchall()]


def has_note(c: Any, prefix: str) -> bool:
    return any(n.startswith(prefix) for n in conv(c).notes)


@pytest.fixture
def fresh(make_container: Any, tmp_path: Any) -> Any:
    counter = itertools.count()

    def _make(llm: Any = None, **over: Any) -> Any:
        d = tmp_path / f"c{next(counter)}"
        return make_container(llm=llm, db_path=d / "leads.db", notifications_dir=d / "notificaciones", **over)
    return _make


MODES = ["local", "llm"]


def container_for(fresh: Any, mode: str, default: Any = OTHER_TURN) -> Any:
    """Sin modelo (KB local) o con el modelo simulado: cotiza en el primer turno y después contesta `default`."""
    return fresh() if mode == "local" else fresh(llm=scripted(QUOTE_TURN, default=default))


# =========================================================================== conversaciones#0: no es baja
WAIT = ["No me llamen, estoy manejando", "No me llamen, estoy en junta", "No me llamen mañana", "No me hablen orita",
        "no me llamen, ando ocupado, al rato les escribo", "no me contacten esta semana", "No me llamen ahora",
        "Ahorita no me llamen", "Mañana no me llamen", "No me llamen, no puedo contestar",
        "No me marquen, no tengo señal", "no me llamen la próxima semana", "No me llamen, estoy en camino"]
CHANNEL_OR_SCHEDULE = ["No me llamen el fin de semana", "No me llamen en horario de oficina",
                       "No me llamen en las mañanas", "No me llamen, sino que me escriban",
                       "no me escriban, que me llamen"]
WRITTEN_ADVISOR = ["No me llamen, mejor que un asesor me escriba", "no quiero llamadas, que me escriba un asesor",
                   "Quiero que un asesor me escriba, no que me llame"]
KEEPS_REQUEST = ["sí la quiero, pero no me llamen por favor", "no cancelen, solo no me marquen",
                 "Sí quiero la cotización, no me llamen"]
REAL_OPT_OUT = ["Ya no me contacten", "No me vuelvan a llamar", "Bórrenme de su lista", "No me llamen",
                "No me contacten", "No me contacten hasta nuevo aviso", "No me llamen ni por la mañana ni por la tarde",
                "Ya no me llamen por favor", "Dejen de escribirme", "Borren mis datos", "Por favor no me hablen",
                "No quiero que un asesor me llame", "Que no me llame ningún asesor", "No quiero que un asesor me escriba",
                "No quiero que me escriban", "Ni me llamen ni me escriban", "no quiero que me escriban, ni que me llamen",
                # un motivo o una espera junto a una baja definitiva
                "Ya no me interesa, no me llamen mañana", "No me contacten nunca, estoy ocupado",
                "No me contacten, ya estoy trabajando con otro proveedor", "Bórrenme de su lista, ando manejando",
                "No me llamen ni hoy ni mañana", "No me contacten ahora ni después",
                "Ya no me contacten, ahora tengo otro proveedor", "Fue un error escribirles, no me contacten",
                "Ya no me llamen, que me marcan a cada rato", "No me escriban, que me molestan",
                "Si la quiero les aviso, no me llamen", "No me llamen, no tengo tiempo para esto"]


@pytest.mark.parametrize("text", WAIT)
def test_indisponibilidad_temporal_no_es_baja(text: str) -> None:  # conversaciones#0
    assert not is_opt_out(text) and asks_to_wait(text), text
    assert limit_pass(text) is None and not asks_for_human(text) and declines_human(text), text


@pytest.mark.parametrize("text", CHANNEL_OR_SCHEDULE)
def test_horario_o_canal_es_preferencia(text: str) -> None:  # conversaciones#0
    assert not is_opt_out(text) and prefers_contact_channel(text), text


@pytest.mark.parametrize("text", WRITTEN_ADVISOR)
def test_asesor_por_escrito_es_preferencia_y_peticion(text: str) -> None:  # conversaciones#0
    assert not is_opt_out(text) and prefers_contact_channel(text), text
    assert asks_for_human(text) and HUMAN_RE.search(text) and not declines_human(text), text


@pytest.mark.parametrize("text", KEEPS_REQUEST)
def test_conservar_la_solicitud_y_rechazar_llamadas_es_preferencia(text: str) -> None:  # conversaciones#0
    assert not is_opt_out(text) and prefers_contact_channel(text), text


@pytest.mark.parametrize("text", REAL_OPT_OUT)
def test_la_baja_real_sigue_siendo_baja(text: str) -> None:  # conversaciones#0: lo que no cambia
    assert is_opt_out(text) and not asks_to_wait(text) and not prefers_contact_channel(text), text
    assert limit_pass(text) == "baja" and not asks_for_human(text), text


@pytest.mark.parametrize("text", ["No me llamen todavía", "Ya no me llamen por ahora", "No me hablen hoy, mañana sí",
                                  "No me contacten hasta que tenga los modelos", "Por el momento no me contacten"])
def test_las_esperas_de_antes_siguen_igual(text: str) -> None:  # conversaciones#0: lo que no cambia (NV3-8)
    assert not is_opt_out(text) and asks_to_wait(text) and not prefers_contact_channel(text), text


@pytest.mark.parametrize("text", ["Me dijeron que un asesor me llamo ayer", "No quiero que un asesor me escriba",
                                  "No me hablen de precios todavía", "Quiero cotizar 20 ONT"])
def test_sujeto_entre_que_y_verbo_no_inventa_peticiones(text: str) -> None:  # conversaciones#0: controles
    assert not HUMAN_RE.search(text) and not asks_to_wait(text), text


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", ["No me llamen, estoy manejando", "No me llamen mañana", "No me hablen orita",
                                  "no me contacten esta semana", "No me llamen el fin de semana"])
def test_con_dos_solicitudes_la_espera_las_deja_activas_y_avisa(fresh, mode: str, text: str) -> None:
    """conversaciones#0: antes cancelaba las dos solicitudes, avisaba BAJA: NO CONTACTAR y decía 'Cancelé'."""
    c = container_for(fresh, mode)
    talk(c, LOT1, "cotizar", LOT2)
    assert statuses(c) == ["nuevo", "nuevo"]
    r = talk(c, text)[-1]
    assert statuses(c) == ["nuevo", "nuevo"], r.text
    assert files(c, "baja_") == [] and files(c, "cancelado_") == [] and not has_note(c, "baja:")
    assert "Cancelé" not in r.text and "no quieres que te contacten" not in r.text, r.text
    assert notified_text(c, text), files(c)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", WRITTEN_ADVISOR)
def test_asesor_por_escrito_con_solicitud_llega_a_ventas(fresh, mode: str, text: str) -> None:  # conversaciones#0
    c = container_for(fresh, mode, default=HUMAN_TURN)
    talk(c, LOT1)
    r = talk(c, text)[-1]
    assert statuses(c) == ["nuevo"] and files(c, "baja_") == [] and files(c, "cancelado_") == [], r.text
    assert notified_text(c, text), files(c)


@pytest.mark.parametrize("text", WRITTEN_ADVISOR)
def test_asesor_por_escrito_sin_solicitud_pasa_a_asesor(fresh, text: str) -> None:  # conversaciones#0
    c = fresh()
    r = talk(c, text)[-1]
    assert conv(c).handoff and "Avisé a un asesor" in r.text, r.text
    assert files(c, "baja_") == [] and notified_text(c, text)


def test_espera_sin_solicitud_no_es_baja_ni_asesor(fresh) -> None:  # conversaciones#0
    c = fresh()
    r = talk(c, "No me llamen, estoy manejando")[-1]
    assert files(c) == [] and not has_note(c, "baja:") and not conv(c).handoff, r.text


def test_espera_con_asesor_avisado_se_pasa_a_ventas(fresh) -> None:  # conversaciones#0
    c = fresh()
    talk(c, "Quiero hablar con un asesor")
    talk(c, "No me llamen, estoy en junta")
    assert conv(c).handoff and not has_note(c, "baja:") and notified_text(c, "No me llamen, estoy en junta")


@pytest.mark.parametrize("mode", MODES)
def test_cancelada_y_si_la_quiero_pero_no_me_llamen_la_reactiva(fresh, mode: str) -> None:  # conversaciones#0
    """Antes daba una baja nueva ('avisé al equipo comercial que no quieres que te contacten')."""
    c = container_for(fresh, mode)
    talk(c, LOT1, "cancelar")
    assert statuses(c) == ["cancelado_por_cliente"]
    r = talk(c, "sí la quiero, pero no me llamen por favor")[-1]
    assert statuses(c) == ["nuevo"] and files(c, "baja_") == [] and not has_note(c, "baja:"), r.text
    assert notified_text(c, "no me llamen por favor"), files(c)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", ["Ya no me contacten", "No me vuelvan a llamar", "Bórrenme de su lista",
                                  "Ya no me interesa, no me llamen mañana"])
def test_la_baja_real_cancela_todo(fresh, mode: str, text: str) -> None:  # conversaciones#0: lo que no cambia
    c = container_for(fresh, mode)
    talk(c, LOT1, "cotizar", LOT2)
    r = talk(c, text)[-1]
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"], r.text
    assert len(files(c, "baja_")) == 1 and has_note(c, "baja:") and "Cancelé tus solicitudes" in r.text


# =========================================================================== conversaciones#2: "no no cancelen"
DOUBLE_NO = ["no no cancelen", "NO NO CANCELEN", "No no quiero cancelar", "no no la canceles porfa",
             "no no cancelen, solo que ahorita no puedo contestar", "no no no cancelen", "Oye, no no cancelen"]
STILL_CANCELLED = ["No la reactiven", "no no la reactiven", "No, no fue error", "no no fue error",
                   "no quiero reactivarla", "no no quiero reactivarla", "Sí, que siga cancelada"]


@pytest.mark.parametrize("text", DOUBLE_NO)
def test_doble_negacion_enfatica_es_retractacion(text: str) -> None:  # conversaciones#2
    assert retracts_cancel(text) and not keeps_cancelled(text), text


@pytest.mark.parametrize("text", STILL_CANCELLED)
def test_negar_la_reactivacion_sigue_igual(text: str) -> None:  # conversaciones#2: lo que no cambia (B2-27)
    assert keeps_cancelled(text) and not retracts_cancel(text), text


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", ["no no cancelen", "NO NO CANCELEN", "No no quiero cancelar", "no no la canceles porfa"])
def test_cancelar_y_no_no_cancelen_reactiva(fresh, mode: str, text: str) -> None:  # conversaciones#2
    c = container_for(fresh, mode)
    talk(c, LOT1, "cancelar")
    r = talk(c, text)[-1]
    assert statuses(c) == ["nuevo"] and "sigue cancelada" not in r.text, r.text


def test_tras_una_baja_no_no_cancelen_no_responde_que_sigue_cancelada(fresh) -> None:  # conversaciones#2
    """Después de una baja, la retractación se confirma antes de reactivar (README); nunca 'sigue cancelada'."""
    c = fresh()
    talk(c, LOT1, "No me contacten")
    r = talk(c, "no no cancelen")[-1]
    assert "sigue cancelada" not in r.text and "*reactivar*" in r.text, r.text


# =========================================================================== verif-C#1: "Gracias asesor"
THANKS = ["Gracias asesor", "Ok, gracias asesor", "Muchas gracias, asesor", "Mil gracias asesor", "Gracias asesor 🙏",
          "ok gracias asesor"]
STILL_HUMAN = ["Gracias, asesor por favor", "Gracias. Asesor, por favor", "Gracias, un asesor por favor",
               "asesor gracias", "Asesor gracias 🙏", "Ok, asesor", "Sí, asesor", "Hola, asesor"]
COURTESY_ONLY = ["Ok asesor, gracias 👍", "Sí, asesor", "asesor gracias", "Hola, asesor", "Ok, asesor",
                 "Bueno, mejor sí, asesor"]
UNAMBIGUOUS = ["Asesor", "*asesor*", "asesor por favor", "Asesor urgente", "Asesor 🙏", "Un asesor por favor",
               "Ok, quiero hablar con un asesor", "Bueno, siempre sí, pásame con un asesor", "Quiero hablar con un asesor",
               "Hola, asesor por favor", "Ok, asesor, tengo 40 ONT que no encienden"]


@pytest.mark.parametrize("text", THANKS)
def test_agradecer_al_asesor_no_es_peticion(text: str) -> None:  # verif-C#1
    assert not asks_for_human(text) and not HUMAN_RE.search(text), text


@pytest.mark.parametrize("text", STILL_HUMAN)
def test_la_peticion_con_cortesia_sigue_siendo_peticion(text: str) -> None:  # verif-C#1: lo que no cambia (NF33)
    assert asks_for_human(text), text


@pytest.mark.parametrize("text", COURTESY_ONLY)
def test_sustantivo_con_acuse_es_ambiguo(text: str) -> None:  # verif-C#1
    assert asks_for_human(text) and courtesy_human_request(text), text


@pytest.mark.parametrize("text", UNAMBIGUOUS)
def test_peticion_inequivoca(text: str) -> None:  # verif-C#1
    assert asks_for_human(text) and not courtesy_human_request(text), text


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", ["Ok, gracias asesor", "Gracias asesor", "Ok asesor, gracias 👍",
                                  "Muchas gracias, asesor", "Sí, asesor"])
def test_tras_la_baja_el_agradecimiento_no_la_levanta(fresh, mode: str, text: str) -> None:  # verif-C#1
    """Antes: 'Con gusto. Avisé a un asesor…', aviso PROSPECTO PIDE ASESOR y la baja borrada. En modo LLM el modelo
    marca wants_human en todo: tampoco basta."""
    c = container_for(fresh, mode, default=HUMAN_TURN)
    talk(c, LOT1, "Ya no me contacten")
    antes = files(c)
    r = talk(c, text)[-1]
    cv = conv(c)
    assert not cv.handoff and has_note(c, "baja:") and has_note(c, "baja_avisada:"), r.text
    assert files(c) == antes and "Avisé a un asesor" not in r.text, (files(c), r.text)
    assert statuses(c) == ["cancelado_por_cliente"]
    # una petición inequívoca sí la levanta (NV3-8)
    r = talk(c, "asesor")[-1]
    assert conv(c).handoff and not has_note(c, "baja:") and len(files(c, "asesor_")) == 1, r.text


def test_tras_la_baja_el_acuse_recibe_la_pregunta_sin_promesas(fresh) -> None:  # verif-C#1
    c = fresh()
    talk(c, LOT1, "Ya no me contacten")
    r = talk(c, "Ok asesor, gracias")[-1]
    assert r.text == msg.opt_out_handoff_check()
    for kb in (KB, KB_FILLED):
        assert OutputGuardrail(kb).check(r.text, context_text="Ok asesor, gracias", handoff_done=False).ok


@pytest.mark.parametrize("text", ["quiero hablar con un asesor", "Pásame con un asesor", "asesor por favor"])
def test_tras_la_baja_la_peticion_explicita_la_levanta_en_modo_llm(fresh, text: str) -> None:  # verif-C#1 (NV3-8)
    c = fresh(llm=scripted(QUOTE_TURN, default=HUMAN_TURN))
    talk(c, LOT1, "Ya no me contacten", text)
    assert conv(c).handoff and not has_note(c, "baja:") and len(files(c, "asesor_")) == 1


def test_sin_baja_el_acuse_con_asesor_sigue_pasando_a_asesor(fresh) -> None:  # verif-C#1: lo que no cambia
    c = fresh()
    r = talk(c, "Ok asesor, gracias")[-1]
    assert conv(c).handoff and "Avisé a un asesor" in r.text, r.text


# =========================================================================== verif-C#6: cortesías de la pausa
MORE_COURTESY = ["Asesor por fa", "asesor x favor", "Asesor porfis", "Sí, a un asesor", "Mejor sí, asesor",
                 "Siempre sí, asesor", "Bueno, mejor sí, asesor", "Oki, asesor", "asesor xfavor"]


@pytest.mark.parametrize("text", MORE_COURTESY)
def test_mas_cortesias_de_asesor(text: str) -> None:  # verif-C#6
    assert asks_for_human(text), text


@pytest.mark.parametrize("text", ["Mejor no, asesor", "Siempre no, asesor", "No, asesor no", "Ok, el asesor",
                                  "Ok gracias", "Sí", "Mejor sí"])
def test_cortesias_sin_peticion_siguen_sin_contar(text: str) -> None:  # verif-C#6: lo que no cambia
    assert not asks_for_human(text), text


@pytest.mark.parametrize("texto", ["Asesor por fa", "Mejor sí, asesor"])
def test_la_cortesia_nueva_pasa_la_pausa(hilos, texto: str) -> None:  # verif-C#6 (webhook real, 4 hilos)
    c, client, wa, avisos = hilos()
    with client:
        _talk(c, client, _relleno(21))
        assert "pausar mis respuestas" in _sent(wa)[-1]
        _talk(c, client, [texto], start=100)
    assert "Avisé a un asesor" in _sent(wa)[-1] and _events(avisos) == ["handoff"]


# =========================================================================== rendimiento (reglas nuevas)
@pytest.mark.parametrize("fn, unidad", [
    (retracts_cancel, "no "), (keeps_cancelled, "no "), (asks_to_wait, "no me llamen estoy "),
    (is_opt_out, "que un asesor me "), (prefers_contact_channel, "si, la "), (courtesy_human_request, "ok, "),
    (asks_for_human, "gracias "), (HUMAN_RE.search, "que un asesor "), (courtesy_human_request, "gracias asesor "),
])
def test_reglas_nuevas_sin_retroceso(fn: Any, unidad: str) -> None:  # conversaciones#0, #2, verif-C#1
    texto = (unidad * (4096 // len(unidad) + 1))[:4094] + " x"
    t0 = time.perf_counter()
    fn(texto)
    assert time.perf_counter() - t0 < 0.5
