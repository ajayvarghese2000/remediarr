"""Exercise the Seerr to Sonarr path with all external calls replaced."""

import asyncio
from unittest.mock import AsyncMock, call

import pytest

from app.webhooks import handlers as H


@pytest.fixture(autouse=True)
def services(monkeypatch):
    for name in ("_PENDING_IMPORTS", "_PENDING_MOVIE_IMPORTS", "_EXTRA_IMPORTS", "_COOLDOWN"):
        monkeypatch.setattr(H, name, {})
    for name in ("CONFIRM_REPLACEMENT_IMPORT", "BLOCKLIST_ON_REPLACE", "ISSUE_TYPE_AS_BUCKET"):
        monkeypatch.setattr(H.cfg, name, True)
    monkeypatch.setattr(H.cfg, "SEARCH_ONLY", False)
    monkeypatch.setattr(H, "CLOSE_ISSUES", True)
    monkeypatch.setattr(H, "COMMENT_ON_ACTION", True)
    monkeypatch.setattr(H, "notify", AsyncMock())
    monkeypatch.setattr(H, "jelly_comment", AsyncMock())
    monkeypatch.setattr(H, "jelly_close", AsyncMock(return_value=True))
    monkeypatch.setattr(H.S, "get_series_by_tvdb", AsyncMock(return_value={"id": 9, "title": "Series"}))
    episodes = [
        {"seasonNumber": 1, "episodeNumber": n, "id": n + 100, "hasFile": n < 4} for n in (1, 2, 3, 4)
    ]
    episodes.append({"seasonNumber": 2, "episodeNumber": 1, "id": 201, "hasFile": True})
    monkeypatch.setattr(H.S, "list_episodes", AsyncMock(return_value=episodes))
    for name in (
        "blocklist_current_releases",
        "delete_episodefiles",
        "delete_all_episodefiles_for_season",
        "trigger_episode_search",
        "trigger_season_search",
    ):
        monkeypatch.setattr(H.S, name, AsyncMock())
    return episodes


def _report(number, message="", season=1, episode=0):
    issue = {
        "id": number,
        "issueType": 1,
        "comments": [{"message": message}],
        "problemSeason": season,
        "problemEpisode": episode,
        "media": {"mediaType": "tv", "tvdbId": 42, "serviceId": 2},
    }
    return asyncio.run(H.handle_jellyseerr({"issue": {"issue_id": number}}, verified_issue=issue))


def _import(*episodes):
    return asyncio.run(
        H.handle_sonarr_import(
            {
                "eventType": "Download",
                "series": {"id": 9},
                "episodes": [{"seasonNumber": 1, "episodeNumber": n} for n in episodes],
            },
            instance=2,
        )
    )


def test_season_waits_for_each_replaced_file_once():
    _report(51)
    H.S.trigger_season_search.assert_awaited_once_with(9, 1, instance=2)
    H.S.blocklist_current_releases.assert_awaited_once_with(9, [101, 102, 103], instance=2)
    H.S.delete_episodefiles.assert_awaited_once_with(9, [101, 102, 103], instance=2)
    assert set(H.pending_imports("sonarr", 2)) == {(9, 1, n) for n in (1, 2, 3)}
    _import(3, 1, 1)
    _import(3)
    H.jelly_close.assert_not_awaited()
    assert set(H.pending_imports("sonarr", 2)) == {(9, 1, 2)}
    _import(2)
    _import(2)
    H.jelly_close.assert_awaited_once_with(51)
    assert not H.pending_imports("sonarr", 2)


def test_overlapping_single_group_and_season_do_not_repeat_work(services):
    _report(41, "episodes 1 and 2")
    _report(42, episode=2)
    services[0]["hasFile"] = services[1]["hasFile"] = False
    _report(43)
    assert H.S.trigger_episode_search.await_args_list == [
        call([101, 102], instance=2),
        call([103], instance=2),
    ]
    assert H.S.delete_episodefiles.await_count == 2
    H.S.trigger_season_search.assert_not_awaited()
    _import(2)
    H.jelly_close.assert_awaited_once_with(42)
    _import(3, 1)
    assert H.jelly_close.await_args_list == [call(42), call(41), call(43)]


def test_failed_group_search_releases_only_its_own_keys(monkeypatch):
    _report(51, episode=1)
    monkeypatch.setattr(H.S.trigger_episode_search, "side_effect", RuntimeError("Sonarr unavailable"))
    with pytest.raises(RuntimeError):
        _report(52, "bad video S01E01, S01E02")
    assert H.pending_imports("sonarr", 2) == {(9, 1, 1): {"issue_ids": {51}, "title": "Series"}}
    H.jelly_close.assert_not_awaited()


def test_unavailable_or_shared_file_targets_are_left_open(services):
    services[0]["episodeFileId"] = services[1]["episodeFileId"] = 71
    for issue, text in [(21, "episode 1"), (22, "episodes 1, 2, 9"), (23, "S02E01")]:
        assert _report(issue, text)["detail"].startswith("ignored")
    H.S.delete_episodefiles.assert_not_awaited()
    H.S.blocklist_current_releases.assert_not_awaited()
    H.jelly_close.assert_not_awaited()


