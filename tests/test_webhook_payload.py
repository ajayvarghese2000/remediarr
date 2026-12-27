"""Seerr's default template, legacy integrations, and read-only catalogue lookup."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import cfg
from app.services import radarr, sonarr
from app.services.arr_instances import ArrInstance
from app.webhooks import router
from app.webhooks.seerr_payload import enrich_issue, normalize_payload


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(cfg, "WEB_UI_ENABLED", True)
    monkeypatch.setattr(cfg, "WEBHOOK_HEADER_NAME", None)
    monkeypatch.setattr(cfg, "WEBHOOK_SHARED_SECRET", None)
    monkeypatch.setattr(router, "_record", AsyncMock(return_value={"ok": True}))
    app = FastAPI()
    app.include_router(router.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("notice", ["ISSUE_CREATED", "ISSUE_REOPENED"])
def test_stock_seerr_template(client, notice):
    payload = {
        "notification_type": notice,
        "subject": "Sample title (2026)",
        "image": "https://image.tmdb.org/t/p/w600_and_h900_bestv2/poster.jpg",
        "issue": {"issue_id": "22", "issue_type": "SUBTITLES", "issue_status": "OPEN"},
        "media": {"media_type": "tv", "tvdbId": "100"},
        "comment": None,
        "extra": [{"name": "Affected Season", "value": "2"}, {"name": "Affected Episode", "value": "3"}],
    }
    assert client.post("/webhook/jellyseerr", json=payload).status_code == 200
    service, data = router._record.await_args.args
    assert service == "seerr" and data["image"] == "/poster.jpg"
    assert data["issue"]["issue_id"] == 22 and data["issue"]["issue_type"] == "subtitle"
    assert data["media"]["seasonNumber"] == 2 and data["media"]["episodeNumber"] == 3


@pytest.mark.parametrize(
    "notice", ["ISSUE_COMMENT", "ISSUE_RESOLVED", "TEST_NOTIFICATION", "MEDIA_AVAILABLE"]
)
def test_other_notifications_do_not_dispatch(client, notice):
    response = client.post(
        "/webhook/jellyseerr", json={"notification_type": notice, "issue": {"issue_id": "5"}}
    )
    assert response.status_code == 200 and response.json()["detail"].startswith("ignored")
    router._record.assert_not_awaited()


@pytest.mark.parametrize("service", ["radarr", "sonarr", "jellyseerr"])
def test_tests_bypass_setup_but_require_auth(client, monkeypatch, service):
    monkeypatch.setattr(cfg, "WEBHOOK_HEADER_NAME", "Authorization")
    monkeypatch.setattr(cfg, "WEBHOOK_HEADER_VALUE", "test-value")
    body = {"eventType": "Test"} if service != "jellyseerr" else {"notification_type": "TEST_NOTIFICATION"}
    assert client.post(f"/webhook/{service}", json=body).status_code == 401
    response = client.post(f"/webhook/{service}", json=body, headers={"Authorization": "test-value"})
    assert response.status_code == 200 and response.json()["ok"]
    router._record.assert_not_awaited()


def test_legacy_and_invalid_payloads(client):
    assert normalize_payload({"issue_id": 8}) == {"issue_id": 8}
    assert (
        normalize_payload({"issue": {"issue_id": "8", "problemSeason": 2}})["issue"]["problemSeason"] == 2
    )
    assert normalize_payload({"issue": {"issue_id": "{{issue_id}}"}}) is None
    assert normalize_payload({"issue": {"issue_id": "8", "issue_status": "RESOLVED"}}) is None
    assert client.post("/webhook/jellyseerr", content="oops").status_code == 400
    assert client.post("/webhook/jellyseerr", json=[]).status_code == 400


@pytest.mark.parametrize(
    "service, kind, path, field", [(radarr, "movie", "movie", "tmdbId"), (sonarr, "tv", "series", "tvdbId")]
)
def test_verified_lookup_uses_selected_instance(monkeypatch, service, kind, path, field):
    item = {
        "serviceId": 0,
        "serviceId4k": 1,
        "externalServiceId": 55,
        "externalServiceId4k": 81,
        "mediaType": kind,
        "imdbId": "tt001",
    }
    issue = {"status": 1, "media": item, "comments": [{"message": "4k version"}]}
    library = ArrInstance(1, "http://other/api/v3", {"X-Api-Key": "other-key"}, 60)
    monkeypatch.setattr(service, "_INSTANCES", {1: library})

    def reply(request):
        assert request.method == "GET"
        assert str(request.url) == f"http://other/api/v3/{path}/81"
        assert request.headers["X-Api-Key"] == "other-key"
        return httpx.Response(200, json={"id": 81, field: 1234, "imdbId": "tt001"})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
            monkeypatch.setattr(service, "_client", http)
            assert (await enrich_issue(issue))["media"][field] == 1234
            assert field not in item

    asyncio.run(check())


@pytest.mark.parametrize(
    "reply",
    [
        {"id": 7, "tmdbId": 123},
        {"id": 8, "tmdbId": 123, "imdbId": "tt099"},
        {"id": 8, "tmdbId": False},
        {"id": 8, "tmdbId": "0"},
        [],
    ],
)
def test_bad_external_id_lookup_is_ignored(monkeypatch, reply):
    issue = {"status": 1, "media": {"mediaType": "movie", "externalServiceId": 8, "imdbId": "tt001"}}
    response = httpx.Response(200, request=httpx.Request("GET", "http://radarr"), json=reply)
    http = AsyncMock(get=AsyncMock(return_value=response))
    monkeypatch.setattr(radarr, "_client", http)
    assert asyncio.run(enrich_issue(issue)) is issue
    http.get.assert_awaited_once()


def test_no_lookup_for_existing_id_ambiguous_instance_or_closed_issue(monkeypatch):
    http = AsyncMock()
    monkeypatch.setattr(radarr, "_client", http)
    item = {"mediaType": "movie", "externalServiceId": 8}
    for issue in (
        {"status": 1, "media": {**item, "tmdbId": 12}},
        {"status": 1, "media": {**item, "serviceId": 0, "serviceId4k": 1}},
        {"status": 2, "media": item},
    ):
        assert asyncio.run(enrich_issue(issue)) is issue
    http.get.assert_not_awaited()


@pytest.mark.parametrize("quality,expected", [("standard", 55), ("4k", 81), (None, None)])
def test_local_ids_on_a_single_library_without_service_ids(monkeypatch, quality, expected):
    library = ArrInstance(7, "https://library/api/v3", {"X-Api-Key": "secret"}, 60, quality)
    monkeypatch.setattr(radarr, "_INSTANCES", {7: library})
    media = {"mediaType": "movie", "externalServiceId": 55, "externalServiceId4k": 81}
    issue = {"status": 1, "media": media}
    response = httpx.Response(200, request=httpx.Request("GET", library.base), json={"id": expected, "tmdbId": 123})
    http = AsyncMock(get=AsyncMock(return_value=response))
    monkeypatch.setattr(radarr, "_client", http)
    result = asyncio.run(enrich_issue(issue))
    if expected is None:
        http.get.assert_not_awaited()
        assert result is issue
    else:
        assert http.get.await_args.args[0] == f"{library.base}/movie/{expected}"
        assert result["media"]["tmdbId"] == 123
