import os
import re
import hashlib
import json
import asyncio
import logging
from typing import Any, Dict, Optional, Tuple, List

from app.services.jellyseerr import (
    jelly_fetch_issue, jelly_last_human_comment, jelly_comment, jelly_close, is_our_comment,
    _extract_issue_context,
)
from app.webhooks import cooldown, copies, episode_groups, quality
from app.services import radarr as R
from app.services import sonarr as S
from app.services import bazarr as B
from app.services.arr_instances import InstanceNotConfiguredError
from app.services.notify import notify
from app.config import cfg, env_alias

log = logging.getLogger("remediarr")


class AllSeasonsAmbiguousError(ValueError):
    """Issue targets 'All Seasons' and we cannot safely pick one season
    None requires the user to choose a season. Zero means no files are present.
    A count above one is too broad for automatic remediation.
    """
    def __init__(self, season_count: Optional[int], title: str):
        self.season_count = season_count
        self.title = title
        if season_count is None:
            reason = "please report a specific season or episode"
        elif season_count == 0:
            reason = "no seasons have files — nothing to remediate"
        else:
            reason = f"{season_count} seasons have files — too destructive"
        super().__init__(f"All Seasons selected for '{title}' ({reason}).")


def _as_instance_index(val: Any) -> Optional[int]:
    """Accept only non-negative service IDs, including zero."""
    if re.fullmatch(r"[0-9]{1,10}", str(val)) and int(val) <= 2147483647:
        return int(val)
    return None


def configured_instances(service: str) -> dict:
    """The primary slot may be empty when only numbered services are configured."""
    manager = {"radarr": R, "sonarr": S}[service]
    return {
        index: item for index, item in manager.instances().items()
        if getattr(item, "headers", None) and item.base != "/api/v3"
    }


def _resolve_instance(media: Dict[str, Any]) -> int:
    """Read a single Seerr service ID (zero for legacy single-server reports)."""
    media = media or {}
    sid = _as_instance_index((media or {}).get("serviceId"))
    if sid is not None:
        return sid
    sid4k = _as_instance_index((media or {}).get("serviceId4k"))
    if sid4k is not None:
        return sid4k
    return 0


# Explicit quality signal a reporter can give in a comment when a title exists
# on both a standard and 4K instance and Seerr's issue data alone can't say
# which one a report concerns (confirmed against real data: the issue payload
# carries nothing 4K-specific at all — see PROJECT.md's v3 notes).
QUALITY_4K_KEYWORDS_ENV = "QUALITY_4K_KEYWORDS"
QUALITY_STANDARD_KEYWORDS_ENV = "QUALITY_STANDARD_KEYWORDS"


def _quality_hint_from_text(text: str, *, reply: bool = False) -> Optional[str]:
    # Always accept the choices advertised in the prompt, even with custom aliases.
    standard = QUALITY_STANDARD_KEYWORDS | {"hd"} if reply else QUALITY_STANDARD_KEYWORDS
    ultra = QUALITY_4K_KEYWORDS | {"4k"} if reply else QUALITY_4K_KEYWORDS
    return quality.classify(text or "", standard, ultra, reply=reply)


def resolve_instances(media: dict, text: str, *, reply: bool = False) -> tuple[list[int], bool]:
    """Return the selected Seerr IDs in HD, 4K order and whether to ask the viewer."""
    media = media or {}
    sid = _as_instance_index(media.get("serviceId"))
    sid4k = _as_instance_index(media.get("serviceId4k"))
    if (
        (media.get("serviceId") is not None and sid is None)
        or (media.get("serviceId4k") is not None and sid4k is None)
    ):
        return [], False

    kind = str(media.get("mediaType") or media.get("type") or "").lower()
    libraries = configured_instances("radarr" if kind == "movie" else "sonarr")
    hint = _quality_hint_from_text(text, reply=reply)
    distinct = sid is not None and sid4k is not None and sid != sid4k
    if hint == "ambiguous" or (hint is None and (reply or distinct)):
        return [], distinct
    if hint == "both":
        if not distinct or sid not in libraries or sid4k not in libraries:
            return [], False
        standard, ultra = libraries[sid], libraries[sid4k]
        if standard.base.rstrip("/").lower() == ultra.base.rstrip("/").lower():
            return [], False
        if standard.quality not in (None, "standard") or ultra.quality not in (None, "4k"):
            return [], False
        return [sid, sid4k], False

    reported_quality = None
    if sid is None and sid4k is None:
        if len(libraries) != 1:
            return [], False
        instance = next(iter(libraries))
    elif distinct:
        instance = sid4k if hint == "4k" else sid
        reported_quality = hint
    else:
        instance = _resolve_instance(media)
        if sid != sid4k:
            reported_quality = "4k" if sid4k is not None else "standard"

    # The reporter, Seerr and a named library must agree whenever they specify quality.
    configured_quality = getattr(libraries.get(instance), "quality", None)
    if len({hint, reported_quality, configured_quality} - {None}) > 1:
        return [], False
    return [instance], False


def _resolve_instance_for_action(media: dict, reporter_text: str) -> tuple[int | None, bool]:
    """A local catalogue lookup needs exactly one source."""
    selected, clarify = resolve_instances(media, reporter_text)
    return (selected[0] if len(selected) == 1 else None), clarify


# env/config
PREFIX = env_alias("SEERR_BOT_COMMENT_PREFIX", "JELLYSEERR_BOT_COMMENT_PREFIX", "[Remediarr]")
CLOSE_ISSUES = env_alias("SEERR_CLOSE_ISSUES", "JELLYSEERR_CLOSE_ISSUES", "true").lower() == "true"
COMMENT_ON_ACTION = env_alias("SEERR_COMMENT_ON_ACTION", "JELLYSEERR_COMMENT_ON_ACTION", "true").lower() == "true"

# Messages - Your requested format
MSG_MOVIE_SUCCESS = os.getenv("MSG_MOVIE_SUCCESS", "{title}: replaced file; new download grabbed. Closing this issue. If anything's still off, comment and I'll take another pass.")
MSG_TV_SUCCESS = os.getenv("MSG_TV_SUCCESS", "{title} S{season:02d}E{episode:02d}: replaced file; new download grabbed. Closing this issue. If anything's still off, comment and I'll take another pass.")
# CONFIRM_REPLACEMENT_IMPORT messages (only used when that flag is on).
MSG_TV_SEARCHING = os.getenv("MSG_TV_SEARCHING", "{title} S{season:02d}E{episode:02d}: deleted the file and started a re-download. I'll comment here once the replacement has imported.")
MSG_TV_IMPORTED = os.getenv("MSG_TV_IMPORTED", "{title} S{season:02d}E{episode:02d}: replacement downloaded and imported. Closing this issue. If anything's still off, comment and I'll take another pass.")
MSG_MOVIE_SEARCHING = os.getenv("MSG_MOVIE_SEARCHING", "{title}: deleted the file and started a re-download. I'll comment here once the replacement has imported.")
MSG_MOVIE_IMPORTED = os.getenv("MSG_MOVIE_IMPORTED", "{title}: replacement downloaded and imported. Closing this issue. If anything's still off, comment and I'll take another pass.")

# Keyword buckets (lower-cased sets)
def _csv(name: str) -> List[str]:
    return [s.strip().lower() for s in os.getenv(name, "").split(",") if s.strip()]

TV_AUDIO = set(_csv("TV_AUDIO_KEYWORDS") or ["no audio", "no sound", "missing audio", "audio issue"])
TV_VIDEO = set(_csv("TV_VIDEO_KEYWORDS") or ["no video", "video glitch", "black screen", "stutter", "pixelation"])
TV_SUBS = set(_csv("TV_SUBTITLE_KEYWORDS") or ["missing subs", "no subtitles", "bad subtitles", "wrong subs", "subs out of sync"])
TV_OTHER = set(_csv("TV_OTHER_KEYWORDS") or ["buffering", "playback error", "corrupt file"])
TV_WRONG = set(_csv("TV_WRONG_KEYWORDS") or ["not the right show", "wrong show", "incorrect show", "wrong episode", "incorrect episode", "not the right episode"])
MOV_AUDIO = set(_csv("MOVIE_AUDIO_KEYWORDS") or ["no audio", "no sound", "audio issue"])
MOV_VIDEO = set(_csv("MOVIE_VIDEO_KEYWORDS") or ["no video", "video missing", "bad video", "broken video", "black screen"])
MOV_SUBS = set(_csv("MOVIE_SUBTITLE_KEYWORDS") or ["missing subs", "no subtitles", "bad subtitles", "wrong subs", "subs out of sync"])
MOV_OTHER = set(_csv("MOVIE_OTHER_KEYWORDS") or ["buffering", "playback error", "corrupt file"])
MOV_WRONG = set(_csv("MOVIE_WRONG_KEYWORDS") or ["not the right movie", "wrong movie", "incorrect movie"])
QUALITY_4K_KEYWORDS = set(_csv(QUALITY_4K_KEYWORDS_ENV) or quality.ULTRA)
QUALITY_STANDARD_KEYWORDS = set(_csv(QUALITY_STANDARD_KEYWORDS_ENV) or quality.STANDARD)

