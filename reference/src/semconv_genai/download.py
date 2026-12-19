"""Archive downloads for the reference tooling."""

from __future__ import annotations

import http.client
import logging
import shutil
import socket
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

FETCH_TIMEOUT_SECONDS = 120
FETCH_ATTEMPTS = 3


def _is_retryable_fetch_error(exc: OSError | http.client.HTTPException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return 500 <= exc.code < 600
    cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(cause, socket.gaierror):
        return cause.errno == socket.EAI_AGAIN
    return isinstance(cause, (TimeoutError, ConnectionError, ssl.SSLEOFError, http.client.HTTPException))


def download_archive(url: str, archive: Path, *, name: str) -> None:
    """Restart the transfer on transient network failures and HTTP 5xx responses."""
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
                # HTTPResponse.read(size) can hit EOF with bytes still outstanding from Content-Length.
                if isinstance(response, http.client.HTTPResponse) and response.length:
                    raise http.client.HTTPException(f"Incomplete response ({response.length} bytes missing)")
            return
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            if attempt == FETCH_ATTEMPTS or not _is_retryable_fetch_error(exc):
                raise RuntimeError(f"Failed to fetch {name} from {url}: {exc}") from exc
            logger.warning("Failed to fetch %s (attempt %d/%d), retrying: %s", name, attempt, FETCH_ATTEMPTS, exc)
            time.sleep(attempt)
