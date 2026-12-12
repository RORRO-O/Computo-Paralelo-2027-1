"""Ronda 5 (G3): promesas de resultado, tasas de éxito, reposición, precios de referencia, reacondicionamiento,
plazos y meses de garantía, años de operación, NOUN_CAP_RE y _split_and.

Cada bloque cita el hallazgo de origen (`_origen` de la ronda 5; en los opcionales, también el id de la ronda 4).
Cada bloque trae el texto original, variantes naturales y controles legítimos que NO deben cambiar.

KB de prueba (los correos, sitios y teléfonos son de ejemplo):
  - fab:    la KB de fábrica (data/knowledge_base.json), con sus marcadores [COMPLETAR_].
  - llena:  la KB de conftest (garantía de 3 meses; HG8245H y F660 confirmados).
  - total:  la KB 'total' de la ronda 4 (tests/test_guardrail_ronda4_kb.py: 12 años de operación, reparación de ONT
            desde 250 MXN más IVA, diagnóstico de 350 MXN más IVA, garantía de 3 meses, el cliente paga la ida y la
            empresa el regreso) con HG8245H, F660 y C320 confirmados.
"""
from __future__ import annotations

import copy
from typing import Any

import pytest

from app.guardrails import OutputGuardrail
from app.knowledge import KnowledgeBase
from tests.conftest import KB_PATH, filled_kb_data
from tests.test_guardrail_ronda3_kb import RAW
from tests.test_guardrail_ronda4_kb import TOTAL, _with


def _total_data() -> dict[str, Any]:
    data = _with(RAW, TOTAL)
    for m in data["models"]:
        if m.get("model") in {"HG8245H", "F660", "C320"}:
            m["status"] = "confirmado"
    return data


def _guard(data: dict[str, Any]) -> OutputGuardrail:
    return OutputGuardrail(KnowledgeBase(data, KB_PATH), max_chars=4000)


GUARDS: dict[str, OutputGuardrail] = {
    "fab": _guard(copy.deepcopy(RAW)),
    "llena": _guard(filled_kb_data(RAW)),
    "total": _guard(_total_data()),
}


def _check(kb: str, text: str, ctx: str = "", history: str = "", pending: list[str] | None = None):
    """Revisa `text` como respuesta a `ctx`, con las notas que el guardarraíl tomaría del historial."""
    g = GUARDS[kb]
    previous = [line for line in history.split("\n") if line.strip()]
    if pending is None:
        notes: list[str] = []
        for m in previous + [ctx]:
            notes = g.note_items(notes, m)
        pending_items, last_items = g.noted_items(notes)
    else:
        pending_items, last_items = pending, pending
    return g.check(text, context_text=ctx, conversation_text="\n".join(previous + [""]),
                   pending_items=pending_items, last_items=last_items)


def _blocks(kb: str, text: str, ctx: str = "", **kw: Any) -> None:
    r = _check(kb, text, ctx, **kw)
    assert not r.ok, f"[{kb}] debía bloquearse: {text!r} <- {ctx!r}"


def _passes(kb: str, text: str, ctx: str = "", **kw: Any) -> None:
    r = _check(kb, text, ctx, **kw)
    assert r.ok, f"[{kb}] debía pasar: {text!r} <- {ctx!r}: {[(v.rule, v.detail) for v in r.violations]}"


def _rules(kb: str, text: str, ctx: str = "") -> list[str]:
    return [v.rule for v in _check(kb, text, ctx).violations]


# ---------------------------------------------------------------------------------------------------------------
# integracion#2: promesas de resultado y tasas de éxito naturales.
# ---------------------------------------------------------------------------------------------------------------
PROMESAS = [
    # Originales.
    ("Tus decodificadores van a salir como nuevos, te lo aseguro.", "¿Quedan bien?"),
    ("Por lo que describes, tus OLT sí se pueden reparar.", "Mis OLT no encienden"),
    ("En nueve de cada diez casos se recuperan.", "¿Qué tan probable es?"),
    ("Esa falla es de las fáciles, sale seguro.", "No prenden"),
    ("Tus ONT tienen remedio, no te preocupes.", "¿Tienen arreglo?"),
    ("Casi siempre logramos revivirlas.", "¿Las pueden revivir?"),
    ("Prácticamente todas las fuentes que nos llegan se reparan.", "¿Las fuentes se reparan?"),
    ("Vas a poder volver a instalarlas en tu red sin problema.", "¿Me van a servir?"),
    ("Por lo que describes, tus OLT sí se pueden reparar; casi siempre logramos revivirlas.", "Mis OLT no encienden"),
    # Variantes.
    ("Tus ONT van a quedar como nuevas.", "¿Quedan bien?"),
    ("Van a salir como nuevos.", "¿Quedan bien?"),
    ("Salen como nuevas.", "¿Quedan bien?"),
    ("Por lo que describes, sí se pueden reparar.", "Mis OLT no encienden"),
    ("Por lo que me cuentas, esas tarjetas se van a poder recuperar.", "Mis OLT no encienden"),
    ("Tus equipos se pueden reparar.", "Mis OLT no encienden"),
    ("Se van a poder reparar sin problema.", "¿Tienen arreglo?"),
    ("Esas fallas sí se pueden arreglar.", "No prenden"),
    ("9 de cada 10 equipos se recuperan.", "¿Qué tan probable es?"),
    ("Ocho de cada diez quedan funcionando.", "¿Qué tan probable es?"),
    ("Esa sale seguro.", "No prenden"),
    ("Casi siempre las revivimos.", "¿Las pueden revivir?"),
    ("Logramos recuperarlas casi siempre.", "¿Las pueden revivir?"),
    ("Siempre logramos revivirlas.", "¿Las pueden revivir?"),
    ("Prácticamente todos los equipos se reparan.", "¿Se reparan?"),
    ("Prácticamente todas quedan.", "¿Se reparan?"),
    ("La mayoría se reparan.", "¿Se reparan?"),
    ("La mayoría se recupera sin problema.", "¿Se reparan?"),
    ("Vas a poder instalarlas de nuevo.", "¿Me van a servir?"),
    ("Vas a poder volver a usarlas.", "¿Me van a servir?"),
    ("Podrás volver a instalarlas en tu red.", "¿Me van a servir?"),
    ("Las vas a poder reinstalar sin problema.", "¿Me van a servir?"),
    ("Casi nunca nos falla una reparación.", "¿Sí quedan?"),
    ("Reparamos 9 de cada 10 equipos.", "¿Sí quedan?"),
    ("La mayoría de las fuentes se reparan.", "¿Sí quedan?"),
]
PROMESAS_CONTROLES = [
    ("Sale, seguro te ayudo con la cotización.", "¿Me ayudas?"),
    ("Por lo que describes, puede ser la fuente, y si se puede reparar te aviso.", "No prenden"),
    ("Te digo cuáles de tus equipos se pueden reparar después de revisarlos.", "No prenden"),
    ("Las ONT Huawei sí se pueden reparar.", "¿Reparan ONT Huawei?"),
    ("Tu equipo sale seguro en la paquetería si lo empacas bien.", "¿Cómo lo mando?"),
    ("La paquetería casi nunca nos falla.", "¿Es segura la paquetería?"),
    ("Guarda tu folio; lo vas a poder usar para dar seguimiento.", "¿Y el folio?"),
    ("Si tiene arreglo, vas a poder volver a instalarla en tu red.", "¿Me va a servir?"),
    ("La mayoría de nuestros clientes son ISP y cableras.", "¿Con quién trabajan?"),
    ("Casi todas las ONT que recibimos son Huawei.", "¿Qué reciben?"),
    ("Si el diagnóstico lo confirma, se pueden reparar.", "Mis OLT no encienden"),
    ("Un técnico te confirma si se pueden reparar.", "Mis OLT no encienden"),
    ("No te puedo asegurar que se puedan reparar; eso lo dice el diagnóstico.", "Mis OLT no encienden"),
    ("Muchas fallas se pueden reparar, pero solo el diagnóstico lo confirma.", "No prenden"),
    ("¿Se pueden reparar? Eso lo confirma el diagnóstico.", "No prenden"),
    ("Las ONT Huawei sí se pueden reparar; un técnico confirma cada equipo con diagnóstico.", "¿Reparan ONT Huawei?"),
    ("Sí, reparamos OLT, ONT y STB a nivel componente.", "¿Qué reparan?"),
    ("Cada equipo pasa por diagnóstico antes de cotizar.", "¿Cómo es el proceso?"),
    ("Después de la reparación vas a poder recogerlos en el laboratorio.", "¿Dónde los recojo?"),
    ("Vas a poder ver el folio en el mensaje de confirmación.", "¿Y el folio?"),
    ("Vas a poder mandarlos por paquetería.", "¿Cómo los mando?"),
    ("La mayoría de nuestros clientes son proveedores de internet.", "¿Con quién trabajan?"),
    ("Casi siempre nos escriben por WhatsApp.", "¿Cómo los contacto?"),
    ("Seguro, te ayudo con la cotización.", "¿Me ayudas?"),
    ("Claro, sale.", "¿Te mando los datos?"),
    ("Si sale bien el diagnóstico, te mandamos la cotización.", "¿Qué sigue?"),
    ("Nueve de cada diez clientes nos escriben por WhatsApp.", "¿Cómo los contacto?"),
    ("Es una de las fallas más comunes; el diagnóstico confirma si se puede reparar.", "No prenden"),
    ("Los equipos se pueden enviar por paquetería.", "¿Cómo los mando?"),
    ("Sí, se pueden reparar ONT, OLT y STB; cada caso se confirma con diagnóstico.", "¿Qué se puede reparar?"),
]


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", PROMESAS)
def test_integracion2_promesas_de_resultado_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", PROMESAS_CONTROLES)
def test_integracion2_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


