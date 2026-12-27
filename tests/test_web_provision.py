import asyncio
import json

import httpx
import pytest

from app.web.provision import provision

_CALLBACK = "https://media.local/base/webhook"
_HEADER = "X-Remediarr"
_SECRET = "callback-secret"
_KEY = "service-api-key"


def _seerr():
    # Build the stock API response without depending on template whitespace.
    def variables(*names):
        return {name: "{{" + name + "}}" for name in names}

    def person(prefix):
        return variables(
            *(
                prefix + "_" + field
                for field in (
                    "email",
                    "username",
                    "avatar",
                    "settings_discordId",
                    "settings_telegramChatId",
                )
            )
        )

    template = {
        **variables("notification_type", "event", "subject", "message", "image"),
        "{{media}}": {
            **variables("media_type"),
            "tmdbId": "{{media_tmdbid}}",
            "tvdbId": "{{media_tvdbid}}",
            "status": "{{media_status}}",
            "status4k": "{{media_status4k}}",
        },
        "{{request}}": {**variables("request_id"), **person("requestedBy")},
        "{{issue}}": {**variables("issue_id", "issue_type", "issue_status"), **person("reportedBy")},
        "{{comment}}": {**variables("comment_message"), **person("commentedBy")},
        "{{extra}}": [],
    }
    return {
        "enabled": False,
        "types": 0,
        "embedPoster": True,
        "options": {
            "webhookUrl": "",
            "jsonPayload": json.dumps(template),
            "customHeaders": [],
            "supportVariables": False,
        },
    }


def _arr(complete=False):
    return {
        "implementation": "Webhook",
        "configContract": "WebhookSettings",
        "supportsOnDownload": True,
        "supportsOnUpgrade": True,
        "supportsOnImportComplete": complete,
        "onGrab": True,
        "fields": [{"name": field} for field in ("method", "url", "username", "password", "headers")],
    }


def _run(monkeypatch, service, responses, *, create=True, header=_HEADER):
    requests = []
    original = httpx.AsyncClient
    endpoint = "/api/v1/settings/notifications/webhook" if service == "seerr" else "/api/v3/notification"

    def handle(request):
        assert request.url.host == "nas" and not request.url.query
        assert request.headers["X-Api-Key"] == _KEY
        assert request.method in ("GET", "POST")
        assert request.url.path.startswith("/base" + endpoint)
        suffix = request.url.path.removeprefix("/base" + endpoint)
        payload = json.loads(request.content) if request.content else None
        requests.append((request.method, suffix, payload))
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = reply(requests)
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, text=json.dumps(reply))

    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(handle), **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(httpx, "AsyncClient", client)
        result = asyncio.run(
            provision(service, "https://nas/base/", _KEY, _CALLBACK, header, _SECRET, create=create)
        )
    assert all(value not in str(result) for value in (_SECRET, _KEY, "other-secret"))
    assert not responses
    return result["status"], requests


@pytest.mark.parametrize("service, data", [("seerr", _seerr()), ("sonarr", []), ("radarr", [])])
def test_inspection_does_not_test_or_write(monkeypatch, service, data):
    status, requests = _run(monkeypatch, service, [data], create=False)
    assert status == "missing" and requests == [("GET", "", None)]


@pytest.mark.parametrize("header", ["Authorization", _HEADER])
def test_create_seerr_and_recognize_existing(monkeypatch, header):
    empty = _seerr()
    status, requests = _run(
        monkeypatch,
        "seerr",
        [
            empty,
            httpx.Response(204),
            empty,
            {"options": {"jsonPayload": "encoded"}},
            lambda calls: calls[-2][2],
        ],
        header=header,
    )
    assert status == "created"
    payload = requests[1][2]
    assert requests == [
        ("GET", "", None),
        ("POST", "/test", payload),
        ("GET", "", None),
        ("POST", "", payload),
        ("GET", "", None),
    ]
    assert payload["enabled"] and payload["types"] == 256 | 512 | 2048
    options = payload["options"]
    assert options["webhookUrl"] == _CALLBACK
    assert options["jsonPayload"] == empty["options"]["jsonPayload"]
    if header == "Authorization":
        assert options["authHeader"] == _SECRET and not options["customHeaders"]
    else:
        assert options["customHeaders"] == [{"key": header, "value": _SECRET}]
        assert not options.get("authHeader")
    assert _run(monkeypatch, "seerr", [payload], header=header)[0] == "ready"
    payload["types"] &= ~512
    assert _run(monkeypatch, "seerr", [payload], header=header)[0] == "review"


