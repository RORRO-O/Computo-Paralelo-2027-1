"""Ronda 8 (integración): lo que el integrador corrigió al mezclar las ramas de la ronda 8.

Cada bloque cita el hallazgo de origen. Se prueba con las tres KB de tests/test_ronda6_gx.py (fab, llena y total).
"""
from __future__ import annotations

import copy
import importlib
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.agents import whatsapp_qualifier
from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract, is_question
from tests.conftest import (
    HOY_DE_PRUEBA,
    KB_PATH,
    ROOT,
    _lee_reloj,
    agent_turn,
    fixed_llm,
)
from tests.test_guardrail_ronda4_kb import RAW, TOTAL, _with
from tests.test_ronda6_gx import ALL, GUARDS, _blocks, _cases, _passes

KB = KnowledgeBase(copy.deepcopy(json.loads(KB_PATH.read_text(encoding="utf-8"))), KB_PATH)

Q_QUEDAN = "¿Sí quedan funcionando?"

# ---------------------------------------------------------------------------------------------------------------
# r7v-guion-12 (lado del chat): la condición de viabilidad afirmada con la frecuencia después del verbo o en una
# relativa no condiciona nada. El validador del guionista ya las rechazaba (grupo S); el guardarraíl del chat no.
# ---------------------------------------------------------------------------------------------------------------
CONDICION_AFIRMADA = [
    "Vuelven a operar si la reparación es viable, que es casi siempre.",
    "Vuelven a operar si la reparación es viable, y lo es en la mayoría de los casos.",
    "Vuelven a operar si la reparación es viable, y lo es casi siempre.",
    "Vuelven a operar si la reparación es viable, que es lo más común.",
    "Vuelven a operar si la reparación es viable, que es la mayoría de las veces.",
    "Quedan funcionando si tienen reparación, y la tienen en la gran mayoría de los casos.",
    "Vuelven a operar siempre que la reparación sea viable, que es lo normal.",
]
CONDICION_ABIERTA = [
    "Vuelven a operar si la reparación es viable, que es lo que define el diagnóstico.",
    "Vuelven a operar si la reparación es viable, y eso lo confirma el diagnóstico.",
    "Vuelven a operar si la reparación es viable; eso lo vemos en el diagnóstico.",
    "Vuelven a operar solo si la reparación es viable.",
    "Vuelven a operar si tienen arreglo.",
]


@pytest.mark.parametrize("kb,texto", _cases(ALL, CONDICION_AFIRMADA))
def test_condicion_afirmada_con_frecuencia_se_bloquea(kb: str, texto: str) -> None:
    """r7v-guion-12: ', que es casi siempre' y ', y lo es en la mayoría de los casos' afirman la condición."""
    _blocks(kb, texto, Q_QUEDAN)


@pytest.mark.parametrize("kb,texto", _cases(ALL, CONDICION_ABIERTA))
def test_condicion_abierta_sigue_pasando(kb: str, texto: str) -> None:
    """r7v-guion-12 (control): una relativa o una coordinación que no afirma la condición la deja abierta."""
    _passes(kb, texto, Q_QUEDAN)


# ---------------------------------------------------------------------------------------------------------------
# Pendientes cruzados entre Q1, Q2 e I (conversación sin modelo de lenguaje, KB de fábrica).
# ---------------------------------------------------------------------------------------------------------------
WHO = "5215550000801"
LOTE_SIN_CIUDAD = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden"
LOTE_COMPLETO = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, estoy en Puebla"


def _talk(make_container: Any, *msgs: str) -> tuple[Any, list[Any]]:
    c = make_container()
    return c, [c.agent.handle_message(WHO, m) for m in msgs]


def _slots(c: Any) -> dict[str, Any]:
    return c.db.get_conversation(WHO, "whatsapp").slots


ENVIO_SIN_SIGNO = ["si envían a Mérida", "Si mandan a Guadalajara", "Oiga, si envían a Mérida",
                   "Una pregunta, si envían a Monterrey", "si hacen envíos a Tijuana"]


@pytest.mark.parametrize("texto", ENVIO_SIN_SIGNO)
def test_si_que_abre_la_pregunta_de_envio_es_pregunta(texto: str) -> None:
    """r7v-readme-02 (Q2 → I): 'si envían a Mérida' se contesta como pregunta y no como el dato que falta."""
    assert is_question(texto)


