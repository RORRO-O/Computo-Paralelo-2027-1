#!/usr/bin/env python3
"""Consulta los leads guardados en SQLite (WhatsApp, landing y consola).

Uso:
    python scripts/ver_leads.py                      # últimos 20 leads
    python scripts/ver_leads.py --folio RAM-000003   # resumen completo para el vendedor
    python scripts/ver_leads.py --csv                # exporta todos los leads a output/leads.csv (UTF-8 con BOM)
    python scripts/ver_leads.py --csv marzo.csv      # ...o a output/marzo.csv: una ruta relativa siempre se guarda
                                                     # dentro de output/ del proyecto, que está en .gitignore
    python scripts/ver_leads.py --csv /ruta/absoluta.csv  # una ruta absoluta se usa tal cual (fuera de cualquier
                                                          # repositorio: el CSV lleva datos personales)
    python scripts/ver_leads.py --guardarrail        # últimas respuestas que bloqueó el guardarraíl
    python scripts/ver_leads.py --db data/chat_cli.db
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.db import Database, folio  # noqa: E402

OUTPUT_DIR = ROOT / "output"
DEFAULT_CSV = OUTPUT_DIR / "leads.csv"
# Una celda que empieza con estos caracteres es una fórmula para Excel, LibreOffice o Sheets (HYPERLINK, DDE...).
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value: Any) -> Any:
    """Neutraliza la inyección de fórmulas: antepone un apóstrofo a todo texto que empiece como fórmula. Los datos
    vienen del formulario público y de WhatsApp, así que cualquiera puede escribirlos."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def plain(value: Any, limit: int | None = None) -> str:
    """Texto seguro para la terminal: sin caracteres de control (secuencias ANSI) ni de formato invisibles."""
    text = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in str(value)
                   if unicodedata.category(ch) != "Cf")
    text = " ".join(text.split())
    return text[:limit] if limit else text


def csv_destination(path: Path) -> Path:
    """Una ruta relativa se resuelve contra output/ del proyecto (ignorado por git), no contra el directorio actual:
    'leads.csv' corrido desde la raíz de otro repositorio quedaría sin ignorar, listo para git add."""
    if path.is_absolute():
        return path
    if path.parts and path.parts[0] == OUTPUT_DIR.name:  # 'output/leads.csv' ya apunta a la carpeta del proyecto
        return ROOT / path
    return OUTPUT_DIR / path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Consulta los leads guardados.")
    p.add_argument("--db", type=Path, help="base SQLite (por defecto DB_PATH o data/leads.db)")
    p.add_argument("-n", type=int, default=20, help="cuántos leads mostrar")
    p.add_argument("--folio", help="mostrar el resumen de un lead, p. ej. RAM-000003")
    p.add_argument("--csv", type=Path, nargs="?", const=DEFAULT_CSV,
                   help="exportar todos los leads a CSV (por defecto output/leads.csv; una ruta relativa se guarda "
                        "dentro de output/)")
    p.add_argument("--guardarrail", action="store_true", help="ver las respuestas bloqueadas por el guardarraíl")
    args = p.parse_args(argv)

    db_path = args.db or load_settings().db_path
    if not Path(db_path).exists():
        print(f"No existe la base {db_path}: todavía no hay leads.")
        return 0
    db = Database(Path(db_path))

    if args.guardarrail:
        for ev in db.guardrail_events(args.n):
            print(f"{ev['created_at']} · {plain(ev['rules'])}\n  original:   {plain(ev['original'], 200)}\n"
                  f"  reemplazo:  {plain(ev['replacement'], 200)}\n")
        return 0
    if args.folio:
        m = re.fullmatch(r"(?:RAM-)?0*(\d+)", args.folio.strip().upper())
        lead = db.get_lead(int(m.group(1))) if m else None
        if not lead:
            print(f"No encontré el folio {args.folio}")
            return 1
        summary = lead.get("summary")
        print("\n".join(plain(line) for line in summary.splitlines()) if summary else plain(lead))
        return 0
    if args.csv:
        leads = db.list_leads(1_000_000)
        if not leads:
            print("No hay leads para exportar.")
            return 0
        destino = csv_destination(args.csv)
        destino.parent.mkdir(parents=True, exist_ok=True)
        with destino.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["folio", *leads[0].keys()])
            w.writeheader()
            for lead in leads:
                w.writerow({k: csv_cell(v) for k, v in {"folio": folio(lead["id"]), **lead}.items()})
        print(f"{len(leads)} leads exportados a {destino}")
        return 0

    leads = db.list_leads(args.n)
    if not leads:
        print("Todavía no hay leads.")
        return 0
    for lead in leads:
        modelo = "confirmado" if lead["model_confirmed"] else "por confirmar"
        campaign = plain(lead["campaign_code"] or "-")
        print(f"{folio(lead['id'])}  {lead['created_at']}  {lead['channel']:<8} {campaign:<7} "
              f"{lead['equipment_type']}  {plain(lead['brand_model'], 80)} ({modelo})  {lead['quantity']} u.  "
              f"{plain(lead['location'], 80)}  [{lead['status']}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