def _bucket_for(text: str, media_type: Optional[str]) -> Optional[str]:
    if not text:
        return None
    t = text.lower()

    # Check for "wrong" first (movie or show/episode) - same reasoning as the
    # TV_SUBS/MOV_SUBS "wrong subs" phrase below: checking wrong before the
    # other buckets keeps "wrong episode" from being caught by some other
    # bucket's substring first.
    if media_type == "movie":
        for keyword in MOV_WRONG:
            if keyword in t:
                return "wrong"
    elif media_type in ("tv", "series"):
        for keyword in TV_WRONG:
            if keyword in t:
                return "wrong"

    # Check other buckets using substring matching
    for keyword in (MOV_AUDIO | TV_AUDIO):
        if keyword in t:
            return "audio"
    
    for keyword in (MOV_VIDEO | TV_VIDEO):
        if keyword in t:
            return "video"
    
    for keyword in (MOV_SUBS | TV_SUBS):
        if keyword in t:
            return "subtitle"
    
    for keyword in (MOV_OTHER | TV_OTHER):
        if keyword in t:
            return "other"

    return None

# Seerr issue TYPE -> bucket, for ISSUE_TYPE_AS_BUCKET mode (no comment needed).
# Ints match the upstream Overseerr/Jellyseerr IssueType enum
# (server/constants/issue.ts: VIDEO=1, AUDIO=2, SUBTITLES=3, OTHER=4). The webhook
# body's string `issue_type` is preferred; this int `issueType` is the fallback.
_ISSUE_TYPE_INT_TO_BUCKET = {1: "video", 2: "audio", 3: "subtitle", 4: "other"}
_VALID_TYPE_BUCKETS = {"audio", "video", "subtitle", "other"}
REPLACE_BUCKETS = {"audio", "video", "subtitle", "wrong"}

def _bucket_from_issue_type(issue: Dict[str, Any]) -> Optional[str]:
    """Derive the bucket straight from the Seerr issue TYPE (comment ignored).

    Prefers the webhook-body string ``issue_type`` ("audio"/"video"/...);
    falls back to the API integer ``issueType`` (1=video, 2=audio, 3=subtitle,
    4=other). Returns None if neither yields a valid bucket. "wrong" is not
    reachable here (Seerr has no "wrong" issue type) — that stays keyword-only.
    """
    if not issue:
        return None
    raw = str(issue.get("issue_type") or "").strip().lower()
    if raw in _VALID_TYPE_BUCKETS:
        return raw
    iv = _to_int_or_none(issue.get("issueType"))
    if iv in _ISSUE_TYPE_INT_TO_BUCKET:
        return _ISSUE_TYPE_INT_TO_BUCKET[iv]
    return None


def match_issue(issue_id: int, issue: dict, message: str, media_type: Optional[str]) -> Optional[str]:
    """Use one matcher for both the review preview and the executing handler."""
    if cfg.ISSUE_TYPE_AS_BUCKET:
        return _bucket_from_issue_type(issue)
    # A reply identifies copies. It must not change the original action or widen its scope.
    pending = _PENDING_INSTANCE_CLARIFICATION.get(issue_id)
    if pending:
        return pending.get("bucket")
    return _bucket_for(message, media_type)


def _to_int_or_none(val) -> Optional[int]:
    try:
        if isinstance(val, bool):
            return None
        if isinstance(val, int):
            return val
        if isinstance(val, float):
            return int(val)
        if isinstance(val, str):
            s = val.strip()
            # Skip template placeholders
            if s.startswith("{{") and s.endswith("}}"):
                return None
            # Skip empty or placeholder values
            if s in ("", "null", "undefined", "None"):
                return None
            # Extract first number found
            m = re.search(r"\d+", s)
            if m:
                num = int(m.group())
                # Sanity check - seasons shouldn't be > 100, episodes shouldn't be > 1000
                if num > 1000:
                    return None
                return num
            return None
    except Exception:
        return None
    return None

def _key_looks_like(name: str, want: str) -> bool:
    n = name.lower()
    if want == "season":
        return ("season" in n) and ("reason" not in n)
    if want == "episode":
        return "episode" in n
    return False

def _maybe_int_from_obj(v: Any) -> Optional[int]:
    if isinstance(v, dict):
        for _, v2 in v.items():
            iv = _to_int_or_none(v2)
            if iv is not None:
                return iv
    return _to_int_or_none(v)

def _walk_for_season_episode(o: Any) -> Tuple[Optional[int], Optional[int]]:
    s_found: Optional[int] = None
    e_found: Optional[int] = None
    def _walk(node: Any):
        nonlocal s_found, e_found
        if node is None or (s_found is not None and e_found is not None):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                # Be more specific about what keys we accept
                if s_found is None and _key_looks_like(k, "season"):
                    sv = _maybe_int_from_obj(v)
                    # Sanity check: seasons should be 1-50
                    if sv is not None and 1 <= sv <= 50:
                        s_found = sv
                if e_found is None and _key_looks_like(k, "episode"):
                    ev = _maybe_int_from_obj(v)
                    # Sanity check: episodes should be 1-999, not series IDs (which are often 100+)
                    if ev is not None and 1 <= ev <= 999:
                        # Additional check: if this looks like a series ID (>100), skip it
                        if ev > 100 and k.lower() in ["id", "seriesid", "series_id"]:
                            continue
                        e_found = ev
                _walk(v)
        elif isinstance(node, list):
            for it in node:
                _walk(it)
    _walk(o)
    return s_found, e_found

