"""Mensajes fijos del agente (escritos a mano, nunca generados).

Son las respuestas seguras que se usan cuando el guardarraíl bloquea un texto del modelo, y los mensajes del flujo de
captura de leads. Ninguno afirma precios, plazos ni modelos: una prueba los pasa todos por el guardarraíl.
"""
from __future__ import annotations

from app.knowledge import KnowledgeBase

# Orden y redacción de los 5 datos del lead.
LEAD_FIELDS: list[tuple[str, str, str]] = [
    # (campo, etiqueta para el resumen, pregunta al prospecto)
    ("equipment_type", "Tipo de equipo", "Tipo de equipo (OLT, ONT o STB)"),
    ("brand_model", "Marca y modelo", "Marca y modelo exacto"),
    ("quantity", "Cantidad", "Cantidad de unidades o tamaño del lote"),
    ("symptoms", "Falla o síntomas", "Falla principal o síntomas"),
    ("location", "Ciudad y estado", "Ciudad y estado donde están los equipos"),
]
FIELD_LABELS = {k: label for k, label, _ in LEAD_FIELDS}
FIELD_QUESTIONS = {k: q for k, _, q in LEAD_FIELDS}


def greeting_prefix(kb: KnowledgeBase) -> str:
    return (f"Hola, soy el asistente virtual de {kb.company_name} (respuestas automáticas con IA). "
            "Si en algún momento prefieres hablar con una persona, escribe *asesor*.")


def capture_prompt(missing: list[str], first_time: bool) -> str:
    """Pide de forma breve los datos que faltan. Si falta uno solo, lo pregunta directo."""
    if not missing:
        return ""
    if len(missing) == 1:
        return f"Solo me falta un dato: {FIELD_QUESTIONS[missing[0]].lower()}."
    intro = ("Para preparar tu cotización necesito estos datos (puedes enviarlos en un solo mensaje):" if first_time
             else "Para completar tu solicitud me faltan estos datos:")
    numbered = {k: i for i, (k, _, _) in enumerate(LEAD_FIELDS, 1)}
    lines = [f"{numbered[k]}. {FIELD_QUESTIONS[k]}" for k in missing]
    return intro + "\n" + "\n".join(lines)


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


def capture_cancelled() -> str:
    return "Sin pendientes, cancelé la solicitud. Si más adelante quieres cotizar, escribe *cotizar*."


def handoff(kb: KnowledgeBase) -> str:
    return (f"Con gusto. Avisé a un asesor de {kb.company_name} para que continúe la conversación contigo por este medio.")


def non_text_received() -> str:
    return ("Recibí tu archivo, pero por ahora solo puedo leer mensajes de texto. Descríbeme el equipo y la falla y, "
            "si quieres cotizar, un asesor podrá revisar tus fotos después.")


def rate_limited() -> str:
    return "Estoy recibiendo muchos mensajes seguidos. Dame un momento y un asesor revisará la conversación."


def default_help(kb: KnowledgeBase) -> str:
    return (f"En {kb.company_name} reparamos a nivel componente y reacondicionamos OLT, ONT y STB para ISPs, cableras e "
            "integradores. Puedo resolver dudas sobre el servicio o tomar los datos de tus equipos para una cotización. "
            "¿Qué necesitas?")


# ------------------------------------------------------------------------------------------ respuestas seguras
def safe_reply(rules: set[str], kb: KnowledgeBase, models: list[str] | None = None) -> str:
    """Respuesta de reemplazo según la regla que se violó (la primera que aplique, en orden de prioridad)."""
    if "modelo_no_confirmado" in rules and models:
        note = unconfirmed_model_note(models).replace("Nota: ", "", 1)
        return note[0].upper() + note[1:] + " Si quieres, tomo los datos de tus equipos para que un técnico los revise."
    if "modelo_no_confirmado" in rules or "marca_no_listada" in rules:
        return ("No puedo confirmarte la reparación de ese equipo sin diagnóstico. Las marcas que atendemos con más "
                "frecuencia son " + ", ".join(kb.brand_names()) + "; cualquier otro modelo lo evalúa un técnico antes de "
                "cualquier compromiso.")
    if "precio" in rules:
        return ("El precio se define después del diagnóstico de cada equipo o lote, por eso no manejo montos por este "
                "medio. Si me compartes los datos de tus equipos, un asesor te envía una cotización formal por escrito.")
    if "plazo" in rules or "horario" in rules:
        return ("Los tiempos dependen del tamaño del lote y de la disponibilidad de componentes; un asesor te los "
                "confirma por escrito en la cotización.")
    if "promesa" in rules:
        return ("Cada equipo se evalúa con diagnóstico antes de cualquier compromiso; el resultado te lo entrega un "
                "asesor por escrito.")
    return (f"Prefiero no darte un dato que no tengo confirmado. Un asesor de {kb.company_name} te lo puede responder "
            "directamente.")