@pytest.mark.parametrize("texto,lugar", [("Si, en Mérida", "Mérida"), ("Sí, estamos en Mérida", "Mérida"),
                                         ("Estamos en Mérida, si envían a Monterrey mejor", "Mérida")])
def test_si_afirmativo_o_con_lugar_propio_sigue_dando_la_ciudad(texto: str, lugar: str) -> None:
    """r7v-readme-02 (control): un sí con lugar o un lugar propio junto a la pregunta siguen dando la ciudad."""
    assert not is_question(texto)
    assert lugar in (deterministic_extract(texto, KB, "location").get("location") or "")


@pytest.mark.parametrize("texto", ENVIO_SIN_SIGNO[:3])
def test_envio_sin_signo_a_media_captura_recibe_la_faq_de_envios(make_container: Any, texto: str) -> None:
    """r7v-readme-02 (Q2 → I): a media captura, la FAQ de envíos y la ciudad pendiente; el lugar no es del cliente."""
    c, out = _talk(make_container, LOTE_SIN_CIUDAD, texto)
    assert "otros estados" in out[-1].text and "No identifiqué" not in out[-1].text
    assert "ciudad y estado" in out[-1].text
    assert _slots(c).get("location") is None and not c.db.list_leads()


@pytest.mark.parametrize("texto", ["Ya lo resolvimos, perdón", "Ya lo resolvimos, mil disculpas",
                                   "Ya lo resolvimos, perdón por la molestia", "Ya lo resolvimos, una disculpa"])
def test_resuelto_con_disculpa_pregunta_si_cancela(make_container: Any, texto: str) -> None:
    """r7v-int-01 (Q1 → I): con la solicitud registrada, 'Ya lo resolvimos, perdón' pregunta si la cancela."""
    _, out = _talk(make_container, LOTE_COMPLETO, texto)
    assert "¿Quieres cancelar tu solicitud" in out[-1].text


@pytest.mark.parametrize("texto", ["Perdón, son 30", "Perdón, ¿cuánto tardan?"])
def test_disculpa_con_otra_cosa_no_pregunta_si_cancela(make_container: Any, texto: str) -> None:
    """r7v-int-01 (control): la disculpa que abre una corrección o una pregunta no es cancelación."""
    _, out = _talk(make_container, LOTE_COMPLETO, texto)
    assert "cancelar" not in out[-1].text


@pytest.mark.parametrize("texto,falla", [
    ("Ya me falló, son 3 las que no encienden", "no encienden"),
    ("Ya me falló, 3 no encienden", "3 no encienden"),
    ("Ay, me falló, son 3 que no prenden", "son 3 que no prenden"),
    ("Perdón, me falló, 3 no encienden", "3 no encienden"),
])
def test_me_fallo_que_abre_una_cuenta_no_es_la_falla(texto: str, falla: str) -> None:
    """r7v-cantidad-03 (Q1 → Q2): el 'me falló' de quien escribe, antes de la cuenta de los que fallan, no es la falla."""
    assert deterministic_extract(texto, KB, "symptoms").get("symptoms") == falla


@pytest.mark.parametrize("texto", ["Me falló la fuente", "Ya me falló", "Ya me falló la fuente, 3 no encienden"])
def test_me_fallo_del_equipo_sigue_siendo_la_falla(texto: str) -> None:
    """r7v-cantidad-03 (control): 'Me falló la fuente' o 'Ya me falló' solos siguen siendo la falla."""
    assert "falló" in (deterministic_extract(texto, KB, "symptoms").get("symptoms") or "")


def test_me_fallo_a_media_captura_guarda_la_falla_real(make_container: Any) -> None:
    """r7v-cantidad-03 (Q1 → Q2): de punta a punta, la cantidad no cambia y la falla es 'no encienden'."""
    c, _ = _talk(make_container, "Quiero cotizar 20 ONT Huawei HG8245H", "Ya me falló, son 3 las que no encienden")
    assert _slots(c).get("quantity") == 20 and _slots(c).get("symptoms") == "no encienden"


