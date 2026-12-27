"""First-run setup, dashboard sessions and account recovery."""

import hashlib
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import cfg
from app.web import __main__ as launcher
from app.web import accounts, auth, router

AUTH = "/ui/api/auth"
STATE = "/ui/api/state"
HEADERS = {"X-Remediarr": "1"}
USER = {"username": "admin", "password": "a local test password"}
SETUP = {**USER, "confirm": USER["password"]}
CODE = "test-only-server-setup-code"


@pytest.fixture(autouse=True)
def settings(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "WEB_UI_ENABLED", True)
    monkeypatch.setattr(cfg, "WEB_UI_SETUP_CODE", None)
    monkeypatch.setattr(accounts, "PASSWORD_ROUNDS", 1000)


def _client(url="http://127.0.0.1:8189", peer="127.0.0.1"):
    app = FastAPI()
    router.install(app)

    # TestClient normally uses a non-IP peer for every connection.
    async def client_address(request, call_next):
        request.scope["client"] = (peer, 12345)
        return await call_next(request)

    app.middleware("http")(client_address)
    return TestClient(app, base_url=url, headers=HEADERS)


@pytest.fixture
def client():
    with _client() as browser:
        yield browser


def test_local_setup_and_completion(client):
    status = client.get(f"{AUTH}/status").json()
    assert status == {"setup": True, "code_required": False, "local_only": False}
    assert client.get(STATE).status_code == 401
    assert client.post(f"{AUTH}/complete").status_code == 401
    assert client.post(f"{AUTH}/setup", json=SETUP).status_code == 200
    assert client.post(f"{AUTH}/setup", json={**SETUP, "username": "other"}).status_code == 409
    state = client.get(STATE).json()
    assert state["username"] == USER["username"] and not state["setup_complete"]
    assert client.post(f"{AUTH}/complete").status_code == 200
    assert client.get(STATE).json()["setup_complete"]


@pytest.mark.parametrize(
    "url,peer",
    [
        ("https://media.example.org", "127.0.0.1"),
        ("http://localhost", "192.0.2.1"),
    ],
)
def test_remote_setup_requires_server_code(monkeypatch, url, peer):
    with _client(url, peer) as browser:
        assert browser.get(f"{AUTH}/status").json()["local_only"]
        assert browser.post(f"{AUTH}/setup", json=SETUP).status_code == 403
        monkeypatch.setattr(cfg, "WEB_UI_SETUP_CODE", CODE)
        status = browser.get(f"{AUTH}/status")
        assert status.json()["code_required"] and CODE not in status.text
        assert browser.post(f"{AUTH}/setup", json={**SETUP, "setup_code": "wrong"}).status_code == 403
        assert browser.post(f"{AUTH}/setup", json={**SETUP, "setup_code": CODE}).status_code == 200


@pytest.mark.parametrize(
    "invalid",
    [
        {"username": "two words"},
        {"username": "a" * 65},
        {"password": "too short", "confirm": "too short"},
        {"password": " " * 12, "confirm": " " * 12},
        {"confirm": "different password"},
        {"password": "x" * 257, "confirm": "x" * 257},
    ],
)
def test_invalid_setup_leaves_account_unclaimed(client, invalid):
    response = client.post(f"{AUTH}/setup", json={**SETUP, **invalid})
    assert response.status_code in (400, 422)
    assert USER["password"] not in response.text
    assert auth.COOKIE not in client.cookies
    assert client.get(f"{AUTH}/status").json()["setup"]


def test_only_digests_are_stored(client, tmp_path):
    assert client.post(f"{AUTH}/setup", json=SETUP).status_code == 200
    cookie = client.cookies[auth.COOKIE]
    path = tmp_path / "web-auth.db"
    with closing(sqlite3.connect(path)) as db:
        salt, rounds, digest = db.execute("SELECT salt, rounds, password_hash FROM admin").fetchone()
        assert hashlib.pbkdf2_hmac("sha256", USER["password"].encode(), salt, rounds) == digest
        assert (
            db.execute("SELECT id FROM sessions").fetchone()[0] == hashlib.sha256(cookie.encode()).digest()
        )
    assert USER["password"].encode() not in path.read_bytes()
    assert cookie.encode() not in path.read_bytes()


@pytest.mark.parametrize("remember", [False, True])
@pytest.mark.parametrize("scheme", ["http", "https"])
def test_session_lifetime_survives_restart(monkeypatch, scheme, remember):
    now = 1000
    monkeypatch.setattr(accounts, "time", SimpleNamespace(time=lambda: now))
    url = f"{scheme}://localhost"
    with _client(url) as first:
        response = first.post(f"{AUTH}/setup", json={**SETUP, "remember": remember})
        flags = response.headers["set-cookie"].partition(";")[2].lower()
        assert "httponly" in flags and "samesite=strict" in flags and "path=/ui/" in flags
        assert ("secure" in flags) == (scheme == "https")
        assert ("max-age=" in flags) == remember
        if remember:
            assert f"max-age={accounts.REMEMBER_SECONDS}" in flags
        cookie = first.cookies[auth.COOKIE]
        assert first.post(f"{AUTH}/complete").status_code == 200

    with _client(url) as restarted:
        restarted.cookies.set(auth.COOKIE, cookie)
        now += (accounts.REMEMBER_SECONDS if remember else accounts.SESSION_SECONDS) - 1
        assert restarted.get(STATE).json()["setup_complete"]
        now += 1
        assert restarted.get(STATE).status_code == 401


