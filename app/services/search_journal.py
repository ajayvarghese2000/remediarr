"""Recover searches interrupted between file removal and command acceptance."""

import hashlib
import json
import time
from pathlib import Path

from app.config import cfg
from app.logging import log
from app.services.arr_instances import ArrInstance
from app.services.storage import save_json


def _path() -> Path:
    return cfg.WEB_UI_DIR / "pending-searches.json"


def _read() -> list[dict]:
    path = _path()
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _route(library: ArrInstance) -> str:
    # Instance numbers can be reused after an address change.
    return hashlib.sha256(library.base.encode()).hexdigest()


def prepare(
    service: str,
    library: ArrInstance,
    media_id: int,
    episodes: list[int] | None = None,
    *,
    season: int | None = None,
) -> None:
    """Record the search before deletion. A failed write must stop the caller."""
    if not cfg.WEB_UI_ENABLED:
        return

    records = _read()
    records.append(
        {
            "service": service,
            "route": _route(library),
            "instance": library.index,
            "media": media_id,
            "season": season,
            "episodes": sorted(set(episodes or [])),
            "created": time.time(),
        }
    )
    save_json(_path(), records)


def accepted(
    library: ArrInstance,
    *,
    movie: int | None = None,
    episodes: list[int] | None = None,
    season: tuple[int, int] | None = None,
) -> None:
    """Clear only searches covered by the accepted command."""
    if not cfg.WEB_UI_ENABLED or not _path().exists():
        return

    completed = set(episodes or [])
    route = _route(library)

    def covers(record: dict) -> bool:
        if record["route"] != route or record["instance"] != library.index:
            return False
        if record["service"] == "radarr":
            return movie == record["media"]
        if season == (record["media"], record.get("season")):
            return True

        requested = record["episodes"]
        return bool(requested) and completed.issuperset(requested)

    remaining = [record for record in _read() if not covers(record)]
    save_json(_path(), remaining)


async def _retry(record: dict) -> bool:
    """Retry missing files only. Keep the entry if the library cannot be verified."""
    # Both service modules import the journal.
    from app.services import radarr, sonarr

    is_movie = record["service"] == "radarr"
    service = radarr if is_movie else sonarr
    instance = record["instance"]
    library = service.instances().get(instance)
    if not library or record["route"] != _route(library):
        return False

    media_id = record["media"]
    if is_movie:
        response = await radarr._client_lazy().get(
            f"{library.base}/movie/{media_id}", headers=library.headers, timeout=5
        )
        response.raise_for_status()
        movie = response.json()
        if movie.get("id") == media_id and movie.get("hasFile") is False:
            await radarr.trigger_search_movie(media_id, instance=instance)
        return True

    # A season may have been partially imported before the restart.
    missing = []
    requested = set(record["episodes"])
    for episode in await sonarr.list_episodes(media_id, instance=instance):
        if episode.get("id") not in requested:
            continue
        if episode.get("hasFile") is False and not episode.get("episodeFileId"):
            missing.append(episode["id"])

    if missing:
        await sonarr.trigger_episode_search(missing, instance=instance)
    return True


async def recover() -> None:
    """Retry pending searches without replaying the original webhook."""
    if not cfg.WEB_UI_ENABLED or not _path().exists():
        return

    remaining = []
    max_age = cfg.WEB_UI_PENDING_DAYS * 86_400
    for record in _read():
        age = time.time() - record["created"]
        if not 0 <= age < max_age:
            continue

        try:
            if await _retry(record):
                continue
        except Exception as exc:
            log.warning("Missed search could not be recovered (%s)", type(exc).__name__)
        remaining.append(record)

    save_json(_path(), remaining)
