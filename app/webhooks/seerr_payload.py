"""Normalise Seerr issue notifications and fill missing catalogue IDs."""

import re

import httpx

from app.services import jellyseerr, radarr, sonarr
from app.webhooks import handlers

_ISSUE_TYPES = {
    "1": "video",
    "2": "audio",
    "3": "subtitle",
    "4": "other",
    "subtitles": "subtitle",
}
_EPISODE_FIELDS = {
    "Affected Season": "seasonNumber",
    "Affected Episode": "episodeNumber",
}
_POSTER_PREFIX = "https://image.tmdb.org/t/p/w600_and_h900_bestv2"


def parse_id(value: object) -> int | None:
    digits = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,17}", digits):
        return None
    return int(digits)


def _media_fields(payload: dict) -> dict:
    media = dict(payload.get("media") or {})
    if media.get("media_type") in ("movie", "tv"):
        media.setdefault("mediaType", media["media_type"])

    extra = payload.get("extra")
    if not isinstance(extra, list):
        return media

    # Seerr's default template supplies season and episode numbers in extra.
    # Keep any explicit values from a custom template.
    for item in extra:
        if not isinstance(item, dict):
            continue
        field = _EPISODE_FIELDS.get(str(item.get("name")))
        value = str(item.get("value"))
        if field and re.fullmatch(r"[0-9]{1,4}", value):
            media.setdefault(field, int(value))

    return media


def normalize_payload(payload: dict) -> dict | None:
    """Accept open reports and requested quality replies from current and legacy templates."""
    notice = str(payload.get("notification_type", "")).strip().upper()
    if notice and notice not in ("ISSUE_CREATED", "ISSUE_REOPENED", "ISSUE_COMMENT"):
        return None

    # Older templates only include the event description.
    event = str(payload.get("event", "")).strip().lower()
    if event.endswith("issue resolved"):
        return None

    for name in ("issue", "media", "comment"):
        field = payload.get(name)
        if field is not None and not isinstance(field, dict):
            return None

    issue = dict(payload.get("issue") or {})
    issue_id = parse_id(issue.get("issue_id") or payload.get("issue_id"))
    if not issue_id or str(issue.get("issue_status", "")).upper() in ("RESOLVED", "2"):
        return None

    comment = payload.get("comment") or {}
    if not isinstance(comment.get("comment_message", ""), str):
        return None
    if notice == "ISSUE_COMMENT" or event.startswith("new comment on "):
        if not handlers.is_quality_reply(issue_id, comment.get("comment_message", "")):
            return None
        payload = {**payload, "notification_type": "ISSUE_COMMENT"}
    if not issue and not notice:
        return payload

    kind = str(issue.get("issue_type", "")).strip().lower()
    issue["issue_id"] = issue_id
    issue["issue_type"] = _ISSUE_TYPES.get(kind, kind)
    image = str(payload.get("image") or "").removeprefix(_POSTER_PREFIX)

    return {**payload, "image": image, "issue": issue, "media": _media_fields(payload)}


def _external_id(media: dict, instance: int, comment: str, quality: str | None) -> int | None:
    """Look up a local ID only in the library that issued it."""
    standard = handlers._as_instance_index(media.get("serviceId"))
    ultra_hd = handlers._as_instance_index(media.get("serviceId4k"))
    regular_id = parse_id(media.get("externalServiceId"))
    ultra_id = parse_id(media.get("externalServiceId4k"))
    if standard != ultra_hd:
        return ultra_id if instance == ultra_hd else regular_id

    # A single server may have both fields populated or no Seerr ID at all.
    selected = handlers._quality_hint_from_text(comment) or quality
    if selected in ("standard", "4k"):
        return ultra_id if selected == "4k" else regular_id
    if regular_id and ultra_id and regular_id != ultra_id:
        return None
    return regular_id or ultra_id


async def enrich_issue(issue: dict) -> dict:
    """Fill a missing TMDB or TVDB ID from the matching Radarr or Sonarr record."""
    media = issue.get("media") or {}
    if not isinstance(media, dict) or str(issue.get("status")).lower() not in ("open", "1"):
        return issue

    context = jellyseerr._extract_issue_context(issue)
    if context["media_type"] == "movie":
        service, path, field = radarr, "movie", "tmdbId"
    elif context["media_type"] in ("tv", "series"):
        service, path, field = sonarr, "series", "tvdbId"
    else:
        return issue

    if parse_id(media.get(field)):
        return issue

    comment = context["last_human_comment"]
    instance, ambiguous = handlers._resolve_instance_for_action(media, comment)
    if ambiguous or instance is None:
        return issue

    library = service.instances().get(instance)
    if not library or not library.headers:
        return issue

    local_id = _external_id(media, instance, comment, library.quality)
    if not local_id:
        return issue

    try:
        response = await service._client_lazy().get(
            f"{library.base}/{path}/{local_id}",
            headers=library.headers,
            timeout=5,
            follow_redirects=False,
        )
        response.raise_for_status()
        record = response.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return issue

    if not isinstance(record, dict) or parse_id(record.get("id")) != local_id:
        return issue

    # A local ID can be reused. Check any other known catalogue IDs first.
    for source in ("imdbId", "tmdbId", "tvdbId"):
        if source == field or not media.get(source) or not record.get(source):
            continue
        if str(media[source]) != str(record[source]):
            return issue

    catalogue_id = parse_id(record.get(field))
    if not catalogue_id:
        return issue
    return {**issue, "media": {**media, field: catalogue_id}}
