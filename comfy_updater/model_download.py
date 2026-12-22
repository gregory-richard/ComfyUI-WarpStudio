"""Stream one model file from a Civitai download link into place.

The file is written to ``<target>.part`` while it is hashed, checked against
Civitai's SHA-256 and only then renamed to its name. An existing file is never
overwritten.

A connection that drops is taken up again where it stopped. When that keeps
failing, the ``.part`` stays, and the next download of the same file goes on
from it. Stop, a wrong hash or a file that can't be written deletes it.

The API key goes only to Civitai hosts over https. Civitai answers a model
download with a redirect to its storage host, which is followed without the key
as long as it is a public https address.
"""

from __future__ import annotations

import hashlib
import ipaddress
import itertools
import os
import re
import shutil
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urljoin, urlsplit

import requests

from .civitai_client import _is_civitai_https_url, _retry_after_seconds
from .constants import USER_AGENT
from .renamer import _match_file

API_KEY_MESSAGE = "Civitai needs an API key for this download: Settings → Warp Studio → Civitai Network → API Key"
HASH_MESSAGE = "The downloaded file doesn't match Civitai's SHA-256. It was deleted."
EARLY_STOP_MESSAGE = "The download stopped early. Try again: it goes on where it stopped."
NO_SHA_MESSAGE = "Civitai lists no SHA-256 for this file, so it can't be checked."
NO_SPACE_MESSAGE = "Not enough space for {name}: it needs {needed} and the drive has {free} free."
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
# A virus scanner holds a freshly written file while it reads it (Windows: WinError 32),
# up to a minute for a checkpoint.
RENAME_TRIES = 121
RENAME_DELAY = 0.5
# Failures in a row that a download waits out, and what counts as getting on again.
RESUME_TRIES = 5
RESUME_GAIN = 16 * 1024 * 1024
RESUME_MAX_DELAY = 30.0
_BUSY_STATUSES = (429, 502, 503, 504)
_CONTENT_RANGE = re.compile(r"bytes (?:(\d+)-\d+|\*)/(\d+|\*)", re.IGNORECASE)
_URL_QUERY = re.compile(r"(https?://[^\s?#'\"<>]+)[?#][^\s'\"<>]*")


class DownloadError(RuntimeError):
    """A download that failed. The text is what the card shows."""


class DownloadStopped(Exception):
    """The user stopped the download."""


class _TryAgain(DownloadError):
    """A failure that may pass on its own. ``wait`` is the pause the server asked for, if any."""

    def __init__(self, message: str, wait: Optional[float] = None) -> None:
        super().__init__(message)
        self.wait = wait


class _NoSuchRange(Exception):
    """The server has nothing from that byte on. ``size`` is the whole file's, 0 when unknown."""

    def __init__(self, size: int) -> None:
        super().__init__()
        self.size = size


def pick_file(version: dict, sha256: str = "") -> Optional[dict]:
    """The file of a version that a hash names, else the primary (or first main) file."""
    return _match_file(version, sha256)


def file_sha256(file: dict) -> str:
    """A file's SHA-256, lowercased, or an empty string when Civitai lists none."""
    hashes = file.get("hashes") if isinstance(file, dict) and isinstance(file.get("hashes"), dict) else {}
    value = hashes.get("SHA256") or hashes.get("sha256") or ""
    return value.strip().lower() if isinstance(value, str) else ""


def is_public_https(url: str) -> bool:
    """An https URL whose host is not localhost or a local, private or reserved IP address."""
    if re.search(r"[@\\]", re.split(r"[/?#]", url.split("://", 1)[-1], maxsplit=1)[0]):
        return False
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if parts.scheme != "https" or not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def open_download(
    session, url: str, *, api_key: str, timeout: float, max_redirects: int = 5, start: int = 0
):
    """Follow a download link hop by hop and return the final streaming response.

    ``start`` asks for the file from that byte on; a server may still send all of it.
    """
    url = _normalise(url)
    if not _is_civitai_https_url(url):
        raise DownloadError("Refused a download link that isn't Civitai's.")
    for hop in itertools.count():
        on_civitai = _is_civitai_https_url(url)
        headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        if on_civitai and api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if start:
            headers["Range"] = f"bytes={start}-"
        response = session.get(
            url,
            headers=headers,
            stream=True,
            timeout=(timeout, timeout),
            allow_redirects=False,
        )
        try:
            location = response.headers.get("Location")
            if response.status_code not in _REDIRECT_STATUSES or not location:
                _check_answer(response, on_civitai=on_civitai, start=start)
                return response
            if hop >= max_redirects:
                raise DownloadError("Too many redirects.")
            url = _normalise(urljoin(url, location))
            if not _is_civitai_https_url(url) and not is_public_https(url):
                raise DownloadError(f"Refused a redirect to {urlsplit(url).hostname or 'that address'}.")
        except BaseException:
            response.close()
            raise
        response.close()


