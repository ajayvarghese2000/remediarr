"""Coordinate callback setup for the dashboard's saved connections."""

import asyncio
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, field_validator

from app.config import cfg
from app.web import instances, provision, services, settings


class Callback(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    base_url: str
    automatic: bool

    @field_validator("base_url")
    @staticmethod
    def check_url(value: str) -> str:
        base = services.validate_url(value)
        parts = urlsplit(base)
        if parts.hostname in ("0.0.0.0", "::") or parts.path.endswith("/ui") or "/webhook/" in base:
            raise ValueError("Use the Remediarr address reachable from your services.")
        return base


def restore(record: dict) -> None:
    if not record:
        return
    # Explicit environment credentials always take precedence on restart.
    if not cfg.WEBHOOK_HEADER_NAME and not cfg.WEBHOOK_HEADER_VALUE and record.get("secret"):
        cfg.WEBHOOK_HEADER_NAME = "Authorization"
        cfg.WEBHOOK_HEADER_VALUE = record["secret"]
    # Removing an environment secret must never open an authenticated callback.
    if not (cfg.WEBHOOK_HEADER_NAME or "").strip() or not (cfg.WEBHOOK_HEADER_VALUE or "").strip():
        raise RuntimeError("Restore WEBHOOK_HEADER_NAME and WEBHOOK_HEADER_VALUE before starting Remediarr.")


def _generated(record: dict) -> bool:
    return bool(
        record.get("secret")
        and cfg.WEBHOOK_HEADER_NAME == "Authorization"
        and cfg.WEBHOOK_HEADER_VALUE == record["secret"]
    )


def save(value: Callback) -> None:
    record = {"base_url": value.base_url, "automatic": value.automatic}
    previous = settings.read_overlay().get("webhooks", {})
    if (cfg.WEBHOOK_HEADER_NAME or cfg.WEBHOOK_HEADER_VALUE) and not (
        (cfg.WEBHOOK_HEADER_NAME or "").strip() and (cfg.WEBHOOK_HEADER_VALUE or "").strip()
    ):
        raise HTTPException(400, "Set both webhook header variables or clear both before setup.")
    if not cfg.WEBHOOK_HEADER_NAME:
        record["secret"] = secrets.token_urlsafe(32)
    elif _generated(previous):
        record["secret"] = previous["secret"]
    settings.persist("webhooks", record)
    restore(record)


def security() -> dict:
    record = settings.read_overlay().get("webhooks", {})
    return {
        "header": cfg.WEBHOOK_HEADER_NAME if cfg.WEBHOOK_HEADER_VALUE else None,
        "signature": bool(cfg.WEBHOOK_SHARED_SECRET),
        "can_reveal": _generated(record),
        "base_url": record.get("base_url", ""),
        "automatic": record.get("automatic", True),
    }


class Coordinator:
    """Serialize settings writes without blocking test callbacks or issue processing."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.results = {}

    async def update(self, action: str = "auto") -> dict:
        config = security()
        if action == "auto" and (not config["base_url"] or not config["automatic"]):
            self.results = {}
            return {"ok": True, "hooks": {}}
        if not config["base_url"]:
            raise HTTPException(400, "Save the Remediarr URL before setting up webhooks.")
        if not config["header"]:
            raise HTTPException(400, "Configure webhook authentication first.")

        base = config["base_url"] + "/webhook/"
        targets = {}
        results = {}
        if settings.current_url("seerr") and settings.current_key("seerr"):
            if config["signature"]:
                results["seerr"] = {
                    "status": "review",
                    "message": "Seerr needs a signing proxy for HMAC. Check its webhook manually.",
                }
            else:
                targets["seerr"] = ("seerr", settings.current_url("seerr"), settings.current_key("seerr"))

        for address, server in instances.catalogue().items():
            if not server.enabled or not server.key:
                continue
            if not cfg.CONFIRM_REPLACEMENT_IMPORT:
                results[address] = {"status": "skipped", "message": "Waiting for imports is off."}
            else:
                targets[address] = (server.service, server.url, server.key.get_secret_value())

        # Process one server at a time, including when two URLs alias the same host.
        for address, (service, url, key) in targets.items():
            callback = base + ("jellyseerr" if service == "seerr" else address)
            results[address] = await provision.provision(
                service,
                url,
                key,
                callback,
                config["header"],
                cfg.WEBHOOK_HEADER_VALUE,
                create=action != "check",
            )
        self.results = results
        return {"ok": True, "hooks": results}
