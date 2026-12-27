"""All queue traffic, including DELETE, stays on an in-memory mock transport."""

import asyncio

import httpx
import pytest

from app.services.arr_instances import ArrInstance
from app.services.download_queue import cleanup

MOVIE = {"id": 92, "movieId": 7, "downloadId": "abc", "status": "downloading"}
TV = {"id": 13, "seriesId": 7, "episodeId": 101, "downloadId": "abc", "status": "failed"}


def _run(monkeypatch, rows, *, episodes=None, extra=None, status=200):
    deleted = []
    original = httpx.AsyncClient

    def respond(request):
        assert request.headers["X-Api-Key"] == "test-key"
        if request.method == "GET":
            assert request.url.path == "/api/v3/queue"
            include = "includeUnknownMovieItems" if episodes is None else "includeUnknownSeriesItems"
            assert request.url.params[include] == "true"
            page = {"page": 1, "totalRecords": len(rows), "records": rows}
            return httpx.Response(200, json={**page, **(extra or {})})
        assert request.method == "DELETE"
        assert dict(request.url.params) == {
            "skipRedownload": "true",
            "blocklist": "true",
            "removeFromClient": "true",
        }
        deleted.append(request.url.path)
        return httpx.Response(status)

    def client(**kwargs):
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    library = ArrInstance(0, "http://mock/api/v3", {"X-Api-Key": "test-key"}, 10)
    service = "radarr" if episodes is None else "sonarr"
    return asyncio.run(cleanup(service, library, 7, episodes)), deleted


def test_single_movie(monkeypatch):
    other = {**MOVIE, "movieId": 8, "id": 99, "downloadId": "other"}
    assert _run(monkeypatch, [MOVIE, other]) == (1, ["/api/v3/queue/92"])


def test_only_targeted_episodes(monkeypatch):
    other = {**TV, "episodeId": 102, "id": 14, "downloadId": "b"}
    assert _run(monkeypatch, [TV, other], episodes=[101]) == (1, ["/api/v3/queue/13"])


@pytest.mark.parametrize(
    "extra",
    [{"page": 2}, {"totalRecords": 2}, {"totalRecords": None}, {"records": None}, {"records": [None]}],
)
def test_incomplete_or_invalid_queue(monkeypatch, extra):
    assert _run(monkeypatch, [MOVIE], extra=extra) == (0, [])


@pytest.mark.parametrize(
    "changes",
    [
        {"downloadId": None},
        {"id": True},
        {"movieId": 8},
        {"status": "completed"},
        {"status": "paused"},
        {"trackedDownloadState": "importing"},
        {"status": None},
    ],
)
def test_unsafe_queue_row(monkeypatch, changes):
    assert _run(monkeypatch, [{**MOVIE, **changes}]) == (0, [])


@pytest.mark.parametrize(
    "second",
    [
        {**TV, "id": 14, "episodeId": 102, "downloadId": "ABC"},
        {**TV, "id": 14, "downloadId": "different"},
        {**TV, "episodeId": 102, "downloadId": "other"},
        {**TV, "id": 14, "episodeId": None},
    ],
)
def test_shared_or_ambiguous_download(monkeypatch, second):
    assert _run(monkeypatch, [TV, second], episodes=[101]) == (0, [])


@pytest.mark.parametrize("changes", [{"seriesId": 9}, {"episodeId": None}, {"episodeIds": [101, 102]}])
def test_series_and_episode_must_match(monkeypatch, changes):
    assert _run(monkeypatch, [{**TV, **changes}], episodes=[101]) == (0, [])


def test_failed_delete_is_not_counted_or_retried(monkeypatch):
    assert _run(monkeypatch, [MOVIE], status=503) == (0, ["/api/v3/queue/92"])
