"""Exercise restart recovery against mocked Arr and Seerr APIs, with real import handlers."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, call

import pytest

from app.config import cfg
from app.services.arr_instances import ArrInstance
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
    monkeypatch.setattr(cfg, "WEB_UI_ENABLED", True)
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "WEB_UI_PENDING_DAYS", 7)
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", True)
    monkeypatch.setattr(cfg, "BLOCKLIST_ON_REPLACE", False)
    monkeypatch.setattr(cfg, "SEARCH_ONLY", False)
    monkeypatch.setattr(cfg, "ISSUE_TYPE_AS_BUCKET", True)
    monkeypatch.setattr(cfg, "ISSUE_TYPES", "1,2,3,4")
    monkeypatch.setattr(activity, "_storage", None)
    monkeypatch.setattr(activity, "_rows", {})
    for name in ("_PENDING_MOVIE_IMPORTS", "_PENDING_IMPORTS", "_EXTRA_IMPORTS", "_PENDING_INSTANCE_CLARIFICATION", "_COOLDOWN"):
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
    hooks._EXTRA_IMPORTS.clear()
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


def _libraries(monkeypatch, manager):
    instances = {
        0: ArrInstance(0, "", {}, 60),
        3: ArrInstance(3, "http://hd/api/v3", {"X-Api-Key": "hd-secret"}, 60, "standard"),
        9: ArrInstance(9, "https://uhd/api/v3", {"X-Api-Key": "uhd-secret"}, 60, "4k"),
    }
    monkeypatch.setattr(manager, "_INSTANCES", instances)
    return instances


@pytest.mark.parametrize("service_id", [None, -1, True, 1.0, "invalid", "1" * 100, 0, 7])
def test_invalid_or_ambiguous_service_never_uses_the_primary(report, monkeypatch, service_id):
    _libraries(monkeypatch, hooks.R)
    report["media"]["serviceId"] = service_id
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    assert activity.snapshot()[0]["status"] == "ignored"
    hooks.R.get_movie_by_tmdb.assert_not_awaited()
    hooks.R.delete_moviefiles.assert_not_awaited()
    hooks.jelly_close.assert_not_awaited()


@pytest.mark.parametrize("comment", ["HD and 4K", "non 4k", "1080p"])
def test_quality_conflicts_never_delete(report, monkeypatch, comment):
    libraries = _libraries(monkeypatch, hooks.R)
    del libraries[3]
    report["comments"] = [{"message": comment}]
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    hooks.R.get_movie_by_tmdb.assert_not_awaited()
    hooks.R.delete_moviefiles.assert_not_awaited()
    hooks.jelly_close.assert_not_awaited()


def test_equal_movie_ids_are_independent_across_restart_and_reconciliation(report, monkeypatch):
    _libraries(monkeypatch, hooks.R)
    monkeypatch.setattr(cfg, "RADARR_URL", "")
    monkeypatch.setattr(cfg, "RADARR_API_KEY", "")
    report["media"].update(serviceId=3, serviceId4k=9)
    issues = {
        number: {**report, "id": number, "comments": [{"message": text}]}
        for number, text in [(17, "non-4k"), (18, "UHD")]
    }
    monkeypatch.setattr(hooks, "jelly_fetch_issue", AsyncMock(side_effect=issues.get))
    for number in issues:
        asyncio.run(activity.receive({"issue_id": number}, review=False))
    assert hooks.R.delete_moviefiles.await_args_list == [call(54, instance=3), call(54, instance=9)]
    _restart()
    assert hooks.has_pending_imports()

    # The HD instance has no new files. It must neither block nor consume the UHD event.
    def history(movie, instance):
        return [_event(movieId=movie)] if instance == 9 else []

    monkeypatch.setattr(hooks.R, "_history_for_movie", AsyncMock(side_effect=history))
    assert asyncio.run(activity.reconcile()) == {"confirmed": 1, "expired": 0, "errors": 0, "waiting": 1}
    hooks.jelly_close.assert_awaited_once_with(18)
    event = {"eventType": "Download", "movie": {"id": 54}}
    asyncio.run(activity.imported("radarr", event, instance=9))
    hooks.jelly_close.assert_awaited_once_with(18)
    asyncio.run(activity.imported("radarr", event, instance=3))
    assert hooks.jelly_close.await_args_list == [call(18), call(17)]
    assert not hooks.has_pending_imports()
    assert hooks.R.delete_moviefiles.await_count == 2


def test_numbered_seasons_share_local_ids_without_sharing_imports(report, monkeypatch):
    _libraries(monkeypatch, hooks.S)
    report.update(problemSeason=1, problemEpisode=0)
    issues = {
        number: {**report, "id": number, "media": {"mediaType": "tv", "tvdbId": 902, field: index}}
        for number, field, index in [(17, "serviceId", 3), (18, "serviceId4k", 9)]
    }
    monkeypatch.setattr(hooks, "jelly_fetch_issue", AsyncMock(side_effect=issues.get))
    series = {"id": 54, "tvdbId": 902}
    episodes = [{"id": 100 + i, "episodeNumber": i, "seasonNumber": 1, "hasFile": True} for i in (1, 2)]
    monkeypatch.setattr(hooks.S, "get_series_by_tvdb", AsyncMock(return_value=series))
    monkeypatch.setattr(hooks.S, "list_episodes", AsyncMock(return_value=episodes))
    monkeypatch.setattr(hooks.S, "delete_episodefiles", AsyncMock(return_value=2))
    monkeypatch.setattr(hooks.S, "trigger_season_search", AsyncMock())
    for number in issues:
        asyncio.run(activity.receive({"issue_id": number}, review=False))
    assert hooks.S.trigger_season_search.await_args_list == [call(54, 1, instance=3), call(54, 1, instance=9)]
    event = {"eventType": "Download", "series": {"id": 54}, "episodes": episodes[:1]}
    asyncio.run(activity.imported("sonarr", event, instance=3))
    _restart()
    assert len(hooks.pending_imports("sonarr", 3)) == 1
    assert len(hooks.pending_imports("sonarr", 9)) == 2
    hooks.jelly_close.assert_not_awaited()

    history = AsyncMock(side_effect=lambda series_id, instance: (
        [_event(seriesId=series_id, episodeId=102)] if instance == 3 else []
    ))
    monkeypatch.setattr(hooks.S, "_history_for_series", history)
    assert asyncio.run(activity.reconcile())["confirmed"] == 1
    hooks.jelly_close.assert_awaited_once_with(17)
    event["episodes"] = episodes
    asyncio.run(activity.imported("sonarr", event, instance=9))
    assert hooks.jelly_close.await_args_list == [call(17), call(18)]
    assert hooks.S.delete_episodefiles.await_count == 2


@pytest.mark.parametrize("step", ["approve", "restart", "import"])
def test_reusing_a_service_id_never_retargets_work(report, monkeypatch, step):
    from fastapi import HTTPException

    libraries = _libraries(monkeypatch, hooks.R)
    report["media"]["serviceId"] = 3
    asyncio.run(activity.receive({"issue_id": 17}, review=step == "approve"))
    libraries[3] = ArrInstance(3, "https://elsewhere/api/v3", {"X-Api-Key": "new"}, 60)
    if step == "approve":
        with pytest.raises(HTTPException) as exc:
            asyncio.run(activity.decide(activity.snapshot()[0]["id"], "approve"))
        assert exc.value.status_code == 409
        hooks.R.delete_moviefiles.assert_not_awaited()
    else:
        if step == "restart":
            _restart()
        else:
            event = {"eventType": "Download", "movie": {"id": 54}}
            asyncio.run(activity.imported("radarr", event, instance=3))
        assert activity.snapshot()[0]["status"] == "interrupted"
        assert not hooks.has_pending_imports()
    hooks.jelly_close.assert_not_awaited()


def test_verified_quality_reply_after_restart_still_requires_approval(report, monkeypatch):
    from app.webhooks.seerr_payload import normalize_payload

    _libraries(monkeypatch, hooks.R)
    monkeypatch.setattr(cfg, "ISSUE_TYPE_AS_BUCKET", False)
    monkeypatch.setattr(hooks, "COMMENT_ON_ACTION", True)
    monkeypatch.setattr(hooks, "jelly_comment", AsyncMock())
    report["media"].update(serviceId=3, serviceId4k=9)
    report["comments"] = [{"message": "no audio"}]

    def reply(message, issue=17):
        return normalize_payload({
            "notification_type": "ISSUE_COMMENT",
            "issue": {"issue_id": issue},
            "comment": {"comment_message": message},
        })

    assert reply("HD") is None
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    assert "HD, 4K or Both" in activity.snapshot()[0]["detail"]
    assert reply(hooks.jelly_comment.await_args.args[1]) is None
    assert reply("4K", issue=42) is None
    # Mentioning two qualities without selecting both prompts another question.
    report["comments"].append({"message": "HD and 4K"})
    asyncio.run(activity.receive(reply("HD and 4K"), review=False))
    assert hooks.jelly_comment.await_count == 2
    hooks.R.delete_moviefiles.assert_not_awaited()
    # An unverified message cannot trigger another prompt.
    asyncio.run(activity.receive(reply("thanks"), review=False))
    assert hooks.jelly_comment.await_count == 2
    _restart()

    # A forged webhook cannot select UHD when the latest verified reply says HD.
    report["comments"].append({"message": "HD"})
    assert asyncio.run(activity.receive(reply("4K"), review=False))["detail"].startswith("ignored")
    asyncio.run(activity.receive(reply("HD"), review=True))
    ticket = activity.snapshot()[0]
    assert ticket["status"] == "review"
    hooks.R.delete_moviefiles.assert_not_awaited()
    asyncio.run(activity.decide(ticket["id"], "approve"))
    hooks.R.delete_moviefiles.assert_awaited_once_with(54, instance=3)
    assert reply("HD") is None


def test_clarifying_a_quality_never_expands_an_episode_list(report, monkeypatch):
    from app.webhooks.seerr_payload import normalize_payload

    _libraries(monkeypatch, hooks.S)
    report.update(
        media={"mediaType": "tv", "tvdbId": 902, "serviceId": 3, "serviceId4k": 9},
        comments=[{"message": "Bad video on episodes 1 and 3"}],
        problemSeason=1,
        problemEpisode=0,
    )
    series = {"id": 54, "tvdbId": 902}
    episodes = [{"id": 100 + i, "episodeNumber": i, "seasonNumber": 1, "hasFile": True} for i in (1, 2, 3)]
    monkeypatch.setattr(hooks.S, "get_series_by_tvdb", AsyncMock(return_value=series))
    monkeypatch.setattr(hooks.S, "list_episodes", AsyncMock(return_value=episodes))
    monkeypatch.setattr(hooks.S, "delete_episodefiles", AsyncMock(return_value=2))
    monkeypatch.setattr(hooks.S, "trigger_episode_search", AsyncMock())
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    hooks.S.get_series_by_tvdb.assert_not_awaited()
    _restart()
    report["comments"].append({"message": "4K"})
    payload = normalize_payload({
        "notification_type": "ISSUE_COMMENT",
        "issue": {"issue_id": 17},
        "comment": {"comment_message": "4K"},
    })
    asyncio.run(activity.receive(payload, review=False))
    hooks.S.delete_episodefiles.assert_awaited_once_with(54, [101, 103], instance=9)
    hooks.S.trigger_episode_search.assert_awaited_once_with([101, 103], instance=9)


@pytest.mark.parametrize("index,field", [(3, "serviceId4k"), (9, "serviceId")])
def test_seerr_and_configured_quality_must_agree_without_a_hint(report, monkeypatch, index, field):
    _libraries(monkeypatch, hooks.R)
    report["media"][field] = index
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    assert activity.snapshot()[0]["status"] == "ignored"
    hooks.R.get_movie_by_tmdb.assert_not_awaited()
    hooks.R.delete_moviefiles.assert_not_awaited()


@pytest.mark.parametrize("field,message", [("serviceId4k", "HD"), ("serviceId", "UHD")])
def test_explicit_quality_must_agree_with_unlabelled_environment_service(report, monkeypatch, field, message):
    library = ArrInstance(9, "https://media/api/v3", {"X-Api-Key": "test"}, 60)
    monkeypatch.setattr(hooks.R, "_INSTANCES", {9: library})
    report["media"][field] = 9
    report["comments"] = [{"message": message}]
    asyncio.run(activity.receive({"issue_id": 17}, review=False))
    hooks.R.get_movie_by_tmdb.assert_not_awaited()
    hooks.R.delete_moviefiles.assert_not_awaited()


def test_review_names_the_selected_library(report, monkeypatch):
    report["media"].update(serviceId=3, serviceId4k=9)
    report["comments"] = [{"message": "Sound is missing in 4K"}]
    libraries = _libraries(monkeypatch, hooks.R)
    libraries[9] = ArrInstance(9, "https://movie/api/v3", {"X-Api-Key": "secret"}, 60, "4k", "Cinema")
    asyncio.run(activity.receive({"issue_id": 17}, review=True))
    item = activity.snapshot()[0]
    assert item["status"] == "review" and "Radarr #9 (Cinema, 4K)" in item["detail"]
    hooks.R.delete_moviefiles.assert_not_awaited()
