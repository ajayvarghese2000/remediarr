"""Sonarr and Radarr connections indexed by Seerr's service IDs.

The environment uses the unnumbered variables for ID 0 and consecutive
suffixes for additional servers. Dashboard overrides use the stored IDs
directly, including any gaps left after deleting a server in Seerr.
"""

import os
from dataclasses import dataclass
from typing import Dict, Optional


class InstanceNotConfiguredError(ValueError):
    """Raised when a Sonarr/Radarr instance index (typically resolved from
    Seerr's media.serviceId/serviceId4k) has no matching *_URL_<N>/*_API_KEY_<N>
    configured on this remediarr install. Callers should comment on the Seerr
    issue explaining the instance is unconfigured, but leave it open rather
    than closing it — this is an admin config gap, not a "nothing to do" case."""


@dataclass(frozen=True)
class ArrInstance:
    index: int
    base: str  # already includes /api/v3, trailing slash stripped
    headers: dict
    timeout: int
    quality: str | None = None
    name: str = ""


def load_instances(prefix: str) -> Dict[int, ArrInstance]:
    """prefix e.g. "SONARR" or "RADARR". Instance 0 is read from the plain
    <prefix>_URL/<prefix>_API_KEY/<prefix>_HTTP_TIMEOUT vars (required,
    matches existing single-instance behavior exactly). Instances 1+ are
    read from <prefix>_URL_<N>/... and are optional — reading stops at the
    first missing N, so gaps aren't supported (SONARR_URL_1 + SONARR_URL_3
    with no SONARR_URL_2 silently stops at instance 1)."""
    instances: Dict[int, ArrInstance] = {}

    def _add(index: int, url: str, key: str, timeout: int) -> None:
        base = url.rstrip("/") + "/api/v3"
        instances[index] = ArrInstance(
            index=index,
            base=base,
            headers={"X-Api-Key": key} if key else {},
            timeout=timeout,
        )

    _add(
        0,
        os.getenv(f"{prefix}_URL", ""),
        os.getenv(f"{prefix}_API_KEY", ""),
        int(os.getenv(f"{prefix}_HTTP_TIMEOUT", "60")),
    )

    i = 1
    while True:
        url = os.getenv(f"{prefix}_URL_{i}")
        if not url:
            break
        _add(
            i,
            url,
            os.getenv(f"{prefix}_API_KEY_{i}", ""),
            int(os.getenv(f"{prefix}_HTTP_TIMEOUT_{i}", os.getenv(f"{prefix}_HTTP_TIMEOUT", "60"))),
        )
        i += 1

    return instances


def get_instance(instances: Dict[int, ArrInstance], index: int) -> Optional[ArrInstance]:
    return instances.get(index)
