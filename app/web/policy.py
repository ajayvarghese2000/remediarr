"""Seerr report validation and replacement rules."""

import hashlib
import json
import re
import time

from app.config import cfg
from app.services import jellyseerr
from app.webhooks import handlers
from app.webhooks.seerr_payload import parse_id

TITLE_LENGTH = 180  # Characters shown in the activity list
COMMENT_LENGTH = 2000  # Characters shown in the review window

CATEGORIES = {
    "subtitle": "Subtitles",
    "wrong": "Wrong title",
}


def set_status(row: dict, status: str, detail: str) -> None:
    row.update(status=status, detail=detail, updated=time.time())


def redact(value: str, limit: int) -> str:
    # Remove credentials before saving the report to disk.
    credentials = [
        cfg.WEB_UI_SETUP_CODE,
        cfg.WEB_UI_TOKEN,
        cfg.WEBHOOK_HEADER_VALUE,
        cfg.WEBHOOK_SHARED_SECRET,
        cfg.SEERR_API_KEY,
        cfg.SONARR_API_KEY,
        cfg.RADARR_API_KEY,
        cfg.BAZARR_API_KEY,
    ]
    for service in ("radarr", "sonarr"):
        for library in handlers.configured_instances(service).values():
            credentials.append(library.headers.get("X-Api-Key"))

    for credential in credentials:
        if credential and len(credential) >= 4:
            value = value.replace(credential, "[redacted]")

    return value[:limit]


def _episode_number(value: object) -> int | None:
    # Zero selects the whole season. Leave a missing or invalid value unset.
    if not re.fullmatch(r"[0-9]{1,4}", str(value)):
        return None

    return int(str(value))


def _update_revision(row: dict, issue: dict, message: str, bucket: str | None) -> None:
    """Track changes to the original report separately from changes to the action."""
    media = issue.get("media") or {}
    modified_by = issue.get("modifiedBy") or {}

    # Posting the search comment changes updatedAt while the import is pending.
    if jellyseerr.is_our_comment(message):
        message = ""

    source = [
        issue.get("id"),
        issue.get("createdAt"),
        issue.get("issueType"),
        row["media"],
        media.get("id"),
        media.get("tmdbId"),
        media.get("tvdbId"),
        media.get("serviceId"),
        media.get("serviceId4k"),
        row["season"],
        row["episode"],
        modified_by.get("id"),
        message,
    ]
    row["_source"] = hashlib.sha256(json.dumps(source).encode()).hexdigest()

    # Recheck the full comment and the selected settings before removing a file.
    action = [
        row["_source"],
        issue.get("updatedAt"),
        bucket,
        cfg.ISSUE_TYPE_AS_BUCKET,
        cfg.BLOCKLIST_ON_REPLACE,
        cfg.SEARCH_ONLY,
        cfg.CLEANUP_QUEUE,
        cfg.ISSUE_TYPES,
        cfg.CONFIRM_REPLACEMENT_IMPORT,
        cfg.SEERR_URL,
        cfg.SONARR_URL,
        cfg.RADARR_URL,
        cfg.BAZARR_URL,
        bool(cfg.BAZARR_API_KEY),
        handlers.CLOSE_ISSUES,
        handlers.COMMENT_ON_ACTION,
    ]
    # Reconnecting a numbered service to another server invalidates old approvals.
    if row.get("_instance") is not None:
        service = "radarr" if row["media"] == "movie" else "sonarr"
        library = handlers.configured_instances(service).get(row["_instance"])
        action.extend([
            row["_instance"],
            library.base if library else None,
            getattr(library, "quality", None),
        ])
    row["_revision"] = hashlib.sha256(json.dumps(action).encode()).hexdigest()


