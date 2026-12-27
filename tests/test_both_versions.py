"""One Seerr ticket can cover two independent imports with the same local IDs."""

import asyncio
from unittest.mock import AsyncMock, call

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.config import cfg
from app.services.arr_instances import ArrInstance
from app.web import activity
from app.webhooks import episode_groups, handlers as hooks
from app.webhooks.router import router


@pytest.fixture
def issue(monkeypatch, tmp_path):
    for key, value in {
        "WEB_UI_DIR": tmp_path,
        "WEB_UI_ENABLED": True,
        "WEB_UI_REVIEW": False,
        "WEBHOOK_HEADER_NAME": "X-Hook",
        "WEBHOOK_HEADER_VALUE": "local-test",
        "WEBHOOK_SHARED_SECRET": None,
        "CONFIRM_REPLACEMENT_IMPORT": True,
        "ISSUE_TYPES": "1,2,3,4",
        "ISSUE_TYPE_AS_BUCKET": True,
        "SEARCH_ONLY": False,
        "BLOCKLIST_ON_REPLACE": True,
    }.items():
        monkeypatch.setattr(cfg, key, value)
    for manager in (hooks.R, hooks.S):
        monkeypatch.setattr(
            manager,
            "_INSTANCES",
            {
                0: ArrInstance(0, "https://hd/api/v3", {"X-Api-Key": "hd-key"}, 60, "standard", "Lounge"),
                6: ArrInstance(6, "https://uhd/api/v3", {"X-Api-Key": "uhd-key"}, 60, "4k", "Cinema"),
            },
        )
    for name in (
        "_PENDING_MOVIE_IMPORTS",
        "_PENDING_IMPORTS",
        "_EXTRA_IMPORTS",
        "_PENDING_INSTANCE_CLARIFICATION",
        "_COOLDOWN",
    ):
        monkeypatch.setattr(hooks, name, {})
    for field in ("COMMENT_ON_ACTION", "CLOSE_ISSUES"):
        monkeypatch.setattr(hooks, field, True)
    for function in ("jelly_comment", "jelly_close", "notify"):
        monkeypatch.setattr(hooks, function, AsyncMock(return_value=True))
    monkeypatch.setattr(activity, "_storage", None)
    monkeypatch.setattr(activity, "_rows", {})
    report = {
        "id": 58,
        "issueType": 1,
        "status": 1,
        "media": {"mediaType": "movie", "title": "Movie X", "tmdbId": 40, "serviceId": 0, "serviceId4k": 6},
        "comments": [{"id": 1, "message": "No video"}],
    }
    monkeypatch.setattr(hooks, "jelly_fetch_issue", AsyncMock(return_value=report))
    movie = {"id": 3, "tmdbId": 40, "title": "Movie X"}
    monkeypatch.setattr(hooks.R, "get_movie_by_tmdb", AsyncMock(return_value=movie))
    for method in ("blocklist_current_release", "delete_moviefiles", "trigger_search_movie"):
        monkeypatch.setattr(hooks.R, method, AsyncMock(return_value=1))
    activity.restore()
    return report


@pytest.fixture
def client(issue):
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, headers={"X-Hook": "local-test"}) as browser:
        yield browser


def _report(client, message=None):
    data = {"notification_type": "ISSUE_CREATED", "issue": {"issue_id": 58}}
    if message is not None:
        data.update(notification_type="ISSUE_COMMENT", comment={"comment_message": message})
    response = client.post("/webhook/jellyseerr", json=data)
    assert response.status_code == 200
    return response.json()["detail"]


def _answer(client, issue, message):
    issue["comments"].append({"id": len(issue["comments"]) + 1, "message": message})
    return _report(client, message)


def _movie_import(client, instance):
    payload = {"eventType": "Download", "movie": {"id": 3}}
    assert client.post(f"/webhook/radarr/{instance}", json=payload).status_code == 200


def _restart():
    hooks._PENDING_MOVIE_IMPORTS.clear()
    hooks._PENDING_IMPORTS.clear()
    hooks._EXTRA_IMPORTS.clear()
    activity.restore()


