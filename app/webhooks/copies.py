"""Prepare library operations before changing either copy of a reported title."""

import logging
import re
from dataclasses import dataclass, field

from app.config import cfg
from app.services import radarr, sonarr
from app.webhooks import cooldown, episode_groups

log = logging.getLogger("remediarr")


@dataclass(frozen=True)
class Copy:
    instance: int
    media_id: int
    title: str
    season: int | None = None
    episodes: dict[episode_groups.EpisodeKey, int] = field(default_factory=dict)
    whole_season: bool = False


def _number(value: object, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]{1,4}", str(value)) or int(value) > maximum:
        raise ValueError("Invalid episode scope.")
    return int(value)


def _scope(issue: dict, message: str, clarification: dict | None) -> tuple[int, list[int] | None]:
    season = _number(issue.get("problemSeason", issue.get("affectedSeason")), 50)
    episode = _number(issue.get("problemEpisode", issue.get("affectedEpisode")), 1000)
    if episode:
        return season, [episode]
    if not season:
        raise ValueError("A specific season or episode is required.")

    episodes = episode_groups.parse_episodes(message, season)
    if clarification and clarification.get("episodes"):
        if episodes and episodes != clarification["episodes"]:
            raise ValueError("The requested episodes changed.")
        episodes = clarification["episodes"]
    return season, episodes or None


async def prepare(
    issue: dict,
    message: str,
    clarification: dict | None,
    stores: dict[int, dict],
) -> list[Copy]:
    """Look up both records and check TV file boundaries before any blocklisting."""
    media = issue.get("media") or {}
    kind = str(media.get("mediaType") or media.get("type") or "").lower()
    if kind not in ("movie", "tv", "series"):
        return []
    movie = kind == "movie"
    field_name = "tmdbId" if movie else "tvdbId"
    if not re.fullmatch(r"[1-9][0-9]{0,17}", str(media.get(field_name))):
        return []
    catalogue_id = int(media[field_name])
    if not movie:
        season, episodes = _scope(issue, message, clarification)

    plans = []
    for index, store in stores.items():
        if movie:
            record = await radarr.get_movie_by_tmdb(catalogue_id, instance=index)
        else:
            record = await sonarr.get_series_by_tvdb(catalogue_id, instance=index)
        if not record or type(record.get("id")) is not int or record["id"] <= 0:
            return []
        if record.get(field_name) != catalogue_id:
            return []
        local_id = record["id"]
        title = record.get("title") or media.get("title") or "This title"
        if movie:
            plans.append(Copy(index, local_id, title))
            continue

        rows = await sonarr.list_episodes(local_id, instance=index)
        targets = episode_groups.select_targets(local_id, season, episodes, rows, store)
        if not targets:
            return []
        plans.append(Copy(index, local_id, title, season, targets, episodes is None))
    return plans


async def blocklist_episodes(series_id: int, episode_ids: list[int], instance: int) -> None:
    if not cfg.BLOCKLIST_ON_REPLACE or not episode_ids:
        return
    try:
        blocked = await sonarr.blocklist_current_releases(series_id, episode_ids, instance=instance)
        log.info("Blocklisted %s release(s) for series %s episodes %s", blocked, series_id, episode_ids)
    except Exception as exc:
        log.warning("Blocklist failed for series %s episodes %s: %s", series_id, episode_ids, exc)


async def search_movie(movie_id: int, instance: int, *, replace: bool) -> None:
    with cooldown.guard("radarr", instance, [movie_id] if replace else []):
        if replace:
            if cfg.BLOCKLIST_ON_REPLACE:
                try:
                    blocked = await radarr.blocklist_current_release(movie_id, instance=instance)
                    log.info("Blocklisted %s release(s) for movie %s", blocked, movie_id)
                except Exception as exc:
                    log.warning("Blocklist failed for movie %s: %s", movie_id, exc)
            await radarr.delete_moviefiles(movie_id, instance=instance)
        await radarr.trigger_search_movie(movie_id, instance=instance)


async def search_episodes(
    series_id: int, episode_ids: list[int], instance: int, *, replace: bool, whole_season: int | None = None
) -> None:
    with cooldown.guard("sonarr", instance, episode_ids if replace else []):
        if replace:
            await blocklist_episodes(series_id, episode_ids, instance)
            await sonarr.delete_episodefiles(series_id, episode_ids, instance=instance)
        if whole_season is not None:
            await sonarr.trigger_season_search(series_id, whole_season, instance=instance)
        else:
            await sonarr.trigger_episode_search(episode_ids, instance=instance)
