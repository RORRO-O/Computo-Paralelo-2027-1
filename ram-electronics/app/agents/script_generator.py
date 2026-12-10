"""Agente guionista: 5 guiones de 40 segundos (90-110 palabras) para videos de avatar en HeyGen (Nivel 1).

Estructura de cada guion:
  Bloque 1 (0-5 s)   gancho directo al dolor del ISP u operador
  Bloque 2 (5-28 s)  la solución: reparación a nivel componente y reacondicionamiento en RAM Electronics
  Bloque 3 (28-40 s) llamado a WhatsApp con el código de seguimiento de la campaña y la divulgación "Avatar IA"

Modos:
  llm        Claude redacta con la base de conocimiento como única fuente; cada guion se valida y, si falla, se pide
             una corrección; si vuelve a fallar se usa la plantilla de esa campaña.
  plantilla  guiones escritos a mano con datos de la KB (no requiere API).
  auto       llm si hay ANTHROPIC_API_KEY; si no, plantilla.

Uso:
    python -m app.agents.script_generator                       # 5 guiones en output/guiones/
    python -m app.agents.script_generator --modo plantilla
    python -m app.agents.script_generator --heygen              # además arma los payloads de HeyGen (dry-run)
    python -m app.agents.script_generator --heygen --enviar-heygen   # envía a HeyGen (pide confirmación)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.config import Settings, load_settings
from app.guardrails import OutputGuardrail
from app.integrations.heygen_client import HeyGenClient, HeyGenError, send_scripts
from app.knowledge import KnowledgeBase
from app.llm import LLMClient, LLMError, build_llm
from app.textnorm import norm, word_count

log = logging.getLogger(__name__)

WORDS_TOTAL = (90, 110)
WORDS_BLOCK = {"hook": (8, 16), "solution": (44, 70), "cta": (20, 38)}
BLOCK_TIMES = {"hook": (0, 5), "solution": (5, 28), "cta": (28, 40)}
WORDS_PER_SECOND = 2.6  # ritmo natural de locución en español para un avatar
AI_LABEL = "Avatar IA"
N_SCRIPTS = 5

# --------------------------------------------------------------------------------------------- plantillas
# {company} sale de la KB. Ningún texto afirma precios, plazos, garantías en meses ni modelos específicos.
TEMPLATES: list[dict[str, str]] = [
    {
        "campaign_code": "OLT-01",
        "angle": "Tarjetas OLT fuera de servicio = dinero detenido",
        "hook": "¿Tienes tarjetas de OLT fuera de servicio en tu bodega? Es dinero detenido.",
        "solution": ("En {company} reparamos a nivel componente tarjetas PON, tarjetas de control, fuentes de poder y "
                     "chasis de OLT. Diagnosticamos cada tarjeta, localizamos la pieza dañada y la reemplazamos, en "
                     "lugar de darla de baja o comprar una nueva. Cada equipo pasa por diagnóstico y recibes una "
                     "cotización formal antes de cualquier reparación; solo trabajamos con tu autorización."),
        "cta": ("Escríbenos por WhatsApp con el código OLT-01 y cuéntanos marca, modelo, cantidad y falla de tus "
                "tarjetas; un asesor revisa tu caso. Este video usa un Avatar IA."),
    },
    {
        "campaign_code": "ONT-02",
        "angle": "ONTs dañadas acumuladas en bodega",
        "hook": "¿Cuántas ONTs dañadas tienes apiladas en tu bodega en este momento?",
        "solution": ("Cada caja de ONTs que regresa de campo es inventario que no estás usando. En {company} "
                     "diagnosticamos tus ONTs, las reparamos a nivel componente y las reacondicionamos con limpieza, "
                     "pruebas funcionales y restablecimiento a valores de fábrica, para que vuelvan a tu inventario. "
                     "Atendemos lotes de ISPs, cableras e integradores, con recepción en la Ciudad de México y envíos "
                     "desde otros estados."),
        "cta": ("Mándanos un WhatsApp con el código ONT-02, la marca, el modelo y la cantidad de equipos, y un asesor "
                "te prepara una cotización formal. Este video usa un Avatar IA."),
    },
    {
        "campaign_code": "STB-03",
        "angle": "Decodificadores (STB) en desuso",
        "hook": "Esos decodificadores que se quedaron sin uso todavía pueden volver a operar.",
        "solution": ("En {company}, en la Ciudad de México, revisamos tus STB a nivel componente: diagnosticamos la "
                     "tarjeta, reemplazamos la pieza dañada y hacemos pruebas funcionales antes de devolverlos. "
                     "También reacondicionamos lotes completos para cableras y operadores de TV de paga. Recibimos "
                     "equipos en nuestro laboratorio, en la zona de Metro La Raza, o por paquetería desde otros "
                     "estados."),
        "cta": ("Escríbenos por WhatsApp con el código STB-03, dinos la marca, el modelo y cuántos decodificadores "
                "tienes, y un asesor te responde. Este contenido usa un Avatar IA."),
    },
    {
        "campaign_code": "OLT-04",
        "angle": "Fuentes y tarjetas de control de OLT",
        "hook": "Una fuente o una tarjeta de control dañada puede dejar fuera tu OLT.",
        "solution": ("En {company} diagnosticamos y reparamos a nivel componente fuentes de poder y tarjetas de control "
                     "de OLT, para que recuperes esas piezas como respaldo en lugar de desecharlas. Trabajamos "
                     "frecuentemente con Huawei, ZTE y FiberHome, y cada modelo se confirma con diagnóstico antes de "
                     "cualquier compromiso. Recibes una cotización formal y reparamos solo con tu autorización."),
        "cta": ("Envíanos un WhatsApp con el código OLT-04, la marca y el modelo de tu tarjeta o fuente, y un asesor "
                "revisa tu caso y te da seguimiento. Este video usa un Avatar IA."),
    },
    {
        "campaign_code": "ONT-05",
        "angle": "Lotes de ONT de retiro y bajas de suscriptores",
        "hook": "Cada baja de suscriptor te deja una ONT más guardada en la bodega.",
        "solution": ("En {company} reacondicionamos lotes de ONTs de retiro: revisión, limpieza, pruebas funcionales y "
                     "restablecimiento a valores de fábrica, y reparación a nivel componente cuando el equipo lo "
                     "requiere. Primero hacemos el diagnóstico y te entregamos una cotización formal; reparamos solo "
                     "con tu autorización. Así ese inventario detenido puede volver a tu red en lugar de terminar "
                     "como desecho."),
        "cta": ("Escríbenos por WhatsApp con el código ONT-05 y cuéntanos cuántos equipos tienes, su marca y su "
                "modelo; un asesor te contacta. Video creado con Avatar IA."),
    },
]


class ScriptDraft(BaseModel):
    campaign_code: str = Field(description="Código de campaña asignado, p. ej. OLT-01")
    angle: str = Field(description="Ángulo o dolor que ataca el guion, en pocas palabras")
    hook: str = Field(description="Bloque 1 (0-5 s): 8 a 16 palabras")
    solution: str = Field(description="Bloque 2 (5-28 s): 44 a 70 palabras")
    cta: str = Field(description="Bloque 3 (28-40 s): 20 a 38 palabras con WhatsApp, el código y 'Avatar IA'")


class ScriptBatch(BaseModel):
    scripts: list[ScriptDraft]


SYSTEM = """Eres guionista de anuncios B2B en video para {company}. Escribes guiones para un avatar digital (HeyGen) que \
habla a cámara durante 40 segundos, en español de México, con tono directo y profesional, dirigido a dueños y \
gerentes técnicos de ISPs, cableras e integradores.