@pytest.mark.parametrize("message,episode", [("", 0), ("episodes 1-3", 0), ("", 1)])
def test_search_only_skips_delete_and_blocklist(message, episode, monkeypatch):
    monkeypatch.setattr(H.cfg, "SEARCH_ONLY", True)
    _report(13, message, episode=episode)
    H.S.blocklist_current_releases.assert_not_awaited()
    H.S.delete_episodefiles.assert_not_awaited()
    H.S.delete_all_episodefiles_for_season.assert_not_awaited()
    assert H.S.trigger_season_search.await_count + H.S.trigger_episode_search.await_count == 1
    assert not H.pending_imports("sonarr", 2)
    assert "search" in H.jelly_comment.await_args.args[1]


def test_search_only_movie_bypasses_subtitle_deletion(monkeypatch):
    monkeypatch.setattr(H.cfg, "SEARCH_ONLY", True)
    monkeypatch.setattr(H.R, "get_movie_by_tmdb", AsyncMock(return_value={"id": 33}))
    monkeypatch.setattr(H.R, "trigger_search_movie", AsyncMock())
    for obj, name in (
        (H.R, "blocklist_current_release"),
        (H.R, "delete_moviefiles"),
        (H, "_handle_subtitle_with_bazarr"),
    ):
        monkeypatch.setattr(obj, name, AsyncMock(side_effect=AssertionError("modification attempted")))
    issue = {"issueType": 3, "media": {"mediaType": "movie", "tmdbId": 11}}
    asyncio.run(H.handle_jellyseerr({"issue": {"issue_id": 88}}, verified_issue=issue))
    H.R.trigger_search_movie.assert_awaited_once_with(33, instance=0)
    assert not H._PENDING_MOVIE_IMPORTS


def test_whole_show_never_triggers_ui_deletion(monkeypatch):
    monkeypatch.setattr(H.cfg, "CONFIRM_REPLACEMENT_IMPORT", False)
    monkeypatch.setattr(H.cfg, "WEB_UI_ENABLED", True)
    assert _report(8, season=0)["detail"].startswith("ignored")
    H.S.delete_all_episodefiles_for_season.assert_not_awaited()
    H.S.trigger_season_search.assert_not_awaited()
    H.jelly_close.assert_not_awaited()


def test_confirmation_disabled_preserves_immediate_close(monkeypatch):
    monkeypatch.setattr(H.cfg, "CONFIRM_REPLACEMENT_IMPORT", False)
    _report(19)
    H.S.delete_all_episodefiles_for_season.assert_awaited_once_with(9, 1, instance=2)
    H.S.trigger_season_search.assert_awaited_once_with(9, 1, instance=2)
    H.jelly_close.assert_awaited_once_with(19)
    assert not H.pending_imports("sonarr", 2)


def test_standalone_type_filter_uses_verified_seerr_type(monkeypatch):
    monkeypatch.setattr(H.cfg, "ISSUE_TYPES", "2, 3")
    monkeypatch.setattr(H, "jelly_fetch_issue", AsyncMock(return_value={"issueType": 1}))
    monkeypatch.setattr(H, "jelly_last_human_comment", AsyncMock(return_value="no audio"))
    result = asyncio.run(H.handle_jellyseerr({"issue": {"issue_id": 777, "issue_type": "audio"}}))
    assert "disabled" in result["detail"]
    H.jelly_last_human_comment.assert_not_awaited()
    H.jelly_close.assert_not_awaited()


def test_nonmatching_keywords_remain_opt_in(monkeypatch):
    monkeypatch.setattr(H.cfg, "ISSUE_TYPE_AS_BUCKET", False)
    result = _report(1, "fake or bad quality")
    assert result["detail"].startswith("ignored")
    H.S.get_series_by_tvdb.assert_not_awaited()


def test_subtitle_group_uses_bazarr_without_waiting_for_video(monkeypatch):
    monkeypatch.setattr(H, "_handle_subtitle_with_bazarr", AsyncMock(return_value=True))
    series = {"id": 9, "title": "Series", "tvdbId": 12}
    asyncio.run(H._handle_tv_season(11, series, 1, "subtitle"))
    H.jelly_close.assert_awaited_once_with(11)
    H.S.delete_episodefiles.assert_not_awaited()
    assert not H.pending_imports("sonarr", 2)


def test_overlapping_recent_replacement_keeps_a_new_group_open():
    _report(71, episode=2)
    _import(2)
    assert _report(72, "episodes 1 and 2")["detail"] == "ignored: recent replacement"
    assert not H.has_pending_imports()
    H.S.delete_episodefiles.assert_awaited_once_with(9, [102], instance=2)
    H.jelly_close.assert_awaited_once_with(71)
