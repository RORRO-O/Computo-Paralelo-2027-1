"""Cliente de HeyGen (API v3): dry-run sin llamadas, payload v3 correcto y manejo de errores por error.code."""
from __future__ import annotations

import json

import httpx
import pytest

from app.integrations.heygen_client import HeyGenClient, HeyGenError, send_scripts


def _sin_red() -> httpx.Client:
    def boom(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"dry-run no debe llamar a la red: {request.url}")
    return httpx.Client(transport=httpx.MockTransport(boom))


def _guion(code: str = "OLT-01") -> dict:
    return {"campaign_code": code, "angle": "prueba", "full_text": "Hola. " * 20}


def test_dry_run_no_llama_a_la_api() -> None:
    c = HeyGenClient(api_key="k", avatar_id="look_1", dry_run=True, http=_sin_red())
    r = c.create_video("Guion de prueba para el avatar.", title="OLT-01 · prueba")
    assert r.dry_run and r.video_id is None


def test_payload_v3() -> None:
    c = HeyGenClient(avatar_id="look_1", voice_id="voz_1", voice_locale="es-MX")
    p = c.build_payload("  Guion   de prueba. ", title="t", caption=True, callback_id="OLT-01")
    assert p["type"] == "avatar" and p["avatar_id"] == "look_1" and p["script"] == "Guion de prueba."
    assert p["aspect_ratio"] == "9:16" and p["resolution"] == "720p" and p["voice_id"] == "voz_1"
    assert p["voice_settings"]["engine_settings"] == {"engine_type": "heygen_voice", "model": "heygen-voice-1"}
    assert p["voice_settings"]["locale"] == "es-MX"
    assert p["caption"] == {"file_format": "srt"} and p["callback_id"] == "OLT-01"
    for campo_v2 in ("video_inputs", "dimension", "character", "test"):
        assert campo_v2 not in p


def test_sin_voz_usa_la_del_avatar_y_auto_omite_el_motor() -> None:
    p = HeyGenClient(avatar_id="look_1", voice_engine="auto").build_payload("Hola", title="t")
    assert "voice_id" not in p and "engine_settings" not in p["voice_settings"]


def test_guion_vacio_o_largo() -> None:
    c = HeyGenClient()
    with pytest.raises(HeyGenError):
        c.build_payload("   ", title="t")
    with pytest.raises(HeyGenError):
        c.build_payload("a" * 5001, title="t")


def test_envio_real_exige_variables() -> None:
    with pytest.raises(HeyGenError, match="HEYGEN_AVATAR_ID"):
        HeyGenClient(api_key="k", dry_run=False, http=_sin_red()).create_video("Hola", title="t")


def test_envio_real_exitoso() -> None:
    vistos: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json={"data": {"video_id": "v_abc", "status": "pending"}})

    c = HeyGenClient(api_key="llave", avatar_id="look_1", dry_run=False,
                     http=httpx.Client(transport=httpx.MockTransport(handler)))
    r = c.create_video("Hola, esto es una prueba.", title="t")
    assert r.video_id == "v_abc" and r.status == "pending"
    req = vistos[0]
    assert req.method == "POST" and req.url.path == "/v3/videos"
    assert req.headers["X-Api-Key"] == "llave" and req.headers["Idempotency-Key"] == r.idempotency_key
    assert json.loads(req.content)["type"] == "avatar"


def test_idempotency_key_determinista() -> None:
    c = HeyGenClient(avatar_id="look_1")
    a, b = c.build_payload("Hola", title="t"), c.build_payload("Hola", title="t")
    assert c.idempotency_key(a) == c.idempotency_key(b)
    assert c.idempotency_key(a) != c.idempotency_key(c.build_payload("Adiós", title="t"))


def test_error_fatal_detiene_el_lote() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": {"code": "insufficient_credit", "message": "sin saldo",
                                                   "request_id": "r1"}})

    c = HeyGenClient(api_key="k", avatar_id="look_1", dry_run=False,
                     http=httpx.Client(transport=httpx.MockTransport(handler)))
    res = send_scripts([_guion("OLT-01"), _guion("ONT-02"), _guion("STB-03")], c)
    assert len(res) == 3
    assert res[0]["error_code"] == "insufficient_credit" and "r1" in res[0]["error"]
    assert all("se detuvo" in r["error"] for r in res[1:])


def test_error_no_fatal_sigue_con_el_siguiente() -> None:
    llamadas = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            return httpx.Response(400, json={"error": {"code": "invalid_parameter", "message": "x", "param": "script"}})
        return httpx.Response(200, json={"data": {"video_id": f"v{llamadas['n']}", "status": "pending"}})

    c = HeyGenClient(api_key="k", avatar_id="look_1", dry_run=False,
                     http=httpx.Client(transport=httpx.MockTransport(handler)))
    res = send_scripts([_guion("OLT-01"), _guion("ONT-02")], c)
    assert res[0]["error_code"] == "invalid_parameter" and res[1]["video_id"] == "v2"


def test_estado_y_voces_usan_v3() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v3/videos/v_abc":
            return httpx.Response(200, json={"data": {"id": "v_abc", "status": "completed", "video_url": "https://x"}})
        if req.url.path == "/v3/models/audio/voices":
            assert req.url.params["language"] == "es" and req.url.params["locale"] == "es-MX"
            return httpx.Response(200, json={"data": [{"voice_id": "voz_mx", "language": "es"}], "has_more": False})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "?"}})

    c = HeyGenClient(api_key="k", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.get_status("v_abc")["status"] == "completed"
    assert c.list_voices("es", "es-MX")[0]["voice_id"] == "voz_mx"
