"""Ronda 4, rendimiento (R-01 a R-07): ningún mensaje de WhatsApp (hasta 4096 caracteres), historial ni campo de la
landing debe congelar el proceso. `re` retiene el GIL, así que una regex lenta detiene a todos los contactos a la vez.

Cada caso patológico (el original del reporte y variantes) debe tardar menos de 0.5 s con 4096 caracteres. Antes de
los cambios, varios tardaban minutos u horas (retroceso exponencial) y otros más de 1 s (costo cuadrático). Para que
una regresión no cuelgue la suite, cada llamada se interrumpe a los 5 s con SIGALRM y la prueba falla en ese momento.
Al final hay un barrido general sobre las regex de módulo de app.leads, app.textnorm y app.guardrails con entradas
patológicas derivadas de su propia estructura."""
from __future__ import annotations

import random
import re
import signal
import time
from pathlib import Path
from typing import Any, Callable

import pytest

from app import guardrails as G
from app import leads as L
from app import textnorm as T
from app.knowledge import KnowledgeBase
from tests.conftest import agent_turn, fixed_llm

LIMITE = 0.5    # segundos por llamada con 4096 caracteres
TOPE = 4096     # máximo de caracteres de un mensaje de WhatsApp
CORTE = 5.0     # a partir de aquí la llamada se interrumpe: la prueba ya falló
RESPUESTA = "Con gusto te ayudo. ¿Cuántos equipos son?"
WHO = "5215550000041"
START = "Quiero cotizar ONTs Huawei HG8245H que no encienden"


class _Lento(Exception):
    pass


def _segundos(fn: Callable[..., Any], *args: Any, corte: float = CORTE) -> float:
    """Segundos que tarda fn(*args). Una regex en retroceso exponencial puede tardar horas: si pasa de `corte`, se
    interrumpe con SIGALRM (el motor de `re` lo permite) y la prueba falla de inmediato."""
    if not hasattr(signal, "setitimer"):  # sin SIGALRM (Windows): solo se mide
        t0 = time.perf_counter()
        fn(*args)
        return time.perf_counter() - t0

    def alarma(*_: Any) -> None:
        raise _Lento()

    anterior = signal.signal(signal.SIGALRM, alarma)
    signal.setitimer(signal.ITIMER_REAL, corte)
    t0 = time.perf_counter()
    try:
        fn(*args)
    except _Lento:
        pytest.fail(f"tardó más de {corte} s (se interrumpió)")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, anterior)
    return time.perf_counter() - t0


