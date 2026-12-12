"""Mensajes fijos del agente (escritos a mano, nunca generados).

Son las respuestas seguras que se usan cuando el guardarraíl bloquea un texto del modelo, y los mensajes del flujo de
captura de leads. Ninguno afirma precios, plazos ni modelos: una prueba los pasa todos por el guardarraíl.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from app.knowledge import KnowledgeBase
from app.textnorm import strip_accents

# Orden y redacción de los 5 datos del lead.
LEAD_FIELDS: list[tuple[str, str, str]] = [
    # (campo, etiqueta para el resumen, pregunta al prospecto)
    ("equipment_type", "Tipo de equipo", "Tipo de equipo (OLT, ONT o STB)"),
    ("brand_model", "Marca y modelo", "Marca y modelo (como aparecen en la etiqueta)"),
    ("quantity", "Cantidad", "Cantidad de unidades o tamaño del lote"),
    ("symptoms", "Falla o síntomas", "Falla principal o síntomas"),
    ("location", "Ciudad y estado", "Ciudad y estado donde están los equipos"),
]
FIELD_LABELS = {k: label for k, label, _ in LEAD_FIELDS}
FIELD_QUESTIONS = {k: q for k, _, q in LEAD_FIELDS}


def greeting_prefix(kb: KnowledgeBase) -> str:
    return (f"Hola, soy el asistente virtual de {kb.company_name} (respuestas automáticas con IA). "
            "Si en algún momento prefieres hablar con una persona, escribe *asesor*.")


def _mid_sentence(question: str) -> str:
    """La pregunta a media oración: solo la primera letra en minúscula, para conservar las siglas (OLT, ONT, STB)."""
    return question[:1].lower() + question[1:]


def capture_prompt(missing: list[str], first_time: bool) -> str:
    """Pide los datos que faltan. Al iniciar la captura muestra la lista completa (se puede contestar todo en un
    mensaje, incluso numerado); después pregunta uno a la vez, para que la respuesta libre corresponda al dato que se
    pidió."""
    if not missing:
        return ""
    if len(missing) == 1:
        return f"Solo me falta un dato: {_mid_sentence(FIELD_QUESTIONS[missing[0]])}."
    if not first_time:
        return f"Me faltan {len(missing)} datos. Empecemos por este: {_mid_sentence(FIELD_QUESTIONS[missing[0]])}."
    intro = "Para preparar tu cotización necesito estos datos (puedes enviarlos en un solo mensaje, con su número):"
    lines = [f"{i}. {FIELD_QUESTIONS[k]}" for i, k in enumerate(missing, 1)]
    return intro + "\n" + "\n".join(lines)


def kept_values(conflicts: list[tuple[str, object]]) -> str:
    """El mensaje traía otro valor para un dato ya capturado que no se había pedido: se conserva el anterior. Sin
    'correcto' ni 'sí' junto al modelo: el guardarraíl los leería como confirmación de servicio."""
    items = "; ".join(f"{FIELD_LABELS[k].lower()}: {v}" for k, v in conflicts)
    return (f"Conservo lo que ya tenía registrado ({items}). Si quieres cambiarlo, escribe *corrijo* seguido del "
            "nuevo valor.")


def conflicting_values(conflicts: list[tuple[str, object, object]]) -> str:
    """El mensaje trae otro valor para un dato ya capturado: no se cambia y se dice cómo cambiarlo. Cada conflicto es
    (campo, valor registrado, valor del mensaje)."""
    items = "; ".join(f"{FIELD_LABELS[k].lower()}: tenía «{old}» y en tu mensaje aparece «{new}»"
                      for k, old, new in conflicts)
    example = conflicts[0][2] if conflicts else ""
    if conflicts and conflicts[0][0] == "quantity" and str(example).strip().isdigit():
        example = f"{example} equipos"  # G2a-23: 'corrijo, 30' a secas se leería como precio
    return (f"Veo un dato distinto al que ya tenía ({items}). No lo cambié. Si el nuevo es el que va, escribe *corrijo* "
            f"seguido del nuevo valor (por ejemplo: corrijo, {example}).")


def dispute_still_open(field_name: str, old: object, new: object, *, holding: bool = False) -> str:
    """Conflicto a media captura que el cliente todavía no decide ('no sé si 20 o 30'). Si el registro sigue detenido,
    la confirmación se pide aparte; si no, se dice qué valor se conserva y cómo cambiarlo."""
    label = FIELD_LABELS[field_name].lower()
    head = f"Todavía no me queda claro ese dato ({label}): tenía «{old}» y mencionaste «{new}»."
    if holding:
        return head
    example = f"{new} equipos" if field_name == "quantity" and str(new).strip().isdigit() else new
    return (f"{head} Por ahora conservo «{old}»; si va el otro, escribe *corrijo* seguido del valor (por ejemplo: "
            f"corrijo, {example}).")


def confirm_before_saving() -> str:
    """Con un dato en conflicto, el lead no se registra hasta que el cliente diga cuál va."""
    return ("Antes de registrar tu solicitud, confírmame ese dato: escribe el valor que va o, si lo que tengo está bien, "
            "responde *ok*.")


def which_type_first(types: list[str]) -> str:
    """El cliente mencionó varios tipos de equipo cuando se le pidió el tipo: se registra un lote a la vez."""
    joined = " o ".join([", ".join(types[:-1]), types[-1]]) if len(types) > 1 else (types[0] if types else "")
    return (f"Registremos un lote a la vez: ¿cuál cotizamos primero, {joined}? Después puedes escribir *cotizar* para "
            "registrar el otro.")


def mixed_lot_noted(types: list[str]) -> str:
    return f"Lo anoto como un lote mixto ({' y '.join(types)})."


def already_have() -> str:
    return "Ese dato ya lo tengo registrado."


def not_identified() -> str:
    return "No identifiqué en tu mensaje el dato que te pedí."


def offer_human_for_field(field: str) -> str:
    """Tras dos intentos sin el dato pedido: salida a una persona y se sigue con lo demás."""
    return (f"Si se te complica darme ese dato ({FIELD_LABELS[field].lower()}), escribe *asesor* y una persona te "
            "ayuda; mientras tanto, sigamos con lo demás.")


def question_without_answer() -> str:
    """Pregunta sin respuesta en la KB local: no se finge que se anotó algo ni se inventa la respuesta."""
    return "No tengo ese dato confirmado. Si quieres que te lo responda una persona, escribe *asesor*."


def handoff_capture_intro() -> str:
    return "Mientras tanto, si me compartes estos datos, el asesor tendrá todo listo."


def privacy_notice(kb: KnowledgeBase) -> str:
    """Aviso de privacidad simplificado antes de pedir datos por WhatsApp (LFPDPPP 2025, art. 16 fr. II). Solo
    menciona responsable, domicilio, contacto ARCO y liga cuando la KB los tiene; nunca muestra marcadores."""
    controller = kb.known("privacy.data_controller") or kb.company_name
    address = kb.known("location.address")
    who = f"{controller} ({address})" if address else controller
    text = (f"Aviso de privacidad: {who} usará tus datos (los de tus equipos, tu ciudad y tu número de WhatsApp) "
            "solo para preparar tu cotización y darte seguimiento.")
    arco = kb.known("privacy.arco_contact")
    if arco:
        text += f" Para limitar su uso o ejercer tus derechos ARCO escribe a {arco}."
    url = kb.known("privacy.notice_url")
    text += f" Aviso integral: {url}" if url else " Puedes pedir el aviso de privacidad integral a tu asesor."
    return text


def unconfirmed_model_note(models: list[str]) -> str:
    joined = ", ".join(models)
    plural = len(models) > 1
    return (f"Nota: {'los modelos' if plural else 'el modelo'} {joined} no {'están' if plural else 'está'} en nuestra lista "
            "de modelos confirmados, así que no puedo asegurarte la reparación; un técnico evaluará la viabilidad con "
            "diagnóstico antes de cualquier compromiso.")


def lead_confirmation(folio: str, slots: dict[str, object], unconfirmed: list[str]) -> str:
    lines = [f"Listo, registré tu solicitud con folio *{folio}*:"]
    for key, label, _ in LEAD_FIELDS:
        lines.append(f"• {label}: {slots.get(key)}")
    lines.append("Un asesor revisará la información y te contactará por este medio para continuar con la cotización.")
    if unconfirmed:
        lines.append(unconfirmed_model_note(unconfirmed))
    return "\n".join(lines)


def already_registered(folio: str) -> str:
    return (f"Tu solicitud con folio *{folio}* ya está registrada y un asesor te contactará por este medio. "
            "Si quieres cotizar otro lote, escribe *cotizar*.")


def registered_no_changes(folio: str) -> str:
    # Ronda 4: *cotizar* solo para un lote distinto; para corregir este lote, *asesor* (cotizar de nuevo el mismo lote
    # con otro dato dejaba dos solicitudes activas).
    return (f"Tu solicitud con folio *{folio}* ya quedó registrada con los datos que te confirmé y desde aquí no puedo "
            "modificarla. Si un dato cambió, escribe *asesor* para que una persona lo corrija contigo. Si se trata de "
            "otro lote distinto, escribe *cotizar* para registrarlo aparte.")


def capture_cancelled() -> str:
    return "Sin pendientes, cancelé la solicitud. Si más adelante quieres cotizar, escribe *cotizar*."


def capture_cancelled_keep_lead(folio: str) -> str:
    """Se canceló la captura de otro lote, pero la solicitud anterior sigue activa."""
    return (f"Listo, cancelé la cotización en curso. Tu solicitud con folio *{folio}* sigue activa; si también quieres "
            "cancelarla, escribe *cancelar*.")


def lead_cancelled(folio: str, notified: bool = True) -> str:
    """Solicitud cancelada. Sin 'avisé al equipo comercial' si el aviso no llegó a ningún canal que lea una persona."""
    if not notified:
        return (f"Listo, cancelé tu solicitud con folio *{folio}*, pero no pude avisar al equipo comercial en este "
                "momento por un problema técnico. Si fue un error, escribe *reactivar*; si más adelante quieres "
                "cotizar otro lote, escribe *cotizar*.")
    return (f"Listo, cancelé tu solicitud con folio *{folio}* y avisé al equipo comercial. Si fue un error, escribe "
            "*reactivar*; si más adelante quieres cotizar otro lote, escribe *cotizar*.")


def confirm_cancel(folio: str | None) -> str:
    """Cancelación ambigua ('no gracias', 'mejor no', 'ya no') o que solo entendió el modelo: se pregunta en lugar de
    cancelar o de afirmar una cancelación que no se hizo."""
    if folio:
        return f"¿Quieres cancelar tu solicitud con folio *{folio}*? Si es así, escribe *cancelar*."
    return "¿Quieres cancelar la cotización en curso? Si es así, escribe *cancelar*; si no, seguimos con tus datos."


def capture_kept() -> str:
    """Ronda 8 (r7v-int-03): 'No' a '¿Quieres cancelar la cotización en curso?'."""
    return "Perfecto, no cancelé nada: seguimos con tu cotización."


def offer_declined(folio: str) -> str:
    """'No gracias' a la oferta de cotizar otro lote: no se cancela nada y se dice cómo cancelar si eso quería."""
    return (f"Entendido, no registro otro lote. Tu solicitud con folio *{folio}* sigue activa; si lo que quieres es "
            "cancelarla, escribe *cancelar*.")


def cancel_kept(folio: str) -> str:
    """'No' a '¿Quieres cancelar tu solicitud?'."""
    return f"Perfecto, no cancelé nada: tu solicitud con folio *{folio}* sigue activa."


def _folios(folio: str | list[str]) -> list[str]:
    return [folio] if isinstance(folio, str) else [f for f in folio if f]


def _folio_list(folios: list[str]) -> str:
    """'*RAM-000001*', '*RAM-000001* y *RAM-000002*', '*RAM-000001*, *RAM-000002* y *RAM-000003*'."""
    marked = [f"*{f}*" for f in folios]
    return marked[0] if len(marked) == 1 else ", ".join(marked[:-1]) + f" y {marked[-1]}"


def lead_reactivated(folio: str | list[str], notified: bool = True, *, preference: bool = False) -> str:
    """El prospecto se retractó de la cancelación: la solicitud vuelve a estar activa y ventas lo sabe. Si el aviso no
    llegó a nadie, no se dice 'avisé' ni que un asesor lo contactará. Ronda 5: con varias solicitudes (las que canceló
    una baja) se nombran todas; con una preferencia de contacto ('sí, pero no me llamen'), no se promete contacto 'por
    este medio': se dice que ventas recibió la preferencia tal como la escribió."""
    folios = _folios(folio)
    several = len(folios) > 1
    what = (f"tus solicitudes con folio {_folio_list(folios)}" if several
            else f"tu solicitud con folio {_folio_list(folios)}")
    if not notified:
        return (f"Listo, reactivé {what}, pero no pude avisar al equipo comercial en este momento por un problema "
                f"técnico. Por favor escribe *asesor* más tarde para que una persona {'las' if several else 'la'} "
                "retome.")
    if preference:
        return (f"Listo, reactivé {what} y avisé al equipo comercial, con tu preferencia de contacto tal como la "
                "escribiste.")
    return (f"Listo, reactivé {what} y avisé al equipo comercial. Un asesor revisará la información y te contactará "
            "por este medio para continuar con la cotización.")


