"""Inspect and create missing webhook connections without editing existing ones."""

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field

import httpx

from app.services.http_client import CertificateFileError, service_client
from app.web.services import validate_url

_ISSUE_EVENTS = 256 | 512 | 2048  # ISSUE_CREATED, ISSUE_COMMENT and ISSUE_REOPENED
# Seerr's server/lib/settings/index.ts stores this template as base64. The API
# returns JSON text. Compare canonical JSON so formatting changes are harmless.
_SEERR_TEMPLATE = "1ce228567b6a8806accd094cbc3395d70d2f79abfcd2e29cc228e5d5faba4526"
_MESSAGES = {
    "ready": "The existing webhook matches this connection.",
    "missing": "No webhook is configured.",
    "review": "Check the existing webhook settings manually. Nothing was changed.",
    "created": "Webhook tested, created and verified.",
}


@dataclass(frozen=True)
class _Target:
    service: str
    callback: str
    header: str
    secret: str = field(repr=False)

    @property
    def headers(self) -> list[dict]:
        return [{"key": self.header, "value": self.secret}]

    def matches(self, headers: object) -> bool:
        if not isinstance(headers, list) or len(headers) != 1 or not isinstance(headers[0], dict):
            return False
        return (
            isinstance(headers[0].get("key"), str)
            and headers[0]["key"].lower() == self.header.lower()
            and headers[0].get("value") == self.secret
        )


