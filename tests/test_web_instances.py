"""Exercise discovery and configuration through the authenticated dashboard."""

from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import cfg
from app.services import radarr, sonarr
from app.services.arr_instances import ArrInstance, InstanceNotConfiguredError
from app.web import accounts, discovery, provision, router, services, settings
from app.webhooks import handlers
from app.webhooks.router import router as webhooks


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name, value in {
        "WEB_UI_ENABLED": True,
        "WEB_UI_DIR": tmp_path,
        "WEB_UI_SETUP_CODE": None,
        "WEBHOOK_HEADER_NAME": None,
        "WEBHOOK_HEADER_VALUE": None,
        "WEBHOOK_SHARED_SECRET": None,
        "RADARR_URL": "",
        "RADARR_API_KEY": "",
        "SONARR_URL": "",
        "SONARR_API_KEY": "",
        "SEERR_URL": "https://seerr.test/base",
        "SEERR_API_KEY": "admin-api-key",
        "CONFIRM_REPLACEMENT_IMPORT": False,
    }.items():
        monkeypatch.setattr(cfg, name, value)
    for manager in (radarr, sonarr):
        monkeypatch.setattr(manager, "_INSTANCES", {0: ArrInstance(0, "/api/v3", {}, 60)})
    monkeypatch.setattr(accounts, "PASSWORD_ROUNDS", 1000)
    monkeypatch.setattr(handlers, "has_pending_imports", lambda: False)
    monkeypatch.setattr(services, "probe", AsyncMock(return_value={"ok": True}))
    monkeypatch.setattr(
        provision, "provision", AsyncMock(return_value={"status": "created", "message": "OK"})
    )
    app = FastAPI()
    app.include_router(webhooks)
    router.install(app)
    with TestClient(app, headers={"X-Remediarr": "1"}) as browser:
        monkeypatch.setattr(cfg, "WEB_UI_SETUP_CODE", "temporary-first-run-code")
        result = browser.post(
            "/ui/api/auth/setup",
            json={
                "username": "test",
                "password": "example password",
                "confirm": "example password",
                "setup_code": cfg.WEB_UI_SETUP_CODE,
            },
        )
        assert result.status_code == 200
        yield browser


def _server(index=3, **kwargs):
    return {
        "id": index,
        "name": "Lounge",
        "hostname": "sonarr.local",
        "port": 8989,
        "useSsl": True,
        "is4k": True,
        "baseUrl": "/tv/",
        "apiKey": "private-key",
        "externalUrl": "https://external.test",
        **kwargs,
    }


def _draft(**kwargs):
    return {
        "service": "sonarr",
        "id": 3,
        "name": "Lounge",
        "quality": "4k",
        "enabled": True,
        "url": "https://sonarr.local:8989/tv",
        "key": "private-key",
        **kwargs,
    }


def _choice(**kwargs):
    return {"service": "sonarr", "id": 3, "url": "https://sonarr.local:8989/tv", **kwargs}


def _discovery(monkeypatch, sonarr_servers, radarr_servers=None):
    def handle(request):
        assert request.method == "GET" and request.headers["X-Api-Key"] == "admin-api-key"
        assert request.url.host == "seerr.test"
        assert request.url.path in ("/base/api/v1/settings/sonarr", "/base/api/v1/settings/radarr")
        result = sonarr_servers if request.url.path.endswith("sonarr") else radarr_servers or []
        return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

    def mock_client(**options):
        assert not options["trust_env"]
        return httpx.AsyncClient(transport=httpx.MockTransport(handle), **options)

    monkeypatch.setattr(discovery, "service_client", mock_client)


def test_discovery_and_import_keep_sparse_ids_and_credentials_on_server(client, monkeypatch):
    _discovery(
        monkeypatch,
        [_server(), _server(0, is4k=False, useSsl=False, hostname="::1")],
        [_server(3, hostname="movies", port=7878, baseUrl="", is4k=False)],
    )
    response = client.post("/ui/api/discover")
    assert "private-key" not in response.text and "admin-api-key" not in response.text
    rows = response.json()["instances"]
    assert len(rows) == 3 and all(item["has_key"] for item in rows)
    assert any(item["url"] == "http://[::1]:8989/tv" and item["id"] == 0 for item in rows)
    assert not settings.read_overlay()
    services.probe.assert_not_awaited()

    chosen = [_choice(), _choice(service="radarr", url="https://movies:7878")]
    assert client.post("/ui/api/instances/import", json={"instances": chosen}).status_code == 200
    assert services.probe.await_count == 2
    services.probe.assert_any_await("sonarr", "https://sonarr.local:8989/tv", "private-key")
    assert radarr.instances()[3].base == "https://movies:7878/api/v3"
    assert sonarr.instances()[3].quality == "4k"
    with pytest.raises(InstanceNotConfiguredError):
        sonarr._instance(0)
    state = client.get("/ui/api/state")
    assert state.json()["ready"] and len(state.json()["instances"]) == 2
    assert "private-key" not in state.text and "admin-api-key" not in state.text
    provision.provision.assert_not_awaited()
    del sonarr.instances()[3]
    settings.restore()
    assert sonarr.instances()[3].headers == {"X-Api-Key": "private-key"}
    assert client.post("/ui/api/instances/import", json={"instances": chosen}).status_code == 409
    assert services.probe.await_count == 2