def confirm_reactivation(folio: str | list[str]) -> str:
    """Respuesta que puede ser retractarse o lo contrario ('No fue error') o, tras una baja, una retractación sin
    *reactivar*: se pregunta antes de reactivar. Ronda 5: tras una baja que canceló varias, se ofrecen todas."""
    folios = _folios(folio)
    if len(folios) > 1:
        return (f"Tus solicitudes con folio {_folio_list(folios)} están canceladas. ¿Quieres reactivarlas? Si es así, "
                "escribe *reactivar*; si no, las dejo canceladas.")
    return (f"Tu solicitud con folio {_folio_list(folios)} está cancelada. ¿Quieres reactivarla? Si es así, escribe "
            "*reactivar*; si no, la dejo cancelada.")


def reactivation_unclear(folio: str | list[str]) -> str:
    """Ronda 5: la respuesta a '¿Quieres reactivarla?' no se entendió ('sí, pero no sé', 'ok'): se vuelve a preguntar
    en lugar de soltar la ayuda general (y de perder la pregunta)."""
    several = len(_folios(folio)) > 1
    return (f"No me quedó claro si quieres reactivar{'las' if several else 'la'}. " + confirm_reactivation(folio))


def cancel_stays(folio: str | list[str]) -> str:
    """El prospecto pide que la solicitud siga cancelada ('No la reactiven', 'Sí, que siga cancelada')."""
    folios = _folios(folio)
    if len(folios) > 1:
        return (f"Entendido, tus solicitudes con folio {_folio_list(folios)} siguen canceladas. Si más adelante "
                "quieres cotizar, escribe *cotizar*.")
    return (f"Entendido, tu solicitud con folio {_folio_list(folios)} sigue cancelada. Si más adelante quieres "
            "cotizar, escribe *cotizar*.")


