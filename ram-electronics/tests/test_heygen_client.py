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


def _guiones(n: int = 3) -> list[dict]:
    return [_guion(c) for c in ["OLT-01", "ONT-02", "STB-03", "OLT-04", "ONT-05"][:n]]


def test_error_de_red_a_mitad_del_lote_no_pierde_los_video_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.integrations import heygen_client
    monkeypatch.setattr(heygen_client, "_sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"data": {"video_id": "v_1", "status": "pending"}})
        if calls["n"] in (2, 3):  # el segundo guion: timeout y timeout en el reintento
            raise httpx.ReadTimeout("lento", request=request)
        return httpx.Response(200, json={"data": {"video_id": f"v_{calls['n']}", "status": "pending"}})

    c = HeyGenClient(api_key="k", avatar_id="look_1", dry_run=False,
                     http=httpx.Client(transport=httpx.MockTransport(handler)))
    out = send_scripts(_guiones(3), c)
    assert out[0]["video_id"] == "v_1"
    assert out[1]["error_code"] == "timeout_unknown_state" and "Idempotency-Key" in out[1]["error"]
    assert out[2]["video_id"] == "v_4"


def test_reintento_transitorio_usa_la_misma_idempotency_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.integrations import heygen_client
    monkeypatch.setattr(heygen_client, "_sleep", lambda s: None)
    keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["Idempotency-Key"])
        if len(keys) == 1:
            return httpx.Response(503, json={"error": {"code": "service_unavailable", "message": "x"}})
        return httpx.Response(200, json={"data": {"video_id": "v_ok", "status": "pending"}})

    c = HeyGenClient(api_key="k", avatar_id="look_1", dry_run=False,
                     http=httpx.Client(transport=httpx.MockTransport(handler)))
    out = send_scripts(_guiones(1), c)
    assert out[0]["video_id"] == "v_ok" and len(keys) == 2 and keys[0] == keys[1]


def test_respuesta_200_rara_y_guion_incompleto_no_tumban_el_lote() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": "no es un dict"})

    c = HeyGenClient(api_key="k", avatar_id="look_1", dry_run=False,
                     http=httpx.Client(transport=httpx.MockTransport(handler)))
    out = send_scripts([{"campaign_code": "OLT-01"}, _guion("ONT-02")], c)
    assert len(out) == 2 and all(r.get("error") for r in out)


def test_sin_llaves_es_fatal_y_detiene_el_lote() -> None:
    c = HeyGenClient(dry_run=False, http=_sin_red())
    out = send_scripts(_guiones(3), c)
    assert out[0]["error_code"] == "missing_config" and "detuvo" in out[1]["error"] and len(out) == 3


def test_subtitulos_llegan_al_payload() -> None:
    c = HeyGenClient(avatar_id="look_1", dry_run=True, http=_sin_red())
    out = send_scripts(_guiones(1), c, caption=True)
    assert out[0]["payload"]["caption"] == {"file_format": "srt"}


def _cli(tmp_path, monkeypatch, args: list[str], data: object = None, name: str = "guiones_x.json"):  # type: ignore[no-untyped-def]
    from app.integrations import heygen_client
    from tests.conftest import make_settings
    monkeypatch.setattr(heygen_client, "load_settings", lambda: make_settings(tmp_path))
    monkeypatch.setattr(heygen_client, "_confirm", lambda prompt: pytest.fail("no debe pedir confirmación"))
    path = tmp_path / name
    if data is not None:
        path.write_text(json.dumps(data), encoding="utf-8")
    return heygen_client.main(["--guiones", str(path), *args])


