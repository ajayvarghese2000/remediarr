"""First-run setup and password authentication for the dashboard."""

import secrets
from ipaddress import ip_address

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.config import cfg
from app.web.accounts import (
    REMEMBER_SECONDS,
    RETRY_SECONDS,
    Account,
    AccountExists,
    AccountStore,
    LoginLimited,
    check_password,
    check_username,
)

COOKIE = "remediarr_session"
COOKIE_PATH = "/ui/"


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=256)
    remember: bool = False


class Setup(Login):
    confirm: SecretStr = Field(max_length=256)
    setup_code: SecretStr = SecretStr("")


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    username: str = Field(min_length=1, max_length=64)
    current: SecretStr = Field(min_length=1, max_length=256)
    password: SecretStr = SecretStr("")
    confirm: SecretStr = SecretStr("")


async def check_request(request: Request) -> None:
    if request.method in ("GET", "HEAD"):
        return

    # Browser forms cannot add the custom header. Reject cross-origin requests too.
    origin = request.headers.get("origin")
    expected = f"{request.url.scheme}://{request.url.netloc}"
    if (
        request.headers.get("x-remediarr") != "1"
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        or (origin is not None and origin != expected)
    ):
        raise HTTPException(403, "Open the dashboard and try again.")


def _local(request: Request) -> bool:
    # A loopback peer alone may be a reverse proxy.
    try:
        return (
            request.client is not None
            and ip_address(request.client.host).is_loopback
            and request.url.hostname in ("localhost", "127.0.0.1", "::1")
        )
    except ValueError:
        return False


def _store(request: Request) -> AccountStore:
    return request.app.state.accounts


def _session(request: Request) -> Account | None:
    return _store(request).session(request.cookies.get(COOKIE, ""))


def require_session(request: Request) -> Account:
    account = _session(request)
    if account is None:
        raise HTTPException(401, "Sign in to continue.")
    return account


def _set_cookie(request: Request, response: Response, cookie: str, remember: bool) -> None:
    response.set_cookie(
        COOKIE,
        cookie,
        path=COOKIE_PATH,
        max_age=REMEMBER_SECONDS if remember else None,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
    )


def _clear_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(
        COOKIE, path=COOKIE_PATH, httponly=True, secure=request.url.scheme == "https", samesite="strict"
    )


def _limited() -> HTTPException:
    return HTTPException(
        429, "Too many attempts. Try again in a minute.", headers={"Retry-After": str(RETRY_SECONDS)}
    )


router = APIRouter(prefix="/ui/api/auth", dependencies=[Depends(check_request)], include_in_schema=False)


@router.get("/status")
def status(request: Request):
    if not _store(request).account():
        return {
            "setup": True,
            "code_required": bool(cfg.WEB_UI_SETUP_CODE),
            "local_only": not cfg.WEB_UI_SETUP_CODE and not _local(request),
        }
    return {"setup": False, "authenticated": bool(_session(request))}


@router.post("/setup")
def create_admin(request: Request, response: Response, value: Setup):
    store = _store(request)
    if store.account():
        raise HTTPException(409, "An account already exists. Sign in to continue.")

    code = cfg.WEB_UI_SETUP_CODE
    if code:
        if not secrets.compare_digest(value.setup_code.get_secret_value().encode(), code.encode()):
            raise HTTPException(403, "Check your setup code.")
    elif not _local(request):
        raise HTTPException(403, "Create the account locally or configure WEB_UI_SETUP_CODE on the server.")

    password = value.password.get_secret_value()
    try:
        check_username(value.username)
        check_password(password, value.confirm.get_secret_value())
        cookie = store.create(value.username, password, value.remember)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except AccountExists:
        raise HTTPException(409, "An account already exists. Sign in to continue.") from None

    _set_cookie(request, response, cookie, value.remember)
    return {"ok": True}


@router.post("/login")
def sign_in(request: Request, response: Response, value: Login):
    try:
        cookie = _store(request).login(value.username, value.password.get_secret_value(), value.remember)
    except LoginLimited:
        raise _limited() from None
    if not cookie:
        raise HTTPException(401, "Incorrect username or password.")

    _set_cookie(request, response, cookie, value.remember)
    return {"ok": True}


@router.post("/logout")
def sign_out(request: Request, response: Response):
    cookie = request.cookies.get(COOKIE)
    if cookie:
        _store(request).logout(cookie)
    _clear_cookie(request, response)
    return {"ok": True}


@router.post("/complete", dependencies=[Depends(require_session)])
def finish_setup(request: Request):
    _store(request).finish_setup()
    return {"ok": True}


@router.post("/account", dependencies=[Depends(require_session)])
def update_account(request: Request, response: Response, value: Credentials):
    password = value.password.get_secret_value()
    confirm = value.confirm.get_secret_value()
    try:
        check_username(value.username)
        if password or confirm:
            check_password(password, confirm)
        changed = _store(request).change(value.username, value.current.get_secret_value(), password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except LoginLimited:
        raise _limited() from None

    if not changed:
        raise HTTPException(403, "Check your current password.")

    _clear_cookie(request, response)
    return {"ok": True}