def lead_is_cancelled(folio: str) -> str:
    """Con la solicitud cancelada, el bot no puede decir que sigue activa."""
    return (f"Tu solicitud con folio *{folio}* está cancelada. Si fue un error y quieres retomarla, escribe "
            "*reactivar*; para cotizar otro lote, escribe *cotizar*.")


def opt_out_ack(folio: str | list[str] | None, notified: bool = False, *, already: bool = False) -> str:
    """Baja: el prospecto pidió que no lo contacten. Sin promesas: solo lo que se hizo (cancelar sus solicitudes,
    avisar al equipo comercial). Ronda 4: 'avisé' solo si el aviso 'NO CONTACTAR' llegó a un canal que lee una persona;
    si no, se le pide repetir la baja más tarde. `already`: ya se había avisado y no había nada nuevo que cancelar."""
    folios = [folio] if isinstance(folio, str) else [f for f in (folio or []) if f]
    if len(folios) > 1:
        done = "Cancelé tus solicitudes con folio " + ", ".join(f"*{f}*" for f in folios[:-1]) + f" y *{folios[-1]}*"
    elif folios:
        done = f"Cancelé tu solicitud con folio *{folios[0]}*"
    else:
        done = ""
    later = "Si más adelante quieres cotizar, escribe *cotizar*."
    if already:
        return ("Entendido, ya tenía anotado que no quieres que te contacten y el equipo comercial ya está avisado. "
                + later)
    if notified:
        if done:
            return f"Entendido. {done} y avisé al equipo comercial que no quieres que te contacten. {later}"
        return f"Entendido, avisé al equipo comercial que no quieres que te contacten. {later}"
    retry = ("no pude avisar al equipo comercial en este momento por un problema técnico. Por favor escribe *no me "
             "contacten* de nuevo más tarde.")
    if done:
        return f"Entendido. {done}, pero {retry}"
    return f"Entendido, anoté que no quieres que te contacten, pero {retry}"


def opt_out_handoff_check() -> str:
    """Ronda 5: con una baja vigente, un mensaje que puede pedir asesor o solo agradecer ('Ok asesor, gracias', 'Sí,
    asesor') no la levanta: no se avisa a nadie y se dice cómo pedirlo. Sin promesas de contacto."""
    return ("Antes me pediste que no te contactemos, así que no avisé a ningún asesor. Si ahora sí quieres hablar con "
            "uno, escribe *asesor*.")


def contact_preference_noted(folio: str | None, notified: bool) -> str:
    """Preferencia de canal, número u horario ('No me llamen, solo mándenme la cotización'): no es una baja. Se le pasó
    el mensaje a ventas tal cual (solo se dice si llegó)."""
    still = f" Tu solicitud con folio *{folio}* sigue activa." if folio else ""
    if notified:
        return f"Entendido, le pasé tu mensaje al equipo comercial tal como lo escribiste.{still}"
    return ("No pude pasarle tu mensaje al equipo comercial en este momento por un problema técnico. Por favor "
            f"escríbelo de nuevo más tarde.{still}")