def _texto(unidad: str | tuple[str, str, str], total: int = TOPE) -> str:
    """`unidad` repetida hasta `total` caracteres, terminada en ' x' (un final que no completa la regex), o
    (inicio, unidad, final) con la unidad repetida en medio."""
    if isinstance(unidad, tuple):
        inicio, rep, final = unidad
        return inicio + rep * ((total - len(inicio) - len(final)) // len(rep)) + final
    return (unidad * (total // len(unidad) + 1))[:total - 2] + " x"


def _funciones(kb: KnowledgeBase) -> dict[str, Callable[[str], Any]]:
    guard = G.OutputGuardrail(kb)
    lote = {"brand_model": "Huawei HG8245H", "quantity": 30, "location": "Puebla", "symptoms": "no encienden",
            "equipment_type": "ONT"}
    return {
        "is_filler": L.is_filler, "is_evasive": L.is_evasive, "same_place": L.same_place,
        "is_correction": L.is_correction, "confirms_cancel": L.confirms_cancel, "retracts_cancel": L.retracts_cancel,
        "is_change_request": L.is_change_request, "is_question": L.is_question,
        "unknown_model_value": lambda s: L.unknown_model_value(s, "brand_model"),
        "asks_for_human": L.asks_for_human, "declines_human": L.declines_human, "HUMAN_RE": L.HUMAN_RE.search,
        "brand_models_mentioned": lambda s: L.brand_models_mentioned(s, kb), "CANCEL_RE": L.CANCEL_RE.search,
        "describes_lot": lambda s: L.describes_lot(s, kb),
        "deterministic_extract": lambda s: L.deterministic_extract(s, kb, None),
        "validate_llm_extraction": lambda s: L.validate_llm_extraction(dict(lote), s, kb),
        "find_quantity": T.find_quantity, "quantity_candidates": T.quantity_candidates,
        "restated_quantity": T.restated_quantity, "find_location": T.find_location,
        "guard(respuesta)": lambda s: guard.check(s),
        "guard(mensaje)": lambda s: guard.check(RESPUESTA, context_text=s),
        "guard(historial)": lambda s: guard.check(RESPUESTA, "hola", s),
    }


_CASOS: list[tuple[str, str, Any]] = [
    # R-01/R-03: frases de relleno que se leían de dos maneras ('perdón' + 'por la tardanza', 'ahorita' + 'estoy…')
    ("R-01", "is_filler", "Perdón por la tardanza "),
    ("R-01", "is_filler", "ahorita estoy manejando "),
    ("R-01", "is_filler", "perdón por la demora, "),
    ("R-01", "is_filler", "disculpa por el retraso "),
    ("R-01", "is_evasive", "Perdón por la tardanza "),
    ("R-03", "is_evasive", "ahorita estoy manejando "),
    ("R-03", "is_evasive", "ahorita andamos en la calle, "),
    ("R-03", "is_evasive", "todavía estoy viendo "),
    ("R-03", "is_evasive", "ahorita estamos ocupadas "),
    # R-02: separadores ambiguos dentro de un bucle (\s*,?\s*, \s*[,.!]*\s*) y 'mmm+'
    ("R-02", "same_place", "si "), ("R-02", "same_place", "es, "), ("R-02", "same_place", "ok "),
    ("R-02", "same_place", "es en "),
    ("R-02", "is_correction", "no "), ("R-02", "is_correction", "ay, "), ("R-02", "is_correction", "oye! "),
    ("R-02", "unknown_model_value", "m"), ("R-02", "unknown_model_value", "pues, no "),
    ("R-02", "unknown_model_value", "mmm "),
    ("R-02", "confirms_cancel", "si "), ("R-02", "confirms_cancel", "si, por favor "),
    ("R-02", "retracts_cancel", "si "), ("R-02", "retracts_cancel", "no, ups, "),
    ("R-02", "retracts_cancel", "mejor "),
    ("R-02", "is_change_request", "oye "), ("R-02", "is_change_request", "no, "),
    ("R-02", "is_change_request", "bueno "),
    ("R-02", "is_question", "oye  "), ("R-02", "is_question", "ah , "),
    # R-04: URL, correo y formas ofuscadas en el mensaje, el historial y la respuesta
    ("R-04", "guard(mensaje)", "a."), ("R-04", "guard(mensaje)", "1."), ("R-04", "guard(historial)", ".a"),
    ("R-04", "guard(historial)", "a."), ("R-04", "guard(respuesta)", "a-"), ("R-04", "guard(respuesta)", "io"),
    ("R-04", "guard(mensaje)", "%"),
    # R-05: búsquedas ancladas con $ sobre todo el prefijo, una vez por número
    ("R-05", "find_quantity", "1 "), ("R-05", "find_quantity", "1:"), ("R-05", "find_quantity", "1 x 2 "),
    ("R-05", "quantity_candidates", "1 "), ("R-05", "restated_quantity", "1:"), ("R-05", "describes_lot", "1 "),
    ("R-05", "deterministic_extract", "1 "), ("R-05", "validate_llm_extraction", "1 "),
    ("R-05", "find_location", "cdmx "), ("R-05", "find_location", "morelos "),
    # R-05, encontrados en esta ronda: frases que son otras dos seguidas, y el lote por cajas (cúbico)
    ("R-05", "restated_quantity", ("perdón ", "son como ", "exactamente 5")),
    ("R-05", "find_quantity", ("1. ", "muchas gracias ", "x")),
    ("R-05", "restated_quantity", ("perdón 5", " dañados pzas", " x")),
    ("R-05", "find_quantity", ("3 cajas de 50 cada una ", "5550000000 ", "x 2 cajas de 20 cada una")),
    # R-06: la negación de cada petición de asesor normalizaba todo el prefijo
    ("R-06", "asks_for_human", "llamame "), ("R-06", "declines_human", "llamame "),
    ("R-06", "HUMAN_RE", "quiero hablar con un asesor "), ("R-06", "declines_human", ("no ", "me ", "llamen")),
    # R-07: rachas de espacios o saltos de línea en texto crudo; 'lote' pegado ('lo' + 'te') en la respuesta
    ("R-07", "brand_models_mentioned", ("30 ONT y 20 STB Huawei HG8245H y", " ", "ZTE F660")),
    ("R-07", "brand_models_mentioned", ("1", "\n", "x")),
    ("R-07", "CANCEL_RE", ("", " ", "x")), ("R-07", "CANCEL_RE", ("cancela", " ", "x")),
    ("R-07", "guard(respuesta)", ("Si ", "lote", "x te garantizamos que queda")),  # 'Si ' + 'lote' × 24: 8 s
]


@pytest.mark.parametrize("r4id,funcion,unidad", _CASOS,
                         ids=[f"{r}-{f}-{u if isinstance(u, str) else u[1]!s}".replace("\n", "NL").strip()
                              for r, f, u in _CASOS])
def test_entrada_patologica_de_4096_caracteres(kb: KnowledgeBase, r4id: str, funcion: str, unidad: Any) -> None:
    texto = _texto(unidad)
    assert len(texto) <= TOPE
    assert _segundos(_funciones(kb)[funcion], texto) < LIMITE


@pytest.mark.parametrize("texto", [
    "Perdón por la tardanza " * 20 + "x",      # R-01: 461 caracteres, 3 s
    "ahorita estoy manejando " * 21 + "x",     # R-03: 505 caracteres, 4 s
    "no " * 24 + "x", "si " * 26, "ok " * 26,  # R-02: 73 a 78 caracteres, 10 s cada uno
    "perdón " + "son como " * 20 + "exactamente 5",
])
def test_casos_originales_por_funciones_de_intencion(texto: str) -> None:
    funciones = (L.is_filler, L.is_evasive, L.is_acknowledgment, L.same_place, L.is_correction, L.confirms_cancel,
                 L.retracts_cancel, L.is_change_request, L.is_question, T.restated_quantity,
                 lambda s: L.unknown_model_value(s, "brand_model"))
    assert _segundos(lambda s: [f(s) for f in funciones], texto) < LIMITE


@pytest.mark.parametrize("con_llm", [False, True])
def test_handle_message_con_mensajes_patologicos(make_container: Any, con_llm: bool) -> None:
    # Por el flujo completo, con el tope por defecto (2000 caracteres) y ya en captura: antes, 'no '*24+'x' tardaba
    # 10 s y 'a.'*1000 encarecía ese turno y los 8 siguientes (el historial pasa por el guardarraíl en cada turno).
    llm = fixed_llm(agent_turn("Con gusto. ¿Cuántos equipos son y de qué marca y modelo?", intent="cotizar",
                               wants_quote=True)) if con_llm else None
    c = make_container(llm=llm, rate_limit_messages=100)
    c.agent.handle_message(WHO, START)
    for texto in ("no " * 24 + "x", "ok " * 26, "Perdón por la tardanza " * 20 + "x",
                  "ahorita estoy manejando " * 21 + "x", "a." * 1000, "1 " * 1000, "1:" * 1000, "llamame " * 250,
                  "¿Y cuánto tardan?"):
        assert _segundos(c.agent.handle_message, WHO, texto) < 1.0, texto[:30]


# ------------------------------------------------------------------------------------- lo que no debe cambiar
# Los cambios son de estructura: el lenguaje de cada regex es el mismo (salvo los topes de R-04 y el '\b' de
# _SI_GAP_RE, documentados en el reporte). Estas son algunas de las cadenas con las que se comparó contra la versión
# anterior.

@pytest.mark.parametrize("texto,esperado", [
    ("Perdón la tardanza", True), ("perdón por la tardanza", True), ("una disculpa por la tardanza", True),
    ("ahorita estoy manejando", True), ("ahorita te digo", True), ("Perdón por la tardanza, son 30", False),
    ("Ahorita estoy manejando, al rato te digo", False),
])
def test_relleno_se_sigue_reconociendo(texto: str, esperado: bool) -> None:
    assert L.is_filler(texto) is esperado


@pytest.mark.parametrize("texto,esperado", [
    ("todavía no sé", True), ("todavía estoy en junta", True),
    ("ahorita andamos en la calle, al rato te digo", True), ("Estamos en Puebla", False),
    ("todavía estoy viendo cuántas son", False),
])
def test_evasivas_se_siguen_reconociendo(texto: str, esperado: bool) -> None:
    assert L.is_evasive(texto) is esperado


@pytest.mark.parametrize("funcion,texto,esperado", [
    (L.same_place, "es en el mismo lugar", True), (L.same_place, "son en la misma dirección", True),
    (L.same_place, "en Puebla", False),
    (L.is_correction, "ay, perdón, son 30", True), (L.is_correction, "no no no son 30", True),
    (L.is_correction, "ups, me equivoqué, son 40", True), (L.is_correction, "son 30", False),
    (L.confirms_cancel, "sí, por favor", True), (L.confirms_cancel, "si si", True), (L.confirms_cancel, "no", False),
    (L.confirms_cancel, "ok, sí", False),
    (L.retracts_cancel, "mejor que siga", True), (L.retracts_cancel, "si sigue", True),
    (L.retracts_cancel, "no, perdón, me equivoqué", True), (L.retracts_cancel, "no, ay, fue sin querer", True),
    (L.retracts_cancel, "sí, cancela", False),
    (L.is_change_request, "oye, al final son 30", True), (L.is_change_request, "pues siempre sí son 50", True),
    (L.is_change_request, "bueno, en realidad son 40", True), (L.is_change_request, "son 30", False),
])
def test_intencion_sin_cambios(funcion: Callable[[str], bool], texto: str, esperado: bool) -> None:
    assert funcion(texto) is esperado


@pytest.mark.parametrize("texto", ["mmm no sé", "mmmm la verdad no sé", "pues, no sé el modelo"])
def test_no_se_el_modelo_con_muletillas(texto: str) -> None:
    assert L.unknown_model_value(texto, "brand_model") == L.UNKNOWN_MODEL
    assert L.unknown_model_value("HG8245H", "brand_model") is None


@pytest.mark.parametrize("funcion,texto,esperado", [
    (T.find_quantity, "3 cajas de 50 cada una y 2 cajas de 20 cada una", 190),
    (T.find_quantity, "unos 30 equipos", 30), (T.find_quantity, "lote de 30", 30),
    (T.find_quantity, "estamos en Morelos 45, son 20 equipos", 20),
    (T.restated_quantity, "perdón, son como 30", 30), (T.restated_quantity, "perdon son como exactamente 5", 5),
    (T.restated_quantity, "perdón 5 dañadas piezas", 5), (T.restated_quantity, "perdón, 5 piezas", 5),
])
def test_cantidades_sin_cambios(funcion: Callable[[str], Any], texto: str, esperado: int) -> None:
    assert funcion(texto) == esperado


def test_cantidad_en_un_mensaje_largo_igual_que_en_uno_corto() -> None:
    # La ventana de _tail_start (10 palabras, 200 caracteres) no cambia lo que se lee: el mismo dato al final de un
    # mensaje largo da lo mismo que solo.
    relleno = "Tenemos varios equipos en el almacén y queremos saber si los pueden revisar. " * 40
    for texto in ("lote de 30", "estamos en Morelos 45, son 20 equipos", "no son 30"):
        assert T.find_quantity(relleno + texto) == T.find_quantity(texto)


def test_negacion_lejana_de_la_peticion_de_asesor() -> None:
    # _negated_before revisa los últimos 300 caracteres y, si todo lo que hay ahí puede ser la cola de una negación,
    # el prefijo completo: la negación a 450 caracteres sigue contando.
    lejana = "no " + "me " * 150 + "llamen"
    assert L.declines_human(lejana) and not L.asks_for_human(lejana)
    assert L.asks_for_human("hola " * 80 + "quiero que me llame un asesor")
    assert L.declines_human("no quiero hablar con un asesor") and L.asks_for_human("quiero hablar con un asesor")


@pytest.mark.parametrize("texto,esperado", [
    ("Huawei HG8245H y Huawei EC6108V9", ["Huawei HG8245H", "Huawei EC6108V9"]),
    ("Huawei HG8245H  ,  ZTE F660", ["Huawei HG8245H", "ZTE F660"]),
    ("ZTE F660 / ZTE F670L + Huawei HG8245H", ["ZTE F660", "ZTE F670L", "Huawei HG8245H"]),
])
def test_modelos_mencionados_sin_cambios(kb: KnowledgeBase, texto: str, esperado: list[str]) -> None:
    assert L.brand_models_mentioned(texto, kb) == esperado


@pytest.mark.parametrize("respuesta,ok", [
    ("Escríbenos a ventas@example.com", False), ("Visita www.example.com", False),
    ("Entra a ramelectronics punto com", False), ("Nuestro sitio es tienda.example.mx", False),
    ("ventas arroba example punto com", False), ("Si te lo reparamos, te avisamos", True),
])
def test_contacto_y_promesas_en_la_respuesta_sin_cambios(kb: KnowledgeBase, respuesta: str, ok: bool) -> None:
    assert G.OutputGuardrail(kb).check(respuesta).ok is ok


# ------------------------------------------------------------------------------------- barrido general
# Entradas derivadas del árbol de cada regex (re._parser): el cuerpo de cada bucle repetido 24 veces (retroceso
# exponencial) y hasta 2048 caracteres (cuadrático), más unidades genéricas ('a.', '1 ', 'io', …), siempre con un
# final que no completa la regex. Los espacios se colapsan como en norm()/guard_text: estas regex reciben texto
# normalizado (las que reciben texto crudo tienen sus casos arriba). El umbral es generoso: 0.5 s con 2048
# caracteres. Con las regex anteriores a esta ronda, el barrido marcaba _SI_GAP_RE, _DONT_KNOW_RE, _RETRACT_RE,
# _CORRECTION_RE, _CHANGE_REQUEST_RE, _YES_CANCEL_RE, _SAME_PLACE_RE, _COURTESY_ONLY_RE y _APPROX_PREFIX_RE (más de
# 2 s cada una) y URL_MASK_RE (0.3 a 0.4 s).

_GENERICAS = (" ", "\n", "a.", ".a", "1 ", "1:", "1.", "a-", "io", "aa ", "1,", "a@", "lote", "a ")


def _arbol() -> Any:
    try:
        from re import _constants, _parser
    except ImportError:  # pragma: no cover - Python < 3.11
        pytest.skip("re._parser no disponible")
    return _constants, _parser


def _muestras(pattern: re.Pattern[str]) -> list[str]:
    C, P = _arbol()
    rnd = random.Random(len(pattern.pattern))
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
            n = max(lo, 1) if rnd.random() < 0.7 else lo + rnd.randint(0, 2)
            return "".join(seq(sub) for _ in range(min(n, hi)))
        return cat.get(av, "a") if op == C.CATEGORY else ""  # anclas, lookarounds

    def seq(items: Any) -> str:
        return "".join(one(op, av) for op, av in items)

    def bodies(sub: Any) -> set[str]:
        if len(sub) == 1 and sub[0][0] == C.SUBPATTERN:
            sub = sub[0][1][-1]
        alts = next((av[1] for op, av in sub if op == C.BRANCH), [])
        out = {seq(sub) for _ in range(3)}
        for alt in alts[:30]:  # cada alternativa en su lugar dentro del cuerpo
            body = [(C.SUBPATTERN, (None, 0, 0, alt)) if op == C.BRANCH else (op, av) for op, av in sub]
            out |= {seq(body) for _ in range(3)}
        out |= {re.sub(r"[\W_]+", " ", b) for b in out}  # 'no , ' -> 'no ': separadores mínimos
        return {b for b in out if b.strip()}

    pairs: dict[tuple[str, str], None] = {}

    def loops(items: Any, pre: str) -> None:
        for op, av in items:
            if op in repeats:
                if av[1] > 1:
                    pairs.update(dict.fromkeys((pre, b) for b in bodies(av[2])))
                loops(av[2], pre)
            elif op == C.BRANCH:
                for alt in av[1]:
                    loops(alt, pre)
            elif op in (C.SUBPATTERN, C.ATOMIC_GROUP):
                loops(av[-1] if op == C.SUBPATTERN else av, pre)
            pre += one(op, av)

    loops(list(P.parse(pattern.pattern, pattern.flags)), "")
    out = []
    for pre, body in list(pairs)[:80]:
        out += [pre + body * 24 + "§", pre + body * max(1, 2048 // len(body)) + "§"]
    out += [u * (2048 // len(u)) + "§" for u in _GENERICAS]
    return list(dict.fromkeys(re.sub(r"\s+", " ", s[:TOPE]) for s in out))


def _regex_de_modulo(mod: Any) -> list[tuple[str, re.Pattern[str]]]:
    seen: dict[int, tuple[str, re.Pattern[str]]] = {}

    def walk(name: str, x: Any, depth: int = 0) -> None:
        if isinstance(x, re.Pattern):
            seen.setdefault(id(x), (name, x))
        elif depth < 3 and isinstance(x, (list, tuple)):
            for i, y in enumerate(x):
                walk(f"{name}[{i}]", y, depth + 1)
        elif depth < 3 and isinstance(x, dict):
            for k, y in x.items():
                walk(f"{name}[{k!r}]", y, depth + 1)
    for k, v in vars(mod).items():
        if not k.startswith("__") and not isinstance(v, type):
            walk(f"{mod.__name__}.{k}", v)
    return list(seen.values())


def _operaciones(mod: Any, name: str) -> set[str]:
    """Cómo usa el módulo la regex (por su nombre en el código); si no se ve, search."""
    src = Path(mod.__file__).read_text(encoding="utf-8")
    short = re.escape(name.split(".")[-1].split("[")[0])
    return set(re.findall(rf"\b{short}(?:\[[^\]]*\])?\.(search|match|fullmatch|finditer|sub)\(", src)) or {"search"}


def _usar(rx: re.Pattern[str], op: str, s: str) -> None:
    if op == "finditer":
        for _ in rx.finditer(s):
            pass
    elif op == "sub":
        rx.sub(" ", s)
    else:
        getattr(rx, op)(s)


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="usa SIGALRM")
def test_barrido_general_de_regex_con_entradas_patologicas() -> None:
    lentas = []
    for mod in (L, T, G):
        for name, rx in _regex_de_modulo(mod):
            for op in sorted(_operaciones(mod, name)):
                for s in _muestras(rx):
                    try:
                        dt = _segundos(_usar, rx, op, s, corte=2.0)
                    except pytest.fail.Exception:
                        dt = 2.0
                    if dt > LIMITE:
                        lentas.append(f"{name}.{op}: {dt:.2f} s con {s[:40]!r}…")
                        break
    assert not lentas, "\n".join(lentas)