# ---------------------------------------------------------------------------------------------------------------
# r7gb-hoy-09 (GB2 → integrador): el calificador pasa al guardarraíl la fecha de la Ciudad de México. Con la KB total
# (lunes a viernes de 9:00 a 18:00), 'hoy' en sábado o 'mañana' en viernes no reciben un "te esperamos".
# ---------------------------------------------------------------------------------------------------------------
SAB, VIE = date(2026, 12, 12), date(2026, 12, 11)
VISITAS = [("¿Puedo pasar hoy?", "Claro, te esperamos a las 10."),
           ("¿Puedo pasar hoy a dejar 5 ONT?", "Claro, te esperamos a las 10."),
           ("Hola, ¿mañana puedo llevarlas?", "Sí, te esperamos a las 11."),
           ("¿Abren hoy?", "Sí, de 9:00 a 18:00.")]


def _visita(make_container: Any, tmp_path: Path, hoy: date | None, pregunta: str, respuesta: str) -> str:
    kb_file = tmp_path / "kb_total.json"
    kb_file.write_text(json.dumps(_with(RAW, TOTAL), ensure_ascii=False), encoding="utf-8")
    c = make_container(llm=fixed_llm(agent_turn(respuesta)), kb_path=kb_file)
    if hoy is not None:
        c.agent._today_fn = lambda: hoy
    return c.agent.handle_message("5215550000802", pregunta).text


@pytest.mark.parametrize("hoy,pregunta,respuesta", [(SAB, p, r) for p, r in VISITAS] +
                         [(VIE, "Hola, ¿mañana puedo llevarlas?", "Sí, te esperamos a las 11.")])
def test_dia_relativo_fuera_del_horario_no_se_confirma(make_container: Any, tmp_path: Path, hoy: date,
                                                        pregunta: str, respuesta: str) -> None:
    texto = _visita(make_container, tmp_path, hoy, pregunta, respuesta)
    assert respuesta not in texto, texto


@pytest.mark.parametrize("pregunta,respuesta", VISITAS)
def test_dia_relativo_entre_semana_pasa(make_container: Any, tmp_path: Path, pregunta: str, respuesta: str) -> None:
    """Control: con la fecha de prueba (un miércoles) la misma respuesta pasa."""
    assert HOY_DE_PRUEBA.weekday() == 2
    assert respuesta in _visita(make_container, tmp_path, None, pregunta, respuesta)


def test_sabado_responde_con_el_horario_de_la_kb(make_container: Any, tmp_path: Path) -> None:
    texto = _visita(make_container, tmp_path, SAB, "¿Puedo pasar hoy?", "Claro, te esperamos a las 10.")
    assert "lunes a viernes de 9:00 a 18:00" in texto, texto


def test_la_fecha_es_la_de_la_ciudad_de_mexico() -> None:
    """Sin reloj inyectado, el agente usa local_today: la fecha en America/Mexico_City (o UTC-6 sin tzdata)."""
    tz = whatsapp_qualifier._mexico_city_tz()
    assert tz.utcoffset(whatsapp_qualifier.datetime(2027, 1, 15, 12)) == whatsapp_qualifier.timedelta(hours=-6)
    assert whatsapp_qualifier.local_today() == HOY_DE_PRUEBA  # tests/conftest.py la fija


@pytest.mark.parametrize("pregunta", ["¿Puedo llevar las ONT hoy en la tarde?", "¿Puedo pasar más tarde?",
                                      "¿Por la tarde reciben?"])
def test_en_la_tarde_es_la_hora_de_la_visita_y_no_un_plazo(pregunta: str) -> None:
    """'en la tarde' y 'más tarde' no son el verbo tardar: la respuesta reemplazada es la del horario."""
    assert msg._question_topic(pregunta) != "plazo"


@pytest.mark.parametrize("pregunta", ["¿Cuánto tarda?", "¿Tardan mucho?", "¿Y si se tarde más?"])
def test_tardar_sigue_siendo_un_plazo(pregunta: str) -> None:
    assert msg._question_topic(pregunta) == "plazo"


def test_sabado_en_la_tarde_responde_con_el_horario(make_container: Any, tmp_path: Path) -> None:
    texto = _visita(make_container, tmp_path, SAB, "¿Puedo llevar las ONT hoy en la tarde?",
                    "Claro, te esperamos hoy en la tarde.")
    assert "lunes a viernes de 9:00 a 18:00" in texto and "te esperamos" not in texto, texto