def _extract_season_episode_from_text(text: str) -> Tuple[Optional[int], Optional[int]]:
    m = re.search(r"[Ss](\d{1,3})[Ee](\d{1,3})", text or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    sm = re.search(r"Season\s+(\d{1,3})", text or "", re.IGNORECASE)
    em = re.search(r"Episode\s+(\d{1,3})", text or "", re.IGNORECASE)
    return (int(sm.group(1)) if sm else None, int(em.group(1)) if em else None)

# In-memory cooldown to avoid loops
_COOLDOWN: Dict[int, float] = {}
_COOLDOWN_SEC = int(os.getenv("REMEDIARR_ISSUE_COOLDOWN_SEC", "90"))

def _under_cooldown(issue_id: int) -> bool:
    import time
    now = time.time()
    ts = _COOLDOWN.get(issue_id, 0)
    if now < ts:
        rem = int(ts - now)
        log.info("Issue %s under cooldown (%ss remaining) — skipping.", issue_id, rem)
        return True
    return False

def _bump_cooldown(issue_id: int) -> None:
    import time
    _COOLDOWN[issue_id] = time.time() + _COOLDOWN_SEC

_ALL_EPISODES_SENTINELS = {"all episodes", "all", "0", ""}

def _is_all_episodes(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (int, float)) and int(value) == 0:
        return True
    if isinstance(value, str) and value.strip().lower() in _ALL_EPISODES_SENTINELS:
        return True
    return False

# Local movie and series IDs can collide across instances. Keep each library's
# pending records together so grouped episodes and individual reports can share
# the same import without ever matching a different server.
_PENDING_IMPORTS: episode_groups.Pending = {}
_PENDING_MOVIE_IMPORTS: Dict[int, Dict[str, Any]] = {}
_EXTRA_IMPORTS: dict[tuple[str, int], dict] = {}


def pending_imports(service: str, instance: int) -> dict:
    if instance == 0:
        return _PENDING_MOVIE_IMPORTS if service == "radarr" else _PENDING_IMPORTS
    return _EXTRA_IMPORTS.setdefault((service, instance), {})


# A quality-only reply needs the original keyword bucket and episode selection.
_PENDING_INSTANCE_CLARIFICATION: Dict[int, Dict[str, Any]] = {}


def _clarification_target(issue: dict) -> str:
    """Do not carry an old action across a library remap or a changed report."""
    media = issue.get("media") or {}
    context = _extract_issue_context(issue)
    service = "radarr" if context["media_type"] == "movie" else "sonarr"
    libraries = configured_instances(service)
    target = [
        cfg.SEERR_URL, service, issue.get("id"), issue.get("createdAt"), issue.get("issueType"),
        media.get("id"), media.get("tmdbId"), media.get("tvdbId"),
        issue.get("problemSeason", context["season"]), issue.get("problemEpisode", context["episode"]),
    ]
    for field in ("serviceId", "serviceId4k"):
        index = _as_instance_index(media.get(field))
        library = libraries.get(index)
        target.append([index, library.base if library else None, getattr(library, "quality", None)])
    return hashlib.sha256(json.dumps(target).encode()).hexdigest()


def is_quality_reply(number: int, message: str) -> bool:
    """Ignore bot comments and unrelated issues before acquiring the runtime lock."""
    return bool(number in _PENDING_INSTANCE_CLARIFICATION and message.strip() and not is_our_comment(message))


def _reply_key(issue: dict, message: str) -> str:
    # Seerr can deliver a notification more than once. Use the verified comment
    # ID when available and distinguish separate replies with identical wording.
    comments = issue.get("comments") or []
    for position in range(len(comments) - 1, -1, -1):
        comment = comments[position]
        body = (comment.get("message") or comment.get("text") or "").strip()
        if body == message:
            identity = comment.get("id") or comment.get("createdAt") or position
            break
    else:
        identity = None
    return hashlib.sha256(json.dumps([identity, message]).encode()).hexdigest()


async def _prompt(number: int, issue: dict, message: str, *, repeat: bool) -> None:
    pending = _PENDING_INSTANCE_CLARIFICATION[number]
    key = _reply_key(issue, message)
    if pending.get("asked") == key:
        return
    if COMMENT_ON_ACTION:
        media = issue.get("media") or {}
        title = media.get("title") or media.get("name") or "this title"
        question = f"Which version of {title} is affected?"
        if repeat:
            question = "I couldn't tell which version you meant. No files have been changed."
        await jelly_comment(
            number,
            f"{PREFIX} {question} Please reply with one word.\n\n"
            "- HD (standard or 1080p)\n"
            "- 4K (UHD or 2160p)\n"
            "- Both (HD and 4K)",
        )
    pending["asked"] = key


async def check_quality_reply(number: int, issue: dict, message: str) -> bool:
    """Only a verified, unambiguous answer can proceed to review or processing."""
    pending = _PENDING_INSTANCE_CLARIFICATION.get(number)
    if not pending or pending.get("target") != _clarification_target(issue):
        return False
    if str(issue.get("status")).lower() not in ("open", "1"):
        return False
    current = _extract_issue_context(issue)["last_human_comment"]
    if not is_quality_reply(number, current) or current != message.strip():
        return False
    if pending.get("asked") == _reply_key(issue, current):
        return False
    if _quality_hint_from_text(current, reply=True) in ("standard", "4k", "both"):
        return True
    await _prompt(number, issue, current, repeat=True)
    return False


def has_pending_imports() -> bool:
    return bool(_PENDING_IMPORTS or _PENDING_MOVIE_IMPORTS or any(_EXTRA_IMPORTS.values()))


def _completed_imports(service: str, imported: set[int]) -> list[int]:
    """One issue can be waiting for several files across both libraries."""
    remaining = imported.copy()
    stores = [pending_imports(service, 0)]
    stores.extend(store for (kind, _), store in _EXTRA_IMPORTS.items() if kind == service)
    for store in stores:
        for entry in store.values():
            remaining.difference_update(entry["issue_ids"])
    return sorted(remaining)


def _register_pending_import(series_id: int, season: int, episode: int,
                             issue_id: int, title: str, instance: int = 0) -> bool:
    """Arm an issue to be closed when Sonarr imports (series_id, season, episode).

    Returns True if this is the first issue waiting on that episode (the caller
    should delete + re-search), or False if a remediation for the same episode is
    already in flight (the caller should NOT re-delete/re-search the in-progress
    download — just merge this issue_id; all waiting issues close on the import).
    """
    key = (series_id, season, episode)
    store = pending_imports("sonarr", instance)
    existing = store.get(key)
    if existing is None:
        store[key] = {"issue_ids": {issue_id}, "title": title}
        fresh = True
    else:
        existing["issue_ids"].add(issue_id)
        fresh = False
    log.info("Awaiting Sonarr import to confirm issue %s (%s S%02dE%02d) — %s; %d episode(s) pending",
             issue_id, title, season, episode,
             "new remediation" if fresh else "merged into in-flight remediation",
             len(store))
    return fresh

def _sonarr_import_keys(payload: Dict[str, Any]) -> List[Tuple[int, int, int]]:
    """Extract (series_id, season, episode) keys from a Sonarr Connect webhook.

    Any "Download" import yields keys — a fresh import OR an upgrade. A new file
    landing for a pending episode is a plausible fix regardless of why; and since
    our remediation deletes first, the normal replacement lands as a fresh import,
    so an upgrade event only ever matches a pending entry whose episode already
    has a file — i.e. it usefully backstops a missed fresh-import webhook. Other
    events (Test, Grab, Rename, health, etc.) yield none so the endpoint no-ops.
    """
    if (payload.get("eventType") or "") != "Download":
        return []
    series = payload.get("series") or {}
    sid = series.get("id") if isinstance(series, dict) else None
    if type(sid) is not int or sid < 1:
        return []
    keys: List[Tuple[int, int, int]] = []
    episodes = payload.get("episodes")
    if not isinstance(episodes, list):
        return []
    for ep in episodes:
        if not isinstance(ep, dict):
            continue
        s = ep.get("seasonNumber")
        e = ep.get("episodeNumber")
        if type(s) is int and type(e) is int:
            keys.append((sid, s, e))
    return keys


def _register_pending_movie_import(movie_id: int, issue_id: int, title: str, instance: int = 0) -> bool:
    """Arm an issue to be closed when Radarr imports movie_id.

    Returns True if this is the first issue waiting on that movie (caller should
    delete + re-search), False if a remediation is already in flight (caller should
    skip delete/search and just attach this issue_id to the existing entry).
    """
    store = pending_imports("radarr", instance)
    existing = store.get(movie_id)
    if existing is None:
        store[movie_id] = {"issue_ids": {issue_id}, "title": title}
        fresh = True
    else:
        existing["issue_ids"].add(issue_id)
        fresh = False
    log.info("Awaiting Radarr import to confirm issue %s (%s) — %s; %d movie(s) pending",
             issue_id, title,
             "new remediation" if fresh else "merged into in-flight remediation",
             len(store))
    return fresh

def _radarr_import_movie_id(payload: Dict[str, Any]) -> Optional[int]:
    """Extract the Radarr movie id from a Radarr Connect webhook payload.

    Returns the id on any Download event (fresh import or upgrade); returns None
    for all other event types (Test, Grab, Rename, Health, etc.) so the endpoint
    no-ops cleanly.
    """
    if (payload.get("eventType") or "") != "Download":
        return None
    movie = payload.get("movie") or {}
    mid = movie.get("id") if isinstance(movie, dict) else None
    if type(mid) is not int or mid < 1:
        return None
    return mid


async def _tv_episode_from_payload(payload: Dict[str, Any], instance: int = 0) -> Tuple[int, Dict[str, Any], int, int]:
    """Returns (series_id, series, season, episode) where episode=0 means all episodes in season."""
    issue = payload.get("issue") or {}
    media = payload.get("media") or {}
    comment = payload.get("comment") or {}

    tvdb_id = media.get("tvdbId") or media.get("tvdbid")
    if not tvdb_id:
        raise ValueError("Missing tvdbId")

    # Try explicit keys first - handle both string and int values
    season_candidates = [
        issue.get("problemSeason"),  # This is the correct field name!
        issue.get("affected_season"),
        issue.get("affectedSeason"),
        media.get("seasonNumber"),
        media.get("season")
    ]
    episode_candidates = [
        issue.get("problemEpisode"),  # This is the correct field name!
        issue.get("affected_episode"),
        issue.get("affectedEpisode"),
        media.get("episodeNumber"),
        media.get("episode")
    ]

    season = None
    episode = None
    all_episodes_in_season = False

    # Preserve an explicit zero. A missing issue field may still be supplied
    # by Seerr's notification extras as media.episodeNumber.
    raw_episode = next((v for v in episode_candidates if v is not None), None)
    if _is_all_episodes(raw_episode):
        all_episodes_in_season = True

    # Extract season
    for candidate in season_candidates:
        if candidate is not None:
            # Handle string values that might be numbers
            if isinstance(candidate, str):
                candidate = candidate.strip()
                if candidate and not candidate.startswith("{{"):
                    try:
                        season = int(candidate)
                        break
                    except ValueError:
                        continue
            elif isinstance(candidate, (int, float)):
                season = int(candidate)
                break

    # Extract episode (skip if already flagged as all-episodes)
    if not all_episodes_in_season:
        for candidate in episode_candidates:
            if candidate is not None:
                if isinstance(candidate, str):
                    candidate = candidate.strip()
                    if candidate and not candidate.startswith("{{"):
                        try:
                            episode = int(candidate)
                            break
                        except ValueError:
                            continue
                elif isinstance(candidate, (int, float)):
                    episode = int(candidate)
                    break

    log.info("After explicit extraction: season=%s, episode=%s, all_episodes=%s", season, episode, all_episodes_in_season)

    if not all_episodes_in_season:
        # If we got both from explicit extraction, skip fallbacks
        if season is not None and episode is not None:
            log.info("Found season/episode from explicit extraction: S%02dE%02d", season, episode)
        else:
            # Fallback: parse from text
            if season is None or episode is None:
                text = " ".join([
                    str(payload.get("subject") or ""),
                    str(issue.get("issue_type") or ""),
                    str(issue.get("issue_status") or ""),
                    str(payload.get("message") or ""),
                    str(comment.get("comment_message") or ""),
                    str(comment.get("message") or "")
                ])
                s2, e2 = _extract_season_episode_from_text(text)
                season = season if season is not None else s2
                episode = episode if episode is not None else e2
                if s2 or e2:
                    log.info("After text parsing: season=%s, episode=%s", season, episode)

            # Fallback: walk the entire payload for season/episode
            if season is None or episode is None:
                s3, e3 = _walk_for_season_episode(payload)
                season = season if season is not None else s3
                episode = episode if episode is not None else e3
                if s3 or e3:
                    log.info("After payload walk: season=%s, episode=%s", season, episode)

    # Get series from Sonarr
    series = await S.get_series_by_tvdb(int(tvdb_id), instance=instance)
    if not series:
        raise ValueError("Series not found in Sonarr")

    # Require explicit scopes for UI reports, confirmed replacements and search-only mode.
    # Do not turn a whole-show report into a season job based on current files.
    if ((cfg.WEB_UI_ENABLED or cfg.CONFIRM_REPLACEMENT_IMPORT or cfg.SEARCH_ONLY) and season in (None, 0)
            and (all_episodes_in_season or episode is None)):
        raise AllSeasonsAmbiguousError(None, series.get("title") or f"Series {series['id']}")

    # --- "All Seasons" sentinel (problemSeason=0) ---
    # The reporter sends season=0 both when the user picks "All Seasons" AND
    # when they report a specific episode within season 0 ("Specials") — the
    # payload alone can't tell these apart. Only treat it as the "All Seasons"
    # sentinel when there's no specific episode number attached; a real
    # Specials episode report (season=0, episode=<N>) falls through untouched
    # and is handled like any other specific-episode report.
    if season == 0 and (all_episodes_in_season or episode is None):
        title = series.get("title") or f"Series {series['id']}"
        # That could mean deleting every episode file on disk — too destructive
        # to do blindly. Instead, look at how many seasons actually have files:
        #   1 season  → auto-target that one
        #   >1 season → refuse and leave a comment explaining why
        #   0 seasons → nothing to fix, comment + close
        seasons_with_files = await S.get_seasons_with_files(series["id"], instance=instance)
        if len(seasons_with_files) == 1:
            season = next(iter(seasons_with_files))
            log.info(
                "All Seasons selected for '%s' but only season %s has files — auto-targeting",
                title, season,
            )
        else:
            raise AllSeasonsAmbiguousError(len(seasons_with_files), title)

    if season is None:
        raise ValueError("Missing season number after all extraction attempts")

    # Sanity check season. 0 is allowed through here: it can only still be 0
    # at this point if it's a genuine Specials report that skipped the
    # "All Seasons" sentinel block above (that block always either
    # reassigns season to a real number or raises before reaching here).
    if season < 0 or season > 50:
        raise ValueError(f"Invalid season number: {season}")

    # All-episodes path: return episode=0 as sentinel
    if all_episodes_in_season or episode is None:
        log.info("All-episodes mode for series %s season %s", series["id"], season)
        return series["id"], series, int(season), 0

    if episode < 1 or episode > 1000:
        raise ValueError(f"Invalid episode number: {episode}")

    return series["id"], series, int(season), int(episode)

def _is_bazarr_enabled() -> bool:
    """Check if Bazarr is configured and enabled."""
    return bool(cfg.BAZARR_URL and cfg.BAZARR_API_KEY)

async def _handle_subtitle_with_bazarr(issue_id: int, media_type: str, media_id: int, title: str, 
                                      season: Optional[int] = None, episode: Optional[int] = None) -> bool:
    """Handle subtitle issues using Bazarr. Returns True if handled successfully."""
    if not _is_bazarr_enabled():
        return False
    
    try:
        if media_type == "movie":
            # Get Radarr movie ID and find corresponding Bazarr movie
            bazarr_movie = await B.get_movie_by_radarr_id(media_id)
            if not bazarr_movie:
                log.warning("Movie %s not found in Bazarr", media_id)
                return False
            
            bazarr_id = bazarr_movie.get("id")
            if not bazarr_id:
                log.warning("Bazarr movie missing ID: %s", bazarr_movie)
                return False
            
            # Delete existing subtitles and trigger new search
            deleted = await B.delete_movie_subtitles(bazarr_id)
            log.info("Deleted %s subtitle files for movie %s", deleted, bazarr_id)
            
            success = await B.search_movie_subtitles(bazarr_id)
            if success:
                msg = f"{title}: searched for new subtitles using Bazarr"
                if COMMENT_ON_ACTION:
                    await jelly_comment(issue_id, f"{PREFIX} {msg}")
                await notify("Remediarr - Movie Subtitles", msg)
                return True
                
        elif media_type == "tv":
            # Get Sonarr series ID and find corresponding Bazarr series
            bazarr_series = await B.get_series_by_tvdb(media_id)  # Note: this needs TVDB ID, not Sonarr ID
            if not bazarr_series:
                log.warning("Series %s not found in Bazarr", media_id)
                return False
            
            # For TV, we need to find the specific episode in Bazarr
            # This is more complex as we need to match season/episode
            # For now, trigger a general subtitle search for the series
            success = await B.trigger_wanted_search("series")
            if success:
                scope = f"S{season:02d}" if episode is None else f"S{season:02d}E{episode:02d}"
                msg = f"{title} {scope}: searched for new subtitles using Bazarr"
                if COMMENT_ON_ACTION:
                    await jelly_comment(issue_id, f"{PREFIX} {msg}")
                await notify("Remediarr - TV Subtitles", msg)
                return True
                
    except Exception as e:
        log.error("Bazarr subtitle handling failed: %s", e)
        return False
    
    return False


async def _start_copy(plan: copies.Copy, issue_id: int, *, replace: bool, confirm: bool) -> None:
    """Reuse searches already running on this instance, including partial episode overlaps."""
    if plan.season is None:
        if not confirm or _register_pending_movie_import(plan.media_id, issue_id, plan.title, plan.instance):
            await copies.search_movie(plan.media_id, plan.instance, replace=replace)
        return

    fresh = []
    for key, episode_id in plan.episodes.items():
        if not confirm or _register_pending_import(*key, issue_id, plan.title, plan.instance):
            fresh.append(episode_id)
    if fresh:
        whole_season = plan.whole_season and len(fresh) == len(plan.episodes)
        await copies.search_episodes(
            plan.media_id, fresh, plan.instance, replace=replace,
            whole_season=plan.season if whole_season else None,
        )


async def _handle_both(issue_id: int, issue: dict, selected: list[int], bucket: str,
                       message: str, clarification: dict | None) -> dict:
    """Start both searches before sending one acknowledgement or closing the issue."""
    service = "radarr" if _extract_issue_context(issue)["media_type"] == "movie" else "sonarr"
    stores = {index: pending_imports(service, index) for index in selected}
    try:
        plans = await copies.prepare(issue, message, clarification, stores)
    except ValueError as exc:
        log.info("Could not verify both copies for issue %s: %s", issue_id, exc)
        plans = []
    if len(plans) != 2:
        if COMMENT_ON_ACTION:
            await jelly_comment(issue_id, f"{PREFIX} I couldn't verify both versions. No files changed.")
        return {"ok": True, "detail": "ignored: could not verify both copies"}

    replace = bucket in REPLACE_BUCKETS
    confirm = cfg.CONFIRM_REPLACEMENT_IMPORT and replace
    if replace:
        for plan in plans:
            pending = stores[plan.instance] if confirm else {}
            if plan.season is None:
                fresh = [] if plan.media_id in pending else [plan.media_id]
            else:
                fresh = [number for key, number in plan.episodes.items() if key not in pending]
            cooldown.check(service, plan.instance, fresh)

    try:
        for plan in plans:
            await _start_copy(plan, issue_id, replace=replace, confirm=confirm)
    except (Exception, asyncio.CancelledError):
        # An import from a successful first search cannot resolve a failed second one.
        if confirm:
            for store in stores.values():
                episode_groups.withdraw(store, list(store), issue_id)
        _bump_cooldown(issue_id)
        raise

    _bump_cooldown(issue_id)
    label = f"{plans[0].title} (HD and 4K)"
    if not replace:
        await _acknowledge_search(issue_id, label)
    else:
        status = f"Requested replacements for both versions of {plans[0].title}."
        if confirm:
            status += " Waiting for both imports."
        if COMMENT_ON_ACTION:
            await jelly_comment(issue_id, f"{PREFIX} {status}")
        if CLOSE_ISSUES and not confirm:
            await jelly_close(issue_id)
        await notify("Remediarr", status)
    return {"ok": True, "detail": f"both versions handled: {bucket}"}


async def _acknowledge_search(issue_id: int, label: str) -> None:
    message = f"{label}: requested a search. Remediarr kept the current files."
    if COMMENT_ON_ACTION:
        await jelly_comment(issue_id, f"{PREFIX} {message}")
    if CLOSE_ISSUES:
        await jelly_close(issue_id)
    await notify("Remediarr - Search", message)


async def _handle_movie(issue_id: int, movie: Dict[str, Any], bucket: str, instance: int = 0) -> None:
    movie_id = movie["id"]
    title = movie.get("title") or f"Movie {movie_id}"
    
    # Handle subtitle issues with Bazarr if enabled and configured
    if bucket == "subtitle":
        bazarr_handled = await _handle_subtitle_with_bazarr(issue_id, "movie", movie_id, title)
        if bazarr_handled:
            # Close issue if Bazarr handled it successfully
            if CLOSE_ISSUES:
                closed = await jelly_close(issue_id)
                log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")
            return
        
        # Fall back to traditional approach if Bazarr not available or failed
        log.info("Falling back to traditional subtitle handling for movie %s", movie_id)
    
    # Confirm-import mode applies only to replace buckets (audio/video/subtitle/wrong).
    # "other"/search-only and Bazarr-handled subtitle fixes always close at action time.
    confirm = cfg.CONFIRM_REPLACEMENT_IMPORT and bucket in REPLACE_BUCKETS
    already_pending = confirm and movie_id in pending_imports("radarr", instance)

    if not already_pending:
        await copies.search_movie(movie_id, instance, replace=bucket in REPLACE_BUCKETS)

    # Confirm-import mode: register the issue as pending and post an interim comment.
    # The Radarr "On Import" webhook (handle_radarr_import) finalizes it once the
    # replacement is actually on disk.
    if confirm:
        _register_pending_movie_import(movie_id, issue_id, title, instance)
        if COMMENT_ON_ACTION:
            msg = MSG_MOVIE_SEARCHING.format(title=title)
            await jelly_comment(issue_id, f"{PREFIX} {msg}")
        await notify("Remediarr - Movie", f"{title}: re-download started; awaiting import")
        return

    if bucket == "other":
        return await _acknowledge_search(issue_id, title)

    # Default: comment success + close at search time.
    msg = MSG_MOVIE_SUCCESS.format(title=title)
    if COMMENT_ON_ACTION:
        await jelly_comment(issue_id, f"{PREFIX} {msg}")
    if CLOSE_ISSUES:
        closed = await jelly_close(issue_id)
        log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")

    await notify("Remediarr - Movie", f"{title}: fixed")

async def _confirm_tv_group(issue_id: int, series: Dict[str, Any], season: int,
                            episodes: Optional[List[int]], instance: int) -> bool:
    """Register one issue against all selected episode keys before launching a search."""
    series_id = series["id"]
    title = series.get("title") or f"Series {series_id}"
    rows = await S.list_episodes(series_id, instance=instance)
    store = pending_imports("sonarr", instance)
    targets = episode_groups.select_targets(series_id, season, episodes, rows, store)
    if not targets:
        if COMMENT_ON_ACTION:
            await jelly_comment(issue_id, f"{PREFIX} Check the reported episodes in Sonarr. No files changed.")
        return False

    plan = copies.Copy(instance, series_id, title, season, targets, episodes is None)
    try:
        await _start_copy(plan, issue_id, replace=True, confirm=True)
    except (Exception, asyncio.CancelledError):
        episode_groups.withdraw(store, targets, issue_id)
        raise

    noun = "episode" if len(targets) == 1 else "episodes"
    message = f"{title} S{season:02d}: waiting for Sonarr to import {len(targets)} {noun}."
    if COMMENT_ON_ACTION:
        await jelly_comment(issue_id, f"{PREFIX} {message}")
    await notify("Remediarr - TV", message)
    return True


async def _tv_subtitles(issue_id: int, series: Dict[str, Any], season: int,
                        episode: Optional[int] = None) -> bool:
    """A successful Bazarr search has no episode import to await."""
    tvdb_id = series.get("tvdbId")
    title = series.get("title") or f"Series {series['id']}"
    if not tvdb_id or not await _handle_subtitle_with_bazarr(issue_id, "tv", tvdb_id, title, season, episode):
        return False
    if CLOSE_ISSUES:
        await jelly_close(issue_id)
    return True


async def _handle_tv_specific_episodes(issue_id: int, series: Dict[str, Any], season: int,
                                       episodes: List[int], bucket: str, instance: int = 0) -> bool:
    series_id = series["id"]
    title = series.get("title") or f"Series {series_id}"

    if cfg.CONFIRM_REPLACEMENT_IMPORT and bucket != "other":
        if bucket == "subtitle" and await _tv_subtitles(issue_id, series, season):
            return True
        return await _confirm_tv_group(issue_id, series, season, episodes, instance)

    all_episode_ids: List[int] = []
    handled_eps: List[Tuple[int, List[int]]] = []

    for ep_num in episodes:
        ep_ids = await S.episode_ids_for(series_id, season, ep_num, instance=instance)
        if not ep_ids:
            log.info("No episode file in Sonarr for S%02dE%02d, skipping", season, ep_num)
            continue
        all_episode_ids.extend(ep_ids)
        handled_eps.append((ep_num, ep_ids))

    if not handled_eps:
        log.info("No matching episode files found in Sonarr for S%02d eps %s", season, episodes)
        return False

    with cooldown.guard("sonarr", instance, all_episode_ids if bucket in REPLACE_BUCKETS else []):
        if bucket in REPLACE_BUCKETS:
            # Blocklist all reported episodes in ONE pass before deleting: episodes from
            # the same season pack share a downloadId, and marking that grab failed twice
            # would double-blocklist it and fire a second redownload.
            await copies.blocklist_episodes(series_id, all_episode_ids, instance=instance)
            for ep_num, ep_ids in handled_eps:
                # One episode's delete failing (e.g. a Sonarr timeout) shouldn't abort
                # the whole batch — every other episode here was just blocklisted above,
                # so skipping the rest of the loop on an exception would leave them
                # blocklisted but never actually deleted/re-searched, which is worse
                # than not blocklisting at all.
                try:
                    removed = await S.delete_episodefiles(series_id, ep_ids, instance=instance)
                    log.info("Deleted %s files for S%02dE%02d", removed, season, ep_num)
                except Exception as e:
                    log.warning("Failed to delete files for S%02dE%02d: %s", season, ep_num, e)

        await S.trigger_episode_search(all_episode_ids, instance=instance)

    ep_list = ", ".join(f"E{e:02d}" for e, _ in handled_eps)
    if bucket == "other":
        await _acknowledge_search(issue_id, f"{title} S{season:02d} ({ep_list})")
        return True
    msg = f"{title} S{season:02d} ({ep_list}): replaced files; new downloads grabbed. Closing this issue. If anything's still off, comment and I'll take another pass."
    if COMMENT_ON_ACTION:
        await jelly_comment(issue_id, f"{PREFIX} {msg}")
    if CLOSE_ISSUES:
        closed = await jelly_close(issue_id)
        log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")
    await notify("Remediarr - TV", f"{title} S{season:02d} {ep_list}: fixed")
    return True


async def _handle_tv_season(issue_id: int, series: Dict[str, Any], season: int,
                            bucket: str, instance: int = 0) -> bool:
    series_id = series["id"]
    title = series.get("title") or f"Series {series_id}"

    if bucket == "subtitle" and await _tv_subtitles(issue_id, series, season):
        return True
    if cfg.CONFIRM_REPLACEMENT_IMPORT and bucket != "other":
        return await _confirm_tv_group(issue_id, series, season, None, instance)

    all_ids = []
    if bucket in REPLACE_BUCKETS:
        all_ids = await S.get_all_episode_ids_for_season(series_id, season, instance=instance)
    with cooldown.guard("sonarr", instance, all_ids):
        if bucket in REPLACE_BUCKETS:
            await copies.blocklist_episodes(series_id, all_ids, instance=instance)
            removed = await S.delete_all_episodefiles_for_season(series_id, season, instance=instance)
            log.info("Deleted %s episode files for series %s season %s", removed, series_id, season)
        await S.trigger_season_search(series_id, season, instance=instance)
    log.info("Triggered SeasonSearch for series %s season %s", series_id, season)

    if bucket == "other":
        await _acknowledge_search(issue_id, f"{title} Season {season:02d}")
        return True
    msg = f"{title} Season {season:02d}: replaced files; new downloads grabbed. Closing this issue. If anything's still off, comment and I'll take another pass."
    if COMMENT_ON_ACTION:
        await jelly_comment(issue_id, f"{PREFIX} {msg}")
    if CLOSE_ISSUES:
        closed = await jelly_close(issue_id)
        log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")

    await notify("Remediarr - TV Season", f"{title} Season {season}: fixed")
    return True


async def _handle_tv(issue_id: int, series: Dict[str, Any], season: int, episode: int, episode_ids: List[int], bucket: str, instance: int = 0) -> None:
    series_id = series["id"]
    title = series.get("title") or f"Series {series_id}"
    
    if bucket == "subtitle" and await _tv_subtitles(issue_id, series, season, episode):
        return

    # Confirm-import mode applies only to the replace buckets (audio/video/subtitle):
    # an "other"/search-only bucket replaces nothing, so there's no import to await
    # and it falls through to the normal comment+close below. NB Bazarr-handled
    # subtitle fixes return early above and always close at action time (a Bazarr
    # search produces no Sonarr import to wait for).
    confirm = cfg.CONFIRM_REPLACEMENT_IMPORT and bucket in REPLACE_BUCKETS
    already_pending = confirm and (series_id, season, episode) in pending_imports("sonarr", instance)

    if not already_pending:
        await copies.search_episodes(series_id, episode_ids, instance, replace=bucket in REPLACE_BUCKETS)

    # Confirm-import mode: don't claim success/close yet. Register the issue as
    # pending and post an interim comment; the Sonarr "On Import" webhook
    # (handle_sonarr_import) finalizes it once the replacement is actually on disk.
    if confirm:
        _register_pending_import(series_id, season, episode, issue_id, title, instance)
        if COMMENT_ON_ACTION:
            msg = MSG_TV_SEARCHING.format(title=title, season=season, episode=episode)
            await jelly_comment(issue_id, f"{PREFIX} {msg}")
        await notify("Remediarr - TV", f"{title} S{season:02d}E{episode:02d}: re-download started; awaiting import")
        return

    if bucket == "other":
        return await _acknowledge_search(issue_id, f"{title} S{season:02d}E{episode:02d}")

    # Default: comment success + close at search time.
    msg = MSG_TV_SUCCESS.format(title=title, season=season, episode=episode)
    if COMMENT_ON_ACTION:
        await jelly_comment(issue_id, f"{PREFIX} {msg}")
    if CLOSE_ISSUES:
        closed = await jelly_close(issue_id)
        log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")

    await notify("Remediarr - TV", f"{title} S{season:02d}E{episode:02d}: fixed")

async def handle_sonarr_import(payload: Dict[str, Any], instance: int = 0) -> Dict[str, Any]:
    """Sonarr "On Import" webhook entry (POST /webhook/sonarr).

    Only acts when CONFIRM_REPLACEMENT_IMPORT armed an issue: matches the imported
    episode against the pending map and, on a hit, posts the success comment +
    closes the Seerr issue. Any import with no pending issue is a no-op.
    """
    keys = _sonarr_import_keys(payload)
    if not keys:
        return {"ok": True, "detail": "ignored: not an import event"}

    store = pending_imports("sonarr", instance)
    handled = 0
    for key in dict.fromkeys(keys):
        # Claim the entry atomically (pop) so a duplicate webhook — Sonarr fires
        # both "On Import" and "On Import Complete" for the same file — sees None
        # and no-ops instead of double-closing.
        pending = store.pop(key, None)
        if not pending:
            continue
        _, season, episode = key
        title = pending["title"]
        # Complete a grouped issue only on its last outstanding episode.
        # Single-episode issues sharing this file still finish immediately.
        issue_ids = _completed_imports("sonarr", pending["issue_ids"])
        if not issue_ids:
            handled += 1
            continue
        log.info("Sonarr import confirms %d issue(s) for %s S%02dE%02d, finalizing",
                 len(issue_ids), title, season, episode)
        # Finalize each issue independently: a Seerr error on one (jelly_comment
        # raises on 4xx/5xx) must not drop the others or abort sibling keys. Only
        # the issues that failed get re-armed, so we never lose an issue and never
        # re-close one that already closed.
        failed = set()
        for issue_id in issue_ids:
            try:
                if COMMENT_ON_ACTION:
                    msg = MSG_TV_IMPORTED.format(title=title, season=season, episode=episode)
                    await jelly_comment(issue_id, f"{PREFIX} {msg}")
                if CLOSE_ISSUES:
                    closed = await jelly_close(issue_id)
                    if not closed:
                        failed.add(issue_id)
                    log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")
            except Exception as e:
                log.warning("Finalize failed for issue %s (%s S%02dE%02d); re-arming: %s",
                            issue_id, title, season, episode, e)
                failed.add(issue_id)
        if failed:
            entry = store.setdefault(key, {"issue_ids": set(), "title": title})
            entry["issue_ids"].update(failed)
        if len(failed) < len(issue_ids):
            await notify("Remediarr - TV", f"{title} S{season:02d}E{episode:02d}: replacement imported")
            handled += 1

    if handled:
        return {"ok": True, "detail": f"import handled: {handled}"}
    return {"ok": True, "detail": "ignored: no pending issue for this import"}

async def handle_radarr_import(payload: Dict[str, Any], instance: int = 0) -> Dict[str, Any]:
    """Radarr "On Import" webhook entry (POST /webhook/radarr).

    Only acts when CONFIRM_REPLACEMENT_IMPORT armed an issue: matches the imported
    movie against the pending map and, on a hit, posts the success comment +
    closes the Seerr issue. Any import with no pending issue is a no-op.
    """
    movie_id = _radarr_import_movie_id(payload)
    if movie_id is None:
        return {"ok": True, "detail": "ignored: not an import event"}

    store = pending_imports("radarr", instance)
    pending = store.pop(movie_id, None)
    if not pending:
        return {"ok": True, "detail": "ignored: no pending issue for this import"}

    title = pending["title"]
    issue_ids = _completed_imports("radarr", pending["issue_ids"])
    if not issue_ids:
        return {"ok": True, "detail": "import handled: waiting for another copy"}
    log.info("Radarr import confirms %d issue(s) for %s — finalizing", len(issue_ids), title)

    failed = set()
    for issue_id in issue_ids:
        try:
            if COMMENT_ON_ACTION:
                msg = MSG_MOVIE_IMPORTED.format(title=title)
                await jelly_comment(issue_id, f"{PREFIX} {msg}")
            if CLOSE_ISSUES:
                closed = await jelly_close(issue_id)
                if not closed:
                    failed.add(issue_id)
                log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")
        except Exception as e:
            log.warning("Finalize failed for issue %s (%s); re-arming: %s", issue_id, title, e)
            failed.add(issue_id)

    if failed:
        entry = store.setdefault(movie_id, {"issue_ids": set(), "title": title})
        entry["issue_ids"].update(failed)
    if len(failed) < len(issue_ids):
        await notify("Remediarr - Movie", f"{title}: replacement imported")
        return {"ok": True, "detail": "import handled"}
    return {"ok": True, "detail": "ignored: all finalizations failed; re-armed"}

async def handle_jellyseerr(payload: Dict[str, Any], *,
                           verified_issue: Optional[dict] = None) -> Dict[str, Any]:
    """Allow the web reviewer to pin both the target and comment to its verified Seerr response."""
    # Issue id (from payload or fail)
    raw_issue = (payload.get("issue") or {})
    issue_id = raw_issue.get("issue_id") or payload.get("issue_id")
    try:
        issue_id = int(issue_id)
    except Exception:
        issue_id = None

    if not issue_id:
        log.info("Webhook missing issue_id; ignoring. Payload keys: %s", list(payload.keys()))
        return {"ok": True, "detail": "ignored: no issue_id"}

    log.info("Processing issue %s", issue_id)

    try:
        return await _process_issue(issue_id, payload, verified_issue)
    except cooldown.RecentReplacement:
        _bump_cooldown(issue_id)
        if COMMENT_ON_ACTION:
            await jelly_comment(
                issue_id,
                f"{PREFIX} Another report recently triggered a replacement for this file. "
                "I've left this issue open without starting another search.",
            )
        return {"ok": True, "detail": "ignored: recent replacement"}


async def _process_issue(issue_id: int, payload: dict, verified_issue: dict | None) -> dict:
    # Skip if issue is already resolved to prevent processing resolved issue webhooks
    if (payload.get("issue") or {}).get("issue_status") == "RESOLVED":
        log.info("Issue %s already resolved, skipping", issue_id)
        return {"ok": True, "detail": "ignored: issue already resolved"}

    # Fetch the full issue details and merge with payload
    issue = verified_issue if verified_issue is not None else await jelly_fetch_issue(issue_id)
    
    if payload.get("notification_type") == "ISSUE_COMMENT":
        reply = (payload.get("comment") or {}).get("comment_message", "")
        if not await check_quality_reply(issue_id, issue, reply):
            return {"ok": True, "detail": "ignored: no matching quality reply"}
        # Do not use unverified notification fields to select a library or episode.
        verified_issue = issue
        payload = {"issue": {"issue_id": issue_id}}

    # Create enriched payload with both original payload and fetched issue data
    enriched_payload = {
        **payload,
        "issue": {**(payload.get("issue") or {}), **issue},
        "media": {**(payload.get("media") or {}), **(issue.get("media") or {})},
    }
    
    # A stale notification cannot supply an extra service ID absent from Seerr.
    if issue.get("media"):
        for name in ("serviceId", "serviceId4k"):
            enriched_payload["media"][name] = issue["media"].get(name)

    # Restrict standalone webhooks too. Without an explicit filter, older
    # Seerr payloads that omit issueType remain valid for keyword matching.
    allowed_types = {n.strip() for n in cfg.ISSUE_TYPES.split(",")}
    restricted = allowed_types != {"1", "2", "3", "4"}
    if restricted and str(issue.get("issueType")) not in allowed_types:
        return {"ok": True, "detail": "ignored: issue type disabled"}

    # Extract canonical context from enriched data
    media = enriched_payload.get("media") or {}
    media_type = (media.get("mediaType") or media.get("type") or "").lower()
    tmdb = media.get("tmdbId")
    tvdb = media.get("tvdbId")

    log.info("Issue context: media_type=%s, tmdb=%s, tvdb=%s", media_type, tmdb, tvdb)

    # Last human comment & bucket
    if verified_issue is None:
        last = await jelly_last_human_comment(issue_id)
    else:
        last = _extract_issue_context(verified_issue)["last_human_comment"]
    log.info("Jellyseerr: last human comment on issue %s: %r", issue_id, last)
    
    # Skip if our own comment (prevent loops)
    if is_our_comment(last):
        log.info("Last comment is ours; skipping.")
        return {"ok": True, "detail": "ignored: our comment"}
    
    # Skip if this comment was already processed (prevent comment-triggered loops)
    comment_msg = (payload.get("comment") or {}).get("comment_message", "")
    if is_our_comment(comment_msg):
        log.info("Current comment is ours; skipping.")
        return {"ok": True, "detail": "ignored: processing our own comment"}

    # Prefer the authenticated type in reviewed or restricted deployments.
    source = issue if verified_issue is not None or restricted else enriched_payload["issue"]
    bucket = match_issue(issue_id, source, last, media_type)
    log.info("Issue %s matched bucket %s", issue_id, bucket)

    # No bucket → coach the user if coaching is enabled
    if not bucket:
        # In issue-type mode the comment/keywords are irrelevant; don't post the
        # keyword-coaching tip (it would be misleading).
        if cfg.ISSUE_TYPE_AS_BUCKET:
            log.info("Issue-type mode: no usable issue type; no action")
            return {"ok": True, "detail": "ignored: no usable issue type"}
        log.info("No actionable keywords found")
        
        # Coaching: suggest keywords when none match, based on issue type
        if COMMENT_ON_ACTION and issue_id:
            # Get the issue type from the enriched payload
            issue_type = (enriched_payload.get("issue") or {}).get("issue_type", "").lower()
            
            if media_type == "movie":
                if issue_type == "video":
                    keywords = list(MOV_VIDEO)[:5]
                elif issue_type == "audio":
                    keywords = list(MOV_AUDIO)[:5]
                elif issue_type == "subtitle":
                    keywords = list(MOV_SUBS)[:5]
                elif issue_type == "other":
                    keywords = list(MOV_OTHER)[:5]
                else:
                    # If issue type unknown, show a mix but prioritize common ones
                    keywords = list(MOV_VIDEO)[:2] + list(MOV_AUDIO)[:2] + list(MOV_WRONG)[:2]
                    
            elif media_type in ("tv", "series"):
                if issue_type == "video":
                    keywords = list(TV_VIDEO)[:5]
                elif issue_type == "audio":
                    keywords = list(TV_AUDIO)[:5]
                elif issue_type == "subtitle":
                    keywords = list(TV_SUBS)[:5]
                elif issue_type == "other":
                    keywords = list(TV_OTHER)[:5]
                else:
                    # If issue type unknown, show a mix but prioritize common ones
                    keywords = list(TV_VIDEO)[:2] + list(TV_AUDIO)[:2] + list(TV_WRONG)[:2]
            else:
                keywords = ["specific issue keywords"]
            
            if keywords:
                keyword_list = "', '".join(keywords)
                coach_msg = f"{PREFIX} Tip for {issue_type} issues: Include keywords like '{keyword_list}' for automatic fixes."
            else:
                coach_msg = f"{PREFIX} Tip: Include specific {issue_type} issue keywords for automatic fixes."
            
            log.info("Posting coaching comment for missing %s keywords", issue_type)
            await jelly_comment(issue_id, coach_msg)
        
        return {"ok": True, "detail": "ignored: no actionable keywords"}

    # Search-only mode also uses the Other bucket, so check the original match first.
    if bucket == "other" and cfg.MANUAL_OTHER:
        if _under_cooldown(issue_id):
            return {"ok": True, "detail": "ignored: cooldown"}
        _bump_cooldown(issue_id)
        _PENDING_INSTANCE_CLARIFICATION.pop(issue_id, None)
        if COMMENT_ON_ACTION:
            await jelly_comment(issue_id, f"{PREFIX} I've left this issue open for manual investigation. No files changed.")
        await notify("Remediarr - Other", f"Issue #{issue_id} needs manual investigation in Seerr.")
        return {"ok": True, "detail": "ignored: manual investigation"}

    # Apply after keyword/type matching, including a resumed 4K clarification.
    # Search only bypasses both file replacement and Bazarr subtitle deletion.
    if cfg.SEARCH_ONLY:
        bucket = "other"

    clarification = _PENDING_INSTANCE_CLARIFICATION.get(issue_id)
    if clarification and clarification.get("target") and clarification["target"] != _clarification_target(issue):
        return {"ok": True, "detail": "ignored: the issue or library changed"}
    selected, ask = resolve_instances(media, last, reply=bool(clarification))
    if ask:
        pending = clarification or {"bucket": bucket, "target": _clarification_target(issue)}
        if not clarification and media_type in ("tv", "series"):
            season = _to_int_or_none(issue.get("problemSeason", issue.get("affectedSeason")))
            if season is not None:
                try:
                    pending["episodes"] = episode_groups.parse_episodes(last, season)
                except ValueError:
                    return {"ok": True, "detail": "ignored: ambiguous episode list"}
        _PENDING_INSTANCE_CLARIFICATION[issue_id] = pending
        await _prompt(issue_id, issue, last, repeat=bool(clarification))
        return {"ok": True, "detail": "ignored: ambiguous instance, awaiting clarification"}

    if not selected:
        return {"ok": True, "detail": "ignored: invalid or ambiguous Seerr service ID"}

    if any(index != 0 for index in selected) and bucket == "subtitle" and _is_bazarr_enabled():
        return {"ok": True, "detail": "ignored: Bazarr is only connected to the primary library"}

    _PENDING_INSTANCE_CLARIFICATION.pop(issue_id, None)

    # Cooldown guard
    if _under_cooldown(issue_id):
        return {"ok": True, "detail": "ignored: cooldown"}

    if len(selected) == 2:
        return await _handle_both(issue_id, issue, selected, bucket, last, clarification)

    instance = selected[0]

    # === MOVIES ===
    if media_type == "movie":
        if not tmdb:
            log.info("Movie issue lacks TMDB; skipping.")
            return {"ok": True, "detail": "ignored: missing tmdb id"}

        try:
            movie = await R.get_movie_by_tmdb(int(tmdb), instance=instance)
        except InstanceNotConfiguredError as e:
            log.warning("Movie issue %s targets unconfigured Radarr instance %s: %s", issue_id, instance, e)
            if COMMENT_ON_ACTION:
                await jelly_comment(issue_id, f"{PREFIX} This request is on a Radarr instance (index {instance}) "
                                    f"that isn't configured on remediarr — an admin needs to add "
                                    f"RADARR_URL_{instance}/RADARR_API_KEY_{instance}. Leaving this issue open.")
            return {"ok": True, "detail": f"ignored: radarr instance {instance} not configured"}
        if not movie:
            log.info("Radarr: movie not found locally; skipping.")
            return {"ok": True, "detail": "ignored: movie not in radarr"}

        log.info("Processing movie %s (%s) with bucket: %s (instance=%s)", movie["id"], movie.get("title"), bucket, instance)

        await _handle_movie(issue_id, movie, bucket, instance=instance)
        _bump_cooldown(issue_id)
        return {"ok": True, "detail": f"movie handled: {bucket}"}

    # === TV ===
    elif media_type in ("tv", "series"):
        if not tvdb:
            log.info("TV issue missing tvdbId; skipping.")
            return {"ok": True, "detail": "ignored: missing tvdb id"}

        try:
            # Use the robust extraction method from original app.py with enriched payload
            # episode=0 is the sentinel meaning "all episodes in season"
            series_id, series, season, episode = await _tv_episode_from_payload(enriched_payload, instance=instance)
            log.info("Successfully extracted TV context: series_id=%s, S%02d E%s (instance=%s)",
                     series_id, season, "all" if episode == 0 else f"{episode:02d}", instance)
        except InstanceNotConfiguredError as e:
            log.warning("TV issue %s targets unconfigured Sonarr instance %s: %s", issue_id, instance, e)
            if COMMENT_ON_ACTION:
                await jelly_comment(issue_id, f"{PREFIX} This request is on a Sonarr instance (index {instance}) "
                                    f"that isn't configured on remediarr — an admin needs to add "
                                    f"SONARR_URL_{instance}/SONARR_API_KEY_{instance}. Leaving this issue open.")
            return {"ok": True, "detail": f"ignored: sonarr instance {instance} not configured"}
        except AllSeasonsAmbiguousError as e:
            log.info("TV extraction skipped: %s", e)
            if COMMENT_ON_ACTION:
                if e.season_count is None:
                    msg = f"{PREFIX} Please report a specific season or episode of '{e.title}'. No files changed."
                elif e.season_count == 0:
                    msg = (
                        f"{PREFIX} All Seasons was reported for '{e.title}', but no "
                        f"episode files were found on disk — nothing to remediate. If "
                        f"specific episodes are missing, please report the specific "
                        f"season/episode instead."
                    )
                else:
                    msg = (
                        f"{PREFIX} This issue targets **all {e.season_count} seasons** of "
                        f"'{e.title}' — too destructive to remediate automatically. "
                        f"Please file separate issues for specific seasons or episodes."
                    )
                await jelly_comment(issue_id, msg)
            if CLOSE_ISSUES and e.season_count is not None:
                closed = await jelly_close(issue_id)
                log.info("Issue %s close attempt: %s", issue_id, "success" if closed else "failed")
            return {"ok": True, "detail": f"ignored: {e}"}
        except (ValueError, Exception) as e:
            log.info("TV extraction failed: %s", str(e))
            return {"ok": True, "detail": f"ignored: {str(e)}"}

        if episode == 0:
            # An explicit list in the report narrows a season-wide selection.
            text_to_scan = " ".join([
                last,
                str(enriched_payload.get("message") or ""),
                str((enriched_payload.get("issue") or {}).get("message") or ""),
                str((enriched_payload.get("comment") or {}).get("comment_message") or ""),
            ])
            try:
                specific_eps = episode_groups.parse_episodes(text_to_scan, season)
            except ValueError:
                if COMMENT_ON_ACTION:
                    await jelly_comment(issue_id, f"{PREFIX} Please check the season and episode numbers.")
                return {"ok": True, "detail": "ignored: ambiguous episode list"}

            if clarification and clarification.get("episodes"):
                if specific_eps and specific_eps != clarification["episodes"]:
                    return {"ok": True, "detail": "ignored: episode selection changed"}
                specific_eps = clarification["episodes"]

            if specific_eps:
                scope = "specific episodes"
                handled = await _handle_tv_specific_episodes(
                    issue_id, series, season, specific_eps, bucket, instance=instance
                )
            else:
                scope = "season"
                handled = await _handle_tv_season(issue_id, series, season, bucket, instance=instance)
            if not handled:
                return {"ok": True, "detail": "ignored: no matching episode group"}
            _bump_cooldown(issue_id)
            return {"ok": True, "detail": f"tv {scope} handled: {bucket}"}

        episode_ids = await S.episode_ids_for(series_id, season, episode, instance=instance)
        if not episode_ids:
            log.info("Sonarr: no episode ids for S%02dE%02d", season, episode)
            return {"ok": True, "detail": "ignored: episode not present"}

        log.info("Processing TV series %s (%s) S%02dE%02d with bucket: %s",
                 series_id, series.get("title"), season, episode, bucket)

        await _handle_tv(issue_id, series, season, episode, episode_ids, bucket, instance=instance)
        _bump_cooldown(issue_id)
        return {"ok": True, "detail": f"tv handled: {bucket}"}

    log.info("Unknown media_type=%r; ignoring.", media_type)
    return {"ok": True, "detail": "ignored: unknown media_type"}
