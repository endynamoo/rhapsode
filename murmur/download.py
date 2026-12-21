"""Download a file to disk, atomically, with progress the UI can draw.

Two things in the app fetch large files: the Kokoro voice (bootstrap) and the
on-device translator (localmt). Both want the same contract - write to `.part`,
report bytes as they arrive, fail loudly instead of hanging, and never leave a
half-written file where the app will treat it as complete.
"""
from __future__ import annotations

import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

#: Called as progress(downloaded_bytes, total_bytes, megabytes_per_second).
#: `total` is 0 when the server sends no Content-Length.
Progress = Callable[[int, int, float], None]


class DownloadError(Exception):
    """A download that did not complete, with something a person can read."""


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects (GitHub and Hugging Face both use them) but never to plain http.

    The checksum would still catch a substituted file, but a downgrade is refused
    outright rather than read and then thrown away.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(newurl, code, "refused a redirect off https",
                                         headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_HttpsOnlyRedirect)


def _open(url: str, timeout: float):
    """One place every download is opened (and the seam tests patch)."""
    return _opener.open(url, timeout=timeout)


def fetch(url: str, dest: Path, *, sha256: str, progress: Progress | None = None,
          timeout: float = 60.0, chunk: int = 256 * 1024) -> Path:
    """Download `url` to `dest` through `dest.part`, then rename it into place.

    `timeout` is per socket operation: a stalled connection raises instead of holding
    a first-run screen open forever, which `urlretrieve` (no timeout) did. `sha256` is
    required: everything the app downloads is run or loaded, so a file that does not
    match its pinned checksum is deleted and refused, never used.
    """
    import hashlib

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    started = time.time()
    downloaded = 0
    digest = hashlib.sha256()
    try:
        with _open(url, timeout) as response, open(tmp, "wb") as handle:
            headers = response.headers
            total = int(headers.get("content-length") or headers.get("Content-Length") or 0)
            while True:
                block = response.read(chunk)
                if not block:
                    break
                handle.write(block)
                digest.update(block)
                downloaded += len(block)
                if progress is not None:
                    elapsed = max(time.time() - started, 0.001)
                    progress(downloaded, total, downloaded / elapsed / 1e6)
        if downloaded == 0:
            raise DownloadError(f"{url} answered with no data")
        if total and downloaded != total:
            # A connection that closes early ends the read with no error.
            raise DownloadError(f"{dest.name} was cut off ({downloaded} of {total} bytes); "
                                "try again")
        if not sha256:
            raise DownloadError(f"{dest.name} has no pinned checksum; refusing to use it")
        if digest.hexdigest().lower() != sha256.lower():
            raise DownloadError(
                f"{dest.name} did not match its checksum "
                f"({digest.hexdigest()[:12]}...) - the download is damaged or the file changed"
            )
        os.replace(tmp, dest)
        return dest
    except DownloadError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001 - the caller decides what to say
        tmp.unlink(missing_ok=True)
        raise DownloadError(f"{url}: {exc}") from exc