def extra_lot_later(types: list[str] | None = None, registered: bool = False) -> str:
    """El prospecto menciona otro lote a media captura ('también tenemos 50 STB'): se registra uno a la vez. No se dice
    que se anotó: el otro lote no queda en ninguna solicitud hasta que escriba *cotizar*."""
    which = f" ({' y '.join(types)})" if types else ""
    if registered:
        return f"Para cotizar el otro lote que mencionaste{which}, escribe *cotizar* y lo registramos aparte."
    return (f"Veo que también tienes otro lote{which}. Registremos primero este y, al terminar, escribe *cotizar* para "
            "registrar el otro aparte.")


def nothing_to_cancel(advisor: bool = False) -> str:
    """Ronda 6 (r5-G1-integrador#3): con `advisor=True` (la respuesta prometía contacto y no se avisó a nadie, p. ej.
    tras un aviso de asesor fallido) también se dice cómo pedir a una persona."""
    if advisor:
        return ("No tienes una solicitud en curso y todavía no se avisó a un asesor. Si quieres que una persona te "
                "atienda, escribe *asesor*; si quieres cotizar, escribe *cotizar*.")
    return "No tienes una solicitud en curso. Si más adelante quieres cotizar, escribe *cotizar*."


def folio_reminder(folio: str) -> str:
    return f"Tu solicitud con folio *{folio}* sigue registrada. Si quieres cotizar otro lote, escribe *cotizar*."


def folios_reminder(folios: list[str]) -> str:
    """Ronda 5: '¿Cuál es mi folio?' con una o varias solicitudes activas."""
    if len(folios) == 1:
        return folio_reminder(folios[0])
    joined = ", ".join(f"*{f}*" for f in folios[:-1]) + f" y *{folios[-1]}*"
    return f"Tus solicitudes con folio {joined} siguen registradas. Si quieres cotizar otro lote, escribe *cotizar*."


def contact_preference_captured(registered: bool = False) -> str:
    """Ronda 5: preferencia o dato de contacto escrito durante la captura ('No me llamen, mándenme la cotización por
    correo'). No se avisa sola: viaja en el resumen de la solicitud, así que se dice eso y nada más."""
    if registered:
        return "Tu preferencia de contacto quedó anotada en la solicitud para el equipo comercial."
    return ("Anoto tu preferencia de contacto; el equipo comercial la verá junto con tu solicitud cuando quede "
            "registrada.")


def folio_not_found_in_capture() -> str:
    """Ronda 5: folio que no es del contacto a media captura: sin 'escribe *cotizar*' (ya está cotizando)."""
    return "No encuentro una solicitud registrada con ese folio. Sigamos con los datos de tu cotización."


def handoff(kb: KnowledgeBase) -> str:
    return (f"Con gusto. Avisé a un asesor de {kb.company_name} para que continúe la conversación contigo por este medio.")


def handoff_already(kb: KnowledgeBase) -> str:
    """Segunda petición de asesor sin aviso nuevo (ya se avisó hace poco): no dice 'Avisé'."""
    return (f"Tu petición de hablar con un asesor de {kb.company_name} ya está registrada; te contactará por este medio.")


def handoff_failed() -> str:
    """El aviso al equipo falló: no se afirma que alguien fue avisado."""
    return ("No pude avisar a un asesor en este momento por un problema técnico. Por favor escribe *asesor* de nuevo "
            "más tarde.")


def non_text_received() -> str:
    # No implica que una persona ya vio el archivo: las fotos no se revisan; se piden por escrito o a una persona.
    return ("Por ahora solo puedo leer mensajes de texto, así que no puedo ver archivos, fotos ni audios. Descríbeme por "
            "escrito el equipo y la falla; si quieres enviárselos a una persona, escribe *asesor*.")


def rate_limited() -> str:
    return ("Recibí muchos mensajes seguidos y voy a pausar mis respuestas un momento. Vuelve a escribirme más tarde; "
            "si necesitas a una persona, escribe *asesor*.")


def processing_error() -> str:
    return ("No pude procesar tu mensaje por un problema técnico. Por favor envíalo de nuevo más tarde; si prefieres "
            "hablar con una persona, escribe *asesor*.")


def default_help(kb: KnowledgeBase) -> str:
    # Sin "reparamos": junto a un modelo no confirmado que el cliente acaba de escribir, el guardarraíl lo leería
    # como afirmación de servicio para ese modelo.
    return (f"{kb.company_name} se dedica a la reparación a nivel componente de OLT, ONT y STB, y al "
            "reacondicionamiento de ONT y STB, para ISPs, cableras e integradores. Puedo resolver dudas sobre el "
            "servicio o tomar los datos de tus equipos para una cotización. ¿Qué necesitas?")


# ------------------------------------------------------------------------------------------ respuestas seguras
# Ronda 8 (r7gb-pago-tema-olt-01): forma de pago en una pregunta; la tarjeta de un equipo no cuenta.
_PAY_FORM = (r"(?:tarjeta\w*+(?!\s+(?:de\s+(?:(?:la|las|una)\s+)?)?(?:olts?|pon|gpon|epon|xgs\w*|control\w*|servicio|"
             r"red|linea|uplink|madre|chasis|ma\d\w*|h80\w*|huawei|zte|fiberhome)\b|\s+sueltas?\b)|efectivo|"
             r"transferencia|deposito|cheque|paypal|spei|vales|oxxo|terminal(?!\s+(?:optica|de\s+linea|olt)))")
# Ronda 8 (r7gb-readme-cita-02): un valor de formas de pago con cifras, proporciones o plazos ('5 días hábiles después
# de la entrega', 'un anticipo de la mitad') no se cita: el guardarraíl no reconoce todos esos plazos.
_PAY_QUOTE_FIGURE_RE = re.compile(r"\d|%|\b(?:mitad|tercio|porcentaje|ciento|dias?|semanas?|horas?|habiles|"
                                  r"quincenas?|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|quince|"
                                  r"veinte|treinta|cuarenta|cincuenta|sesenta|noventa|cien|mil)\b")