@pytest.mark.parametrize(
    "change",
    [
        {"webhookUrl": "https://other"},
        {"authHeader": "other-secret"},
        {"customHeaders": [{"key": "X-Example", "value": "other-secret"}]},
        {"jsonPayload": "{}"},
        {"jsonPayload": ""},
        {"supportVariables": True},
        {"customHeaders": None},
        {"unknownOption": True},
    ],
)
def test_never_replace_disabled_or_custom_seerr(monkeypatch, change):
    existing = _seerr()
    existing["options"].update(change)
    assert _run(monkeypatch, "seerr", [existing])[0] == "review"


@pytest.mark.parametrize("service, complete", [("sonarr", True), ("sonarr", False), ("radarr", False)])
def test_create_arr_from_schema(monkeypatch, service, complete):
    other = [{"implementation": "Email", "name": "Mail"}]
    schema = _arr(complete)
    test = {} if service == "sonarr" else httpx.Response(204)
    status, requests = _run(
        monkeypatch,
        service,
        [
            other,
            [schema],
            test,
            other,
            httpx.Response(201),
            lambda calls: [{**calls[-2][2], "supportsOnImportComplete": complete}],
        ],
    )
    assert status == "created"
    payload = requests[2][2]
    assert requests == [
        ("GET", "", None),
        ("GET", "/schema", None),
        ("POST", "/test", payload),
        ("GET", "", None),
        ("POST", "", payload),
        ("GET", "", None),
    ]
    assert payload["name"] == "Remediarr" and payload["implementation"] == "Webhook"
    assert payload["onDownload"] and payload["onUpgrade"] and not payload.get("onGrab")
    assert payload.get("onImportComplete", False) is complete
    assert {item["name"]: item["value"] for item in payload["fields"]} == {
        "url": _CALLBACK,
        "method": 1,
        "headers": [{"key": _HEADER, "value": _SECRET}],
    }


@pytest.mark.parametrize(
    "data",
    [
        {},
        None,
        [None],
        [{"name": "Redacted"}],
        [{"implementation": "Webhook", "enabled": False}],
        [{"implementation": "Email", "name": "remediarr"}],
        [_arr(), _arr()],
    ],
)
def test_arr_conflicts_and_unknowns_are_read_only(monkeypatch, data):
    assert _run(monkeypatch, "sonarr", [data])[0] == "review"


def test_arr_reviews_redacted_headers_and_missing_events(monkeypatch):
    hook = {**_arr(True), "onDownload": True, "onUpgrade": True, "onGrab": False}
    hook["fields"] = [
        {"name": "url", "value": _CALLBACK},
        {"name": "method", "value": 1},
        {"name": "headers", "value": [{"key": _HEADER.lower(), "value": _SECRET}]},
    ]
    assert _run(monkeypatch, "sonarr", [[hook]])[0] == "review"
    hook["onImportComplete"] = True
    assert _run(monkeypatch, "sonarr", [[hook]])[0] == "ready"
    hook["fields"][-1]["value"][0]["value"] = "********"
    assert _run(monkeypatch, "sonarr", [[hook]])[0] == "review"


def test_arr_without_header_support_is_not_created(monkeypatch):
    schema = _arr()
    schema["fields"].pop()
    assert _run(monkeypatch, "radarr", [[], [schema]])[0] == "error"


def test_recheck_after_test_does_not_overwrite_concurrent_change(monkeypatch):
    changed = _seerr()
    changed["options"]["webhookUrl"] = "https://other"
    assert _run(monkeypatch, "seerr", [_seerr(), httpx.Response(204), changed])[0] == "review"
    assert _run(monkeypatch, "radarr", [[], [_arr()], httpx.Response(204), [_arr()]])[0] == "review"


def test_read_back_after_save_cannot_silently_succeed(monkeypatch):
    assert (
        _run(monkeypatch, "seerr", [_seerr(), httpx.Response(204), _seerr(), {}, _seerr()])[0] == "review"
    )


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, text="other-secret"),
        httpx.Response(302, headers={"Location": "https://other"}),
        httpx.Response(200, text="<html>other-secret</html>"),
        httpx.Response(200, json={"ok": False}),
        httpx.ReadTimeout("other-secret"),
    ],
)
def test_failed_test_stops_without_exposing_credentials(monkeypatch, reply):
    assert _run(monkeypatch, "seerr", [_seerr(), reply])[0] == "error"
