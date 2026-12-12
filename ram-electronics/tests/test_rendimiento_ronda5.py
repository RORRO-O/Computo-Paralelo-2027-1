"""Ronda 5, rendimiento: tres casos que el barrido de la ronda 4 no veía, y un barrido más amplio.

- `_KEEP_VALUE_RE` (calificador): 'Así está bien.' repetido se leía de dos maneras ('así está bien' o 'así está' +
  'bien'). Con 341 caracteres el turno tardaba 1.6 s y con 1000 no terminaba. El barrido de la ronda 4 no revisaba
  las regex de `app.agents.whatsapp_qualifier`.
- `_BARE_YES_RE` (guardarraíl): 'claro' estaba en las palabras de afirmación y en las de relleno. 'Claro '×24 en la
  respuesta del modelo tardaba 3 s. El barrido no lo veía porque solo prueba las alternativas del primer nivel del
  cuerpo de un bucle, y aquí están dentro de otro grupo.
- `_allowed_for` (guardarraíl): se recalculaba por cada plazo o monto de la oración (costo cúbico). Si el modelo
  contesta 'Sí, claro.' a una pregunta de 2000 caracteres sobre la garantía, el turno tardaba 4 s, y con 4096
  caracteres, 35 s.

El barrido de esta ronda recorre todos los módulos con regex de módulo. En cada bucle prueba cada hoja de las
alternancias anidadas en su cuerpo, no solo las del primer nivel."""
from __future__ import annotations

import json
import random
import re
import signal
from pathlib import Path
from typing import Any

import pytest

from app import guardrails as G
from app import knowledge as K
from app import leads as L
from app import messages as M
from app import notifications as N
from app import textnorm as T
from app.agents import script_generator as S
from app.agents import whatsapp_qualifier as Q
from app.integrations import whatsapp_client as W
from app.knowledge import KnowledgeBase
from app.routers import landing as LP
from tests.conftest import agent_turn, filled_kb_data, fixed_llm
from tests.test_rendimiento_ronda4 import (LIMITE, START, TOPE, WHO, _arbol, _operaciones, _regex_de_modulo,
                                           _segundos, _usar)


# ------------------------------------------------------------------------------------- casos de esta ronda
def _como_lo_lee_el_calificador(texto: str) -> str:
    """El preprocesado de QualifierAgent antes de _KEEP_VALUE_RE.match."""
    return re.sub(r"[*_\"'«»¡¿?]", " ", T.norm(texto)).strip()


@pytest.mark.parametrize("unidad", ["Así está bien. ", "así está bien ", "Así está, bien. ", "Está bien, gracias. ",
                                    "muy bien ", "ok ", "okok "])
