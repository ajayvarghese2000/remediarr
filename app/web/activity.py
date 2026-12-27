"""Review queue and import status for Seerr issues."""

import asyncio
import json
import re
import secrets
import time
from pathlib import Path

from fastapi import HTTPException

from app.config import cfg
from app.services import jellyseerr, storage
from app.web import recovery
from app.web.policy import TITLE_LENGTH, inspect_report, redact, set_status
from app.webhooks import handlers
from app.webhooks.seerr_payload import enrich_issue, parse_id

_LIMIT = 200
_ACTIVE = ("review", "processing", "waiting")
_rows: dict[str, dict] = {}
_storage: Path | None = None

# Fields returned by the dashboard API
_FIELDS = (
    "id",
    "issue",
    "title",
    "poster",
    "media",
    "category",
    "season",
    "episode",
    "message",
    "created",
    "updated",
    "status",
    "detail",
)


def _public(row: dict) -> dict:
    public = {key: row[key] for key in _FIELDS}
    if row.get("_pending"):
        public["remaining"] = len(row["_pending"]["keys"])
    return public


def snapshot() -> list[dict]:
    reports = sorted(_rows.values(), key=lambda row: row["updated"], reverse=True)
    return [_public(row) for row in reports]


def _save() -> None:
    if _storage is None or not cfg.WEB_UI_ENABLED:
        return

    try:
        saved = {"version": 1, "rows": list(_rows.values())}
        if handlers._PENDING_INSTANCE_CLARIFICATION:
            saved["clarifications"] = handlers._PENDING_INSTANCE_CLARIFICATION
        storage.save_json(_storage, saved)
    except OSError as exc:
        raise HTTPException(503, "Cannot save activity. Check the web UI data directory.") from exc


def restore() -> None:
    """Restore the queue and resume tracking outstanding imports."""
    global _storage

    _storage = cfg.WEB_UI_DIR / "web-activity.json" if cfg.WEB_UI_ENABLED else None
    for row in _waiting():
        recovery.discard(row)
    _rows.clear()
    handlers._PENDING_INSTANCE_CLARIFICATION.clear()
    if _storage is None or not _storage.exists():
        return
    history = json.loads(_storage.read_text(encoding="utf-8"))
    if history.get("version") != 1:
        raise ValueError("Unsupported Remediarr activity file version.")

    for issue, pending in history.get("clarifications", {}).items():
        number = parse_id(issue)
        if number and isinstance(pending, dict) and pending.get("target"):
            handlers._PENDING_INSTANCE_CLARIFICATION[number] = pending

    changed = False
    for item in history["rows"][-_LIMIT:]:
        row = _public(item)
        row["_revision"] = item.get("_revision")
        row["_source"] = item.get("_source")
        if row["status"] == "waiting":
            row["_pending"] = item.get("_pending")
            if not row["_source"] or not recovery.rearm(row):
                row.pop("_pending", None)
                set_status(
                    row, "interrupted", "Tracking expired or the service changed. Check the file in Seerr."
                )
        elif row["status"] == "processing":
            set_status(
                row, "interrupted", "Remediarr restarted. Check the current file and issue in Seerr."
            )
        if row["status"] != item["status"]:
            changed = True
        _rows[row["id"]] = row
    if changed:
        _save()


def _add_report(row: dict) -> None:
    # Only discard a completed report when a new entry is required.
    if len(_rows) >= _LIMIT:
        for report_id, report in _rows.items():
            if report["status"] not in _ACTIVE:
                del _rows[report_id]
                if report["issue"] != row["issue"]:
                    handlers._PENDING_INSTANCE_CLARIFICATION.pop(report["issue"], None)
                break
        else:
            raise HTTPException(503, "The review queue is full. Review a report first.")

    _rows[row["id"]] = row


def _new(number: int, payload: dict) -> dict:
    # Keep just the poster filename from a TMDB URL.
    poster = re.fullmatch(
        r"(?:https://image\.tmdb\.org/t/p/(?:w\d+|original))?"
        r"(/[a-zA-Z0-9_-]+\.(?:jpg|png|webp))",
        str(payload.get("image", "")),
    )
    title = payload.get("subject")
    if not isinstance(title, str) or not title.strip():
        title = f"Issue #{number}"
    row = {
        "id": secrets.token_hex(12),
        "issue": number,
        "created": time.time(),
        "title": redact(title, TITLE_LENGTH),
        "poster": poster.group(1) if poster else None,
        "media": "unknown",
        "category": "Other",
        "season": None,
        "episode": None,
        "message": "",
    }
    set_status(row, "processing", "Checking the report in Seerr.")
    return row


