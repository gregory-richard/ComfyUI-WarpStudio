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

from .constants import INFO_SIDECAR_SUFFIX, SUPPORTED_MODEL_EXTENSIONS
from .file_roles import MAIN_FILE_TYPES
from .naming_scheme import parse_stem

UNCHECKED_REASON = "Civitai hasn't checked this file yet."
NO_SHA_REASON = "Civitai lists no SHA-256 for this file."
FLAGGED_REASON = "Civitai's scan flagged this file."
_SEPARATORS = "_-. "
_TOKEN = re.compile(r"[a-z]+|\d+")
# "a_int8", "hybrid-int8HQ"; not "paint8" or "int80".
_INT8_NAME = re.compile(r"(?<![a-z])int8(?!\d)")
# The precisions a file name can end its version with, as the renamer and Civitai write them.
NAME_PRECISIONS = frozenset(
    {"fp32", "fp16", "bf16", "fp8", "int8", "int4", "nf4", "nvfp4", "q8_0", "q6_k", "q5_k", "q4_k"}
)
# Civitai's sizeKB and a file's bytes / 1024 agree to well within this.
_SIZE_SLACK_KB = 1.0


def release_files(model: dict, version_id: str, owned: list[dict]) -> dict:
    """``{"files": [...], "like": version name}`` for one release of ``model``.

    ``owned`` lists the user's files of the model as ``{"versionId", "sha256"}``.
    Each file is ``{id, name, short, fp, sizeKB, primary, checked, reason, guess}``,
    in Civitai's order with the guess first: an int8 file when the release has one,
    else the file most like the newest one the user had. ``like`` names that file's
    version, or is "" when the guess isn't like it or there is none.
    """
    versions = _versions(model)
    version = next((v for v in versions if str(v.get("id")) == str(version_id)), None)
    if version is None:
        return {"files": [], "like": ""}
    candidates = _weights(version)
    shorts = _short_names([_stem(f) for f in candidates])
    had = _variant(versions, owned)
    guess = _guess(candidates, had[0]) if had else None
    like = had[1] if had and guess is not None else ""
    if guess is None or not _is_int8(guess):
        int8 = [f for f in candidates if _is_int8(f) and not _reason(f)]
        if int8:
            guess = _closest(int8, had[0] if had else {})
            like = ""
    files = [
        {
            "id": _file_id(f),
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
    return {"files": files, "like": like}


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
    # Rows cached before filePath existed name an info-only file by its info file.
    name = Path(path).name
    stem = (
        name[: -len(INFO_SIDECAR_SUFFIX)]
        if name.lower().endswith(INFO_SIDECAR_SUFFIX)
        else Path(path).stem
    )
    return {
        "versionId": str(item.get("localVersionId") or ""),
        "sha256": str(item.get("localHash") or "").lower(),
        "sizeKB": size_kb,
        "precision": precision_in_name(stem) if path else "",
    }


def precision_in_name(stem: str) -> str:
    """The precision a name ends its version with ("beta7 int8" says int8), else ""."""
    words = parse_stem(stem).version.lower().split()
    return words[-1] if words and words[-1] in NAME_PRECISIONS else ""


def file_problem(file: dict) -> str:
    """Why a file of a release can't be downloaded (flagged, unchecked, no hash), or ""."""
    return _reason(file)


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
        and _file_id(f)
        and _text(f.get("name")).lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS))
    ]
    mains = [f for f in weights if _text(f.get("type")) in MAIN_FILE_TYPES]
    return mains or weights


def _file_id(f: dict) -> str:
    """Civitai's id of a file as digits, or "" for a file without a usable one."""
    value = f.get("id")
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    return value if isinstance(value, str) and value.isascii() and value.isdigit() else ""


def _variant(versions: list[dict], owned: list[dict]) -> tuple | None:
    """The newest file the user had that Civitai still lists, and its version's name."""
    entries = [o for o in owned if isinstance(o, dict)]
    for version in versions:  # Civitai lists the newest version first
        listed = version.get("files")
        files = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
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
    """The file most like ``had`` among those that can be picked: of its precision when it has one.

    Without a precision (most LoRAs) only a real file of the user's guides: its name and size.
    """
    fp = _fp(had)
    pickable = [f for f in candidates if not _reason(f)]
    if fp:
        same = [f for f in pickable if _fp(f) == fp]
    else:
        same = pickable if (_stem(had) or _size(had)) else []
    return _closest(same, had) if same else None


def _closest(files: list[dict], had: dict) -> dict:
    """The file of ``files`` most like ``had`` by name and size, then the main one, then Civitai's first."""
    had_tokens = _tokens(_stem(had))
    had_size = _size(had)

    def score(f: dict) -> tuple:
        tokens = _tokens(_stem(f))
        union = len(tokens | had_tokens) or 1
        closeness = -abs(_size(f) - had_size) if had_size else 0
        return (len(tokens & had_tokens) / union, closeness, f.get("primary") is True)

    # The first of equals: Civitai's order.
    return max(files, key=score)


def _is_int8(f: dict) -> bool:
    """Whether a file is int8, by Civitai's data or its name (many uploads keep the form's "fp16")."""
    return _fp(f) == "int8" or bool(_INT8_NAME.search(_stem(f).lower()))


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