# Tema de la pregunta del cliente (texto sin acentos, en minúsculas), en orden: el primero que coincide manda. La
# plantilla de reemplazo contesta lo que se preguntó, no la regla que se violó ('¿qué garantía tienen?' con un
# 'garantía de 6 meses' inventado viola 'plazo', pero se contesta con la plantilla de garantía).
_TOPIC_RES: list[tuple[str, re.Pattern[str]]] = [
    ("contacto", re.compile(r"\b(?:cuando|a\s+que\s+hora|en\s+cuanto\s+tiempo)\b[^?]{0,25}\b(?:me|nos)\s+(?:contact\w*|"
                            r"llam\w*|escrib\w*|respond\w*|busc\w*|marc\w*|atiend\w*)|\b(?:me|nos)\s+(?:van\s+a|vas\s+a|"
                            r"va\s+a)\s+(?:contactar|llamar|escribir|responder|marcar)|\bcuando\s+(?:me\s+)?(?:contestan|"
                            r"responden)|\btelefono\b|\bnumero\s+(?:de\s+)?(?:contacto|telefono|whatsapp)")),
    ("garantia", re.compile(r"\bgarantia|\bcobertura|\bcubre[n]?\b|\bvuelve[n]?\s+a\s+fallar|\bfalla[n]?\s+(?:otra\s+vez|"
                            r"de\s+nuevo)")),
    ("descuento", re.compile(r"\bdescuento|\bpromocion|\bmayoreo|\bpor\s+volumen|\bprecio\s+especial|\bmas\s+barato\s+si|"
                             r"\bsi\s+(?:son|mando|mandamos|envio|enviamos)\s+(?:mas|muchos)")),
    ("promesa", re.compile(r"\bporcentaje|\bque\s+tanto|\btasa\b|\befectividad|\bprobabilidad|\bcuant[oa]s\s+(?:\w+\s+)?"
                           r"(?:recuperan|reparan|salen|quedan)|\b(?:si|seguro\s+que)\s+(?:quedan?|funcionan?|sirven?|"
                           r"jalan?)\b|\bquedan?\s+(?:bien|como\s+nuev)|\bgarantiza")),
    ("horario", re.compile(r"\bhorario|\ba\s+que\s+hora|\bhasta\s+que\s+hora|\babren\b|\bcierran\b|\bque\s+dias\s+"
                           r"(?:abren|atienden|trabajan|reciben)")),
    # G2a-20: el costo o el tiempo del envío no es el precio ni el plazo de la reparación.
    ("envio", re.compile(r"\b(?:cost\w*|cobr\w*|pag\w*|cuest\w*|tard\w*|demor\w*|llega\w*)\b[^?]{0,25}\b(?:del?|la|el|"
                         r"por(?:\s+(?:el|la))?)\s+(?:envio|flete|guia|paqueteria|mensajeria|regreso|recoleccion)\b|"
                         r"\b(?:envio|flete|guia|paqueteria|regreso)\b[^?]{0,20}\b(?:lo|la)\s+(?:pag\w+|cubr\w+)|"
                         r"\bquien\s+paga\b")),
    # Ronda 7 (r6v2-E2E-04): la forma de pago no es el precio ('¿Puedo pagar con tarjeta?', '¿Cómo les pago?', '¿Se
    # puede pagar a meses?'). Después de 'envio' ('¿Quién paga el envío?') y antes de 'plazo' y 'precio' ('¿Cuánto pago
    # por la reparación?' sigue siendo precio).
    # Ronda 8 (r7gb-pago-tema-olt-01): la tarjeta de OLT, PON, GPON, de control o de servicio no es una forma de pago
    # ('¿Reciben tarjetas GPON?'), y '¿Cuánto les pago por tarjeta?' pregunta el precio. Ronda 8 (r7gb-pago-tema-02):
    # también '¿Cómo puedo pagar?', '¿Qué opciones de pago tienen?', '¿De qué forma les pago?', '¿Dónde les pago?',
    # '¿Puedo pagar con mi tarjeta?', '¿Tienen terminal?', '¿Se puede con tarjeta?' y '¿Y con tarjeta?'.
    ("pago", re.compile(
        r"\b(?:formas?|metodos?|medios?|opciones|maneras|modos)\s+de\s+pago|"
        r"\bcomo\s+(?:se\s+)?(?:les\s+|te\s+|le\s+)?pag\w*|"
        r"\bcomo\s+(?:puedo|podemos|podria|se\s+puede|le\s+hago\s+para|hago\s+para|le\s+hacemos\s+para)\s+"
        r"(?:les\s+|te\s+|le\s+)?pag\w*|"
        r"\bde\s+que\s+(?:forma|manera|modo)\s+(?:se\s+)?(?:les\s+|te\s+|le\s+)?pag\w*|"
        r"\bdonde\s+(?:se\s+)?(?:les\s+|te\s+|le\s+)?pag(?:o|amos|a|an|ar|arles|arte|arle)\b|"
        rf"\b(?:aceptan|reciben|toman|manejan|tienen|cuentan\s+con)\s+(?:pagos?\s+(?:con|en)\s+)?{_PAY_FORM}|"
        rf"(?:^|[¿?.!\n])(?:(?!cuant)[^?¿!.\n])*?\bpag\w*\s+(?:a\s+(?:meses|plazos|mensualidades)|(?:con|en|via|"
        rf"mediante)\s+(?:(?:una|la|tu|mi|su)\s+)?(?:{_PAY_FORM}|parcialidades|mensualidades)|por\s+(?:transferencia|"
        r"deposito|spei|paypal|oxxo|cheque))|"
        rf"\bse\s+puede\s+(?:pagar\s+)?(?:con|en|via)\s+(?:(?:una|la|tu|mi)\s+)?{_PAY_FORM}|"
        rf"(?:^|[¿?.!\n])\s*(?:y\s+)?(?:con|en)\s+(?:(?:una|la|mi)\s+)?{_PAY_FORM}(?:\s+(?:se\s+puede|tambien|si))?\s*\?|"
        r"\bmeses\s+sin\s+intereses|\bmsi\b")),
    # Ronda 8 (integrador): 'en la tarde' y 'más tarde' son la hora de la visita, no el verbo tardar ('¿Puedo pasar hoy
    # en la tarde?' es horario).
    ("plazo", re.compile(r"\bcuanto\s+(?:tiempo|tard\w*|demor\w*)|\btard(?:an|a|en|aran|ara)\b|"
                         r"(?<!\bla\s)(?<!\bmas\s)\btarde\b|\bdemor\w*|\bplazo|"
                         r"\btiempos?\s+de\s+(?:entrega|respuesta|reparacion|diagnostico)|\bcuando\s+(?:me\s+)?(?:lo|la|los|"
                         r"las)?\s*(?:tienen|tendria|tendre|entregan|regresan|devuelven|tengo)|\bpara\s+cuando\b|"
                         r"\bcuantos\s+dias|\bque\s+tan\s+rapido|\burgen\w*")),
    ("precio", re.compile(r"\bprecio|\bcost\w*|\bcuest\w*|\bcobr\w*|\bcuanto\s+(?:sale|me\s+sale|es|seria|vale)|\btarifa|"
                          r"\bpresupuesto|\bcotiz\w*|\bgratis|\bpag\w*")),
    # Ronda 7 (r6v2-E2E-02): '¿Dónde están?', '¿Están en Polanco?', '¿Tienen sucursal en Monterrey?' se contestan con la
    # ubicación de la KB, no con 'Prefiero no darte un dato'. '¿Dónde están mis equipos?' no es la ubicación.
    # Ronda 8 (r7gb-sedes-03): no el estado del equipo ('¿Mis ONT ya están en diagnóstico?', '¿Están en stock?'), la
    # dirección del cliente ('¿Les doy mi dirección para la guía?', 'la dirección de facturación') ni 'la ubicación del
    # equipo'. Ronda 8 (r7gb-tema-10, ubic-tema-01): sí 'sucursales', '¿Cuentan con sucursal…?', '¿En qué colonia
    # están?', '¿En qué parte de la ciudad están?', '¿Dónde está su local?' y '¿Dónde puedo llevar mis equipos?'.
    ("ubicacion", re.compile(r"\bdonde\s+(?:estan|se\s+ubican|se\s+encuentran|quedan|los\s+encuentro|(?:esta|queda)\s+(?:su|el)\s+"
                             r"(?:laboratorio|oficina|taller|local|sucursal|bodega))\b"
                             r"(?!\s+(?:mis?|tus?|sus?|los|las|el|la|nuestr\w*)\b)|"
                             r"\bdonde\s+(?:(?:los|las|lo|la|les|le|te|se|puedo|podemos|podria|debo|tengo|hay\s+que|"
                             r"van|se\s+pueden)\s+){0,2}(?:llev|dej|entreg)\w*|"
                             r"\ben\s+que\s+(?:colonia|zona|parte|alcaldia|delegacion|municipio|ciudad)\b|"
                             r"\bubicad[oa]s\b|(?<!\bmi\s)(?<!\btu\s)\bubicacion\b(?!\s+del?\s+(?:la\s+|el\s+|los\s+|las\s+)?"
                             r"(?:equipo|equipos|falla|ont|olt|stb|envio|paquete|guia|pedido|cliente)\b)|"
                             r"(?<!\bmi\s)(?<!\btu\s)\bdireccion\b(?!\s+(?:de\s+(?:facturacion|correo|envio|entrega|e-?mail|"
                             r"la\s+guia)|fiscal|electronica)\b)|"
                             r"\b(?:tienen|hay|cuentan\s+con)\s+(?:(?:una|alguna|otras?|mas)\s+)?"
                             r"(?:sucursal(?:es)?|oficinas?|sedes?)\b|"
                             r"(?<!\bya\s)\b(?:estan|se\s+ubican|se\s+encuentran|quedan)\s+(?:en|por)\s+(?:(?:la|el)\s+)?"
                             r"(?!(?:diagnostico|reparacion|revision|pruebas?|proceso|camino|stock|existencia|garantia|"
                             r"vacaciones|paqueteria|servicio|linea|contacto|sat|espera|cola|transito|ruta|almacen|bodega|"
                             r"mantenimiento|horario|oferta|promocion|venta|whatsapp|facebook|cotizacion)\b)"
                             r"(?:zona|colonia|rumbo|centro|norte|sur|oriente|poniente|cdmx|ciudad|[a-z]+\s*\?)")),
    ("empresa", re.compile(r"\bcuantos\s+anos|\banos\s+(?:de\s+experiencia|llevan|tienen)|\bantiguedad|\bexperiencia|"
                           r"\bclientes|\bdesde\s+cuando|\bcertific\w*|\bautorizad\w*|\bdistribuidor")),
]
# Reglas que contestan cada tema.
_TOPIC_RULES = {"contacto": {"promesa_contacto", "plazo", "horario"}, "garantia": {"garantia"},
                "descuento": {"precio"}, "promesa": {"promesa"}, "horario": {"horario"},
                "envio": {"precio", "plazo", "afirmacion_sin_respaldo"}, "plazo": {"plazo"},
                "pago": {"afirmacion_sin_respaldo", "precio", "plazo"},  # Ronda 7 (r6v2-E2E-04)
                "precio": {"precio"}, "ubicacion": {"afirmacion_sin_respaldo"},  # Ronda 7 (r6v2-E2E-02)
                "empresa": set()}