def _waiting() -> list[dict]:
    return [r for r in _rows.values() if r["status"] == "waiting"]


def _expire() -> int:
    expired = [row for row in _waiting() if recovery.expired(row)]
    for row in expired:
        recovery.discard(row)
        set_status(row, "interrupted", "Import tracking expired. Check the issue in Seerr.")
    if expired:
        _save()
    return len(expired)


def _waiting_status(row: dict) -> None:
    selected = recovery.selected_instances(row)
    waiting = recovery.waiting_instances(row)
    detail = "Waiting for an import confirmation."
    if len(selected) == 2:
        detail = "Waiting for both HD and 4K imports."
        if len(waiting) == 1:
            if waiting[0] == selected[0]:
                detail = "4K imported. Waiting for HD."
            else:
                detail = "HD imported. Waiting for 4K."
    set_status(row, "waiting", detail)


async def _dispatch(row: dict, issue: dict) -> dict:
    service = "radarr" if row["media"] == "movie" else "sonarr"
    if not set(row["_instances"]).issubset(handlers.configured_instances(service)):
        set_status(row, "ignored", row["detail"])
        _save()
        return {"ok": True, "detail": "ignored: service not configured"}

    # Use the API response for both the review and the search.
    payload = {
        "issue": {"issue_id": row["issue"]},
        "message": jellyseerr._extract_issue_context(issue)["last_human_comment"],
    }
    warning = row["detail"]
    set_status(row, "processing", "Processing with Remediarr.")

    # Save the new status before deleting any files.
    try:
        _save()
    except HTTPException:
        set_status(row, "review", warning)
        raise
    try:
        result = await handlers.handle_jellyseerr(payload, verified_issue=issue)
    except (Exception, asyncio.CancelledError):
        if recovery.capture(row, issue):
            set_status(row, "waiting", "An import is pending. Check the logs for a follow-up error.")
        else:
            set_status(
                row, "failed", "Processing stopped. Check the service logs before taking further action."
            )
        _save()
        raise
    if result.get("detail", "").startswith("ignored"):
        # Keep service errors and file paths in the server log.
        if result["detail"] == "ignored: recent replacement":
            set_status(row, "ignored", "Another report recently triggered a replacement. The issue remains open.")
        elif result["detail"] == "ignored: manual investigation":
            set_status(row, "ignored", "Other report left open for manual investigation in Seerr.")
        elif row["issue"] in handlers._PENDING_INSTANCE_CLARIFICATION:
            set_status(row, "ignored", "Waiting for a reply in Seerr. Choose HD, 4K or Both.")
        elif len(row["_instances"]) == 2:
            set_status(row, "ignored", "Could not verify both versions. Check the report and both libraries.")
        else:
            set_status(row, "ignored", "No action taken. Check the matching rules and service logs.")
    elif recovery.capture(row, issue):
        _waiting_status(row)
    else:
        set_status(row, "handled", "Remediarr processed this report without waiting for an import.")
    _save()
    return result


async def _read_issue(number: int) -> dict:
    issue = await handlers.jelly_fetch_issue(number)
    return await enrich_issue(issue)


async def receive(payload: dict, review: bool) -> dict:
    """Process a new report with the web runtime lock held."""
    source = payload.get("issue") or {}
    if not isinstance(source, dict):
        return {"ok": True, "detail": "ignored: invalid issue"}
    number = parse_id(source.get("issue_id") or payload.get("issue_id"))
    if number is None:
        return {"ok": True, "detail": "ignored: no issue_id"}
    if source.get("issue_status") == "RESOLVED":
        return {"ok": True, "detail": "ignored: issue already resolved"}

    _expire()
    prior = next((r for r in reversed(_rows.values()) if r["issue"] == number), None)
    if prior and prior["status"] in _ACTIVE:
        return {"ok": True, "detail": "ignored: issue already in progress"}

    row = _new(number, payload)
    try:
        issue = await _read_issue(number)
        if payload.get("notification_type") == "ISSUE_COMMENT":
            reply = (payload.get("comment") or {}).get("comment_message", "")
            if not await handlers.check_quality_reply(number, issue, reply):
                # Persist the latest question before accepting a webhook retry.
                _save()
                return {"ok": True, "detail": "ignored: no matching quality reply"}
        inspect_report(row, issue)
    except (Exception, asyncio.CancelledError):
        set_status(row, "failed", "Could not read the issue from Seerr.")
        _add_report(row)
        _save()
        raise

    # Check for duplicate deliveries before removing anything from a full history.
    if prior and prior.get("_revision") == row["_revision"]:
        if review or prior["status"] != "ignored":
            return {"ok": True, "detail": "ignored: duplicate report"}

    _add_report(row)
    if review or row["status"] == "ignored":
        _save()
        return {"ok": True, "detail": "review queued" if row["status"] == "review" else "ignored"}
    return await _dispatch(row, issue)


