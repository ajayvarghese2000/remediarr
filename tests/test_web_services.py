import asyncio
import shutil
import ssl
import subprocess

import httpx
import pytest

from app.config import cfg
from app.services import radarr
from app.services.health import _ping_json
from app.web.services import probe, validate_url


@pytest.mark.parametrize(
    "url",
    [
        "localhost:5055",
        "ftp://sonarr",
        "http://",
        "http://bad host",
        "http://host\n",
        "http://user:secret@host",
        "https://@host",
        "http://host?key",
        "http://host#",
        "http://host:",
        "http://host:0",
        "http://host:65536",
        "http://host:port",
        "http://host\\@other",
        "http://host..local",
        "http://[::1]bad",
        "http://[::1",
        "http://256.0.0.1",
        "http://%40host",
    ],
)
def test_invalid_service_url(url):
    with pytest.raises(ValueError):
        validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8989",
        "https://nas.local/sonarr",
        "http://[::1]:7878",
        "http://10.0.0.1:6767",
        "https://radarr_4k",
    ],
)
def test_valid_service_url(url):
    assert validate_url(url + "/") == url


def _mock_http(monkeypatch, handler):
    original = httpx.AsyncClient

    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)


@pytest.mark.parametrize(
    "service, path, payload, version",
    [
        ("seerr", "/api/v1/auth/me", {"id": 1, "email": "private"}, None),
        ("radarr", "/api/v3/system/status", {"appName": "Radarr", "version": "6.0.2.1"}, "6.0.2.1"),
        ("sonarr", "/api/v3/system/status", {"appName": "Sonarr", "version": "4.0.1.5"}, "4.0.1.5"),
        ("bazarr", "/api/system/status", {"data": {"bazarr_version": "v1.5.6-beta.3"}}, "v1.5.6-beta.3"),
    ],
)
def test_probe_service(monkeypatch, service, path, payload, version):
    def handler(request):
        assert request.method == "GET"
        assert str(request.url) == "https://nas/base" + path
        assert request.headers["X-Api-Key"] == "private"
        return httpx.Response(200, json=payload)

    _mock_http(monkeypatch, handler)
    result = asyncio.run(probe(service, "https://nas/base/", "private"))
    assert result["ok"] and result["ms"] >= 0 and result["version"] == version
    assert "private" not in str(result)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, text="private"),
        httpx.Response(302, headers={"Location": "https://other"}),
        httpx.Response(200, text="<html>private</html>"),
        httpx.Response(200, json={"appName": "Radarr"}),
        httpx.Response(200, json={"id": 1, "note": "x" * 262144}),
        httpx.ConnectError("private"),
        httpx.ReadTimeout("private"),
    ],
)
def test_bad_response_does_not_leak_secrets(monkeypatch, reply):
    def handler(request):
        assert request.url.host == "nas"
        if isinstance(reply, Exception):
            raise reply
        return reply

    _mock_http(monkeypatch, handler)
    result = asyncio.run(probe("seerr", "https://nas", "private"))
    assert not result["ok"] and "private" not in str(result)


def test_never_return_echoed_key_as_version(monkeypatch):
    def handler(request):
        version = "1.2.3-" + request.headers["X-Api-Key"]
        return httpx.Response(200, json={"appName": "Radarr", "version": version})

    _mock_http(monkeypatch, handler)
    result = asyncio.run(probe("radarr", "https://nas", "private"))
    assert result["version"] is None and "private" not in str(result)


def test_service_mismatch(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"appName": "Sonarr", "version": "4.0.0"})

    _mock_http(monkeypatch, handler)
    assert not asyncio.run(probe("radarr", "https://nas", "private"))["ok"]


def test_invalid_ca_file(monkeypatch, tmp_path):
    certificate = tmp_path / "private.pem"
    certificate.write_text("invalid certificate")
    monkeypatch.setattr(cfg, "REMEDIARR_CA_FILE", str(certificate))
    result = asyncio.run(probe("seerr", "https://localhost", "private"))
    assert not result["ok"]
    assert "REMEDIARR_CA_FILE" in result["message"]
    assert "private" not in str(result)


@pytest.mark.skipif(not shutil.which("openssl"), reason="OpenSSL is required for the TLS test")
def test_https_with_local_ca(monkeypatch, tmp_path):
    certificate = tmp_path / "server.pem"
    key = tmp_path / "server.key"
    command = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
    command.extend(["-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"])
    command.extend(["-keyout", str(key), "-out", str(certificate)])
    subprocess.run(command, capture_output=True, check=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)

    # Only requests with a completed TLS handshake should reach the test server.
    requests = []

    async def respond(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        requests.append(request)
        body = b'{"appName":"Radarr","version":"6.0.2"}'
        headers = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\n\r\n"
        writer.write(headers + body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def check():
        async with await asyncio.start_server(respond, "127.0.0.1", 0, ssl=context) as server:
            url = f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}/radarr"
            monkeypatch.setattr(cfg, "REMEDIARR_CA_FILE", None)
            failed = await probe("radarr", url, "demo")
            assert not failed["ok"] and "Certificate" in failed["message"]
            assert not requests

            monkeypatch.setattr(cfg, "REMEDIARR_CA_FILE", str(certificate))
            connected = await probe("radarr", url, "demo")
            assert connected["ok"] and connected["version"] == "6.0.2"

            status = url + "/api/v3/system/status"
            headers = {"X-Api-Key": "demo"}
            assert await _ping_json(status, headers) == (True, "200")
            async with radarr._client_lazy() as client:
                assert (await client.get(status, headers=headers)).status_code == 200

    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setattr(radarr, "_client", None)
    asyncio.run(check())
    assert len(requests) == 3
    for request in requests:
        assert request.startswith(b"GET /radarr/api/v3/system/status ")
        assert b"X-Api-Key: demo\r\n" in request
