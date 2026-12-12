"""Base de conocimiento estricta de RAM Electronics.

Regla central: todo valor que contenga un marcador [COMPLETAR_...] es DESCONOCIDO. El sistema nunca lo muestra al
cliente ni al modelo de lenguaje como dato; en su lugar aparece "NO DISPONIBLE".

Uso como programa:
    python -m app.knowledge --verificar            # valida la estructura y lista los marcadores pendientes
    python -m app.knowledge --verificar --estricto # además falla (exit 1) si queda algún marcador: úsalo antes de producción
    python -m app.knowledge --exportar-faqs        # regenera data/faqs.md desde el JSON
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.textnorm import TOKEN_RE, extract_model_tokens, norm, norm_code, parse_int

PLACEHOLDER_RE = re.compile(r"\[COMPLETAR_[A-Z0-9_]*\]?")
TEMPLATE_VAR_RE = re.compile(r"\{([a-z_]+(?:\.[a-z_]+)+)\}")
# Folio de una solicitud (db.folio: RAM-000001). No es un modelo de equipo ni una cifra de precio o teléfono.
FOLIO_RE = re.compile(r"(?<![A-Za-z0-9])RAM[\s_\-‐‑‒–—]?\d{6}(?![A-Za-z0-9])", re.IGNORECASE)


def mask_folios(text: str) -> str:
    """Reemplaza los folios RAM-000001 por espacios (misma longitud), para que no cuenten como modelos ni cifras."""
    return FOLIO_RE.sub(lambda m: " " * len(m.group(0)), text or "")
UNKNOWN = "NO DISPONIBLE"
EQUIPMENT_TYPES = ("OLT", "ONT", "STB")
# Dato de la KB del que puede salir cada cifra y los temas de la oración que lo nombran (ver guardrails.TOPIC_RES).
NUMBER_FACT_PATHS: dict[str, dict[str, tuple[str, ...]]] = {
    "days": {
        "service_times.diagnosis_days": ("diagnostico",),
        "service_times.repair_days_olt": ("reparacion_olt", "reparacion"),
        "service_times.repair_days_ont_stb": ("reparacion_ont_stb", "reparacion"),
        "service_times.express_service": ("urgente",),
    },
    "months": {"warranty.months": ("garantia",)},
    "money": {
        "pricing.diagnosis_fee": ("diagnostico",),
        "pricing.reference_prices": ("reparacion", "reparacion_olt", "reparacion_ont_stb"),
        "pricing.volume_discounts": ("volumen",),
    },
}
REQUIRED_SECTIONS = ("company", "location", "contact", "equipment_types", "brands", "models", "process", "pricing",
                     "service_times", "warranty", "logistics", "commercial", "campaigns", "faqs")


def has_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        return bool(PLACEHOLDER_RE.search(value)) or "COMPLETAR_" in value
    if isinstance(value, list):
        return any(has_placeholder(v) for v in value)
    if isinstance(value, dict):
        return any(has_placeholder(v) for v in value.values())
    return False


def is_known(value: Any) -> bool:
    """Un valor es conocido si existe, no está vacío y no contiene marcadores."""
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    if isinstance(value, (list, dict)) and not value:
        return False
    return not has_placeholder(value)


@dataclass(frozen=True)
class ModelEntry:
    brand: str
    model: str
    type: str
    status: str
    codes: tuple[str, ...]  # formas canónicas: modelo + alias

    @property
    def confirmed(self) -> bool:
        return self.status == "confirmado"


class KnowledgeBase:
    def __init__(self, data: dict[str, Any], path: Path | None = None):
        self.data = data
        self.path = path
        self._models: list[ModelEntry] = []
        for m in data.get("models", []):
            if not is_known(m.get("model")):
                continue
            codes = tuple(dict.fromkeys(norm_code(x) for x in [m["model"], *m.get("aliases", [])] if norm_code(x)))
            self._models.append(ModelEntry(m.get("brand", ""), m["model"], m.get("type", ""), m.get("status", ""), codes))

    # ------------------------------------------------------------------------------------------------ carga
    @classmethod
    def load(cls, path: Path) -> "KnowledgeBase":
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        kb = cls(data, path)
        errors = kb.validate()
        if errors:
            raise ValueError(f"knowledge_base.json inválido ({path}):\n  - " + "\n  - ".join(errors))
        return kb

    # ------------------------------------------------------------------------------------------------ acceso
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def known(self, dotted: str) -> Any:
        """El valor si es conocido; None si falta o tiene marcador."""
        value = self.get(dotted)
        return value if is_known(value) else None

    @property
    def company_name(self) -> str:
        return self.known("company.name") or "RAM Electronics"

    def placeholders(self) -> list[tuple[str, str]]:
        """Lista (ruta, valor) de todos los marcadores pendientes."""
        out: list[tuple[str, str]] = []

        def walk(node: Any, path: str) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    if not k.startswith("_"):
                        walk(v, f"{path}.{k}" if path else k)
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    walk(v, f"{path}[{i}]")
            elif isinstance(node, str) and has_placeholder(node):
                out.append((path, node))

        walk(self.data, "")
        return out

    # ------------------------------------------------------------------------------------------------ marcas y modelos
    def brands(self, only_known: bool = True) -> list[dict[str, Any]]:
        return [b for b in self.data.get("brands", []) if not only_known or is_known(b.get("name"))]

    def brand_names(self) -> list[str]:
        return [b["name"] for b in self.brands()]

    def find_brand(self, text: str) -> str | None:
        t = f" {norm(text)} "
        for b in self.brands():
            for alias in [b["name"], *b.get("aliases", [])]:
                if alias and f" {norm(alias)} " in t:
                    return b["name"]
        return None

    def models(self) -> list[ModelEntry]:
        return list(self._models)

    def confirmed_models(self) -> list[ModelEntry]:
        return [m for m in self._models if m.confirmed]

    def model_status(self, token: str) -> str:
        """'confirmado', 'por_confirmar' o 'no_listado' para un modelo. La coincidencia es exacta sobre la forma
        canónica (MA5800-X7 = MA5800 X7 = ma5800x7); las variantes se agregan como alias en la KB, nunca se adivinan."""
        code = norm_code(token)
        best = "no_listado"
        for m in self._models:
            if code and code in m.codes:
                if m.confirmed:
                    return "confirmado"
                best = "por_confirmar"
        return best

    def is_confirmed_model(self, token: str) -> bool:
        return self.model_status(token) == "confirmado"

    def analyze_models(self, text: str) -> dict[str, list[str]]:
        """Modelos mencionados en un texto, separados en confirmados, por confirmar y no listados.

        Reconoce modelos de la KB aunque vengan partidos ('MA5800 X7', 'ZXA10 C320') uniendo hasta 3 tokens
        consecutivos; lo demás que parezca modelo (HG8247Q, X9000) queda como no listado. Los folios de solicitud
        (RAM-000001) y los códigos de campaña de la KB, con o sin guion (OLT-04, OLT04), no son modelos."""
        text = mask_folios(text)
        tokens = [(m.group(0), norm_code(m.group(0))) for m in TOKEN_RE.finditer(text or "")]
        index = {code: m for m in self._models for code in m.codes}
        result: dict[str, list[str]] = {"confirmed": [], "unconfirmed": [], "unlisted": []}
        covered: set[str] = set()
        i = 0
        while i < len(tokens):
            for width in (3, 2, 1):
                window = tokens[i:i + width]
                if len(window) < width:
                    continue
                entry = index.get("".join(code for _, code in window))
                if entry:
                    bucket = "confirmed" if entry.confirmed else "unconfirmed"
                    label = f"{entry.brand} {entry.model}".strip()
                    if label not in result[bucket]:
                        result[bucket].append(label)
                    covered.update(code for _, code in window)
                    i += width
                    break
            else:
                i += 1
        for raw in extract_model_tokens(text or "", self.campaigns()):
            if norm_code(raw) not in covered and raw not in result["unlisted"]:
                result["unlisted"].append(raw)
        return result

    # ------------------------------------------------------------------------------------------------ campañas
    def campaigns(self) -> dict[str, dict[str, Any]]:
        return {c["code"].upper(): c for c in self.data.get("campaigns", []) if is_known(c.get("code"))}

    # ------------------------------------------------------------------------------------------------ plantillas
    def render(self, template: str) -> str | None:
        """Sustituye {ruta.del.dato}. Devuelve None si algún dato es desconocido (para usar la respuesta alterna)."""
        missing = False

        def sub(m: re.Match[str]) -> str:
            nonlocal missing
            value = self.known(m.group(1))
            if value is None:
                missing = True
                return ""
            if isinstance(value, list):
                return "; ".join(str(v) for v in value)
            return str(value)

        out = TEMPLATE_VAR_RE.sub(sub, template)
        if missing or has_placeholder(out):
            return None
        return re.sub(r"\s+", " ", out).strip()

    def faqs(self) -> list[dict[str, Any]]:
        return list(self.data.get("faqs", []))

    def faq_answer(self, faq: dict[str, Any]) -> str:
        """Respuesta segura de una FAQ: la completa si todos sus datos existen, si no la alterna."""
        rendered = self.render(faq.get("answer", ""))
        if rendered:
            return rendered
        fallback = faq.get("answer_if_missing", "")
        return fallback if is_known(fallback) else "Esa información te la confirma un asesor."

    # ------------------------------------------------------------------------------------------------ números permitidos
    def number_facts(self) -> dict[str, dict[str, set[int]]]:
        """Cifras que la KB respalda, por unidad y por dato: {'days': {'service_times.diagnosis_days': {2, 3}}, ...}.
        El guardarraíl solo acepta una cifra si sale del dato del que habla la oración (NUMBER_FACT_PATHS)."""
        def ints(value: Any) -> set[int]:
            if not is_known(value):
                return set()
            text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
            nums = {int(x.replace(",", "")) for x in re.findall(r"\d{1,3}(?:,\d{3})+|\d+", text)}
            for word in re.findall(r"[a-záéíóú]+", text.lower()):
                n = parse_int(word)
                if n is not None and norm(word) not in {"un", "una", "uno", "medio", "media", "par"}:
                    nums.add(n)
            return nums

        return {unit: {path: ints(self.get(path)) for path in paths} for unit, paths in NUMBER_FACT_PATHS.items()}

    def allowed_numbers(self) -> dict[str, set[int]]:
        """Números que la KB respalda, por categoría ('days', 'months', 'money', 'phone'), sin distinguir el dato."""
        out: dict[str, set[int]] = {unit: set().union(*facts.values()) if facts else set()
                                    for unit, facts in self.number_facts().items()}
        out["phone"] = {int(re.sub(r"\D", "", str(v))) for v in (self.known("contact.phone"),
                                                                  self.known("contact.whatsapp_number"))
                        if v and re.sub(r"\D", "", str(v))}
        return out

    def allowed_urls(self) -> set[str]:
        """URLs que el agente puede citar, tal como están en la KB (sin la diagonal final). No se pasan a minúsculas:
        el dominio no distingue mayúsculas, pero la ruta sí (un enlace corto maps.app.goo.gl/AbC123 no es /abc123)."""
        urls = {self.known(p) for p in ("location.maps_url", "contact.website", "privacy.notice_url")}
        return {str(u).strip().rstrip("/") for u in urls if u}

    # ------------------------------------------------------------------------------------------------ vistas
    def sanitized(self) -> dict[str, Any]:
        """Copia de la KB con marcadores reemplazados por NO DISPONIBLE y sin metadatos internos."""
        def walk(node: Any) -> Any:
            if isinstance(node, dict):
                return {k: walk(v) for k, v in node.items() if not k.startswith("_")}
            if isinstance(node, list):
                return [walk(v) for v in node]
            if isinstance(node, str) and has_placeholder(node):
                return UNKNOWN
            return node

        return walk(copy.deepcopy(self.data))

    def facts_for_prompt(self) -> str:
        """HECHOS para el modelo: JSON saneado con las FAQ ya resueltas y los modelos separados por estado."""
        data = self.sanitized()
        data.pop("campaigns", None)
        data["brands"] = [b for b in data.get("brands", []) if b.get("name") != UNKNOWN]
        data["models"] = {
            "confirmados_se_pueden_ofrecer": [f"{m.brand} {m.model} ({m.type})" for m in self.confirmed_models()],
            "no_confirmados_requieren_diagnostico": [f"{m.brand} {m.model} ({m.type})" for m in self._models if not m.confirmed],
            "regla": "Cualquier modelo que no esté en confirmados_se_pueden_ofrecer NO está confirmado.",
        }
        data["faqs"] = [{"id": f["id"], "pregunta": f["question"], "respuesta": self.faq_answer(f)} for f in self.faqs()]
        return json.dumps(data, ensure_ascii=False, indent=1)

    def public_info(self) -> dict[str, Any]:
        """Datos seguros para la landing: solo valores conocidos."""
        types = {}
        for code, et in self.data.get("equipment_types", {}).items():
            types[code] = {
                "name": et.get("name"),
                "description": et.get("description"),
                "services": [{"name": s["name"], "description": s["description"]}
                             for s in et.get("services", []) if is_known(s.get("name")) and is_known(s.get("description"))],
            }
        return {
            "company": {k: self.known(f"company.{k}") for k in ("name", "tagline", "description")},
            "location": {k: self.known(f"location.{k}") for k in ("city", "area", "address", "maps_url", "reception_hours")},
            "contact": {k: self.known(f"contact.{k}") for k in ("whatsapp_number", "phone", "email", "business_hours")},
            "privacy_notice_url": self.known("privacy.notice_url"),
            "privacy": {"data_controller": self.known("privacy.data_controller"),
                        "address": self.known("location.address"),
                        "arco_contact": self.known("privacy.arco_contact"),
                        "notice_url": self.known("privacy.notice_url")},
            "target_customers": self.known("company.target_customers") or [],
            "value_proposition": self.known("company.value_proposition") or [],
            "equipment_types": types,
            "brands": [b["name"] for b in self.brands() if b.get("frequent")],
            "brands_policy": self.known("brands_policy"),
            "process": [s for s in self.get("process.steps", []) if is_known(s)],
            "foreign_shipping": bool(self.get("logistics.foreign_shipping.available")),
            "faqs": [{"question": f["question"], "answer": self.faq_answer(f)} for f in self.faqs()],
        }

    # ------------------------------------------------------------------------------------------------ validación
    def validate(self) -> list[str]:
        errors: list[str] = []
        for section in REQUIRED_SECTIONS:
            if section not in self.data:
                errors.append(f"falta la sección '{section}'")
        for code in self.data.get("equipment_types", {}):
            if code not in EQUIPMENT_TYPES:
                errors.append(f"equipment_types.{code}: solo se admiten {', '.join(EQUIPMENT_TYPES)}")
        for i, m in enumerate(self.data.get("models", [])):
            if m.get("status") not in {"confirmado", "por_confirmar"}:
                errors.append(f"models[{i}].status debe ser 'confirmado' o 'por_confirmar'")
            if m.get("status") == "confirmado" and not is_known(m.get("model")):
                errors.append(f"models[{i}]: un modelo confirmado no puede tener marcador")
            if m.get("type") not in EQUIPMENT_TYPES:
                errors.append(f"models[{i}].type debe ser OLT, ONT o STB")
        codes = [c.get("code", "") for c in self.data.get("campaigns", [])]
        for c in codes:
            if not re.fullmatch(r"(OLT|ONT|STB)-\d{2,3}", c):
                errors.append(f"campaña '{c}': el código debe tener la forma OLT-01, ONT-02 o STB-03")
        if len(codes) != len(set(codes)):
            errors.append("hay códigos de campaña repetidos")
        faqs = self.data.get("faqs", [])
        ids = [f.get("id") for f in faqs]
        if len(ids) != len(set(ids)):
            errors.append("hay ids de FAQ repetidos")
        for f in faqs:
            for key in ("id", "question", "keywords", "answer", "answer_if_missing"):
                if key not in f:
                    errors.append(f"FAQ {f.get('id', '?')}: falta '{key}'")
            if has_placeholder(f.get("answer_if_missing", "")):
                errors.append(f"FAQ {f.get('id')}: answer_if_missing no puede tener marcadores")
            for var in TEMPLATE_VAR_RE.findall(f.get("answer", "")):
                if self.get(var) is None:
                    errors.append(f"FAQ {f.get('id')}: la variable {{{var}}} no existe en la KB")
        return errors


# ---------------------------------------------------------------------------------------------------- faqs.md
FAQS_MD_HEADER = """<!-- ARCHIVO GENERADO desde data/knowledge_base.json con: python -m app.knowledge --exportar-faqs
     No lo edites a mano: edita las FAQ en el JSON y vuelve a exportar (una prueba verifica que estén sincronizados). -->
