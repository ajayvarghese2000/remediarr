"""Optional admin UI on the existing FastAPI application."""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import cfg
from app.web import activity, auth, services, settings
from app.web.accounts import Account, AccountStore
from app.web.runtime import lock
from app.webhooks import handlers

STATIC = Path(__file__).with_name("static")

# Override the file associations set by Windows.
ASSET_TYPES = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}


api = APIRouter(
    prefix="/ui/api",
    dependencies=[Depends(auth.require_session), Depends(auth.check_request)],
    include_in_schema=False,
)


@api.get("/state")
async def state(account: Account = Depends(auth.require_session)):
    return {
        "username": account.username,
        "setup_complete": account.complete,
        "version": cfg.VERSION,
        "ready": settings.ready(),
        "services": settings.connections(),
        "rules": settings.rules(),
        "activity": activity.snapshot(),
        "security": {
            "header": cfg.WEBHOOK_HEADER_NAME if cfg.WEBHOOK_HEADER_VALUE else None,
            "signature": bool(cfg.WEBHOOK_SHARED_SECRET),
        },
    }


def _save(name: str, value: dict | None) -> None:
    try:
        settings.persist(name, value)
    except (OSError, ValueError) as exc:
        raise HTTPException(500, "Settings could not be saved. Check the web UI data directory.") from exc


@api.post("/rules")
async def save_rules(value: settings.Rules):
    async with lock:
        _save("rules", value.model_dump())
        settings.apply_rules(value)
    return {"ok": True}


@api.post("/services/{name}/{action}")
async def service(name: str, action: Literal["test", "save"], value: settings.Connection):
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
        address_changed = settings.current_url(name) != value.url
        key_changed = settings.current_key(name) != key

        # Local IDs can refer to different files on another server.
        if address_changed and not provider.optional and handlers.has_pending_imports():
            raise HTTPException(409, "Wait for pending imports before changing service addresses.")

        # A different request may have updated the stored key while waiting for the lock.
        if not value.key.get_secret_value().strip() and (address_changed or key_changed):
            raise HTTPException(409, "Settings changed. Reload before saving.")

        _save(name, {"url": value.url, "key": key})
        settings.apply_service(name, value.url, key)
    return {"ok": True}


@api.delete("/services/{name}")
async def disable_service(name: str):
    if name not in services.SERVICES or not services.SERVICES[name].optional:
        raise HTTPException(400, "Only optional integrations can be disabled.")
    async with lock:
        _save(name, None)
        settings.apply_service(name, "", "")
    return {"ok": True}


@api.post("/reports/{report_id}/{action}")
async def review(report_id: str, action: Literal["approve", "dismiss"]):
    async with lock:
        return await activity.decide(report_id, action)


@api.post("/reconcile")
async def reconcile_imports():
    async with lock:
        return await activity.reconcile()


def install(app: FastAPI) -> None:
    app.state.accounts = AccountStore(cfg.WEB_UI_DIR)
    app.include_router(auth.router)
    app.include_router(api)
    app.mount("/ui/static", StaticFiles(directory=STATIC), name="ui-static")

    @app.get("/ui/", include_in_schema=False)
    async def dashboard():
        return FileResponse(STATIC / "index.html")

    @app.middleware("http")
    async def ui_headers(request: Request, call_next):
        if not request.url.path.startswith("/ui/"):
            return await call_next(request)
        response = await call_next(request)
        if request.url.path.startswith("/ui/static/") and response.status_code == 200:
            media_type = ASSET_TYPES.get(Path(request.url.path).suffix)
            if media_type:
                response.headers["Content-Type"] = media_type
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'self'; img-src 'self'; object-src 'none'; "
                    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
                ),
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError):
        if not request.url.path.startswith("/ui/api/"):
            return await request_validation_exception_handler(request, exc)
        # Validation errors can include passwords and API keys.
        if request.url.path.startswith("/ui/api/auth/"):
            return JSONResponse(status_code=422, content={"detail": "Check your username and password."})
        return JSONResponse(status_code=422, content={"detail": "Check the address and form values."})