def _check_answer(response, *, on_civitai: bool, start: int) -> None:
    """Raise unless the answer is the file."""
    status = response.status_code
    answered = 200 <= status < 300
    # Civitai asks for a sign-in with a page.
    page = str(response.headers.get("Content-Type", "")).lower().startswith("text/html")
    if on_civitai and (status in (401, 403) or (answered and page)):
        raise DownloadError(API_KEY_MESSAGE)
    if answered:
        return
    if status == 416 and start:
        raise _NoSuchRange(_content_range(response)[1])
    message = f"The download failed (HTTP {status} {getattr(response, 'reason', '')})."
    if status in _BUSY_STATUSES:
        raise _TryAgain(message, _retry_after_seconds(response))
    raise DownloadError(message)


def _normalise(url: str) -> str:
    """The URL as requests will send it, so the checks see the host that is really connected to."""
    try:
        return requests.Request("GET", url).prepare().url or ""
    except (requests.RequestException, ValueError):
        return ""


def download_to(
    target: Path,
    url: str,
    sha256: str,
    *,
    session,
    api_key: str,
    timeout: float,
    should_stop: Callable[[], bool],
    on_progress: Callable[[int, int], None],
    expected_size: int = 0,
    chunk_size: int = 1024 * 1024,
) -> None:
    """Download one file to ``target``, through a ``.part`` file checked against ``sha256``."""
    target = Path(target)
    _refuse_existing(target)
    if not sha256:
        raise DownloadError(NO_SHA_MESSAGE)
    wanted = sha256.strip().lower()

    def ask(start: int):
        return open_download(session, url, api_key=api_key, timeout=timeout, start=start)

    def receive() -> None:
        _receive_all(
            part, ask, target=target, should_stop=should_stop, on_progress=on_progress,
            expected_size=expected_size, chunk_size=chunk_size,
        )

    part = _Part(target.with_name(target.name + ".part"))
    try:
        part.read_leftover(chunk_size, should_stop)
        receive()
        if part.leftover and part.digest.hexdigest() != wanted:
            # The leftover was not this file's: once more, from the start.
            part.discard()
            _refuse_existing(target)
            receive()
        if part.digest.hexdigest() != wanted:
            part.discard()
            raise DownloadError(HASH_MESSAGE)
        _move_into_place(part.path, target, should_stop)
    except (requests.RequestException, DownloadError) as exc:
        # What is there stays: the next download of this file goes on from it.
        _close(part.handle)
        if not _size(part.path):
            _drop(part.path)
        if isinstance(exc, DownloadError):
            raise
        if part.received:
            raise DownloadError(EARLY_STOP_MESSAGE) from exc
        raise DownloadError(f"The download failed: {_without_queries(str(exc))}"[:300]) from exc
    except BaseException:
        _close(part.handle)
        _drop(part.path)
        raise


def _refuse_existing(target: Path) -> None:
    if target.exists():
        raise FileExistsError(f"A file named {target.name} is already there.")


class _Part:
    """The ``.part`` a download goes through: how much of it is there, and the SHA-256 of that."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.handle = None
        self.received = False
        self.start_over()

    def start_over(self) -> None:
        """Count from nothing again; ``open`` then empties the file."""
        self.digest = hashlib.sha256()
        self.written = 0
        self.leftover = False

    def read_leftover(self, chunk_size: int, should_stop: Callable[[], bool]) -> None:
        """Hash what an earlier download left. The hash at the end tells whether it was this file's."""
        try:
            handle = open(self.path, "rb")
        except FileNotFoundError:
            return
        with handle:
            while chunk := handle.read(chunk_size):
                self.digest.update(chunk)
                self.written += len(chunk)
                if should_stop():
                    raise DownloadStopped()
        self.leftover = self.written > 0

    def open(self) -> None:
        if self.handle is None:
            self.handle = open(self.path, "ab")
        if not self.written:
            self.handle.truncate(0)

    def write(self, chunk: bytes) -> None:
        self.handle.write(chunk)
        self.digest.update(chunk)
        self.written += len(chunk)
        self.received = True

    def close(self) -> None:
        if self.handle is None:
            return
        # On the drive before the name: after a power cut, a file under its name is whole.
        self.handle.flush()
        os.fsync(self.handle.fileno())
        self.handle.close()
        self.handle = None

    def discard(self) -> None:
        self.path.unlink(missing_ok=True)
        self.received = False
        self.start_over()


