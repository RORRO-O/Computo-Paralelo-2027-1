"""Octava ronda, grupo Q1: la lectura de CANTIDADES.

Cierra lo que la ronda 7 tomaba de más o de menos: una interjección seguida de una parte del lote ('Ay, 5 no
encienden') ya no reemplaza la cantidad; 'Una disculpa' no es la cantidad 1; 'Eran 30 y no encienden' corrige en lugar
de registrar la cantidad vieja en silencio; 'Tengo 30 más entre las dos bodegas' vuelve a ser otro lote; 'me falló, 3
no encienden' cuenta los que fallan; 'Tengo 30 y no encienden', 'Son 30 y 5 no encienden' y sus variantes preguntan
cuál vale, como 'Son 30 y no encienden'; 'Suman 30', 'En total suman 30' y 'Entre todas son 30' corrigen; la respuesta
partitiva sin coma ('De estas 40 ONT no encienden 10') se queda con el total; 'NxM' que no multiplica es una
especificación o una medida ('Son 40 de 2x2', '2 cajas de 40x30 cm'); '2U' tras 'de' es la altura en el rack; 'Son 5,
las demás bien' es una parte; '50 de mis ONT no encienden' es el lote también sin modelo; y los mensajes de 4096
caracteres con 'NxM' repetido vuelven a tardar menos de 0.5 s. Cada bloque cita el hallazgo (`_origen`) y trae el caso
original, variantes cercanas y controles, con la KB de fábrica y con la KB llena. Las pruebas de punta a punta usan el
modo sin modelo (KB local) y, donde aplica, un modelo simulado.
"""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from app import messages as msg
from app.knowledge import KnowledgeBase
from app.leads import deterministic_extract, is_correction, validate_llm_extraction
from app.llm import FakeLLM
from app.textnorm import (
    _quantity_scan_cached,
    additive_quantity,
    find_quantity,
    quantity_candidates,
    restated_quantity,
)
from tests.conftest import KB_PATH, agent_turn, filled_kb_data
from tests.test_rendimiento_ronda4 import LIMITE, TOPE, _segundos

WHO = "5215550000801"
_RAW = json.loads(KB_PATH.read_text(encoding="utf-8"))
KB = KnowledgeBase(copy.deepcopy(_RAW), KB_PATH)
KB_FILLED = KnowledgeBase(filled_kb_data(_RAW))
BOTH_KB = pytest.mark.parametrize("kb", [KB, KB_FILLED], ids=["kb_fabrica", "kb_llena"])
KB_MODES = pytest.mark.parametrize("kb", ["fab", "llena"])
LOT_20 = "Quiero cotizar 20 ONT Huawei HG8245H que no encienden"
LOT_20_NO_SYMPTOMS = "Quiero cotizar 20 ONT Huawei HG8245H"
LOT_20_IN_PUEBLA = "Quiero cotizar 20 ONT Huawei HG8245H, estamos en Puebla, Puebla"
ONT_NO_QTY = ["Quiero cotizar", "ONT", "Huawei HG8245H"]
QUOTE_20 = agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                      brand_model="Huawei HG8245H", quantity=20)
QUOTE_NO_QTY = agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                          brand_model="Huawei HG8245H")
DIFFERENT = "Veo un dato distinto"


# ----------------------------------------------------------------------------------------------- utilidades
def scripted(*turns: Any) -> FakeLLM:
    """Modelo simulado que responde los turnos en orden y después repite el último."""
    it = itertools.chain(turns, itertools.repeat(turns[-1]))
    return FakeLLM(lambda system, user, schema: next(it))


def data_turn(**extracted: Any) -> Any:
    return agent_turn("Gracias, lo anoto.", intent="dar_datos", **extracted)


def talk(c: Any, *msgs: str) -> list[Any]:
    return [c.agent.handle_message(WHO, m) for m in msgs]


def leads(c: Any) -> list[dict[str, Any]]:
    return c.db.list_leads()


def slots(c: Any) -> dict[str, Any]:
    return c.db.get_conversation(WHO, "whatsapp").slots


