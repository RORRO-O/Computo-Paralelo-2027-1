"""Configuración del sistema leída de variables de entorno (y de .env si existe).

Todas las rutas relativas se resuelven contra la raíz del proyecto (la carpeta que contiene app/).
Los secretos nunca se imprimen: usa Settings.describe() para ver qué está configurado.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Modelo por defecto: la familia Sonnet más reciente (el usuario pidió "claude-sonnet").
DEFAULT_MODEL = "claude-sonnet-5-5"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "si", "sí", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _path(name: str, default: str) -> Path:
    p = Path(_env(name, default))
    return p if p.is_absolute() else PROJECT_ROOT / p


@dataclass
class Settings:
    app_env: str = "development"
    log_level: str = "INFO"

    # Anthropic
    anthropic_api_key: str = ""
    anthropic_model: str = DEFAULT_MODEL
    anthropic_effort: str = "low"  # punto de partida recomendado para chat
    anthropic_script_effort: str = "medium"
    anthropic_server_fallback: bool = True
    anthropic_timeout_s: float = 45.0

    # WhatsApp Business Cloud API
    whatsapp_token: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    phone_number_id: str = ""
    whatsapp_api_version: str = "v27.0"  # versión más reciente de Graph API al 2026-12-09
    whatsapp_graph_base: str = "https://graph.facebook.com"

    # HeyGen
    heygen_api_key: str = ""
    heygen_avatar_id: str = ""
    heygen_voice_id: str = ""
    heygen_voice_engine: str = "heygen_voice"  # "auto" = no enviar engine_settings
    heygen_voice_model: str = "heygen-voice-1"
    heygen_voice_locale: str = ""  # acento, p. ej. es-MX (solo si voice-capabilities lo lista)
    heygen_resolution: str = "720p"
    heygen_aspect_ratio: str = "9:16"

    # Notificaciones al equipo comercial
    notify_webhook_url: str = ""
    sales_whatsapp_to: str = ""

    # Rutas
    kb_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "knowledge_base.json")
    faqs_md_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "faqs.md")
    db_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "leads.db")
    notifications_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "notificaciones")
    scripts_output_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "output" / "guiones")
    static_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "static")

    # Límites
    max_inbound_chars: int = 2000
    max_reply_chars: int = 1200
    history_turns: int = 8
    rate_limit_messages: int = 20  # mensajes por contacto
    rate_limit_window_s: int = 600
    form_rate_limit: int = 5  # envíos del formulario por IP
    form_rate_window_s: int = 600

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "produccion", "producción", "prod"}

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    @property
    def whatsapp_enabled(self) -> bool:
        return bool(self.whatsapp_token and self.phone_number_id)

    def describe(self) -> dict[str, str]:
        """Resumen sin secretos, para /health y la consola."""
        return {
            "app_env": self.app_env,
            "llm": f"{self.anthropic_model} (effort={self.anthropic_effort})" if self.llm_enabled else "sin ANTHROPIC_API_KEY: modo KB local",
            "whatsapp_envio": "configurado" if self.whatsapp_enabled else "simulado (sin WHATSAPP_TOKEN o PHONE_NUMBER_ID)",
            "firma_webhook": "verificada" if self.whatsapp_app_secret else "SIN VERIFICAR (falta WHATSAPP_APP_SECRET)",
            "heygen": "configurado" if self.heygen_api_key and self.heygen_avatar_id else "no configurado",
            "notificaciones": ", ".join(
                x for x in [
                    "archivo",
                    "webhook" if self.notify_webhook_url else "",
                    "whatsapp_ventas" if self.sales_whatsapp_to else "",
                ] if x
            ),
        }


def load_settings(env_file: Path | None = None) -> Settings:
    """Lee .env (si existe) sin sobrescribir variables ya definidas en el entorno."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
    return Settings(
        app_env=_env("APP_ENV", "development"),
        log_level=_env("LOG_LEVEL", "INFO"),
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        anthropic_model=_env("ANTHROPIC_MODEL", DEFAULT_MODEL),
        anthropic_effort=_env("ANTHROPIC_EFFORT", "low"),
        anthropic_script_effort=_env("ANTHROPIC_SCRIPT_EFFORT", "medium"),
        anthropic_server_fallback=_env_bool("ANTHROPIC_SERVER_FALLBACK", True),
        anthropic_timeout_s=float(_env_int("ANTHROPIC_TIMEOUT_S", 45)),
        whatsapp_token=_env("WHATSAPP_TOKEN"),
        whatsapp_verify_token=_env("WHATSAPP_VERIFY_TOKEN"),
        whatsapp_app_secret=_env("WHATSAPP_APP_SECRET"),
        phone_number_id=_env("PHONE_NUMBER_ID"),
        whatsapp_api_version=_env("WHATSAPP_API_VERSION", "v27.0"),
        whatsapp_graph_base=_env("WHATSAPP_GRAPH_BASE", "https://graph.facebook.com"),
        heygen_api_key=_env("HEYGEN_API_KEY"),
        heygen_avatar_id=_env("HEYGEN_AVATAR_ID"),
        heygen_voice_id=_env("HEYGEN_VOICE_ID"),
        heygen_voice_engine=_env("HEYGEN_VOICE_ENGINE", "heygen_voice"),
        heygen_voice_model=_env("HEYGEN_VOICE_MODEL", "heygen-voice-1"),
        heygen_voice_locale=_env("HEYGEN_VOICE_LOCALE"),
        heygen_resolution=_env("HEYGEN_RESOLUTION", "720p"),
        heygen_aspect_ratio=_env("HEYGEN_ASPECT_RATIO", "9:16"),
        notify_webhook_url=_env("NOTIFY_WEBHOOK_URL"),
        sales_whatsapp_to=_env("SALES_WHATSAPP_TO"),
        kb_path=_path("KB_PATH", "data/knowledge_base.json"),
        faqs_md_path=_path("FAQS_MD_PATH", "data/faqs.md"),
        db_path=_path("DB_PATH", "data/leads.db"),
        notifications_dir=_path("NOTIFICATIONS_DIR", "data/notificaciones"),
        scripts_output_dir=_path("SCRIPTS_OUTPUT_DIR", "output/guiones"),
        max_reply_chars=_env_int("MAX_REPLY_CHARS", 1200),
        history_turns=_env_int("HISTORY_TURNS", 8),
        rate_limit_messages=_env_int("RATE_LIMIT_MESSAGES", 20),
        rate_limit_window_s=_env_int("RATE_LIMIT_WINDOW_S", 600),
    )
