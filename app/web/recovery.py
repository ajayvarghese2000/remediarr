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


def _service(row: dict) -> str:
    return "radarr" if row["media"] == "movie" else "sonarr"


def selected_instances(row: dict) -> list[int]:
    """Keep the original HD and 4K selection after either import completes."""
    pending = row.get("_pending")
    if pending:
        return pending.get("instances", [pending.get("instance", 0)])
    if row.get("_instances"):
        return list(row["_instances"])
    return [row["_instance"]] if row.get("_instance") is not None else []


def _group_keys(row: dict) -> dict[int, set[tuple[int, ...]]]:
    """Group pending keys by library. Older single-library records have no ID prefix."""
    pending = row["_pending"]
    if "instances" not in pending:
        return {pending.get("instance", 0): {tuple(key) for key in pending["keys"]}}
    groups = {}
    for instance, *key in pending["keys"]:
        groups.setdefault(instance, set()).add(tuple(key))
    return groups


def waiting_instances(row: dict) -> list[int]:
    """Return only libraries still awaiting one or more files."""
    return list(_group_keys(row)) if row.get("_pending") else []


def _route(row: dict, instance: int, *, legacy: bool = False) -> str | None:
    """Bind each pending record to the Seerr installation and the selected library."""
    instances = hooks.configured_instances(_service(row))
    if type(instance) is not int or instance not in instances:
        return None
    primary = cfg.RADARR_URL if row["media"] == "movie" else cfg.SONARR_URL
    if legacy:
        # Older records could only be restored on a single primary server.
        if set(instances) != {0}:
            return None
        route = [cfg.SEERR_URL, primary]
    else:
        route = [cfg.SEERR_URL, _service(row), instance, instances[instance].base]
        if instance == 0:
            route.append(primary)
    return hashlib.sha256(json.dumps(route).encode()).hexdigest()


def _selection_route(row: dict, instances: list[int]) -> str | None:
    # A server remap must also invalidate a copy that imported before a restart.
    libraries = hooks.configured_instances(_service(row))
    routes = [cfg.SEERR_URL, _service(row)]
    for instance in instances:
        library = libraries.get(instance)
        if not library:
            return None
        routes.append((instance, library.base, getattr(library, "quality", None)))
    if 0 in instances:
        routes.append(cfg.RADARR_URL if row["media"] == "movie" else cfg.SONARR_URL)
    return hashlib.sha256(json.dumps(routes).encode()).hexdigest()


def route_matches(row: dict) -> bool:
    pending = row.get("_pending") or {}
    if not pending.get("route"):
        return False
    if "instances" in pending:
        instances = pending["instances"]
        if not isinstance(instances, list) or not instances or any(type(i) is not int for i in instances):
            return False
        if len(set(instances)) != len(instances):
            return False
        return pending["route"] == _selection_route(row, instances)
    return pending["route"] == _route(row, pending.get("instance", 0), legacy="instance" not in pending)


def capture(row: dict, issue: dict | None) -> bool:
    """Save remaining imports without resetting the search time or original selection."""
    instances = selected_instances(row)
    keys = []
    title = ""
    for instance in instances:
        store = hooks.pending_imports(_service(row), instance)
        for key, entry in store.items():
            if row["issue"] not in entry["issue_ids"]:
                continue
            if not keys:
                title = entry["title"]
            parts = [key] if isinstance(key, int) else list(key)
            keys.append([instance, *parts])

    if not keys:
        row.pop("_pending", None)
        return False

    if "_pending" not in row:
        # A failed launch on one library must not let the other close the issue.
        if issue is None or {key[0] for key in keys} != set(instances):
            discard(row)
            return False
        media_id = "tmdbId" if row["media"] == "movie" else "tvdbId"
        row["_pending"] = {
            "target": int(issue["media"][media_id]),
            "instances": instances,
            "reply": bool(row.get("_reply")),
            "route": _selection_route(row, instances),
            "since": time.time(),
            "title": redact(title, TITLE_LENGTH),
        }

    pending = row["_pending"]
    pending["keys"] = keys if "instances" in pending else [key[1:] for key in keys]
    return True


def expired(row: dict) -> bool:
    age = time.time() - row["_pending"]["since"]
    return age < 0 or age >= cfg.WEB_UI_PENDING_DAYS * 86400


