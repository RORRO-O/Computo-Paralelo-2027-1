"""Persistencia en SQLite (data/leads.db): leads, estado de conversaciones, mensajes, deduplicación y auditoría.

Una conexión por operación (sqlite3 es seguro así entre hilos) en modo WAL. Las fechas se guardan en UTC ISO-8601.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      TEXT NOT NULL,
    channel         TEXT NOT NULL,              -- whatsapp | landing | cli
    contact_id      TEXT,                       -- wa_id o teléfono del formulario
    contact_name    TEXT,
    company         TEXT,
    phone           TEXT,
    email           TEXT,
    equipment_type  TEXT NOT NULL,
    brand_model     TEXT NOT NULL,
    model_confirmed INTEGER NOT NULL DEFAULT 0, -- 1 si el modelo está confirmado en la KB
    quantity        INTEGER NOT NULL,
    symptoms        TEXT NOT NULL,
    location        TEXT NOT NULL,
    campaign_code   TEXT,                       -- OLT-01, ONT-02... (primer contacto)
    campaign_known  INTEGER NOT NULL DEFAULT 0, -- 1 si el código existe en la KB
    referral_json   TEXT,                       -- datos de anuncio Click-to-WhatsApp, si los hubo
    consent_json    TEXT,                       -- evidencia del consentimiento (formulario): fecha, aviso, casillas
    status          TEXT NOT NULL DEFAULT 'nuevo',
    summary         TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
    contact_id       TEXT PRIMARY KEY,
    channel          TEXT NOT NULL,
    profile_name     TEXT,
    stage            TEXT NOT NULL DEFAULT 'chat', -- chat | capturing | completed
    slots_json       TEXT NOT NULL DEFAULT '{}',
    notes_json       TEXT NOT NULL DEFAULT '[]',   -- modelos ya advertidos, etc.
    campaign_code    TEXT,                          -- primer código detectado (atribución first-touch)
    last_campaign    TEXT,                          -- último código detectado
    referral_json    TEXT,
    lead_id          INTEGER,
    handoff          INTEGER NOT NULL DEFAULT 0,
    message_count    INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id  TEXT NOT NULL,
    direction   TEXT NOT NULL,                -- in | out
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    meta_json   TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_contact ON messages(contact_id, id);
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id  TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guardrail_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    contact_id  TEXT,
    rules       TEXT NOT NULL,
    details     TEXT NOT NULL,
    original    TEXT NOT NULL,
    replacement TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def folio(lead_id: int) -> str:
    return f"RAM-{lead_id:06d}"


@dataclass
class Conversation:
    contact_id: str
    channel: str
    profile_name: str | None = None
    stage: str = "chat"
    slots: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    campaign_code: str | None = None
    last_campaign: str | None = None
    referral: dict[str, Any] | None = None
    lead_id: int | None = None
    handoff: bool = False
    message_count: int = 0
    is_new: bool = True


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            self._migrate(con)

    # Columnas agregadas después de la primera versión: una base existente las recibe con ALTER TABLE.
    _ADDED_COLUMNS = {"leads": {"consent_json": "TEXT"}}

    def _migrate(self, con: sqlite3.Connection) -> None:
        for table, cols in self._ADDED_COLUMNS.items():
            have = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols.items():
                if name not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    # ------------------------------------------------------------------------------------ deduplicación
    def mark_processed(self, message_id: str) -> bool:
        """True si el mensaje es nuevo; False si ya se había procesado (Meta reintenta entregas)."""
        with self.connect() as con:
            cur = con.execute("INSERT OR IGNORE INTO processed_messages(message_id, created_at) VALUES (?, ?)",
                              (message_id, utcnow()))
            return cur.rowcount == 1

    # ------------------------------------------------------------------------------------ conversaciones
    def get_conversation(self, contact_id: str, channel: str) -> Conversation:
        with self.connect() as con:
            row = con.execute("SELECT * FROM conversations WHERE contact_id = ?", (contact_id,)).fetchone()
        if row is None:
            return Conversation(contact_id=contact_id, channel=channel)
        return Conversation(
            contact_id=row["contact_id"], channel=row["channel"], profile_name=row["profile_name"], stage=row["stage"],
            slots=json.loads(row["slots_json"] or "{}"), notes=json.loads(row["notes_json"] or "[]"),
            campaign_code=row["campaign_code"], last_campaign=row["last_campaign"],
            referral=json.loads(row["referral_json"]) if row["referral_json"] else None, lead_id=row["lead_id"],
            handoff=bool(row["handoff"]), message_count=row["message_count"], is_new=False)

    def save_conversation(self, c: Conversation) -> None:
        now = utcnow()
        with self.connect() as con:
            con.execute(
                """INSERT INTO conversations(contact_id, channel, profile_name, stage, slots_json, notes_json,
                       campaign_code, last_campaign, referral_json, lead_id, handoff, message_count, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(contact_id) DO UPDATE SET
                       profile_name=excluded.profile_name, stage=excluded.stage, slots_json=excluded.slots_json,
                       notes_json=excluded.notes_json, campaign_code=excluded.campaign_code,
                       last_campaign=excluded.last_campaign, referral_json=excluded.referral_json,
                       lead_id=excluded.lead_id, handoff=excluded.handoff, message_count=excluded.message_count,
                       updated_at=excluded.updated_at""",
                (c.contact_id, c.channel, c.profile_name, c.stage, json.dumps(c.slots, ensure_ascii=False),
                 json.dumps(c.notes, ensure_ascii=False), c.campaign_code, c.last_campaign,
                 json.dumps(c.referral, ensure_ascii=False) if c.referral else None, c.lead_id, int(c.handoff),
                 c.message_count, now, now))
        c.is_new = False

    def delete_conversation(self, contact_id: str) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM conversations WHERE contact_id = ?", (contact_id,))
            con.execute("DELETE FROM messages WHERE contact_id = ?", (contact_id,))

    # ------------------------------------------------------------------------------------ mensajes
    def add_message(self, contact_id: str, direction: str, text: str, meta: dict[str, Any] | None = None) -> None:
        with self.connect() as con:
            con.execute("INSERT INTO messages(contact_id, direction, text, created_at, meta_json) VALUES (?,?,?,?,?)",
                        (contact_id, direction, text, utcnow(), json.dumps(meta, ensure_ascii=False) if meta else None))

    def recent_messages(self, contact_id: str, limit: int) -> list[dict[str, str]]:
        with self.connect() as con:
            rows = con.execute("SELECT direction, text FROM messages WHERE contact_id = ? ORDER BY id DESC LIMIT ?",
                               (contact_id, limit)).fetchall()
        return [{"direction": r["direction"], "text": r["text"]} for r in reversed(rows)]

    # ------------------------------------------------------------------------------------ leads
    def insert_lead(self, lead: dict[str, Any]) -> int:
        cols = ["created_at", "channel", "contact_id", "contact_name", "company", "phone", "email", "equipment_type",
                "brand_model", "model_confirmed", "quantity", "symptoms", "location", "campaign_code", "campaign_known",
                "referral_json", "consent_json", "status", "summary"]
        row = {c: lead.get(c) for c in cols}
        row["created_at"] = row["created_at"] or utcnow()
        row["status"] = row["status"] or "nuevo"
        row["model_confirmed"] = int(bool(row["model_confirmed"]))
        row["campaign_known"] = int(bool(row["campaign_known"]))
        with self.connect() as con:
            cur = con.execute(f"INSERT INTO leads({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                              [row[c] for c in cols])
            return int(cur.lastrowid)

    def update_lead_summary(self, lead_id: int, summary: str) -> None:
        with self.connect() as con:
            con.execute("UPDATE leads SET summary = ? WHERE id = ?", (summary, lead_id))

    def get_lead(self, lead_id: int) -> dict[str, Any] | None:
        with self.connect() as con:
            row = con.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return dict(row) if row else None

    def list_leads(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM leads ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------------------------ auditoría
    def log_guardrail(self, contact_id: str | None, rules: list[str], details: list[str], original: str,
                      replacement: str) -> None:
        with self.connect() as con:
            con.execute("INSERT INTO guardrail_events(created_at, contact_id, rules, details, original, replacement) "
                        "VALUES (?,?,?,?,?,?)",
                        (utcnow(), contact_id, ",".join(sorted(set(rules))), " | ".join(details), original, replacement))

    def guardrail_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM guardrail_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