_CONTENT_RULES = {"precio", "plazo", "horario", "garantia", "promesa", "promesa_contacto", "afirmacion_sin_respaldo"}


def _question_topic(question: str) -> str | None:
    t = re.sub(r"\s+", " ", strip_accents(question or "").lower())
    for topic, rx in _TOPIC_RES:
        if rx.search(t):
            return topic
    return None


def _hours_reply(kb: KnowledgeBase) -> str | None:
    """Horarios de la KB, con el texto de la KB (el guardarraíl los reconoce), o None si no hay ninguno."""
    reception, business = kb.known("location.reception_hours"), kb.known("contact.business_hours")
    if reception and business and str(reception).strip() == str(business).strip():
        return f"Horario de atención y de recepción de equipos: {reception}."
    parts = [f"Horario de recepción de equipos: {reception}." if reception else "",
             f"Horario de atención: {business}." if business else ""]
    return " ".join(p for p in parts if p) or None


# Ronda 8 (integrador, GB3): la pregunta doble '¿Cuánto cuesta reparar una ONT? ¿Aceptan tarjeta?' tiene tema 'pago'.
_PRICE_ASK_RE = re.compile(r"\bcuanto\s+(?:cuesta|cobr\w*|sale|me\s+sale|seria|vale)\b|\bprecio|\bcost\w*|\bcuest\w*|"
                           r"\bcobr\w*|\btarifa|\bcotiz\w*")