def _receive_all(
    part: _Part, ask, *, target: Path, should_stop, on_progress, expected_size: int, chunk_size: int
) -> None:
    """Fill the ``.part`` and close it, taking a connection that dropped up again where it stopped."""
    failures = 0
    while True:
        began = part.written
        try:
            _receive(
                part, ask, target=target, should_stop=should_stop, on_progress=on_progress,
                expected_size=expected_size, chunk_size=chunk_size,
            )
            break
        except _NoSuchRange as exc:
            if exc.size == part.written:
                break  # The leftover is the whole file.
            part.start_over()
        except (requests.RequestException, _TryAgain) as exc:
            failures = 1 if part.written - began >= RESUME_GAIN else failures + 1
            # A host that never answered is an error at once; only a download under way waits.
            offline = isinstance(exc, requests.RequestException) and not part.received
            if offline or failures > RESUME_TRIES:
                raise
            _pause(getattr(exc, "wait", None) or min(2.0**failures, RESUME_MAX_DELAY), should_stop)
    part.close()


def _receive(part: _Part, ask, *, target: Path, should_stop, on_progress, expected_size: int, chunk_size: int) -> None:
    """Ask once for what the ``.part`` still lacks, and add it."""
    response = ask(part.written)
    try:
        start, length = _span(response)
        if start and start != part.written:
            raise _NoSuchRange(0)
        if not start:
            part.start_over()
        total = length or max(int(expected_size or 0), 0)
        check_free_space(target, length - part.written, reclaimed=0 if part.written else _size(part.path))
        part.open()
        for chunk in response.iter_content(chunk_size=chunk_size):
            if not chunk:
                continue
            part.write(chunk)
            on_progress(part.written, total)
            if should_stop():
                raise DownloadStopped()
        if part.written < length:
            raise _TryAgain(EARLY_STOP_MESSAGE)
    finally:
        _close(response)


def _span(response) -> tuple[int, int]:
    """The byte an answer starts at and the whole file's size, 0 when it doesn't say."""
    length = _content_length(response)
    if response.status_code != 206:
        return 0, length
    start, size = _content_range(response)
    return start, size or (start + length if length else 0)


def _content_range(response) -> tuple[int, int]:
    """The first byte and the whole size of a ``Content-Range``; 0 for what it doesn't say."""
    match = _CONTENT_RANGE.match(str(response.headers.get("Content-Range") or "").strip())
    if not match:
        return 0, 0
    first, size = match.groups()
    return int(first or 0), int(size) if size != "*" else 0


def _pause(seconds: float, should_stop: Callable[[], bool]) -> None:
    """Wait before the next try; Stop ends it within half a second."""
    until = time.monotonic() + seconds
    while (left := until - time.monotonic()) > 0:
        if should_stop():
            raise DownloadStopped()
        time.sleep(min(left, 0.5))


def _without_queries(text: str) -> str:
    """The text with every URL's query string cut off: a signed link must not reach the card."""
    text = _URL_QUERY.sub(lambda match: match.group(1), text)
    # urllib3 writes "url: /path?query" with no scheme or host.
    return re.sub(r"(\burl: [^\s?]+)\?[^\s)]*", r"\1", text)


def check_free_space(target: Path, needed: int, *, reclaimed: int = 0) -> None:
    """Refuse a file of ``needed`` bytes that can't fit beside ``target``, before any of it is written.

    ``reclaimed`` is what writing it frees. An unknown size, or a drive that
    doesn't say how full it is (some shares answer 0 of 0), refuses nothing.
    """
    try:
        space = shutil.disk_usage(target.parent)
    except (OSError, ValueError):
        return
    free = space.free + reclaimed
    if space.total > 0 and needed > free:
        raise DownloadError(
            NO_SPACE_MESSAGE.format(name=target.name, needed=_gigabytes(needed), free=_gigabytes(free))
        )


def _gigabytes(size: int) -> str:
    return f"{size / 1024**3:.1f} GB"


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _move_into_place(part: Path, target: Path, should_stop: Callable[[], bool]) -> None:
    """Rename the checked ``.part`` to its name, waiting out a lock on it; never overwrites."""
    reason: Optional[OSError] = None
    for attempt in range(max(RENAME_TRIES, 1)):
        if attempt:
            if should_stop():
                raise DownloadStopped()
            time.sleep(RENAME_DELAY)
        _refuse_existing(target)
        try:
            os.rename(part, target)
            return
        except PermissionError as exc:
            reason = exc
    raise DownloadError(f"Could not move the finished download into place: {reason}"[:300]) from reason


def _content_length(response) -> int:
    try:
        return max(int(response.headers.get("Content-Length") or 0), 0)
    except (TypeError, ValueError):
        return 0


def _close(*items) -> None:
    for item in items:
        if item is not None:
            try:
                item.close()
            except Exception:
                pass


def _drop(part: Path) -> None:
    """Delete the ``.part``; its file is closed first (Windows can't unlink an open one)."""
    try:
        part.unlink()
    except OSError:
        pass