@pytest.mark.parametrize("headless", [True, False])
@pytest.mark.parametrize("first,second", [(0, 6), (6, 0)])
def test_both_replies_wait_for_distinct_imports(client, issue, monkeypatch, headless, first, second):
    monkeypatch.setattr(cfg, "WEB_UI_ENABLED", not headless)
    monkeypatch.setattr(cfg, "ISSUE_TYPE_AS_BUCKET", False)
    monkeypatch.setattr(hooks, "jelly_last_human_comment", AsyncMock(return_value="No video"))
    _report(client)
    prompt = hooks.jelly_comment.await_args.args[1]
    assert all(word in prompt for word in ("Movie X", "HD", "4K", "Both", "one word"))
    _answer(client, issue, "Both of them")
    assert hooks.R.trigger_search_movie.await_args_list == [call(3, instance=0), call(3, instance=6)]
    assert hooks.R.delete_moviefiles.await_count == hooks.R.blocklist_current_release.await_count == 2
    hooks.jelly_close.assert_not_awaited()
    if not headless:
        assert activity.snapshot()[0]["remaining"] == 2
    _movie_import(client, first)
    _movie_import(client, first)
    if not headless:
        _restart()
        row = activity.snapshot()[0]
        assert row["status"] == "waiting" and row["remaining"] == 1
        assert ("HD imported" if first == 0 else "4K imported") in row["detail"]
    hooks.jelly_close.assert_not_awaited()
    _movie_import(client, second)
    _movie_import(client, second)
    hooks.jelly_close.assert_awaited_once_with(58)
    assert not hooks.has_pending_imports()
    if not headless:
        assert activity.snapshot()[0]["status"] == "imported"
    assert hooks.R.trigger_search_movie.await_count == 2


@pytest.mark.parametrize(
    "reply,instance", [("its the 4k one thats broken", 6), ("The HD one has no audio", 0)]
)
def test_natural_replies_only_affect_one_copy(client, issue, reply, instance):
    _report(client)
    _answer(client, issue, reply)
    hooks.R.delete_moviefiles.assert_awaited_once_with(3, instance=instance)
    _movie_import(client, 6 - instance)
    hooks.jelly_close.assert_not_awaited()
    _movie_import(client, instance)
    hooks.jelly_close.assert_awaited_once_with(58)


@pytest.mark.parametrize("message", ["The one upstairs", "4K works but HD is broken", "No idea", "HD or 4K?"])
def test_unrecognised_reply_repeats_once_then_accepts_answer(client, issue, message):
    _report(client)
    _answer(client, issue, message)
    prompt = hooks.jelly_comment.await_args.args[1]
    assert all(word in prompt for word in ("couldn't tell", "HD", "4K", "Both"))
    _restart()
    _report(client, message)
    _report(client, prompt)
    assert hooks.jelly_comment.await_count == 2
    hooks.R.delete_moviefiles.assert_not_awaited()
    _answer(client, issue, message)
    assert hooks.jelly_comment.await_count == 3
    _answer(client, issue, "4K")
    hooks.R.delete_moviefiles.assert_awaited_once_with(3, instance=6)


def test_both_review_requires_approval_and_rechecks_both_servers(client, issue, monkeypatch):
    monkeypatch.setattr(cfg, "WEB_UI_REVIEW", True)
    _report(client)
    asyncio.run(activity.decide(activity.snapshot()[0]["id"], "approve"))
    _answer(client, issue, "I don't know which one")
    assert hooks.jelly_comment.await_count == 2
    _answer(client, issue, "Both")
    row = activity.snapshot()[0]
    assert row["status"] == "review" and all(
        word in row["detail"] for word in ("HD", "4K", "Cinema", "Lounge")
    )
    _restart()
    del hooks.R.instances()[6]
    with pytest.raises(HTTPException) as exc:
        asyncio.run(activity.decide(row["id"], "approve"))
    assert exc.value.status_code == 409
    hooks.R.delete_moviefiles.assert_not_awaited()


@pytest.mark.parametrize("search_only", [True, False])
def test_initial_both_with_no_wait_has_a_single_close(client, issue, monkeypatch, search_only):
    issue["comments"][0]["message"] = "Both versions are broken"
    monkeypatch.setattr(cfg, "CONFIRM_REPLACEMENT_IMPORT", False)
    monkeypatch.setattr(cfg, "SEARCH_ONLY", search_only)
    _report(client)
    assert hooks.R.trigger_search_movie.await_count == 2
    assert hooks.R.delete_moviefiles.await_count == (0 if search_only else 2)
    assert hooks.R.blocklist_current_release.await_count == (0 if search_only else 2)
    hooks.jelly_close.assert_awaited_once_with(58)
    assert hooks.jelly_comment.await_count == 1 and not hooks.has_pending_imports()


@pytest.mark.parametrize(
    "reason", ["missing", "disabled", "same-id", "same-server", "wrong-quality", "wrong-movie"]
)
def test_incomplete_pair_never_changes_the_first_copy(client, issue, reason, monkeypatch):
    issue["comments"][0]["message"] = "Both"
    if reason == "missing":
        issue["media"].pop("serviceId4k")
    if reason == "disabled":
        del hooks.R.instances()[6]
    if reason == "same-id":
        issue["media"]["serviceId4k"] = 0
    if reason == "same-server":
        hooks.R.instances()[6] = ArrInstance(6, "https://hd/api/v3", {"X-Api-Key": "k"}, 60, "4k")
    if reason == "wrong-quality":
        hooks.R.instances()[6] = ArrInstance(6, "https://uhd/api/v3", {"X-Api-Key": "k"}, 60, "standard")
    if reason == "wrong-movie":
        movies = [{"id": 3, "tmdbId": 40}, {"id": 3, "tmdbId": 999}]
        monkeypatch.setattr(hooks.R, "get_movie_by_tmdb", AsyncMock(side_effect=movies))
    _report(client)
    hooks.R.blocklist_current_release.assert_not_awaited()
    hooks.R.delete_moviefiles.assert_not_awaited()
    hooks.jelly_close.assert_not_awaited()