@pytest.fixture
def fresh(make_container: Any, tmp_path: Path) -> Any:
    """Contenedor con su propia base y carpeta de avisos; `kb`: 'fab' (la entregada) o 'llena' (filled_kb_data)."""
    counter = itertools.count()

    def _make(llm: Any = None, kb: str = "fab") -> Any:
        d = tmp_path / f"c{next(counter)}"
        d.mkdir(parents=True)
        kb_path = KB_PATH
        if kb == "llena":
            kb_path = d / "kb.json"
            kb_path.write_text(json.dumps(filled_kb_data(_RAW), ensure_ascii=False), encoding="utf-8")
        return make_container(llm=llm, kb_path=kb_path, db_path=d / "leads.db", notifications_dir=d / "notificaciones")
    return _make


# ------------------------- r7v-cantidad-01: una interjección seguida de una PARTE del lote no reemplaza la cantidad
PARTES_CON_INTERJECCION = [
    "Ay, 5 no encienden", "Uy, 10 tienen la luz roja", "Ah, 2 no encienden", "Oye, 4 se reinician solas",
    "Híjole, 6 no dan señal", "Chale, 3 no encienden", "Ay, unas 5 no encienden", "Chale, como 5 no encienden",
    "Ay, 2 no encienden y el resto parpadea", "Ay, 15 ya no encienden", "Nop, 5 no encienden", "Ay no, 3 ya ni prenden",
    "Este, 5 no encienden", "Sorry, 3 no encienden", "Oye, cinco no encienden",
    "Ah, 5 tienen luz roja, las demás se reinician", "Ay, 5 no encienden, las otras 15 sí",
]  # _origen: r7v-cantidad-01


@pytest.mark.parametrize("texto", PARTES_CON_INTERJECCION)
def test_interjeccion_con_una_parte_no_corrige(texto: str) -> None:
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("texto", [
    # _origen: r7v-cantidad-01 (controles: la interjección con la cifra que cierra su cláusula sí corrige)
    "Ay no, 30", "Ups! 30", "Ay no, como 30", "Ay no, 30. No encienden", "Ay, 30. No encienden", "Ay no, son 30",
    "Chale, son 30", "Ay no, 30 ONTs", "Son 30, ups. No encienden", "Nop, son 30", "Nop, 30", "Ay no, 30 jaja",
])
def test_interjeccion_con_la_cantidad_si_corrige(texto: str) -> None:
    assert restated_quantity(texto) == 30


@KB_MODES
@pytest.mark.parametrize("texto", ["Ay, 5 no encienden", "Uy, 10 tienen la luz roja", "Oye, 4 se reinician solas",
                                   "Chale, como 5 no encienden", "Nop, 5 no encienden", "Este, 5 no encienden"])
def test_interjeccion_con_una_parte_de_punta_a_punta(fresh: Any, kb: str, texto: str) -> None:
    # _origen: r7v-cantidad-01 (antes se registraba la parte como el lote, sin preguntar)
    c = fresh(kb=kb)
    rs = talk(c, LOT_20_NO_SYMPTOMS, texto, "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 20 and DIFFERENT not in rs[1].text


@pytest.mark.parametrize("q_modelo", [5, None])
def test_interjeccion_con_una_parte_con_modelo(fresh: Any, q_modelo: int | None) -> None:
    # _origen: r7v-cantidad-01 (el modelo simulado que extrae la parte tampoco la registra)
    extra = {"quantity": q_modelo} if q_modelo else {}
    c = fresh(scripted(QUOTE_20, data_turn(symptoms="5 no encienden", **extra), data_turn(location="Puebla, Puebla")))
    rs = talk(c, LOT_20_NO_SYMPTOMS, "Ay, 5 no encienden", "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 20


@pytest.mark.parametrize("texto", ["Ay no, son 30. Estamos en Puebla, Puebla", "Ay no, 30. Estamos en Puebla, Puebla"])
def test_interjeccion_con_la_cantidad_de_punta_a_punta(fresh: Any, texto: str) -> None:
    # _origen: r7v-cantidad-01 (control: la corrección con interjección sigue corrigiendo)
    c = fresh()
    r = talk(c, LOT_20, texto)[1]
    assert r.folio and leads(c)[0]["quantity"] == 30


# ---------------------------------------------------- r7v-int-01: 'Una disculpa' no es la cantidad 1
DISCULPAS = [
    "Una disculpa", "Una disculpa!", "Una disculpa.", "una disculpa 🙏", "Uy, una disculpa", "Ah, una disculpa",
    "Ups, una disculpa", "Oye, una disculpa", "Perdón, una disculpa", "Una disculpa amigo", "una disculpa jefe",
    "Una disculpa, ya no", "Una disculpa, se me pasó", "una disculpa, error mío", "Un error mío", "Una perdón",
    "Una, perdón", "una disculpe", "Ya lo resolvimos, una disculpa",
]  # _origen: r7v-int-01


@pytest.mark.parametrize("texto", DISCULPAS)
def test_una_disculpa_no_es_cantidad(texto: str) -> None:
    assert restated_quantity(texto) is None
    assert find_quantity(texto, awaiting=True) is None


def test_disculpa_con_una_parte_no_corrige() -> None:
    # _origen: r7v-int-01 ('Mil disculpas, una no enciende' a media captura cuenta una parte: no corrige el lote; como
    # respuesta a la pregunta de cantidad sí puede ser 1, igual que '200 que no encienden')
    assert restated_quantity("Mil disculpas, una no enciende") is None


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r7v-int-01 (controles: la disculpa con la cifra corrige; 'solo una' sigue siendo 1)
    ("Una disculpa, son 30", 30), ("Mil disculpas, son 30", 30), ("Perdón, solo una", 1), ("Perdón, una", 1),
])
def test_una_disculpa_controles(texto: str, esperado: int) -> None:
    assert restated_quantity(texto) == esperado


