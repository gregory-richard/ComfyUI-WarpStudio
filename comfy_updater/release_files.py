"""The files of a release that Download offers, the user's variant first.

A release can hold several weights files (bf16, int8, int4...), and Civitai's
primary one is often not the one the user keeps. The variant is read from the
files the user has or had of the model: its SHA-256 when the check hashed it,
else its size on disk, else the precision its name ends with ("beta7 int8")
names a file of an older version on Civitai, whose precision (and name) picks
the closest file of the new one.
Only a file Civitai lists a SHA-256 for, with no flagged scan, can be picked:
the download is checked against that hash.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from .constants import SUPPORTED_MODEL_EXTENSIONS
from .naming_scheme import parse_stem
from .renamer import MAIN_FILE_TYPES

UNCHECKED_REASON = "Civitai hasn't checked this file yet."
NO_SHA_REASON = "Civitai lists no SHA-256 for this file."
FLAGGED_REASON = "Civitai's scan flagged this file."
_SEPARATORS = "_-. "
_TOKEN = re.compile(r"[a-z]+|\d+")
# The precisions a file name can end its version with, as the renamer and Civitai write them.
_NAME_PRECISIONS = frozenset(
    {"fp32", "fp16", "bf16", "fp8", "int8", "int4", "nf4", "q8_0", "q6_k", "q5_k", "q4_k"}
)
# Civitai's sizeKB and a file's bytes / 1024 agree to well within this.
_SIZE_SLACK_KB = 1.0


def release_files(model: dict, version_id: str, owned: list[dict]) -> dict:
    """``{"files": [...], "like": version name}`` for one release of ``model``.

    ``owned`` lists the user's files of the model as ``{"versionId", "sha256"}``.
    Each file is ``{id, name, short, fp, sizeKB, primary, checked, reason, guess}``,
    in Civitai's order with the guess (the file most like the newest one the user
    had) first; ``like`` names that file's version, or is "" without a guess.
    """
    versions = _versions(model)
    version = next((v for v in versions if str(v.get("id")) == str(version_id)), None)
    if version is None:
        return {"files": [], "like": ""}
    candidates = _weights(version)
    shorts = _short_names([_stem(f) for f in candidates])
    had = _variant(versions, owned)
    guess = _guess(candidates, had[0]) if had else None
    files = [
        {
            "id": str(f.get("id")),
            "name": _text(f.get("name")),
            "short": short,
            "fp": _fp(f),
            "sizeKB": f.get("sizeKB") if isinstance(f.get("sizeKB"), (int, float)) else 0,
            "primary": f.get("primary") is True,
            "checked": not _reason(f),
            "reason": _reason(f),
            "guess": f is guess,
        }
        for f, short in zip(candidates, shorts)
    ]
    files.sort(key=lambda entry: not entry["guess"])  # stable: the rest keep Civitai's order
    return {"files": files, "like": had[1] if had and guess is not None else ""}


def owned_file(item: dict, *, stat: Callable = os.stat) -> dict:
    """What a check row says of the user's file: its version, hash, size on disk and named precision.

    A deleted, archived or info-only row is never looked for on disk (an archive
    drive can be asleep); its name still says the precision.
    """
    path = item.get("filePath") or item.get("modelPath") or ""
    path = path if isinstance(path, str) else ""
    size_kb = 0.0
    if path and not (item.get("deleted") or item.get("archived") or item.get("metadataOnly")):
        try:
            size_kb = stat(path).st_size / 1024
        except OSError:
            size_kb = 0.0
    return {
        "versionId": str(item.get("localVersionId") or ""),
        "sha256": str(item.get("localHash") or "").lower(),
        "sizeKB": size_kb,
        "precision": precision_in_name(Path(path).stem) if path else "",
    }


def precision_in_name(stem: str) -> str:
    """The precision a name ends its version with ("beta7 int8" says int8), else ""."""
    words = parse_stem(stem).version.lower().split()
    return words[-1] if words and words[-1] in _NAME_PRECISIONS else ""


def file_by_id(version: dict, file_id: str) -> dict | None:
    """The file of ``version`` with Civitai's id ``file_id``, or None."""
    files = version.get("files") if isinstance(version, dict) else None
    for item in files if isinstance(files, list) else []:
        if isinstance(item, dict) and str(item.get("id")) == str(file_id):
            return item
    return None


