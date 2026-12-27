"""Separate Seerr reports can refer to the same file in one library."""

import asyncio
from unittest.mock import AsyncMock, call

import pytest

from app.services.arr_instances import ArrInstance
from app.webhooks import handlers as H


@pytest.fixture(autouse=True)
def services(monkeypatch):
    for name in (
        "_PENDING_IMPORTS",
        "_PENDING_MOVIE_IMPORTS",
        "_EXTRA_IMPORTS",
        "_COOLDOWN",
        "_PENDING_INSTANCE_CLARIFICATION",
    ):
        monkeypatch.setattr(H, name, {})
    monkeypatch.setattr(H.cfg, "REMEDIARR_MEDIA_COOLDOWN_SEC", 1800)
    for name in ("MANUAL_OTHER", "SEARCH_ONLY", "CONFIRM_REPLACEMENT_IMPORT"):
        monkeypatch.setattr(H.cfg, name, False)
    for name in ("ISSUE_TYPE_AS_BUCKET", "BLOCKLIST_ON_REPLACE"):
        monkeypatch.setattr(H.cfg, name, True)
    monkeypatch.setattr(H, "CLOSE_ISSUES", True)
    monkeypatch.setattr(H, "COMMENT_ON_ACTION", True)
    for name in ("jelly_comment", "jelly_close", "notify"):
        monkeypatch.setattr(H, name, AsyncMock(return_value=True))

    libraries = {
        0: ArrInstance(0, "https://hd/api/v3", {"X-Api-Key": "x"}, 60, "standard"),
        2: ArrInstance(2, "https://uhd/api/v3", {"X-Api-Key": "y"}, 60, "4k"),
    }
    monkeypatch.setattr(H.R, "_INSTANCES", libraries)
    monkeypatch.setattr(H.R, "get_movie_by_tmdb", AsyncMock(return_value={"id": 3, "title": "Movie"}))
    for name in ("blocklist_current_release", "delete_moviefiles", "trigger_search_movie"):
        monkeypatch.setattr(H.R, name, AsyncMock(return_value=1))

    monkeypatch.setattr(H.S, "get_series_by_tvdb", AsyncMock(return_value={"id": 9, "title": "Series"}))
    rows = [{"id": 100 + n, "seasonNumber": 1, "episodeNumber": n, "hasFile": True} for n in (1, 2)]
    monkeypatch.setattr(H.S, "list_episodes", AsyncMock(return_value=rows))
    for name in ("blocklist_current_releases", "delete_episodefiles", "trigger_episode_search"):
        monkeypatch.setattr(H.S, name, AsyncMock(return_value=1))


def _report(number, *, instance=0, episode=None, issue_type=1):
    issue = {"id": number, "issueType": issue_type, "status": 1}
    if episode is None:
        issue["media"] = {"mediaType": "movie", "tmdbId": 42}
    else:
        issue["media"] = {"mediaType": "tv", "tvdbId": 55}
        issue.update(problemSeason=1, problemEpisode=episode)
    issue["media"]["serviceId4k" if instance else "serviceId"] = instance
    result = asyncio.run(H.handle_jellyseerr({"issue": {"issue_id": number}}, verified_issue=issue))
    return result["detail"]


def test_same_movie_id_in_another_library_can_still_be_replaced():
    _report(11)
    assert _report(12, issue_type=2) == "ignored: recent replacement"
    _report(13, instance=2)
    expected = [call(3, instance=0), call(3, instance=2)]
    assert H.R.blocklist_current_release.await_args_list == expected
    assert H.R.delete_moviefiles.await_args_list == expected
    assert H.R.trigger_search_movie.await_args_list == expected
    assert H.jelly_close.await_args_list == [call(11), call(13)]


def test_cooldown_only_applies_to_the_reported_episode():
    _report(11, episode=1)
    assert _report(12, episode=1) == "ignored: recent replacement"
    _report(13, episode=2)
    expected = [call(9, [101], instance=0), call(9, [102], instance=0)]
    assert H.S.blocklist_current_releases.await_args_list == expected
    assert H.S.delete_episodefiles.await_args_list == expected
    assert H.S.trigger_episode_search.await_args_list == [call([101], instance=0), call([102], instance=0)]
    assert H.jelly_close.await_args_list == [call(11), call(13)]


