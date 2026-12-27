from __future__ import annotations

import asyncio
import hashlib
import hmac

from fastapi import APIRouter, Header, HTTPException, Request

from app.config import cfg
from app.logging import log
from app.webhooks.handlers import (
    configured_instances,
    handle_jellyseerr,
    handle_radarr_import,
    handle_sonarr_import,
)
from app.webhooks.seerr_payload import normalize_payload

router = APIRouter()

# The dashboard has its own runtime lock. In headless mode, keep callbacks
# from consuming the first registration while the second search is starting.
_headless = asyncio.Lock()


async def _payload(req: Request) -> dict | None:
    """Ignore test notifications after authentication, before checking setup."""
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(400, "Invalid webhook JSON.") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected a webhook object.")
    if body.get("eventType") == "Test":
        return None
    return body


def _callback_instance(service: str, instance: int | None) -> int:
    libraries = configured_instances(service)
    if instance is None:
        if len(libraries) != 1:
            raise HTTPException(409, f"Use /webhook/{service}/<Seerr service ID> for this library.")
        return next(iter(libraries))
    if instance not in libraries:
        raise HTTPException(404, f"Unknown or disabled {service.title()} instance.")
    return instance


async def _record(service: str, payload: dict, instance: int | None = None):
    from app.web import activity, settings
    from app.web.runtime import lock

    async with lock:
        if not settings.ready():
            raise HTTPException(503, "Connect Seerr and Radarr or Sonarr first.")
        if service == "seerr":
            return await activity.receive(payload, cfg.WEB_UI_REVIEW)
        return await activity.imported(service, payload, _callback_instance(service, instance))


def _eq(a: str, b: str) -> bool:
    try:
        return hmac.compare_digest(a, b)
    except Exception:
        return False


def _verify_shared_secret(raw: bytes, sig_header: str | None) -> None:
    # Enforce ONLY if a non-empty secret is configured
    secret = (cfg.WEBHOOK_SHARED_SECRET or "").strip()
    if not secret:
        return

    if not sig_header or not sig_header.startswith("sha256="):
        log.warning("Webhook auth failed: missing/invalid X-Jellyseerr-Signature")
        raise HTTPException(status_code=401, detail="Missing/invalid signature")

    provided = sig_header.split("sha256=", 1)[1].strip()
    computed = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

    if not _eq(provided, computed):
        log.warning("Webhook auth failed: signature mismatch")
        raise HTTPException(status_code=401, detail="Signature mismatch")


def _verify_header(req: Request) -> None:
    # Enforce ONLY if BOTH name AND value are non-empty
    name = (cfg.WEBHOOK_HEADER_NAME or "").strip()
    value = (cfg.WEBHOOK_HEADER_VALUE or "").strip()
    if not name or not value:
        return

    got = req.headers.get(name, "").strip()
    if not _eq(got, value):
        log.warning("Webhook auth failed: header %s mismatch", name)
        raise HTTPException(status_code=401, detail="Header check failed")


@router.post("/webhook/jellyseerr")
async def jellyseerr_webhook(
    req: Request,
    x_jellyseerr_signature: str | None = Header(default=None),
):
    raw = await req.body()

    # Apply checks (only when actually configured)
    _verify_header(req)
    _verify_shared_secret(raw, x_jellyseerr_signature)

    body = await _payload(req)
    payload = normalize_payload(body) if body is not None else None
    if payload is None:
        return {"ok": True, "detail": "ignored: not an open issue notification"}
    if cfg.WEB_UI_ENABLED:
        return await _record("seerr", payload)
    async with _headless:
        return await handle_jellyseerr(payload)


async def _import_webhook(req: Request, service: str, instance: int | None = None) -> dict:
    # Sonarr and Radarr only support the shared header.
    _verify_header(req)
    payload = await _payload(req)
    if payload is None:
        return {"ok": True, "detail": "ignored: test notification"}
    if cfg.WEB_UI_ENABLED:
        return await _record(service, payload, instance)
    handler = handle_sonarr_import if service == "sonarr" else handle_radarr_import
    async with _headless:
        return await handler(payload, instance=_callback_instance(service, instance))


@router.post("/webhook/sonarr")
async def sonarr_webhook(req: Request):
    return await _import_webhook(req, "sonarr")


@router.post("/webhook/sonarr/{instance:int}")
async def sonarr_instance_webhook(req: Request, instance: int):
    return await _import_webhook(req, "sonarr", instance)


@router.post("/webhook/radarr")
async def radarr_webhook(req: Request):
    return await _import_webhook(req, "radarr")


@router.post("/webhook/radarr/{instance:int}")
async def radarr_instance_webhook(req: Request, instance: int):
    return await _import_webhook(req, "radarr", instance)
