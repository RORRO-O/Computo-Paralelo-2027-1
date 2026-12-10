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
    python -m app.integrations.heygen_client --estado <video_id>
    python -m app.integrations.heygen_client --avatares | --voces [es] | --capacidades | --cuenta
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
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
               "api_endpoint_disabled", "phone_verification_required", "endpoint_retired"}
RETRYABLE_CODES = {"rate_limit_exceeded", "request_in_progress", "internal_error", "voice_provider_error",
                   "bad_gateway", "gateway_timeout", "service_unavailable"}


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
        missing = [n for n, v in (("HEYGEN_API_KEY", self.api_key), ("HEYGEN_AVATAR_ID", self.avatar_id)) if not v]
        if missing:
            raise HeyGenError(f"faltan variables para enviar a HeyGen: {', '.join(missing)}")
        r = self.http.post(self.base_url + CREATE_PATH, headers=self._headers(key), json=payload)
        data = self._json(r)
        info = data.get("data") or {}
        video_id = info.get("video_id")
        if not video_id:
            raise HeyGenError(f"HeyGen no devolvió video_id: {json.dumps(data, ensure_ascii=False)[:300]}",
                              status=r.status_code)
        return HeyGenResult(dry_run=False, payload=payload, idempotency_key=key, video_id=video_id,
                            status=info.get("status"), response=data)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.api_key:
            raise HeyGenError("falta HEYGEN_API_KEY")
        r = self.http.get(self.base_url + path, headers=self._headers(), params=params)
        return self._json(r)

    def get_status(self, video_id: str) -> dict[str, Any]:
        """Devuelve data de GET /v3/videos/{id}: status (pending|processing|completed|failed), video_url, duration,
        failure_code y failure_message. Un estado desconocido debe tratarse como no terminal."""
        return self._get(STATUS_PATH.format(video_id=video_id)).get("data") or {}

    def list_looks(self, ownership: str = "private", limit: int = 50) -> list[dict[str, Any]]:
        return self._get(LOOKS_PATH, {"ownership": ownership, "limit": limit}).get("data") or []

    def list_voices(self, language: str = "es", locale: str = "", voice_type: str = "public",
                    limit: int = 50) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"type": voice_type, "language": language, "limit": limit}
        if locale:
            params["locale"] = locale
        return self._get(VOICES_PATH, params).get("data") or []

    def voice_capabilities(self) -> list[dict[str, Any]]:
        return (self._get(CAPABILITIES_PATH).get("data") or {}).get("capabilities") or []

    def account(self) -> dict[str, Any]:
        return self._get(ME_PATH).get("data") or {}

    @staticmethod
    def _json(r: httpx.Response) -> dict[str, Any]:
        try:
            data = r.json()
        except ValueError:
            data = {"raw": r.text[:300]}
        if not isinstance(data, dict):
            data = {"raw": str(data)[:300]}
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


def send_scripts(scripts: list[dict[str, Any]], client: HeyGenClient) -> list[dict[str, Any]]:
    """Envía (o simula) cada guion. Un error en un guion se registra y se sigue con el siguiente, salvo que sea
    fatal para todo el lote (llave inválida, sin saldo, endpoint retirado): entonces se detiene."""
    out: list[dict[str, Any]] = []
    for i, s in enumerate(scripts):
        title = f"{s['campaign_code']} · {s['angle']}"
        entry: dict[str, Any] = {"campaign_code": s["campaign_code"], "title": title}
        try:
            res = client.create_video(s["full_text"], title=title, callback_id=s["campaign_code"])
            entry |= {"dry_run": res.dry_run, "video_id": res.video_id, "status": res.status,
                      "idempotency_key": res.idempotency_key, "payload": res.payload}
        except HeyGenError as exc:
            entry |= {"dry_run": client.dry_run, "error": str(exc), "error_code": exc.code}
            out.append(entry)
            if exc.fatal:
                for rest in scripts[i + 1:]:
                    out.append({"campaign_code": rest["campaign_code"], "dry_run": client.dry_run,
                                "error": "no enviado: el lote se detuvo por un error anterior"})
                break
            continue
        out.append(entry)
    return out


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Envía guiones a la API v3 de HeyGen (dry-run por defecto).")
    p.add_argument("--guiones", type=Path, help="JSON generado por app.agents.script_generator")
    p.add_argument("--indice", type=int, help="enviar solo el guion N (1-5)")
    p.add_argument("--enviar", action="store_true", help="llamar de verdad a la API (gasta créditos)")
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
        if args.estado:
            print(json.dumps(client.get_status(args.estado), ensure_ascii=False, indent=2))
            return 0
        if args.avatares:
            for lk in client.list_looks(args.avatares):
                print(f"{lk.get('id')}\t{lk.get('name')}\t{lk.get('avatar_type')}\t"
                      f"motores={','.join(lk.get('supported_api_engines') or [])}\tvoz={lk.get('default_voice_id')}")
            return 0
        if args.voces:
            for v in client.list_voices(args.voces, args.locale):
                print(f"{v.get('voice_id')}\t{v.get('language')}\t{v.get('locale')}\t{v.get('gender')}\t{v.get('name')}")
            return 0
        if args.capacidades:
            print(json.dumps(client.voice_capabilities(), ensure_ascii=False, indent=2))
            return 0
        if args.cuenta:
            print(json.dumps(client.account(), ensure_ascii=False, indent=2))
            return 0
        if not args.guiones:
            p.error("indica --guiones, --estado, --avatares, --voces, --capacidades o --cuenta")
        data = json.loads(args.guiones.read_text(encoding="utf-8"))
        scripts = data["scripts"]
        if args.indice:
            if not 1 <= args.indice <= len(scripts):
                p.error(f"--indice debe estar entre 1 y {len(scripts)}")
            scripts = [scripts[args.indice - 1]]
        if args.enviar and not args.si and not _confirm(f"Se enviarán {len(scripts)} guion(es) a HeyGen y se gastarán créditos."):
            print("Cancelado: no se envió nada.")
            return 1
        results = send_scripts(scripts, client)
        for r in results:
            if r.get("error"):
                print(f"{r['campaign_code']}: ERROR {r['error']}", file=sys.stderr)
            elif r["dry_run"]:
                print(f"--- DRY-RUN {r['campaign_code']} (no se llamó a la API) ---")
                print(json.dumps(r["payload"], ensure_ascii=False, indent=2))
            else:
                print(f"{r['campaign_code']}: video_id={r['video_id']} (consulta con --estado {r['video_id']})")
        return 2 if any(r.get("error") for r in results) else 0
    except HeyGenError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