@pytest.mark.parametrize("key", [None, "", "********", "••••••••", "redacted", "XXXXXXXX"])
def test_hidden_key_needs_manual_input(client, monkeypatch, key):
    _discovery(monkeypatch, [_server(apiKey=key)])
    assert not client.post("/ui/api/discover").json()["instances"][0]["has_key"]
    path = "/ui/api/instances/import"
    assert client.post(path, json={"instances": [_choice()]}).status_code == 400
    assert client.post(path, json={"instances": [_choice(key="manual")]}).status_code == 200
    services.probe.assert_awaited_once_with("sonarr", _choice()["url"], "manual")


def test_changed_server_cannot_receive_seerr_key(client, monkeypatch):
    data = [_server()]
    _discovery(monkeypatch, data)
    assert client.post("/ui/api/discover").json()["instances"][0]["has_key"]
    data[0]["hostname"] = "new.test"
    path = "/ui/api/instances/import"
    assert client.post(path, json={"instances": [_choice()]}).status_code == 400
    assert client.post(path, json={"instances": [_choice(url="https://other.test")]}).status_code == 400
    services.probe.assert_not_awaited()
    assert not settings.read_overlay()


def test_partial_discovery_errors_and_duplicate_ids(client, monkeypatch):
    _discovery(
        monkeypatch,
        [_server(1), _server(1), _server(2), _server(0, hostname="user@host")],
        httpx.Response(403, text="private-key"),
    )
    result = client.post("/ui/api/discover")
    assert "private-key" not in result.text and "user@host" not in result.text
    assert len(result.json()["errors"]) == 3
    assert [item["id"] for item in result.json()["instances"]] == [2]


def test_import_tests_all_before_writing(client, monkeypatch):
    _discovery(monkeypatch, [_server(), _server(6)])
    results = [{"ok": True}, {"ok": False, "message": "Access denied."}]
    monkeypatch.setattr(services, "probe", AsyncMock(side_effect=results))
    result = client.post("/ui/api/instances/import", json={"instances": [_choice(), _choice(id=6)]})
    assert result.status_code == 400 and "sonarr/6" in result.text
    assert not settings.read_overlay() and not settings.ready()


def test_manual_edit_disable_and_remap(client, monkeypatch):
    path = "/ui/api/instances/"
    assert client.post(path + "test", json=_draft(id=0)).json()["ok"]
    assert not settings.read_overlay()
    assert client.post(path + "save", json=_draft(id=0)).status_code == 200
    assert cfg.SONARR_API_KEY == "private-key"
    changed = _draft(original_id=0, key="")
    assert client.post(path + "save", json={**changed, "url": "https://elsewhere"}).status_code == 400
    assert client.post(path + "save", json=changed).status_code == 200
    assert not cfg.SONARR_URL and settings.ready()
    assert client.post(path + "save", json=_draft()).status_code == 409
    disabled = _draft(original_id=3, enabled=False, key="")
    assert client.post(path + "save", json=disabled).status_code == 200
    settings.apply_service("sonarr", "http://old", "original")
    settings.restore()
    assert not settings.ready() and not cfg.SONARR_URL
    _discovery(monkeypatch, [_server(hostname="different.local")])
    row = client.post("/ui/api/discover").json()["instances"][0]
    assert row["existing"] and row["conflict"]
    assert client.post(path + "save", json={**disabled, "enabled": True}).status_code == 200
    assert sonarr._instance(3).headers["X-Api-Key"] == "private-key"
    monkeypatch.setattr(handlers, "has_pending_imports", lambda: True)
    assert client.post(path + "save", json=disabled).status_code == 409
    assert settings.ready()


