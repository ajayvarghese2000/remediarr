"""Service registration and connection tests."""

import asyncio
import ipaddress
import json
import re
import ssl
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

import httpx

from app.services import bazarr, jellyseerr, radarr, sonarr
from app.services.http_client import CertificateFileError, service_client


@dataclass(frozen=True)
class Provider:
    """Dashboard settings and callbacks for one service."""

    name: str
    port: int
    description: str
    endpoint: str
    configure: Callable[[str, str], None]
    inspect_response: Callable[[dict], str | None]
    optional: bool = False


def _seerr(data: dict) -> None:
    if type(data.get("id")) is not int or data["id"] <= 0:
        raise ValueError


def _arr(product: str) -> Callable[[dict], str]:
    def inspect_response(data: dict) -> str:
        if data["appName"] != product:
            raise ValueError
        return data["version"]

    return inspect_response


def _bazarr(data: dict) -> str:
    return data["data"]["bazarr_version"]


SERVICES = {
    "seerr": Provider(
        name="Seerr",
        port=5055,
        description="Issue reports and comments",
        endpoint="/api/v1/auth/me",
        configure=jellyseerr.configure_primary,
        inspect_response=_seerr,
    ),
    "radarr": Provider(
        name="Radarr",
        port=7878,
        description="Movie replacements",
        endpoint="/api/v3/system/status",
        configure=radarr.configure_primary,
        inspect_response=_arr("Radarr"),
    ),
    "sonarr": Provider(
        name="Sonarr",
        port=8989,
        description="Episode replacements",
        endpoint="/api/v3/system/status",
        configure=sonarr.configure_primary,
        inspect_response=_arr("Sonarr"),
    ),
    "bazarr": Provider(
        name="Bazarr",
        port=6767,
        description="Subtitle searches",
        endpoint="/api/system/status",
        configure=bazarr.configure_primary,
        inspect_response=_bazarr,
        optional=True,
    ),
}


def validate_url(url: str) -> str:
    """Accept service base URLs, including local hosts and reverse proxy paths."""
    if not isinstance(url, str) or len(url) > 2048 or re.search(r"[\s\x00-\x1f\x7f?#\\]", url):
        raise ValueError("Enter a base URL without whitespace, a query or a fragment.")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise ValueError("Invalid host or port.") from None
    if parts.scheme not in ("http", "https") or not host or parts.username is not None:
        raise ValueError("Enter an HTTP or HTTPS URL without embedded credentials.")
    if port == 0 or parts.netloc.endswith(":"):
        raise ValueError("Enter a port from 1 to 65535.")
    if ":" in host or re.fullmatch(r"[0-9.]+", host):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise ValueError("Invalid IP address.") from None
        if "%" in host or (":" in host and not re.fullmatch(r"\[[^]]+\](:[0-9]+)?", parts.netloc)):
            raise ValueError("Invalid IP address.")
    else:
        labels = host.removesuffix(".").split(".")
        if (
            len(host) > 254
            or "[" in parts.netloc
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?", label) for label in labels)
        ):
            raise ValueError("Invalid service hostname.")
    return url.rstrip("/")


def _version(service: str, data: dict, key: str) -> str | None:
    """Recognise each product and expose only a safe version identifier."""
    if not isinstance(data, dict):
        raise ValueError
    version = SERVICES[service].inspect_response(data)
    if version is None:
        return None
    if re.fullmatch(r"v?\d{1,6}(?:\.\d{1,6}){1,4}(?:[-+.][a-zA-Z0-9.-]{1,24})?", version):
        return version if key not in version else None
    return None


def _connection_error(error: httpx.ConnectError) -> str:
    # HTTPX wraps the TLS error in a transport exception.
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "Certificate verification failed. Check the hostname and the issuing CA."
        if isinstance(cause, ssl.SSLError):
            return "TLS handshake failed. Check the HTTPS address and port."
        cause = cause.__cause__ or cause.__context__
    return "Connection failed. Check the address and port."


async def probe(service: str, url: str, key: str) -> dict:
    """Check an authenticated endpoint without changing the running clients."""
    result = {"ok": False, "message": "", "ms": None, "version": None}
    if service not in SERVICES:
        return {**result, "message": "Unknown service."}
    try:
        endpoint = validate_url(url) + SERVICES[service].endpoint
    except ValueError as exc:
        return {**result, "message": str(exc)}
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,1024}", key):
        return {**result, "message": "Enter a valid API key."}

    start = time.monotonic()
    try:
        async with asyncio.timeout(6), service_client(timeout=4, trust_env=False) as client:
            async with client.stream("GET", endpoint, headers={"X-Api-Key": key}) as response:
                result["ms"] = round((time.monotonic() - start) * 1000)
                if response.status_code in (401, 403):
                    return {**result, "message": "Access denied. Check the API key."}
                if response.is_redirect:
                    return {**result, "message": "Redirected. Enter the final HTTP or HTTPS URL."}
                if response.status_code != 200:
                    return {**result, "message": f"HTTP {response.status_code}. Check the base URL."}
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 256 * 1024:
                        raise ValueError
                    body.extend(chunk)
                result.update(
                    ok=True, message="Connected", version=_version(service, json.loads(body), key)
                )
    except (TimeoutError, httpx.TimeoutException):
        result["message"] = "Connection timed out."
    except CertificateFileError as exc:
        result["message"] = str(exc)
    except httpx.ConnectError as exc:
        result["message"] = _connection_error(exc)
    except (httpx.HTTPError, httpx.InvalidURL):
        result["message"] = "Connection failed. Check the address and TLS settings."
    except (ValueError, KeyError, TypeError, RecursionError):
        result["message"] = "Unexpected response. Check the service and base URL."
    return result
