"""Conector opcional con la API v3 de HeyGen para convertir un guion en video de avatar.

Por defecto trabaja en modo dry-run: arma y muestra el payload exacto, pero NO llama a la API ni gasta créditos.
HeyGen no tiene modo de prueba gratuito para POST /v3/videos, así que para enviar de verdad hay que pedirlo
explícitamente (--enviar) y confirmar (o pasar --si).

API vigente (los endpoints v1/v2 se retiraron el 31-oct-2026):
  POST /v3/videos                      crear video (type "avatar": avatar_id + script)
  GET  /v3/videos/{video_id}           estado; video_url cuando status == "completed" (URL que expira)
  GET  /v3/avatars/looks               looks disponibles; el "id" del look es HEYGEN_AVATAR_ID
  GET  /v3/models/audio/voices         voces (public/private, filtro por idioma y locale)
  GET  /v3/videos/voice-capabilities   motores de voz válidos por idioma
  GET  /v3/users/me                    verifica la llave y muestra el saldo

Variables: HEYGEN_API_KEY y HEYGEN_AVATAR_ID (obligatorias para enviar); HEYGEN_VOICE_ID (opcional: sin ella se usa
la voz por defecto del avatar); HEYGEN_VOICE_ENGINE / HEYGEN_VOICE_MODEL / HEYGEN_VOICE_LOCALE (motor de voz).
Uso:
    python -m app.integrations.heygen_client --guiones output/guiones/guiones_AAAAMMDD_HHMMSS.json      # dry-run
    python -m app.integrations.heygen_client --guiones output/guiones/....json --indice 2 --enviar     # 1 video
    python -m app.integrations.heygen_client --guiones ... --enviar --subtitulos                       # con SRT
Si un envío falla a medias, reenvía el MISMO archivo de guiones (no regeneres): la Idempotency-Key sale del payload, así
que HeyGen devuelve el video ya creado en las siguientes 24 h en lugar de cobrar otro. Las opciones de envío que
cambian el payload (subtítulos) se guardan en el archivo de guiones ("heygen_options") y se reutilizan al reenviar, aunque
se omita --subtitulos. La pista de reintento que se imprime al fallar trae un comando por guion fallido, con su --indice
y las mismas opciones: seguirla nunca envía (ni cobra) un guion que no se quiso enviar.
    python -m app.integrations.heygen_client --estado <video_id>
    python -m app.integrations.heygen_client --avatares | --voces [es] | --capacidades | --cuenta
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shlex
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings, load_settings

log = logging.getLogger(__name__)

API_BASE = "https://api.heygen.com"
CREATE_PATH = "/v3/videos"
STATUS_PATH = "/v3/videos/{video_id}"
LOOKS_PATH = "/v3/avatars/looks"
VOICES_PATH = "/v3/models/audio/voices"
CAPABILITIES_PATH = "/v3/videos/voice-capabilities"
ME_PATH = "/v3/users/me"
MAX_SCRIPT_CHARS = 5000  # límite documentado de guion por escena
TERMINAL_STATUSES = {"completed", "failed"}
# Errores tras los cuales no tiene sentido seguir enviando el resto del lote.
FATAL_CODES = {"unauthorized", "insufficient_credit", "usage_limit_reached", "subscription_required",
               "trial_limit_exceeded", "plan_upgrade_required", "insufficient_api_key_scope",
               "api_endpoint_disabled", "phone_verification_required", "endpoint_retired", "missing_config"}
RETRYABLE_CODES = {"rate_limit_exceeded", "request_in_progress", "internal_error", "voice_provider_error",
                   "bad_gateway", "gateway_timeout", "service_unavailable"}
RETRY_WAIT_S = 3.0  # un solo reintento por guion, con la misma Idempotency-Key (no cobra dos veces)
REQUIRED_SCRIPT_KEYS = ("campaign_code", "angle", "full_text")
SEND_OPTIONS_KEY = "heygen_options"  # en el JSON de guiones: opciones de envío que entran al payload ({"caption": bool})
_sleep = time.sleep  # reemplazable en pruebas


class HeyGenError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, code: str | None = None,
                 request_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.request_id = request_id

    @property
    def fatal(self) -> bool:
        return self.code in FATAL_CODES or self.status in {401, 402, 410}

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE_CODES or (self.status is not None and self.status >= 500)


@dataclass
class HeyGenResult:
    dry_run: bool
    payload: dict[str, Any]
    idempotency_key: str
    video_id: str | None = None
    status: str | None = None
    response: dict[str, Any] = field(default_factory=dict)


class HeyGenClient:
    def __init__(self, api_key: str = "", avatar_id: str = "", voice_id: str = "", dry_run: bool = True,
                 http: httpx.Client | None = None, base_url: str = API_BASE, voice_engine: str = "heygen_voice",
                 voice_model: str = "heygen-voice-1", voice_locale: str = "", resolution: str = "720p",
                 aspect_ratio: str = "9:16"):
        self.api_key = api_key
        self.avatar_id = avatar_id
        self.voice_id = voice_id
        self.voice_engine = voice_engine.strip()
        self.voice_model = voice_model.strip()
        self.voice_locale = voice_locale.strip()
        self.resolution = resolution
        self.aspect_ratio = aspect_ratio
        self.dry_run = dry_run
        self.base_url = base_url.rstrip("/")
        self._http = http

    @classmethod
    def from_settings(cls, settings: Settings, dry_run: bool = True, http: httpx.Client | None = None) -> "HeyGenClient":
        return cls(settings.heygen_api_key, settings.heygen_avatar_id, settings.heygen_voice_id, dry_run=dry_run,
                   http=http, voice_engine=settings.heygen_voice_engine, voice_model=settings.heygen_voice_model,
                   voice_locale=settings.heygen_voice_locale, resolution=settings.heygen_resolution,
                   aspect_ratio=settings.heygen_aspect_ratio)

    @property
    def http(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(timeout=30)
        return self._http

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        h = {"X-Api-Key": self.api_key, "Content-Type": "application/json", "Accept": "application/json"}
        if idempotency_key:
            h["Idempotency-Key"] = idempotency_key
        return h

    # ------------------------------------------------------------------------------------------ payload
    def voice_settings(self, speed: float = 1.0) -> dict[str, Any]:
        """HeyGen recomienda enviar siempre engine_settings: si se omite, el motor se elige al renderizar y el video
        puede fallar después de creado. HEYGEN_VOICE_ENGINE=auto lo omite a propósito."""
        vs: dict[str, Any] = {"speed": speed}
        if self.voice_engine and self.voice_engine.lower() != "auto":
            es: dict[str, Any] = {"engine_type": self.voice_engine}
            if self.voice_model:
                es["model"] = self.voice_model
            vs["engine_settings"] = es
        if self.voice_locale:
            vs["locale"] = self.voice_locale  # acento (p. ej. es-MX), no el idioma; el idioma se detecta del guion
        return vs

    def build_payload(self, script_text: str, title: str, caption: bool = False, speed: float = 1.0,
                      callback_id: str | None = None) -> dict[str, Any]:
        text = " ".join(script_text.split())
        if not text:
            raise HeyGenError("el guion está vacío")
        if len(text) > MAX_SCRIPT_CHARS:
            raise HeyGenError(f"el guion excede {MAX_SCRIPT_CHARS} caracteres")
        payload: dict[str, Any] = {
            "type": "avatar",
            "avatar_id": self.avatar_id or "<HEYGEN_AVATAR_ID>",
            "title": title[:100],
            "script": text,
            "resolution": self.resolution,
            "aspect_ratio": self.aspect_ratio,
            "voice_settings": self.voice_settings(speed),
        }
        if self.voice_id:  # sin voice_id HeyGen usa la voz por defecto del avatar
            payload["voice_id"] = self.voice_id
        if caption:
            payload["caption"] = {"file_format": "srt"}
        if callback_id:
            payload["callback_id"] = callback_id[:100]
        return payload

    @staticmethod
    def idempotency_key(payload: dict[str, Any]) -> str:
        """Determinista: reenviar el mismo guion en las siguientes 24 h devuelve el mismo video, no cobra otro."""
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return f"ram-{digest[:48]}"

    # ------------------------------------------------------------------------------------------ llamadas
    def create_video(self, script_text: str, title: str, **kwargs: Any) -> HeyGenResult:
        payload = self.build_payload(script_text, title, **kwargs)
        key = self.idempotency_key(payload)
        if self.dry_run:
            log.info("[HeyGen dry-run] no se llamó a la API: %s", title)
            return HeyGenResult(dry_run=True, payload=payload, idempotency_key=key)
        missing = self.missing_config()
        if missing:
            raise HeyGenError(f"faltan variables para enviar a HeyGen: {', '.join(missing)}", code="missing_config")
        r = self.http.post(self.base_url + CREATE_PATH, headers=self._headers(key), json=payload)
        data = self._json(r)
        info = data.get("data")
        info = info if isinstance(info, dict) else {}
        video_id = info.get("video_id")
        if not video_id:
            raise HeyGenError(f"HeyGen no devolvió video_id: {json.dumps(data, ensure_ascii=False)[:300]}",
                              status=r.status_code)
        return HeyGenResult(dry_run=False, payload=payload, idempotency_key=key, video_id=video_id,
                            status=info.get("status"), response=data)

    def missing_config(self) -> list[str]:
        """Variables obligatorias para enviar de verdad que no están configuradas."""
        return [n for n, v in (("HEYGEN_API_KEY", self.api_key), ("HEYGEN_AVATAR_ID", self.avatar_id)) if not v]

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.api_key:
            raise HeyGenError("falta HEYGEN_API_KEY")
        r = self.http.get(self.base_url + path, headers=self._headers(), params=params)
        return self._json(r)

    @staticmethod
    def _shape_error(path: str, what: str, value: Any) -> HeyGenError:
        return HeyGenError(f"HeyGen respondió {path} con una forma inesperada: se esperaba {what} y llegó "
                           f"{type(value).__name__}", code="unexpected_response")

    def _data(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """`data` de una respuesta 2xx. Estos endpoints siempre la traen: si falta (o es null), la respuesta no es de
        HeyGen o cambió de forma, y se reporta como error en lugar de mostrarse como un resultado vacío."""
        body = self._get(path, params)
        if body.get("data") is None:
            keys = ", ".join(sorted(map(str, body))) or "ninguna"
            raise HeyGenError(f"HeyGen respondió {path} con una forma inesperada: falta 'data' (claves: {keys[:100]})",
                              code="unexpected_response")
        return body["data"]

    def _data_dict(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """`data` de una respuesta que debe ser un objeto ({} solo si HeyGen manda `data` vacío)."""
        data = self._data(path, params)
        if data == [] or data == {}:
            return {}
        if not isinstance(data, dict):
            raise self._shape_error(path, "un objeto en 'data'", data)
        return data

    def _data_list(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """`data` de una respuesta que debe ser una lista de objetos ([] solo si HeyGen manda `data` vacío)."""
        return self._list_of_dicts(path, self._data(path, params))

    def _list_of_dicts(self, path: str, data: Any) -> list[dict[str, Any]]:
        if data is None or data == [] or data == {}:
            return []
        if not isinstance(data, list):
            raise self._shape_error(path, "una lista en 'data'", data)
        bad = next((x for x in data if not isinstance(x, dict)), None)
        if bad is not None:
            raise self._shape_error(path, "una lista de objetos", bad)
        return data

    def get_status(self, video_id: str) -> dict[str, Any]:
        """Devuelve data de GET /v3/videos/{id}: status (pending|processing|completed|failed), video_url, duration,
        failure_code y failure_message. Un estado desconocido debe tratarse como no terminal."""
        return self._data_dict(STATUS_PATH.format(video_id=video_id))

    def list_looks(self, ownership: str = "private", limit: int = 50) -> list[dict[str, Any]]:
        return self._data_list(LOOKS_PATH, {"ownership": ownership, "limit": limit})

    def list_voices(self, language: str = "es", locale: str = "", voice_type: str = "public",
                    limit: int = 50) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"type": voice_type, "language": language, "limit": limit}
        if locale:
            params["locale"] = locale
        return self._data_list(VOICES_PATH, params)

    def voice_capabilities(self) -> list[dict[str, Any]]:
        return self._list_of_dicts(CAPABILITIES_PATH, self._data_dict(CAPABILITIES_PATH).get("capabilities"))

    def account(self) -> dict[str, Any]:
        return self._data_dict(ME_PATH)

    @staticmethod
    def _json(r: httpx.Response) -> dict[str, Any]:
        try:
            data: Any = r.json()
            parsed = True
        except ValueError:
            data, parsed = None, False
        if r.status_code < 400 and not isinstance(data, dict):
            # Un 2xx que no es un objeto JSON no viene de la API (portal cautivo, proxy, página de mantenimiento) o
            # cambió de forma: es un error, no una respuesta vacía.
            what = f"JSON con raíz de tipo {type(data).__name__}" if parsed else "un cuerpo que no es JSON"
            try:
                where = f" {r.request.url.path}"
            except RuntimeError:  # respuesta sin petición asociada
                where = ""
            raise HeyGenError(f"HeyGen respondió {r.status_code}{where} con una forma inesperada: llegó {what} y se "
                              f"esperaba un objeto JSON (¿un portal cautivo o un proxy?): "
                              f"{' '.join(r.text.split())[:120]!r}", status=r.status_code,
                              code="unexpected_response", request_id=r.headers.get("X-HeyGen-Request-Id"))
        if not isinstance(data, dict):
            data = {"raw": (str(data) if parsed else r.text)[:300]}
        err = data.get("error")
        if r.status_code >= 400 or err:
            err = err if isinstance(err, dict) else {"message": str(err or data)[:300]}
            code = err.get("code")
            request_id = err.get("request_id") or r.headers.get("X-HeyGen-Request-Id")
            msg = f"HeyGen respondió {r.status_code}"
            if code:
                msg += f" [{code}]"
            msg += f": {str(err.get('message', ''))[:300]}"
            if err.get("param"):
                msg += f" (param: {err['param']})"
            if r.status_code == 429 and r.headers.get("Retry-After"):
                msg += f" (reintenta en {r.headers['Retry-After']} s)"
            if request_id:
                msg += f" (request_id: {request_id})"
            raise HeyGenError(msg, status=r.status_code, code=code, request_id=request_id)
        return data


# ------------------------------------------------------------------------------------------------- CLI
def _confirm(prompt: str) -> bool:
    try:
        return input(f"{prompt} [escribe SI para confirmar]: ").strip().upper() in {"SI", "SÍ"}
    except EOFError:
        return False


def validate_scripts_file(data: Any) -> list[dict[str, Any]]:
    """Lista de guiones de un JSON del guionista, o HeyGenError con un mensaje claro."""
    if isinstance(data, list):
        raise HeyGenError("ese archivo parece un resultado de HeyGen (*_heygen.json); usa el guiones_<fecha>.json")
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, list) or not scripts:
        raise HeyGenError("el JSON no trae una lista 'scripts' con guiones")
    for i, s in enumerate(scripts, 1):
        if not isinstance(s, dict) or any(not isinstance(s.get(k), str) or not s.get(k) for k in REQUIRED_SCRIPT_KEYS):
            raise HeyGenError(f"el guion {i} no tiene {', '.join(REQUIRED_SCRIPT_KEYS)}")
    return scripts


def saved_send_options(data: Any) -> dict[str, Any]:
    """Opciones de envío guardadas en el JSON de guiones (por el guionista con --heygen o por un envío anterior)."""
    opts = data.get(SEND_OPTIONS_KEY) if isinstance(data, dict) else None
    if not isinstance(opts, dict):
        return {}
    return {"caption": opts["caption"]} if isinstance(opts.get("caption"), bool) else {}


def _store_send_options(path: Path, data: dict[str, Any], options: dict[str, Any]) -> None:
    """Guarda en el JSON de guiones las opciones con que se envió, para que un reenvío arme el mismo payload (y la
    misma Idempotency-Key) aunque se omita la bandera. Si no se puede escribir, solo se avisa."""
    data[SEND_OPTIONS_KEY] = dict(options)
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"AVISO: no se pudieron guardar las opciones de envío en {path} ({exc}); al reenviar repite las "
              "mismas banderas (--subtitulos) para conservar la Idempotency-Key.", file=sys.stderr)


def retry_hints(guiones: Path | str, results: list[dict[str, Any]], indices: list[int], total: int, *,
                caption: bool, assume_yes: bool) -> list[str]:
    """Comandos para reintentar EXACTAMENTE lo que falló, con las mismas opciones de envío (--subtitulos, --si).

    `indices` son los números (1..total) en el archivo de los guiones que se quisieron enviar, en el orden de
    `results`. Hay un comando por guion fallido, con su --indice: seguir la pista nunca envía (ni cobra) un guion que
    no se quiso enviar. Si fallaron todos los guiones del archivo, basta un comando sin --indice."""
    if len(results) == len(indices):
        failed = [i for i, r in zip(indices, results) if r.get("error")]
    else:  # no se sabe cuál falló (p. ej. una excepción antes de enviar): se repite el mismo subconjunto
        failed = list(indices)
    if not failed:
        return []
    base = f"python -m app.integrations.heygen_client --guiones {shlex.quote(str(guiones))}"
    opts = " --enviar" + (" --subtitulos" if caption else "") + (" --si" if assume_yes else "")
    if failed == list(range(1, total + 1)):
        return [base + opts]
    return [f"{base} --indice {i}{opts}" for i in failed]


def print_retry_hints(hints: list[str]) -> None:
    if not hints:
        return
    print("Para reintentar solo lo que falló, reenvía el MISMO archivo (misma Idempotency-Key, no cobra dos veces"
          + ("; un comando por guion" if len(hints) > 1 else "") + "):", file=sys.stderr)
    for h in hints:
        print(f"  {h}", file=sys.stderr)


def _cells(*values: Any) -> str:
    """Una fila de texto separada por tabuladores, tolerante a valores de cualquier tipo."""
    return "\t".join(",".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v) for v in values)


def _create_with_retry(client: HeyGenClient, text: str, title: str, code: str, caption: bool) -> HeyGenResult:
    """Un reintento ante errores transitorios. Es seguro: el payload es el mismo, así que la Idempotency-Key también
    y HeyGen devuelve el video ya creado si la primera petición sí llegó."""
    for attempt in (1, 2):
        try:
            return client.create_video(text, title=title, callback_id=code, caption=caption)
        except HeyGenError as exc:
            if attempt == 2 or not exc.retryable:
                raise
        except httpx.TransportError:
            if attempt == 2:
                raise
        log.warning("HeyGen: reintento de %s con la misma Idempotency-Key", code)
        _sleep(RETRY_WAIT_S)
    raise HeyGenError("sin respuesta de HeyGen")  # no se alcanza


def send_scripts(scripts: list[dict[str, Any]], client: HeyGenClient, caption: bool = False) -> list[dict[str, Any]]:
    """Envía (o simula) cada guion. Nunca lanza: cada error queda en el resultado de su guion para no perder los
    video_id ya creados. Se detiene solo ante un error fatal para todo el lote (llave inválida, sin saldo, endpoint
    retirado, falta configuración)."""
    out: list[dict[str, Any]] = []
    for i, s in enumerate(scripts):
        code = str(s.get("campaign_code") or f"guion_{i + 1}") if isinstance(s, dict) else f"guion_{i + 1}"
        entry: dict[str, Any] = {"campaign_code": code, "dry_run": client.dry_run}
        fatal = False
        try:
            if not isinstance(s, dict) or any(not s.get(k) for k in REQUIRED_SCRIPT_KEYS):
                raise HeyGenError(f"guion incompleto: se requieren {', '.join(REQUIRED_SCRIPT_KEYS)}")
            title = f"{code} · {s['angle']}"
            entry["title"] = title
            res = _create_with_retry(client, str(s["full_text"]), title, code, caption)
            entry |= {"dry_run": res.dry_run, "video_id": res.video_id, "status": res.status,
                      "idempotency_key": res.idempotency_key, "payload": res.payload}
        except HeyGenError as exc:
            entry |= {"error": str(exc), "error_code": exc.code}
            fatal = exc.fatal
        except httpx.TimeoutException as exc:
            entry |= {"error": f"tiempo agotado ({type(exc).__name__}): estado desconocido; el video pudo crearse. "
                               "Reenvía este mismo archivo (misma Idempotency-Key) para recuperarlo sin pagar otro.",
                      "error_code": "timeout_unknown_state"}
        except Exception as exc:  # noqa: BLE001 - un error de red o de formato no debe perder los video_id anteriores
            entry |= {"error": f"error inesperado ({type(exc).__name__}): {str(exc)[:200]}", "error_code": None}
        out.append(entry)
        if fatal:
            for j, rest in enumerate(scripts[i + 1:], i + 2):
                rest_code = rest.get("campaign_code") if isinstance(rest, dict) else None
                out.append({"campaign_code": rest_code or f"guion_{j}", "dry_run": client.dry_run,
                            "error": "no enviado: el lote se detuvo por un error anterior"})
            break
    return out


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Envía guiones a la API v3 de HeyGen (dry-run por defecto).")
    p.add_argument("--guiones", type=Path, help="JSON generado por app.agents.script_generator")
    p.add_argument("--indice", type=int, help="enviar solo el guion N (1-5)")
    p.add_argument("--enviar", action="store_true", help="llamar de verdad a la API (gasta créditos)")
    p.add_argument("--subtitulos", action="store_true", help="pedir a HeyGen el archivo de subtítulos (SRT)")
    p.add_argument("--si", action="store_true", help="no pedir confirmación interactiva al enviar")
    p.add_argument("--estado", metavar="VIDEO_ID", help="consultar el estado de un video")
    p.add_argument("--avatares", nargs="?", const="private", choices=["private", "public"],
                   help="listar looks de avatar (el id es HEYGEN_AVATAR_ID)")
    p.add_argument("--voces", metavar="IDIOMA", nargs="?", const="es", help="listar voces públicas (por defecto es)")
    p.add_argument("--locale", default="", help="con --voces: acento, p. ej. es-MX")
    p.add_argument("--capacidades", action="store_true", help="motores de voz válidos por idioma")
    p.add_argument("--cuenta", action="store_true", help="verificar la llave y ver el saldo")
    args = p.parse_args(argv)
    settings = load_settings()
    client = HeyGenClient.from_settings(settings, dry_run=not args.enviar)
    try:
        return _run(p, args, client)
    except HeyGenError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except httpx.HTTPError as exc:  # red, DNS, timeout…: mensaje claro, sin traceback
        print(f"ERROR: falla de red con HeyGen ({type(exc).__name__}): {str(exc)[:200]}", file=sys.stderr)
        return 2
    except (ValueError, KeyError, AttributeError, TypeError) as exc:  # una respuesta con otra forma
        print(f"ERROR: HeyGen respondió con una forma inesperada ({type(exc).__name__}): {str(exc)[:200]}",
              file=sys.stderr)
        return 2


def _run(p: argparse.ArgumentParser, args: argparse.Namespace, client: HeyGenClient) -> int:
    if args.estado:
        print(json.dumps(client.get_status(args.estado), ensure_ascii=False, indent=2))
        return 0
    if args.avatares:
        for lk in client.list_looks(args.avatares):
            print(_cells(lk.get("id"), lk.get("name"), lk.get("avatar_type"),
                         f"motores={','.join(map(str, lk.get('supported_api_engines') or []))}",
                         f"voz={lk.get('default_voice_id')}"))
        return 0
    if args.voces:
        for v in client.list_voices(args.voces, args.locale):
            print(_cells(v.get("voice_id"), v.get("language"), v.get("locale"), v.get("gender"), v.get("name")))
        return 0
    if args.capacidades:
        print(json.dumps(client.voice_capabilities(), ensure_ascii=False, indent=2))
        return 0
    if args.cuenta:
        print(json.dumps(client.account(), ensure_ascii=False, indent=2))
        return 0
    if not args.guiones:
        p.error("indica --guiones, --estado, --avatares, --voces, --capacidades o --cuenta")
    if args.guiones.name.endswith("_heygen.json"):
        p.error("ese archivo es un resultado de HeyGen; indica el guiones_<fecha>.json del guionista")
    try:
        data = json.loads(args.guiones.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        p.error(f"no se pudo leer {args.guiones}: {exc}")
    scripts = validate_scripts_file(data)
    total = len(scripts)
    indices = list(range(1, total + 1))  # número de cada guion enviado dentro del archivo (para la pista)
    if args.indice is not None:
        if not 1 <= args.indice <= len(scripts):
            p.error(f"--indice debe estar entre 1 y {len(scripts)}")
        scripts = [scripts[args.indice - 1]]
        indices = [args.indice]
    # Las opciones que entran al payload se toman también del archivo: un reenvío sin --subtitulos arma el mismo
    # payload que el primer envío, así que la Idempotency-Key no cambia y HeyGen no cobra otra vez.
    saved = saved_send_options(data)
    caption = bool(args.subtitulos)
    if not caption and saved.get("caption"):
        caption = True
        print("Se usan las opciones de envío guardadas en el archivo (subtítulos SRT) para conservar la "
              "Idempotency-Key.", file=sys.stderr)
    elif caption and saved.get("caption") is False:
        print("AVISO: este archivo se preparó sin subtítulos; con --subtitulos cambia la Idempotency-Key y HeyGen "
              "crearía (y cobraría) videos nuevos en lugar de devolver los ya creados.", file=sys.stderr)
    if args.enviar:
        missing = client.missing_config()
        if missing:  # antes de pedir confirmación: sin llaves no se gasta nada y no se repite el error 5 veces
            print(f"ERROR: faltan variables para enviar a HeyGen: {', '.join(missing)}", file=sys.stderr)
            return 2
        if not args.si and not _confirm(f"Se enviarán {len(scripts)} guion(es) a HeyGen y se gastarán créditos."):
            print("Cancelado: no se envió nada.")
            return 1
        if saved.get("caption") != caption:  # antes de enviar: si el envío se corta, el reenvío ya las tiene
            _store_send_options(args.guiones, data, {"caption": caption})
    results = send_scripts(scripts, client, caption=caption)
    for r in results:
        if r.get("error"):
            print(f"{r['campaign_code']}: ERROR {r['error']}", file=sys.stderr)
        elif r["dry_run"]:
            print(f"--- DRY-RUN {r['campaign_code']} (no se llamó a la API) ---")
            print(json.dumps(r["payload"], ensure_ascii=False, indent=2))
        else:
            print(f"{r['campaign_code']}: video_id={r['video_id']} (consulta con --estado {r['video_id']})")
    if any(r.get("error") for r in results) and args.enviar:
        print_retry_hints(retry_hints(args.guiones, results, indices, total, caption=caption, assume_yes=args.si))
    return 2 if any(r.get("error") for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