def discard(row: dict) -> None:
    """Remove this issue from all of its libraries and preserve shared reports."""
    for instance in selected_instances(row):
        store = hooks.pending_imports(_service(row), instance)
        for key, entry in list(store.items()):
            entry["issue_ids"].discard(row["issue"])
            if not entry["issue_ids"]:
                del store[key]
    row.pop("_pending", None)


def rearm(row: dict) -> bool:
    pending = row.get("_pending") or {}
    if not route_matches(row) or expired(row):
        return False
    keys = pending.get("keys")
    width = 1 if row["media"] == "movie" else 3
    if "instances" in pending:
        width += 1
    if not keys or any(
        not isinstance(key, list) or len(key) != width or not all(type(i) is int for i in key)
        for key in keys
    ):
        return False

    # Validate every key before restoring any shared in-memory entries.
    groups = _group_keys(row)
    if not groups.keys() <= set(selected_instances(row)):
        return False
    for instance, group in groups.items():
        store = hooks.pending_imports(_service(row), instance)
        for parts in group:
            key = parts[0] if len(parts) == 1 else parts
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


async def _matches(row: dict, instance: int, wanted: set[tuple[int, ...]]) -> set[tuple[int, ...]]:
    """Match new import events to files still in the library."""
    pending = row["_pending"]
    if not route_matches(row):
        return set()

    target = pending["target"]
    if row["media"] == "movie":
        movie = await radarr.get_movie_by_tmdb(target, instance=instance)
        if not movie or movie.get("tmdbId") != target or not movie.get("hasFile"):
            return set()
        movie_id = movie.get("id")
        if (movie_id,) not in wanted:
            return set()

        history = await radarr._history_for_movie(movie_id, instance=instance)
        for event in history:
            if event.get("movieId") == movie_id and _fresh(event, pending["since"]):
                return {(movie_id,)}
        return set()

    series = await sonarr.get_series_by_tvdb(target, instance=instance)
    if not series or series.get("tvdbId") != target:
        return set()

    series_id = series.get("id")
    if not series_id or any(key[0] != series_id for key in wanted):
        return set()

    history = await sonarr._history_for_series(series_id, instance=instance)
    imported = {
        event["episodeId"]
        for event in history
        if event.get("seriesId") == series_id and event.get("episodeId") and _fresh(event, pending["since"])
    }

    if not imported:
        return set()

    matches = set()
    for episode in await sonarr.list_episodes(series_id, instance=instance):
        if episode.get("hasFile") and episode.get("id") in imported:
            matches.add((series_id, episode["seasonNumber"], episode["episodeNumber"]))
    return matches & wanted


async def find(rows: list[dict]) -> tuple[list[tuple[str, int, dict]], int]:
    """Build import notifications for files confirmed across all linked reports."""
    limit = asyncio.Semaphore(4)

    async def check(row: dict, instance: int, wanted: set[tuple[int, ...]]) -> set[tuple[int, ...]]:
        async with asyncio.timeout(10), limit:
            return await _matches(row, instance, wanted)

    # Each library has independent history, even when both use the same local ID.
    jobs = [(row, instance, group) for row in rows for instance, group in _group_keys(row).items()]
    results = await asyncio.gather(*(check(*job) for job in jobs), return_exceptions=True)
    found = set()
    blocked = set()
    errors = 0

    for (_, instance, wanted), matches in zip(jobs, results):
        if isinstance(matches, BaseException):
            errors += 1
            matches = set()

        # A single notification closes every report linked to the file.
        found.update((instance, key) for key in matches)
        blocked.update((instance, key) for key in wanted - matches)

    events = []
    series = {}
    for instance, key in sorted(found - blocked):
        if len(key) == 1:
            events.append(("radarr", instance, {"eventType": "Download", "movie": {"id": key[0]}}))
        else:
            series_id, season, episode = key
            series.setdefault((instance, series_id), []).append({"seasonNumber": season, "episodeNumber": episode})

    for (instance, series_id), episodes in series.items():
        events.append(
            ("sonarr", instance, {"eventType": "Download", "series": {"id": series_id}, "episodes": episodes})
        )
    return events, errors