def _versions(model) -> list[dict]:
    versions = model.get("modelVersions") if isinstance(model, dict) else None
    return [v for v in versions if isinstance(v, dict)] if isinstance(versions, list) else []


def _weights(version: dict) -> list[dict]:
    """A release's weights files: the model-typed ones, else any with a weights extension."""
    files = version.get("files") if isinstance(version.get("files"), list) else []
    weights = [
        f
        for f in files
        if isinstance(f, dict)
        and _text(f.get("name")).lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS))
    ]
    mains = [f for f in weights if f.get("type") in MAIN_FILE_TYPES]
    return mains or weights


def _variant(versions: list[dict], owned: list[dict]) -> tuple | None:
    """The newest file the user had that Civitai still lists, and its version's name."""
    entries = [o for o in owned if isinstance(o, dict)]
    for version in versions:  # Civitai lists the newest version first
        files = [f for f in version.get("files") or [] if isinstance(f, dict)]
        for entry in entries:
            if str(entry.get("versionId") or "") != str(version.get("id")):
                continue
            had = _owned_match(files, entry)
            if had is not None:
                return had, _text(version.get("name"))
    return None


def _owned_match(files: list[dict], entry: dict) -> dict | None:
    """The file of an old version the entry was: by hash, by size, else only by its precision."""
    sha = str(entry.get("sha256") or "").lower()
    if sha:
        hit = next((f for f in files if _sha(f) == sha), None)
        if hit is not None:
            return hit
    size = entry.get("sizeKB") if isinstance(entry.get("sizeKB"), (int, float)) else 0
    if size > 0:
        hit = next((f for f in files if abs(_size(f) - size) <= _SIZE_SLACK_KB), None)
        if hit is not None:
            return hit
    precision = str(entry.get("precision") or "").lower()
    same = [f for f in files if precision and _fp(f) == precision]
    if len(same) == 1:
        return same[0]
    # Several files of that precision: which one is unknown, only the precision is.
    return {"metadata": {"fp": precision}} if same else None


def _guess(candidates: list[dict], had: dict) -> dict | None:
    """The file of the same precision as ``had`` that is most like it, among those that can be picked."""
    fp = _fp(had)
    same = [f for f in candidates if not _reason(f) and fp and _fp(f) == fp]
    if not same:
        return None
    had_tokens = _tokens(_stem(had))
    had_size = _size(had)

    def score(f: dict) -> tuple:
        tokens = _tokens(_stem(f))
        union = len(tokens | had_tokens) or 1
        closeness = -abs(_size(f) - had_size) if had_size else 0
        return (len(tokens & had_tokens) / union, closeness, f.get("primary") is True)

    # The first of equals: Civitai's order.
    return max(same, key=score)


def _short_names(stems: list[str]) -> list[str]:
    """Each stem without the start all of them share, cut back to a separator."""
    if len(stems) < 2:
        return stems
    prefix = os.path.commonprefix(stems)
    cut = max(prefix.rfind(sep) for sep in _SEPARATORS) + 1
    return [stem[cut:] or stem for stem in stems]


def _reason(f: dict) -> str:
    """Why a file can't be downloaded, or ""."""
    scans = (f.get("virusScanResult"), f.get("pickleScanResult"))
    if "Danger" in scans:
        return FLAGGED_REASON
    if _sha(f):
        return ""
    return UNCHECKED_REASON if "Pending" in scans else NO_SHA_REASON


def _sha(f: dict) -> str:
    hashes = f.get("hashes") if isinstance(f.get("hashes"), dict) else {}
    value = hashes.get("SHA256") or hashes.get("sha256") or ""
    return value.strip().lower() if isinstance(value, str) else ""


def _size(f: dict) -> float:
    value = f.get("sizeKB")
    return float(value) if isinstance(value, (int, float)) else 0.0


def _fp(f: dict) -> str:
    metadata = f.get("metadata") if isinstance(f.get("metadata"), dict) else {}
    return _text(metadata.get("fp")).lower()


def _stem(f: dict) -> str:
    return os.path.splitext(_text(f.get("name")))[0]


def _tokens(stem: str) -> set:
    return set(_TOKEN.findall(stem.lower()))


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""
