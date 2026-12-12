"""Ronda 3, cambios de flujo propuestos por B1: NV3-5 (la corrección de la cantidad llega cuando el bot ya pide otro
dato) y el tiempo de los regex de muletillas y evasivas (un 'jajaja...' largo bloqueaba el proceso)."""
from __future__ import annotations

import time
from typing import Any

import pytest

from app.leads import is_acknowledgment, is_evasive, is_filler

WHO = "5215550000005"
START = "Quiero cotizar ONTs Huawei HG8245H que no encienden"


@pytest.mark.parametrize("correccion", [
    "serían 30", "No, son 30", "no tengo 20, tengo 30", "en vez de 20 son 30", "perdón, son 30 no 20", "Más bien 30",
])
def test_correccion_de_cantidad_mientras_se_pide_la_ubicacion(make_container: Any, correccion: str) -> None:
    c = make_container()
    replies = [c.agent.handle_message(WHO, m) for m in (START, "20", correccion, "Estamos en Puebla")]
    assert "No identifiqué" not in replies[2].text
    leads = c.db.list_leads()
    assert replies[3].folio and len(leads) == 1 and leads[0]["quantity"] == 30


@pytest.mark.parametrize("mensaje", ["Son 30 ONTs", "son 30"])
def test_otra_cantidad_sin_marcador_no_reemplaza(make_container: Any, mensaje: str) -> None:
    # Sin 'no', condicional ni marcador de corrección, el cambio no se aplica solo: 'Son 30 ONTs' pide confirmarlo.
    c = make_container()
    [c.agent.handle_message(WHO, m) for m in (START, "20", mensaje)]
    assert c.db.get_conversation(WHO, "whatsapp").slots["quantity"] == 20


def test_correccion_despues_del_registro_no_se_finge(make_container: Any) -> None:
    c = make_container()
    replies = [c.agent.handle_message(WHO, m) for m in (START, "20", "Estamos en Puebla", "serían 30")]
    assert replies[2].folio and c.db.list_leads()[0]["quantity"] == 20
    assert "no puedo modificarla" in replies[3].text and c.db.list_leads()[0]["quantity"] == 20


@pytest.mark.parametrize("texto", ["ja" * 32 + " no sé el modelo", "m" * 44 + " x", "ok " * 24 + "x", "si si " * 12 + "x",
                                   "a ver " * 24 + "x", "perdón " * 30 + "x"])
def test_muletillas_largas_no_bloquean(texto: str) -> None:
    # Antes, el tiempo crecía exponencialmente con la longitud (segundos con estos textos, minutos con uno un poco más
    # largo) y bloqueaba el proceso que atiende los mensajes.
    t0 = time.perf_counter()
    is_filler(texto), is_evasive(texto), is_acknowledgment(texto)
    assert time.perf_counter() - t0 < 0.5


@pytest.mark.parametrize("texto,filler,evasiva", [
    ("jajaja", True, True), ("Jajajaja ok", True, True), ("jejeje", True, True), ("Mmmm ok", True, True),
    ("ok ok", True, True), ("okok", True, True), ("Perdón la tardanza", True, True), ("no sé", True, True),
    ("Jajaja déjame ver con mi jefe", False, True), ("A ver, déjame revisar con el técnico", False, True),
    ("Claro, deja le pregunto al técnico", False, True), ("Estamos en Puebla", False, False),
    ("Se reinician solas", False, False),
])
def test_muletillas_y_evasivas_se_reconocen(texto: str, filler: bool, evasiva: bool) -> None:
    assert is_filler(texto) is filler and is_evasive(texto) is evasiva
