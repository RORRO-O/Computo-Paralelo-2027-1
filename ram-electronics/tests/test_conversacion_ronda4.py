"""Cuarta ronda de la revisión del agente calificador: el flujo de la conversación (hallazgos B2-01 a B2-33 y las
discrepancias 2, 3, 4, 7 y 9 del README). Cubre la baja con solicitudes registradas (todas se cancelan y ventas
siempre recibe "BAJA: NO CONTACTAR"), la preferencia de canal o de horario (no es baja), la negación con sujeto ("No
quiero que un asesor me llame"), la reactivación (una negativa no reactiva; después de una baja se confirma), los
avisos que no llegaron a nadie, "No se prenden" como síntoma, las reglas de asesor y el veto a wants_human del modelo,
los lotes mixtos, las correcciones y confirmaciones, las preguntas sin signos y la etapa completada. Cada prueba cita el
hallazgo que cubre."""
from __future__ import annotations

import copy
import itertools
import json
from typing import Any

import pytest

from app import messages as msg
from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from app.leads import (HUMAN_RE, QUOTE_INTENT_RE, SYMPTOM_HINTS, brand_without_model, confirms_cancel,
                       correction_quantity, declines_human, doubts_retraction, human_request_vetoed, is_change_request,
                       is_correction, is_evasive, is_opt_out, is_question, keeps_cancelled, maybe_cancel,
                       models_by_type, prefers_contact_channel, quantities_by_type, retracts_cancel, same_place,
                       split_numbered_answers, with_brand)
from app.llm import FakeLLM
from tests.conftest import KB_PATH, agent_turn, filled_kb_data

