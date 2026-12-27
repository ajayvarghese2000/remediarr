"""Save dashboard settings separately from the environment file."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.config import cfg
from app.services import radarr, sonarr
from app.services.storage import save_json
from app.web.services import SERVICES, validate_url
from app.webhooks import handlers

# Match the fields in the rules form to the keyword sets used by the webhooks.
KEYWORDS = {
    "movie_audio": "MOV_AUDIO",
    "movie_video": "MOV_VIDEO",
    "movie_subtitles": "MOV_SUBS",
    "movie_wrong": "MOV_WRONG",
    "movie_other": "MOV_OTHER",
    "tv_audio": "TV_AUDIO",
    "tv_video": "TV_VIDEO",
    "tv_subtitles": "TV_SUBS",
    "tv_wrong": "TV_WRONG",
    "tv_other": "TV_OTHER",
}


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    review: bool
    search_only: bool = False
    manual_other: bool = Field(default_factory=lambda: cfg.MANUAL_OTHER)
    cleanup_queue: bool = False
    pending_days: int = Field(default=7, ge=1, le=90)
    issue_types: list[int] = Field(default_factory=lambda: [1, 2, 3, 4], min_length=1, max_length=4)
    by_type: bool
    blocklist: bool
    confirm_import: bool
    close: bool
    comment: bool
    cooldown: int = Field(ge=0, le=86400)
    media_cooldown: int = Field(default_factory=lambda: cfg.REMEDIARR_MEDIA_COOLDOWN_SEC, ge=0, le=86400)
    keywords: dict[str, str]

    @field_validator("issue_types")
    @staticmethod
    def validate_issue_types(value: list[int]) -> list[int]:
        if not set(value) <= {1, 2, 3, 4}:
            raise ValueError("Choose supported Seerr issue types.")
        return sorted(set(value))

    @field_validator("keywords")
    @staticmethod
    def validate_keywords(value: dict[str, str]) -> dict[str, str]:
        if set(value) != set(KEYWORDS):
            raise ValueError("Expected all movie and TV keyword lists.")
        for name, text in value.items():
            if len(text) > 2048:
                raise ValueError("Keep each list under 2,048 characters.")
            words = [item.strip().lower() for item in text.split(",") if item.strip()]
            if not words:
                raise ValueError("Enter at least one phrase in each keyword list.")
            value[name] = ", ".join(dict.fromkeys(words))
        return value


def rules() -> Rules:
    keywords = {}
    for field, name in KEYWORDS.items():
        words = getattr(handlers, name)
        keywords[field] = ", ".join(sorted(words))

    return Rules(
        cleanup_queue=cfg.CLEANUP_QUEUE,
        search_only=cfg.SEARCH_ONLY,
        manual_other=cfg.MANUAL_OTHER,
        pending_days=cfg.WEB_UI_PENDING_DAYS,
        issue_types=[int(n) for n in cfg.ISSUE_TYPES.split(",")],
        review=cfg.WEB_UI_REVIEW,
        by_type=cfg.ISSUE_TYPE_AS_BUCKET,
        blocklist=cfg.BLOCKLIST_ON_REPLACE,
        confirm_import=cfg.CONFIRM_REPLACEMENT_IMPORT,
        close=handlers.CLOSE_ISSUES,
        comment=handlers.COMMENT_ON_ACTION,
        cooldown=handlers._COOLDOWN_SEC,
        media_cooldown=cfg.REMEDIARR_MEDIA_COOLDOWN_SEC,
        keywords=keywords,
    )


def apply_rules(value: Rules) -> None:
    cfg.WEB_UI_REVIEW = value.review
    cfg.SEARCH_ONLY = value.search_only
    cfg.MANUAL_OTHER = value.manual_other
    cfg.CLEANUP_QUEUE = value.cleanup_queue
    cfg.ISSUE_TYPES = ",".join(map(str, value.issue_types))
    cfg.WEB_UI_PENDING_DAYS = value.pending_days
    cfg.ISSUE_TYPE_AS_BUCKET = value.by_type
    cfg.BLOCKLIST_ON_REPLACE = value.blocklist
    cfg.CONFIRM_REPLACEMENT_IMPORT = value.confirm_import
    cfg.SEERR_CLOSE_ISSUES = handlers.CLOSE_ISSUES = value.close
    cfg.SEERR_COMMENT_ON_ACTION = handlers.COMMENT_ON_ACTION = value.comment
    cfg.REMEDIARR_ISSUE_COOLDOWN_SEC = handlers._COOLDOWN_SEC = value.cooldown
    cfg.REMEDIARR_MEDIA_COOLDOWN_SEC = value.media_cooldown

    for field, name in KEYWORDS.items():
        words = value.keywords[field].split(",")
        setattr(handlers, name, {word.strip() for word in words})


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    key: SecretStr = SecretStr("")

    @field_validator("url")
    @staticmethod
    def check_url(value: str) -> str:
        return validate_url(value)

    def resolve(self, name: str) -> str:
        supplied = self.key.get_secret_value().strip()
        if not supplied:
            # Only reuse the saved key for the same address.
            if self.url != current_url(name):
                raise ValueError("Enter an API key for the new address.")
            supplied = current_key(name)
        if not supplied or len(supplied) > 1024 or not supplied.isascii() or not supplied.isprintable():
            raise ValueError("Enter a valid API key.")
        return supplied


def current_url(name: str) -> str:
    return (getattr(cfg, f"{name.upper()}_URL") or "").rstrip("/")


def current_key(name: str) -> str:
    return getattr(cfg, f"{name.upper()}_API_KEY") or ""


def connections() -> dict:
    result = {}
    for name, provider in SERVICES.items():
        url = current_url(name)
        try:
            url = validate_url(url) if url else ""
        except ValueError:
            # Hide credentials embedded in an old URL.
            url = ""
        result[name] = {
            "url": url,
            "configured": bool(url and current_key(name)),
            "name": provider.name,
            "port": provider.port,
            "description": provider.description,
            "optional": provider.optional,
        }
    return result


def ready() -> bool:
    def configured(name: str) -> bool:
        return bool(current_url(name) and current_key(name))

    return configured("seerr") and (
        configured("radarr") or configured("sonarr") or any(
            index and server.headers.get("X-Api-Key")
            for provider in (radarr, sonarr)
            for index, server in provider.instances().items()
        )
    )


def apply_service(name: str, url: str, key: str) -> None:
    # Apply the changes to the running client as well as its configuration.
    setattr(cfg, f"{name.upper()}_URL", url)
    setattr(cfg, f"{name.upper()}_API_KEY", key)
    SERVICES[name].configure(url, key)


def _path() -> Path:
    return cfg.WEB_UI_DIR / "web-ui.json"


def read_overlay() -> dict:
    path = _path()
    if not path.exists():
        return {}

    return json.loads(path.read_text(encoding="utf-8"))


def restore() -> None:
    data = read_overlay()
    for name, provider in SERVICES.items():
        if name not in data:
            continue

        # A disabled service overrides any keys set in the environment.
        if data[name] is None and provider.optional:
            apply_service(name, "", "")
            continue

        connection = Connection.model_validate(data[name])
        apply_service(name, connection.url, connection.resolve(name))

    from app.web import instances, webhooks

    instances.restore(data.get("instances", {}))
    webhooks.restore(data.get("webhooks", {}))

    if "rules" in data:
        apply_rules(Rules.model_validate(data["rules"]))


def persist(name: str, value: dict | None) -> None:
    data = read_overlay()
    if name == "instances" and value:
        # Discard the superseded copy of a legacy dashboard key.
        for service in ("radarr", "sonarr"):
            if f"{service}/0" in value:
                data.pop(service, None)
    data[name] = value
    save_json(_path(), data)
