"""Exercise the optional management routes against the existing FastAPI clients."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import _load_settings, cfg
from app.services import radarr
from app.web import accounts, activity, router, services, settings
from app.webhooks import handlers
from app.webhooks.router import router as webhooks

TOKEN = "admin-test-token-not-a-real-secret"
HEADERS = {"X-Remediarr": "1"}


@pytest.mark.parametrize("enabled", [False, True])
def test_startup_switch(tmp_path, enabled):
    # Exercise the actual import-time switch, isolated from local settings and
    # the test suite's cached process-wide config. Do not run startup probes.
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    if enabled:
        env["WEB_UI_TOKEN"] = TOKEN
    else:
        for name in ("SONARR", "RADARR", "SEERR"):
            env[f"{name}_URL"] = f"http://{name.lower()}"
            env[f"{name}_API_KEY"] = "test"
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
assert client.get("/health").json() == {"status": "ok"}
assert client.get("/").json()["ok"] is True
if "WEB_UI_TOKEN" in os.environ:
    token = os.environ["WEB_UI_TOKEN"]
    assert client.get("/ui/").status_code == 200
    assert client.get("/ui/api/state", headers={"Authorization": "Bearer " + token}).status_code == 401
    setup = {"username": "test", "password": "example password", "confirm": "example password", "setup_code": token}
    assert client.post("/ui/api/auth/setup", json=setup, headers={"X-Remediarr": "1"}).status_code == 200
    state = client.get("/ui/api/state").json()
    assert not state["ready"] and state["rules"]["review"]
    assert client.post("/webhook/jellyseerr", json={"issue_id": 42}).status_code == 503
else:
    assert client.get("/ui/").status_code == 404
    assert client.get("/ui/api/state").status_code == 404
""",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=30,
    )


def test_short_admin_token_fails_closed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WEB_UI_TOKEN", "short")
    with pytest.raises(RuntimeError, match="WEB_UI_TOKEN"):
        _load_settings()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "WEB_UI_ENABLED", True)
    monkeypatch.setattr(cfg, "WEB_UI_SETUP_CODE", TOKEN)
    monkeypatch.setattr(accounts, "PASSWORD_ROUNDS", 1000)
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "RADARR_URL", "http://radarr")
    monkeypatch.setattr(cfg, "RADARR_API_KEY", "original-secret")
    monkeypatch.setattr(radarr, "_INSTANCES", radarr.instances().copy())
    monkeypatch.setattr(activity, "_rows", {})
    monkeypatch.setattr(services, "probe", AsyncMock(return_value={"ok": True}))
    app = FastAPI()
    app.include_router(webhooks)
    router.install(app)
    with TestClient(app, headers=HEADERS) as c:
        setup = {
            "username": "test",
            "password": "example password",
            "confirm": "example password",
            "setup_code": TOKEN,
        }
        assert c.post("/ui/api/auth/setup", json=setup).status_code == 200
        yield c


def test_ui_auth_and_redaction(client):
    state = client.get("/ui/api/state")
    assert state.status_code == 200
    assert "no-store" in state.headers["cache-control"]
    assert "original-secret" not in state.text and TOKEN not in state.text
    client.cookies.clear()
    assert client.get("/ui/api/state").status_code == 401
    assert client.post("/ui/api/reports/ticket/approve").status_code == 401
    assert (
        client.post(
            "/ui/api/services/radarr/save",
            json={"url": "http://radarr"},
            headers={"Authorization": "Bearer wrong"},
        ).status_code
        == 401
    )


def test_seerr_template_is_a_static_json_file(client):
    response = client.get("/ui/static/seerr-payload.json")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    template = response.json()
    assert template["notification_type"] == "{{notification_type}}"
    assert template["{{issue}}"]["issue_id"] == "{{issue_id}}"
    assert template["{{comment}}"]["comment_message"] == "{{comment_message}}"
    assert template["{{extra}}"] == []
    assert "original-secret" not in response.text and TOKEN not in response.text


def test_service_validation_does_not_echo_credentials(client):
    body = {"url": "http://example:private@radarr", "key": "private"}
    response = client.post("/ui/api/services/radarr/test", json=body)
    assert response.status_code == 422 and "private" not in response.text
    for action in ("test", "save"):
        response = client.post(f"/ui/api/services/radarr/{action}", json={"url": "http://other"})
        assert response.status_code == 400
    services.probe.assert_not_awaited()
    assert not settings.read_overlay()


def test_test_save_and_restore_primary_client(client):
    url = "http://media.local:7878/base"
    body = {"url": url + "/", "key": "new-secret"}
    assert client.post("/ui/api/services/radarr/test", json=body).json()["ok"]
    services.probe.assert_awaited_once_with("radarr", url, "new-secret")
    assert not settings.read_overlay()
    assert cfg.RADARR_URL == "http://radarr"

    assert client.post("/ui/api/services/radarr/save", json=body).status_code == 200
    assert radarr.instances()[0].base == url + "/api/v3"
    assert "new-secret" not in client.get("/ui/api/state").text
    settings.apply_service("radarr", "http://temporary", "temporary")
    settings.restore()
    assert cfg.RADARR_URL == url
    assert radarr.instances()[0].headers["X-Api-Key"] == "new-secret"
    client.post("/ui/api/services/radarr/test", json={"url": url})
    services.probe.assert_awaited_with("radarr", url, "new-secret")


def test_failed_write_preserves_running_configuration(client, monkeypatch):
    def fail(*_args):
        raise OSError("do not expose paths")

    monkeypatch.setattr(settings, "persist", fail)
    response = client.post("/ui/api/services/radarr/save", json={"url": "http://new", "key": "new"})
    assert response.status_code == 500 and "do not expose" not in response.text
    assert cfg.RADARR_URL == "http://radarr"


