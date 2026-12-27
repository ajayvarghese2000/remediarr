"""Restore pending imports without replaying a download or a file operation."""

import asyncio
import hashlib
import json
import time
from datetime import datetime

from app.config import cfg
from app.services import radarr, sonarr
from app.web.policy import TITLE_LENGTH, redact
from app.webhooks import handlers as hooks


def _store(row: dict) -> dict:
    return hooks._PENDING_MOVIE_IMPORTS if row["media"] == "movie" else hooks._PENDING_IMPORTS


def _route(row: dict) -> str | None:
    # Different instances can assign the same ID to unrelated files.
    services = radarr if row["media"] == "movie" else sonarr
    if set(services.instances()) != {0}:
        return None
    urls = [cfg.SEERR_URL, cfg.RADARR_URL if services is radarr else cfg.SONARR_URL]
    return hashlib.sha256(json.dumps(urls).encode()).hexdigest()


def capture(row: dict, issue: dict) -> bool:
    """Save the remaining import keys after each partial import."""
    keys = []
    title = ""
    for key, entry in _store(row).items():
        if row["issue"] not in entry["issue_ids"]:
            continue
        if not keys:
            title = entry["title"]
        keys.append([key] if isinstance(key, int) else list(key))

    if not keys:
        row.pop("_pending", None)
        return False

    # Keep the original search time when part of a season has arrived.
    if "_pending" not in row:
        media_id = "tmdbId" if row["media"] == "movie" else "tvdbId"
        row["_pending"] = {
            "target": int(issue["media"][media_id]),
            "route": _route(row),
            "since": time.time(),
            "title": redact(title, TITLE_LENGTH),
        }

    row["_pending"]["keys"] = keys
    return True


def expired(row: dict) -> bool:
    age = time.time() - row["_pending"]["since"]
    return age < 0 or age >= cfg.WEB_UI_PENDING_DAYS * 86400


def discard(row: dict) -> None:
    """Remove this issue from each shared import."""
    store = _store(row)
    for key, entry in list(store.items()):
        entry["issue_ids"].discard(row["issue"])
        if not entry["issue_ids"]:
            del store[key]
    row.pop("_pending", None)


def rearm(row: dict) -> bool:
    pending = row.get("_pending") or {}
    if not pending.get("route") or pending["route"] != _route(row) or expired(row):
        return False
    keys = pending.get("keys")
    width = 1 if row["media"] == "movie" else 3
    if not keys or any(len(key) != width or not all(type(i) is int for i in key) for key in keys):
        return False
    store = _store(row)
    for parts in keys:
        key = parts[0] if width == 1 else tuple(parts)
        record = store.setdefault(key, {"issue_ids": set(), "title": pending["title"]})
        record["issue_ids"].add(row["issue"])
    return True


def _fresh(event: dict, since: float) -> bool:
    if event.get("eventType") != "downloadFolderImported":
        return False
    try:
        when = datetime.fromisoformat(event["date"])
        return when.tzinfo is not None and since < when.timestamp() <= time.time()
    except (KeyError, ValueError, TypeError, OverflowError):
        return False


async def _matches(row: dict) -> set[tuple[int, ...]]:
    """Match new import events to files still in the library."""
    pending = row["_pending"]
    if not pending.get("route") or pending["route"] != _route(row):
        return set()

    target = pending["target"]
    wanted = {tuple(key) for key in pending["keys"]}
    if row["media"] == "movie":
        movie = await radarr.get_movie_by_tmdb(target)
        if not movie or movie.get("tmdbId") != target or not movie.get("hasFile"):
            return set()
        movie_id = movie.get("id")
        if (movie_id,) not in wanted:
            return set()

        history = await radarr._history_for_movie(movie_id)
        for event in history:
            if event.get("movieId") == movie_id and _fresh(event, pending["since"]):
                return {(movie_id,)}
        return set()

    series = await sonarr.get_series_by_tvdb(target)
    if not series or series.get("tvdbId") != target:
        return set()

    series_id = series.get("id")
    if not series_id or any(key[0] != series_id for key in wanted):
        return set()

    history = await sonarr._history_for_series(series_id)
    imported = {
        event["episodeId"]
        for event in history
        if event.get("seriesId") == series_id and event.get("episodeId") and _fresh(event, pending["since"])
    }

    if not imported:
        return set()

    matches = set()
    for episode in await sonarr.list_episodes(series_id):
        if episode.get("hasFile") and episode.get("id") in imported:
            matches.add((series_id, episode["seasonNumber"], episode["episodeNumber"]))
    return matches & wanted


async def find(rows: list[dict]) -> tuple[list[tuple[str, dict]], int]:
    """Build import notifications for files confirmed across all linked reports."""
    limit = asyncio.Semaphore(4)

    async def check(row: dict) -> set[tuple[int, ...]]:
        async with asyncio.timeout(10), limit:
            return await _matches(row)

    results = await asyncio.gather(*(check(row) for row in rows), return_exceptions=True)
    found = set()
    blocked = set()
    errors = 0

    for row, matches in zip(rows, results):
        if isinstance(matches, BaseException):
            errors += 1
            matches = set()

        # A single notification closes every report linked to the file.
        wanted = {tuple(key) for key in row["_pending"]["keys"]}
        found.update(matches)
        blocked.update(wanted - matches)

    events = []
    series = {}
    for key in sorted(found - blocked):
        if len(key) == 1:
            events.append(("radarr", {"eventType": "Download", "movie": {"id": key[0]}}))
        else:
            series_id, season, episode = key
            series.setdefault(series_id, []).append({"seasonNumber": season, "episodeNumber": episode})

    for series_id, episodes in series.items():
        events.append(
            ("sonarr", {"eventType": "Download", "series": {"id": series_id}, "episodes": episodes})
        )
    return events, errors