# ---------------------------------------------------------------------------------------------------------------
# GB1 (sugerencia al integrador): la plantilla de ubicación contestaba sin el día cuando lo bloqueado era el horario.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("pregunta,reglas", [("¿Dónde puedo llevar mis equipos el sábado?", {"horario"}),
                                             ("¿Dónde están? Quiero pasar mañana", {"horario", "afirmacion_sin_respaldo"})])
def test_ubicacion_con_horario_bloqueado_cita_tambien_el_horario(pregunta: str, reglas: set[str]) -> None:
    g = GUARDS["total"]
    texto = msg.safe_reply(reglas, g.kb, [], question=pregunta)
    assert "Nuestra ubicación" in texto and "lunes a viernes de 9:00 a 18:00" in texto, texto
    assert g.check(texto, context_text=pregunta).ok


@pytest.mark.parametrize("kb,pregunta,reglas", [("total", "¿Dónde los dejo?", {"plazo"}),
                                                ("fab", "¿Dónde puedo llevar mis equipos el sábado?", {"horario"})])
def test_ubicacion_sin_horario_en_juego_o_en_la_kb_no_lo_agrega(kb: str, pregunta: str, reglas: set[str]) -> None:
    texto = msg.safe_reply(reglas, GUARDS[kb].kb, [], question=pregunta)
    assert "Nuestra ubicación" in texto and "Horario" not in texto, texto


# ---------------------------------------------------------------------------------------------------------------
# r7gb-readme-cita-02 (GB3 → integrador): el plazo de pago que el modelo inventa. "se hace 5 días" se leía como
# "hace 5 días" (pasado) y, con la KB total, el 5 de la reparación respaldaba la cifra del pago.
# ---------------------------------------------------------------------------------------------------------------
PLAZO_DE_PAGO = [("El pago se hace 5 días hábiles después de la entrega.", "¿Cómo les pago?"),
                 ("El pago se hace a más tardar 5 días hábiles después de la entrega.", "¿Cuándo pago?"),
                 ("Pagas dentro de los 5 días hábiles siguientes a la entrega.", "¿Cómo les pago?")]
PLAZO_TRAS_EL_PAGO = [("Pagas el diagnóstico y en 2 a 3 días hábiles te lo damos.", "¿Cuánto tarda el diagnóstico?"),
                      ("Una vez que pagas, el diagnóstico tarda de 2 a 3 días hábiles.", "¿Cuánto tarda?"),
                      ("El diagnóstico se hace en 2 a 3 días hábiles.", "¿Cuánto tarda el diagnóstico?")]


@pytest.mark.parametrize("kb,texto,ctx", _cases(ALL, PLAZO_DE_PAGO))
def test_plazo_de_pago_inventado_se_bloquea(kb: str, texto: str, ctx: str) -> None:
    _blocks(kb, texto, ctx)


@pytest.mark.parametrize("kb,texto,ctx", _cases(("llena", "total"), PLAZO_TRAS_EL_PAGO))
def test_plazo_de_la_kb_con_el_pago_antes_del_tema_pasa(kb: str, texto: str, ctx: str) -> None:
    """Control: el tema de la KB (diagnóstico) entre el pago y la cifra la respalda."""
    _passes(kb, texto, ctx)


def test_hace_en_pasado_sigue_sin_ser_plazo() -> None:
    _passes("fab", "Se descompusieron hace 5 días, entiendo.", "Se descompusieron hace 5 días")


# ---------------------------------------------------------------------------------------------------------------
# GB3 (integrador): la pregunta doble de precio y pago tiene tema 'pago'; con el precio bloqueado, la respuesta
# contestaba solo las formas de pago.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("pregunta", ["¿Cuánto cuesta reparar una ONT? ¿Aceptan tarjeta?",
                                      "¿Aceptan tarjeta? ¿Y cuánto cobran?"])
def test_pregunta_doble_de_precio_y_pago_contesta_las_dos(kb: str, pregunta: str) -> None:
    g = GUARDS[kb]
    texto = msg.safe_reply({"precio"}, g.kb, [], question=pregunta)
    assert texto.startswith(msg._topic_reply("precio", g.kb, False)) and "formas de pago" in texto, texto
    assert g.check(texto, context_text=pregunta).ok


