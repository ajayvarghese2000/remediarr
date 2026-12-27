"""No real services or files. Only a missing-file search can run on recovery."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app.config import cfg
from app.services import radarr, sonarr
from app.services import search_journal as journal
from app.services.secrets import load_secret_files


@pytest.fixture
def directory(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "WEB_UI_DIR", tmp_path)
    monkeypatch.setattr(cfg, "WEB_UI_TOKEN", "local-mock-token")
    monkeypatch.setattr(radarr, "trigger_search_movie", AsyncMock())
    monkeypatch.setattr(sonarr, "trigger_episode_search", AsyncMock())
    return tmp_path


def test_search_accepted_clears_only_matching_targets(directory):
    library = sonarr.instances()[0]
    journal.prepare("sonarr", library, 14, [1, 2])
    journal.prepare("sonarr", library, 15, [5], season=3)
    journal.accepted(library, episodes=[1, 2, 3])
    assert [row["media"] for row in journal._read()] == [15]
    journal.accepted(library, season=(15, 1))
    assert [row["season"] for row in journal._read()] == [3]
    journal.accepted(library, season=(15, 3))
    assert journal._read() == []


@pytest.mark.parametrize("existing", [True, False])
def test_recover_movie_once(directory, monkeypatch, existing):
    client = AsyncMock()
    response = Mock()
    response.json.return_value = {"id": 18, "hasFile": existing}
    client.get.return_value = response
    monkeypatch.setattr(radarr, "_client_lazy", lambda: client)
    journal.prepare("radarr", radarr.instances()[0], 18)
    asyncio.run(journal.recover())
    asyncio.run(journal.recover())
    if existing:
        radarr.trigger_search_movie.assert_not_awaited()
    else:
        radarr.trigger_search_movie.assert_awaited_once_with(18, instance=0)


def test_recover_only_missing_episodes(directory, monkeypatch):
    monkeypatch.setattr(
        sonarr,
        "list_episodes",
        AsyncMock(
            return_value=[
                {"id": 1, "hasFile": True},
                {"id": 2, "hasFile": False},
                {"id": 3, "hasFile": False},
            ]
        ),
    )
    journal.prepare("sonarr", sonarr.instances()[0], 14, [1, 2])
    asyncio.run(journal.recover())
    sonarr.trigger_episode_search.assert_awaited_once_with([2], instance=0)


def test_unavailable_service_retains_intent(directory, monkeypatch):
    monkeypatch.setattr(sonarr, "list_episodes", AsyncMock(side_effect=OSError))
    journal.prepare("sonarr", sonarr.instances()[0], 14, [1])
    asyncio.run(journal.recover())
    assert len(journal._read()) == 1
    sonarr.trigger_episode_search.assert_not_awaited()


def test_secret_files_are_scoped(directory, monkeypatch):
    path = directory / "secret"
    path.write_text("test-key\n", encoding="utf-8")
    monkeypatch.setenv("SONARR_API_KEY_1", "old")
    monkeypatch.setenv("SONARR_API_KEY_1_FILE", str(path))
    monkeypatch.setenv("SONARR_URL_FILE", str(path))
    monkeypatch.setenv("SONARR_URL", "http://localhost:8989")
    load_secret_files()
    import os

    assert os.getenv("SONARR_API_KEY_1") == "test-key"
    assert os.getenv("SONARR_URL") == "http://localhost:8989"
