"""Load service credentials from the corresponding *_FILE settings."""

import os
import re
from pathlib import Path

_SUPPORTED = re.compile(
    r"(WEB_UI_SETUP_CODE|WEB_UI_TOKEN|WEBHOOK_HEADER_VALUE|WEBHOOK_SHARED_SECRET|GOTIFY_TOKEN|APPRISE_URLS|"
    r"(?:SEERR|JELLYSEERR|BAZARR|RADARR|SONARR)_API_KEY(?:_\d+)?)_FILE"
)


def load_secret_files() -> None:
    # Take a snapshot before adding the resolved values to the environment.
    for name, filename in list(os.environ.items()):
        match = _SUPPORTED.fullmatch(name)
        if not match or not filename:
            continue

        try:
            value = Path(filename).read_text(encoding="utf-8").rstrip("\r\n")
        except OSError:
            raise RuntimeError(f"Unable to read {name}.") from None

        if not value:
            raise RuntimeError(f"Empty secret in {name}.")
        os.environ[match.group(1)] = value