"""


def faqs_markdown(kb: KnowledgeBase) -> str:
    lines = [FAQS_MD_HEADER, f"# Preguntas frecuentes de ISPs y operadores · {kb.company_name}", "",
             "Cada respuesta tiene dos versiones: la **completa** usa datos de la base de conocimiento; mientras algún",
             "dato siga como `[COMPLETAR_...]`, el agente usa la **alterna**, que no promete nada que no esté confirmado.",
             ""]
    for i, f in enumerate(kb.faqs(), 1):
        lines += [f"## {i}. {f['question']}", "",
                  f"- **Respuesta completa (plantilla):** {f['answer']}",
                  f"- **Respuesta alterna (si falta algún dato):** {f['answer_if_missing']}",
                  f"- **Respuesta que da hoy el agente:** {kb.faq_answer(f)}",
                  f"- *Palabras clave:* {', '.join(f['keywords'])}", ""]
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    from app.config import load_settings

    parser = argparse.ArgumentParser(description="Valida la base de conocimiento y exporta las FAQ.")
    parser.add_argument("--kb", type=Path, default=None, help="ruta del JSON (por defecto KB_PATH o data/knowledge_base.json)")
    parser.add_argument("--verificar", action="store_true", help="valida y lista los marcadores [COMPLETAR_...] pendientes")
    parser.add_argument("--estricto", action="store_true", help="con --verificar: termina con 1 si queda algún marcador")
    parser.add_argument("--exportar-faqs", action="store_true", help="regenera data/faqs.md")
    args = parser.parse_args(argv)
    settings = load_settings()
    path = args.kb or settings.kb_path
    try:
        kb = KnowledgeBase.load(path)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    rc = 0
    if args.exportar_faqs:
        settings.faqs_md_path.write_text(faqs_markdown(kb), encoding="utf-8")
        print(f"FAQ exportadas a {settings.faqs_md_path}")
    if args.verificar or not args.exportar_faqs:
        pend = kb.placeholders()
        print(f"Estructura válida: {path}")
        print(f"Modelos confirmados: {len(kb.confirmed_models())} de {len(kb.models())} listados")
        print(f"Marcadores pendientes: {len(pend)}")
        for p, v in pend:
            print(f"  - {p}: {v}")
        for item in kb.data.get("_meta", {}).get("revisar_antes_de_produccion", []):
            print(f"  · revisar: {item}")
        if args.estricto and pend:
            print("NO LISTA PARA PRODUCCIÓN: completa los marcadores anteriores.", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