Reglas de contenido (obligatorias):
- Usa solo datos de HECHOS. No menciones precios, montos, descuentos, plazos, tiempos de entrega, duración de garantía, \
horarios, teléfonos, direcciones exactas ni modelos específicos de equipo. Nada de "garantizado", "100 %", "rápido" \
ni promesas de que todo se repara.
- Estructura y longitud: hook (bloque 1, 0-5 s) de 8 a 16 palabras con un gancho directo al dolor del operador \
(dinero detenido en bodega, equipo fuera de servicio, inventario perdido); solution (bloque 2, 5-28 s) de 44 a 70 \
palabras con la solución de reparación a nivel componente y reacondicionamiento en {company}; cta (bloque 3, 28-40 s) \
de 20 a 38 palabras que invite a escribir por WhatsApp mencionando el código de campaña exacto e incluya la frase \
"Avatar IA" como divulgación de que el presentador es un avatar generado con IA.
- Total de 90 a 110 palabras por guion. Texto para ser dicho en voz alta: sin emojis, sin hashtags, sin acotaciones.
- Cada guion ataca un ángulo distinto, el de su campaña.

HECHOS:
{facts}
"""


# --------------------------------------------------------------------------------------------- validación
def validate_script(s: dict[str, Any], kb: KnowledgeBase, guardrail: OutputGuardrail) -> list[str]:
    errors: list[str] = []
    code = s.get("campaign_code", "")
    if code not in kb.campaigns():
        errors.append(f"código de campaña desconocido: {code!r}")
    for block, (lo, hi) in WORDS_BLOCK.items():
        n = word_count(s.get(block, ""))
        if not lo <= n <= hi:
            errors.append(f"{block}: {n} palabras (debe tener {lo}-{hi})")
    total = sum(word_count(s.get(b, "")) for b in WORDS_BLOCK)
    if not WORDS_TOTAL[0] <= total <= WORDS_TOTAL[1]:
        errors.append(f"total: {total} palabras (debe tener {WORDS_TOTAL[0]}-{WORDS_TOTAL[1]})")
    cta = norm(s.get("cta", ""))
    if "whatsapp" not in cta:
        errors.append("el bloque 3 debe mencionar WhatsApp")
    if code and norm(code) not in cta:
        errors.append(f"el bloque 3 debe incluir el código {code}")
    if norm(AI_LABEL) not in cta:
        errors.append(f"el bloque 3 debe incluir la divulgación '{AI_LABEL}'")
    full = " ".join(s.get(b, "") for b in WORDS_BLOCK)
    check = guardrail.check(full)
    if not check.ok:
        errors.append("guardarraíl: " + "; ".join(f"{v.rule}={v.detail!r}" for v in check.violations))
    models = kb.analyze_models(full)
    if models["confirmed"] + models["unconfirmed"] + models["unlisted"]:
        errors.append("no menciones modelos específicos en anuncios: "
                      + ", ".join(models["confirmed"] + models["unconfirmed"] + models["unlisted"]))
    return errors


def finalize(s: dict[str, Any], source: str) -> dict[str, Any]:
    blocks = []
    for b, (t0, t1) in BLOCK_TIMES.items():
        blocks.append({"block": list(BLOCK_TIMES).index(b) + 1, "start_s": t0, "end_s": t1, "text": s[b].strip(),
                       "words": word_count(s[b])})
    full = " ".join(x["text"] for x in blocks)
    words = word_count(full)
    return {
        "campaign_code": s["campaign_code"], "angle": s["angle"], "source": source, "blocks": blocks,
        "full_text": full, "word_count": words, "estimated_seconds": round(words / WORDS_PER_SECOND, 1),
        "on_screen": [f"Etiqueta fija «{AI_LABEL}» visible durante todo el video",
                      f"Bloque 3: «WhatsApp · código {s['campaign_code']}» y el número de WhatsApp"],
        "whatsapp_prefill": f"Hola, vengo del video {s['campaign_code']}. Quiero cotizar.",
    }


# --------------------------------------------------------------------------------------------- generación
def template_scripts(kb: KnowledgeBase) -> list[dict[str, Any]]:
    out = []
    for t in TEMPLATES:
        s = {k: v.format(company=kb.company_name) for k, v in t.items()}
        out.append(s)
    return out


def llm_scripts(kb: KnowledgeBase, llm: LLMClient, guardrail: OutputGuardrail, effort: str) -> list[tuple[dict[str, Any], str]]:
    campaigns = [c for c in kb.data.get("campaigns", []) if c["code"] in {t["campaign_code"] for t in TEMPLATES}]
    system = SYSTEM.format(company=kb.company_name, facts=kb.facts_for_prompt())
    brief = "\n".join(f"- {c['code']}: {c['name']} (equipo: {c['equipment_focus']})" for c in campaigns)
    user = f"Escribe {len(campaigns)} guiones, uno por campaña, en este orden:\n{brief}"
    templates = {s["campaign_code"]: s for s in template_scripts(kb)}
    try:
        batch = llm.structured(system, user, ScriptBatch, effort=effort, max_tokens=16000)
    except LLMError as exc:
        log.error("El modelo no generó guiones (%s); uso plantillas", exc)
        return [(templates[c["code"]], "plantilla") for c in campaigns]
    drafts = {d.campaign_code.strip().upper(): d.model_dump() for d in batch.scripts}
    results: list[tuple[dict[str, Any], str]] = []
    for c in campaigns:
        code = c["code"]
        draft = drafts.get(code)
        errors = validate_script(draft, kb, guardrail) if draft else ["el modelo no entregó este guion"]
        if errors and draft:
            fix = (f"Corrige este guion de la campaña {code}. Errores encontrados: {'; '.join(errors)}.\n"
                   f"Guion actual (JSON): {json.dumps(draft, ensure_ascii=False)}\n"
                   "Devuelve la lista 'scripts' con un solo guion corregido.")
            try:
                fixed = llm.structured(system, fix, ScriptBatch, effort=effort, max_tokens=8000).scripts
                if fixed:
                    draft = fixed[0].model_dump() | {"campaign_code": code}
                    errors = validate_script(draft, kb, guardrail)
            except LLMError as exc:
                errors.append(str(exc))
        if errors or not draft:
            log.warning("Guion %s del modelo descartado (%s); uso la plantilla", code, "; ".join(errors))
            results.append((templates[code], "plantilla"))
        else:
            results.append((draft, "llm"))
    return results


def generate(kb: KnowledgeBase, settings: Settings, mode: str = "auto", llm: LLMClient | None = None) -> dict[str, Any]:
    guardrail = OutputGuardrail(kb, max_chars=10_000)
    if mode == "auto":
        mode = "llm" if (llm is not None or settings.llm_enabled) else "plantilla"
    if mode == "llm":
        llm = llm or build_llm(settings)
        if llm is None:
            raise SystemExit("--modo llm requiere ANTHROPIC_API_KEY")
        pairs = llm_scripts(kb, llm, guardrail, settings.anthropic_script_effort)
    else:
        pairs = [(s, "plantilla") for s in template_scripts(kb)]
    scripts = []
    for s, source in pairs:
        errors = validate_script(s, kb, guardrail)
        if errors:  # una plantilla inválida es un error de programación o de la KB: se reporta, no se oculta
            raise ValueError(f"Guion {s.get('campaign_code')} inválido: {'; '.join(errors)}")
        scripts.append(finalize(s, source))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kb_version": kb.get("_meta.kb_version"),
        "mode": mode,
        "model": settings.anthropic_model if mode == "llm" else None,
        "format": {"duration_s": 40, "words": list(WORDS_TOTAL), "blocks": BLOCK_TIMES, "ai_label": AI_LABEL},
        "scripts": scripts,
    }


def to_markdown(batch: dict[str, Any], kb: KnowledgeBase) -> str:
    lines = [f"# Guiones de video con avatar · {kb.company_name}", "",
             f"Generados: {batch['generated_at']} · modo: {batch['mode']} · KB: {batch['kb_version']}", "",
             "Notas de producción para todos los videos:",
             f"- Mostrar la etiqueta «{AI_LABEL}» (o «Video con avatar generado por IA») en pantalla durante todo el "
             "video, legible en celular.",
             "- Al publicar, declarar el contenido de IA en cada plataforma: TikTok Ads Manager, casilla «This ad "
             "contains AI-generated content» (sin ella el anuncio se rechaza o restringe); YouTube Studio, responder "
             "«Sí» a contenido alterado o sintético; Meta, conservar los metadatos del archivo (C2PA) para la etiqueta "
             "«AI info» y usar la etiqueta de IA si el video se publica también como orgánico.",
             "- El avatar no se presenta como cliente, empleado ni testimonio real (publicidad veraz, LFPC art. 32). "
             "Usar un avatar de catálogo con licencia comercial (plan de pago de HeyGen; lo generado en el plan "
             "gratuito no es para uso comercial) o un avatar propio con consentimiento expreso y por escrito de la "
             "persona cuya imagen o voz se usa.",
             "- El código de campaña del bloque 3 es el que permite atribuir cada lead al video correcto.",
             "- Formato vertical 9:16 (Reels, TikTok, Shorts).", ""]
    for i, s in enumerate(batch["scripts"], 1):
        lines += [f"## {i}. {s['campaign_code']} · {s['angle']}", "",
                  f"{s['word_count']} palabras · ≈{s['estimated_seconds']} s de locución · origen: {s['source']}", "",
                  "| Bloque | Tiempo | Texto |", "|---|---|---|"]
        for b in s["blocks"]:
            lines.append(f"| {b['block']} | {b['start_s']}-{b['end_s']} s | {b['text']} |")
        lines += ["", "En pantalla: " + " · ".join(s["on_screen"]),
                  f"Mensaje prellenado de WhatsApp: «{s['whatsapp_prefill']}»", ""]
    return "\n".join(lines)


def write_outputs(batch: dict[str, Any], kb: KnowledgeBase, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    jpath = out_dir / f"guiones_{stamp}.json"
    mpath = out_dir / f"guiones_{stamp}.md"
    jpath.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
    mpath.write_text(to_markdown(batch, kb), encoding="utf-8")
    return jpath, mpath


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Genera 5 guiones de 40 s para videos de avatar (HeyGen).")
    p.add_argument("--modo", choices=["auto", "llm", "plantilla"], default="auto")
    p.add_argument("--salida", type=Path, default=None, help="carpeta de salida (por defecto output/guiones)")
    p.add_argument("--heygen", action="store_true", help="armar los payloads de HeyGen (dry-run, sin gastar créditos)")
    p.add_argument("--enviar-heygen", action="store_true", help="con --heygen: enviar de verdad a la API de HeyGen")
    p.add_argument("--si", action="store_true", help="no pedir confirmación al enviar a HeyGen")
    args = p.parse_args(argv)
    settings = load_settings()
    kb = KnowledgeBase.load(settings.kb_path)
    batch = generate(kb, settings, args.modo)
    jpath, mpath = write_outputs(batch, kb, args.salida or settings.scripts_output_dir)
    for i, s in enumerate(batch["scripts"], 1):
        print(f"\n[{i}] {s['campaign_code']} · {s['angle']} ({s['word_count']} palabras, ≈{s['estimated_seconds']} s, "
              f"{s['source']})")
        for b in s["blocks"]:
            print(f"   {b['start_s']:>2}-{b['end_s']:<2} s  {b['text']}")
    print(f"\nGuiones guardados en:\n  {jpath}\n  {mpath}")
    if args.heygen:
        dry = not args.enviar_heygen
        if not dry and not args.si:
            from app.integrations.heygen_client import _confirm
            if not _confirm(f"Se enviarán {len(batch['scripts'])} guiones a HeyGen y se gastarán créditos."):
                print("Cancelado: no se envió nada a HeyGen.")
                return 1
        try:
            results = send_scripts(batch["scripts"], HeyGenClient.from_settings(settings, dry_run=dry))
        except HeyGenError as exc:
            print(f"ERROR HeyGen: {exc}", file=sys.stderr)
            return 2
        # Se guarda siempre, también con errores, para no perder los video_id de los guiones que sí se enviaron.
        hpath = jpath.with_name(jpath.stem + "_heygen.json")
        hpath.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        estado = "DRY-RUN: no se llamó a la API" if dry else "enviados"
        print(f"HeyGen ({estado}): {hpath}")
        errors = [r for r in results if r.get("error")]
        for r in errors:
            print(f"ERROR HeyGen {r['campaign_code']}: {r['error']}", file=sys.stderr)
        if errors:
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