def _stock_template(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        canonical = json.dumps(json.loads(value), sort_keys=True, separators=(",", ":"))
    except (ValueError, RecursionError):
        return False
    return hashlib.sha256(canonical.encode()).hexdigest() == _SEERR_TEMPLATE


def _seerr_status(data: dict, target: _Target) -> str:
    if not isinstance(data, dict):
        return "review"
    options = data.get("options")
    if not isinstance(options, dict) or not _stock_template(options.get("jsonPayload")):
        return "review"
    if data.keys() - {"enabled", "embedPoster", "types", "options"} or options.keys() - {
        "webhookUrl",
        "jsonPayload",
        "authHeader",
        "customHeaders",
        "supportVariables",
    }:
        return "review"
    if data.get("embedPoster") is not True or options.get("supportVariables", False) is not False:
        return "review"
    url = options.get("webhookUrl")
    auth = options.get("authHeader", "")
    headers = options.get("customHeaders", [])
    if type(data.get("types")) is not int:
        return "review"
    if (
        data.get("enabled") is False
        and data.get("types") == 0
        and url == ""
        and auth == ""
        and headers == []
    ):
        return "missing"
    if data.get("enabled") is True and data.get("types") == _ISSUE_EVENTS and url == target.callback:
        if target.header.lower() == "authorization" and auth == target.secret and headers == []:
            return "ready"
        if auth == "" and target.matches(headers):
            return "ready"
    return "review"


def _seerr_payload(data: dict, target: _Target) -> dict:
    options = {**data["options"], "webhookUrl": target.callback}
    if target.header.lower() == "authorization":
        options["authHeader"] = target.secret
    else:
        options["customHeaders"] = target.headers
    return {**data, "enabled": True, "types": _ISSUE_EVENTS, "options": options}


def _fields(provider: dict) -> dict:
    fields = provider["fields"]
    if not isinstance(fields, list) or not all(isinstance(item, dict) for item in fields):
        raise ValueError
    values = {field["name"]: field.get("value") for field in fields}
    if len(values) != len(fields):
        raise ValueError
    return values


def _events(provider: dict, target: _Target) -> set[str]:
    events = {"onDownload", "onUpgrade"}
    if (
        target.service == "sonarr"
        and provider.get("supportsOnImportComplete", "onImportComplete" in provider) is True
    ):
        events.add("onImportComplete")
    return events


def _arr_status(data: list, target: _Target) -> str:
    if not isinstance(data, list):
        return "review"
    hooks = []
    for provider in data:
        if (
            not isinstance(provider, dict)
            or not isinstance(provider.get("implementation"), str)
            or not provider["implementation"].strip()
        ):
            return "review"
        if provider["implementation"] == "Webhook":
            hooks.append(provider)
        elif (
            "webhook" in provider["implementation"].lower()
            or provider.get("configContract") == "WebhookSettings"
            or str(provider.get("name")).strip().lower() == "remediarr"
        ):
            return "review"
    if not hooks:
        return "missing"
    if len(hooks) != 1:
        return "review"

    hook = hooks[0]
    try:
        fields = _fields(hook)
    except (KeyError, TypeError, ValueError):
        return "review"
    enabled = {key for key, value in hook.items() if key.startswith("on") and value is True}
    if (
        hook.get("enabled", True) is True
        and hook.get("configContract", "WebhookSettings") == "WebhookSettings"
        and not hook.get("tags")
        and enabled == _events(hook, target)
        and fields.get("url") == target.callback
        and type(fields.get("method")) is int
        and fields["method"] == 1
        and not fields.get("username")
        and not fields.get("password")
        and target.matches(fields.get("headers"))
    ):
        return "ready"
    return "review"


def _arr_payload(schema: list, target: _Target) -> dict:
    (webhook,) = [item for item in schema if item["implementation"] == "Webhook"]
    values = {"url": target.callback, "method": 1, "headers": target.headers}
    events = _events(webhook, target)
    if webhook.get("configContract") != "WebhookSettings" or not values.keys() <= _fields(webhook).keys():
        raise ValueError
    if any(webhook.get("supports" + event[0].upper() + event[1:]) is not True for event in events):
        raise ValueError

    return {
        "name": "Remediarr",
        "implementation": "Webhook",
        "configContract": "WebhookSettings",
        "fields": [{"name": name, "value": value} for name, value in values.items()],
        "tags": [],
        **{event: True for event in events},
    }


async def _request(client: httpx.AsyncClient, url: str, payload: dict | None = None):
    method = "GET" if payload is None else "POST"
    async with client.stream(method, url, json=payload) as response:
        response.raise_for_status()
        if method == "POST" and not url.endswith("/test"):
            return
        if method == "POST" and response.status_code == 204:
            return
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > 1024 * 1024:
                raise ValueError
            body.extend(chunk)
        data = json.loads(body)
        # Sonarr returns an empty object. A sign-in page with HTTP 200 is not a test pass.
        if method == "POST" and data not in ({}, "{}"):
            raise ValueError
        return data


async def provision(
    service: str, url: str, key: str, callback: str, header: str, secret: str, *, create: bool = False
) -> dict:
    """Check first, then test and create only when the remote slot is unused."""
    if service not in ("seerr", "sonarr", "radarr"):
        return {"status": "error", "message": "Unsupported webhook service."}
    if not (
        isinstance(key, str)
        and re.fullmatch(r"[!-~]{1,1024}", key)
        and isinstance(header, str)
        and isinstance(secret, str)
        and re.fullmatch(r"[A-Za-z0-9_-]+", header)
        and re.fullmatch(r"[ -~]+", secret)
        and secret.strip() == secret
    ):
        return {"status": "error", "message": "Set the service API key and webhook header first."}

    seerr = service == "seerr"
    target = _Target(service, callback, header, secret)
    inspect = _seerr_status if seerr else _arr_status
    stage = "check"
    try:
        validate_url(callback)
        endpoint = validate_url(url) + (
            "/api/v1/settings/notifications/webhook" if seerr else "/api/v3/notification"
        )
        async with (
            asyncio.timeout(30),
            service_client(timeout=8, headers={"X-Api-Key": key}, trust_env=False) as client,
        ):
            data = await _request(client, endpoint)
            status = inspect(data, target)
            if status != "missing" or not create:
                return {"status": status, "message": _MESSAGES[status]}

            if seerr:
                payload = _seerr_payload(data, target)
            else:
                stage = "schema"
                payload = _arr_payload(await _request(client, endpoint + "/schema"), target)
            stage = "test"
            await _request(client, endpoint + "/test", payload)
            # Seerr has a single replace-only slot. Another admin may have
            # configured it while the service was testing the callback.
            stage = "check"
            latest = await _request(client, endpoint)
            if latest != data or inspect(latest, target) != "missing":
                return {"status": "review", "message": "Settings changed during the test. Check again."}
            stage = "create"
            await _request(client, endpoint, payload)
            if inspect(await _request(client, endpoint), target) != "ready":
                return {
                    "status": "review",
                    "message": "Could not verify the saved webhook. Check it manually.",
                }
            return {"status": "created", "message": _MESSAGES["created"]}
    except CertificateFileError as exc:
        message = str(exc)
    except (
        httpx.HTTPError,
        httpx.InvalidURL,
        TimeoutError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
    ) as exc:
        if stage == "create":
            message = "Could not confirm creation. Check the remote settings before retrying."
        elif stage == "test":
            message = "Webhook test failed. Check callback reachability, TLS and authentication."
        elif isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
            message = "Access denied. Check the API key and settings permissions."
        elif stage == "schema":
            message = (
                "Could not verify webhook support. Check the service version and notification settings."
            )
        else:
            message = "Could not read webhook settings. Check the service URL, connection and TLS."
    return {"status": "error", "message": message}
