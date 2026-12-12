"""Configuración del sistema leída de variables de entorno (y de .env si existe).

Todas las rutas relativas se resuelven contra la raíz del proyecto (la carpeta que contiene app/).
Los secretos nunca se imprimen: usa Settings.describe() para ver qué está configurado.
"""
from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Modelo por defecto: la familia Sonnet más reciente (el usuario pidió "claude-sonnet").
DEFAULT_MODEL = "claude-sonnet-5-5"

# Entornos donde se toleran webhooks sin firma y se publican /docs y /openapi.json. Cualquier otro valor de APP_ENV
# (también uno mal escrito o vacío) se trata como producción: falla cerrado.
DEV_ENVS = frozenset({"development", "dev", "desarrollo", "test", "testing", "local"})
PROD_ENVS = frozenset({"production", "produccion", "producción", "prod"})

# Hilos del despachador del webhook. El trabajo es de E/S (espera al LLM y a Graph API), así que conviene más de uno
# por núcleo; el tope por contacto, y no el tamaño del pool, es lo que contiene a un contacto que abusa.
DEFAULT_INBOUND_WORKERS = 16
# Tope de segundos para los timeouts y pausas configurables (un valor enorme o infinito rompe el cliente HTTP).
MAX_SECONDS = 3600.0
# Mensajes que el límite por contacto deja pasar a la cola en una ventana, además de RATE_LIMIT_MESSAGES: el aviso de
# pausa, una petición de asesor, una baja ('No me contacten'), una orden explícita de cancelar, un aviso a ventas por
# un mensaje con datos que excedió el límite y la respuesta al primer archivo sin texto (los demás archivos sin texto
# y los textos silenciados solo se registran, sin contar contra el tope). La cola por contacto nunca es menor que
# RATE_LIMIT_MESSAGES + LIMIT_EXTRA_PER_WINDOW: el límite, y no la cola, es lo que silencia una ráfaga, y nunca se
# descarta por cola llena lo que el límite dejó pasar. (Ronda 4: era 4; la baja y la cancelación sumaron 2.)
LIMIT_EXTRA_PER_WINDOW = 6
# Tope de la cola por contacto cuando INBOUND_MAX_PENDING_PER_CONTACT no está definido (si el piso es mayor, se usa
# el piso, sin advertencia).
DEFAULT_MAX_PENDING_PER_CONTACT = 25
# Fotos, audios, documentos y stickers sin texto por contacto y ventana: no cuentan contra RATE_LIMIT_MESSAGES (no
# llaman al modelo y solo el primero recibe respuesta), pero tienen su propio tope.
DEFAULT_RATE_LIMIT_MEDIA = 100
# Mínimo de MAX_REPLY_CHARS: el guardarraíl corta las respuestas a ese largo; con 0 o un negativo el bot enviaría
# respuestas vacías (quedaría mudo) y con muy pocos caracteres cortaría a media frase.
MIN_REPLY_CHARS = 200
# Niveles de log que acepta LOG_LEVEL, además de los de logging (DEBUG, INFO, WARNING/WARN, ERROR, CRITICAL/FATAL):
# TRACE es el nivel de uvicorn.
EXTRA_LOG_LEVELS = {"TRACE": 5}

# Valores que acepta output_config.effort. El SDK no los valida (es un TypedDict): un valor fuera de esta lista
# provocaría un 400 en cada llamada y dejaría al agente en modo KB local sin aviso.
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def normalize_effort(value: str | None, default: str) -> str:
    """'Low' -> 'low'. Si el valor no es válido, regresa `default`."""
    v = (value or "").strip().lower()
    return v if v in VALID_EFFORTS else default


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "si", "sí", "yes", "on"}


def _env_int(name: str, default: int, warnings: list[str] | None = None, *, minimum: int | None = None) -> int:
    """Entero. Un valor que no es entero, o menor que `minimum`, usa el de defecto (y se reporta si se pasa
    `warnings`: log y /health)."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        if warnings is not None:
            warnings.append(f"{name}={raw!r} no es un número entero; se usa {default}")
        return default
    if minimum is not None and value < minimum:
        if warnings is not None:
            warnings.append(f"{name}={raw!r} debe ser un entero mayor o igual que {minimum}; se usa {default}")
        return default
    return value


def log_level_number(name: str | None) -> int | None:
    """Número del nivel de log ('info' -> 20, 'trace' -> 5); None si logging no lo reconoce."""
    key = (name or "").strip().upper()
    if not key:
        return None
    return logging.getLevelNamesMapping().get(key, EXTRA_LOG_LEVELS.get(key))


def _env_log_level(warnings: list[str]) -> str:
    """LOG_LEVEL reconocido por logging (o TRACE de uvicorn). Un valor desconocido ('verbose') impedía arrancar el
    servicio: ahora usa INFO con advertencia."""
    raw = _env("LOG_LEVEL")
    if not raw:
        return "INFO"
    if log_level_number(raw) is None:
        warnings.append(f"LOG_LEVEL={raw!r} no es un nivel válido (DEBUG, INFO, WARNING, ERROR, CRITICAL o TRACE); "
                        "se usa INFO")
        return "INFO"
    return raw.upper()


def _env_float(name: str, default: float, warnings: list[str], *, maximum: float = MAX_SECONDS,
               zero_disables: bool = False) -> float:
    """Número positivo, finito y no mayor que `maximum`, con decimales ('60.5'). Con `zero_disables`, cualquier
    escritura de cero ('0', '0.00', '00') vale 0 (desactivado). Un valor inválido ('abc', '-1', 'nan', 'inf',
    '1e308') se reporta (log y /health) y usa el de defecto."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if zero_disables and value == 0.0:
        return 0.0
    if math.isfinite(value) and 0 < value <= maximum:
        return value
    rango = f"entre 0 y {maximum:g}" if zero_disables else f"mayor que 0 y no mayor que {maximum:g}"
    warnings.append(f"{name}={raw!r} no es un número {rango}; se usa {default}")
    return default