def test_mantener_el_valor_con_la_frase_repetida(unidad: str) -> None:
    texto = _como_lo_lee_el_calificador(unidad * ((TOPE - 12) // len(unidad)))
    assert _segundos(Q._KEEP_VALUE_RE.match, texto + " pero son 40") < LIMITE
    assert _segundos(Q._KEEP_VALUE_RE.match, texto) < LIMITE


@pytest.mark.parametrize("texto,mantiene", [
    ("Así está bien", True), ("así está bien, gracias", True), ("Así está. Bien", True), ("ok, así está bien!", True),
    ("Sí, así déjalo", True), ("muy bien", True), ("okok", True), ("Así está bien, pero son 40", False),
    ("así", False), ("está", False), ("Así está bien. " * 30 + "pero son 40", False),
])
def test_mantener_el_valor_reconoce_lo_mismo(texto: str, mantiene: bool) -> None:
    assert bool(Q._KEEP_VALUE_RE.match(_como_lo_lee_el_calificador(texto))) is mantiene


def test_mantener_el_valor_en_el_flujo(make_container: Any) -> None:
    # El caso del reporte: con el lote a medio capturar, 'Así está bien. '×k + 'pero son 40' congelaba el proceso.
    c = make_container(rate_limit_messages=100)
    c.agent.handle_message(WHO, START)
    for k in (22, 60, 130):
        assert _segundos(c.agent.handle_message, WHO, "Así está bien. " * k + "pero son 40") < 1.0, k


@pytest.mark.parametrize("unidad", ["Claro ", "claro, ", "Sí claro ", "Claro que sí ", "sí, sí, ", "Claro, claro! "])
def test_afirmacion_breve_repetida(kb: KnowledgeBase, unidad: str) -> None:
    guard = G.OutputGuardrail(kb)
    texto = unidad * ((TOPE - 40) // len(unidad)) + "que sí lo reparamos"
    assert _segundos(G._BARE_YES_RE.match, G.guard_text(texto)) < LIMITE
    assert _segundos(guard.check, texto) < LIMITE


def test_claro_no_es_relleno_y_afirmacion_a_la_vez() -> None:
    # Una palabra en las dos listas da dos lecturas por palabra en el segundo bucle de _BARE_YES_RE.
    assert G._YES_WORD.startswith("(?:") and G._YES_FILLER.startswith("(?:")
    assert not set(G._YES_WORD[3:-1].split("|")) & set(G._YES_FILLER[3:-1].split("|"))


@pytest.mark.parametrize("texto,afirma", [
    ("Sí, claro.", True), ("Claro que sí.", True), ("Claro, claro.", True), ("Sí, claro que sí, con gusto.", True),
    ("Por supuesto que sí", True), ("Claro, lo reparamos en 3 días.", False), ("Claro " * 30 + ".", True),
])
def test_afirmacion_breve_reconoce_lo_mismo(texto: str, afirma: bool) -> None:
    assert bool(G._BARE_YES_RE.match(G.guard_text(texto))) is afirma


@pytest.fixture
def kb_llena(kb_raw: dict[str, Any], tmp_path: Path) -> Path:
    path = tmp_path / "kb_llena.json"
    path.write_text(json.dumps(filled_kb_data(kb_raw), ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize("unidad", ["La garantía de 3 meses ", "garantía de 3 meses, ", "el diagnóstico en 1 día "])
def test_cifras_repetidas_en_la_pregunta(kb_llena: Path, unidad: str) -> None:
    guard = G.OutputGuardrail(KnowledgeBase.load(kb_llena))
    pregunta = "¿" + unidad * ((TOPE - 2) // len(unidad)) + "?"
    assert _segundos(guard.check, "Sí, claro.", pregunta) < LIMITE
    assert _segundos(guard.check, pregunta[1:-1]) < LIMITE


def test_si_claro_a_una_pregunta_larga_en_el_flujo(make_container: Any, kb_llena: Path) -> None:
    llm = fixed_llm(agent_turn("Sí, claro.", intent="pregunta_garantia"))
    c = make_container(llm=llm, kb_path=kb_llena, rate_limit_messages=100, max_inbound_chars=TOPE)
    c.agent.handle_message(WHO, "Hola, buenas tardes")
    pregunta = "¿" + "La garantía de 3 meses " * ((TOPE - 2) // 23) + "?"
    assert _segundos(c.agent.handle_message, WHO, pregunta) < 1.0


def test_la_memoria_de_cifras_no_cambia_el_resultado(kb_llena: Path) -> None:
    # Sin check() de por medio (_ALLOWED_CACHE vacía) se calcula igual; dentro, cada clave se calcula una vez.
    guard = G.OutputGuardrail(KnowledgeBase.load(kb_llena))
    oracion = "la garantia de 3 meses y la garantia de 3 meses"
    assert guard._allowed_for("months", oracion, "") == guard._allowed_for_uncached("months", oracion, "")
    llamadas: list[tuple[str, str, str]] = []
    original = guard._allowed_for_uncached

    def contar(unit: str, sentence: str, ctx: str) -> set[int]:
        llamadas.append((unit, sentence, ctx))
        return original(unit, sentence, ctx)

    guard._allowed_for_uncached = contar  # type: ignore[method-assign]
    r = guard.check("La garantía es de 3 meses, 3 meses, 3 meses y 3 meses.")
    assert r.ok
    assert len(llamadas) == len(set(llamadas))
    assert G._ALLOWED_CACHE.get() is None  # check() deja la memoria como estaba


# ------------------------------------------------------------------------------------- barrido más amplio
_MODULOS = (L, T, G, Q, K, M, N, S, W, LP)


def _muestras_hojas(pattern: re.Pattern[str]) -> list[str]:
    """Como _muestras de la ronda 4, pero en cada bucle prueba cada hoja de las alternancias de su cuerpo, a cualquier
    profundidad: '(?:[\\s,]++(?:{RELLENO}|{SI})\\b)*' prueba 'claro' aunque esté dos grupos más adentro."""
    C, P = _arbol()
    rnd = random.Random(len(pattern.pattern) + 5)
    repeats = (C.MAX_REPEAT, C.MIN_REPEAT, C.POSSESSIVE_REPEAT)
    cat = {C.CATEGORY_SPACE: " ", C.CATEGORY_DIGIT: "1", C.CATEGORY_WORD: "a", C.CATEGORY_NOT_SPACE: "a",
           C.CATEGORY_NOT_DIGIT: "a", C.CATEGORY_NOT_WORD: " "}

    def one(op: Any, av: Any) -> str:
        if op == C.LITERAL:
            return chr(av)
        if op == C.NOT_LITERAL:
            return "b" if av == ord("a") else "a"
        if op == C.ANY:
            return "a"
        if op == C.IN:
            opts = [chr(a) if o == C.LITERAL else chr(a[0]) if o == C.RANGE else cat.get(a, "a")
                    for o, a in av if o in (C.LITERAL, C.RANGE, C.CATEGORY)]
            return "§" if any(o == C.NEGATE for o, _ in av) else (rnd.choice(opts) if opts else "a")
        if op == C.BRANCH:
            return seq(rnd.choice(av[1]))
        if op == C.SUBPATTERN:
            return seq(av[-1])
        if op == C.ATOMIC_GROUP:
            return seq(av)
        if op in repeats:
            lo, hi, sub = av
            n = max(lo, 1) if rnd.random() < 0.85 else lo + rnd.randint(0, 2)
            return "".join(seq(sub) for _ in range(min(n, hi)))
        return cat.get(av, "a") if op == C.CATEGORY else ""

    def seq(items: Any) -> str:
        return "".join(one(op, av) for op, av in items)

    def hojas(items: Any, tope: int = 150) -> list[str]:
        """Una cadena por cada hoja de cada alternancia de `items` (el resto, al azar)."""
        out: list[str] = []
        for i, (op, av) in enumerate(items):
            if op == C.BRANCH:
                inner = [h for alt in av[1] for h in (hojas(alt, tope) or [seq(alt)])]
            elif op == C.SUBPATTERN:
                inner = hojas(av[-1], tope)
            elif op == C.ATOMIC_GROUP:
                inner = hojas(av, tope)
            else:
                continue
            pre, post = seq(items[:i]), seq(items[i + 1:])
            out += [pre + h + post for h in inner[:tope]]
            if len(out) >= tope:
                break
        return out[:tope]

    pairs: dict[tuple[str, str], None] = {}

    def loops(items: Any, pre: str) -> None:
        for op, av in items:
            if op in repeats:
                if av[1] > 1:
                    bodies = set(hojas(av[2])) | {seq(av[2]) for _ in range(2)}
                    bodies |= {re.sub(r"[\W_]+", " ", b) for b in bodies}
                    pairs.update(dict.fromkeys((pre, b) for b in bodies if b.strip()))
                loops(av[2], pre)
            elif op == C.BRANCH:
                for alt in av[1]:
                    loops(alt, pre)
            elif op in (C.SUBPATTERN, C.ATOMIC_GROUP):
                loops(av[-1] if op == C.SUBPATTERN else av, pre)
            pre += one(op, av)

    loops(list(P.parse(pattern.pattern, pattern.flags)), "")
    out = [pre + body * 24 + "§" for pre, body in list(pairs)[:400]]
    return list(dict.fromkeys(re.sub(r"\s+", " ", s[:TOPE]) for s in out))


def test_el_barrido_ve_las_alternativas_anidadas() -> None:
    # Con la _BARE_YES_RE anterior ('claro' en las dos listas), una de las muestras es 'claro' repetido.
    viejo = re.compile(r"^(?:x)\b(?:[\s,]++(?:(?:que|claro)|(?:si|claro))\b)*\s*(?=[.]|$)")
    assert any(" claro claro claro" in s for s in _muestras_hojas(viejo))
    assert any("asi esta bien asi esta bien" in s for s in _muestras_hojas(re.compile(
        r"^(?:(?:si|asi\s+esta(?:\s+bien)?|bien)\b[\s,.!]*+)+$")))


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="usa SIGALRM")
@pytest.mark.parametrize("mod", _MODULOS, ids=[m.__name__ for m in _MODULOS])
def test_barrido_de_regex_con_alternativas_anidadas(mod: Any) -> None:
    lentas = []
    for name, rx in _regex_de_modulo(mod):
        for op in sorted(_operaciones(mod, name)):
            for s in _muestras_hojas(rx):
                try:
                    dt = _segundos(_usar, rx, op, s, corte=2.0)
                except pytest.fail.Exception:
                    dt = 2.0
                if dt > LIMITE:
                    lentas.append(f"{name}.{op}: {dt:.2f} s con {s[:40]!r}…")
                    break
    assert not lentas, "\n".join(lentas)