def _with_second_topic(topic: str, rules: set[str], kb: KnowledgeBase, reply: str, question: str,
                       lead_registered: bool) -> str:
    """La plantilla del tema contesta también lo bloqueado de una segunda pregunta del mismo mensaje.

    Ronda 8 (integrador, sugerencia de GB1): ante '¿Dónde puedo llevar mis equipos el sábado?', con el horario
    bloqueado, la plantilla de ubicación también cita el horario de la KB. Ronda 8 (integrador, GB3): ante '¿Cuánto
    cuesta reparar una ONT? ¿Aceptan tarjeta?', con el precio bloqueado, la de formas de pago va después de la de
    precio."""
    if topic == "ubicacion" and "horario" in rules:
        hours = _hours_reply(kb)
        return f"{reply} {hours}" if hours and hours not in reply else reply
    if topic == "pago" and "precio" in rules and _PRICE_ASK_RE.search(
            re.sub(r"\s+", " ", strip_accents(question or "").lower())):
        return f"{_topic_reply('precio', kb, lead_registered)} {reply}"
    return reply


def _topic_reply(topic: str, kb: KnowledgeBase, lead_registered: bool,
                 quote_ok: Callable[[str], bool] | None = None) -> str:
    """Plantilla por tema. Ninguna trae montos, plazos ni promesas, y ninguna promete que un asesor va a contactar al
    cliente si no hay solicitud registrada: sin solicitud, la salida a una persona es escribir *asesor*. Los datos que
    la KB sí tiene (horario, quién paga el envío, formas de pago) se citan con su texto.

    Ronda 7 (r6v2-E2E-04): `quote_ok`, si se da, revisa la cita de las formas de pago (el guardarraíl); si no la deja
    pasar, la plantilla remite al asesor sin citar la KB."""
    if topic == "pago":
        reply = payment_methods_reply(kb)
        # Ronda 8 (r7gb-readme-cita-02): sin citar si el valor trae cifras, proporciones o plazos.
        if _PAY_QUOTE_FIGURE_RE.search(strip_accents(str(kb.known("commercial.payment_methods") or "")).lower()):
            return payment_methods_reply(kb, quote=False)
        return reply if quote_ok is None or quote_ok(reply) else payment_methods_reply(kb, quote=False)
    if topic == "ubicacion":  # Ronda 7 (r6v2-E2E-02)
        reply = location_reply(kb, lead_registered)
        if reply and (quote_ok is None or quote_ok(reply)):
            return reply
        topic = "otro"
    if topic == "contacto":
        if lead_registered:
            return ("Tu solicitud ya está registrada y la revisa un asesor del equipo comercial. Por este medio no tengo "
                    "un tiempo de respuesta confirmado.")
        return ("Por este medio no tengo un tiempo de respuesta confirmado. Para que un asesor te atienda, escribe "
                "*asesor* y le aviso al equipo comercial.")
    if topic == "garantia":
        return "Las condiciones y la cobertura de la garantía te las confirma un asesor por escrito en la cotización."
    if topic == "descuento":
        return ("Las condiciones por volumen y cualquier descuento te los confirma un asesor por escrito en la "
                "cotización.")
    if topic == "promesa":
        return ("Cada equipo se evalúa con diagnóstico antes de cualquier compromiso; el resultado te lo entrega un "
                "asesor por escrito.")
    if topic == "horario":
        hours = _hours_reply(kb)
        if hours:
            return hours
        if lead_registered:
            return ("No tengo confirmado el horario de atención; puedes consultarlo con el asesor que revisa tu "
                    "solicitud.")
        return ("No tengo confirmado el horario de atención. Si quieres que te lo confirme una persona, escribe "
                "*asesor*.")
    if topic == "envio":
        who_pays = kb.known("logistics.foreign_shipping.who_pays_shipping")
        if who_pays:
            return (f"Sobre el costo del envío: {who_pays}. Los tiempos y los demás detalles del envío dependen de la "
                    "paquetería; un asesor te los confirma por escrito en la cotización.")
        return ("El costo y los tiempos del envío dependen de la paquetería y del destino; un asesor te los confirma "
                "por escrito en la cotización.")
    if topic in ("plazo",):
        return ("Los tiempos dependen del tamaño del lote y de la disponibilidad de componentes; un asesor te los "
                "confirma por escrito en la cotización.")
    if topic == "precio":
        if lead_registered:
            return ("El precio se define después del diagnóstico de cada equipo o lote, por eso no manejo montos por "
                    "este medio. La cotización formal te la envía por escrito el asesor que revisa tu solicitud.")
        return ("El precio se define después del diagnóstico de cada equipo o lote, por eso no manejo montos por este "
                "medio. Si me compartes los datos de tus equipos, un asesor te envía una cotización formal por escrito.")
    if lead_registered:
        return ("Prefiero no darte un dato que no tengo confirmado; puedes consultarlo con el asesor que revisa tu "
                "solicitud.")
    return (f"Prefiero no darte un dato que no tengo confirmado. Si quieres que te lo responda una persona de "
            f"{kb.company_name}, escribe *asesor*.")


def on_topic(rules: set[str], question: str) -> bool:
    """Ronda 5: ¿el mensaje del cliente trata el tema de una regla violada (la plantilla de reemplazo le contesta algo
    que tocó)? Sin tema reconocible, la plantilla saldría por la regla y no vendría al caso."""
    topic = _question_topic(question)
    return bool(topic and set(rules) & _TOPIC_RULES[topic])


