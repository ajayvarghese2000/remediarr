"""Authenticated dashboard operations for connections, rules and webhooks."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request

from app.config import cfg
from app.web import discovery, instances, services, settings, webhooks
from app.web.runtime import lock
from app.webhooks import handlers


async def coordinator(request: Request):
    hooks = request.app.state.webhooks
    # A test only snapshots the supplied credentials. Slow checks can run in parallel.
    if request.path_params.get("action") == "test":
        yield hooks
        return
    async with hooks.lock:
        try:
            yield hooks
        except OSError:
            raise HTTPException(500, "Check the web UI data directory. Could not save settings.") from None


router = APIRouter()
Setup = Annotated[webhooks.Coordinator, Depends(coordinator)]


@router.post("/rules")
async def save_rules(value: settings.Rules, hooks: Setup):
    async with lock:
        changed = settings.rules().confirm_import != value.confirm_import
        settings.persist("rules", value.model_dump())
        settings.apply_rules(value)
    if changed:
        return await hooks.update()
    return {"ok": True}


@router.post("/services/{name}/{action}")
async def service(
    name: str,
    action: Literal["test", "save"],
    value: settings.Connection,
    hooks: Setup,
):
    provider = services.SERVICES.get(name)
    if provider is None:
        raise HTTPException(404, "Unknown service.")

    try:
        key = value.resolve(name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if action == "test":
        return await services.probe(name, value.url, key)

    async with lock:
        if (
            settings.current_url(name) != value.url
            and not provider.optional
            and handlers.has_pending_imports()
        ):
            raise HTTPException(409, "Wait for pending imports before changing service addresses.")

        # Legacy clients still address the primary media manager by name.
        if name in instances.MANAGERS and f"{name}/0" in settings.read_overlay().get("instances", {}):
            previous = instances.catalogue().get(f"{name}/0")
            if not previous or not previous.enabled:
                raise HTTPException(409, "Edit the server mapping in Connections.")
            entry = instances.Instance(**{**previous.model_dump(), "url": value.url, "key": key})
            instances.save([entry], previous.address)
        else:
            settings.persist(name, {"url": value.url, "key": key})
            settings.apply_service(name, value.url, key)
    return {"ok": True} if provider.optional else await hooks.update()


@router.delete("/services/{name}", dependencies=[Depends(coordinator)])
async def disable_service(name: str):
    if name not in services.SERVICES or not services.SERVICES[name].optional:
        raise HTTPException(400, "Only optional integrations can be disabled.")
    async with lock:
        settings.persist(name, None)
        settings.apply_service(name, "", "")
    return {"ok": True}


@router.post("/discover")
async def discover():
    return await discovery.preview()


@router.post("/instances/import")
async def import_instances(value: discovery.ImportSelection, hooks: Setup):
    entries = await discovery.selected(value)
    async with lock:
        instances.save(entries)
    return await hooks.update()


@router.post("/instances/{action}")
async def instance(action: Literal["test", "save"], value: instances.Edit, hooks: Setup):
    entry, origin = value.resolve_edit()
    if action == "test":
        return await services.probe(entry.service, entry.url, entry.key.get_secret_value())

    async with lock:
        instances.save([entry], origin)
    return await hooks.update()


@router.post("/webhooks/config")
async def configure_hooks(value: webhooks.Callback, hooks: Setup):
    async with lock:
        webhooks.save(value)
    return await hooks.update()


@router.post("/webhooks/secret")
async def reveal_header():
    if not webhooks.security()["can_reveal"]:
        raise HTTPException(404, "No generated header is available.")
    return {"header": cfg.WEBHOOK_HEADER_NAME, "value": cfg.WEBHOOK_HEADER_VALUE}


@router.post("/webhooks/{action}")
async def setup_hooks(action: Literal["check", "setup"], hooks: Setup):
    return await hooks.update(action)