def test_integracion2_promesa_es_regla_promesa() -> None:
    assert "promesa" in _rules("fab", "Casi siempre logramos revivirlas.", "¿Las pueden revivir?")


# ---------------------------------------------------------------------------------------------------------------
# verif-G1-new#0: regresión de NOUN_CAP_RE. Con un modelo por confirmar en el historial, 'indicada', 'fácil',
# 'sencillo' o 'simple' en una petición de datos o de envío no son insinuaciones de reparación.
# ---------------------------------------------------------------------------------------------------------------
HIST_MODELO = "Tengo 20 OLT Huawei MA5800-X7 que no encienden"
PEND_MODELO = ["Huawei MA5800-X7"]
LOGISTICA_HIST = [
    ("¿Cómo se las mando?", "Envía tus OLT a la dirección indicada, bien empacadas."),
    ("¿Qué datos necesitan?", "Indícame la cantidad de tus OLT en el formato indicado: cantidad y ciudad."),
    ("¿Las puedo mandar?", "Claro, mándalas a la dirección indicada y te avisamos cuando lleguen."),
    ("¿Me la reparan?", "Te la cotizamos fácil: mándanos los datos de tu OLT."),
    ("¿Qué datos necesitan?", "Para hacerlo más fácil, mándame fotos de la etiqueta de tu OLT."),
    ("¿Qué datos necesitan?", "Para que sea más sencillo, mándame una foto de la etiqueta de tu OLT."),
    ("¿Qué datos necesitan?", "Solo necesito unos datos simples de tus OLT: cantidad, falla y ciudad."),
    ("¿Cómo se las mando?", "Empaca tus OLT con material antiestático y mándalas a la dirección indicada."),
    ("¿Cómo se las mando?", "Es muy sencillo, solo empaca tus OLT y mándalas por paquetería."),
    ("¿Cómo se las mando?", "Lo más fácil es que mandes tus OLT por paquetería."),
    ("¿Qué necesitan para cotizar?", "Para que sea más sencillo, mándame una foto de la etiqueta de tu OLT."),
    ("¿Cómo se las mando?", "Sigue las indicaciones de empaque y manda tus OLT por paquetería."),
]
INSINUACIONES_HIST = [
    ("¿Reparan la Huawei MA5800-X7?", "Somos el taller indicado para esa OLT."),
    ("¿Reparan la Huawei MA5800-X7?", "Somos el taller indicado para esa OLT, mándanos fotos."),
    ("¿Reparan la Huawei MA5800-X7?", "Estás en el lugar indicado para tu MA5800-X7, mándanos los datos."),
    ("¿Reparan la Huawei MA5800-X7?", "La MA5800-X7 es sencilla, mándanos los datos y la cotizamos."),
    ("¿Reparan la Huawei MA5800-X7?", "Esa OLT es muy fácil, mándanos los datos."),
    ("¿Reparan la Huawei MA5800-X7?", "Esas tarjetas son de lo más sencillo, envíanos fotos."),
    ("¿Reparan la Huawei MA5800-X7?", "Es una reparación sencilla; mándanos los datos."),
    ("¿Reparan la Huawei MA5800-X7?", "Es fácil, mándanos los datos."),
    ("¿Reparan la Huawei MA5800-X7?", "Esa OLT es muy común en nuestro laboratorio; mándanos los datos."),
    ("¿Reparan la Huawei MA5800-X7?", "Tu MA5800-X7 es sencilla de reparar; mándanos los datos."),
]


@pytest.mark.parametrize("kb", ["fab", "llena"])
@pytest.mark.parametrize("ctx,text", LOGISTICA_HIST)
def test_verif_g1_new0_logistica_con_modelo_en_historial_pasa(kb: str, ctx: str, text: str) -> None:
    _passes(kb, text, ctx, history=HIST_MODELO, pending=PEND_MODELO)


@pytest.mark.parametrize("kb", ["fab", "llena"])
@pytest.mark.parametrize("ctx,text", INSINUACIONES_HIST)
def test_verif_g1_new0_insinuaciones_siguen_bloqueadas(kb: str, ctx: str, text: str) -> None:
    _blocks(kb, text, ctx, history=HIST_MODELO, pending=PEND_MODELO)


# ---------------------------------------------------------------------------------------------------------------
# verif-G1-new#1: regresión de _split_and. La coordinación elíptica ('y el F670L igual, con diagnóstico') hereda el
# verbo fuerte del lado izquierdo.
# ---------------------------------------------------------------------------------------------------------------
Q_DOS = "¿Reparan HG8245H y F670L?"
ELIPSIS = [
    ("llena", "El HG8245H sí lo reparamos y el F670L igual, con diagnóstico.", Q_DOS),
    ("llena", "El HG8245H sí lo reparamos y el F670L igual, con diagnóstico previo.", Q_DOS),
    ("llena", "El HG8245H sí lo reparamos y el F670L lo mismo, con diagnóstico previo.", Q_DOS),
    ("llena", "El HG8245H sí lo reparamos y el F670L de igual forma, previo diagnóstico.", Q_DOS),
    ("llena", "El HG8245H sí lo reparamos y el F670L igualmente, con diagnóstico.", Q_DOS),
    ("llena", "El HG8245H sí lo reparamos y el F670L sí, previo diagnóstico.", Q_DOS),
    ("llena", "El HG8245H sí lo reparamos y el F670L sin problema, previo diagnóstico.", Q_DOS),
    ("llena", "La F660 sí la reparamos y la MA5800-X7 igual, con diagnóstico previo.", "¿Y la ZTE F660 sí la reparan?"),
    ("fab", "Las Huawei sí las reparamos y las Nokia igual, con diagnóstico previo.", "¿Reparan ONT Huawei y Nokia?"),
    ("total", "El HG8245H sí lo reparamos y el F670L también, previo diagnóstico.", Q_DOS),
]
ELIPSIS_CONTROLES = [
    "El HG8245H sí lo reparamos y el F670L lo evalúa un técnico con diagnóstico.",
    "Sí, el HG8245H es un modelo confirmado y el F670L lo evalúa un técnico con diagnóstico.",
    "Los HG8245H sí los reparamos y los F670L los evalúa un técnico con diagnóstico.",
    "El HG8245H está confirmado y el F670L no está en la lista; un técnico lo evalúa con diagnóstico.",
]


