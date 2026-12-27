"""Shared storage for dashboard settings, reports and pending searches."""

import json
import os
import tempfile
from pathlib import Path


def save_json(path: Path, data: dict | list) -> None:
    """Replace the previous snapshot only after the new file is flushed."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    # Keep both files on the same volume for an atomic rename.
    temp = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
    try:
        with temp:
            json.dump(data, temp, indent=2)
            temp.flush()
            os.fsync(temp.fileno())

        # Windows requires the temporary file to be closed before replacement.
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