def test_second_search_failure_keeps_issue_open(client, issue, monkeypatch):
    issue["comments"][0]["message"] = "Both"
    monkeypatch.setattr(
        hooks.R, "trigger_search_movie", AsyncMock(side_effect=[None, RuntimeError("offline")])
    )
    with pytest.raises(RuntimeError):
        _report(client)
    assert not hooks.has_pending_imports()
    _movie_import(client, 0)
    hooks.jelly_close.assert_not_awaited()
    assert activity.snapshot()[0]["status"] == "failed"


def test_overlapping_single_and_both_reports_close_independently(client, issue):
    hooks._register_pending_movie_import(3, 42, "Other issue", 0)
    issue["comments"][0]["message"] = "Both"
    _report(client)
    hooks.R.trigger_search_movie.assert_awaited_once_with(3, instance=6)
    _movie_import(client, 0)
    hooks.jelly_close.assert_awaited_once_with(42)
    _movie_import(client, 6)
    assert hooks.jelly_close.await_args_list == [call(42), call(58)]


def test_season_reply_keeps_episode_subset_until_all_four_imports(client, issue, monkeypatch):
    issue.update(problemSeason=2, problemEpisode=0)
    issue["media"].update(mediaType="tv", tvdbId=777)
    issue["comments"][0]["message"] = "No video on episodes 1 and 3"
    episodes = [{"id": i, "seasonNumber": 2, "episodeNumber": i, "hasFile": True} for i in (1, 2, 3)]
    series = {"id": 33, "tvdbId": 777}
    monkeypatch.setattr(hooks.S, "get_series_by_tvdb", AsyncMock(return_value=series))
    monkeypatch.setattr(hooks.S, "list_episodes", AsyncMock(return_value=episodes))
    for name in ("blocklist_current_releases", "delete_episodefiles", "trigger_episode_search"):
        monkeypatch.setattr(hooks.S, name, AsyncMock(return_value=2))
    _report(client)
    _answer(client, issue, "No idea")
    _restart()
    _answer(client, issue, "Both versions are broken")
    assert hooks.S.delete_episodefiles.await_args_list == [call(33, [1, 3], instance=i) for i in (0, 6)]
    assert activity.snapshot()[0]["remaining"] == 4
    for index, (library, episode) in enumerate(((6, 3), (0, 3), (6, 1), (0, 1))):
        hooks.jelly_close.assert_not_awaited()
        event = {
            "eventType": "Download",
            "series": {"id": 33},
            "episodes": [{"seasonNumber": 2, "episodeNumber": episode}],
        }
        assert client.post(f"/webhook/sonarr/{library}", json=event).status_code == 200
        if index == 1:
            _restart()
    hooks.jelly_close.assert_awaited_once_with(58)
    assert activity.snapshot()[0]["status"] == "imported"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Episode 1, 4K broken", [1]),
        ("Episodes 1 and 3 4k are broken", [1, 3]),
        ("Episodes 1-2, 720p is broken", [1, 2]),
        ("Episode 4, 4 K is broken", [4]),
    ],
)
def test_resolutions_are_never_episode_numbers(text, expected):
    assert episode_groups.parse_episodes(text, season=1) == expected


def test_prompt_options_still_work_with_custom_aliases(client, issue, monkeypatch):
    monkeypatch.setattr(hooks, "QUALITY_STANDARD_KEYWORDS", {"normal"})
    monkeypatch.setattr(hooks, "QUALITY_4K_KEYWORDS", {"cinema"})
    _report(client)
    _answer(client, issue, "4K")
    hooks.R.delete_moviefiles.assert_awaited_once_with(3, instance=6)


def test_second_library_cooldown_prevents_a_partial_replacement(client, issue):
    with hooks.cooldown.guard("radarr", 6, [3]):
        pass
    issue["comments"][0]["message"] = "Both versions are broken"
    assert _report(client) == "ignored: recent replacement"
    hooks.R.blocklist_current_release.assert_not_awaited()
    hooks.R.delete_moviefiles.assert_not_awaited()
    hooks.R.trigger_search_movie.assert_not_awaited()
    hooks.jelly_close.assert_not_awaited()
    assert not hooks.has_pending_imports()
    assert "recently" in activity.snapshot()[0]["detail"]