def test_pending_reports_share_the_import_then_cooldown_applies(monkeypatch):
    monkeypatch.setattr(H.cfg, "CONFIRM_REPLACEMENT_IMPORT", True)
    _report(11)
    _report(12)
    H.jelly_close.assert_not_awaited()
    asyncio.run(H.handle_radarr_import({"eventType": "Download", "movie": {"id": 3}}))
    assert _report(13) == "ignored: recent replacement"
    assert H.jelly_close.await_args_list == [call(11), call(12)]
    H.R.delete_moviefiles.assert_awaited_once()
    H.R.trigger_search_movie.assert_awaited_once()
    assert not H.has_pending_imports()


def test_zero_disables_media_cooldown(monkeypatch):
    monkeypatch.setattr(H.cfg, "REMEDIARR_MEDIA_COOLDOWN_SEC", 0)
    _report(11)
    _report(12)
    assert H.R.trigger_search_movie.await_count == 2
    assert H.jelly_close.await_args_list == [call(11), call(12)]


def test_cooldown_expires_from_the_original_search(monkeypatch):
    now = 100
    monkeypatch.setattr(H.cooldown, "monotonic", lambda: now)
    _report(11)
    now += 1799
    assert _report(12) == "ignored: recent replacement"
    now += 1
    _report(13)
    assert H.R.trigger_search_movie.await_count == 2
    assert H.jelly_close.await_args_list == [call(11), call(13)]


def test_failed_search_does_not_start_cooldown(monkeypatch):
    search = AsyncMock(side_effect=[RuntimeError("Radarr unavailable"), None])
    monkeypatch.setattr(H.R, "trigger_search_movie", search)
    with pytest.raises(RuntimeError, match="Radarr unavailable"):
        _report(11)
    _report(12)
    assert H.R.trigger_search_movie.await_count == 2
    H.jelly_close.assert_awaited_once_with(12)


def test_other_search_does_not_block_a_later_replacement():
    _report(11, issue_type=4)
    H.R.delete_moviefiles.assert_not_awaited()
    H.R.blocklist_current_release.assert_not_awaited()
    _report(12)
    H.R.delete_moviefiles.assert_awaited_once_with(3, instance=0)
    assert H.R.trigger_search_movie.await_count == 2
    assert H.jelly_close.await_args_list == [call(11), call(12)]


@pytest.mark.parametrize("episode", [None, 1])
def test_manual_other_leaves_the_issue_open(monkeypatch, episode):
    monkeypatch.setattr(H.cfg, "MANUAL_OTHER", True)
    assert _report(11, episode=episode, issue_type=4) == "ignored: manual investigation"
    H.R.trigger_search_movie.assert_not_awaited()
    H.S.trigger_episode_search.assert_not_awaited()
    H.R.delete_moviefiles.assert_not_awaited()
    H.S.delete_episodefiles.assert_not_awaited()
    H.jelly_close.assert_not_awaited()
    H.jelly_comment.assert_awaited_once()
    assert H.jelly_comment.await_args.args[0] == 11
    assert "manual" in H.jelly_comment.await_args.args[1].lower()
    H.notify.assert_awaited_once()
    assert "manual" in H.notify.await_args.args[1].lower()


def test_manual_other_keeps_search_only_enabled_for_video(monkeypatch):
    monkeypatch.setattr(H.cfg, "MANUAL_OTHER", True)
    monkeypatch.setattr(H.cfg, "SEARCH_ONLY", True)
    _report(11)
    H.R.trigger_search_movie.assert_awaited_once_with(3, instance=0)
    H.R.blocklist_current_release.assert_not_awaited()
    H.R.delete_moviefiles.assert_not_awaited()
    H.jelly_close.assert_awaited_once_with(11)