def test_cli_indice_cero_se_rechaza(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as exc:
        _cli(tmp_path, monkeypatch, ["--indice", "0"], {"scripts": _guiones(5)})
    assert exc.value.code == 2


@pytest.mark.parametrize("data,name", [
    ([{"campaign_code": "OLT-01"}], "guiones_x_heygen.json"),
    (None, "no_existe.json"),
    ({"otra": 1}, "guiones_x.json"),
    ({"scripts": []}, "guiones_x.json"),
])
def test_cli_guiones_invalidos_dan_error_claro(tmp_path, monkeypatch, data, name) -> None:  # type: ignore[no-untyped-def]
    try:
        code = _cli(tmp_path, monkeypatch, [], data, name)
    except SystemExit as exc:
        code = exc.code
    assert code == 2


def test_cli_enviar_sin_llaves_no_pide_confirmacion(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    assert _cli(tmp_path, monkeypatch, ["--enviar"], {"scripts": _guiones(5)}) == 2
    assert "HEYGEN_API_KEY" in capsys.readouterr().err


# ------------------------------------------------------------------ CLI de consultas: errores de red y de forma
CONSULTAS = [["--cuenta"], ["--estado", "v_1"], ["--avatares"], ["--voces"], ["--capacidades"]]
_FROM_SETTINGS = HeyGenClient.from_settings.__func__  # type: ignore[attr-defined]  # el original, sin parches


def _con_transporte(monkeypatch, handler) -> None:  # type: ignore[no-untyped-def]
    """El CLI arma su cliente con from_settings: aquí recibe un transporte simulado (sin red)."""
    http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(HeyGenClient, "from_settings",
                        classmethod(lambda cls, s, dry_run=True, http_=None: _FROM_SETTINGS(cls, s, dry_run, http)))


def _cli_consulta(tmp_path, monkeypatch, args: list[str], handler):  # type: ignore[no-untyped-def]
    from app.integrations import heygen_client
    from tests.conftest import make_settings
    monkeypatch.setattr(heygen_client, "load_settings", lambda: make_settings(tmp_path, heygen_api_key="k"))
    _con_transporte(monkeypatch, handler)
    return heygen_client.main(args)


@pytest.mark.parametrize("args", CONSULTAS, ids=lambda a: a[0])
@pytest.mark.parametrize("falla", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_cli_consultas_con_falla_de_red_dan_error_claro(tmp_path, monkeypatch, capsys, args, falla) -> None:  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        raise falla("sin red", request=request)
    assert _cli_consulta(tmp_path, monkeypatch, args, handler) == 2
    err = capsys.readouterr().err
    assert err.startswith("ERROR:") and "red" in err and "Traceback" not in err


@pytest.mark.parametrize("args,body", [
    (["--cuenta"], {"data": ["no", "es", "objeto"]}),
    (["--estado", "v_1"], {"data": "completed"}),
    (["--avatares"], {"data": "sin lista"}),
    (["--avatares"], {"data": ["look_1", "look_2"]}),
    (["--voces"], {"data": {"voice_id": "v"}}),
    (["--capacidades"], {"data": [{"language": "es"}]}),
    (["--capacidades"], {"data": {"capabilities": "heygen_voice"}}),
], ids=["cuenta_lista", "estado_texto", "avatares_texto", "avatares_lista_de_texto", "voces_objeto",
        "capacidades_lista", "capacidades_texto"])
def test_cli_consultas_con_forma_inesperada_dan_error_claro(tmp_path, monkeypatch, capsys, args, body) -> None:  # type: ignore[no-untyped-def]
    assert _cli_consulta(tmp_path, monkeypatch, args, lambda r: httpx.Response(200, json=body)) == 2
    err = capsys.readouterr().err
    assert err.startswith("ERROR:") and "forma inesperada" in err


@pytest.mark.parametrize("args,body,esperado", [
    (["--cuenta"], {"data": {"username": "demo", "remaining_quota": 10}}, "remaining_quota"),
    (["--estado", "v_1"], {"data": {"id": "v_1", "status": "completed"}}, "completed"),
    (["--avatares"], {"data": [{"id": "look_1", "name": "Ana", "supported_api_engines": ["avatar_iv"]}]}, "look_1"),
    (["--voces"], {"data": [{"voice_id": "voz_mx", "language": "es", "locale": None}]}, "voz_mx"),
    (["--capacidades"], {"data": {"capabilities": [{"engine": "heygen_voice"}]}}, "heygen_voice"),
    (["--avatares"], {"data": []}, ""),
])
def test_cli_consultas_validas_siguen_funcionando(tmp_path, monkeypatch, capsys, args, body, esperado) -> None:  # type: ignore[no-untyped-def]
    assert _cli_consulta(tmp_path, monkeypatch, args, lambda r: httpx.Response(200, json=body)) == 0
    assert esperado in capsys.readouterr().out


def test_cli_consulta_con_error_de_heygen_conserva_el_mensaje(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": "llave inválida"}})
    assert _cli_consulta(tmp_path, monkeypatch, ["--cuenta"], handler) == 2
    assert "invalid_api_key" in capsys.readouterr().err


# ------------------------------------------------------------------ opciones de envío guardadas (subtítulos)
def _cli_envio(tmp_path, monkeypatch, path, args: list[str], handler):  # type: ignore[no-untyped-def]
    from app.integrations import heygen_client
    from tests.conftest import make_settings
    monkeypatch.setattr(heygen_client, "_sleep", lambda s: None)
    monkeypatch.setattr(heygen_client, "load_settings",
                        lambda: make_settings(tmp_path, heygen_api_key="k", heygen_avatar_id="look_1"))
    _con_transporte(monkeypatch, handler)
    return heygen_client.main(["--guiones", str(path), "--si", *args])


def test_reenvio_sin_subtitulos_reutiliza_las_opciones_y_la_misma_idempotency_key(tmp_path, monkeypatch,  # type: ignore[no-untyped-def]
                                                                                 capsys) -> None:
    path = tmp_path / "guiones_x.json"
    path.write_text(json.dumps({"scripts": _guiones(3)}), encoding="utf-8")
    keys: list[tuple[str, str]] = []

    def parcial(request: httpx.Request) -> httpx.Response:  # el segundo guion falla (no transitorio)
        body = json.loads(request.content)
        keys.append((body["callback_id"], request.headers["Idempotency-Key"]))
        if body["callback_id"] == "ONT-02":
            return httpx.Response(400, json={"error": {"code": "invalid_parameter", "message": "x"}})
        return httpx.Response(200, json={"data": {"video_id": f"v_{body['callback_id']}", "status": "pending"}})

    assert _cli_envio(tmp_path, monkeypatch, path, ["--enviar", "--subtitulos"], parcial) == 2
    err = capsys.readouterr().err
    assert "--enviar --subtitulos" in err  # la pista de reintento conserva la bandera
    assert json.loads(path.read_text(encoding="utf-8"))["heygen_options"] == {"caption": True}
    primeras = dict(keys)
    keys.clear()

    def ok(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        keys.append((body["callback_id"], request.headers["Idempotency-Key"]))
        assert body["caption"] == {"file_format": "srt"}
        return httpx.Response(200, json={"data": {"video_id": f"v_{body['callback_id']}", "status": "pending"}})

    assert _cli_envio(tmp_path, monkeypatch, path, ["--enviar"], ok) == 0  # reenvío SIN --subtitulos
    assert dict(keys) == primeras  # mismas llaves: HeyGen devuelve los videos ya creados, no cobra otros
    assert "opciones de envío guardadas" in capsys.readouterr().err


def test_sin_opciones_guardadas_el_payload_no_cambia_y_se_registran(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "guiones_x.json"
    path.write_text(json.dumps({"scripts": _guiones(1)}), encoding="utf-8")
    vistos: list[dict] = []

    def ok(request: httpx.Request) -> httpx.Response:
        vistos.append(json.loads(request.content))
        return httpx.Response(200, json={"data": {"video_id": "v_1", "status": "pending"}})

    assert _cli_envio(tmp_path, monkeypatch, path, ["--enviar"], ok) == 0
    assert "caption" not in vistos[0]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["scripts"] == _guiones(1) and data["heygen_options"] == {"caption": False}  # queda registrado


def test_opciones_guardadas_invalidas_se_ignoran() -> None:
    from app.integrations.heygen_client import saved_send_options
    assert saved_send_options({"heygen_options": {"caption": "si"}}) == {}
    assert saved_send_options({"heygen_options": ["caption"]}) == {}
    assert saved_send_options([]) == {}
    assert saved_send_options({"heygen_options": {"caption": False}}) == {"caption": False}


def test_subtitulos_contra_archivo_preparado_sin_ellos_avisa(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "guiones_x.json"
    path.write_text(json.dumps({"scripts": _guiones(1), "heygen_options": {"caption": False}}), encoding="utf-8")
    assert _cli_envio(tmp_path, monkeypatch, path, ["--subtitulos"], lambda r: pytest.fail("dry-run")) == 0
    assert "cambia la Idempotency-Key" in capsys.readouterr().err