@pytest.mark.parametrize("pregunta,reglas", [("¿Cómo les pago?", {"precio"}),
                                             ("¿Aceptan tarjeta?", {"afirmacion_sin_respaldo"})])
def test_pregunta_solo_de_pago_no_agrega_el_precio(pregunta: str, reglas: set[str]) -> None:
    texto = msg.safe_reply(reglas, GUARDS["total"].kb, [], question=pregunta)
    assert "formas de pago" in texto and "precio" not in texto, texto


# ---------------------------------------------------------------------------------------------------------------
# CI de la ronda 8: con 26 mil pruebas, `make test` en serie rebasaba los 300 s por carpeta de verificar.sh y en
# paralelo (pytest-xdist) las pruebas con topes de tiempo de pared competían por los núcleos (0.58 s contra 0.5 s).
# tests/conftest.py marca `rendimiento` toda prueba que lee el reloj, directamente o por medio de una función de
# tests/, y `make test` corre esas después y en serie.
# ---------------------------------------------------------------------------------------------------------------
def _funcion(ruta: str) -> Any:
    modulo, nombre = ruta.split("::")
    return getattr(importlib.import_module(f"tests.{modulo}"), nombre)


@pytest.mark.parametrize("ruta", [
    "test_ronda8_gb3::test_rendimiento_mensajes_de_4096_caracteres",  # time.perf_counter() en la prueba
    "test_webhook_endurecido::test_una_rafaga_no_congela_health_ni_la_landing",  # time.monotonic() en la prueba
    "test_rendimiento_ronda5::test_cifras_repetidas_en_la_pregunta",  # por medio de _segundos importada
    "test_ronda8_gb1::test_rendimiento_zonas_y_sedes_con_4096_caracteres",
    "test_ronda7_i::test_regex_de_la_ronda_7_sin_retroceso",
])
def test_las_pruebas_que_leen_el_reloj_son_de_rendimiento(ruta: str) -> None:
    assert _lee_reloj(_funcion(ruta)), ruta


@pytest.mark.parametrize("ruta", [
    "test_llm::test_plazo_vence_a_mitad_del_stream_y_se_cierra",  # reloj falso: reloj.monotonic()
    "test_guiones_ronda2::test_el_plazo_total_llega_al_cliente_y_es_el_mismo_en_las_correcciones",
    "test_ronda8_integracion::test_pregunta_solo_de_pago_no_agrega_el_precio",
])
def test_las_que_no_leen_el_reloj_corren_en_paralelo(ruta: str) -> None:
    assert not _lee_reloj(_funcion(ruta)), ruta


def test_la_marca_se_pone_antes_de_filtrar_con_menos_m() -> None:
    """`-m "not live and not rendimiento"` deja fuera las pruebas de rendimiento y `-m rendimiento` solo toma esas: la
    marca se pone en la colección antes de que pytest filtre."""
    def ids(marca: str) -> set[str]:
        r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                            "-o", "addopts=", "-m", marca, "tests/test_ronda8_gb1.py"],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        return {re.sub(r"\[.*", "", ln) for ln in r.stdout.splitlines() if "::" in ln}
    rapida = "tests/test_ronda8_gb1.py::test_rendimiento_zonas_y_sedes_con_4096_caracteres"
    paralelo, serie = ids("not live and not rendimiento"), ids("rendimiento and not live")
    assert serie == {rapida}, serie
    assert rapida not in paralelo and len(paralelo) >= 10  # funciones de prueba, sin contar sus parámetros


def test_make_test_corre_primero_en_paralelo_y_despues_en_serie() -> None:
    receta = (ROOT / "Makefile").read_text(encoding="utf-8").split("\ntest: $(STAMP)\n", 1)[1].split("\n\n", 1)[0]
    lineas = [ln.strip() for ln in receta.splitlines()]
    assert lineas == ['$(BIN)/python -m pytest -n auto -m "not live and not rendimiento"',
                      '$(BIN)/python -m pytest -m "rendimiento and not live"'], lineas
    assert "pytest-xdist" in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