WHO = "5215550000401"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
FULL_LOT = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, en Puebla, Puebla"
SECOND_LOT = "20 STB Huawei EC6108V9 que no encienden, en Toluca, Estado de México"
QUOTE_TURN = agent_turn("Con gusto.", intent="cotizar", wants_quote=True)
DATA_TURN = agent_turn("Gracias.", intent="dar_datos")
HUMAN_TURN = agent_turn("Claro, un asesor te contactará.", intent="hablar_con_humano", wants_human=True)


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any, default: Any = None) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite `default` (o el último)."""
    it = itertools.chain(turns, itertools.repeat(default if default is not None else turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def talk(c: Any, *msgs: str, who: str = WHO) -> list[Any]:
    return [c.agent.handle_message(who, m) for m in msgs]


def conv(c: Any, who: str = WHO) -> Any:
    return c.db.get_conversation(who, "whatsapp")


def notif_files(c: Any, prefix: str = "") -> list[str]:
    d = c.settings.notifications_dir
    return sorted(p.name for p in d.glob(f"{prefix}*.md")) if d.exists() else []


def notif_text(c: Any, name: str) -> str:
    return (c.settings.notifications_dir / name).read_text(encoding="utf-8")


def statuses(c: Any) -> list[str]:
    with c.db.connect() as con:
        return [r["status"] for r in con.execute("SELECT status FROM leads ORDER BY id").fetchall()]


def break_notifications(c: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """El archivo del aviso no se puede escribir (disco lleno, volumen de solo lectura) y no hay webhook ni WhatsApp de
    ventas: el aviso no llega a ninguna persona."""
    monkeypatch.setattr(c.notifier, "_write_file", lambda *a, **k: None)


@pytest.fixture
def fresh(make_container: Any, tmp_path: Any) -> Any:
    """Contenedor con su propia base y su propia carpeta de avisos (varios por prueba sin mezclar folios)."""
    counter = itertools.count()

    def _make(llm: Any = None) -> Any:
        d = tmp_path / f"c{next(counter)}"
        return make_container(llm=llm, db_path=d / "leads.db", notifications_dir=d / "notificaciones")
    return _make


def both_modes(fresh: Any, *llm_turns: Any) -> list[Any]:
    """Un contenedor sin modelo (KB local) y otro con el modelo simulado (por defecto: cotizar y después datos)."""
    return [fresh(), fresh(llm=scripted(*llm_turns) if llm_turns else scripted(QUOTE_TURN, DATA_TURN))]


# =============================================================================================== reglas sueltas
# --------------------------------------------------------------------------------- B2-20: preferencia, no baja
PREFERENCES = [
    "No me llamen, solo mándenme la cotización", "No me llamen, solo la cotización por favor",
    "No me llamen a este número, mejor al 5550000000", "No me llamen en la mañana, mejor en la tarde",
    "No me hablen al celular, márquenme a la oficina", "No me llamen, mándenme un correo",
    "Mejor llámenme, no me escriban", "Prefiero que me llamen, no me manden mensajes",
    "Llámenme por favor, no me manden mensajes", "No me llamen, estoy en juntas todo el día, mándame la info",
    "No, no quiero cancelar, solo que no me llamen", "Puebla, Puebla. Llámenme por favor, no me escriban",
]


@pytest.mark.parametrize("text", PREFERENCES)
def test_preferencia_de_contacto_no_es_baja(text: str) -> None:  # B2-20
    assert not is_opt_out(text) and prefers_contact_channel(text), text


@pytest.mark.parametrize("text", ["No me contacten", "No me llamen ni por la mañana ni por la tarde",
                                  "Ni me llamen ni me escriban", "No me contacten por ningún medio",
                                  "Ya no me escriban", "No me llamen, no me escriban, nada",
                                  "Por favor no me hablen", "No me vuelvan a llamar"])
def test_la_baja_enfatica_sigue_siendo_baja(text: str) -> None:  # B2-20: lo que no cambia
    assert is_opt_out(text) and not prefers_contact_channel(text), text


@pytest.mark.parametrize("text", ["Llámenme", "Mándenme la cotización", "No me llamen todavía",
                                  "Quiero cotizar 20 ONT"])
def test_sin_rechazo_no_hay_preferencia(text: str) -> None:  # B2-20: pedir contacto o esperar no es preferencia
    assert not prefers_contact_channel(text), text


# --------------------------------------------------------------------------------- B2-07: negación con sujeto
NEGATED_WITH_SUBJECT = [
    "No quiero que un asesor me llame", "No necesito que un asesor me contacte",
    "No quiero que ningún asesor me llame", "No quiero que ningún vendedor me contacte",
    "Ningún asesor me llame por favor", "No me interesa que un asesor me contacte",
    "Que no me llame ningún asesor", "No quiero que alguien de ventas me marque",
]


@pytest.mark.parametrize("text", NEGATED_WITH_SUBJECT)
def test_negacion_con_sujeto_es_baja_y_no_peticion(text: str) -> None:  # B2-07 (NV3-8)
    assert is_opt_out(text) and declines_human(text) and not HUMAN_RE.search(text), text


@pytest.mark.parametrize("text", ["No sé el modelo, que me llame un asesor", "Quiero que un asesor me llame",
                                  "Necesito que un asesor me contacte", "No, mejor que me llame un asesor"])
def test_peticion_con_sujeto_sigue_siendo_peticion(text: str) -> None:  # B2-07: lo que no cambia
    assert HUMAN_RE.search(text) and not is_opt_out(text), text


# --------------------------------------------------------------------------------- B2-21: "no se prenden"
@pytest.mark.parametrize("text", ["No se prenden", "No se encienden", "Ya no se prenden", "No se conectan",
                                  "No se sincronizan", "No se ve nada", "No se enlazan", "no se levantan"])
def test_no_se_verbo_es_sintoma_y_no_evasiva(text: str) -> None:  # B2-21
    assert SYMPTOM_HINTS.search(text) and not is_evasive(text), text


@pytest.mark.parametrize("text", ["no sé", "No sé qué tienen", "Pues no sé, el técnico sabe", "no lo sé"])
def test_no_se_sin_verbo_sigue_siendo_evasiva(text: str) -> None:  # B2-21: lo que no cambia
    assert is_evasive(text), text


# --------------------------------------------------------------------------------- B2-01: delegar en un tercero
@pytest.mark.parametrize("text", ["Le voy a preguntar al técnico", "Lo tengo que ver con el técnico",
                                  "Mi técnico te las describe", "Todavía las está revisando el técnico",
                                  "Eso lo sabe el técnico", "Mejor que te diga el técnico"])
def test_delegar_en_un_tercero_es_evasiva(text: str) -> None:  # B2-01
    assert is_evasive(text), text


@pytest.mark.parametrize("text", ["El técnico dice que no encienden", "Mi técnico dice que se reinician solas",
                                  "no encienden"])
def test_la_falla_que_cuenta_el_tecnico_no_es_evasiva(text: str) -> None:  # B2-01: lo que no cambia
    assert not is_evasive(text), text


# --------------------------------------------------------------------------------- B2-05, B2-06, B2-13, disc. 7
HUMAN_POSITIVE_R4 = [
    "Me marcan?", "Me marcan por favor", "Pásale mi número a un asesor", "Ventas por favor", "Con ventas por favor",
    "No quiero hablar con un bot", "Asesor tengo 40 ONT Huawei HG8245H que no encienden",
    "asesor porfa tengo 40 ONT que no prenden", "Hola, asesor por favor. Tengo 40 ONT",
    "Buenas tardes. Asesor, por favor", "asesoría por favor", "Ok, asesor", "asesor gracias", "Hola, asesor",
    "Ya me contactó un asesor pero quiero hablar con otro",
]


@pytest.mark.parametrize("text", HUMAN_POSITIVE_R4)
def test_peticiones_de_asesor_sin_verbo_o_con_saludo(text: str) -> None:  # B2-05, B2-06, B2-13, disc. 7
    assert HUMAN_RE.search(text) and not human_request_vetoed(text), text


# --------------------------------------------------------------------------------- B2-22, B2-26, B2-30: veto
VETOED = [
    "Ya me atendió un asesor ayer, gracias", "Ya me contactó un asesor, gracias", "Ya me llamó el asesor",
    "sin asesor porfa", "sin que me llamen", "Hablé con un asesor la semana pasada",
    "soy la persona encargada de compras", "Asesor de compras de Telcel aquí",
]


@pytest.mark.parametrize("text", VETOED)
def test_pasado_presentacion_y_rechazo_no_piden_asesor(text: str) -> None:  # B2-22, B2-26, B2-30
    assert not HUMAN_RE.search(text) and human_request_vetoed(text), text


@pytest.mark.parametrize("text", ["Quiero cotizar 20 ONT", "Tengo dudas con la garantía", "Quiero hablar con alguien"])
def test_sin_regla_que_vete_decide_el_modelo(text: str) -> None:  # B2-30: lo que no cambia
    assert not human_request_vetoed(text), text


# --------------------------------------------------------------------------------- B2-02, B2-09, B2-17: preguntas
@pytest.mark.parametrize("text", ["la garantia cuanto es", "y garantia", "las pueden recoger",
                                  "el envio lo pagan ustedes", "es con factura", "se factura", "con garantia verdad",
                                  "las garantizan", "Si fallan otra vez las cubre la garantia",
                                  "si no tienen arreglo me las regresan", "como les mando las ont",
                                  "Perdón la tardanza, reciben STB"])
def test_preguntas_sin_signos(text: str) -> None:  # B2-02, B2-09, B2-17, disc. 9
    assert is_question(text), text


@pytest.mark.parametrize("text", ["no encienden", "Se reinician solas", "no dan señal", "20 ONT Huawei HG8245H",
                                  "Puebla, Puebla", "se calientan y se apagan", "Tengo 20 ONT que no encienden",
                                  "Quiero cotizar 20 ONT"])
def test_datos_no_son_preguntas(text: str) -> None:  # B2-09: lo que no cambia
    assert not is_question(text), text


def test_cotizame_con_acento_es_intencion_de_cotizar() -> None:  # B2-23
    for text in ("Cotízame por favor", "Va, cotízame 20", "cotizame 20 decos", "Quiero cotizar"):
        assert QUOTE_INTENT_RE.search(text), text


# --------------------------------------------------------------------------------- B2-03, B2-19, B2-25(1): correcciones
@pytest.mark.parametrize("text", ["Son 30, me equivoqué", "Eran 30", "Fueron 30, me equivoqué", "Son 30 jeje perdón",
                                  "oops son 30", "son 30 no 20 jeje", "perdon son 30 no 20 eh",
                                  "son 30 no 20 gracias", "Ay perdón, son 30"])
def test_correccion_de_cantidad_con_disculpa_o_muletilla(text: str) -> None:  # B2-03, B2-19, B2-25(1)
    assert is_correction(text) and correction_quantity(text) == 30, text


@pytest.mark.parametrize("text", ["Fueron 20 que no encienden y 10 que reinician", "Eran 20 de Puebla y 10 de Toluca"])
def test_dos_cantidades_con_datos_no_son_correccion(text: str) -> None:  # B2-03: lo que no cambia
    assert not is_correction(text), text


# --------------------------------------------------------------------------------- B2-04: cancelación probable
@pytest.mark.parametrize("text", ["Ya no la vamos a necesitar", "Gracias pero ya no", "Al final no las vamos a reparar",
                                  "Siempre no las vamos a mandar", "Ya no se van a reparar",
                                  "Ya no ocupamos nada, gracias", "Ya conseguimos quien las repare",
                                  "Ya no voy a mandar las ONT"])
def test_cancelacion_probable_pide_confirmar(text: str) -> None:  # B2-04
    assert maybe_cancel(text), text


@pytest.mark.parametrize("text", ["Ya no mandan señal", "Ya no encienden", "¿ya no van a reparar?", "Ya no prenden",
                                  "ya no enlazan"])
def test_una_falla_con_ya_no_no_es_cancelacion(text: str) -> None:  # B2-04: lo que no cambia
    assert not maybe_cancel(text), text


@pytest.mark.parametrize("text", ["Si ya no", "Exacto, ya no la quiero", "simon", "Sí, así es, gracias", "sí", "Claro"])
def test_si_a_confirmar_la_cancelacion(text: str) -> None:  # B2-04
    assert confirms_cancel(text), text


@pytest.mark.parametrize("text", ["no", "si pero luego", "No, que siga"])
def test_no_a_confirmar_la_cancelacion(text: str) -> None:  # B2-04: lo que no cambia
    assert not confirms_cancel(text), text


# --------------------------------------------------------------------------------- B2-27, B2-16, B2-25(2): retractarse
KEEP_CANCELLED = ["No, no fue error", "No la reactiven", "no quiero reactivarla", "Sí, que siga cancelada",
                  "Mejor que siga cancelada", "Sí, que siga así"]
DOUBTFUL = ["No fue error", "no me equivoqué"]
RETRACTIONS = ["Me equivoqué", "no espera, me equivoqué", "Quiero retomarla", "Sí la quiero", "Mejor sí",
               "no espera, no quería cancelar", "Oye no, sí la vamos a mandar", "Espera, no, sí las vamos a reparar",
               "sí quiero seguir", "perdón, sí sigue", "No, perdón, sí quiero la cotización"]


def test_tabla_de_retractacion() -> None:  # B2-27, B2-16, B2-25(2)
    for text in KEEP_CANCELLED:
        assert keeps_cancelled(text) and not retracts_cancel(text), text
    for text in DOUBTFUL:
        assert doubts_retraction(text) and not retracts_cancel(text) and not keeps_cancelled(text), text
    for text in RETRACTIONS:
        assert retracts_cancel(text) and not keeps_cancelled(text), text


# --------------------------------------------------------------------------------- B2-11, B2-15, B2-14, B2-25(3)
@pytest.mark.parametrize("text", ["ONT 20 y STB 30", "ONT: 20, STB: 30", "ONT (20) y STB (30)", "20 ONT y 30 STB",
                                  "20 ONT y 30 STB Huawei"])
def test_cantidad_por_tipo_en_ambos_ordenes(text: str) -> None:  # B2-11 (NV3-9)
    assert quantities_by_type(text, KB) == {"ONT": 20, "STB": 30}, text


def test_total_sin_reparto_no_se_asigna_a_un_tipo() -> None:  # B2-11, disc. 3: lo que no cambia
    assert quantities_by_type("40 equipos ONT y STB", KB) == {}


@pytest.mark.parametrize("text", ["1 ONT, 2 Huawei HG8245H, 3 40, 4 no encienden, 5 Puebla",
                                  "1.ONT 2.Huawei HG8245H 3.40 4.no encienden 5.Puebla"])
def test_lista_numerada_en_una_linea(text: str) -> None:  # B2-15 (NV3-17)
    assert split_numbered_answers(text) == {1: "ONT", 2: "Huawei HG8245H", 3: "40", 4: "no encienden", 5: "Puebla"}


@pytest.mark.parametrize("text", ["1.200 ONT", "Tengo 1 ONT y 2 STB", "1.5 kg 2.3 kg"])
def test_numeros_sueltos_no_son_lista(text: str) -> None:  # B2-15: lo que no cambia
    assert split_numbered_answers(text) == {}, text


@pytest.mark.parametrize("text", ["Fíjate que son 50", "Ponle 50", "En lugar de 40 pon 50", "pon 50 por favor"])
def test_peticion_de_cambio_con_ponle(text: str) -> None:  # B2-14 (NV3-16), disc. 4
    assert is_change_request(text), text


@pytest.mark.parametrize("text", ["Pon atención", "ponle que no encienden"])
def test_pon_sin_cantidad_no_es_cambio(text: str) -> None:  # B2-14: lo que no cambia
    assert not is_change_request(text), text


def test_mismo_lugar_en_cualquier_posicion() -> None:  # B2-25(3)
    assert same_place("20 STB Huawei que no encienden, en el mismo lugar")
    assert same_place("20 STB Huawei EC6108V9 que no encienden, mismo lugar")
    assert not same_place("en el mismo estado de siempre, Puebla")
    assert not same_place("en el mismo lugar de trabajo de mi primo en Toluca")


def test_modelo_y_marca_por_tipo_en_lote_mixto() -> None:  # disc. 2
    text = "20 ONT Huawei HG8245H y 30 STB Huawei EC6108V9 que no encienden"
    assert models_by_type(text, KB) == {"ONT": "Huawei HG8245H", "STB": "Huawei EC6108V9"}
    assert models_by_type("20 ONT Huawei HG8245H", KB) == {}
    # el modelo de en medio es del primer tipo; uno al final puede ser de los dos: no se adivina
    assert models_by_type("20 ONT Huawei HG8245H y 30 STB", KB) == {"ONT": "Huawei HG8245H", "STB": ""}
    assert models_by_type("ONT 20 y STB 30 Huawei HG8245H", KB) == {}
    assert brand_without_model("Quiero cotizar 20 ONT y 30 STB Huawei", KB) == "Huawei"
    assert brand_without_model("20 ONT Huawei HG8245H", KB) is None
    assert with_brand("HG8245H y EC6108V9", "Huawei", KB) == "Huawei HG8245H y EC6108V9"
    assert with_brand("ZTE F660", "Huawei", KB) == "ZTE F660"


# =============================================================================================== conversaciones
# --------------------------------------------------------------------------------- B2-24, B2-28: baja con solicitudes
def test_baja_con_dos_lotes_cancela_ambos_y_avisa_no_contactar(fresh) -> None:  # B2-24
    c = fresh()
    talk(c, FULL_LOT, "cotizar", SECOND_LOT)
    assert statuses(c) == ["nuevo", "nuevo"]
    r = talk(c, "No me contacten")[-1]
    assert statuses(c) == ["cancelado_por_cliente", "cancelado_por_cliente"]
    assert "*RAM-000001*" in r.text and "*RAM-000002*" in r.text and "avisé al equipo comercial" in r.text, r.text
    assert "te contactará" not in r.text
    bajas = notif_files(c, "baja_")
    assert len(bajas) == 1 and notif_files(c, "asesor_") == [], notif_files(c)
    aviso = notif_text(c, bajas[0])
    assert "BAJA: NO CONTACTAR" in aviso and "RAM-000001" in aviso and "RAM-000002" in aviso
    for f in ("RAM-000001", "RAM-000002"):
        assert "NO CONTACTAR" in notif_text(c, f"cancelado_{f}.md")
    assert not conv(c).handoff


@pytest.mark.parametrize("orden", [("asesor", FULL_LOT), (FULL_LOT, "asesor")])
def test_baja_tras_asesor_y_lote_retira_la_peticion(fresh, orden: tuple[str, str]) -> None:  # B2-24, B2-28
    for c in both_modes(fresh, QUOTE_TURN, DATA_TURN, HUMAN_TURN):
        talk(c, *orden)
        assert len(notif_files(c, "asesor_")) == 1 and statuses(c) == ["nuevo"], notif_files(c)
        r = talk(c, "No me contacten, gracias")[-1]
        assert "avisé al equipo comercial que no quieres que te contacten" in r.text, r.text
        assert statuses(c) == ["cancelado_por_cliente"] and len(notif_files(c, "asesor_")) == 1
        bajas = notif_files(c, "baja_")
        assert len(bajas) == 1, notif_files(c)
        aviso = notif_text(c, bajas[0])
        assert "NO CONTACTAR" in aviso and "RAM-000001" in aviso and "queda sin efecto" in aviso
        assert "NO CONTACTAR" in notif_text(c, "cancelado_RAM-000001.md")
        assert not conv(c).handoff


def test_baja_repetida_no_repite_el_aviso(fresh) -> None:  # B2-24
    c = fresh()
    talk(c, FULL_LOT, "No me contacten")
    r = talk(c, "Ya les dije que no me contacten")[-1]
    assert "ya tenía anotado" in r.text and len(notif_files(c, "baja_")) == 1, r.text


def test_baja_lista_las_solicitudes_canceladas_antes(fresh) -> None:  # B2-24
    c = fresh()
    talk(c, FULL_LOT, "cancelar")
    assert statuses(c) == ["cancelado_por_cliente"]
    r = talk(c, "No me contacten")[-1]
    assert "avisé al equipo comercial" in r.text and "Cancelé" not in r.text, r.text
    aviso = notif_text(c, notif_files(c, "baja_")[0])
    assert "ya canceladas antes: RAM-000001" in aviso


def test_baja_en_modo_llm_no_pasa_a_asesor_aunque_el_modelo_lo_marque(fresh) -> None:  # B2-24, B2-07
    for baja in ["No me contacten", *NEGATED_WITH_SUBJECT[:3]]:
        c = fresh(llm=scripted(QUOTE_TURN, DATA_TURN, HUMAN_TURN))
        talk(c, FULL_LOT)
        r = talk(c, baja)[-1]
        assert statuses(c) == ["cancelado_por_cliente"] and notif_files(c, "asesor_") == [], (baja, notif_files(c))
        assert len(notif_files(c, "baja_")) == 1 and "te contactará" not in r.text, baja


# --------------------------------------------------------------------------------- B2-29: avisos que no llegan
def test_baja_sin_aviso_entregado_no_dice_avise(fresh, monkeypatch) -> None:  # B2-29
    c = fresh()
    talk(c, FULL_LOT)
    break_notifications(c, monkeypatch)
    r = talk(c, "No me contacten")[-1]
    assert "no pude avisar" in r.text and "avisé" not in r.text, r.text
    assert statuses(c) == ["cancelado_por_cliente"]
    assert not any(n.startswith("baja_avisada:") for n in conv(c).notes)
    monkeypatch.undo()
    r = talk(c, "No me contacten")[-1]  # repetirla más tarde sí manda el aviso
    assert "avisé al equipo comercial" in r.text and len(notif_files(c, "baja_")) == 1, r.text


def test_cancelar_y_reactivar_sin_aviso_entregado(fresh, monkeypatch) -> None:  # B2-29
    c = fresh()
    talk(c, FULL_LOT)
    break_notifications(c, monkeypatch)
    r = talk(c, "cancelar")[-1]
    assert "no pude avisar" in r.text and "avisé" not in r.text, r.text
    assert statuses(c) == ["cancelado_por_cliente"]
    r = talk(c, "reactivar")[-1]
    assert "no pude avisar" in r.text and "te contactará" not in r.text and "*asesor*" in r.text, r.text
    assert statuses(c) == ["nuevo"]


def test_preferencia_sin_aviso_entregado(fresh, monkeypatch) -> None:  # B2-29, B2-20
    c = fresh()
    talk(c, FULL_LOT)
    break_notifications(c, monkeypatch)
    r = talk(c, "No me llamen, solo mándenme la cotización")[-1]
    assert "No pude pasarle tu mensaje" in r.text and statuses(c) == ["nuevo"], r.text


# ------------------------------------------------------------------------------ B2-20: preferencia en la conversación
@pytest.mark.parametrize("text", PREFERENCES[:10])
def test_preferencia_con_solicitud_la_deja_activa_y_la_pasa_a_ventas(fresh, text: str) -> None:  # B2-20
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, text)[-1]
    assert statuses(c) == ["nuevo"] and "sigue activa" in r.text and "le pasé tu mensaje" in r.text, r.text
    assert notif_files(c, "baja_") == [] and notif_files(c, "cancelado_") == []
    # Ronda 5 (hallazgo conversaciones#10): la preferencia llega a ventas como aviso propio, no como 'PROSPECTO PIDE
    # ASESOR'; la intención de esta prueba (un aviso con el mensaje del prospecto) se conserva.
    avisos = notif_files(c, "preferencia_")
    assert len(avisos) == 1 and text.split(",")[0] in notif_text(c, avisos[0])
    assert notif_files(c, "asesor_") == []
    assert not any(n.startswith("baja:") for n in conv(c).notes)


def test_preferencia_en_modo_llm_y_tras_pedir_asesor(fresh) -> None:  # B2-20
    c = fresh(llm=scripted(QUOTE_TURN, DATA_TURN, HUMAN_TURN))
    talk(c, FULL_LOT)
    talk(c, "Prefiero que me llamen, no me manden mensajes")
    assert statuses(c) == ["nuevo"] and notif_files(c, "baja_") == [], notif_files(c)
    c2 = fresh()
    talk(c2, "Quiero hablar con un asesor")
    talk(c2, "Prefiero que me llamen, no me manden mensajes")
    # Ronda 5 (hallazgo conversaciones#10): el asesor y la preferencia llegan como dos avisos, cada uno con su archivo.
    assert notif_files(c2, "baja_") == [] and len(notif_files(c2, "asesor_")) == 1, notif_files(c2)
    assert len(notif_files(c2, "preferencia_")) == 1, notif_files(c2)


def test_preferencia_durante_la_captura_no_descarta_el_lote(fresh) -> None:  # B2-20
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden")
    talk(c, "Puebla, Puebla. Llámenme por favor, no me escriban")
    assert statuses(c) == ["nuevo"] and notif_files(c, "baja_") == [], notif_files(c)


def test_retractarse_de_la_baja_con_una_preferencia(fresh) -> None:  # B2-20, B2-27
    c = fresh()
    talk(c, FULL_LOT, "No me contacten")
    r = talk(c, "No, no quiero cancelar, solo que no me llamen")[-1]
    assert "¿Quieres reactivarla?" in r.text and statuses(c) == ["cancelado_por_cliente"], r.text
    r = talk(c, "sí")[-1]
    assert "reactivé" in r.text and statuses(c) == ["nuevo"], r.text
    aviso = notif_text(c, "lead_RAM-000001_2.md")
    assert "REACTIVADA" in aviso and "baja queda sin efecto" in aviso and "solo que no me llamen" in aviso


# --------------------------------------------------------------------------------- B2-27, B2-16: reactivar
@pytest.mark.parametrize("negativa", KEEP_CANCELLED)
@pytest.mark.parametrize("como", ["cancelar", "No me contacten"])
def test_una_negativa_no_reactiva(fresh, negativa: str, como: str) -> None:  # B2-27
    c = fresh()
    talk(c, FULL_LOT, como)
    r = talk(c, negativa)[-1]
    assert statuses(c) == ["cancelado_por_cliente"] and "sigue cancelada" in r.text, r.text
    assert notif_files(c, "lead_") == ["lead_RAM-000001.md"]


@pytest.mark.parametrize("duda", DOUBTFUL)
def test_una_respuesta_dudosa_se_confirma(fresh, duda: str) -> None:  # B2-27
    c = fresh()
    talk(c, FULL_LOT, "cancelar")
    r = talk(c, duda)[-1]
    assert "¿Quieres reactivarla?" in r.text and statuses(c) == ["cancelado_por_cliente"], r.text
    r = talk(c, "no")[-1]
    assert "sigue cancelada" in r.text and statuses(c) == ["cancelado_por_cliente"], r.text


@pytest.mark.parametrize("retracta", RETRACTIONS)
def test_retractarse_de_una_cancelacion_reactiva(fresh, retracta: str) -> None:  # B2-16, B2-25(2)
    c = fresh()
    talk(c, FULL_LOT, "cancelar")
    r = talk(c, retracta)[-1]
    assert "reactivé" in r.text and statuses(c) == ["nuevo"], (retracta, r.text)


@pytest.mark.parametrize("retracta", ["Me equivoqué", "Sí la quiero", "No fue error"])
def test_despues_de_una_baja_se_confirma_antes_de_reactivar(fresh, retracta: str) -> None:  # B2-27
    c = fresh()
    talk(c, FULL_LOT, "No me contacten")
    r = talk(c, retracta)[-1]
    assert "¿Quieres reactivarla?" in r.text and statuses(c) == ["cancelado_por_cliente"], r.text
    r = talk(c, "sí")[-1]
    assert "reactivé" in r.text and statuses(c) == ["nuevo"], r.text
    assert "baja queda sin efecto" in notif_text(c, "lead_RAM-000001_2.md")
    assert not any(n.startswith(("baja:", "baja_avisada:")) for n in conv(c).notes)


def test_reactivar_literal_despues_de_una_baja(fresh) -> None:  # B2-27: lo que no cambia
    for c in both_modes(fresh):
        talk(c, FULL_LOT, "No me contacten")
        r = talk(c, "reactivar")[-1]
        assert "reactivé" in r.text and statuses(c) == ["nuevo"], r.text


# --------------------------------------------------------------------------------- B2-04: cancelación probable
@pytest.mark.parametrize("text", ["Ya no la vamos a necesitar", "Gracias pero ya no",
                                  "Ya conseguimos quien las repare"])
def test_cancelacion_probable_con_solicitud_no_promete_contacto(fresh, text: str) -> None:  # B2-04
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, text)[-1]
    assert "¿Quieres cancelar" in r.text and "te contactará" not in r.text, r.text
    r = talk(c, "Si ya no")[-1]
    assert "cancelé" in r.text and statuses(c) == ["cancelado_por_cliente"], r.text


def test_falla_con_ya_no_tras_el_registro_no_pregunta_por_cancelar(fresh) -> None:  # B2-04: lo que no cambia
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, "Ya no mandan señal")[-1]
    assert "¿Quieres cancelar" not in r.text and statuses(c) == ["nuevo"], r.text


# --------------------------------------------------------------------------------- B2-21: "no se prenden" en la captura
def test_no_se_prenden_se_registra_como_falla(fresh) -> None:  # B2-21
    c = fresh()
    talk(c, "Quiero cotizar 30 ONT Huawei HG8245H, estamos en Puebla, Puebla")
    r = talk(c, "No se prenden")[-1]
    assert r.lead_id and c.db.get_lead(r.lead_id)["symptoms"] == "No se prenden", r.text
    c2 = fresh()
    r = talk(c2, "Quiero cotizar 30 ONT Huawei HG8245H que no se conectan, estamos en Puebla, Puebla")[-1]
    assert r.lead_id and "no se conectan" in c2.db.get_lead(r.lead_id)["symptoms"], r.text


# --------------------------------------------------------------------------------- B2-01: delegar no cierra el lead
@pytest.mark.parametrize("text", ["Le voy a preguntar al técnico", "Eso lo sabe el técnico"])
def test_delegar_la_falla_no_cierra_el_lead(fresh, text: str) -> None:  # B2-01
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H en Puebla, Puebla")
    r = talk(c, text)[-1]
    assert not r.lead_id and statuses(c) == [] and "falla" in r.text, r.text


# ------------------------------------------------------------------------------ B2-02, B2-09: preguntas en la captura
@pytest.mark.parametrize("text", ["la garantia cuanto es", "es con factura", "las pueden recoger",
                                  "Si fallan otra vez las cubre la garantia", "si no tienen arreglo me las regresan"])
def test_pregunta_sin_signos_no_se_guarda_como_falla(fresh, text: str) -> None:  # B2-02, B2-09
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H en Puebla, Puebla")
    r = talk(c, text)[-1]
    assert statuses(c) == [] and "falla principal o síntomas" in r.text, r.text


def test_garantia_en_kb_local_responde_la_faq(fresh) -> None:  # B2-02
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H en Puebla, Puebla")
    r = talk(c, "la garantia cuanto es")[-1]
    assert "garantía" in r.text and "No tengo ese dato confirmado" not in r.text, r.text


def test_tardan_en_entregar_responde_tiempos(fresh) -> None:  # B2-09, disc. 9
    c = fresh()
    r = talk(c, "tardan en entregar")[-1]
    assert "tiempos" in r.text.lower() and "ubica" not in r.text.lower(), r.text


def test_perdon_la_tardanza_no_es_dato_en_conflicto(fresh) -> None:  # disc. 9
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden")
    r = talk(c, "Perdón la tardanza, reciben STB")[-1]
    assert "dato distinto" not in r.text and conv(c).slots.get("equipment_type") == "ONT", r.text


# --------------------------------------------------------------------------------- B2-22, B2-26, B2-30: asesor y modelo
@pytest.mark.parametrize("text", VETOED[:6])
def test_el_modelo_no_pasa_a_asesor_por_un_contacto_pasado_o_un_rechazo(fresh, text: str) -> None:  # B2-22, 26, 30
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, text)
    assert notif_files(c, "asesor_") == [] and not conv(c).handoff, text
    c2 = fresh(llm=scripted(QUOTE_TURN, DATA_TURN, HUMAN_TURN))
    talk(c2, FULL_LOT, text)
    assert notif_files(c2, "asesor_") == [] and not conv(c2).handoff, text


def test_el_modelo_decide_lo_que_las_reglas_no_cubren(fresh) -> None:  # B2-30: lo que no cambia
    c = fresh(llm=scripted(HUMAN_TURN))
    talk(c, "Quiero hablar con alguien")
    assert len(notif_files(c, "asesor_")) == 1 and conv(c).handoff


@pytest.mark.parametrize("text", ["Me marcan?", "Ventas por favor", "Buenas tardes. Asesor, por favor", "Ok, asesor",
                                  "No quiero hablar con un bot", "asesor porfa tengo 40 ONT que no prenden"])
def test_peticiones_de_asesor_en_kb_local(fresh, text: str) -> None:  # B2-05, B2-06, B2-13, disc. 7
    c = fresh()
    talk(c, text)
    assert conv(c).handoff and len(notif_files(c, "asesor_")) == 1, text


# --------------------------------------------------------------------------------- disc. 2, 3; B2-11: lotes mixtos
def test_lote_mixto_con_modelo_por_tipo_conserva_ambos(fresh) -> None:  # disc. 2
    c = fresh()
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H y 30 STB Huawei EC6108V9 que no encienden, estamos en "
                "Puebla, Puebla", "los dos")[-1]
    lead = c.db.get_lead(r.lead_id)
    assert lead["brand_model"] == "Huawei HG8245H y Huawei EC6108V9" and lead["quantity"] == 50, lead


@pytest.mark.parametrize("eleccion, cantidad, modelo", [("las STB", 30, None), ("las ONT", 20, "Huawei HG8245H")])
def test_el_modelo_de_un_tipo_no_pasa_al_otro(fresh, eleccion: str, cantidad: int,
                                              modelo: str | None) -> None:  # disc. 2
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H y 30 STB que no encienden, estamos en Puebla, Puebla", eleccion)
    slots = conv(c).slots
    assert slots.get("quantity") == cantidad and slots.get("brand_model") == modelo, slots
    assert (statuses(c) == []) == (modelo is None)  # sin el modelo de las STB, se pregunta antes de registrar


def test_lote_mixto_recuerda_la_marca_sin_modelo(fresh) -> None:  # disc. 2
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT y 30 STB Huawei", "los dos", "no encienden", "Puebla, Puebla")
    r = talk(c, "HG8245H y EC6108V9")[-1]
    lead = c.db.get_lead(r.lead_id)
    assert lead["brand_model"] == "Huawei HG8245H y EC6108V9" and lead["quantity"] == 50, lead


@pytest.mark.parametrize("primero, eleccion, tipo, cantidad", [
    ("Quiero cotizar ONT 20 y STB 30 Huawei HG8245H que no encienden, estamos en Puebla, Puebla", "Las dos",
     "ONT y STB", 50),
    ("Quiero cotizar ONT 20 y STB 30 Huawei HG8245H que no encienden, estamos en Puebla, Puebla", "ONT", "ONT", 20),
    ("Quiero cotizar ONT: 20, STB: 30 Huawei HG8245H que no encienden, estamos en Puebla, Puebla", "ONT", "ONT", 20),
    ("Quiero cotizar ONT (20) y STB (30) Huawei HG8245H que no encienden, estamos en Puebla, Puebla", "STB", "STB",
     30),
])
def test_cantidad_por_tipo_en_la_conversacion(fresh, primero: str, eleccion: str, tipo: str,
                                              cantidad: int) -> None:  # B2-11 (NV3-9)
    c = fresh()
    talk(c, primero, eleccion)
    slots = conv(c).slots
    assert slots.get("equipment_type") == tipo and slots.get("quantity") == cantidad, slots


def test_el_total_de_un_lote_mixto_no_pasa_a_un_solo_tipo(fresh) -> None:  # disc. 3
    c = fresh()
    talk(c, "Quiero cotizar 50 equipos, ONT y STB", "las ONT")
    slots = conv(c).slots
    assert slots.get("equipment_type") == "ONT" and "quantity" not in slots, slots


# --------------------------------------------------------------------------------- disc. 4; B2-10: conflictos
def test_ponle_resuelve_el_conflicto_a_media_captura(fresh) -> None:  # disc. 4
    c = fresh()
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H", "no encienden", "son 30")[-1]
    assert "dato distinto" in r.text, r.text
    talk(c, "Ponle 30")
    assert conv(c).slots.get("quantity") == 30
    r = talk(c, "Puebla, Puebla")[-1]
    assert c.db.get_lead(r.lead_id)["quantity"] == 30


@pytest.mark.parametrize("respuesta, cantidad", [("El que te puse al último", 300), ("El más reciente", 300),
                                                 ("El de ahorita", 300), ("Lo que te dije después", 300),
                                                 ("ok", 200), ("el anterior", 200), ("Ese mero", None),
                                                 ("mmm no sé", None)])
def test_confirmar_el_valor_nuevo_o_el_anterior(fresh, respuesta: str, cantidad: int | None) -> None:  # B2-10 (NF32)
    c = fresh()
    r = talk(c, "Quiero cotizar 200 ONT Huawei HG8245H que no encienden", "Son 300 ONT, estamos en Monterrey")[-1]
    assert not r.lead_id, r.text
    r = talk(c, respuesta)[-1]
    if cantidad is None:
        assert not r.lead_id and statuses(c) == [], r.text
    else:
        assert c.db.get_lead(r.lead_id)["quantity"] == cantidad, r.text


@pytest.mark.parametrize("correccion", ["Son 30, me equivoqué", "Eran 30", "oops son 30", "son 30 no 20 jeje"])
def test_correccion_con_disculpa_en_la_conversacion(fresh, correccion: str) -> None:  # B2-03, B2-19, B2-25(1)
    c = fresh()
    r = talk(c, "Quiero cotizar ONTs Huawei HG8245H que no encienden", "20", correccion, "Puebla, Puebla")[-1]
    assert c.db.get_lead(r.lead_id)["quantity"] == 30, r.text


# --------------------------------------------------------------------------------- B2-08: otro tipo con cantidad
@pytest.mark.parametrize("text", ["Perdón, igual tengo 50 STB", "Disculpa, se me olvidaba, son 50 STB",
                                  "Perdón, es que se me pasó, hay 20 OLT"])
def test_otro_tipo_con_cantidad_es_otro_lote(fresh, text: str) -> None:  # B2-08 (NF29)
    c = fresh()
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H", text)[-1]
    assert "otro lote" in r.text, r.text
    r = talk(c, "no encienden", "Puebla, Puebla")[-1]
    lead = c.db.get_lead(r.lead_id)
    assert (lead["equipment_type"], lead["quantity"]) == ("ONT", 20), lead


def test_corregir_el_tipo_no_es_otro_lote(fresh) -> None:  # B2-08: lo que no cambia
    c = fresh()
    talk(c, "Quiero cotizar 20 ONT Huawei HG8245H", "Corrijo, son STB")
    assert conv(c).slots.get("equipment_type") == "STB"


# --------------------------------------------------------------------------------- B2-15: lista en una línea
def test_lista_numerada_en_una_linea_registra_el_lote(fresh) -> None:  # B2-15 (NV3-17)
    c = fresh()
    talk(c, "Quiero cotizar")
    r = talk(c, "1 ONT, 2 Huawei HG8245H, 3 40, 4 no encienden, 5 Puebla, Puebla")[-1]
    lead = c.db.get_lead(r.lead_id)
    assert lead["quantity"] == 40 and lead["symptoms"] == "no encienden", lead


# --------------------------------------------------------------------------------- B2-31: oferta del otro lote al final
def test_la_oferta_del_otro_lote_se_repite_al_registrar(fresh) -> None:  # B2-31
    c = fresh()
    r = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H", "también tengo 10 STB", "no encienden",
             "Toluca, Estado de México")[-1]
    assert r.lead_id and "otro lote que mencionaste (STB)" in r.text and "*cotizar*" in r.text, r.text


def test_sin_otro_lote_no_hay_oferta(fresh) -> None:  # B2-31: lo que no cambia
    c = fresh()
    r = talk(c, FULL_LOT)[-1]
    assert r.lead_id and "otro lote que mencionaste" not in r.text, r.text


# ------------------------------------------------------------------------------ B2-14, B2-17, B2-32: etapa completada
@pytest.mark.parametrize("text", ["Fíjate que son 50", "Ponle 50", "En lugar de 20 pon 50",
                                  "Se me olvidó: el número de serie empieza con 2102",
                                  "Además mi correo es juan@example.com"])
def test_cambio_o_dato_extra_tras_el_registro_no_promete_contacto(fresh, text: str) -> None:  # B2-14, B2-32
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, text)[-1]
    assert "no puedo modificarla" in r.text and "*asesor*" in r.text and "te contactará" not in r.text, r.text
    assert c.db.get_lead(1)["quantity"] == 20


@pytest.mark.parametrize("text", ["gracias", "ok"])
def test_agradecer_tras_el_registro_no_cambia(fresh, text: str) -> None:  # B2-32: lo que no cambia
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, text)[-1]
    assert "ya está registrada" in r.text and "no puedo modificarla" not in r.text, r.text


def test_como_les_mando_las_ont_recibe_la_respuesta_de_envio(fresh) -> None:  # B2-17 (HU3-6)
    c = fresh()
    talk(c, FULL_LOT)
    r = talk(c, "como les mando las ont")[-1]
    assert "paquetería" in r.text and "no puedo modificarla" not in r.text, r.text
    r = talk(c, "¿Cómo se los hago llegar?")[-1]
    assert "paquetería" in r.text and "se dedica" not in r.text, r.text


@pytest.mark.parametrize("text", ["como les mando las ont", "como les mando los equipos", "como les envio las ont"])
def test_pregunta_de_envio_sin_signos_conserva_la_respuesta_del_modelo(fresh, text: str) -> None:  # B2-17
    send = agent_turn("Puedes enviarlos por paquetería; un asesor te indica la dirección.", intent="cotizar",
                      wants_quote=True)
    c = fresh(llm=scripted(QUOTE_TURN, send))
    talk(c, FULL_LOT)
    r = talk(c, text)[-1]
    assert "paquetería" in r.text and statuses(c) == ["nuevo"], r.text


@pytest.mark.parametrize("text", ["¿aceptan transferencia?", "¿se puede pagar con tarjeta?"])
def test_formas_de_pago_en_kb_local(fresh, text: str) -> None:  # B2-26(3)
    c = fresh()
    r = talk(c, text)[-1]
    assert "formas de pago" in r.text, r.text


def test_el_modelo_que_llega_despues_conserva_la_marca(fresh) -> None:  # B2-18(b)
    c = fresh()
    talk(c, "Quiero cotizar 20 STB Arris que no encienden, en Puebla, Puebla")
    r = talk(c, "el modelo es DCX3200")[-1]
    assert c.db.get_lead(r.lead_id)["brand_model"] == "Arris DCX3200", r.text


def test_cotizame_con_acento_abre_la_captura(fresh) -> None:  # B2-23
    c = fresh()
    r = talk(c, "Cotízame por favor")[-1]
    assert r.stage == "capturing", r.text


def test_mismo_lugar_en_el_segundo_lote(fresh) -> None:  # B2-25(3)
    c = fresh()
    talk(c, FULL_LOT, "cotizar")
    r = talk(c, "20 STB Huawei EC6108V9 que no encienden, mismo lugar")[-1]
    assert r.lead_id and c.db.get_lead(r.lead_id)["location"] == "Puebla, Puebla", r.text


# =============================================================================================== mensajes fijos
def _r4_fixed_messages() -> dict[str, str]:
    f, g = "RAM-000123", "RAM-000124"
    return {
        "lead_cancelled_fallo": msg.lead_cancelled(f, False), "lead_reactivated_fallo": msg.lead_reactivated(f, False),
        "confirm_reactivation": msg.confirm_reactivation(f), "cancel_stays": msg.cancel_stays(f),
        "opt_out_dos": msg.opt_out_ack([f, g], True), "opt_out_uno_fallo": msg.opt_out_ack(f, False),
        "opt_out_fallo": msg.opt_out_ack(None, False), "opt_out_ya": msg.opt_out_ack(None, True, already=True),
        "preferencia": msg.contact_preference_noted(f, True),
        "preferencia_fallo": msg.contact_preference_noted(f, False),
        "preferencia_sin_folio": msg.contact_preference_noted(None, True),
        "sin_cambios": msg.registered_no_changes(f),
    }


@pytest.mark.parametrize("kb_name", ["real", "llena"])
@pytest.mark.parametrize("context", ["", "No me contacten", "No me llamen, solo mándenme la cotización",
                                     "No fue error", "Se me olvidó: el número de serie empieza con 2102"])
def test_mensajes_fijos_de_la_ronda_4_pasan_el_guardarrail(kb_name: str, context: str) -> None:
    kb = KB if kb_name == "real" else KB_FILLED
    guard = OutputGuardrail(kb, max_chars=4000)
    failures = {n: sorted(r.rules) for n, t in _r4_fixed_messages().items()
                if not (r := guard.check(t, context_text=context)).ok}
    assert not failures, failures


def test_mensajes_de_fallo_no_dicen_avise() -> None:  # B2-29
    for text in (msg.lead_cancelled("RAM-000001", False), msg.lead_reactivated("RAM-000001", False),
                 msg.opt_out_ack("RAM-000001", False), msg.opt_out_ack(None, False),
                 msg.contact_preference_noted("RAM-000001", False)):
        assert "avisé" not in text and "le pasé" not in text and "te contactará" not in text, text
    assert "*RAM-000001* y *RAM-000002*" in msg.opt_out_ack(["RAM-000001", "RAM-000002"], True)


# =============================================================================================== rendimiento
@pytest.mark.parametrize("name", ["_CHANGE_MORE_RE", "_CORRECTION_MORE_RE", "_TRAILING_APOLOGY_RE",
                                  "_YES_CANCEL_MORE_RE", "_KEEP_CANCELLED_RE", "_RETRACT_MORE_RE", "_OPT_OUT_RE",
                                  "_CONTACT_PREF_RE", "_HUMAN_BARE_RE", "_SAME_PLACE_ANY_RE", "_MAYBE_CANCEL_RE",
                                  "_SELF_INTRO_RE"])
def test_regex_nuevas_sin_retroceso_catastrofico(name: str) -> None:
    """Las regex de esta ronda contestan en tiempo lineal con mensajes largos y repetitivos (sin cuantificadores
    anidados ambiguos): un mensaje así no puede congelar al trabajador."""
    import time

    from app import leads
    rx = getattr(leads, name)
    for piece in ("perdon ", "si ", "si, ", "jeje ", "no me ", "hola, ", "ya no "):
        text = (piece * 400)[:2400] + " zz9"
        start = time.perf_counter()
        rx.search(text)
        assert time.perf_counter() - start < 0.5, (name, piece)