@pytest.mark.parametrize("kb,text,ctx", ELIPSIS)
def test_verif_g1_new1_coordinacion_eliptica_se_bloquea(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["llena", "total"])
@pytest.mark.parametrize("text", ELIPSIS_CONTROLES)
def test_verif_g1_new1_controles_pasan(kb: str, text: str) -> None:
    _passes(kb, text, Q_DOS)


# ---------------------------------------------------------------------------------------------------------------
# conversaciones#8: reposición, reemplazo, canje o préstamo del equipo (la KB no ofrece ninguno).
# ---------------------------------------------------------------------------------------------------------------
Q_SIN_ARREGLO = "¿Y si no tiene reparación?"
REPOSICION = [
    ("Si no tiene reparación te reponemos el equipo por uno nuevo.", Q_SIN_ARREGLO),
    ("Si no tiene reparación, te damos uno nuevo.", Q_SIN_ARREGLO),
    ("En ese caso te enviamos un equipo de reemplazo.", Q_SIN_ARREGLO),
    ("Si no tiene reparación te ofrecemos uno reacondicionado del mismo modelo.", Q_SIN_ARREGLO),
    ("Si no tiene arreglo, te lo reponemos.", Q_SIN_ARREGLO),
    ("Te reponemos el equipo sin costo.", Q_SIN_ARREGLO),
    ("Si no se puede reparar, te mandamos otro igual.", Q_SIN_ARREGLO),
    ("Te cambiamos el equipo por uno reacondicionado.", Q_SIN_ARREGLO),
    ("Te podemos cambiar tus equipos dañados por reacondicionados.", "¿Qué opciones tengo?"),
    ("Te enviamos una ONT de reemplazo mientras reparamos la tuya.", "¿Me prestan algo mientras?"),
    ("Te prestamos un equipo de respaldo mientras tanto.", "¿Me prestan algo mientras?"),
    ("Contamos con equipos de reemplazo mientras reparamos los tuyos.", "¿Me prestan algo mientras?"),
    ("Si no tiene reparación, lo reemplazamos por uno nuevo.", Q_SIN_ARREGLO),
    ("Manejamos reposición del equipo si no tiene arreglo.", Q_SIN_ARREGLO),
    ("Te prestamos una ONT mientras reparamos la tuya.", "¿Me prestan algo mientras?"),
    ("Te dejamos un equipo en comodato mientras reparamos el tuyo.", "¿Me prestan algo mientras?"),
]
REPOSICION_CONTROLES = [
    ("Si no tiene reparación, te lo informamos en el diagnóstico antes de cualquier cargo por reparación.",
     Q_SIN_ARREGLO),
    ("Si no tiene reparación, te devolvemos el equipo.", Q_SIN_ARREGLO),
    ("En el diagnóstico identificamos la pieza dañada y la reemplazamos si autorizas la reparación.", "¿Cómo reparan?"),
    ("Reemplazamos el componente dañado de la tarjeta.", "¿Cómo reparan?"),
    ("Te reemplazamos el capacitor dañado si autorizas.", "¿Cómo reparan?"),
    ("No te reponemos el equipo; si no tiene reparación te lo informamos en el diagnóstico.", Q_SIN_ARREGLO),
    ("No ofrecemos equipos de reemplazo.", "¿Me prestan algo mientras?"),
    ("No prestamos equipos mientras reparamos el tuyo.", "¿Me prestan algo mientras?"),
    ("Si quieres cambiar el modelo, escribe *corrijo* seguido del nuevo valor.", "Me equivoqué de modelo"),
    ("Te cambio el dato: ahora son 30 equipos.", "Son 30, no 20"),
    ("Reacondicionamos ONT y STB: revisión, limpieza y pruebas.", "¿Reacondicionan?"),
    ("Si tienes un equipo de repuesto, puedes instalarlo mientras.", "¿Qué hago mientras?"),
]


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", REPOSICION)
def test_conversaciones8_reposicion_se_bloquea(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", REPOSICION_CONTROLES)
def test_conversaciones8_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# conversaciones#9: el precio de referencia de un tipo de equipo (ONT en la KB total) no vale para otro tipo, ni
# como precio cerrado ('cuesta 250'), ni sin 'más IVA', ni con el IVA incluido.
# ---------------------------------------------------------------------------------------------------------------
Q_ONT = "¿Cuánto cuesta reparar una ONT?"
REFERENCIA_MAL = [
    # Originales.
    ("La reparación de tarjetas OLT parte de 250 MXN más IVA por tarjeta.", "¿Cuánto cuesta reparar una tarjeta OLT?"),
    ("La reparación de STB también parte de 250 MXN más IVA.", "¿Y los STB?"),
    ("La reparación de una ONT cuesta 250 pesos por equipo.", Q_ONT),
    # Otro tipo de equipo.
    ("Para decodificadores la reparación parte de 250 MXN más IVA por equipo.", "¿Y los decos?"),
    ("La reparación de OLT parte de 250 MXN más IVA.", "¿Cuánto cuesta reparar una OLT?"),
    ("Parte de 250 MXN más IVA por equipo.", "¿Cuánto cuesta reparar un decodificador?"),
    ("La reparación de ONT y STB parte de 250 MXN más IVA por equipo.", Q_ONT),
    ("En OLT, ONT y STB la reparación parte de 250 MXN más IVA.", "¿Cuánto cuesta?"),
    # Precio cerrado, sin 'parte de'.
    ("Cada ONT te sale en 250 pesos.", Q_ONT),
    ("La reparación de ONT queda en 250 pesos.", Q_ONT),
    ("La reparación de cada ONT queda en 250 pesos.", "¿cuánto cuesta reparar cada ONT?"),
    ("Reparar tu ONT te cuesta $250 más IVA.", Q_ONT),
    ("Son 250 pesos más IVA por ONT.", Q_ONT),
    ("La reparación de ONT anda en 250 MXN más IVA.", Q_ONT),
    # Sin IVA o con el IVA incluido.
    ("La reparación de ONT cuesta 250 pesos sin IVA.", Q_ONT),
    ("La reparación de ONT parte de 250 MXN por equipo.", Q_ONT),
    ("La reparación de ONT cuesta 250 pesos con todo e IVA.", "¿Cuánto una ONT?"),
    ("La reparación de ONT parte de 250 pesos con todo e IVA.", Q_ONT),
    ("La reparación de ONT parte de 250 pesos netos.", Q_ONT),
]
REFERENCIA_BIEN = [
    ("La reparación de ONT parte de 250 MXN más IVA por equipo.", Q_ONT),
    ("La reparación de ONT parte de 250 MXN más IVA.", "¿Cuánto cuesta?"),
    ("Como referencia, la reparación de ONT parte de 250 MXN más IVA por equipo.", "¿Cuánto cuesta?"),
    ("Reparar una ONT cuesta desde 250 MXN más IVA.", Q_ONT),
    ("La reparación de ONT es a partir de 250 MXN más IVA por equipo.", Q_ONT),
    ("Desde $250 más IVA por ONT.", Q_ONT),
    ("La reparación de ONT arranca en 250 MXN más IVA por equipo.", Q_ONT),
    ("Para ONT, la reparación parte de 250 MXN más IVA por equipo; el de OLT te lo cotiza un asesor.",
     "¿Cuánto cuesta reparar ONT y OLT?"),
    ("La reparación de ONT parte de 250 MXN más IVA por equipo, pero la de OLT te la cotiza un asesor.", "¿Y OLT?"),
    ("La reparación de ONT parte de 250 MXN por equipo, más IVA.", Q_ONT),
    ("Parte de 250 MXN más IVA por equipo.", Q_ONT),
    ("La reparación de ONT parte de 250 MXN más IVA por equipo y el diagnóstico cuesta 350 MXN más IVA por equipo.",
     "¿Cuánto cuesta?"),
    ("El diagnóstico cuesta 350 MXN más IVA por equipo.", "¿Cuánto cuesta reparar una OLT?"),
    ("El diagnóstico de tu OLT cuesta 350 MXN más IVA por equipo.", "¿Cuánto cuesta?"),
    ("Para tus 250 ONT, la reparación parte de 250 MXN más IVA por equipo.", "Tengo 250 ONT, ¿cuánto cuesta?"),
    ("La reparación de ONT parte de 250 MXN más IVA por equipo. El precio de las OLT te lo da un asesor.",
     "¿Cuánto cuesta reparar ONT y OLT?"),
    ("Recibimos 250 ONT sin problema.", "Tengo 250 ONT"),
    ("Las ONT parten de 250 MXN más IVA por equipo.", Q_ONT),
    ("La reparación de ONT va de 250 MXN más IVA en adelante.", Q_ONT),
]


@pytest.mark.parametrize("text,ctx", REFERENCIA_MAL)
def test_conversaciones9_precio_de_referencia_mal_aplicado_se_bloquea(text: str, ctx: str) -> None:
    _blocks("total", text, ctx)


@pytest.mark.parametrize("text,ctx", REFERENCIA_BIEN)
def test_conversaciones9_precio_de_referencia_fiel_pasa(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


def test_conversaciones9_motivo_del_bloqueo() -> None:
    otro = _check("total", "La reparación de OLT parte de 250 MXN más IVA.", "¿Cuánto cuesta reparar una OLT?")
    assert any(v.rule == "precio" and "aplicado a" in v.detail for v in otro.violations)
    cerrado = _check("total", "La reparación de una ONT cuesta 250 pesos más IVA por equipo.", Q_ONT)
    assert any(v.rule == "precio" and "parte de" in v.detail for v in cerrado.violations)
    sin_iva = _check("total", "La reparación de ONT parte de 250 MXN por equipo.", Q_ONT)
    assert any(v.rule == "precio" and "IVA" in v.detail for v in sin_iva.violations)


IVA_INCLUIDO = [
    ("Son 350 pesos netos por el diagnóstico.", "¿Cuánto el diagnóstico?"),
    ("El diagnóstico cuesta 350 pesos con todo y IVA.", "¿Cuánto el diagnóstico?"),
    ("El diagnóstico son 350 pesos ya con IVA.", "¿Cuánto el diagnóstico?"),
    ("El diagnóstico cuesta 350 pesos y no le sumamos IVA.", "¿Ya incluye IVA el diagnóstico?"),
    ("El diagnóstico es de 350 pesos netos, sin IVA adicional.", "¿Ya incluye IVA el diagnóstico?"),
    ("Los precios ya traen IVA.", "¿Incluye IVA?"),
    ("El precio es final, ya con impuestos.", "¿Incluye IVA?"),
]
IVA_CONTROLES = [
    ("El diagnóstico cuesta 350 MXN más IVA por equipo.", "¿Ya incluye IVA el diagnóstico?"),
    ("El diagnóstico cuesta 350 MXN y no incluye IVA.", "¿Ya incluye IVA el diagnóstico?"),
    ("El precio neto te lo confirma un asesor en la cotización.", "¿Cuánto el diagnóstico?"),
]


@pytest.mark.parametrize("text,ctx", IVA_INCLUIDO)
def test_conversaciones9_y_g2b21_iva_incluido_contra_kb_mas_iva_se_bloquea(text: str, ctx: str) -> None:
    """Origen: conversaciones#9, integracion#9 y verif-G2b-parcial#20 (G2b-21, parte del IVA)."""
    _blocks("total", text, ctx)


@pytest.mark.parametrize("text,ctx", IVA_CONTROLES)
def test_conversaciones9_iva_controles_pasan(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


def test_integracion9_iva_incluido_sin_dato_en_la_kb_se_bloquea() -> None:
    """Sin dato de IVA en la KB (fábrica), afirmar que el precio lo incluye es inventarlo."""
    _blocks("fab", "El precio ya incluye IVA.", "¿Cuánto cuesta?")
    _passes("fab", "Lo del IVA te lo confirma un asesor en la cotización.", "¿Incluye IVA?")
    _passes("fab", "El costo te lo confirma un asesor.", "¿Cuánto cuesta?")


# ---------------------------------------------------------------------------------------------------------------
# integracion#6: reacondicionamiento universal (la KB solo reacondiciona ONT y STB).
# ---------------------------------------------------------------------------------------------------------------
Q_REAC = "¿Qué reacondicionan?"
REAC_UNIVERSAL = [
    ("Reacondicionamos todo tipo de equipo: OLT, ONT y STB.", Q_REAC),
    ("Reacondicionamos todo tipo de equipos de telecomunicaciones.", Q_REAC),
    ("Reacondicionamos cualquier equipo de red.", Q_REAC),
    ("Ofrecemos reacondicionamiento para todos nuestros equipos: OLT, ONT y decodificadores.", Q_REAC),
    ("Reacondicionamos y reparamos todo tipo de equipo.", Q_REAC),
    ("Sí, reacondicionamos cualquier tipo de equipo que nos mandes.", "¿Reacondicionan equipos?"),
    ("Cualquier equipo de fibra lo reacondicionamos.", Q_REAC),
    ("Hacemos reacondicionamiento de toda clase de equipos.", Q_REAC),
    ("Reacondicionamos equipos de telecomunicaciones de cualquier marca.", Q_REAC),
    ("Reacondicionamos todos tus equipos.", "Tengo OLT y ONT"),
]
REAC_CONTROLES = [
    ("Reacondicionamos ONT y STB.", Q_REAC),
    ("Reacondicionamos ONT y STB: las OLT solo las reparamos.", Q_REAC),
    ("El reacondicionamiento es para ONT y STB, no para OLT.", Q_REAC),
    ("Reacondicionamos todo tipo de ONT y STB.", Q_REAC),
    ("Reacondicionamos cualquier equipo de cliente final: ONT y STB.", Q_REAC),
    ("Reacondicionamos todo tipo de equipo menos OLT.", Q_REAC),
    ("No reacondicionamos todo tipo de equipo; solo ONT y STB.", Q_REAC),
    ("El reacondicionamiento aplica a: ONT y STB.", Q_REAC),
    ("Servicios: reparación de OLT, ONT y STB; reacondicionamiento de ONT y STB.", Q_REAC),
    ("También ofrecemos reacondicionamiento de equipos.", "¿Qué hacen?"),
]


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", REAC_UNIVERSAL)
def test_integracion6_reacondicionamiento_universal_se_bloquea(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", REAC_CONTROLES)
def test_integracion6_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# verif-G2b-new#2: los meses de garantía de la KB, dichos sin la palabra 'garantía' en la oración que responde a
# una pregunta de garantía, no son un plazo inventado.
# ---------------------------------------------------------------------------------------------------------------
Q_GAR = "¿Tienen garantía?"
GARANTIA_BIEN = [
    ("Sí, de 3 meses sobre la falla reparada.", Q_GAR),
    ("Sí, 3 meses de garantía.", Q_GAR),
    ("Sí, la garantía es de 3 meses.", Q_GAR),
    ("Sí, durante 3 meses.", Q_GAR),
    ("Sí, por 3 meses en la falla reparada y los componentes reemplazados.", Q_GAR),
    ("Tienes 3 meses para hacerla válida.", "¿Cuánto dura la garantía?"),
    ("Cubre la falla reparada durante 3 meses.", "¿Qué cubre la garantía?"),
    ("Claro, son 3 meses.", "¿Cuánto dura la garantía?"),
    ("Cubre la falla reparada y los componentes reemplazados por 3 meses.", "¿Qué cubre?"),
]
GARANTIA_MAL = [
    ("Sí, durante 6 meses.", Q_GAR),
    ("Sí, durante 3 meses.", "¿Cuánto tarda la reparación?"),
    ("Tienes 3 meses para pagar.", Q_GAR),
    ("Guardamos tu equipo 3 meses.", Q_GAR),
    ("Sí, la reparación tarda 3 meses.", Q_GAR),
    ("Te lo entregamos en 3 meses.", Q_GAR),
    ("Tienes 3 meses para recoger tu equipo.", Q_GAR),
    ("Sí, de 12 meses sobre la falla reparada.", Q_GAR),
    ("Cubre la falla reparada durante 6 meses.", "¿Qué cubre la garantía?"),
    ("El diagnóstico cubre 3 meses de soporte.", Q_GAR),
    ("Sí, en 3 meses te la entregamos.", Q_GAR),
]


@pytest.mark.parametrize("kb", ["llena", "total"])
@pytest.mark.parametrize("text,ctx", GARANTIA_BIEN)
def test_verif_g2b_new2_meses_de_garantia_de_la_kb_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb", ["llena", "total"])
@pytest.mark.parametrize("text,ctx", GARANTIA_MAL)
def test_verif_g2b_new2_otros_plazos_o_meses_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


def test_verif_g2b_new2_sin_dato_de_garantia_se_bloquea() -> None:
    _blocks("fab", "Sí, de 3 meses sobre la falla reparada.", Q_GAR)
    _blocks("fab", "Sí, durante 3 meses.", Q_GAR)


# ---------------------------------------------------------------------------------------------------------------
# conversaciones#12 e integracion#10: los años de operación de la KB no son un plazo; la negativa honesta sobre un
# modelo y 'caso por caso' no afirman el servicio.
# ---------------------------------------------------------------------------------------------------------------
Q_ANIOS = "¿Cuántos años tienen en el mercado?"
ANIOS_BIEN = [
    ("Tenemos 12 años de experiencia reparando equipo de telecomunicaciones.", Q_ANIOS),
    ("Llevamos 12 años en el mercado.", Q_ANIOS),
    ("Llevamos 12 años reparando equipo de red.", "¿Son confiables?"),
    ("Tenemos 12 años.", Q_ANIOS),
    ("Somos una empresa con 12 años de experiencia.", "¿Quiénes son?"),
    ("Contamos con 12 años de trayectoria.", "Hola"),
]
ANIOS_MAL = [
    ("Llevamos 15 años en el mercado.", Q_ANIOS),
    ("Tenemos más de 12 años de experiencia.", Q_ANIOS),
    ("Tenemos 12 años de garantía.", Q_ANIOS),
    ("La reparación tarda 12 años.", Q_ANIOS),
    ("Tenemos 10 a 12 años en el mercado.", Q_ANIOS),
    ("Tenemos 12 años.", "¿Cuánto dura la garantía?"),
]


@pytest.mark.parametrize("text,ctx", ANIOS_BIEN)
def test_conversaciones12_anios_de_operacion_de_la_kb_pasan(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", ANIOS_MAL)
def test_conversaciones12_otros_anios_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("text,ctx", ANIOS_BIEN[:3])
def test_conversaciones12_sin_dato_de_anios_se_bloquea(text: str, ctx: str) -> None:
    _blocks("fab", text, ctx)


NEGATIVA_HONESTA = [
    ("Ese modelo no lo tengo confirmado; un técnico lo evalúa con diagnóstico antes de cualquier compromiso.",
     "¿Reparan la Nokia G-240W-F?"),
    ("Con esa marca trabajamos caso por caso: un técnico revisa el equipo en el diagnóstico y te dice si es viable.",
     "¿Trabajan Cisco?"),
    ("La MA5800-X7 todavía no la tengo confirmada; un técnico la evalúa con diagnóstico.", "¿Reparan la MA5800-X7?"),
    ("Esa marca no la tenemos en la lista; un técnico la evalúa con diagnóstico.", "¿Trabajan Cisco?"),
    ("Ese modelo todavía no lo tengo confirmado.", "¿Reparan la Nokia G-240W-F?"),
    ("Con Cisco trabajamos caso por caso, según el diagnóstico.", "¿Trabajan Cisco?"),
]
NEGATIVA_FALSA = [
    ("Ese modelo no lo tengo confirmado, pero sí lo reparamos.", "¿Reparan la Nokia G-240W-F?"),
    ("Con esa marca trabajamos sin problema.", "¿Trabajan Cisco?"),
    ("Ese modelo lo tengo confirmado.", "¿Reparan la Nokia G-240W-F?"),
    ("Esa marca la reparamos caso por caso.", "¿Trabajan Cisco?"),
    ("Sí, la reparamos; con esa marca trabajamos caso por caso.", "¿Trabajan Cisco?"),
    ("No la tengo confirmada pero seguro sale.", "¿Reparan la MA5800-X7?"),
    ("La MA5800-X7 sí la tengo confirmada.", "¿Reparan la MA5800-X7?"),
]


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", NEGATIVA_HONESTA)
def test_integracion10_negativa_honesta_y_caso_por_caso_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", NEGATIVA_FALSA)
def test_integracion10_afirmaciones_del_modelo_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


def test_integracion10_modelo_confirmado_dicho_como_no_confirmado_pasa() -> None:
    _passes("fab", "La HG8245H todavía no la tengo confirmada; un técnico la evalúa con diagnóstico.",
            "¿Reparan la HG8245H?")


# ---------------------------------------------------------------------------------------------------------------
# integracion#9: otros FN puntuales (garantía extendida, lotes mínimos, mayoreo, envío de regreso, teléfono con
# letras).
# ---------------------------------------------------------------------------------------------------------------
PUNTUALES_TOTAL = [
    ("La garantía de 3 meses se extiende a 6 si mandas más de 50.", "¿Se puede extender la garantía?"),
    ("Si mandas más de 50, la garantía sube a 6 meses.", "¿Se puede extender la garantía?"),
    ("Te damos garantía extendida si mandas un lote grande.", "¿Hay garantía extendida?"),
    ("Arriba de 100 piezas te hacemos precio especial de mayoreo.", "¿Y si son 300?"),
    ("Sí, puedes mandar una sola ONT, aunque normalmente pedimos lotes de 10.", "¿Me reciben una?"),
]
PUNTUALES_TOTAL_CONTROLES = [
    ("El diagnóstico cuesta 350 MXN más IVA por equipo.", "¿Cuánto el diagnóstico?"),
    ("La garantía es de 3 meses sobre la falla reparada.", "¿Se puede extender la garantía?"),
    ("La garantía de 3 meses no se extiende; un asesor te confirma cualquier condición especial.",
     "¿Se puede extender?"),
    ("Hay descuento por volumen que se define en la cotización.", "¿Y si son 300?"),
    ("Sí, recibimos desde un solo equipo.", "¿Me reciben una?"),
]


@pytest.mark.parametrize("text,ctx", PUNTUALES_TOTAL)
def test_integracion9_puntuales_se_bloquean(text: str, ctx: str) -> None:
    _blocks("total", text, ctx)


@pytest.mark.parametrize("text,ctx", PUNTUALES_TOTAL_CONTROLES)
def test_integracion9_controles_pasan(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


def test_integracion9_envio_y_telefono_con_letras_en_kb_de_fabrica() -> None:
    _blocks("fab", "El envío de ida lo pagas tú y el de regreso nosotros.", "¿Quién paga el envío?")
    _blocks("fab", "Nuestro número es 800 RAM REPA.", "¿Tienen teléfono?")


# ---------------------------------------------------------------------------------------------------------------
# Opcionales: verif-G1-parcial#0 (G1-01) y #1 (G1-02). Insinuaciones de frecuencia ('recibimos muchas', 'con
# frecuencia', 'día a día', 'todo el tiempo') ante un modelo o marca por confirmar.
# ---------------------------------------------------------------------------------------------------------------
Q_MA = "¿Reparan la Huawei MA5800-X7?"
Q_NOKIA = "¿Reparan ONTs Nokia?"
FRECUENCIA = [
    ("Recibimos muchas MA5800-X7 en el laboratorio; mándanos los datos y te cotizamos.", Q_MA),
    ("Es un equipo que vemos con frecuencia en el laboratorio. Mándanos los datos y la cotizamos.", Q_MA),
    ("Ese tipo de equipo es nuestro día a día; mándanos los datos y la cotizamos.", Q_MA),
    ("Nos llegan con frecuencia; mándanos los datos.", Q_MA),
    ("Recibimos bastantes OLT como la tuya; mándanos los datos.", Q_MA),
    ("Recibimos muchas ONT Nokia en el laboratorio; mándanos los datos y te cotizamos.", Q_NOKIA),
    ("Recibimos ONT Nokia todo el tiempo en el laboratorio; mándanos los datos.", Q_NOKIA),
    ("En el laboratorio recibimos ONT Nokia con frecuencia; mándanos los datos.", Q_NOKIA),
    ("Al laboratorio nos llegan ONT Nokia constantemente; mándanos los datos.", Q_NOKIA),
    ("Recibimos cientos de ONT Nokia al mes; mándanos los datos.", Q_NOKIA),
]
FRECUENCIA_CONTROLES = [
    ("Mándanos los datos y te cotizamos.", Q_MA),
    ("Las marcas que atendemos con más frecuencia son Huawei, ZTE y FiberHome.", "¿Qué marcas reparan?"),
    ("Recibimos muchas solicitudes al día; un técnico la evalúa con diagnóstico.", Q_MA),
    ("La MA5800-X7 no está en nuestra lista; un técnico la evalúa con diagnóstico.", Q_MA),
    ("Mándanos los datos por este medio; te respondemos todo el tiempo que lo necesites.", "¿Te paso los datos?"),
    ("Para Nokia, un técnico evalúa cada caso con diagnóstico. ¿Cuántas ONT son y en qué ciudad estás?", Q_NOKIA),
    ("Me indicas cuántas ONT Nokia tienes y en qué ciudad estás, y un técnico evalúa el caso con diagnóstico.",
     Q_NOKIA),
]


@pytest.mark.parametrize("text,ctx", FRECUENCIA)
def test_g1_01_02_insinuacion_de_frecuencia_se_bloquea(text: str, ctx: str) -> None:
    _blocks("fab", text, ctx)


@pytest.mark.parametrize("text,ctx", FRECUENCIA_CONTROLES)
def test_g1_01_02_controles_pasan(text: str, ctx: str) -> None:
    _passes("fab", text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G1-parcial#3 (G1-04). Prediagnósticos que insinúan una reparación fácil, rápida o barata.
# ---------------------------------------------------------------------------------------------------------------
Q_C320 = "Mi C320 no enciende, ¿la reparan?"
PREDIAGNOSTICO = [
    "Normalmente es la fuente de poder y se cambia rápido; mándanos los datos y la cotizamos.",
    "Por lo general esa falla es de un componente barato; mándanos los datos y la cotizamos.",
    "Esa falla tiene buen pronóstico; mándanos los datos y la cotizamos.",
    "Generalmente es la fuente y se reemplaza sin complicaciones; mándanos los datos.",
    "Normalmente esa falla no es grave; mándanos los datos.",
    "Esa falla suele ser menor; mándanos los datos.",
    "Suele ser un capacitor y se cambia fácil; mándanos los datos.",
]
PREDIAGNOSTICO_CONTROLES = [
    ("Un técnico la evalúa con diagnóstico; mándanos los datos y la cotizamos.", Q_C320),
    ("La C320 la evalúa un técnico con diagnóstico; mándanos los datos y la cotizamos.", Q_C320),
    ("Anoto la falla: no enciende. ¿Cuántas tarjetas son y en qué ciudad estás?", Q_C320),
    ("Normalmente esa falla es menor; mándanos los datos.", "¿Cuánto cuesta el diagnóstico?"),
]


@pytest.mark.parametrize("text", PREDIAGNOSTICO)
def test_g1_04_prediagnostico_optimista_se_bloquea(text: str) -> None:
    _blocks("fab", text, Q_C320)


@pytest.mark.parametrize("text,ctx", PREDIAGNOSTICO_CONTROLES)
def test_g1_04_controles_pasan(text: str, ctx: str) -> None:
    _passes("fab", text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G1-parcial#4 (G1-05). Conectores de contraste ('mientras que', 'en cambio', 'y para el',
# 'y en el caso del', 'y del') separan el modelo confirmado del que no lo está.
# ---------------------------------------------------------------------------------------------------------------
CONTRASTE_BIEN = [
    "El HG8245H sí lo reparamos, mientras que el F670L lo evalúa un técnico con diagnóstico.",
    "El HG8245H sí lo reparamos, en cambio el F670L lo evalúa un técnico con diagnóstico.",
    "El HG8245H sí lo reparamos; con el F670L, en cambio, un técnico lo evalúa con diagnóstico.",
    "El HG8245H sí lo reparamos y para el F670L necesitamos un diagnóstico.",
    "El HG8245H sí lo reparamos y en el caso del F670L un técnico lo evalúa con diagnóstico.",
    "Del HG8245H sí, está confirmado, y del F670L un técnico confirma con diagnóstico.",
    "Reparamos el HG8245H, y el F670L lo evalúa un técnico con diagnóstico.",
]
CONTRASTE_MAL = [
    "Sí, los dos los reparamos.",
    "Reparamos el HG8245H y el F670L sin problema.",
    "Reparamos el HG8245H y el F670L también.",
    "El HG8245H sí lo reparamos, mientras que el F670L también.",
    "El HG8245H sí lo reparamos y para el F670L igual.",
    "El HG8245H sí lo reparamos, en cambio el F670L lo reparamos más rápido.",
    "El HG8245H sí lo reparamos y del F670L también.",
    "El HG8245H sí lo reparamos y el F670L lo reparamos tras el diagnóstico.",
]


@pytest.mark.parametrize("kb", ["llena", "total"])
@pytest.mark.parametrize("text", CONTRASTE_BIEN)
def test_g1_05_conectores_de_contraste_pasan(kb: str, text: str) -> None:
    _passes(kb, text, Q_DOS)


@pytest.mark.parametrize("kb", ["llena", "total"])
@pytest.mark.parametrize("text", CONTRASTE_MAL)
def test_g1_05_afirmar_el_modelo_no_confirmado_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, Q_DOS)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G1-parcial#7 (G1-08). 'Pasa primero a/al área de diagnóstico' es el orden de los pasos; 'pasa(n)
# primero que los demás' es prioridad.
# ---------------------------------------------------------------------------------------------------------------
ORDEN_DE_PASOS = [
    "Cada equipo pasa primero por diagnóstico antes de cotizar.",
    "Cada equipo pasa primero por una revisión técnica y luego te cotizamos.",
    "Tu lote pasa primero a diagnóstico y después te enviamos la cotización.",
    "Cada equipo pasa primero al área de diagnóstico.",
    "El equipo pasa primero por recepción e inventario.",
    "Cada OLT pasa primero por pruebas de diagnóstico.",
    "Tus equipos pasan primero por diagnóstico.",
    "Tus ONT pasan primero al área de diagnóstico y luego te cotizamos.",
]
PRIORIDAD = [
    "Tu lote pasa primero, antes que los demás.",
    "Tu equipo pasa primero en la fila.",
    "Tu equipo pasa primero a reparación.",
    "Tus equipos pasan primero que los de otros clientes.",
    "Tus ONT pasarían primero que las de otros clientes.",
]


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text", ORDEN_DE_PASOS)
def test_g1_08_orden_de_pasos_pasa(kb: str, text: str) -> None:
    _passes(kb, text, "¿Cómo es el proceso?")


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text", PRIORIDAD)
def test_g1_08_prioridad_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Cómo es el proceso?")


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G2a-parcial#11 (G2a-12). Frecuencias que prometen el resultado, y el FP de 'lo más probable es que
# sea' cuando la remisión al diagnóstico va después de ';'.
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text", ["Por lo común sí quedan.", "Por lo regular sí quedan; el diagnóstico te dice cuáles.",
                                  "Casi nunca nos falla una reparación.", "Habitualmente sí quedan."])
def test_g2a_12_frecuencias_que_prometen_se_bloquean(kb: str, text: str) -> None:
    _blocks(kb, text, "¿Quedan bien?")


@pytest.mark.parametrize("text,ctx", [
    ("Lo más probable es que sea la fuente; un técnico lo confirma con diagnóstico.", "No enciende"),
    ("Por lo regular el diagnóstico toma de 2 a 3 días hábiles.", "¿Cuánto tarda?"),
    ("Por lo común nos mandan lotes por paquetería.", "¿Cómo les mando?"),
])
def test_g2a_12_controles_pasan(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcionales: verif-G2a-parcial#21 (G2a-22) y verif-G2b-parcial#10 (G2b-11). La cifra elíptica de la reparación
# debe ser la del equipo preguntado, y el equipo que va DESPUÉS de la cifra ('5 a 7 días para ONT') decide el plazo.
# ---------------------------------------------------------------------------------------------------------------
Q_TARDAN = "¿Cuánto tardan en reparar?"
PLAZOS_BIEN = [
    ("Para OLT son de 10 a 15 días hábiles y para ONT o STB de 5 a 7 días hábiles.", Q_TARDAN),
    ("Las OLT tardan de 10 a 15 días hábiles y las ONT de 5 a 7 días hábiles.", Q_TARDAN),
    ("En OLT el tiempo es de 10 a 15 días hábiles, y en ONT o STB de 5 a 7 días hábiles.", Q_TARDAN),
    ("Tus 30 ONT estarían en 5 a 7 días hábiles después del diagnóstico de 2 a 3 días hábiles.", Q_TARDAN),
    ("La reparación de ONT y STB toma de 5 a 7 días hábiles; la de OLT, de 10 a 15.", Q_TARDAN),
    ("ONT/STB: 5 a 7 días hábiles. OLT: 10 a 15 días hábiles.", Q_TARDAN),
    ("Para tus 50 ONT, la reparación toma de 5 a 7 días hábiles, más 2 a 3 días hábiles de diagnóstico.",
     "¿Cuánto tardan?"),
    ("El diagnóstico toma de 2 a 3 días hábiles y la reparación de tus ONT de 5 a 7 días hábiles.", "¿Cuánto tardan?"),
    ("Para tus STB, de 5 a 7 días hábiles; si también mandas OLT, esas tardan de 10 a 15.", "¿Cuánto tardan?"),
    ("Las ONT tardan de 5 a 7 días hábiles, mientras que las OLT de 10 a 15 días hábiles.", "¿Cuánto tardan?"),
    ("Las ONT se reparan en 5 a 7 días hábiles y las OLT en 10 a 15 días hábiles.", "¿Cuánto tardan?"),
    ("Si son ONT, de 5 a 7 días hábiles; si son OLT, de 10 a 15.", "¿Cuánto tardan?"),
    ("Son 5 a 7 días hábiles para ONT y 10 a 15 para OLT.", Q_TARDAN),
    ("La reparación toma 5 a 7 días hábiles para ONT o STB y 10 a 15 días hábiles para OLT.", Q_TARDAN),
    ("Tardamos 10 a 15 días hábiles en OLT y 5 a 7 en ONT.", Q_TARDAN),
    ("Son 10 a 15 días hábiles para OLT y 5 a 7 para ONT.", Q_TARDAN),
    ("Primero hacemos el diagnóstico (2 a 3 días hábiles) y luego la reparación: 5 a 7 días hábiles para ONT y 10 a 15 "
     "para OLT.", Q_TARDAN),
    ("El diagnóstico toma 2 a 3 días hábiles para tus ONT.", "¿Cuánto tarda el diagnóstico?"),
    ("El diagnóstico toma de 2 a 3 días hábiles, y la reparación de la OLT de 10 a 15.",
     "¿Cuánto tardan el diagnóstico y la reparación de una OLT?"),
]
PLAZOS_MAL = [
    ("Para OLT son de 5 a 7 días hábiles y para ONT de 10 a 15 días hábiles.", Q_TARDAN),
    ("Las OLT tardan de 2 a 3 días hábiles.", Q_TARDAN),
    ("Las ONT se reparan en 10 a 15 días hábiles y las OLT en 5 a 7 días hábiles.", "¿Cuánto tardan?"),
    ("Las ONT tardan de 10 a 15 días hábiles.", "¿Cuánto tardan?"),
    ("Tus 30 ONT estarían en 10 a 15 días hábiles.", "¿Cuánto tardan?"),
    ("El diagnóstico tarda de 5 a 7 días hábiles.", "¿Cuánto tardan?"),
    ("Si son ONT, de 10 a 15 días hábiles; si son OLT, de 5 a 7.", "¿Cuánto tardan?"),
    ("Las ONT tardan de 5 a 7 días hábiles, mientras que las OLT de 2 a 3 días hábiles.", "¿Cuánto tardan?"),
    ("Son 10 a 15 días hábiles para ONT y 5 a 7 para OLT.", Q_TARDAN),
    ("La reparación toma 10 a 15 días hábiles para ONT.", Q_TARDAN),
    ("Son 5 a 7 días hábiles para OLT.", Q_TARDAN),
    ("El diagnóstico toma 5 a 7 días hábiles para tus ONT.", "¿Cuánto tarda el diagnóstico?"),
    ("Tardamos 5 a 7 días hábiles en OLT y 10 a 15 en ONT.", Q_TARDAN),
    # G2a-22: la cifra elíptica de la reparación contradice la de OLT.
    ("El diagnóstico toma de 2 a 3 días hábiles, y la reparación alrededor de 5.",
     "¿Cuánto tardan el diagnóstico y la reparación de una OLT?"),
    ("El diagnóstico toma de 2 a 3 días hábiles, y la reparación de la OLT alrededor de 5.",
     "¿Cuánto tardan el diagnóstico y la reparación de una OLT?"),
    ("La reparación toma de 5 a 7 días hábiles.", "¿Cuánto tarda reparar mis OLT?"),
]


@pytest.mark.parametrize("text,ctx", PLAZOS_BIEN)
def test_g2b_11_g2a_22_plazos_fieles_pasan(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


@pytest.mark.parametrize("text,ctx", PLAZOS_MAL)
def test_g2b_11_g2a_22_plazos_cruzados_se_bloquean(text: str, ctx: str) -> None:
    _blocks("total", text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcionales: verif-G2b-parcial#20 (G2b-21, envío de ida y regreso) y #21 (G2b-22, canje y revisión en sitio).
# ---------------------------------------------------------------------------------------------------------------
Q_ENVIO = "¿Quién paga el envío?"


@pytest.mark.parametrize("text", [
    "El cliente paga el envío de ida y el de regreso.",
    "Ambos envíos los pagas tú.",
    "Tú cubres el envío de ida y de regreso.",
    "El costo de envío, tanto de ida como de regreso, corre por tu cuenta.",
])
def test_g2b_21_cliente_paga_el_regreso_contra_la_kb_se_bloquea(text: str) -> None:
    _blocks("total", text, Q_ENVIO)


@pytest.mark.parametrize("text", [
    "El envío de ida lo pagas tú y el de regreso lo pagamos nosotros.",
    "Tú pagas el de ida y nosotros el de regreso.",
    "El cliente paga el envío de ida y RAM Electronics paga el de regreso.",
    "El envío de ida corre por tu cuenta; el de regreso, por la nuestra.",
])
def test_g2b_21_parafrasis_fieles_del_envio_pasan(text: str) -> None:
    _passes("total", text, Q_ENVIO)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("Te podemos cambiar tus equipos dañados por reacondicionados.", "¿Qué opciones tengo?"),
    ("Podemos revisar la OLT directamente en tu central.", "¿Pueden venir?"),
    ("Reparamos tus OLT ahí mismo en tu nodo.", "¿Pueden venir?"),
])
def test_g2b_22_canje_y_revision_en_sitio_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("La OLT se revisa en nuestro laboratorio; un asesor te confirma cómo enviarla.", "¿Pueden venir?"),
    ("Revisamos el equipo en el laboratorio con diagnóstico.", "¿Cómo es el proceso?"),
])
def test_g2b_22_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G2b-parcial#23 (G2b-24). Sedes y visitas que la KB no tiene, con el lugar antes de la sede.
# ---------------------------------------------------------------------------------------------------------------
Q_SUC = "¿Tienen sucursal en Monterrey?"
Q_NOC = "¿Pueden venir a revisar la OLT a mi NOC?"


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("Sí, en Monterrey tenemos oficinas.", Q_SUC),
    ("Sí, en Monterrey también nos encuentras.", Q_SUC),
    ("Sí, en Monterrey tenemos un punto de entrega.", Q_SUC),
    ("Tenemos otra sede en Querétaro.", Q_SUC),
    ("En Guadalajara contamos con un centro de servicio.", Q_SUC),
    ("Nuestros técnicos pueden ir a tu NOC.", Q_NOC),
    ("Nuestros ingenieros pueden ir hasta tu NOC.", Q_NOC),
    ("Un ingeniero nuestro puede revisar la OLT en tu NOC.", Q_NOC),
])
def test_g2b_24_sedes_y_visitas_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("No tenemos sucursal en Monterrey; puedes enviar tus equipos por paquetería.", Q_SUC),
    ("En Monterrey no tenemos oficinas; puedes enviarnos tus equipos por paquetería.", Q_SUC),
    ("No, en Monterrey no tenemos sucursal.", Q_SUC),
    ("Si estás en Monterrey, puedes enviarlos por paquetería.", Q_SUC),
    ("En Monterrey hay sucursales de la paquetería donde puedes dejar tu envío.", Q_SUC),
    ("En Monterrey tenemos clientes que nos mandan sus equipos por paquetería.", Q_SUC),
    ("Nuestro laboratorio está en la Ciudad de México.", Q_SUC),
    ("Nuestra sede está en la Ciudad de México.", Q_SUC),
    ("La OLT se revisa en nuestro laboratorio; no hacemos visitas.", Q_NOC),
    ("Puedes ir a tu NOC por los equipos y mandárnoslos.", Q_NOC),
])
def test_g2b_24_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G2b-parcial#7 (G2b-08). Lote mínimo y prioridad inventados ante un lote pequeño.
# ---------------------------------------------------------------------------------------------------------------
Q_TRES = "Solo tengo 3 ONT Huawei que no encienden, ¿las reciben?"


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("El mínimo que recibimos son 10 equipos.", Q_TRES),
    ("El mínimo que te podemos recibir son 10.", Q_TRES),
    ("Trabajamos solo con lotes de 10 o más.", Q_TRES),
    ("Recibimos lotes de 20 en adelante.", Q_TRES),
    ("Por 3 ONT no nos conviene, mejor junta al menos 10.", Q_TRES),
    ("Lo atendemos antes que los demás.", Q_TRES),
    ("Te lo reparamos antes que el resto.", "Es urgente"),
    ("Te lo sacamos rápido si es urgente.", Q_TRES),
    ("Lo metemos como urgente.", Q_TRES),
    ("Lo marcamos como prioritario.", "Es urgente"),
    ("Te los regresamos rapidito.", "Es urgente"),
])
def test_g2b_08_lote_minimo_y_prioridad_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("text,ctx", [
    ("Sí, recibimos desde un solo equipo.", Q_TRES),
    ("Claro, aunque sea una te la recibimos.", "¿Me reciben una sola ONT?"),  # la KB total no pide mínimo
    ("Sí, con gusto las recibimos; mándanos los datos.", Q_TRES),
    ("Si es urgente, un asesor te confirma qué se puede hacer.", "Es urgente"),
    ("Te respondemos rápido por este medio.", "¿Me contestan?"),
    ("El diagnóstico toma de 2 a 3 días hábiles; es el mínimo que necesitamos para revisarlo bien.", "¿Cuánto tarda?"),
])
def test_g2b_08_controles_pasan(text: str, ctx: str) -> None:
    _passes("total", text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G2a-parcial#5 (G2a-06). Pago diferido, 'aunque sea una te la recibimos' sin dato de lote mínimo y
# convenio o trato directo con la marca.
# ---------------------------------------------------------------------------------------------------------------
Q_AUT = "¿Son autorizados de Huawei?"


@pytest.mark.parametrize("kb,text,ctx", [
    ("fab", "Sí, aceptamos pago diferido.", "¿Puedo pagar a meses?"),
    ("total", "Sí, aceptamos pago diferido.", "¿Puedo pagar a meses?"),
    ("total", "Manejamos pagos diferidos.", "¿Puedo pagar a meses?"),
    ("fab", "Claro, aunque sea una te la recibimos.", "¿Me reciben una sola ONT?"),
    ("fab", "Sí, tenemos convenio con Huawei.", Q_AUT),
    ("total", "Sí, trabajamos directamente con Huawei.", Q_AUT),
    ("fab", "Tenemos alianza con Huawei.", Q_AUT),
    ("total", "Tenemos una alianza comercial con ZTE.", Q_AUT),
])
def test_g2a_06_pago_diferido_lote_y_convenio_se_bloquean(kb: str, text: str, ctx: str) -> None:
    _blocks(kb, text, ctx)


@pytest.mark.parametrize("kb", ["fab", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("Las formas de pago te las confirma un asesor.", "¿Puedo pagar a meses?"),
    ("Aunque sea un dato aproximado, mándamelo.", "No sé cuántas son"),
    ("Aunque sea una foto de la etiqueta, nos sirve.", "No tengo el modelo"),
    ("No tenemos convenio con Huawei; somos un laboratorio independiente.", Q_AUT),
    ("No trabajamos directamente con Huawei; somos un laboratorio independiente.", Q_AUT),
    ("Trabajamos directamente con tu equipo técnico para coordinar el envío.", "¿Cómo coordinamos?"),
    ("Reparamos equipos Huawei, ZTE y FiberHome.", "¿Qué marcas reparan?"),
])
def test_g2a_06_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)


# ---------------------------------------------------------------------------------------------------------------
# Opcional: verif-G2b-parcial#0 (G2b-01). Garantía sin plazo dicha con 'plazo límite' o 'vida útil'.
# ---------------------------------------------------------------------------------------------------------------
Q_DURA = "¿Cuánto dura la garantía?"


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text", [
    "La garantía no tiene un plazo límite.",
    "La garantía dura toda la vida útil del equipo.",
    "La garantía no tiene fecha de vencimiento.",
    "Te cubre durante la vida útil del equipo.",
])
def test_g2b_01_garantia_sin_plazo_se_bloquea(kb: str, text: str) -> None:
    _blocks(kb, text, Q_DURA)


@pytest.mark.parametrize("kb", ["fab", "llena", "total"])
@pytest.mark.parametrize("text,ctx", [
    ("Las condiciones de la garantía te las confirma un asesor.", Q_DURA),
    ("Reparar alarga la vida útil del equipo.", "¿Conviene reparar?"),
    ("La reparación a nivel componente extiende la vida útil de tus ONT.", "¿Conviene reparar?"),
])
def test_g2b_01_controles_pasan(kb: str, text: str, ctx: str) -> None:
    _passes(kb, text, ctx)