def test_webhooks_opt_in_and_read_only_checks(client):
    path = "/ui/api/webhooks/"
    base = "https://server.test/proxy"
    config = {"base_url": base, "automatic": False}
    assert client.post(path + "check").status_code == 400
    assert client.post(path + "config", json=config).status_code == 200
    assert client.post("/ui/api/instances/save", json=_draft()).status_code == 200
    provision.provision.assert_not_awaited()
    secret = client.post(path + "secret").json()
    assert secret["header"] == "Authorization" and len(secret["value"]) > 32
    assert secret["value"] not in client.get("/ui/api/state").text
    assert client.post("/webhook/sonarr/3", json={"eventType": "Test"}).status_code == 401
    headers = {secret["header"]: secret["value"]}
    assert client.post("/webhook/sonarr/3", headers=headers, json={"eventType": "Test"}).status_code == 200
    cfg.WEBHOOK_HEADER_NAME = cfg.WEBHOOK_HEADER_VALUE = None
    settings.restore()
    assert cfg.WEBHOOK_HEADER_VALUE == secret["value"]
    result = client.post(path + "check").json()["hooks"]
    assert result["sonarr/3"]["status"] == "skipped"
    provision.provision.assert_awaited_once_with(
        "seerr",
        cfg.SEERR_URL,
        cfg.SEERR_API_KEY,
        base + "/webhook/jellyseerr",
        "Authorization",
        secret["value"],
        create=False,
    )
    config["automatic"] = True
    assert client.post(path + "config", json=config).status_code == 200
    assert client.post(path + "secret").json() == secret
    assert provision.provision.await_args.kwargs["create"]
    rules = settings.rules().model_dump()
    rules["confirm_import"] = True
    assert client.post("/ui/api/rules", json=rules).status_code == 200
    provision.provision.assert_awaited_with(
        "sonarr",
        _draft()["url"],
        "private-key",
        base + "/webhook/sonarr/3",
        "Authorization",
        secret["value"],
        create=True,
    )
    assert client.post(path + "setup").json()["hooks"] == client.get("/ui/api/state").json()["hooks"]
    client.cookies.clear()
    assert client.post(path + "secret").status_code == 401
    assert client.post(path + "setup").status_code == 401


def test_custom_header_and_hmac_are_preserved(client, monkeypatch):
    monkeypatch.setattr(cfg, "WEBHOOK_SHARED_SECRET", "existing-hmac")
    config = {"base_url": "https://server.test", "automatic": True}
    cfg.WEBHOOK_HEADER_NAME = "X-Callback"
    assert client.post("/ui/api/webhooks/config", json=config).status_code == 400
    cfg.WEBHOOK_HEADER_VALUE = "existing-secret"
    result = client.post("/ui/api/webhooks/config", json=config)
    assert result.json()["hooks"]["seerr"]["status"] == "review"
    assert "existing" not in client.get("/ui/api/state").text
    assert client.post("/ui/api/webhooks/secret").status_code == 404
    provision.provision.assert_not_awaited()


@pytest.mark.parametrize("base", ["http://0.0.0.0", "https://user:secret@server", "https://host/ui/"])
def test_reject_unusable_callback_urls(client, base):
    result = client.post("/ui/api/webhooks/config", json={"base_url": base, "automatic": True})
    assert result.status_code == 422 and "secret" not in result.text
    assert not settings.read_overlay()


def test_empty_environment_key_does_not_block_import(client, monkeypatch):
    settings.apply_service("sonarr", "http://sonarr:8989", "")
    _discovery(monkeypatch, [_server(0)])
    assert not client.post("/ui/api/discover").json()["instances"][0]["existing"]
    assert client.post("/ui/api/instances/import", json={"instances": [_choice(id=0)]}).status_code == 200
    assert sonarr._instance(0).base == "https://sonarr.local:8989/tv/api/v3"
    settings.restore()
    assert cfg.SONARR_API_KEY == "private-key"


def test_legacy_settings_upgrade_and_save_preserve_mapping(client):
    settings.persist("sonarr", {"url": "http://old-sonarr", "key": "old-key"})
    settings.restore()
    assert client.post("/ui/api/instances/save", json=_draft(id=0, original_id=0)).status_code == 200
    assert "sonarr" not in settings.read_overlay()
    body = {"url": _draft()["url"], "key": "changed"}
    assert client.post("/ui/api/services/sonarr/save", json=body).status_code == 200
    settings.restore()
    assert sonarr._instance(0).quality == "4k"
    assert sonarr._instance(0).headers["X-Api-Key"] == "changed"


def test_no_writes_without_dashboard_authorisation(client):
    for path in ("instances/save", "instances/import", "discover", "webhooks/setup", "webhooks/secret"):
        assert client.post("/ui/api/" + path, json={}, headers={"X-Remediarr": ""}).status_code == 403
    assert not settings.read_overlay()


def test_saved_callback_requires_environment_credentials_on_restart(client):
    cfg.WEBHOOK_HEADER_NAME = "X-Callback"
    cfg.WEBHOOK_HEADER_VALUE = "server-credential"
    value = {"base_url": "https://callback", "automatic": False}
    assert client.post("/ui/api/webhooks/config", json=value).status_code == 200
    cfg.WEBHOOK_HEADER_NAME = cfg.WEBHOOK_HEADER_VALUE = None
    with pytest.raises(RuntimeError, match="WEBHOOK_HEADER"):
        settings.restore()
