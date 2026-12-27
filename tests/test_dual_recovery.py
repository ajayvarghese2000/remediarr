"""Import tracking for an issue that covers two separate libraries."""

import asyncio
import hashlib
import json
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, call

import pytest

from app.config import cfg
from app.services import radarr, sonarr
from app.services.arr_instances import ArrInstance
from app.web import recovery
from app.webhooks import handlers


@pytest.fixture
def libraries(monkeypatch):
    servers = {
        0: ArrInstance(0, "http://hd/api/v3", {"X-Api-Key": "hd-test-key"}, 60, "standard"),
        6: ArrInstance(6, "http://uhd/api/v3", {"X-Api-Key": "uhd-test-key"}, 60, "4k"),
    }
    for service in (radarr, sonarr):
        monkeypatch.setattr(service, "_INSTANCES", servers.copy())
    for name in ("_PENDING_MOVIE_IMPORTS", "_PENDING_IMPORTS", "_EXTRA_IMPORTS"):
        monkeypatch.setattr(handlers, name, {})
    monkeypatch.setattr(cfg, "RADARR_URL", "http://hd")
    monkeypatch.setattr(cfg, "SONARR_URL", "http://hd")
    monkeypatch.setattr(cfg, "SEERR_URL", "http://seerr")
    return servers


def _start(media="movie"):
    row = {"issue": 42, "media": media, "_instance": None, "_instances": [0, 6], "_reply": True}
    issue = {"media": {"tmdbId": 123, "tvdbId": 987}}
    for instance in row["_instances"]:
        if media == "movie":
            handlers._register_pending_movie_import(8, 42, "Movie X", instance)
        else:
            for episode in (2, 5):
                handlers._register_pending_import(8, 1, episode, 42, "Show X", instance)
    assert recovery.capture(row, issue)
    return row


def _restart(row):
    # Only public fields and the pending record survive dashboard restoration.
    saved = json.dumps({name: row[name] for name in ("issue", "media", "_pending")})
    assert "test-key" not in saved
    recovery.discard(row)
    return json.loads(saved)


@pytest.mark.parametrize("first,remaining", [(0, 6), (6, 0)])
def test_partial_confirmation_uses_original_selection_and_search_time(libraries, first, remaining):
    row = _start()
    since = row["_pending"]["since"]
    assert len(row["_pending"]["keys"]) == 2
    handlers.pending_imports("radarr", first).pop(8)
    assert recovery.capture(row, None)
    row = _restart(row)
    assert recovery.rearm(row)
    assert recovery.selected_instances(row) == [0, 6]
    assert recovery.waiting_instances(row) == [remaining]
    assert row["_pending"]["since"] == since
    assert row["_pending"]["reply"] is True
    assert not handlers.pending_imports("radarr", first)
    assert handlers.pending_imports("radarr", remaining)[8]["issue_ids"] == {42}
    handlers.pending_imports("radarr", remaining).pop(8)
    assert not recovery.capture(row, None)
    assert "_pending" not in row


def test_partial_episode_groups_and_shared_registrations(libraries):
    row = _start("tv")
    handlers.pending_imports("sonarr", 6).pop((8, 1, 2))
    handlers._register_pending_import(8, 1, 5, 99, "Show X", 0)
    assert recovery.capture(row, None)
    assert len(row["_pending"]["keys"]) == 3
    row = _restart(row)
    assert recovery.rearm(row)
    hd = handlers.pending_imports("sonarr", 0)
    uhd = handlers.pending_imports("sonarr", 6)
    assert set(hd) == {(8, 1, 2), (8, 1, 5)}
    assert set(uhd) == {(8, 1, 5)}
    assert hd[(8, 1, 5)]["issue_ids"] == {42, 99}
    recovery.discard(row)
    assert not uhd and set(hd) == {(8, 1, 5)}
    assert hd[(8, 1, 5)]["issue_ids"] == {99}