@KB_MODES
@pytest.mark.parametrize("primero,texto", [(LOT_20_NO_SYMPTOMS, "Una disculpa, no encienden"),
                                           (LOT_20, "Una disculpa"), (LOT_20, "Una disculpa, no había visto el mensaje")])
def test_una_disculpa_de_punta_a_punta(fresh: Any, kb: str, primero: str, texto: str) -> None:
    # _origen: r7v-int-01 (antes se registraba la cantidad 1)
    c = fresh(kb=kb)
    rs = talk(c, primero, texto, "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 20


def test_una_disculpa_con_modelo(fresh: Any) -> None:
    # _origen: r7v-int-01 (el modelo simulado que extrae quantity=1 tampoco cambia el lote)
    c = fresh(scripted(QUOTE_20, data_turn(quantity=1, symptoms="no encienden"), data_turn(location="Puebla, Puebla")))
    rs = talk(c, LOT_20_NO_SYMPTOMS, "Una disculpa, no encienden", "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 20


@pytest.mark.parametrize("texto", ["Una disculpa, gracias", "Una disculpa"])
def test_una_disculpa_con_la_solicitud_registrada(fresh: Any, texto: str) -> None:
    # _origen: r7v-int-01 (antes respondía 'desde aquí no puedo modificarla', como si cambiara la cantidad)
    c = fresh()
    rs = talk(c, "Quiero cotizar 20 ONT Huawei HG8245H que no encienden, en Puebla, Puebla", texto)
    assert rs[0].folio and "no puedo modificarla" not in rs[1].text and leads(c)[0]["quantity"] == 20


# ------------------------------------- r7v-q2-sint-01: 'Eran 30 y no encienden' corrige; no se registra 200 en silencio
ERAN = ["Eran 30 y no encienden", "Eran 30, no encienden", "Eran 30. No encienden", "Eran 30 y no prenden",
        "Son 30 en realidad y no encienden"]  # _origen: r7v-q2-sint-01


@pytest.mark.parametrize("texto", ERAN)
def test_eran_n_con_la_falla_corrige(texto: str) -> None:
    assert restated_quantity(texto) == 30


@pytest.mark.parametrize("texto", ["Eran 3 que no encienden", "Eran las 5. No encienden"])
def test_eran_n_controles(texto: str) -> None:
    # _origen: r7v-q2-sint-01 (controles: 'Eran 3 que…' cuenta una parte; 'las 5' es una hora)
    assert restated_quantity(texto) is None


@KB_MODES
@pytest.mark.parametrize("texto", ERAN)
def test_eran_n_con_la_falla_de_punta_a_punta(fresh: Any, kb: str, texto: str) -> None:
    # _origen: r7v-q2-sint-01 (antes se registraba 200 y el 30 se perdía)
    c = fresh(kb=kb)
    r = talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla, Puebla", texto)[1]
    assert r.folio and leads(c)[0]["quantity"] == 30 and "no" in leads(c)[0]["symptoms"].lower()


def test_eran_n_con_la_falla_con_modelo(fresh: Any) -> None:
    # _origen: r7v-q2-sint-01 (con el modelo simulado que extrae 30)
    first = agent_turn("Con gusto.", intent="cotizar", wants_quote=True, equipment_type="ONT",
                       brand_model="Huawei HG8245H", quantity=200, location="Puebla, Puebla")
    c = fresh(scripted(first, data_turn(quantity=30, symptoms="no encienden")))
    r = talk(c, "Quiero cotizar 200 ONTs Huawei HG8245H, estamos en Puebla, Puebla", "Eran 30 y no encienden")[1]
    assert r.folio and leads(c)[0]["quantity"] == 30


# ---------------------------------- r7v-cantidad-02: 'Tengo 30 más entre las dos bodegas' es otro lote, no la falla
OTRO_LOTE_REPARTIDO = ["Tengo 30 más entre las dos bodegas", "Ah, y entre las dos sucursales tengo otras 30",
                       "Tengo 30 más entre los dos almacenes", "También tengo 30 más, repartidas entre las dos sucursales",
                       "Tengo otras 30 entre las dos bodegas", "Tengo 30 más entre ambas sucursales"]  # _origen: r7v-cantidad-02


@pytest.mark.parametrize("texto", OTRO_LOTE_REPARTIDO)
def test_otro_lote_repartido_suma(texto: str) -> None:
    assert additive_quantity(texto) == 30


@pytest.mark.parametrize("texto", [
    # _origen: r7v-cantidad-02 (controles de la ronda 7: el total repartido o declarado no es otro lote)
    "Son 40 entre las dos sucursales", "Son 20 entre ambas sucursales", "Perdón, en total suman 30",
    "entre todas son 30", "Además son 30, no 20", "2 cajas con 100 entre las dos", "Tengo 30 más en total",
])
def test_otro_lote_repartido_controles(texto: str) -> None:
    assert additive_quantity(texto) is None


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", OTRO_LOTE_REPARTIDO[:4])
def test_otro_lote_repartido_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: r7v-cantidad-02 (antes se guardaba la frase como falla y se registraba el lead sin la oferta)
    llm = None if modo == "local" else scripted(QUOTE_20, data_turn(symptoms=texto), data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, LOT_20_NO_SYMPTOMS, texto, "Puebla, Puebla")
    assert msg.extra_lot_later(["ONT"]) in rs[1].text
    assert not leads(c) and not slots(c).get("symptoms") and slots(c).get("quantity") == 20


# --------------------------------- r7v-cantidad-03: 'me falló, 3 no encienden' cuenta los que fallan, no corrige
@pytest.mark.parametrize("texto", ["La ONT me falló, 3 no encienden", "Me falló, 3 no encienden",
                                   "Pues me falló, 3 ya no prenden", "Esta semana me falló, 5 se reiniciaron"])
def test_me_fallo_con_una_parte_no_corrige(texto: str) -> None:
    # _origen: r7v-cantidad-03
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("texto", ["Me falló, son 30", "Me falló, son 30. No encienden", "Me falló la cuenta, 30",
                                   "Me falló el conteo, son 30"])
def test_me_fallo_con_la_cantidad_corrige(texto: str) -> None:
    # _origen: r7v-cantidad-03 (controles de la ronda 7: 'me falló' con el recuento sí corrige)
    assert restated_quantity(texto) == 30


@KB_MODES
@pytest.mark.parametrize("texto,falla", [("La ONT me falló, 3 no encienden", "3 no encienden"),
                                         ("Me falló, 3 no encienden", "3 no encienden"),
                                         ("Pues me falló, 3 ya no prenden", "3 ya no prenden")])
def test_me_fallo_con_una_parte_de_punta_a_punta(fresh: Any, kb: str, texto: str, falla: str) -> None:
    # _origen: r7v-cantidad-03 (antes la cantidad pasaba a 3 y la falla quedaba mutilada)
    c = fresh(kb=kb)
    rs = talk(c, LOT_20_NO_SYMPTOMS, texto, "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 20 and falla in leads(c)[0]["symptoms"]


# ------------------ r7v-cantidad-04: las variantes de 'Son 30 y no encienden' también preguntan cuál cantidad vale
LOTE_Y_FALLA = [("Tengo 30 y no encienden", "no encienden"), ("Tenemos 30 y no encienden", "no encienden"),
                ("Ya son 30 y no encienden", "no encienden"), ("Son 30 pero no encienden", "no encienden"),
                ("Son 30 y 5 no encienden", "5 no encienden"), ("Son 30 y no encienden 5", "no encienden 5"),
                ("Son 30 y 10 tienen luz roja", "10 tienen luz roja"), ("son 30, 5 no encienden", "5 no encienden"),
                ("Son 30. 5 no encienden", "5 no encienden")]  # _origen: r7v-cantidad-04


@BOTH_KB
@pytest.mark.parametrize("texto,falla", LOTE_Y_FALLA)
def test_lote_y_falla_extrae_la_cantidad(kb: KnowledgeBase, texto: str, falla: str) -> None:
    assert deterministic_extract(texto, kb, "symptoms", known={"quantity": 20}) == {"quantity": 30, "symptoms": falla}


@BOTH_KB
@pytest.mark.parametrize("texto", [
    # _origen: r7v-cantidad-04 (controles: una parte con su propio verbo, una cifra mayor después o el resto del lote)
    "Tengo 3 que no encienden", "Son 30. Tengo 10 que no encienden", "Son 3 y 30 no encienden",
    "Tengo 30 y 40 no encienden", "Son 5, las demás bien. No encienden",
])
def test_lote_y_falla_controles(kb: KnowledgeBase, texto: str) -> None:
    assert "quantity" not in deterministic_extract(texto, kb, "symptoms", known={"quantity": 20})


@pytest.mark.parametrize("texto", [t for t, _ in LOTE_Y_FALLA])
def test_lote_y_falla_pregunta_cual_vale(fresh: Any, texto: str) -> None:
    # _origen: r7v-cantidad-04 (con la ubicación ya capturada, antes se registraba 20 en el acto sin preguntar)
    c = fresh()
    r = talk(c, LOT_20_IN_PUEBLA, texto)[1]
    assert DIFFERENT in r.text and "«30»" in r.text and not leads(c) and slots(c).get("quantity") == 20


@pytest.mark.parametrize("texto", ["Tengo 30 y no encienden", "Son 30 y 5 no encienden", "Son 30. 5 no encienden"])
def test_lote_y_falla_pregunta_cual_vale_kb_llena(fresh: Any, texto: str) -> None:
    # _origen: r7v-cantidad-04 (con la KB llena, falta la ubicación)
    c = fresh(kb="llena")
    r = talk(c, LOT_20_NO_SYMPTOMS, texto)[1]
    assert DIFFERENT in r.text and slots(c).get("quantity") == 20 and slots(c).get("symptoms")


# ------------------- r7v-cantidad-06 y r7v-readme-01: 'Suman 30', 'En total suman 30' y 'Entre todas son 30' corrigen
SUMAS = ["Suman 30", "suman 30", "En total suman 30", "en total suman 30", "Entre todas son 30", "entre todas son 30",
         "Entre todas suman 30", "Suman 30. No encienden"]  # _origen: r7v-cantidad-06, r7v-readme-01


@pytest.mark.parametrize("texto", SUMAS)
def test_suma_declarada_corrige(texto: str) -> None:
    assert restated_quantity(texto) == 30 and additive_quantity(texto) is None


@pytest.mark.parametrize("texto", ["Son 30 en total", "Son 30 ONTs", "Tengo 30 más", "Súmale 30"])
def test_suma_declarada_controles(texto: str) -> None:
    # _origen: r7v-cantidad-06 (controles: 'Son 30 en total' sigue pidiendo confirmar; 'súmale 30' suma otro lote)
    assert restated_quantity(texto) is None


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto", SUMAS[:1] + SUMAS[2:3] + SUMAS[4:5])
def test_suma_declarada_de_punta_a_punta(fresh: Any, modo: str, texto: str) -> None:
    # _origen: r7v-readme-01 (antes decía 'No identifiqué' y registraba 20)
    llm = None if modo == "local" else scripted(QUOTE_20, data_turn(quantity=30), data_turn(symptoms="no encienden"),
                                                 data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, LOT_20_NO_SYMPTOMS, texto, "no encienden", "Puebla, Puebla")
    assert rs[3].folio and leads(c)[0]["quantity"] == 30


@KB_MODES
def test_suma_declarada_con_la_falla_de_punta_a_punta(fresh: Any, kb: str) -> None:
    # _origen: r7v-cantidad-06 ('Suman 30. No encienden': corrige y guarda la falla)
    c = fresh(kb=kb)
    rs = talk(c, LOT_20_NO_SYMPTOMS, "Suman 30. No encienden", "Puebla, Puebla")
    assert rs[1].folio is None and rs[2].folio and leads(c)[0]["quantity"] == 30
    assert leads(c)[0]["symptoms"] == "No encienden"


# ------------------- r7v-cantidad-07: la respuesta partitiva SIN coma ('De estas 40 ONT no encienden 10') es el total
PARTITIVAS_SIN_COMA = [("De estas 40 ONT no encienden 10", 40, 10), ("De estas 40 no encienden 10", 40, 10),
                       ("De estas 40 ONT ya no prenden 10", 40, 10), ("De estas 40 ONT fallan 10", 40, 10),
                       ("De estos 30 decos no dan imagen 5", 30, 5), ("De estas 40 ONT, no encienden 10", 40, 10),
                       ("De estas 40, no encienden 10", 40, 10)]  # _origen: r7v-cantidad-07


@pytest.mark.parametrize("texto,total,parte", PARTITIVAS_SIN_COMA)
def test_partitiva_sin_coma_es_el_total(texto: str, total: int, parte: int) -> None:
    assert find_quantity(texto, awaiting=True) == total
    assert quantity_candidates(texto) == {total}
    assert validate_llm_extraction({"quantity": total}, texto) == {"quantity": total}
    assert validate_llm_extraction({"quantity": parte}, texto) == {}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r7v-cantidad-07 (controles: la cifra mayor después no es una parte; sin demostrativo pegado sigue
    # siendo la parte; la forma con coma de la ronda 7 se conserva)
    ("De estas 4 ONT no encienden 10", [10]), ("Son 40, de esas 4 ONTs no encienden", [40]),
    ("De estas 40 ONT, 10 no encienden", [40]), ("De estas 40 ONT no encienden", []),
])
def test_partitiva_sin_coma_controles(texto: str, esperado: list[int]) -> None:
    assert sorted(quantity_candidates(texto)) == esperado


@pytest.mark.parametrize("modo", ["local", "modelo"])
@pytest.mark.parametrize("texto,total,parte", PARTITIVAS_SIN_COMA[:4])
def test_partitiva_sin_coma_de_punta_a_punta(fresh: Any, modo: str, texto: str, total: int, parte: int) -> None:
    # _origen: r7v-cantidad-07 (antes se registraba la parte, 10, como el lote; el modelo simulado extrae la parte)
    llm = None if modo == "local" else scripted(QUOTE_NO_QTY, data_turn(quantity=parte, symptoms="no encienden"),
                                                 data_turn(location="Puebla, Puebla"))
    c = fresh(llm)
    rs = talk(c, "Quiero cotizar ONTs Huawei HG8245H", texto, "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == total


# -------------------------- r7v-cantidad-08: mensajes de 4096 caracteres con 'NxM' repetido en menos de 0.5 s
@pytest.mark.parametrize("unidad", ["2x2 y ", "2x2 ", "1x8 ", "1x1 ", "3*50 ", "3x50 ", "3 x 50 "])
@pytest.mark.parametrize("primero", [LOT_20_NO_SYMPTOMS, LOT_20])
def test_nxm_repetido_no_es_lento(fresh: Any, unidad: str, primero: str) -> None:
    # _origen: r7v-cantidad-08 (antes de 0.5 a 0.77 s por turno; la mejor de tres corridas, cada una con la caché vacía)
    texto = (unidad * (TOPE // len(unidad) + 1))[:TOPE]
    tiempos = []
    for _ in range(3):
        c = fresh()
        talk(c, primero)
        _quantity_scan_cached.cache_clear()
        tiempos.append(_segundos(c.agent.handle_message, WHO, texto))
    assert min(tiempos) < LIMITE


@pytest.mark.parametrize("unidad", ["2x2 ", "1x8 ", "3x50 ", "2x2 y "])
def test_nxm_repetido_no_es_cantidad(unidad: str) -> None:
    # _origen: r7v-cantidad-08 (más de tres 'NxM' son una lista de especificaciones: ninguno es la cantidad)
    texto = (unidad * (TOPE // len(unidad) + 1))[:TOPE]
    assert quantity_candidates(texto) == set() and find_quantity(texto, awaiting=True) is None


# ------------------ r7v-cantidad-09 y r7v-cantidad-10: 'NxM' que no multiplica es una especificación o una medida
ESPECIFICACIONES = ["Son 40 de 2x2", "Son 40 2x2", "40, MIMO 2x2", "Son 40, doble banda 2x2", "40, son 2x2",
                    "Son 40 de las 4x4"]  # _origen: r7v-cantidad-09


@pytest.mark.parametrize("texto", ESPECIFICACIONES)
def test_especificacion_nxm_no_tapa_la_cantidad(texto: str) -> None:
    assert find_quantity(texto, awaiting=True) == 40 and quantity_candidates(texto) == {40}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r7v-cantidad-10 (medidas: ni el producto ni los factores son la cantidad)
    ("Son 2 cajas de 40x30 cm", 2), ("2 cajas de 40x30", 2), ("Son 2 cajas de 40 x 30 cm", 2),
    ("Tengo 3 cajas de 50x40x30 cm", 3),
])
def test_medidas_nxm_no_son_cantidad(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado and quantity_candidates(texto) == {esperado}


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r7v-cantidad-09 y r7v-cantidad-10 (controles de la ronda 7: 'N x M' con la unidad o como respuesta sola
    # multiplica; 'Son 2x2' sigue dando 4, como dice el README)
    ("3x50", 150), ("son como 3x50", 150), ("3 x 50 equipos", 150), ("3x50 ONTs", 150), ("3*50", 150),
    ("Son 3*50 ONTs", 150), ("3 cajas x 50", 150), ("3 cajas de 50", 150), ("Son 2x2", 4), ("40 ONT 2x2 MIMO", 40),
])
def test_nxm_controles(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@KB_MODES
@pytest.mark.parametrize("texto", ESPECIFICACIONES[:4])
def test_especificacion_nxm_de_punta_a_punta(fresh: Any, kb: str, texto: str) -> None:
    # _origen: r7v-cantidad-09 (antes 'No identifiqué…' y volvía a pedir la cantidad)
    c = fresh(kb=kb)
    r = talk(c, *ONT_NO_QTY, texto)[-1]
    assert slots(c).get("quantity") == 40 and DIFFERENT not in r.text and "No identifiqué" not in r.text


def test_especificacion_nxm_con_modelo(fresh: Any) -> None:
    # _origen: r7v-cantidad-09 (el modelo simulado que extrae 40)
    c = fresh(scripted(QUOTE_NO_QTY, data_turn(quantity=40)))
    talk(c, "Quiero cotizar ONTs Huawei HG8245H", "Son 40 de 2x2")
    assert slots(c).get("quantity") == 40


@pytest.mark.parametrize("texto", ["Son 2 cajas de 40x30 cm", "2 cajas de 40x30"])
def test_medidas_nxm_de_punta_a_punta(fresh: Any, texto: str) -> None:
    # _origen: r7v-cantidad-10 (antes se guardaba 80 sin aviso)
    c = fresh()
    talk(c, *ONT_NO_QTY, texto)
    assert slots(c).get("quantity") != 80


# ----------------------------------------------- r7v-cantidad-11: '2U' tras 'de' es la altura en el rack
@pytest.mark.parametrize("texto", ["Una de 2U", "Es una de 2U", "Son de 2U"])
def test_altura_en_rack_no_es_cantidad(texto: str) -> None:
    # _origen: r7v-cantidad-11
    assert find_quantity(texto, awaiting=True) != 2


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r7v-cantidad-11 (controles de la ronda 7: '40u' son 40 unidades; 'un lote de 40u' también)
    ("40u", 40), ("son 40u", 40), ("un lote de 40u", 40), ("Tengo una OLT de 2U", 1),
])
def test_altura_en_rack_controles(texto: str, esperado: int) -> None:
    assert find_quantity(texto, awaiting=True) == esperado


@KB_MODES
@pytest.mark.parametrize("tipo,modelo,texto", [("OLT", "Huawei MA5608T", "Una de 2U"),
                                               ("OLT", "Huawei MA5608T", "Es una de 2U"),
                                               ("ONT", "Huawei HG8245H", "Son de 2U")])
def test_altura_en_rack_de_punta_a_punta(fresh: Any, kb: str, tipo: str, modelo: str, texto: str) -> None:
    # _origen: r7v-cantidad-11 (antes se guardaba 2)
    c = fresh(kb=kb)
    talk(c, "Quiero cotizar", tipo, modelo, texto)
    assert slots(c).get("quantity") != 2


# ------------------------------------- r7v-cantidad-12: 'Son 5, las demás bien' es una parte, no otra cantidad
@BOTH_KB
@pytest.mark.parametrize("texto", ["Son 5, las demás bien. No encienden", "Son 5, las demás bien",
                                   "Son 5, el resto bien. No encienden", "Son 5, los demás funcionan. No encienden"])
def test_resto_del_lote_no_es_otra_cantidad(kb: KnowledgeBase, texto: str) -> None:
    # _origen: r7v-cantidad-12
    assert "quantity" not in deterministic_extract(texto, kb, "symptoms", known={"quantity": 20})


@pytest.mark.parametrize("texto", ["Son 5, las demás bien. No encienden", "Son 5, las demás bien"])
def test_resto_del_lote_de_punta_a_punta(fresh: Any, texto: str) -> None:
    # _origen: r7v-cantidad-12 (antes avisaba 'Veo un dato distinto… corrijo, 5 equipos')
    c = fresh()
    r = talk(c, LOT_20_NO_SYMPTOMS, texto)[1]
    assert DIFFERENT not in r.text and slots(c).get("quantity") == 20


def test_resto_del_lote_control(fresh: Any) -> None:
    # _origen: r7v-cantidad-12 (control de la ronda 7: sin el resto del lote, 'Son 30. No encienden' pregunta)
    c = fresh()
    r = talk(c, LOT_20_NO_SYMPTOMS, "Son 30. No encienden")[1]
    assert DIFFERENT in r.text


# ------------------- r7v-cantidad-13 y r7v-readme-09: '50 de mis ONT no encienden' es el lote, también sin modelo
FLOTA = [("50 de mis ONT no encienden", 50), ("Hola, 50 de mis ONT no encienden", 50),
         ("Buenas, 300 de nuestros decos ya no dan imagen", 300), ("Buen día, 200 de nuestras ONT Huawei no encienden", 200),
         ("Tenemos un problema: 120 de los decos que instalamos no dan imagen", 120)]  # _origen: r7v-cantidad-13


@pytest.mark.parametrize("texto,esperado", FLOTA)
def test_flota_es_el_lote_sin_modelo(texto: str, esperado: int) -> None:
    assert find_quantity(texto) == esperado and find_quantity(texto, awaiting=True) == esperado


@pytest.mark.parametrize("texto,esperado", [
    # _origen: r7v-cantidad-13 (controles de la ronda 7: con el total de la flota, la parte no es el lote)
    ("Tengo 200 ONT, 50 de mis ONT no encienden", 200), ("4 de las ONTs tienen luz roja", None),
    ("5 de las 20 no encienden", None), ("200 de las ONTs", None),
])
def test_flota_controles(texto: str, esperado: int | None) -> None:
    assert find_quantity(texto) == esperado


@KB_MODES
def test_flota_como_respuesta_de_punta_a_punta(fresh: Any, kb: str) -> None:
    # _origen: r7v-readme-09 (antes guardaba la falla y volvía a pedir la cantidad)
    c = fresh(kb=kb)
    rs = talk(c, "Quiero cotizar ONTs Huawei HG8245H", "50 de mis ONT no encienden", "Puebla, Puebla")
    assert rs[2].folio and leads(c)[0]["quantity"] == 50 and leads(c)[0]["symptoms"] == "no encienden"


@KB_MODES
def test_flota_en_el_primer_mensaje_de_punta_a_punta(fresh: Any, kb: str) -> None:
    # _origen: r7v-cantidad-13
    c = fresh(kb=kb)
    r = talk(c, "Buen día, 200 de nuestras ONT Huawei HG8245H no encienden, estamos en Puebla, Puebla")[0]
    assert r.folio and leads(c)[0]["quantity"] == 200


# ------------------------------------------------------- caché del escaneo: la clave es el texto y es inmutable
def test_cache_del_escaneo_sigue_siendo_correcta() -> None:
    # Ronda 8: los factores de 'NxM' se descartan DENTRO de la función cacheada; el resultado sigue siendo una tupla
    _quantity_scan_cached.cache_clear()
    primero = _quantity_scan_cached("Son 40 de 2x2")
    assert isinstance(primero[2], tuple) and [p[2] for p in primero[2]] == [40]
    assert find_quantity("Son 40 de 2x2", awaiting=True) == 40
    assert _quantity_scan_cached("Son 40 de 2x2") is primero  # misma entrada, mismo resultado (de la caché)
    assert find_quantity("3x50", awaiting=True) == 150 and find_quantity("Son 40 de 2x2", awaiting=True) == 40
    assert is_correction("Una disculpa") is False