def test_review_api_and_independent_webhook_auth(client, monkeypatch):
    monkeypatch.setattr(cfg, "WEBHOOK_HEADER_NAME", "X-Test-Hook")
    monkeypatch.setattr(cfg, "WEBHOOK_HEADER_VALUE", "hook-only")
    monkeypatch.setattr(cfg, "WEBHOOK_SHARED_SECRET", None)
    monkeypatch.setattr(activity, "receive", AsyncMock(return_value={"ok": True}))
    monkeypatch.setattr(activity, "decide", AsyncMock(return_value={"status": "dismissed"}))
    original = settings.rules()
    rules = original.model_dump()
    rules["review"] = True
    rules["keywords"]["movie_video"] = "Blurry, fake"
    rules.update(manual_other=True, media_cooldown=600)
    try:
        assert client.post("/ui/api/rules", json={**rules, "cooldown": -1}).status_code == 422
        assert client.post("/ui/api/rules", json=rules).status_code == 200
        assert handlers._bucket_for("fake", "movie") == "video"
        assert cfg.MANUAL_OTHER and cfg.REMEDIARR_MEDIA_COOLDOWN_SEC == 600
        assert client.post("/ui/api/rules", json={**rules, "media_cooldown": -1}).status_code == 422
        assert client.post("/webhook/jellyseerr", json={"issue_id": 42}).status_code == 401
        activity.receive.assert_not_awaited()
        hook = {"X-Test-Hook": "hook-only"}
        assert client.post("/webhook/jellyseerr", json={"issue_id": 42}, headers=hook).status_code == 200
        activity.receive.assert_awaited_once_with({"issue_id": 42}, True)
        assert client.post("/ui/api/reports/123/dismiss").json()["status"] == "dismissed"
        activity.decide.assert_awaited_once_with("123", "dismiss")
    finally:
        settings.apply_rules(original)


@pytest.mark.parametrize("service", ["sonarr", "radarr"])
def test_single_media_manager_is_enough(client, monkeypatch, service):
    missing = "RADARR" if service == "sonarr" else "SONARR"
    monkeypatch.setattr(cfg, missing + "_URL", "")
    assert client.get("/ui/api/state").json()["ready"]
    monkeypatch.setattr(cfg, "SEERR_API_KEY", "")
    assert not client.get("/ui/api/state").json()["ready"]


def test_unknown_providers_cannot_receive_keys(client):
    response = client.post("/ui/api/services/unknown/test", json={"url": "http://other"})
    assert response.status_code == 404
    services.probe.assert_not_awaited()
    assert client.delete("/ui/api/services/radarr").status_code == 400


def test_unknown_or_empty_issue_types_are_rejected(client):
    rules = client.get("/ui/api/state").json()["rules"]
    for types in ([], [7], [1, True]):
        assert client.post("/ui/api/rules", json={**rules, "issue_types": types}).status_code == 422
    assert not settings.read_overlay()


def test_primary_endpoint_change_during_import(client, monkeypatch):
    monkeypatch.setattr(handlers, "_PENDING_MOVIE_IMPORTS", {12: {"issue_ids": {5}}})
    response = client.post("/ui/api/services/radarr/save", json={"url": "http://new", "key": "new-key"})
    assert response.status_code == 409
    assert cfg.RADARR_URL == "http://radarr"


@pytest.mark.parametrize(
    "asset,expected",
    [
        ("dashboard.js", "text/javascript"),
        ("dashboard.css", "text/css"),
        ("mark.svg", "image/svg+xml"),
    ],
)
def test_static_assets_do_not_depend_on_os_mime_types(client, monkeypatch, asset, expected):
    monkeypatch.setattr("mimetypes.guess_type", lambda *_args, **_kwargs: ("text/plain", None))
    response = client.get("/ui/static/" + asset)
    assert response.status_code == 200
    assert response.headers["content-type"] == expected
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("permanent", [False, True])
def test_launcher_is_local_and_prints_a_plain_url(tmp_path, permanent):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    if permanent:
        env["WEB_UI_TOKEN"] = TOKEN
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import io
import os
from contextlib import redirect_stdout
from unittest.mock import patch
from app.web.__main__ import main

permanent = os.getenv("WEB_UI_TOKEN")
with patch("uvicorn.run") as run, redirect_stdout(io.StringIO()) as text:
    main()
run.assert_called_once_with("app.main:app", host="127.0.0.1", port=8189, proxy_headers=False)
assert "http://127.0.0.1:8189/ui/" in text.getvalue()
if permanent:
    assert permanent not in text.getvalue()
assert "#token=" not in text.getvalue()
assert os.environ["WEB_UI_ENABLED"] == "true"
""",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=30,
    )


def test_setup_code_file_and_legacy_settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "setup.txt"
    path.write_text(TOKEN + "\n")
    monkeypatch.setenv("WEB_UI_ENABLED", "true")
    monkeypatch.setenv("WEB_UI_SETUP_CODE", "overridden")
    monkeypatch.setenv("WEB_UI_SETUP_CODE_FILE", str(path))
    settings = _load_settings()
    assert settings.WEB_UI_ENABLED and settings.WEB_UI_SETUP_CODE == TOKEN
    assert TOKEN not in str(settings) and TOKEN not in str(settings.model_dump())


def test_headless_setting_disables_legacy_token(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WEB_UI_TOKEN", TOKEN)
    monkeypatch.setenv("WEB_UI_ENABLED", "false")
    assert not _load_settings().WEB_UI_ENABLED