def test_changed_confirmed_library_invalidates_remaining_import(libraries):
    row = _start()
    handlers.pending_imports("radarr", 0).pop(8)
    assert recovery.capture(row, None)
    row = _restart(row)
    radarr.instances()[0] = ArrInstance(0, "http://other/api/v3", {"X-Api-Key": "key"}, 60)
    assert not recovery.rearm(row)
    assert not handlers.has_pending_imports()


def test_malformed_second_route_never_restores_first(libraries):
    row = _restart(_start())
    row["_pending"]["keys"][-1][0] = 3
    assert not recovery.rearm(row)
    assert not handlers.has_pending_imports()


def test_partial_launch_cannot_close_both_on_one_import(libraries):
    row = {"issue": 42, "media": "movie", "_instance": None, "_instances": [0, 6]}
    handlers._register_pending_movie_import(8, 42, "Movie X", 0)
    assert not recovery.capture(row, {"media": {"tmdbId": 123}})
    assert not handlers.has_pending_imports()


@pytest.mark.parametrize("legacy", [True, False])
def test_previous_single_library_formats_still_resume(libraries, legacy):
    if legacy:
        radarr.instances().pop(6)
        route = [cfg.SEERR_URL, cfg.RADARR_URL]
    else:
        route = [cfg.SEERR_URL, "radarr", 6, libraries[6].base]
    pending = {
        "route": hashlib.sha256(json.dumps(route).encode()).hexdigest(),
        "keys": [[8]],
        "since": time.time(),
        "target": 123,
        "title": "Movie X",
    }
    if not legacy:
        pending["instance"] = 6
    row = {"issue": 42, "media": "movie", "_pending": pending}
    assert recovery.rearm(row)
    assert recovery.capture(row, None)
    assert recovery.waiting_instances(row) == [0 if legacy else 6]
    assert recovery.rearm(_restart(row))


def test_reconciliation_checks_each_library_until_its_own_confirmation(libraries, monkeypatch):
    row = _start()
    row["_pending"]["since"] -= 5
    movie = AsyncMock(return_value={"id": 8, "tmdbId": 123, "hasFile": True})
    event = {
        "eventType": "downloadFolderImported",
        "movieId": 8,
        "date": datetime.now(timezone.utc).isoformat(),
    }
    history = AsyncMock(side_effect=[[], [event], [event]])
    monkeypatch.setattr(radarr, "get_movie_by_tmdb", movie)
    monkeypatch.setattr(radarr, "_history_for_movie", history)
    payload = {"eventType": "Download", "movie": {"id": 8}}
    assert asyncio.run(recovery.find([row])) == ([("radarr", 6, payload)], 0)
    handlers.pending_imports("radarr", 6).pop(8)
    assert recovery.capture(row, None)
    row = _restart(row)
    assert recovery.rearm(row)
    assert asyncio.run(recovery.find([row])) == ([("radarr", 0, payload)], 0)
    assert history.await_args_list == [call(8, instance=0), call(8, instance=6), call(8, instance=0)]


def test_episode_history_failure_does_not_block_the_other_library(libraries, monkeypatch):
    row = _start("tv")
    row["_pending"]["since"] -= 5
    series = {"id": 8, "tvdbId": 987}
    event = {
        "eventType": "downloadFolderImported",
        "seriesId": 8,
        "episodeId": 10,
        "date": datetime.now(timezone.utc).isoformat(),
    }
    episodes = [{"id": 10, "seasonNumber": 1, "episodeNumber": 5, "hasFile": True}]
    monkeypatch.setattr(sonarr, "get_series_by_tvdb", AsyncMock(return_value=series))
    monkeypatch.setattr(sonarr, "_history_for_series", AsyncMock(side_effect=[TimeoutError(), [event]]))
    monkeypatch.setattr(sonarr, "list_episodes", AsyncMock(return_value=episodes))
    payload = {
        "eventType": "Download",
        "series": {"id": 8},
        "episodes": [{"seasonNumber": 1, "episodeNumber": 5}],
    }
    assert asyncio.run(recovery.find([row])) == ([("sonarr", 6, payload)], 1)
    sonarr.list_episodes.assert_awaited_once_with(8, instance=6)
