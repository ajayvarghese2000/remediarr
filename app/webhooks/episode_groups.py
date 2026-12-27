"""Select Sonarr episodes and track import progress for grouped reports."""

import re
from collections.abc import Iterable
from typing import TypeVar

EpisodeKey = tuple[int, int, int]  # Series ID, season number, episode number
Pending = dict[EpisodeKey, dict]
ImportKey = TypeVar("ImportKey", int, EpisodeKey)

_EPISODE_LIST = re.compile(r"\bep(?:isodes?|s)?\s+([\d,\s–-]+(?:and\s+[\d,\s–-]+)*)", re.I)
_EPISODE_RANGE = re.compile(r"(\d+)\s*[-–]\s*(\d+)")
_SEASON_EPISODE = re.compile(r"\bS(\d{1,3})E(\d{1,3})\b", re.I)


def parse_episodes(text: str, season: int) -> list[int]:
    """Read episode lists, short ranges and SxxExx references for one season."""
    # "Episodes 1 and 3, 4K" must never add episode 4 to the request.
    text = re.sub(r"\b(?:4\s*k|(?:480|720|1080|2160)p)\b", "quality", text, flags=re.I)
    numbers = set()
    for block in _EPISODE_LIST.findall(text):
        for lower, upper in _EPISODE_RANGE.findall(block):
            start = int(lower)
            end = int(upper)
            if end < start or end - start > 50:
                raise ValueError("Unclear episode range")
            numbers.update(range(start, end + 1))
        numbers.update(int(number) for number in re.findall(r"\d+", block))

    # S01E01 is a single episode, even though the two numbers match.
    for season_number, episode_number in _SEASON_EPISODE.findall(text):
        if int(season_number) != season:
            raise ValueError("Reported episode belongs to a different season")
        numbers.add(int(episode_number))

    if any(number < 1 or number > 1000 for number in numbers):
        raise ValueError("Invalid episode number")
    return sorted(numbers)


def select_targets(
    series_id: int,
    season: int,
    episodes: list[int] | None,
    rows: list[dict],
    pending: Pending,
) -> dict[EpisodeKey, int]:
    """Return the Sonarr IDs only if the entire selection can be replaced."""
    requested = set(episodes or [])
    targets = {}
    for episode in rows:
        if episode.get("seasonNumber") != season:
            continue

        number = episode.get("episodeNumber")
        episode_id = episode.get("id")
        if type(number) is not int or type(episode_id) is not int:
            continue

        key = (series_id, season, number)
        if episodes is not None:
            if number not in requested:
                continue
        elif not episode.get("hasFile") and not episode.get("episodeFileId") and key not in pending:
            # Exclude unaired episodes from a season replacement.
            continue
        targets[key] = episode_id

    if requested and len(targets) != len(requested):
        return {}

    # A double episode can share one file with an episode outside the request.
    selected = set(targets.values())
    files = {
        episode["episodeFileId"]
        for episode in rows
        if episode.get("episodeFileId") and episode.get("id") in selected
    }
    for episode in rows:
        if episode.get("episodeFileId") in files and episode.get("id") not in selected:
            return {}

    return targets


def withdraw(pending: dict[ImportKey, dict], keys: Iterable[ImportKey], issue_id: int) -> None:
    """Remove one failed request without affecting other reports on the same files."""
    for key in keys:
        entry = pending.get(key)
        if not entry:
            continue
        entry["issue_ids"].discard(issue_id)
        if not entry["issue_ids"]:
            del pending[key]
