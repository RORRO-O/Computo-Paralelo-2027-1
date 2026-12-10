#!/usr/bin/env python3
"""Consulta los leads guardados en SQLite (WhatsApp, landing y consola).

Uso:
    python scripts/ver_leads.py                      # últimos 20 leads
    python scripts/ver_leads.py --folio RAM-000003   # resumen completo para el vendedor
    python scripts/ver_leads.py --csv leads.csv      # exporta todos los leads a CSV (UTF-8 con BOM, abre en Excel)
    python scripts/ver_leads.py --guardarrail        # últimas respuestas que bloqueó el guardarraíl
    python scripts/ver_leads.py --db data/chat_cli.db
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.db import Database, folio  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Consulta los leads guardados.")
    p.add_argument("--db", type=Path, help="base SQLite (por defecto DB_PATH o data/leads.db)")
    p.add_argument("-n", type=int, default=20, help="cuántos leads mostrar")
    p.add_argument("--folio", help="mostrar el resumen de un lead, p. ej. RAM-000003")
    p.add_argument("--csv", type=Path, help="exportar todos los leads a este archivo CSV")
    p.add_argument("--guardarrail", action="store_true", help="ver las respuestas bloqueadas por el guardarraíl")
    args = p.parse_args(argv)

    db_path = args.db or load_settings().db_path
    if not Path(db_path).exists():
        print(f"No existe la base {db_path}: todavía no hay leads.")
        return 0
    db = Database(Path(db_path))

    if args.guardarrail:
        for ev in db.guardrail_events(args.n):
            print(f"{ev['created_at']} · {ev['rules']}\n  original:   {ev['original'][:200]}\n"
                  f"  reemplazo:  {ev['replacement'][:200]}\n")
        return 0
    if args.folio:
        m = re.fullmatch(r"(?:RAM-)?0*(\d+)", args.folio.strip().upper())
        lead = db.get_lead(int(m.group(1))) if m else None
        if not lead:
            print(f"No encontré el folio {args.folio}")
            return 1
        print(lead.get("summary") or lead)
        return 0
    if args.csv:
        leads = db.list_leads(1_000_000)
        if not leads:
            print("No hay leads para exportar.")
            return 0
        with args.csv.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["folio", *leads[0].keys()])
            w.writeheader()
            for lead in leads:
                w.writerow({"folio": folio(lead["id"]), **lead})
        print(f"{len(leads)} leads exportados a {args.csv}")
        return 0

    leads = db.list_leads(args.n)
    if not leads:
        print("Todavía no hay leads.")
        return 0
    for lead in leads:
        modelo = "confirmado" if lead["model_confirmed"] else "por confirmar"
        print(f"{folio(lead['id'])}  {lead['created_at']}  {lead['channel']:<8} {lead['campaign_code'] or '-':<7} "
              f"{lead['equipment_type']}  {lead['brand_model']} ({modelo})  {lead['quantity']} u.  "
              f"{lead['location']}  [{lead['status']}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
