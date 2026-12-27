"""Preview and import media managers from Seerr's administrator settings."""

import asyncio
import json
import re

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.services.http_client import service_client
from app.web import services, settings
from app.web.instances import MANAGERS, Instance, Selection, catalogue


class ImportSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instances: list[Selection] = Field(min_length=1, max_length=64)


def _server(service: str, item: dict) -> Instance:
    host = item["hostname"]
    port = item["port"]
    path = item.get("baseUrl") or ""
    if not isinstance(host, str) or re.search(r"[/@?#\\]", host) or not isinstance(path, str):
        raise ValueError
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError
    if type(item["useSsl"]) is not bool or type(item["is4k"]) is not bool:
        raise ValueError
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    scheme = "https" if item["useSsl"] else "http"
    url = f"{scheme}://{host}:{port}/{path.strip('/')}"
    key = item.get("apiKey")
    if (
        not isinstance(key, str)
        or not re.fullmatch(r"[!-~]{1,1024}", key)
        or "*" in key
        or re.fullmatch(r"(?i)x{4,}|\[?redacted\]?|hidden", key)
    ):
        key = ""
    return Instance(
        service=service,
        id=item["id"],
        name=item["name"],
        url=url,
        key=key,
        quality="4k" if item["is4k"] else "standard",
    )


async def _fetch(client: httpx.AsyncClient, endpoint: str, service: str) -> tuple[list[Instance], list[str]]:
    product = services.SERVICES[service].name
    try:
        async with asyncio.timeout(8), client.stream("GET", f"{endpoint}/{service}") as response:
            if response.status_code in (401, 403):
                return [], [f"Seerr denied access to {product} settings. Check administrator permissions."]
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > 1024 * 1024:
                    raise ValueError
                body.extend(chunk)
        items = json.loads(body)
        if not isinstance(items, list):
            raise ValueError
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, RecursionError):
        return [], [f"Could not read {product} settings from Seerr. Check the URL, API key and TLS settings."]

    result = {}
    errors = []
    duplicates = set()
    for item in items:
        try:
            entry = _server(service, item)
        except (KeyError, TypeError, ValueError):
            errors.append(f"Skipped an invalid {product} server. Check its settings in Seerr.")
            continue
        if entry.id in result:
            duplicates.add(entry.id)
        result[entry.id] = entry
    for index in duplicates:
        del result[index]
        errors.append(f"Seerr returned more than one {product} server with ID {index}.")
    return list(result.values()), errors


async def discover() -> tuple[dict[str, Instance], list[str]]:
    key = settings.current_key("seerr")
    try:
        root = services.validate_url(settings.current_url("seerr"))
        if not re.fullmatch(r"[!-~]{1,1024}", key):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Save your Seerr connection first.") from None
    try:
        async with service_client(timeout=5, headers={"X-Api-Key": key}, trust_env=False) as client:
            results = await asyncio.gather(
                *(_fetch(client, root + "/api/v1/settings", service) for service in MANAGERS)
            )
    except ValueError:
        raise HTTPException(400, "Check your Seerr connection and TLS settings.") from None
    servers = {server.address: server for entries, _ in results for server in entries}
    return servers, [error for _, errors in results for error in errors]


async def preview() -> dict:
    servers, errors = await discover()
    existing = catalogue()
    rows = []
    for address, server in servers.items():
        previous = existing.get(address)
        conflict = previous and (previous.url != server.url or previous.quality != server.quality)
        rows.append(
            {
                **server.public(),
                "has_key": bool(server.key),
                "existing": bool(previous),
                "conflict": bool(conflict),
            }
        )
    return {"instances": rows, "errors": errors}


async def selected(value: ImportSelection) -> list[Instance]:
    """Re-read Seerr so keys never need to pass through the preview form."""
    servers, errors = await discover()
    existing = catalogue()
    entries = {}
    for choice in value.instances:
        address = choice.address
        if address in entries or address in existing:
            raise HTTPException(409, "This Seerr ID was already selected or saved.")
        server = servers.get(address)
        if not server:
            raise HTTPException(409, errors[0] if errors else "Server list changed. Refresh from Seerr.")
        entries[address] = server.model_copy(update={"url": choice.url, "key": choice.credential(server)})

    async def check(entry: Instance) -> None:
        async with limit:
            result = await services.probe(entry.service, entry.url, entry.key.get_secret_value())
            if not result["ok"]:
                raise HTTPException(400, f"{entry.address} failed its test. {result['message']}")

    limit = asyncio.Semaphore(4)
    results = await asyncio.gather(*(check(entry) for entry in entries.values()), return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return list(entries.values())
