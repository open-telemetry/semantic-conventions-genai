import http.client
import ssl
import urllib.error
from io import BytesIO
from unittest.mock import MagicMock, call, patch

import pytest

from semconv_genai import weaver

URL = "https://github.com/open-telemetry/weaver/releases/download/v1/weaver.tar.xz"


@pytest.mark.parametrize("url", ["http://github.com/asset", "https://example.com/asset"])
def test_weaver_rejects_untrusted_urls(tmp_path, url):
    with patch("urllib.request.urlopen") as fetch, pytest.raises(RuntimeError, match="Refusing to download"):
        weaver._download_file(url, tmp_path / "archive")
    fetch.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError(TimeoutError("handshake timed out")),
        urllib.error.URLError(ConnectionResetError("connection reset by peer")),
        urllib.error.HTTPError(URL, 503, "Service Unavailable", http.client.HTTPMessage(), None),
    ],
)
def test_weaver_restarts_truncated_downloads(tmp_path, error, caplog):
    sock = MagicMock()
    sock.makefile.return_value = BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\npartial")
    truncated = http.client.HTTPResponse(sock)
    truncated.begin()
    archive = tmp_path / "archive"
    with (
        patch("urllib.request.urlopen", side_effect=[truncated, error, BytesIO(b"ok")]) as fetch,
        patch("time.sleep") as sleep,
    ):
        weaver._download_file(URL, archive)
    assert fetch.call_args_list == [call(URL, timeout=120)] * 3
    assert sleep.call_args_list == [call(1), call(2)]
    assert "Weaver" in caplog.text
    assert str(error) in caplog.text
    assert truncated.closed
    if isinstance(error, urllib.error.HTTPError):
        assert error.closed
    assert archive.read_bytes() == b"ok"


@pytest.mark.parametrize(
    ("error", "attempts"),
    [
        (TimeoutError("timed out"), 3),
        (urllib.error.HTTPError(URL, 404, "Not Found", http.client.HTTPMessage(), None), 1),
        (urllib.error.URLError(ssl.SSLCertVerificationError("invalid certificate")), 1),
    ],
)
def test_weaver_does_not_cache_failed_downloads(tmp_path, monkeypatch, error, attempts):
    monkeypatch.setenv("WEAVER_CACHE", str(tmp_path))
    with (
        patch("shutil.which", return_value=None),
        patch.object(weaver, "_weaver_asset_name", return_value="weaver.tar.xz"),
        patch("urllib.request.urlopen", side_effect=error) as fetch,
        patch("time.sleep") as sleep,
        pytest.raises(RuntimeError, match="Failed to fetch Weaver") as failure,
    ):
        weaver.ensure_weaver()
    assert failure.value.__cause__ is error
    if isinstance(error, urllib.error.HTTPError):
        assert error.closed
    assert fetch.call_count == attempts
    assert sleep.call_count == attempts - 1
    assert not list(tmp_path.iterdir())