def safe_reply(rules: set[str], kb: KnowledgeBase, models: list[str] | None = None, *, question: str = "",
               lead_registered: bool = False, capturing: bool = False,
               quote_ok: Callable[[str], bool] | None = None) -> str:
    """Respuesta de reemplazo cuando el guardarraíl bloquea un texto del modelo.

    `question` es el mensaje del cliente: si su tema es reconocible y se violó una regla de contenido, la plantilla
    contesta ese tema (garantía, descuento, plazo, horario, precio, contacto...). Sin tema, manda la regla de mayor
    prioridad. `lead_registered` evita ofrecer de nuevo tomar los datos cuando la solicitud ya está registrada.
    Ronda 5: con `capturing` (a media captura), el folio que no es suyo no remite a escribir *cotizar*.
    Ronda 7 (r6v2-E2E-04): la forma de pago ('¿Puedo pagar con tarjeta?') se contesta con las formas de pago de la KB
    (o con la remisión al asesor), no con la plantilla de precio; `quote_ok` revisa la cita (ver _topic_reply)."""
    topic = _question_topic(question)
    if topic and rules & _TOPIC_RULES[topic]:
        return _with_second_topic(topic, rules, kb, _topic_reply(topic, kb, lead_registered, quote_ok), question,
                                  lead_registered)
    if "modelo_no_confirmado" in rules and models:
        note = unconfirmed_model_note(models).replace("Nota: ", "", 1)
        offer = "" if lead_registered else " Si quieres, tomo los datos de tus equipos para que un técnico los revise."
        return note[0].upper() + note[1:] + offer
    if "modelo_no_confirmado" in rules or "marca_no_listada" in rules:
        return ("No puedo confirmarte la reparación de ese equipo sin diagnóstico. Las marcas que atendemos con más "
                "frecuencia son " + ", ".join(kb.brand_names()) + "; cualquier otro modelo lo evalúa un técnico antes de "
                "cualquier compromiso.")
    if "folio" in rules:  # G2a-24: un folio que no es de ninguna solicitud del contacto
        if lead_registered:
            return ("Tu solicitud está registrada; el folio correcto es el que aparece en el mensaje de confirmación "
                    "que te envié.")
        if capturing:
            return folio_not_found_in_capture()
        return "No encuentro una solicitud tuya con ese folio. Si quieres cotizar, escribe *cotizar*."
    if topic and rules & _CONTENT_RULES:
        return _with_second_topic(topic, rules, kb, _topic_reply(topic, kb, lead_registered, quote_ok), question,
                                  lead_registered)
    if "promesa_contacto" in rules:
        return _topic_reply("contacto", kb, lead_registered)
    if "precio" in rules:
        return _topic_reply("precio", kb, lead_registered)
    if "plazo" in rules:
        return _topic_reply("plazo", kb, lead_registered)
    if "horario" in rules:
        return _topic_reply("horario", kb, lead_registered)
    if "garantia" in rules:
        return _topic_reply("garantia", kb, lead_registered)
    if "promesa" in rules:
        return _topic_reply("promesa", kb, lead_registered)
    return _topic_reply("otro", kb, lead_registered)


# Ronda 6: respuestas locales a preguntas de sí o no que la FAQ más cercana contestaba con un "Sí" de otro tema
# ('¿Ustedes pagan el envío?' recibía "Sí, recibimos equipos de otros estados") o con el dato de otra clave ('¿aceptan
# transferencia?' recibía la facturación). Citan el valor de la KB si lo hay; si no, lo remiten al asesor sin afirmar.
def _kb_sentence(kb: KnowledgeBase, lead: str, path: str) -> str | None:
    value = kb.known(path)
    if value is None:
        return None
    text = "; ".join(str(v) for v in value) if isinstance(value, list) else str(value)
    return f"{lead}: {text.strip().rstrip('.')}."


def payment_methods_reply(kb: KnowledgeBase, *, quote: bool = True) -> str:
    """'¿Aceptan transferencia?', '¿se puede pagar con tarjeta?': formas de pago de la KB, no la facturación. Con
    `quote=False` no cita la KB (el guardarraíl no dejó pasar su valor tal cual)."""
    return ((_kb_sentence(kb, "Sobre las formas de pago", "commercial.payment_methods") if quote else None)
            or "Las formas de pago te las confirma un asesor por escrito junto con la cotización.")


def location_reply(kb: KnowledgeBase, lead_registered: bool = False) -> str | None:
    """Ronda 7 (r6v2-E2E-02): '¿Dónde están?', '¿Están en Polanco?': la dirección, la zona y la ciudad de la KB con su
    texto (sin repetir la que ya va dentro de otra), o None si la KB no tiene ninguna. Sin dirección, la salida a una
    persona es escribir *asesor* (o el asesor que ya revisa la solicitud)."""
    parts: list[str] = []
    for path in ("location.address", "location.area", "location.city"):
        value = str(kb.known(path) or "").strip().rstrip(".")
        if value and not any(strip_accents(value).lower() in strip_accents(p).lower() for p in parts):
            parts.append(value)
    if not parts:
        return None
    text = f"Nuestra ubicación: {'; '.join(parts)}."
    if kb.known("location.address"):
        return text
    if lead_registered:
        return text + " La dirección exacta te la confirma el asesor que revisa tu solicitud."
    return text + " Si quieres la dirección exacta, escribe *asesor*."


def shipping_cost_reply(kb: KnowledgeBase, *, quote: bool = True) -> str:
    """'¿Ustedes pagan el envío?': quién cubre el costo del envío, sin el "Sí" de la FAQ de envíos."""
    known = _kb_sentence(kb, "Sobre el costo del envío", "logistics.foreign_shipping.who_pays_shipping")
    return ((known if quote else None)
            or "Quién cubre el costo del envío te lo confirma un asesor por escrito en la cotización; los equipos de "
               "otros estados se reciben por paquetería.")


def volume_discount_reply(kb: KnowledgeBase, *, volume: bool = True, quote: bool = True) -> str:
    """'¿Hacen descuento por volumen?': el valor de la KB solo si la pregunta es por volumen; si no, al asesor."""
    known = _kb_sentence(kb, "Sobre los descuentos por volumen", "pricing.volume_discounts") if volume else None
    return (known if quote else None) or _topic_reply("descuento", kb, False)
