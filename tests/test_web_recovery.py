"""Exercise restart recovery against mocked Arr and Seerr APIs, with real import handlers."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.config import cfg
from app.web import activity
from app.webhooks import handlers as hooks


def _event(offset=0, **values):
    return {
        "eventType": "downloadFolderImported",
        "date": (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat(),
        **values,
    }


@pytest.fixture
def report(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "WEB_UI_TOKEN", "local-test-token")
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "WEB_UI_PENDING_DAYS", 7)
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", True)
    monkeypatch.setattr(cfg, "BLOCKLIST_ON_REPLACE", False)
    monkeypatch.setattr(cfg, "SEARCH_ONLY", False)
    monkeypatch.setattr(cfg, "ISSUE_TYPE_AS_BUCKET", True)
    monkeypatch.setattr(cfg, "ISSUE_TYPES", "1,2,3,4")
    monkeypatch.setattr(activity, "_storage", None)
    monkeypatch.setattr(activity, "_rows", {})
    for name in ("_PENDING_MOVIE_IMPORTS", "_PENDING_IMPORTS", "_COOLDOWN"):
        monkeypatch.setattr(hooks, name, {})
    monkeypatch.setattr(hooks, "COMMENT_ON_ACTION", False)
    monkeypatch.setattr(hooks, "CLOSE_ISSUES", True)
    issue = {"id": 17, "status": 1, "issueType": 1, "media": {"mediaType": "movie", "tmdbId": 123}}
    monkeypatch.setattr(hooks, "jelly_fetch_issue", AsyncMock(return_value=issue))
    monkeypatch.setattr(hooks, "jelly_close", AsyncMock(return_value=True))
    monkeypatch.setattr(hooks, "notify", AsyncMock())
    movie = {"id": 54, "tmdbId": 123, "hasFile": True}
    monkeypatch.setattr(hooks.R, "get_movie_by_tmdb", AsyncMock(return_value=movie))
    monkeypatch.setattr(hooks.R, "delete_moviefiles", AsyncMock(return_value=1))
    monkeypatch.setattr(hooks.R, "trigger_search_movie", AsyncMock())
    monkeypatch.setattr(hooks.R, "_history_for_movie", AsyncMock(return_value=[]))
    activity.restore()
    return issue


def _start():
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    assert activity.snapshot()[0]["status"] == "waiting"


def _restart():
    hooks._PENDING_MOVIE_IMPORTS.clear()
    hooks._PENDING_IMPORTS.clear()
    activity.restore()


def test_reconcile_after_restart_never_replays_file_operations(report, monkeypatch):
    _start()
    _restart()
    history = AsyncMock(return_value=[_event(movieId=54)])
    monkeypatch.setattr(hooks.R, "_history_for_movie", history)
    result = asyncio.run(activity.reconcile())
    assert result == {"confirmed": 1, "expired": 0, "errors": 0, "waiting": 0}
    _restart()
    assert not asyncio.run(activity.reconcile())["confirmed"]
    hooks.jelly_close.assert_awaited_once_with(17)
    hooks.R.delete_moviefiles.assert_awaited_once()
    hooks.R.trigger_search_movie.assert_awaited_once()
    history.assert_awaited_once()


@pytest.mark.parametrize(
    "reason", ["old", "future", "wrong", "grab", "no-date", "no-file", "wrong-library"]
)
def test_require_current_matching_file_and_new_import(report, monkeypatch, reason):
    _start()
    event = _event(movieId=54)
    if reason == "old":
        event = _event(-60, movieId=54)
    elif reason == "future":
        event = _event(60, movieId=54)
    elif reason == "wrong":
        event["movieId"] = 99
    elif reason == "grab":
        event["eventType"] = "grabbed"
    elif reason == "no-date":
        del event["date"]
    elif reason == "no-file":
        hooks.R.get_movie_by_tmdb.return_value["hasFile"] = False
    elif reason == "wrong-library":
        hooks.R.get_movie_by_tmdb.return_value["tmdbId"] = 456
    monkeypatch.setattr(hooks.R, "_history_for_movie", AsyncMock(return_value=[event]))
    assert asyncio.run(activity.reconcile())["waiting"] == 1
    hooks.jelly_close.assert_not_awaited()


@pytest.mark.parametrize("reason", ["changed-url", "multiple", "expired"])
def test_reject_ambiguous_or_expired_restart(report, monkeypatch, reason):
    _start()
    if reason == "changed-url":
        monkeypatch.setattr(cfg, "RADARR_URL", "https://other.local")
    elif reason == "multiple":
        monkeypatch.setattr(hooks.R, "instances", lambda: {0: object(), 1: object()})
    else:
        path = cfg.WEB_UI_DIR / "web-activity.json"
        state = json.loads(path.read_text())
        state["rows"][0]["_pending"]["since"] -= 8 * 86400
        path.write_text(json.dumps(state))
    _restart()
    assert activity.snapshot()[0]["status"] == "interrupted"
    assert not hooks._PENDING_MOVIE_IMPORTS
    assert "_pending" not in (cfg.WEB_UI_DIR / "web-activity.json").read_text()
    hooks.jelly_close.assert_not_awaited()


def test_ttl_removes_pending_record_without_closing(report):
    _start()
    row = next(iter(activity._rows.values()))
    row["_pending"]["since"] -= 8 * 86400
    assert asyncio.run(activity.reconcile())["expired"] == 1
    asyncio.run(activity.imported("radarr", {"eventType": "Download", "movie": {"id": 54}}))
    hooks.jelly_close.assert_not_awaited()
    hooks.R._history_for_movie.assert_not_awaited()


def test_stale_report_cannot_finalize_even_when_an_import_matches(report, monkeypatch):
    _start()
    report["status"] = 2
    monkeypatch.setattr(hooks.R, "_history_for_movie", AsyncMock(return_value=[_event(movieId=54)]))
    assert not asyncio.run(activity.reconcile())["confirmed"]
    assert activity.snapshot()[0]["status"] == "interrupted"
    hooks.jelly_close.assert_not_awaited()


def test_partial_season_then_restart_and_reconcile(report, monkeypatch):
    report.update(media={"mediaType": "tv", "tvdbId": 902}, problemSeason=1, problemEpisode=0)
    series = {"id": 8, "tvdbId": 902}
    episodes = [{"id": 100 + i, "episodeNumber": i, "seasonNumber": 1, "hasFile": True} for i in (1, 2)]
    monkeypatch.setattr(hooks.S, "get_series_by_tvdb", AsyncMock(return_value=series))
    monkeypatch.setattr(hooks.S, "list_episodes", AsyncMock(return_value=episodes))
    monkeypatch.setattr(hooks.S, "delete_episodefiles", AsyncMock(return_value=2))
    monkeypatch.setattr(hooks.S, "trigger_season_search", AsyncMock())
    _start()
    event = {"eventType": "Download", "series": {"id": 8}, "episodes": [episodes[0]]}
    asyncio.run(activity.imported("sonarr", event))
    hooks.jelly_close.assert_not_awaited()
    _restart()
    assert set(hooks._PENDING_IMPORTS) == {(8, 1, 2)}
    history = [_event(seriesId=8, episodeId=101), _event(seriesId=77, episodeId=102)]
    monkeypatch.setattr(hooks.S, "_history_for_series", AsyncMock(return_value=history))
    assert asyncio.run(activity.reconcile())["waiting"] == 1
    history.append(_event(seriesId=8, episodeId=102))
    assert asyncio.run(activity.reconcile())["confirmed"] == 1
    hooks.jelly_close.assert_awaited_once_with(17)
    hooks.S.delete_episodefiles.assert_awaited_once()
    hooks.S.trigger_season_search.assert_awaited_once()


def test_remediarr_comment_updates_timestamp_without_invalidating_import(report, monkeypatch):
    report["updatedAt"] = "2025-01-01T12:00:00Z"
    _start()
    report["comments"] = [{"message": "[Remediarr] Searching"}]
    report["updatedAt"] = "2025-01-01T12:01:00Z"
    monkeypatch.setattr(hooks.R, "_history_for_movie", AsyncMock(return_value=[_event(movieId=54)]))
    assert asyncio.run(activity.reconcile())["confirmed"] == 1
    hooks.jelly_close.assert_awaited_once_with(17)


def test_changed_human_report_interrupts_confirmation(report, monkeypatch):
    _start()
    report["comments"] = [{"message": "Actually, I meant another movie."}]
    monkeypatch.setattr(hooks.R, "_history_for_movie", AsyncMock(return_value=[_event(movieId=54)]))
    assert asyncio.run(activity.reconcile())["confirmed"] == 0
    assert activity.snapshot()[0]["status"] == "interrupted"
    hooks.jelly_close.assert_not_awaited()
