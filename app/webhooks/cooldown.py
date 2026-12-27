"""Keep independent Seerr issues from replacing the same local file twice."""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from time import monotonic

from app.config import cfg

Key = tuple[str, int, int]  # Service, instance and local movie or episode ID
_started: dict[Key, float] = {}
_active: set[Key] = set()


class RecentReplacement(Exception):
    """A different report already requested this replacement."""


def check(service: str, instance: int, ids: Iterable[int]) -> set[Key]:
    """Check all targets before changing any files in a multi-library request."""
    seconds = cfg.REMEDIARR_MEDIA_COOLDOWN_SEC
    if not seconds:
        return set()

    cutoff = monotonic() - seconds
    for key, timestamp in list(_started.items()):
        if timestamp <= cutoff:
            del _started[key]

    keys = {(service, instance, media_id) for media_id in ids}
    if keys.intersection(_active) or keys.intersection(_started):
        raise RecentReplacement
    return keys


@contextmanager
def guard(service: str, instance: int, ids: Iterable[int]) -> Iterator[None]:
    """Reserve the targets during the request. Failed searches can be retried."""
    keys = check(service, instance, ids)
    _active.update(keys)
    try:
        yield
        _started.update(dict.fromkeys(keys, monotonic()))
    finally:
        _active.difference_update(keys)
