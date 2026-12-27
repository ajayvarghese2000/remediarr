"""HTTP clients for the media services and their connection tests."""

import httpx

from app.config import cfg


class CertificateFileError(ValueError):
    """The configured CA certificate bundle could not be loaded."""


def service_client(
    *,
    timeout: float,
    headers: dict[str, str] | None = None,
    trust_env: bool = True,
) -> httpx.AsyncClient:
    # Add the local CA to the existing trust store and keep hostname checks enabled.
    verify = True
    if cfg.REMEDIARR_CA_FILE:
        context = httpx.create_ssl_context(trust_env=False)
        try:
            context.load_verify_locations(cafile=cfg.REMEDIARR_CA_FILE)
        except (OSError, ValueError):
            raise CertificateFileError("REMEDIARR_CA_FILE must point to a readable PEM file.") from None
        verify = context

    # A redirect must never forward the API key to a different service.
    return httpx.AsyncClient(
        timeout=timeout,
        headers=headers,
        verify=verify,
        trust_env=trust_env,
        follow_redirects=False,
    )
