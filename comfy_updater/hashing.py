from __future__ import annotations

import functools
import hashlib
import os
import threading
import time
from pathlib import Path
from typing import Callable, Iterable

from .path_identity import path_key
from .sidecar import read_data_file, write_json

HASHES_FILENAME = "hashes.json"
# How often a long run saves what it hashed, besides at its end.
SAVE_SECONDS = 30
_SAVE_LOCK = threading.Lock()


class HashingCancelled(Exception):
    """Raised when ``should_stop`` asks to abandon a hash midway."""


def sha256_file(
    file_path: Path,
    chunk_size: int = 1024 * 1024,
    should_stop: Callable[[], bool] | None = None,
) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            # A checkpoint takes minutes to hash; Stop must not wait for it.
            if should_stop and should_stop():
                raise HashingCancelled(str(file_path))
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class HashCache:
    """The SHA-256 of model files by path, size and change time, in one file of the data folder.

    A checkpoint takes minutes to read. When Civitai can't be asked, nothing is
    written beside the file, so without this the next run would read it again.
    """

    def __init__(self, data_dir: Path) -> None:
        self._file = Path(data_dir) / HASHES_FILENAME
        self._known = self._load()
        self._gone: set[str] = set()
        self._changed = False
        self._saved_at = time.monotonic()

    def sha256(self, path: Path, compute: Callable[[], str], *, fresh: bool = False) -> str:
        """The kept hash while the file's size and change time are the same, else ``compute()``'s, then kept.

        ``fresh`` computes it whatever is kept.
        """
        key = path_key(str(path))
        # Taken before the file is read: one written to meanwhile no longer matches it.
        stat = path.stat()
        stamp = [stat.st_size, stat.st_mtime_ns]
        kept = self._known.get(key)
        if kept and kept[:2] == stamp and not fresh:
            return kept[2]
        value = compute()
        self._known[key] = [*stamp, value]
        self._gone.discard(key)
        self._changed = True
        if time.monotonic() - self._saved_at >= SAVE_SECONDS:
            self.save()
        return value

    def prune(self, roots: Iterable[Path], listed: Iterable[Path]) -> None:
        """Forget the files gone from ``roots``, where ``listed`` is every model file there is now.

        A root that lists nothing may be a drive that is not mounted, and a link
        that leads nowhere one that is unplugged: what was below them is kept.
        """
        here = {path_key(str(path)) for path in listed}
        tops = [path_key(str(root)).rstrip(os.sep) + os.sep for root in roots]
        tops = tuple(top for top in tops if any(path.startswith(top) for path in here))
        behind_dead_link = functools.lru_cache(maxsize=None)(_behind_dead_link)
        for key in [key for key in self._known if key not in here and key.startswith(tops)]:
            if os.path.lexists(key) or behind_dead_link(os.path.dirname(key)):
                continue
            del self._known[key]
            self._gone.add(key)
            self._changed = True

    def save(self) -> None:
        """Write what is new, beside what another user of the file wrote meanwhile; a failure is only printed."""
        self._saved_at = time.monotonic()
        if not self._changed:
            return
        with _SAVE_LOCK:
            files = {**self._load(), **self._known}
            for key in self._gone:
                files.pop(key, None)
            try:
                write_json(self._file, {"files": files}, compact=True)
            except OSError as exc:
                print(f"Civitai updater: could not save the file hashes ({exc}).")
                return
        self._changed = False

    def _load(self) -> dict[str, list]:
        payload = read_data_file(self._file)
        files = payload.get("files") if payload else None
        if not isinstance(files, dict):
            return {}
        return {
            key: kept
            for key, kept in files.items()
            if isinstance(kept, list) and len(kept) == 3 and isinstance(kept[2], str) and len(kept[2]) == 64
        }


def _behind_dead_link(folder: str) -> bool:
    """Whether a missing folder is out of reach (a junction to an unplugged drive) rather than deleted."""
    while not os.path.isdir(folder):
        above = os.path.dirname(folder)
        if os.path.lexists(folder) or above == folder:
            return True
        folder = above
    return False