async def decide(report_id: str, action: str) -> dict:
    """Check the Seerr issue again before processing an approval."""
    row = _rows.get(report_id)
    if action not in ("approve", "dismiss"):
        raise HTTPException(400, "Unknown review action.")
    if not row or row["status"] != "review":
        raise HTTPException(409, "This review is no longer available.")
    if action == "dismiss":
        handlers._PENDING_INSTANCE_CLARIFICATION.pop(row["issue"], None)
        set_status(row, "dismissed", "Dismissed locally. The issue stays open in Seerr.")
        _save()
        return _public(row)

    warning = row["detail"]
    set_status(row, "processing", "Verifying the issue with Seerr.")
    try:
        issue = await _read_issue(row["issue"])
        checked = row.copy()
        inspect_report(checked, issue)
    except (Exception, asyncio.CancelledError) as exc:
        set_status(row, "review", warning)
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise HTTPException(502, "Seerr could not be reached. No action taken. Try again.") from exc
    if checked["status"] != "review":
        row.update(checked)
        _save()
        raise HTTPException(409, row["detail"])
    if checked["_revision"] != row["_revision"]:
        # Invalidate any approval dialogs still open in another tab.
        del _rows[report_id]
        checked["id"] = secrets.token_hex(12)
        _rows[checked["id"]] = checked
        _save()
        raise HTTPException(409, "The report or rules changed. Review the updated details.")

    row.update(checked)
    try:
        await _dispatch(row, issue)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, row["detail"]) from exc
    return _public(row)


async def imported(service: str, payload: dict, instance: int = 0) -> dict:
    """Confirm the issues associated with this movie or episode import."""
    _expire()
    store = handlers.pending_imports(service, instance)
    if service == "sonarr":
        entries = [store.get(key) for key in handlers._sonarr_import_keys(payload)]
        handler = handlers.handle_sonarr_import
    else:
        entries = [store.get(handlers._radarr_import_movie_id(payload))]
        handler = handlers.handle_radarr_import
    issue_ids = set()
    for entry in entries:
        if entry:
            issue_ids.update(entry["issue_ids"])

    relevant = [row for row in _waiting() if row["issue"] in issue_ids]
    for row in relevant:
        try:
            issue = await _read_issue(row["issue"])
            checked = row.copy()
            inspect_report(checked, issue)
        except Exception as exc:
            raise HTTPException(503, "Cannot verify this import with Seerr. Try again.") from exc
        if (
            checked["status"] != "review"
            or checked["_source"] != row["_source"]
            or checked["_instances"] != recovery.selected_instances(row)
            or instance not in recovery.waiting_instances(row)
            or not recovery.route_matches(row)
        ):
            recovery.discard(row)
            set_status(row, "interrupted", "The Seerr issue changed. No automatic closure attempted.")
            _save()
    result = await handler(payload, instance=instance)
    for row in relevant:
        if row["status"] != "waiting":
            continue
        both = len(recovery.selected_instances(row)) == 2
        if recovery.capture(row, None):
            _waiting_status(row)
        elif both:
            set_status(row, "imported", f"{service.title()} confirmed both HD and 4K imports.")
        else:
            set_status(row, "imported", f"{service.title()} confirmed the replacement import.")
    if relevant:
        _save()
    return result


async def reconcile() -> dict:
    """Check outstanding imports against the media managers’ history."""
    expired = _expire()
    rows = _waiting()
    events, errors = await recovery.find(rows)
    for service, instance, event in events:
        try:
            await imported(service, event, instance)
        except Exception:
            errors += 1
    return {
        "confirmed": sum(r["status"] == "imported" for r in rows),
        "waiting": len(_waiting()),
        "expired": expired,
        "errors": errors,
    }