def _env_effort(name: str, default: str, warnings: list[str]) -> str:
    raw = _env(name) or default  # vacío ("ANTHROPIC_EFFORT=" en .env) = sin definir
    value = normalize_effort(raw, "")
    if value:
        return value
    warnings.append(f"{name}={raw!r} no es válido ({' | '.join(VALID_EFFORTS)}); se usa {default}")
    return default


def _path(name: str, default: str) -> Path:
    p = Path(_env(name, default))
    return p if p.is_absolute() else PROJECT_ROOT / p


@dataclass
class Settings:
    app_env: str = "production"  # sin APP_ENV se asume producción (falla cerrado); desarrollo se declara explícito
    log_level: str = "INFO"

    # Anthropic
    anthropic_api_key: str = ""
    anthropic_model: str = DEFAULT_MODEL
    anthropic_effort: str = "low"  # punto de partida recomendado para chat
    anthropic_script_effort: str = "medium"
    anthropic_server_fallback: bool = True  # respaldo del servidor solo ante rechazos por políticas
    anthropic_timeout_s: float = 20.0  # chat: el prospecto no debe esperar; sin reintentos
    anthropic_script_timeout_s: float = 600.0  # guionista (streaming, salida larga)
    anthropic_cooldown_s: float = 30.0  # pausa del LLM tras 429/529/timeout; 0 la desactiva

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
    rate_limit_messages: int = 20  # mensajes por contacto (sin contar archivos sin texto)
    rate_limit_window_s: int = 600
    rate_limit_media: int = DEFAULT_RATE_LIMIT_MEDIA  # archivos sin texto por contacto y ventana
    form_rate_limit: int = 5  # envíos del formulario por IP
    form_rate_window_s: int = 600

    # Procesamiento de mensajes entrantes: pool propio y acotado (no comparte hilos con la landing ni con /health).
    # 0 = sin pool: el webhook procesa cada mensaje en un hilo del servidor antes de responder (solo pruebas, consola
    # y desarrollo; fuera de desarrollo, load_settings lo sube a DEFAULT_INBOUND_WORKERS).
    inbound_workers: int = DEFAULT_INBOUND_WORKERS
    # Mensajes en espera por contacto (sin contar el que se está procesando). Nunca menor que
    # rate_limit_messages + LIMIT_EXTRA_PER_WINDOW: así el límite por contacto, y no la cola, es lo que silencia una
    # ráfaga.
    inbound_max_pending_per_contact: int = DEFAULT_MAX_PENDING_PER_CONTACT

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in PROD_ENVS

    @property
    def is_dev_env(self) -> bool:
        """Entornos donde se toleran webhooks sin firma (con advertencia) y se publican /docs y /openapi.json.
        Cualquier otro valor de APP_ENV, incluido uno vacío o mal escrito, se trata como producción."""
        return self.app_env.strip().lower() in DEV_ENVS

    @property
    def effective_max_pending(self) -> int:
        """Tope real de la cola por contacto: al menos rate_limit_messages + LIMIT_EXTRA_PER_WINDOW."""
        return max(1, self.inbound_max_pending_per_contact, self.rate_limit_messages + LIMIT_EXTRA_PER_WINDOW)

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    # Valores de entorno inválidos que se reemplazaron por el de defecto (se muestran en describe()).
    config_warnings: list[str] = field(default_factory=list)

    @property
    def whatsapp_enabled(self) -> bool:
        return bool(self.whatsapp_token and self.phone_number_id)

    def describe(self) -> dict[str, str]:
        """Resumen sin secretos, para /health y la consola."""
        out = {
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
        if self.config_warnings:
            out["advertencias_config"] = " · ".join(self.config_warnings)
        return out


def load_settings(env_file: Path | None = None) -> Settings:
    """Lee .env (si existe) sin sobrescribir variables ya definidas en el entorno."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
    warnings: list[str] = []
    app_env = _env("APP_ENV")
    if not app_env:
        app_env = "production"
        warnings.append("APP_ENV no está definido: se trata como producción (exige WHATSAPP_APP_SECRET y oculta "
                        "/docs); en tu equipo escribe APP_ENV=development en .env")
    elif app_env.lower() not in DEV_ENVS | PROD_ENVS:
        warnings.append(f"APP_ENV={app_env!r} no se reconoce: se trata como producción (exige WHATSAPP_APP_SECRET "
                        f"y oculta /docs)")
    dev_env = app_env.lower() in DEV_ENVS
    # 0 o un negativo dejaba al bot mudo con todos los prospectos: el límite no se puede desactivar; un valor menor
    # que 1 (o que no es entero) usa el de defecto, con advertencia en el log y en /health.
    rate_limit_messages = _env_int("RATE_LIMIT_MESSAGES", 20, warnings, minimum=1)
    settings = Settings(
        app_env=app_env,
        log_level=_env_log_level(warnings),
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        anthropic_model=_env("ANTHROPIC_MODEL", DEFAULT_MODEL),
        anthropic_effort=_env_effort("ANTHROPIC_EFFORT", "low", warnings),
        anthropic_script_effort=_env_effort("ANTHROPIC_SCRIPT_EFFORT", "medium", warnings),
        anthropic_server_fallback=_env_bool("ANTHROPIC_SERVER_FALLBACK", True),
        anthropic_timeout_s=_env_float("ANTHROPIC_TIMEOUT_S", 20.0, warnings),
        anthropic_script_timeout_s=_env_float("ANTHROPIC_SCRIPT_TIMEOUT_S", 600.0, warnings),
        anthropic_cooldown_s=_env_float("ANTHROPIC_COOLDOWN_S", 30.0, warnings, zero_disables=True),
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
        max_reply_chars=_env_int("MAX_REPLY_CHARS", 1200, warnings, minimum=MIN_REPLY_CHARS),
        # Un negativo sería LIMIT -1 en SQLite: todo el historial en cada turno.
        history_turns=_env_int("HISTORY_TURNS", 8, warnings, minimum=0),
        rate_limit_messages=rate_limit_messages,
        rate_limit_window_s=_env_int("RATE_LIMIT_WINDOW_S", 600, warnings, minimum=1),
        rate_limit_media=_env_int("RATE_LIMIT_MEDIA", DEFAULT_RATE_LIMIT_MEDIA, warnings, minimum=1),
        inbound_workers=_inbound_workers(dev_env, warnings),
        inbound_max_pending_per_contact=_max_pending(rate_limit_messages, warnings),
    )
    settings.config_warnings = warnings
    for w in warnings:
        log.warning("Configuración: %s", w)
    return settings


def _inbound_workers(dev_env: bool, warnings: list[str]) -> int:
    """INBOUND_WORKERS <= 0 deja el webhook sin pool: cada mensaje se procesa (con la llamada al LLM) antes de
    responder a Meta. Solo se permite en desarrollo y pruebas; en cualquier otro entorno se usa el valor por
    omisión."""
    workers = _env_int("INBOUND_WORKERS", DEFAULT_INBOUND_WORKERS, warnings)
    if workers > 0:
        return workers
    if dev_env:
        return 0
    warnings.append(f"INBOUND_WORKERS={workers} solo se permite en desarrollo y pruebas; se usa "
                    f"{DEFAULT_INBOUND_WORKERS}")
    return DEFAULT_INBOUND_WORKERS


def _max_pending(rate_limit_messages: int, warnings: list[str]) -> int:
    """La cola por contacto debe caber lo que el límite por contacto deja pasar en una ventana (rate_limit_messages
    + LIMIT_EXTRA_PER_WINDOW): si no, con los hilos ocupados el despachador descartaría mensajes que el límite sí
    aceptó, entre ellos la petición de asesor que el aviso de pausa invita a escribir, o una baja.

    Solo se advierte (log y /health) si el operador escribió INBOUND_MAX_PENDING_PER_CONTACT y queda debajo del piso;
    sin la variable se usa en silencio max(25, piso): con RATE_LIMIT_MESSAGES=22 la advertencia culpaba a una
    variable que nadie definió."""
    floor = max(1, rate_limit_messages + LIMIT_EXTRA_PER_WINDOW)
    if not os.environ.get("INBOUND_MAX_PENDING_PER_CONTACT", "").strip():
        return max(DEFAULT_MAX_PENDING_PER_CONTACT, floor)
    value = _env_int("INBOUND_MAX_PENDING_PER_CONTACT", max(DEFAULT_MAX_PENDING_PER_CONTACT, floor), warnings)
    if value < floor:
        warnings.append(f"INBOUND_MAX_PENDING_PER_CONTACT={value} es menor que RATE_LIMIT_MESSAGES + "
                        f"{LIMIT_EXTRA_PER_WINDOW}; se usa {floor}")
        return floor
    return value
