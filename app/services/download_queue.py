"""Remove individual Radarr and Sonarr downloads before a replacement search."""

import asyncio
import json
from collections import Counter

import httpx

from app.logging import log
from app.services.arr_instances import ArrInstance

_PAGE_SIZE = 500
_MAX_QUEUE_BYTES = 2 * 1024 * 1024
_REMOVE = {
    "removeFromClient": "true",
    "blocklist": "true",
    "skipRedownload": "true",
}


def _valid_id(value: object) -> bool:
    # JSON booleans compare equal to 0 and 1 in Python.
    return type(value) is int and 0 < value <= 2_147_483_647


def _queue_rows(page: dict) -> list[dict]:
    """Only a complete queue can rule out a shared download."""
    if not isinstance(page, dict):
        return []
    if not _valid_id(page.get("page")) or page["page"] != 1:
        return []

    rows = page.get("records")
    if not isinstance(rows, list) or not rows or len(rows) > _PAGE_SIZE:
        return []

    count = page.get("totalRecords")
    size = page.get("pageSize", _PAGE_SIZE)
    if not _valid_id(count) or count != len(rows):
        return []
    if not _valid_id(size) or size < count:
        return []

    return rows


def _matches(page: dict, tv: bool, media_id: int, targets: set[int]) -> list[int]:
    """Return queue IDs with a single download and a single media target."""
    downloads: Counter[str] = Counter()
    queue_ids: Counter[int] = Counter()
    owners: Counter[int] = Counter()
    candidates = []
    target_field = "episodeId" if tv else "movieId"

    for row in _queue_rows(page):
        if not isinstance(row, dict) or not _valid_id(row.get("id")):
            return []

        download_id = row.get("downloadId")
        if not isinstance(download_id, str) or not download_id.strip():
            return []

        # Sonarr removes the whole download even when only one episode was reported.
        # Count every row before filtering by target or state.
        download_id = download_id.strip().casefold()
        queue_id = row["id"]
        downloads[download_id] += 1
        queue_ids[queue_id] += 1

        target = row.get(target_field)
        if not _valid_id(target) or target not in targets:
            continue
        owners[target] += 1

        if tv:
            if not _valid_id(row.get("seriesId")) or row["seriesId"] != media_id:
                continue
            if row.get("episodes") or row.get("episodeIds"):
                continue

        status = str(row.get("status")).lower()
        state = str(row.get("trackedDownloadState", "")).lower()
        if status not in ("queued", "downloading", "failed"):
            continue
        if state not in ("", "downloading", "failedpending", "failed"):
            continue
        candidates.append((target, download_id, queue_id))

    matches = []
    for target, download_id, queue_id in candidates:
        if downloads[download_id] == 1 and queue_ids[queue_id] == 1 and owners[target] == 1:
            matches.append(queue_id)
    return matches


async def cleanup(
    service: str,
    library: ArrInstance,
    media_id: int,
    episode_ids: list[int] | None = None,
) -> int:
    """Cancel and blocklist matching downloads. Return the number removed."""
    if service not in ("radarr", "sonarr") or not _valid_id(media_id):
        return 0

    tv = service == "sonarr"
    if tv:
        if not isinstance(episode_ids, list) or not episode_ids:
            return 0
        if not all(_valid_id(episode_id) for episode_id in episode_ids):
            return 0
        targets = set(episode_ids)
        include = "includeUnknownSeriesItems"
    else:
        if episode_ids is not None:
            return 0
        targets = {media_id}
        include = "includeUnknownMovieItems"

    url = library.base + "/queue"
    params = {"page": 1, "pageSize": _PAGE_SIZE, include: "true"}
    removed = 0
    try:
        async with (
            asyncio.timeout(10),
            httpx.AsyncClient(
                headers=library.headers, timeout=5, follow_redirects=False, trust_env=False
            ) as client,
        ):
            async with client.stream("GET", url, params=params) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > _MAX_QUEUE_BYTES:
                        return 0
                    body.extend(chunk)

            queue = json.loads(body)
            for queue_id in _matches(queue, tv, media_id, targets):
                response = await client.delete(f"{url}/{queue_id}", params=_REMOVE)
                response.raise_for_status()
                removed += 1
    except (TimeoutError, ValueError, httpx.HTTPError, httpx.InvalidURL, RecursionError):
        log.warning("%s queue cleanup stopped after %d removals", service, removed)

    return removed