def test_logout_and_login(client, monkeypatch):
    monkeypatch.setattr(cfg, "WEB_UI_TOKEN", CODE)
    monkeypatch.setattr(cfg, "WEB_UI_SETUP_CODE", CODE)
    assert client.post(f"{AUTH}/setup", json=SETUP).status_code == 403
    assert client.post(f"{AUTH}/setup", json={**SETUP, "setup_code": CODE}).status_code == 200
    old_cookie = client.cookies[auth.COOKIE]
    assert client.post(f"{AUTH}/logout").status_code == 200
    assert auth.COOKIE not in client.cookies
    assert client.get(STATE, headers={"Cookie": f"{auth.COOKIE}={old_cookie}"}).status_code == 401
    assert client.get(STATE, headers={"Authorization": f"Bearer {CODE}"}).status_code == 401
    assert client.post(f"{AUTH}/login", json={**USER, "username": "other"}).status_code == 401
    assert client.post(f"{AUTH}/login", json={**USER, "remember": True}).status_code == 200
    assert client.cookies[auth.COOKIE] != old_cookie
    assert client.get(f"{AUTH}/status").json()["authenticated"]


def test_failed_login_limit_expires(client, monkeypatch):
    now = 1000
    monkeypatch.setattr(accounts, "time", SimpleNamespace(time=lambda: now))
    client.post(f"{AUTH}/setup", json=SETUP)
    client.cookies.clear()
    for _ in range(accounts.MAX_FAILURES):
        response = client.post(f"{AUTH}/login", json={**USER, "password": "wrong"})
        assert response.status_code == 401
    limited = client.post(f"{AUTH}/login", json=USER)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) == accounts.RETRY_SECONDS
    assert auth.COOKIE not in client.cookies
    now += accounts.RETRY_SECONDS
    assert client.post(f"{AUTH}/login", json=USER).status_code == 200


@pytest.mark.parametrize("new_password", ["", "a different password"])
def test_account_changes_revoke_all_sessions(client, new_password):
    client.post(f"{AUTH}/setup", json=SETUP)
    change = {"username": "owner", "password": new_password, "confirm": new_password}
    assert client.post(f"{AUTH}/account", json={**change, "current": "wrong"}).status_code == 403
    with _client() as other:
        assert other.post(f"{AUTH}/login", json={**USER, "remember": True}).status_code == 200
        assert (
            client.post(f"{AUTH}/account", json={**change, "current": USER["password"]}).status_code == 200
        )
        assert auth.COOKIE not in client.cookies
        assert other.get(STATE).status_code == 401
    assert client.post(f"{AUTH}/login", json=USER).status_code == 401
    updated = {"username": "owner", "password": new_password or USER["password"]}
    assert client.post(f"{AUTH}/login", json=updated).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {**HEADERS, "Origin": "https://other.example.org"},
        {**HEADERS, "Sec-Fetch-Site": "cross-site"},
    ],
)
def test_cross_origin_writes_rejected(client, headers):
    client.headers.clear()
    assert client.post(f"{AUTH}/setup", json=SETUP, headers=headers).status_code == 403
    valid = {**HEADERS, "Origin": "http://127.0.0.1:8189"}
    assert client.post(f"{AUTH}/setup", json=SETUP, headers=valid).status_code == 200
    assert client.post(f"{AUTH}/complete", headers=headers).status_code == 403
    assert client.post("/ui/api/reconcile", headers=headers).status_code == 403
    assert not client.get(STATE).json()["setup_complete"]


def test_password_reset_preserves_account_and_closes_sessions(client, monkeypatch, tmp_path):
    client.post(f"{AUTH}/setup", json=SETUP)
    client.post(f"{AUTH}/complete")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["app.web", "--reset-password"])
    monkeypatch.setenv("WEB_UI_ENABLED", "true")
    monkeypatch.setattr(launcher, "getpass", lambda _: "a replacement password")
    launcher.main()

    assert client.get(STATE).status_code == 401
    assert client.post(f"{AUTH}/login", json=USER).status_code == 401
    reset = {**USER, "password": "a replacement password"}
    assert client.post(f"{AUTH}/login", json=reset).status_code == 200
    assert client.get(STATE).json()["setup_complete"]


def test_concurrent_setup_creates_one_administrator(client, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = client.app.state.accounts

    def register(username):
        try:
            return store.create(username, USER["password"], False)
        except accounts.AccountExists:
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        sessions = list(workers.map(register, ["admin", "owner"]))

    assert sessions.count(None) == 1
    with closing(sqlite3.connect(tmp_path / "web-auth.db")) as db:
        assert db.execute("SELECT COUNT(*) FROM admin").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_session_limit_evicts_oldest_login(client, monkeypatch):
    monkeypatch.setattr(accounts, "MAX_SESSIONS", 2)
    assert client.post(f"{AUTH}/setup", json=SETUP).status_code == 200
    first = client.cookies[auth.COOKIE]
    assert client.post(f"{AUTH}/login", json=USER).status_code == 200
    second = client.cookies[auth.COOKIE]
    assert client.post(f"{AUTH}/login", json=USER).status_code == 200
    store = client.app.state.accounts
    assert store.session(first) is None
    assert store.session(second) is not None
    assert client.get(STATE).status_code == 200
