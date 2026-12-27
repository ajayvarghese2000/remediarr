"""Exercise the review boundary and real handlers without contacting media servers."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.config import cfg
from app.web import activity
from app.webhooks import handlers as H

REPORT = {
    "subject": "Example title",
    "issue": {"issue_id": "42"},
    "image": "https://image.tmdb.org/t/p/w500/abc.jpg",
}


@pytest.fixture
def issue(monkeypatch):
    data = {
        "id": 42,
        "status": 1,
        "issueType": 1,
        "createdBy": {"email": "private@example.org"},
        "media": {"mediaType": "movie", "tmdbId": 123},
        "comments": [{"message": "bad video"}, {"message": "[Remediarr] Reviewing"}],
    }
    monkeypatch.setattr(activity, "_rows", {})
    monkeypatch.setattr(activity, "_storage", None)
    for name in ("_COOLDOWN", "_PENDING_IMPORTS", "_PENDING_MOVIE_IMPORTS"):
        monkeypatch.setattr(H, name, {})
    monkeypatch.setattr(H, "COMMENT_ON_ACTION", False)
    monkeypatch.setattr(H, "CLOSE_ISSUES", False)
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", False)
    monkeypatch.setattr(cfg, "BLOCKLIST_ON_REPLACE", False)
    monkeypatch.setattr(cfg, "ISSUE_TYPE_AS_BUCKET", False)
    monkeypatch.setattr(H, "notify", AsyncMock())
    monkeypatch.setattr(H, "jelly_fetch_issue", AsyncMock(return_value=data))
    monkeypatch.setattr(H, "jelly_last_human_comment", AsyncMock(side_effect=AssertionError("second read")))
    monkeypatch.setattr(H.R, "get_movie_by_tmdb", AsyncMock(return_value={"id": 54}))
    monkeypatch.setattr(H.R, "delete_moviefiles", AsyncMock(return_value=1))
    monkeypatch.setattr(H.R, "trigger_search_movie", AsyncMock())
    return data


def _queue():
    asyncio.run(activity.receive(REPORT, review=True))
    return activity.snapshot()[0]["id"]


def test_approval_uses_verified_target_once(issue):
    ticket = _queue()
    assert _queue() == ticket
    (row,) = activity.snapshot()
    assert row["status"] == "review"
    assert row["message"] == "bad video"
    assert row["poster"] == "/abc.jpg"
    assert "private@" not in json.dumps(row)
    H.R.get_movie_by_tmdb.assert_not_awaited()

    async def both():
        return await asyncio.gather(
            *(activity.decide(ticket, "approve") for _ in range(2)), return_exceptions=True
        )

    result, conflict = asyncio.run(both())
    assert result["status"] == "handled"
    assert isinstance(conflict, HTTPException) and conflict.status_code == 409
    H.R.get_movie_by_tmdb.assert_awaited_once_with(123, instance=0)
    H.R.delete_moviefiles.assert_awaited_once_with(54, instance=0)
    H.R.trigger_search_movie.assert_awaited_once_with(54, instance=0)
    assert H.jelly_fetch_issue.await_count == 2


def test_dismiss_and_redelivery_do_not_process(issue):
    ticket = _queue()
    result = asyncio.run(activity.decide(ticket, "dismiss"))
    assert result["status"] == "dismissed"
    assert _queue() == ticket
    H.R.get_movie_by_tmdb.assert_not_awaited()


@pytest.mark.parametrize("change", ["closed", "target", "comment", "routing", "policy", "bazarr"])
def test_review_rechecks_open_issue_and_rotates_stale_ticket(issue, change, monkeypatch):
    ticket = _queue()
    if change == "closed":
        issue["status"] = 2
    elif change == "target":
        issue["media"]["tmdbId"] = 456
    elif change == "comment":
        issue["comments"].append({"message": "wrong movie"})
    elif change == "bazarr":
        monkeypatch.setattr(cfg, "BAZARR_URL", "http://bazarr")
    elif change == "routing":
        issue["media"]["serviceId"] = 1
    else:
        monkeypatch.setattr(cfg, "BLOCKLIST_ON_REPLACE", True)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(activity.decide(ticket, "approve"))
    assert exc.value.status_code == 409
    (row,) = activity.snapshot()
    if change == "closed":
        assert row["status"] == "ignored"
    else:
        assert row["status"] == "review" and row["id"] != ticket
    with pytest.raises(HTTPException):
        asyncio.run(activity.decide(ticket, "approve"))
    H.R.get_movie_by_tmdb.assert_not_awaited()


def test_failed_verification_can_retry_but_partial_action_cannot(issue, monkeypatch):
    ticket = _queue()
    monkeypatch.setattr(H.jelly_fetch_issue, "side_effect", RuntimeError("sensitive data"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(activity.decide(ticket, "approve"))
    assert exc.value.status_code == 502
    assert activity.snapshot()[0]["status"] == "review"

    monkeypatch.setattr(H.jelly_fetch_issue, "side_effect", None)
    monkeypatch.setattr(H.R.trigger_search_movie, "side_effect", RuntimeError("sensitive data"))
    with pytest.raises(HTTPException):
        asyncio.run(activity.decide(ticket, "approve"))
    assert activity.snapshot()[0]["status"] == "failed"
    # A second delivery must not replay a partially completed removal.
    retry = asyncio.run(activity.receive(REPORT, review=False))
    assert retry["detail"] == "ignored: duplicate report"
    assert "sensitive" not in json.dumps(activity.snapshot())
    with pytest.raises(HTTPException):
        asyncio.run(activity.decide(ticket, "approve"))
    H.R.delete_moviefiles.assert_awaited_once()


def test_auto_and_import_tracking(issue, monkeypatch):
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", True)
    result = asyncio.run(activity.receive(REPORT, review=False))
    assert result["detail"] == "movie handled: video"
    assert activity.snapshot()[0]["status"] == "waiting"
    asyncio.run(activity.imported("radarr", {"eventType": "Test"}))
    assert activity.snapshot()[0]["status"] == "waiting"
    asyncio.run(activity.imported("radarr", {"eventType": "Download", "movie": {"id": 54}}))
    assert activity.snapshot()[0]["status"] == "imported"


def test_tv_scope_and_failed_confirmation(issue, monkeypatch):
    issue.update(media={"mediaType": "tv", "tvdbId": 88}, problemSeason=0, problemEpisode=5)
    issue["comments"] = [{"message": "video glitch"}]
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", True)
    monkeypatch.setattr(H.S, "get_series_by_tvdb", AsyncMock(return_value={"id": 91}))
    monkeypatch.setattr(H.S, "episode_ids_for", AsyncMock(return_value=[7]))
    monkeypatch.setattr(H.S, "delete_episodefiles", AsyncMock(return_value=1))
    monkeypatch.setattr(H.S, "trigger_episode_search", AsyncMock())
    ticket = _queue()
    row = asyncio.run(activity.decide(ticket, "approve"))
    assert (row["season"], row["episode"], row["status"]) == (0, 5, "waiting")
    event = {
        "eventType": "Download",
        "series": {"id": 91},
        "episodes": [{"seasonNumber": 0, "episodeNumber": 5}],
    }
    monkeypatch.setattr(H, "COMMENT_ON_ACTION", True)
    monkeypatch.setattr(H, "jelly_comment", AsyncMock(side_effect=RuntimeError()))
    asyncio.run(activity.imported("sonarr", event))
    assert activity.snapshot()[0]["status"] == "waiting"
    monkeypatch.setattr(H.jelly_comment, "side_effect", None)
    asyncio.run(activity.imported("sonarr", event))
    assert activity.snapshot()[0]["status"] == "imported"


def test_queue_capacity_does_not_silently_drop_reviews(issue, monkeypatch):
    monkeypatch.setattr(activity, "_LIMIT", 1)
    ticket = _queue()
    issue["id"] = 43
    other = {"issue_id": 43, "image": "https://example.org/secret.jpg"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(activity.receive(other, review=True))
    assert exc.value.status_code == 503
    asyncio.run(activity.decide(ticket, "dismiss"))
    asyncio.run(activity.receive(other, review=True))
    (latest,) = activity.snapshot()
    assert latest["issue"] == 43 and latest["poster"] is None


def test_persistent_reviews_and_restart_during_import(issue, tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "WEB_UI_TOKEN", "private-token")
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "SEERR_API_KEY", "private-api-key")
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", True)
    issue["comments"][0]["message"] = "bad video private-api-key"
    activity.restore()
    ticket = _queue()
    raw = (tmp_path / "web-activity.json").read_text()
    assert "private" not in raw
    assert "_revision" not in json.dumps(activity.snapshot())
    activity.restore()
    assert activity.snapshot()[0]["id"] == ticket
    result = asyncio.run(activity.decide(ticket, "approve"))
    assert result["status"] == "waiting"

    H._PENDING_MOVIE_IMPORTS.clear()
    activity.restore()
    assert activity.snapshot()[0]["status"] == "waiting"
    assert H._PENDING_MOVIE_IMPORTS[54]["issue_ids"] == {42}
    with pytest.raises(HTTPException):
        asyncio.run(activity.decide(ticket, "approve"))
    duplicate = asyncio.run(activity.receive(REPORT, review=False))
    assert duplicate["detail"] == "ignored: issue already in progress"
    H.R.delete_moviefiles.assert_awaited_once()


def test_cannot_dispatch_without_durable_claim(issue, tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "WEB_UI_TOKEN", "private-token")
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    activity.restore()
    ticket = _queue()

    def full(*_args):
        raise OSError("private path")

    monkeypatch.setattr(activity.storage, "save_json", full)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(activity.decide(ticket, "approve"))
    assert exc.value.status_code == 503 and "private" not in exc.value.detail
    H.R.get_movie_by_tmdb.assert_not_awaited()
    activity.restore()
    assert activity.snapshot()[0]["status"] == "review"


def test_ambiguous_episode_never_becomes_a_season_replacement(issue):
    issue.update(media={"mediaType": "tv", "tvdbId": 88}, problemSeason=1, problemEpisode="ep 3")
    ticket = _queue()
    assert activity.snapshot()[0]["status"] == "ignored"
    with pytest.raises(HTTPException):
        asyncio.run(activity.decide(ticket, "approve"))


def test_invalid_issue_numbers_do_not_fetch(issue):
    for value in (None, True, -1, "1/2", "3.4"):
        asyncio.run(activity.receive({"issue_id": value}, review=True))
    assert not activity.snapshot()
    H.jelly_fetch_issue.assert_not_awaited()


def test_search_only_changes_the_action_but_preserves_the_reported_category(issue, monkeypatch):
    monkeypatch.setattr(cfg, "SEARCH_ONLY", True)
    ticket = _queue()
    (row,) = activity.snapshot()
    assert row["category"] == "Video" and "Search only" in row["detail"]
    asyncio.run(activity.decide(ticket, "approve"))
    H.R.delete_moviefiles.assert_not_awaited()
    H.R.trigger_search_movie.assert_awaited_once()


def test_disabled_issue_type_is_checked_again_at_approval(issue, monkeypatch):
    ticket = _queue()
    monkeypatch.setattr(cfg, "ISSUE_TYPES", "2,3")
    with pytest.raises(HTTPException):
        asyncio.run(activity.decide(ticket, "approve"))
    assert activity.snapshot()[0]["status"] == "ignored"
    H.R.get_movie_by_tmdb.assert_not_awaited()


def test_automatic_action_uses_verified_issue_type_and_target(issue, monkeypatch):
    monkeypatch.setattr(cfg, "ISSUE_TYPE_AS_BUCKET", True)
    issue["issueType"] = 4
    webhook = {"issue": {"issue_id": 42, "issue_type": "video"}, "media": {"serviceId": 99}}
    asyncio.run(activity.receive(webhook, review=False))
    H.R.delete_moviefiles.assert_not_awaited()
    H.R.trigger_search_movie.assert_awaited_once_with(54, instance=0)


def test_duplicate_at_capacity_keeps_the_original_report(issue, monkeypatch):
    monkeypatch.setattr(activity, "_LIMIT", 1)
    report_id = _queue()
    asyncio.run(activity.decide(report_id, "dismiss"))

    # A redelivery must not remove the record used to check the next delivery.
    for _ in range(2):
        result = asyncio.run(activity.receive(REPORT, review=False))
        assert result["detail"] == "ignored: duplicate report"

    (row,) = activity.snapshot()
    assert row["id"] == report_id
    assert row["status"] == "dismissed"
    H.R.delete_moviefiles.assert_not_awaited()