def _check_issue(row: dict, issue: dict, target: object) -> str | None:
    """Return the reason a report cannot be processed."""
    if str(issue.get("id")) != str(row["issue"]) or str(issue.get("status")).lower() not in ("open", "1"):
        return "Seerr did not confirm an open issue."

    allowed_types = [number.strip() for number in cfg.ISSUE_TYPES.split(",")]
    if str(issue.get("issueType")) not in allowed_types:
        return "This issue type is disabled in the current rules."

    if row["media"] == "unknown" or parse_id(target) is None:
        return "Seerr did not supply a media identifier."

    if row["media"] == "movie":
        if not handlers.configured_instances("radarr"):
            return "Connect Radarr to process movie reports."
        return None

    if not handlers.configured_instances("sonarr"):
        return "Connect Sonarr to process TV reports."

    if row["season"] is None or row["episode"] is None:
        return "Check the season and episode in Seerr before reporting again."

    # Season 0 with a specific episode is a special.
    if row["season"] == 0 and row["episode"] == 0:
        return "Report a specific episode or season in Seerr."

    return None


def _action_description(row: dict, bucket: str | None) -> str:
    if not bucket:
        return "No rule matched. Remediarr may ask for more detail in Seerr."

    if bucket == "other" or cfg.SEARCH_ONLY:
        return "Search only. Existing files are kept."

    if row["media"] == "tv" and row["episode"] == 0:
        description = "This report may replace every file in a season."
    else:
        description = "Remediarr may delete the current file before finding a replacement."

    if cfg.CLEANUP_QUEUE:
        description += " Matching downloads may also be cancelled and blocklisted."

    return description


def inspect_report(row: dict, issue: dict) -> None:
    """Check the current Seerr report and set the action shown in the queue."""
    media = issue.get("media") or {}
    context = jellyseerr._extract_issue_context(issue)
    message = context["last_human_comment"]
    kind = context["media_type"]
    if kind == "series":
        kind = "tv"

    # The reported issue type can differ from the keyword that triggered the action.
    bucket = handlers.match_issue(row["issue"], issue, message, kind)
    category = handlers._bucket_from_issue_type(issue) or bucket or "other"
    title = media.get("title") or media.get("name") or row["title"]

    row["title"] = redact(str(title), TITLE_LENGTH)
    row["message"] = redact(message, COMMENT_LENGTH)
    row["category"] = CATEGORIES.get(category, category.title())
    row["media"] = kind if kind in ("movie", "tv") else "unknown"
    row["season"] = None
    row["episode"] = None

    if kind == "tv":
        row["season"] = _episode_number(issue.get("problemSeason", context["season"]))
        row["episode"] = _episode_number(issue.get("problemEpisode", context["episode"]))
        catalogue = "TVDB"
        target = media.get("tvdbId")
    else:
        catalogue = "TMDB"
        target = media.get("tmdbId")

    row["_instance"], clarify = handlers._resolve_instance_for_action(media, message)
    _update_revision(row, issue, message, bucket)
    reason = _check_issue(row, issue, target)
    if reason:
        set_status(row, "ignored", reason)
        return

    service = "radarr" if kind == "movie" else "sonarr"
    instance = row["_instance"]
    if clarify:
        description = "Specify HD or 4K in Seerr to identify the affected copy."
    elif instance is None:
        set_status(row, "ignored", "Seerr did not identify a single valid library.")
        return
    elif instance != 0 and bucket == "subtitle" and not cfg.SEARCH_ONLY and handlers._is_bazarr_enabled():
        set_status(row, "ignored", "Bazarr is only connected to the primary library.")
        return
    elif instance not in handlers.configured_instances(service):
        description = f"{service.title()} #{instance} is not connected. The issue will stay open."
    else:
        library = handlers.configured_instances(service)[instance]
        label = f"{service.title()} #{instance}"
        if getattr(library, "name", ""):
            quality = "4K" if library.quality == "4k" else "Standard / HD"
            label += f" ({redact(library.name, 100)}, {quality})"
        description = f"{label}. {_action_description(row, bucket)}"
    set_status(row, "review", f"{catalogue} #{target}. {description}")
