"""Match each media manager to the server ID used in Seerr reports."""

import re
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import ConfigDict, Field, SecretStr, field_validator

from app.services import radarr, sonarr
from app.services.arr_instances import ArrInstance
from app.web import services, settings
from app.webhooks import handlers

MANAGERS = {"radarr": radarr, "sonarr": sonarr}
ServerID = Annotated[int, Field(strict=True, ge=0, le=2147483647)]


class Selection(settings.Connection):
    model_config = ConfigDict(extra="forbid", strict=True)

    service: Literal["radarr", "sonarr"]
    id: ServerID

    @property
    def address(self) -> str:
        return f"{self.service}/{self.id}"

    def credential(self, previous: "Instance | None") -> SecretStr:
        key = self.key.get_secret_value().strip()
        if not key and previous and self.url == previous.url:
            key = previous.key.get_secret_value()
        if not re.fullmatch(r"[!-~]{1,1024}", key):
            raise HTTPException(400, "Enter the API key for this server address.")
        return SecretStr(key)


class Instance(Selection):
    name: str = Field(min_length=1, max_length=100)
    quality: Literal["standard", "4k"]
    enabled: bool = True

    @field_validator("name")
    @staticmethod
    def check_name(value: str) -> str:
        if not value.strip() or not value.isprintable():
            raise ValueError("Enter an instance name.")
        return value.strip()

    def public(self) -> dict:
        return {**self.model_dump(exclude={"key"}), "configured": bool(self.key)}

    def record(self) -> dict:
        return {**self.model_dump(), "key": self.key.get_secret_value()}


class Edit(Instance):
    original_id: ServerID | None = None

    def resolve_edit(self) -> tuple[Instance, str | None]:
        saved = catalogue()
        origin = None if self.original_id is None else f"{self.service}/{self.original_id}"
        previous = saved.get(origin)
        if origin and not previous:
            raise HTTPException(409, "The instance has changed. Reload the page.")
        if self.address != origin and self.address in saved:
            raise HTTPException(409, "That Seerr ID is already in use for this service.")

        updated = Instance(**self.model_dump(exclude={"original_id", "key"}), key=self.credential(previous))
        return updated, origin


def catalogue() -> dict[str, Instance]:
    """Include configured environment servers and disabled dashboard overrides."""
    result = {}
    for service, manager in MANAGERS.items():
        for index, server in manager.instances().items():
            url = server.base.removesuffix("/api/v3")
            key = server.headers.get("X-Api-Key", "")
            if index == 0:
                url, key = settings.current_url(service), settings.current_key(service)
            # Ignore the URL-only placeholders in .env.example.
            if not url or not key:
                continue
            name = services.SERVICES[service].name
            try:
                entry = Instance(
                    service=service,
                    id=index,
                    name=f"{name} {index}",
                    url=url,
                    key=key,
                    quality=server.quality or "standard",
                )
            except ValueError:
                # Never include legacy URLs with embedded credentials.
                continue
            result[entry.address] = entry

    for address, value in settings.read_overlay().get("instances", {}).items():
        if value is None:
            result.pop(address, None)
        else:
            result[address] = Instance.model_validate(value)
    return dict(sorted(result.items(), key=lambda item: (item[1].service, item[1].id)))


def restore(records: dict) -> None:
    for address, value in records.items():
        service, index = address.split("/")
        index = int(index)
        servers = MANAGERS[service].instances()
        entry = Instance.model_validate(value) if value else None
        if entry and entry.address != address:
            raise ValueError("Invalid Seerr server mapping.")

        if not entry or not entry.enabled:
            if index == 0:
                settings.apply_service(service, "", "")
            else:
                servers.pop(index, None)
            continue

        key = entry.key.get_secret_value()
        if index == 0:
            settings.apply_service(service, entry.url, key)
        timeout = servers.get(index, servers[0]).timeout
        servers[index] = ArrInstance(
            index, entry.url + "/api/v3", {"X-Api-Key": key}, timeout, entry.quality, entry.name
        )


def save(entries: list[Instance], origin: str | None = None) -> None:
    """Persist a complete selection before modifying any running client."""
    saved = catalogue()
    changes = {}
    for entry in entries:
        if entry.address in saved and entry.address != origin:
            raise HTTPException(409, "A selected Seerr ID is already saved. Refresh the list.")
        if origin:
            previous = saved[origin]
            if (
                origin != entry.address
                or previous.url != entry.url
                or previous.enabled != entry.enabled
                or previous.quality != entry.quality
            ) and handlers.has_pending_imports():
                raise HTTPException(409, "Wait for pending imports before changing server mappings.")
            # Suppress any previous environment entry after a remap.
            if origin != entry.address:
                changes[origin] = None
        changes[entry.address] = entry.record()

    records = settings.read_overlay().get("instances", {})
    settings.persist("instances", {**records, **changes})
    restore(changes)
