"""Model renamer dry run: collect library entries, sort them against live Civitai data, name them.

Code here only formats (``format_part``) and checks names; every word comes from
Civitai, the remembered decisions or the AI, and a failed check flags the row.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import os
from pathlib import Path
import queue
import re
import threading
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple, Union

from .base_types import base_written_in, tag_for_label
from .civitai_client import CivitaiRequestError
from .constants import INFO_SIDECAR_SUFFIX, SUPPORTED_MODEL_EXTENSIONS
from .file_precision import read_precision
from .file_roles import MAIN_FILE_TYPES, TYPE_FIT
from .naming_ai import (
    PROMPT_VERSION,
    ModelAnswer,
    ModelInput,
    Slot,
    build_group_message,
    build_message,
    credit_lines,
    parse_answer,
    retry_message,
    split_group_answer,
    without_precision,
)
from .naming_check import (
    needs_review,
    run_together,
    users_own_words,
    tidy_version,
    base_vocabulary,
    glued_names,
    invented_words,
    left_out_words,
    maker_in_description,
    name_check_flags,
    strip_zeros,
    version_base,
    xl_is_base,
)
from .naming_scheme import (
    _BASE_SUFFIX,
    NameParts,
    assemble,
    format_part,
    parse_stem,
    part_problems,
    stem_problems,
)
from .path_identity import path_key
from .path_resolver import list_model_files
from .rename_apply import assign_siblings, file_identity, removable_copy_files
from .rename_folders import (
    BEFORE_MOVE,
    OWN_NAME_REASONS,
    UNTRACKED,
    folder_moves,
    plan_moves,
    recheck_folder_flags,
    sure_duplicate,
)
from .updater_service import _first_preview
from .rename_store import AnswerCache, BaseCodeStore, DecisionStore
from .sidecar import read_json
from .updater_service import _dedupe_model_files, _stored_sha256

RENAME_TYPES = ("checkpoint", "lora", "unet", "embedding")


@dataclass
class Entry:
    path: Path
    folder: Path
    stem: str
    model_type: str
    metadata_only: bool
    info: dict
    model_id: str
    version_id: str
    sha256: str
    has_weights: bool
    # Size and mtime of ``path`` now; apply skips the entry when they changed.
    identity: dict = field(default_factory=dict)
    # Where the preview fallback found this file's info ({"source", "url"}); {} when it didn't.
    found: dict = field(default_factory=dict)


@dataclass
class Placed:
    entry: Entry
    file: Optional[dict]
    file_key: str


@dataclass
class ModelGroup:
    model_id: str
    model: dict
    placed: List[Placed] = field(default_factory=list)
    slots_by_key: Dict[str, List[Placed]] = field(default_factory=dict)
    # Named from the info the preview fallback found, not from Civitai.
    found: bool = False


def _identifier(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return ""
    return str(value).strip()


FOUND_ID_PREFIX = "found:"
FOUND_FLAG = "found:"  # "found:<source>": a row named from info found outside Civitai


def _found_record(info: dict) -> dict:
    """Where the preview fallback found this info file's fields: {"source", "url"}, or {}."""
    record = _as_dict(_as_dict(info.get("extensions")).get("fallback"))
    source = _text(record.get("source")).strip()
    return {"source": source, "url": _text(record.get("url")).strip()} if source else {}


def _id_word(text: str) -> str:
    """A name as it goes into a model id: letters and digits only, else a short hash of it."""
    word = _NOT_WORD.sub("", text.lower())
    return word or hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:12]


def _found_identity(info: dict, found: dict, sha256: str, path: Path) -> Optional[Tuple[str, str]]:
    """(model id, version id) for a file only the fallback identified, or None without a title to name it by.

    One creator's title is one model, whatever source or base its files came
    from; a file is its version, by hash, so the ids survive a rename.
    """
    title = _text(_as_dict(info.get("model")).get("name")).strip()
    if not title:
        return None
    creator = _text(_as_dict(info.get("creator")).get("username")).strip()
    source = _NOT_WORD.sub("", found["source"].lower()) or "elsewhere"
    model_id = f"{FOUND_ID_PREFIX}{source}/{_id_word(creator)}/{_id_word(title)}"
    version_id = f"sha256:{sha256.lower()}" if sha256 else path_file_key(path)
    return model_id, version_id


def renamed_roots(roots: Dict[str, List[Path]]) -> List[Path]:
    """The model roots of the renamed types, in one list."""
    return [root for model_type, paths in roots.items() if model_type in RENAME_TYPES for root in paths]


def collect_entries(roots: Dict[str, List[Path]]) -> List[Entry]:
    """Every entry with a Civitai identity, or with info the preview fallback found, in the renamed
    folders, weights or metadata-only."""
    rename_roots = {model_type: paths for model_type, paths in roots.items() if model_type in RENAME_TYPES}
    entries: List[Entry] = []
    # Overlapping roots (one folder registered under two types, nested roots) list a file twice.
    for item in _dedupe_model_files(list_model_files(rename_roots, include_sidecar_only=True)):
        path: Path = item["path"]
        metadata_only = bool(item.get("metadataOnly"))
        info = read_json(item["infoPath"])
        if not isinstance(info, dict):
            continue
        model_id = _identifier(info.get("modelId"))
        version_id = _identifier(info.get("id"))
        found = _found_record(info)
        sha256 = _stored_sha256(info)
        if not model_id or not version_id:
            identity = _found_identity(info, found, sha256, path) if found else None
            if identity is None:
                continue
            model_id, version_id = identity
        entries.append(
            Entry(
                path=path,
                folder=path.parent,
                stem=path.name[: -len(INFO_SIDECAR_SUFFIX)] if metadata_only else path.stem,
                model_type=item["modelType"],
                metadata_only=metadata_only,
                info=info,
                model_id=model_id,
                version_id=version_id,
                sha256=sha256,
                has_weights=not metadata_only,
                identity=_identity(path),
                found=found,
            )
        )
    return entries


def _identity(path: Path) -> dict:
    try:
        return file_identity(path)
    except OSError:
        return {}


def path_file_key(path: Path) -> str:
    return "path:" + path_key(str(path.absolute()))


def _entry_key(entry: Entry) -> str:
    return path_key(str(entry.path))


def _match_file(version: dict, sha256: str) -> Optional[dict]:
    """The live file this entry is: by SHA-256, or without a hash the primary/main file."""
    files = [item for item in (version.get("files") or []) if isinstance(item, dict)]
    if sha256:
        for item in files:
            hashes = item.get("hashes") if isinstance(item.get("hashes"), dict) else {}
            value = hashes.get("SHA256") or hashes.get("sha256") or ""
            if isinstance(value, str) and value.strip().lower() == sha256.lower():
                return item
        return None
    primary = next((item for item in files if item.get("primary") is True), None)
    if primary is not None:
        return primary
    return next((item for item in files if item.get("type") in MAIN_FILE_TYPES), None)


def _preview_fields(entry: Entry, model: Optional[dict] = None) -> dict:
    """What the panel's card shows for a row: a preview, the mature flag and the folder's type.

    The preview is the info file's first image (else video), else the live version's.
    Mature is the live model's flag, else the info file's model flag.
    """
    model = model if isinstance(model, dict) else {}
    url, kind = _safe_preview(entry.info)
    if not url:
        try:
            version = _find_version(model, entry.version_id) or {}
        except TypeError:  # malformed live data: its error row still gets the fields
            version = {}
        url, kind = _safe_preview(version)
    live_nsfw = model.get("nsfw")
    if isinstance(live_nsfw, bool):
        nsfw = live_nsfw
    else:
        nsfw = bool(_as_dict(entry.info.get("model")).get("nsfw"))
    return {"previewUrl": url, "previewType": kind, "nsfw": nsfw, "modelType": entry.model_type}


def _safe_preview(data: dict) -> Tuple[str, str]:
    images = data.get("images")
    return _first_preview(data) if isinstance(images, list) else ("", "image")


def _finished_row(entry: Entry, file_key: str, status: str, reason: str, model: Optional[dict] = None) -> dict:
    return {
        "key": _entry_key(entry),
        "modelId": entry.model_id,
        "versionId": entry.version_id,
        "fileKey": file_key,
        "modelPath": str(entry.path),
        "folder": str(entry.folder),
        "oldStem": entry.stem,
        "newStem": entry.stem,
        "parts": asdict(parse_stem(entry.stem)),
        "changed": [],
        "flags": [],
        "status": status,
        "reason": reason,
        "selected": False,
        "metadataOnly": entry.metadata_only,
        **_preview_fields(entry, model),
        **entry.identity,
    }


def _find_version(model: dict, version_id: str) -> Optional[dict]:
    for version in model.get("modelVersions") or []:
        if isinstance(version, dict) and _identifier(version.get("id")) == version_id:
            return version
    return None


_WORD = re.compile(r"[a-z0-9]+")
_NOT_WORD = re.compile(r"[^a-z0-9]+")


def _without_base(stem: str) -> str:
    match = _BASE_SUFFIX.match(stem)
    return match.group(1) if match else stem


def _words(text: str) -> List[str]:
    """The words of a name that count: runs of letters/digits, three or longer, each once."""
    return list(dict.fromkeys(word for word in _WORD.findall(text.lower()) if len(word) >= 3))


def _compacted(texts: Iterable[str]) -> str:
    """Lowercase letters and digits only; texts kept apart so no word spans two of them."""
    return "|".join(_NOT_WORD.sub("", text.lower()) for text in texts if isinstance(text, str))


def name_match_score(stem: str, live_texts: Iterable[str]) -> int:
    """Words of the stem (its base part left out) found in the live texts, minus those not found.

    A wrong word ("high" on the low file) counts against, so a longer name that
    repeats the title cannot outscore a shorter one that is right.
    """
    haystack = _compacted(live_texts)
    words = _words(_without_base(stem))
    found = sum(1 for word in words if word in haystack)
    return found - (len(words) - found)


def name_matches_info(stem: str, live_texts: Iterable[str]) -> bool:
    """Whether the title part of the stem shares a word with the live title, version and file name.

    A title with no word long enough to compare is given the benefit of the doubt.
    """
    title = parse_stem(stem).title or _without_base(stem)
    words = _words(title)
    if not words:
        return True
    haystack = _compacted(live_texts)
    return any(word in haystack for word in words)


def _live_names(model: dict, version: dict, placed: Placed) -> Dict[str, str]:
    """The live names a copy's file name is judged against."""
    file_name = placed.file.get("name") if placed.file is not None else ""
    return {
        "liveTitle": _text(model.get("name")),
        "uploader": _text(_as_dict(model.get("creator")).get("username")),
        "versionName": _text(version.get("name")),
        "civitaiFileName": _text(file_name),
    }


def _split_duplicates(placed: List[Placed], model: Optional[dict] = None) -> Tuple[List[Placed], List[dict]]:
    """Same version and same file in one folder: keep one, row the rest.

    The file is the matched live file, else the entry's own stored hash, so two
    different unmatched files of one version are never duplicates. Only entries
    with neither share the empty bucket.

    The copy kept: one with weights if any, then the one whose name best matches
    the live data (a copy saved under the wrong name long ago loses), then the
    alphabetically first.
    """
    model = model if isinstance(model, dict) else {}
    buckets: Dict[tuple, List[Placed]] = {}
    for item in placed:
        if item.file is not None:
            file_id = "file:" + _identifier(item.file.get("id"))
        elif item.entry.sha256:
            file_id = "sha:" + item.entry.sha256.lower()
        else:
            file_id = ""
        bucket = (path_key(str(item.entry.folder)), item.entry.version_id, file_id)
        buckets.setdefault(bucket, []).append(item)
    duplicates: Dict[int, Placed] = {}
    rows: List[dict] = []
    siblings: Dict[str, Dict[str, List[Path]]] = {}
    for (_folder, _version, file_id), members in buckets.items():
        if len(members) < 2:
            continue
        # How the copies are known to be one file; "none" (neither a live file nor a
        # stored hash) is a guess the panel does not mark for removal.
        same_file_by = {"file": "file", "sha": "hash"}.get(file_id.partition(":")[0], "none")
        version = _find_version(model, members[0].entry.version_id) or {}
        names = {id(item): _live_names(model, version, item) for item in members}
        with_weights = [item for item in members if item.entry.has_weights]
        # Never offer real weights for removal while a metadata-only copy survives.
        candidates = with_weights or members

        def rank(item: Placed) -> tuple:
            live = names[id(item)]
            score = name_match_score(
                item.entry.stem, (live["uploader"], live["liveTitle"], live["versionName"], live["civitaiFileName"])
            )
            return (-score, item.entry.stem.lower(), item.entry.stem)

        survivor = min(candidates, key=rank)
        for item in members:
            if item is survivor:
                continue
            duplicates[id(item)] = survivor
            live = names[id(item)]
            row = _finished_row(item.entry, item.file_key, "duplicate", "duplicate", model)
            row["survivorKey"] = _entry_key(survivor.entry)
            row["survivorPath"] = str(survivor.entry.path)
            row.update(live)
            row["sameFileBy"] = same_file_by
            folder = str(item.entry.folder)
            if folder not in siblings:
                siblings[folder] = assign_siblings(item.entry.folder)
            # What Apply would move to the Recycle Bin, as the folder is now (Apply checks again).
            row["removeFiles"] = [
                str(path)
                for path in removable_copy_files(
                    siblings[folder].get(path_key(item.entry.stem), []),
                    item.entry.stem,
                    item.entry.path,
                    survivor.entry.path,
                    shares_stem=path_key(survivor.entry.stem) == path_key(item.entry.stem),
                )
            ]
            row["nameMatchesInfo"] = name_matches_info(
                item.entry.stem, (live["liveTitle"], live["versionName"], live["civitaiFileName"])
            )
            rows.append(row)
    kept = [item for item in placed if id(item) not in duplicates]
    return kept, rows


def _slots(placed: List[Placed]) -> Dict[str, List[Placed]]:
    """One slot per version, or per version and file when one folder holds several of its files."""
    per_file_versions = set()
    seen: Dict[tuple, set] = {}
    for item in placed:
        if item.file is None:
            continue
        bucket = (item.entry.version_id, path_key(str(item.entry.folder)))
        seen.setdefault(bucket, set()).add(_identifier(item.file.get("id")))
    for (version_id, _folder), file_ids in seen.items():
        if len(file_ids) >= 2:
            per_file_versions.add(version_id)
    slots: Dict[str, List[Placed]] = {}
    for item in placed:
        key = item.entry.version_id
        if key in per_file_versions and item.file is not None:
            key = f"{key}:{_identifier(item.file.get('id'))}"
        slots.setdefault(key, []).append(item)
    return slots


def _by_model(entries: List[Entry]) -> Dict[str, List[Entry]]:
    """Entries per model, so each model is fetched once and sorted whole."""
    by_model: Dict[str, List[Entry]] = {}
    for entry in entries:
        by_model.setdefault(entry.model_id, []).append(entry)
    return by_model


def _classify_model(
    model_id: str, model_entries: List[Entry], client, decisions: DecisionStore
) -> Tuple[Optional[ModelGroup], List[dict]]:
    """Fetch one model and sort all its entries: the group to name (or None) and its finished rows.

    A model Civitai no longer serves is named from the info the preview fallback
    found for its files; its other files keep their names. A model only the
    fallback knows is never fetched.
    """
    model_entries = sorted(model_entries, key=lambda e: (str(e.folder).lower(), e.stem.lower(), e.stem))
    if model_id.startswith(FOUND_ID_PREFIX):
        return _sort_or_error(model_id, _found_model(model_id, model_entries), model_entries, decisions, found=True)
    try:
        model = client.get_model(model_id, raise_on_error=True)
        if not isinstance(model, dict):
            raise CivitaiRequestError(f"Civitai returned no data for model {model_id}")
    except CivitaiRequestError as exc:
        if getattr(exc, "status", None) != 404:
            return None, [_finished_row(entry, path_file_key(entry.path), "error", str(exc)) for entry in model_entries]
        found = [entry for entry in model_entries if entry.found]
        rows = [
            _finished_row(entry, path_file_key(entry.path), "kept", "not-on-civitai")
            for entry in model_entries if not entry.found
        ]
        if not found:
            return None, rows
        group, found_rows = _sort_or_error(model_id, _found_model(model_id, found), found, decisions, found=True)
        return group, rows + found_rows
    return _sort_or_error(model_id, model, model_entries, decisions)


def _sort_or_error(
    model_id: str, model: dict, model_entries: List[Entry], decisions: DecisionStore, *, found: bool = False
) -> Tuple[Optional[ModelGroup], List[dict]]:
    try:
        return _sort_model(model_id, model, model_entries, decisions, found=found)
    except Exception as exc:  # noqa: BLE001 - one model's odd live data must not end the run
        reason = str(exc) or type(exc).__name__
        return None, [_finished_row(entry, path_file_key(entry.path), "error", reason, model) for entry in model_entries]


def _found_version_name(info: dict) -> str:
    """The info's version name; the fallback's placeholder (the file's own name) is none."""
    name = _text(info.get("name")).strip()
    return "" if os.path.splitext(name)[1].lower() in SUPPORTED_MODEL_EXTENSIONS else name


def _found_model(model_id: str, entries: List[Entry]) -> dict:
    """The model as the info files the preview fallback filled describe it, shaped like Civitai's.

    Every entry's file is a version of its own (several copies of one file share
    it); its files list is empty, as no live file list exists to match against.
    """

    def first(read) -> str:
        for entry in entries:
            value = _text(read(entry.info)).strip()
            if value:
                return value
        return ""

    versions: List[dict] = []
    for entry in entries:
        if any(version["id"] == entry.version_id for version in versions):
            continue
        versions.append({
            "id": entry.version_id,
            "name": _found_version_name(entry.info),
            "baseModel": _text(entry.info.get("baseModel")).strip(),
            "files": [],
        })
    return {
        "id": model_id,
        "name": first(lambda info: _as_dict(info.get("model")).get("name")),
        "creator": {"username": first(lambda info: _as_dict(info.get("creator")).get("username"))},
        "description": first(lambda info: info.get("description")),
        "nsfw": any(_as_dict(entry.info.get("model")).get("nsfw") is True for entry in entries),
        "modelVersions": versions,
    }


def _sort_model(
    model_id: str, model: dict, model_entries: List[Entry], decisions: DecisionStore, *, found: bool = False
) -> Tuple[Optional[ModelGroup], List[dict]]:
    """One fetched model's entries: the group to name (or None) and its finished rows.

    ``found``: the model is built from found info, which has no type to check the folder against.
    """
    rows: List[dict] = []
    live_type = model.get("type")
    placed: List[Placed] = []
    for entry in model_entries:
        version = _find_version(model, entry.version_id)
        if version is None:
            rows.append(_finished_row(entry, path_file_key(entry.path), "kept", "release-gone", model))
            continue
        matched = _match_file(version, entry.sha256)
        file_key = f"file:{_identifier(matched.get('id'))}" if matched and _identifier(matched.get("id")) else ""
        if not file_key:
            file_key = path_file_key(entry.path)
        if not found and live_type not in TYPE_FIT.get(entry.model_type, set()):
            rows.append(_finished_row(entry, file_key, "kept", "type-mismatch", model))
            continue
        if matched is not None and matched.get("type") not in MAIN_FILE_TYPES:
            rows.append(_finished_row(entry, file_key, "kept", "not-main-file", model))
            continue
        if decisions.file(file_key).get("keep") is True:
            rows.append(_finished_row(entry, file_key, "kept", "kept-by-you", model))
            continue
        placed.append(Placed(entry=entry, file=matched, file_key=file_key))

    placed, duplicate_rows = _split_duplicates(placed, model)
    rows.extend(duplicate_rows)
    if not placed:
        return None, rows
    return ModelGroup(model_id=model_id, model=model, placed=placed, slots_by_key=_slots(placed), found=found), rows


# --- Naming -----------------------------------------------------------------

PRECISION_TYPES = ("checkpoint", "unet")


@dataclass
class _Pending:
    """One group on its way through the AI."""

    group: ModelGroup
    model_input: ModelInput
    slot_members: List[Tuple[Slot, List[Placed]]]
    message: str
    cache_key: str
    credit_text: str  # the description's credit lines, as the AI saw them
    source: str
    # Base-model names and codes the base-word check knows: the code table and this model's bases.
    base_names: List[str] = field(default_factory=list)
    # Per member (``id(placed)``): its precision part, and its saved version decision (None: the AI's).
    precisions: Dict[int, str] = field(default_factory=dict)
    decided_versions: Dict[int, Optional[str]] = field(default_factory=dict)
    # Base model -> saved code (None: the AI's answer gives it).
    base_code_of: Dict[str, Optional[str]] = field(default_factory=dict)
    retried: bool = False
    # The first answer and its text, when it passed every check and was only asked a question:
    # it stands if the answer to the question comes back with a problem.
    first_clean: Optional[Tuple[ModelAnswer, str]] = None
    # Re-asked once because another model of the creator got the same title.
    clash_retried: bool = False
    clash_reasons: List[str] = field(default_factory=list)


def _text(value) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _model_input(group: ModelGroup) -> Tuple[ModelInput, List[Tuple[Slot, List[Placed]]]]:
    model = group.model
    slot_members: List[Tuple[Slot, List[Placed]]] = []
    for index, (key, members) in enumerate(group.slots_by_key.items(), start=1):
        first = members[0]
        version = _find_version(model, first.entry.version_id) or {}
        file = first.file or {}
        slot = Slot(
            key=str(index),
            version_id=first.entry.version_id,
            file_id=_identifier(file.get("id")),
            version_name=_text(version.get("name")),
            base_model=_text(version.get("baseModel")),
            # Only a slot per file (key "<version>:<file>") shows its file name.
            file_name=_text(file.get("name")) if ":" in key else "",
        )
        slot_members.append((slot, members))
    slots = [slot for slot, _members in slot_members]
    description = model.get("description")
    model_input = ModelInput(
        model_id=group.model_id,
        creator=_text(_as_dict(model.get("creator")).get("username")),
        title=_text(model.get("name")),
        description=description if isinstance(description, str) else "",
        slots=slots,
        official=any(_is_official_file(placed) for placed in group.placed),
    )
    return model_input, slot_members


def _base_code(base_codes: BaseCodeStore, base_model: str) -> Optional[str]:
    """A base's code, or for one with none yet the tag of its name (``tag_for_label``); None without either."""
    code = base_codes.code(base_model)
    return code if code is not None else tag_for_label(base_model) or None


def _saved_version(placed: Placed, decisions: Optional[DecisionStore]) -> Optional[str]:
    """The user's version for this file (per file, else per version), or None for the AI's."""
    if decisions is None:
        return None
    version = decisions.file(placed.file_key).get("version")
    if version is None:
        version = decisions.version(placed.entry.version_id)
    return version


def _prepare(
    group: ModelGroup, base_codes: BaseCodeStore, clip_name: str, decisions: Optional[DecisionStore] = None
) -> _Pending:
    model_input, slot_members = _model_input(group)
    message = build_message(model_input)
    slots = model_input.slots
    source = " ".join([model_input.title] + [s.version_name for s in slots] + [s.file_name for s in slots])
    precisions: Dict[int, str] = {}
    decided_versions: Dict[int, Optional[str]] = {}
    for slot, members in slot_members:
        version_live = _find_version(group.model, slot.version_id) or {}
        for placed in members:
            precisions[id(placed)] = _precision(placed, version_live)
            decided_versions[id(placed)] = _saved_version(placed, decisions)
    return _Pending(
        precisions=precisions,
        decided_versions=decided_versions,
        base_code_of={slot.base_model: _base_code(base_codes, slot.base_model) for slot in slots if slot.base_model},
        group=group,
        model_input=model_input,
        slot_members=slot_members,
        message=message,
        cache_key=AnswerCache.key(
            group.model_id, {"message": message, "promptVersion": PROMPT_VERSION, "clipName": clip_name}
        ),
        # The maker check reads the same credit lines the AI saw.
        credit_text=credit_lines(model_input.description, official=model_input.official),
        source=source,
        base_names=_base_names(base_codes, slots),
    )


def _base_names(base_codes: BaseCodeStore, slots: List[Slot]) -> List[str]:
    names: List[str] = []
    for base_model, code in base_codes.met().items():
        names.extend((base_model, code))
    names.extend(base_codes.raw_codes().values())
    names.extend(slot.base_model for slot in slots if slot.base_model)
    # A base only a version's name gives ("v1.0 Ideogram4.6" listed as Other) is no part of the version.
    names.extend(filter(None, (base_written_in(slot.version_name, slot.base_model) for slot in slots)))
    return names


def _is_ascii(text: str) -> bool:
    return all(ord(ch) < 128 for ch in text)


def _parts_flags(parts: NameParts) -> List[str]:
    """Unsafe-name problem codes for assembled parts."""
    flags = list(part_problems(parts))
    stem = assemble(parts)
    flags.extend(stem_problems(stem))
    back = parse_stem(stem)
    tail = " ".join(p for p in (parts.version, parts.precision) if p)
    if (back.creator, back.title, back.version, back.base) != (parts.creator, parts.title, tail, parts.base):
        # A part like "foo -" or "- foo" makes a new separator once assembled.
        flags.append("separator")
    if not all(_is_ascii(getattr(parts, name)) for name in ("creator", "title", "version", "precision", "base")):
        flags.append("non-ascii")
    return flags


def _invented_message(word: str) -> str:
    if word.lower().startswith("v") and word[1:2].isdigit():
        return f'"{word}" is not a version number in the source.'
    return f'"{word}" is not in the model title, version names or file names.'


# What to change about a flagged part, by the flag's kind. {part} is what the flag names: a word of the
# answer, or one of the name's parts, whose text is {value}. {name} is the whole name.
_FLAG_MESSAGES = {
    "base-word": '"{part}" is a base model name; leave it out of the title and version.',
    "version-format": 'write "{short_number}", not "{part}".',
    "type-word": 'leave "{part}" out of the title and version.',
    "base-number": '"{part}" is the base model\'s number, not a version; leave it out.',
    "creator-in-title": '"{part}" is the creator\'s name; leave it out of the title.',
    "noise-word": 'write "{noise}", not "{part}".',
    "empty": "The {part} is empty.",
    "forbidden": 'The {part} "{value}" has a character Windows does not allow in file names.',
    "separator": 'The {part} "{value}" contains " - ".',
    "non-ascii": "Use only plain letters a-z, digits, spaces, dots and hyphens; no emojis or other letters.",
    "reserved": '"{name}" is a name Windows reserves.',
    "trailing": '"{name}" ends with a dot or a space.',
}


def _flag_message(code: str, parts: NameParts) -> str:
    if code == "separator":
        return 'A part starts or ends with "-", which makes a new " - " in the file name.'
    kind, _, part = code.partition(":")
    if kind not in _FLAG_MESSAGES:
        return code
    return _FLAG_MESSAGES[kind].format(
        part=part,
        value=getattr(parts, part, ""),
        name=assemble(parts),
        short_number=strip_zeros(part),
        noise="high" if part.startswith("h") else "low",
    )


def _creator_from_answer(pending: _Pending, answer: ModelAnswer) -> str:
    """The answer's original maker, unless it is just the uploader again."""
    original = format_part(answer.original)
    if original and original != format_part(pending.model_input.creator):
        return original
    return ""


def _answered_version(slot: Slot, answer: ModelAnswer, vocabulary: FrozenSet[str]) -> str:
    """The version the AI gave a slot, with the fixes that need no asking (``tidy_version``)."""
    return tidy_version(
        format_part(answer.versions.get(slot.key, "")), vocabulary,
        base_model=slot.base_model, xl_base=xl_is_base(slot.base_model),
    )


def _answer_problems(pending: _Pending, answer: ModelAnswer) -> List[str]:
    """What is wrong with the AI's own answer, as sentences for the retry."""
    if answer.unparsed:
        return ['The answer had no "title:" line.']
    problems: List[str] = []
    for word in invented_words(pending.source, [answer.title, *answer.versions.values()]):
        problems.append(_invented_message(word))
    original = _creator_from_answer(pending, answer)
    if original and not maker_in_description(original, pending.credit_text):
        problems.append(f'"{answer.original}" is not named in the credit lines.')
    vocabulary = base_vocabulary(pending.base_names)
    for word in glued_names(pending.model_input.title, answer.title, vocabulary):
        problems.append(f'"{word}" is the model\'s own name; keep it whole in the title.')
    for slot, members in pending.slot_members:
        probe = NameParts(
            creator=original or "creator",
            title=format_part(answer.title),
            version=_answered_version(slot, answer, vocabulary),
            precision="",
            base="base",
        )
        codes = _parts_flags(probe) + name_check_flags(
            probe.title, probe.version, vocabulary, xl_base=xl_is_base(slot.base_model), base_model=slot.base_model,
            creator=original or pending.model_input.creator,
        )
        problems.extend(_repeat_message(code, answer) if code.startswith("title-in-version:") else _flag_message(code, probe)
                        for code in codes)
        for word, other in _words_of_others(pending, slot, members, answer.versions.get(slot.key, "")):
            problems.append(
                f'"{word}" is in version {other.key} ("{other.version_name}"), '
                f'not in version {slot.key} ("{slot.version_name}").'
            )
    problems.extend(_version_clash_problems(pending, answer))
    return list(dict.fromkeys(problems))


def _words_of_others(pending: _Pending, slot: Slot, members: List[Placed], version: str) -> List[Tuple[str, Slot]]:
    """Words of an answered version that only another version's name has: the answer slipped a line.

    Version numbers are left out: they are written in too many ways to tell whose they are.
    """
    if len(pending.slot_members) < 2:
        return []
    own = " ".join([pending.model_input.title, slot.version_name, slot.file_name, _slot_file_name(members)])
    found = []
    for word in invented_words(own, [version]):
        if re.fullmatch(r"v?[\d.]+", word):
            continue
        for other, _members in pending.slot_members:
            if other.key != slot.key and not invented_words(other.version_name, [word]):
                found.append((word, other))
                break
    return found


def _left_out_questions(pending: _Pending, answer: ModelAnswer) -> List[str]:
    """The versions that lost words of Civitai's version name, as questions: the AI may have its
    reasons, so it is asked once and its second answer stands. A version the user decided is left alone."""
    if answer.unparsed:
        return []
    vocabulary = base_vocabulary(pending.base_names)
    questions = []
    for slot, members in pending.slot_members:
        if all(pending.decided_versions.get(id(placed)) is not None for placed in members):
            continue
        version = format_part(answer.versions.get(slot.key, ""))
        missed = left_out_words(
            without_precision(slot.version_name), version, f"{answer.title} {pending.model_input.title}",
            vocabulary, xl_base=xl_is_base(slot.base_model),
        )
        if missed:
            words = " ".join(missed)
            questions.append(
                f'Version {slot.key} is "{slot.version_name}", but your "{version}" leaves out "{words}". Keep every word '
                "that tells the version apart; leave out only base model names, precisions and words of the title."
            )
    return questions


def _answer_questions(pending: _Pending, answer: ModelAnswer) -> List[str]:
    """What the AI is asked about once more without its answer counting as wrong: a title that
    keeps a long lowercase source word ("noraellwood") whole may run words or a name together."""
    if answer.unparsed:
        return []
    word = run_together(pending.model_input.title, format_part(answer.title))
    if not word:
        return []
    return [
        f'"{word}" runs several words together. If they are words or a name, write them apart, '
        "like noraellwood -> nora ellwood; keep a made-up name whole."
    ]


def _repeat_message(code: str, answer: ModelAnswer) -> str:
    """Where a phrase in both the title and the version belongs: in the title when every version
    repeats it ("amateur selfies v1" on each), else in the version that it sets apart."""
    phrase = code.partition(":")[2]
    versions = [format_part(text) for text in answer.versions.values()]
    if versions and all(phrase in version for version in versions):
        return f'every version repeats the title ("{phrase}"); leave it out of the versions.'
    return f'"{phrase}" sets this version apart; keep it in the version and leave it out of the title.'


def _version_clash_problems(pending: _Pending, answer: ModelAnswer) -> List[str]:
    """Two versions of the model whose files would get the same version, precision and base.

    Only where the AI gave at least one of the two versions: a clash between two
    saved versions is the user's own choice, flagged on the rows but not asked about.
    """
    seen: Dict[Tuple[str, str, str], Tuple[Slot, bool]] = {}
    problems: List[str] = []
    told: Set[Tuple[str, str]] = set()
    files = {slot.key: _slot_file_name(members) for slot, members in pending.slot_members}
    vocabulary = base_vocabulary(pending.base_names)
    for slot, members in pending.slot_members:
        code = pending.base_code_of.get(slot.base_model) if slot.base_model else None
        base = format_part(code or "")
        for placed in members:
            saved = pending.decided_versions.get(id(placed))
            version = format_part(saved if saved is not None else answer.versions.get(slot.key, ""))
            key = (version, format_part(pending.precisions.get(id(placed), "")), base)
            from_answer = saved is None
            if key not in seen:
                seen[key] = (slot, from_answer)
                continue
            other, other_from_answer = seen[key]
            if other.version_id == slot.version_id or not (from_answer or other_from_answer):
                continue
            pair = (other.version_id, slot.version_id)
            if pair in told:
                continue
            told.add(pair)
            became = f'both became "{version}"' if version else "both got no version"
            problems.append(
                f'Versions "{other.version_name}" and "{slot.version_name}" {became}; keep the words that tell them apart'
                + _telling_hint(pending, (other, files.get(other.key, "")), (slot, files.get(slot.key, "")), vocabulary)
            )
    return problems


_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)*")
_PRECISION_TOKEN = re.compile(r"(?:fp|bf|int|nf)\d+|convrot|scaled|e4m3fn?|e5m2")


def _slot_file_name(members: List[Placed]) -> str:
    """The Civitai name of a slot's file (else the local file's name)."""
    for placed in members:
        name = _text((placed.file or {}).get("name"))
        if name:
            return name
    return members[0].entry.path.name if members else ""


def _telling_hint(pending: _Pending, a: Tuple[Slot, str], b: Tuple[Slot, str], vocabulary) -> str:
    """Name the words that set two clashing versions apart: from their version names, else their file names.

    File names offered this way join the model's source text, so a word taken
    from them does not count as invented.
    """

    def words(text: str) -> List[str]:
        out = []
        for word in _TOKEN.findall(text.lower()):
            if word in vocabulary or _PRECISION_TOKEN.fullmatch(word) or word in out:
                continue
            out.append(word)
        return out

    def only(mine: List[str], theirs: List[str]) -> List[str]:
        return [word for word in mine if word not in theirs]

    (slot_a, file_a), (slot_b, file_b) = a, b
    names_a, names_b = words(slot_a.version_name), words(slot_b.version_name)
    parts = []
    for name, mine in ((slot_a.version_name, only(names_a, names_b)), (slot_b.version_name, only(names_b, names_a))):
        if mine:
            parts.append(", ".join(f'"{word}"' for word in mine) + f' only in "{name}"')
    if parts:
        return ": " + "; ".join(parts) + "."
    if file_a and file_b and only(words(file_a), words(file_b)) + only(words(file_b), words(file_a)):
        pending.source = f"{pending.source}\n{file_a}\n{file_b}"
        return f'. Their files are "{file_a}" and "{file_b}": take the word that tells them apart from there.'
    return "."


def _mark_version_clashes(rows: List[dict]) -> None:
    """Flag ``version-clash`` on one model's named rows whose versions differ but whose names would not."""
    buckets: Dict[Tuple[str, str, str], List[dict]] = {}
    for row in rows:
        if row.get("status") not in ("change", "unchanged"):
            continue
        row["flags"] = [flag for flag in row.get("flags") or [] if flag != "version-clash"]
        parts = row.get("parts") or {}
        key = tuple(str(parts.get(name) or "") for name in ("version", "precision", "base"))
        buckets.setdefault(key, []).append(row)  # type: ignore[arg-type]
    for members in buckets.values():
        if len({str(row.get("versionId")) for row in members}) > 1:
            for row in members:
                row["flags"].append("version-clash")


def title_clash_models(rows: Iterable[dict], decided_titles: Callable[[str], bool]) -> Dict[str, List[str]]:
    """Models whose named rows share creator, title and base code with another model: model id -> the others' ids.

    The same title under different base codes is no clash (one idea released per
    base). Two models whose titles both came from the user are the user's choice.
    """
    by_name: Dict[Tuple[str, str, str], List[str]] = {}
    for row in rows:
        key = _title_key(row)
        if key is None:
            continue
        ids = by_name.setdefault(key, [])
        model_id = str(row.get("modelId"))
        if model_id not in ids:
            ids.append(model_id)
    clashes: Dict[str, List[str]] = {}
    for ids in by_name.values():
        if len(ids) < 2 or all(decided_titles(model_id) for model_id in ids):
            continue
        for model_id in ids:
            others = clashes.setdefault(model_id, [])
            others.extend(other for other in ids if other != model_id and other not in others)
    return clashes


def _precision(placed: Placed, version: dict) -> str:
    entry = placed.entry
    if entry.model_type not in PRECISION_TYPES:
        return ""
    if entry.has_weights:
        return read_precision(entry.path)
    mains = [f for f in (version.get("files") or []) if isinstance(f, dict) and f.get("type") in MAIN_FILE_TYPES]
    if len(mains) != 1:
        return ""
    return _text(_as_dict(mains[0].get("metadata")).get("fp"))


def _is_official_file(placed: Placed) -> bool:
    if placed.entry.model_type not in PRECISION_TYPES or placed.file is None:
        return False
    name = _text(placed.file.get("name"))
    return bool(name) and os.path.splitext(name)[0].lower() == placed.entry.stem.lower()


def _changed(old_stem: str, parts: NameParts) -> List[str]:
    """Part names whose values differ from the current stem's (precision is read off the version tail)."""
    old = parse_stem(old_stem)
    old_tail = old.version
    if parts.precision and (old_tail == parts.precision or old_tail.endswith(" " + parts.precision)):
        old_version = old_tail[: -len(parts.precision)].rstrip()
        precision_changed = False
    else:
        old_version = old_tail
        precision_changed = bool(parts.precision)
    changed = [name for name in ("creator", "title") if getattr(old, name) != getattr(parts, name)]
    if old_version != parts.version:
        changed.append("version")
    if precision_changed:
        changed.append("precision")
    if old.base != parts.base:
        changed.append("base")
    return changed


def _file_name_creator(stem: str) -> str:
    """The creator part of a stem in the scheme's shape (``creator - title ...``), else ""."""
    parts = parse_stem(stem)
    return parts.creator if parts.title else ""


def _group_rows(
    pending: _Pending, answer: ModelAnswer, decisions: DecisionStore, base_codes: BaseCodeStore
) -> List[dict]:
    decision = decisions.model(pending.group.model_id)
    model = _answered_model(pending, answer, decision, base_codes)
    decided_keys: Set[str] = set()  # rows whose version the user decided
    rows: List[dict] = []
    for slot, members in pending.slot_members:
        for placed in members:
            saved_version = _saved_version(placed, decisions)
            if saved_version is not None:
                decided_keys.add(_entry_key(placed.entry))
            rows.append(_named_row(model, slot, members, placed, saved_version))
    _mark_version_clashes(rows)
    model_decided = "title" in decision or "creator" in decision
    _names_from_files(rows, lambda row: model_decided or row["key"] in decided_keys)
    keep_own_names(rows, lambda row: decisions.file(str(row.get("fileKey") or "")).get("ownName") is True)
    for row in rows:
        if row["status"] == "unchanged":
            # Where a tag came from says nothing about a name that stays. Found elsewhere, but its name was
            # applied (or is the version you typed, or the file's own) and stays: nothing left to judge.
            judged = (
                decision.get("locked") is True or row["key"] in decided_keys or row.get("nameSource") == "file"
            )
            row["flags"] = [
                flag for flag in row["flags"]
                if flag not in _TAG_HINTS and not (judged and flag.startswith(FOUND_FLAG))
            ]
        row["selected"] = row["status"] == "change" and not needs_review(row["flags"])
    return rows


@dataclass
class _AnsweredModel:
    """What the rows of one model share: its answer, the parts its files have in common, and the base codes."""

    pending: _Pending
    answer: ModelAnswer
    creator: str
    maker_known: bool  # the user's creator, or one the description names
    creator_flags: List[str]
    title: str
    title_decided: bool  # the user's title, not the answer's
    title_invented: List[str]
    title_glued: List[str]
    vocabulary: FrozenSet[str]
    base_models: List[str]
    base_codes: BaseCodeStore
    # The bases this library has met, with the codes they had before the table ("zit"), which
    # version names still use. From the whole table only a base written out with its number.
    known_bases: Dict[str, str]
    learned_codes: Dict[str, str]
    # For a file whose info names no base: the tags it may be filed under.
    current_tags: Dict[str, str]
    old_tags: Dict[str, Set[str]]


def _answered_model(
    pending: _Pending, answer: ModelAnswer, decision: dict, base_codes: BaseCodeStore
) -> _AnsweredModel:
    creator, maker_known, creator_flags = _model_creator(pending, answer, decision)
    vocabulary = base_vocabulary(pending.base_names)
    title_decided = "title" in decision
    check_title = not title_decided and not answer.unparsed
    return _AnsweredModel(
        pending=pending,
        answer=answer,
        creator=creator,
        maker_known=maker_known,
        creator_flags=creator_flags,
        title=decision["title"] if title_decided else answer.title,
        title_decided=title_decided,
        title_invented=invented_words(pending.source, [answer.title]) if check_title else [],
        title_glued=glued_names(pending.model_input.title, answer.title, vocabulary) if check_title else [],
        vocabulary=vocabulary,
        base_models=list(dict.fromkeys(slot.base_model for slot, _members in pending.slot_members if slot.base_model)),
        base_codes=base_codes,
        known_bases=base_codes.met(),
        learned_codes=base_codes.raw_codes(),
        current_tags=base_codes.current_tags(),
        old_tags=base_codes.old_codes(),
    )


def _model_creator(pending: _Pending, answer: ModelAnswer, decision: dict) -> Tuple[str, bool, List[str]]:
    """(creator, whether that is known to be the maker, flags): the user's, else the maker the description
    names, else the uploader."""
    if "creator" in decision:
        return decision["creator"], True, []
    creator = _creator_from_answer(pending, answer)
    if not creator:
        return pending.model_input.creator, False, []
    flags = ["maker-from-description"]
    if not maker_in_description(creator, pending.credit_text):
        flags.append("maker-not-in-description")
    return creator, True, flags


def _answer_flags(
    model: _AnsweredModel, slot: Slot, members: List[Placed], version: str, version_decided: bool
) -> List[str]:
    """What is off about the AI's own title and version; nothing about the parts the user decided."""
    if model.answer.unparsed:
        return [] if model.title_decided and version_decided else ["unparsed"]
    flags: List[str] = []
    invented = list(model.title_invented)
    if not version_decided:
        flags.extend(f"other-version:{word}" for word, _slot in _words_of_others(model.pending, slot, members, version))
        invented.extend(invented_words(model.pending.source, [version]))
    flags.extend(f"invented:{word}" for word in invented)
    flags.extend(f"glued-name:{word}" for word in model.title_glued)
    return flags


def _base_part(model: _AnsweredModel, base_model: str, entry: Entry) -> Tuple[str, List[str]]:
    """The tag a file's name carries for its base, and the flags on where it came from."""
    if not base_model:
        # No base in its info (found elsewhere, say): the tag it is filed under, when that is certain.
        tag, hint = _tag_of_file(entry.folder.name, entry.stem, model.current_tags, model.old_tags)
        return tag, [hint] if hint else []
    code = model.base_codes.code(base_model)
    return (code, []) if code is not None else (tag_for_label(base_model), ["new-base-code"])


def _named_row(
    model: _AnsweredModel, slot: Slot, members: List[Placed], placed: Placed, saved_version: Optional[str]
) -> dict:
    """The row of one file. ``saved_version``: the version the user decided, None for the AI's."""
    pending, entry = model.pending, placed.entry
    found = pending.group.found
    flags = list(model.creator_flags)
    creator = model.creator
    if not model.maker_known and not format_part(creator):
        # Civitai has no creator (a deleted account): the entry's own file name may still have one.
        creator = _file_name_creator(entry.stem)
        if creator:
            flags.append("creator-from-file-name")
    version_decided = saved_version is not None
    version = saved_version if version_decided else _answered_version(slot, model.answer, model.vocabulary)
    flags.extend(_answer_flags(model, slot, members, version, version_decided))
    named_base = conflict = ""
    if not found:
        # Civitai's base field is set by hand: a version whose own name names another base
        # ("krea2 v1.0" listed as Flux.1 D) takes the base its name gives. Info found elsewhere
        # has no such field: its version name is a file's name ("flux-2-klein-9b-fp8").
        named_base, conflict = version_base(
            slot.version_name, slot.base_model, model.known_bases, aliases=model.learned_codes
        )
    base_model = named_base or slot.base_model
    tag, tag_flags = _base_part(model, base_model, entry)
    flags.extend(tag_flags)
    parts = NameParts(
        creator=format_part(creator),
        title=format_part(model.title),
        version=format_part(version),
        precision=format_part(pending.precisions[id(placed)]),
        base=format_part(tag),
    )
    flags.extend(_parts_flags(parts))
    decided = {name for name, mine in (("title", model.title_decided), ("version", version_decided)) if mine}
    flags.extend(users_own_words(name_check_flags(
        parts.title, parts.version, model.vocabulary, xl_base=xl_is_base(base_model), base_model=base_model,
        creator=parts.creator,
    ), decided, parts.title, parts.version))
    if conflict:
        # It names another base, but not one the table knows: the user decides.
        flags.append(f"base-conflict:{conflict}")
    if _is_official_file(placed) and not model.maker_known:
        # An official model re-uploaded: the uploader is rarely its maker.
        flags.append("maker-unknown")
    if found:
        # Not Civitai's data: the user judges it, so the file starts unticked.
        flags.append(f"{FOUND_FLAG}{entry.found.get('source') or 'elsewhere'}")
    elif placed.file is None and entry.sha256:
        flags.append("file-not-in-release")
    new_stem = assemble(parts)
    return {
        "key": _entry_key(entry),
        "modelId": entry.model_id,
        "versionId": entry.version_id,
        "fileKey": placed.file_key,
        "modelPath": str(entry.path),
        "folder": str(entry.folder),
        "oldStem": entry.stem,
        "newStem": new_stem,
        "parts": asdict(parts),
        "changed": _changed(entry.stem, parts),
        "flags": list(dict.fromkeys(flags)),
        "status": "unchanged" if new_stem == entry.stem else "change",
        "reason": "",
        "selected": False,
        # For re-assembling after an edit and for the sidecar title after apply.
        "baseModel": base_model,
        **({"civitaiBaseModel": slot.base_model, "baseFrom": "version-name"} if named_base else {}),
        # The model's other bases, for the base-word check after an edit.
        "modelBaseModels": model.base_models,
        "liveTitle": pending.model_input.title,
        # The live Civitai uploader, whoever the name credits.
        "uploader": pending.model_input.creator,
        "metadataOnly": entry.metadata_only,
        **({"foundUrl": entry.found.get("url", "")} if found else {}),
        **_preview_fields(entry, pending.group.model),
        **entry.identity,
    }


# Hints on a row whose info names no base, saying where its tag came from (``_tag_of_file``).
_TAG_HINTS = ("base-from-folder", "base-from-name", "base-from-new-folder")


def _tag_of_file(folder: str, stem: str, current: Dict[str, str], old: Dict[str, Set[str]]) -> Tuple[str, str]:
    """The tag a file whose info names no base is filed under, and the hint saying where it came from.

    Its folder's name, else the tag its current name ends in: when that is a tag a
    base carries now (``current``, ``BaseCodeStore.current_tags``), or an old code
    that became exactly one (``old``, ``BaseCodeStore.old_codes``). Never an old
    code itself. ("", "") when neither gives one.
    """
    for name, hint in ((folder, _TAG_HINTS[0]), (parse_stem(stem).base, _TAG_HINTS[1])):
        key = name.lower()
        if key in current:
            return current[key], hint
        tags = old.get(key) or set()
        if len(tags) == 1:
            return next(iter(tags)), hint
    return "", ""


def _names_from_files(rows: List[dict], decided: Optional[Callable[[dict], bool]] = None) -> None:
    """Versions the naming model could not tell apart keep the user's own names, put in the scheme's shape.

    Only when every clashing file's current name has a creator and a title and
    the names that come out differ from each other; otherwise the clash stays
    flagged. The base code is still Civitai's (or the tag the file is filed
    under, ``_tag_of_file``), never the code the name ends in. A name the user decided (a title,
    creator or version) is never replaced: then the clash stays flagged.
    """
    clashing = [row for row in rows if "version-clash" in (row.get("flags") or [])]
    if not clashing or (decided is not None and any(decided(row) for row in clashing)):
        return
    named = []
    for row in clashing:
        parts = _own_parts(row)
        if parts is None:
            return
        named.append((row, parts))
    stems = [assemble(parts).lower() for _row, parts in named]
    if len(set(stems)) != len(stems):
        return
    for row, parts in named:
        _use_own_name(row, parts)


def keep_own_names(rows: List[dict], locked: Callable[[dict], bool]) -> None:
    """Files whose own name an Apply kept (``DecisionStore.lock_own_names``) keep it, whatever the model's
    name (a sibling's applied name, say) or the naming model's answer is now.

    The other rows' version clashes are then counted without them.
    """
    kept = False
    for row in rows:
        if row.get("status") in ("change", "unchanged") and locked(row):
            parts = _own_parts(row)
            if parts is not None:
                _use_own_name(row, parts)
                kept = True
    if kept:
        _mark_version_clashes([row for row in rows if row.get("nameSource") != "file"])


def _own_parts(row: dict) -> Optional[NameParts]:
    """A row's own name (its current one) in the scheme's shape, or None when it has no creator or title
    or would be flagged as unsafe. The base code is the row's, never the code its name ends in."""
    own = parse_stem(str(row.get("oldStem") or ""))
    if not own.creator or not own.title:
        return None
    # Civitai's tag (or the one the file is filed under): never the code its name ends in, maybe an old one.
    base = str((row.get("parts") or {}).get("base") or "")
    parts = NameParts(
        creator=format_part(own.creator), title=format_part(own.title), version=format_part(own.version), base=base,
    )
    if [flag for flag in _parts_flags(parts) if flag != "empty:base"]:  # no tag stays flagged as it was
        return None
    return parts


def _use_own_name(row: dict, parts: NameParts) -> None:
    new_stem = assemble(parts)
    row.update(
        parts=asdict(parts),
        newStem=new_stem,
        changed=_changed(str(row["oldStem"]), parts),
        status="unchanged" if new_stem == row["oldStem"] else "change",
        nameSource="file",
    )
    # Hints about the naming model's answer, and the problems of its name, no longer apply to the user's own.
    flags = [
        flag for flag in row.get("flags") or []
        if flag.split(":", 1)[0] not in _ANSWER_FLAG_KINDS | _PART_PROBLEM_KINDS
    ]
    row["flags"] = list(dict.fromkeys(flags + _parts_flags(parts)))


# The problems ``_parts_flags`` finds in an assembled name.
_PART_PROBLEM_KINDS = {"empty", "separator", "forbidden", "reserved", "trailing", "non-ascii"}

# What a row's flags say about the naming model's answer (dropped when the user's own name is used).
_ANSWER_FLAG_KINDS = {
    "version-clash", "invented", "unparsed", "base-word", "version-format", "type-word", "base-number", "glued-name",
    "creator-in-title", "title-in-version", "noise-word",
    "maker-from-description", "maker-not-in-description", "maker-unknown", "creator-from-file-name",
}


def _disk_stems(folder: Path) -> Set[str]:
    """Stems (``path_key``) of the weights files and info sidecars in a folder."""
    stems: Set[str] = set()
    try:
        names = [item.name for item in folder.iterdir() if item.is_file()]
    except OSError:
        return stems
    for name in names:
        lower = name.lower()
        if lower.endswith(INFO_SIDECAR_SUFFIX):
            stems.add(path_key(name[: -len(INFO_SIDECAR_SUFFIX)]))
            continue
        suffix = os.path.splitext(lower)[1]
        if suffix in SUPPORTED_MODEL_EXTENSIONS:
            stems.add(path_key(name[: -len(suffix)]))
    return stems


def _add_flag(row: dict, flag: str) -> None:
    if flag not in row["flags"]:
        row["flags"].append(flag)
    row["selected"] = False


class _FolderCheck:
    """Collisions between new names in one folder, and with files outside the rename set.

    A file on disk counts as outside the rename set once its entry is known to keep
    its name. Entries not decided yet (still being fetched) count as renamed; when
    one turns out to stay, rows already placed on its name are flagged in place.
    """

    def __init__(self, entries: Iterable[Entry]) -> None:
        self._renaming: Dict[str, Dict[str, int]] = {}  # folder -> stem -> entries that may still be renamed
        for entry in entries:
            stems = self._renaming.setdefault(path_key(str(entry.folder)), {})
            stem = path_key(entry.stem)
            stems[stem] = stems.get(stem, 0) + 1
        self._disk: Dict[str, Set[str]] = {}
        self._by_new: Dict[Tuple[str, str], List[dict]] = {}

    @classmethod
    def for_groups(cls, groups: List[ModelGroup]) -> _FolderCheck:
        return cls(placed.entry for group in groups for placed in group.placed)

    def stays(self, entry: Entry) -> None:
        """This entry keeps its name: its file is now outside the rename set."""
        folder = path_key(str(entry.folder))
        stems = self._renaming.get(folder, {})
        stem = path_key(entry.stem)
        if stems.get(stem, 0) <= 0:
            return
        stems[stem] -= 1
        if stems[stem] == 0:
            # Its file was listed from this folder, so it is on disk.
            for row in self._by_new.get((folder, stem), []):
                _add_flag(row, "exists")

    def place(self, row: dict) -> None:
        """Flag the row; an earlier row it collides with is flagged too, in place."""
        folder = path_key(row["folder"])
        new = path_key(row["newStem"])
        if folder not in self._disk:
            self._disk[folder] = _disk_stems(Path(row["folder"]))
        if new in self._disk[folder] and self._renaming.get(folder, {}).get(new, 0) <= 0:
            _add_flag(row, "exists")
        peers = self._by_new.setdefault((folder, new), [])
        peers.append(row)
        if len(peers) > 1:
            for peer in peers:
                _add_flag(peer, "collision")

    def unplace(self, row: dict) -> None:
        """Take a placed row back (it is being named again); a peer left alone loses its collision."""
        peers = self._by_new.get((path_key(row["folder"]), path_key(row["newStem"])), [])
        for index, peer in enumerate(peers):
            if peer is row:
                del peers[index]
                break
        else:
            return
        if len(peers) == 1 and "collision" in peers[0]["flags"]:
            peer = peers[0]
            peer["flags"] = [flag for flag in peer["flags"] if flag != "collision"]
            peer["selected"] = peer["status"] == "change" and not needs_review(peer["flags"])


def _error_rows(group: ModelGroup, exc: Exception) -> List[dict]:
    return [_finished_row(p.entry, p.file_key, "error", str(exc) or type(exc).__name__, group.model) for p in group.placed]


# Models per Generate Text call: the long system prompt is read once for all of them.
# Measured: K=3 scored within 2 cases of K=1 on both regression sets at 0.49 s/model (K=1: ~1.04);
# K=4 did not (31/50 against 39/50).
GROUP_SIZE = 3
# Answer room per model in a call (a one-model answer is well under this).
ANSWER_TOKENS_PER_MODEL = 160


@dataclass
class _Named:
    """A model whose rows are emitted: kept so a title clash can re-ask it and replace its rows."""

    pending: _Pending
    rows: List[dict]
    title_decided: bool
    # The answer's text when it passed every check (None: it has problems), and whether it is cached.
    text: Optional[str] = None
    cached: bool = False


def _title_key(row: dict) -> Optional[Tuple[str, str, str, str, str]]:
    """(creator, title, version, base code, model type) of a named row: two models clash only
    when they would get the same name, under the same base and of the same kind.

    One idea released per base (the same title as "(ill)" and "(krea2)") is the
    user's naming: the base codes already keep those names apart. A checkpoint
    and a LoRA of one title live in different folders and are different things.
    """
    if row.get("status") not in ("change", "unchanged"):
        return None
    parts = row.get("parts") or {}
    title = str(parts.get("title") or "")
    kind = str(row.get("modelType") or "")
    # Two models of one title clash only when their whole names come out the same:
    # "smooth mix - v4" and "smooth mix - v3" are told apart by their versions.
    version = " ".join(str(parts.get(name) or "") for name in ("version", "precision")).strip()
    return (str(parts.get("creator") or ""), title, version, str(parts.get("base") or ""), kind) if title else None


@dataclass
class _Namer:
    """Asks the AI for the groups given to ``add``, a batch of calls at a time.

    Every group is checked, retried (alone, with the single-model retry message)
    and cached on its own, whatever ``group_size`` put it in a call with.

    Once a model's rows are out, its creator, title and base codes are compared
    with the other models named so far. Two models with the same creator and
    title under a shared base code are
    each re-asked once more, alone, with the other's Civitai title (a model
    whose title the user decided is not); the new rows replace the old ones in
    place. ``flag_title_clashes`` flags what still clashes at the end. An answer
    is cached only while it clashes with no other model.
    """

    generator: object
    decisions: DecisionStore
    base_codes: BaseCodeStore
    cache: AnswerCache
    clip_name: str
    folders: _FolderCheck
    emit: Callable[[dict], None]
    batch_size: int
    group_size: int
    # Held while rows are placed and emitted: the fetch side emits rows too.
    lock: threading.RLock = field(default_factory=threading.RLock)
    done: int = 0  # groups whose rows are emitted
    _new: List[_Pending] = field(default_factory=list)
    _retries: List[Tuple[_Pending, str]] = field(default_factory=list)
    _named: Dict[str, _Named] = field(default_factory=dict)
    _by_title: Dict[Tuple[str, str, str, str, str], List[str]] = field(default_factory=dict)

    def _emit_rows(self, rows: List[dict]) -> None:
        with self.lock:
            for row in rows:
                if row["status"] in ("change", "unchanged"):
                    self.folders.place(row)
                self.emit(row)
            self.done += 1

    def _replace_rows(self, old_rows: List[dict], rows: List[dict]) -> List[dict]:
        """Update the emitted row dicts in place with the new ones (matched by key); returns the rows now out."""
        with self.lock:
            by_key = {row["key"]: row for row in old_rows}
            out: List[dict] = []
            for row in rows:
                old = by_key.pop(row["key"], None)
                if old is None:
                    if row["status"] in ("change", "unchanged"):
                        self.folders.place(row)
                    self.emit(row)
                    out.append(row)
                    continue
                if old.get("status") in ("change", "unchanged"):
                    self.folders.unplace(old)
                # The same keys: updated, never emptied, so a concurrent read sees a whole row.
                old.update(row)
                if old["status"] in ("change", "unchanged"):
                    self.folders.place(old)
                out.append(old)
            out.extend(by_key.values())  # never expected: the same entries are named again
            return out

    def _finish(self, pending: _Pending, answer: ModelAnswer, text: Optional[str] = None, cached: bool = False) -> None:
        """Rows from the answer: emitted (or replacing the model's earlier ones), then the title check.

        ``text`` is a clean answer to cache once it clashes with nothing; ``cached``: it already is.
        """
        try:
            rows = _group_rows(pending, answer, self.decisions, self.base_codes)
        except Exception as exc:  # noqa: BLE001 - one model's odd data must not end the run
            rows = _error_rows(pending.group, exc)
        model_id = pending.group.model_id
        with self.lock:
            previous = self._named.get(model_id)
            if previous is None:
                self._emit_rows(rows)
                old_partners: Set[str] = set()
            else:
                old_partners = self._unregister(model_id)
                rows = self._replace_rows(previous.rows, rows)
            named = _Named(
                pending=pending,
                rows=rows,
                title_decided="title" in self.decisions.model(model_id),
                text=text,
                cached=cached,
            )
            self._named[model_id] = named
            self._register(model_id)
            partners = self._partners(model_id)
            if partners:
                self._clash(model_id, partners)
            else:
                self._cache_if_clear(model_id)
            for other in old_partners - partners - {model_id}:
                self._cache_if_clear(other)

    # --- title clashes ---------------------------------------------------------

    def _keys(self, model_id: str) -> Set[Tuple[str, str, str]]:
        named = self._named.get(model_id)
        if named is None:
            return set()
        return {key for key in (_title_key(row) for row in named.rows) if key is not None}

    def _register(self, model_id: str) -> None:
        for key in self._keys(model_id):
            ids = self._by_title.setdefault(key, [])
            if model_id not in ids:
                ids.append(model_id)

    def _unregister(self, model_id: str) -> Set[str]:
        """Take the model's titles out; returns the models it clashed with."""
        partners = self._partners(model_id)
        for key in self._keys(model_id):
            ids = self._by_title.get(key, [])
            if model_id in ids:
                ids.remove(model_id)
        return partners

    def _partners(self, model_id: str) -> Set[str]:
        """Other models with the same creator and title, unless both titles are the user's."""
        named = self._named.get(model_id)
        partners: Set[str] = set()
        for key in self._keys(model_id):
            for other in self._by_title.get(key, []):
                if other == model_id:
                    continue
                if named is not None and named.title_decided and self._named[other].title_decided:
                    continue
                partners.add(other)
        return partners

    def _cache_if_clear(self, model_id: str) -> None:
        named = self._named.get(model_id)
        if named is None or named.text is None or named.cached or self._partners(model_id):
            return
        # "asked": the AI has had its second look, so what this answer leaves out it means to.
        self.cache.put(named.pending.cache_key, {"text": named.text, **({"asked": True} if named.pending.retried else {})})
        named.cached = True

    def _clash(self, model_id: str, partners: Set[str]) -> None:
        """Uncache the clashing answers and re-ask, once, each model whose title came from the AI."""
        for member in [model_id, *sorted(partners)]:
            named = self._named[member]
            if named.title_decided:
                continue
            if named.cached:
                # Never kept while it clashes: the next dry run asks again.
                self.cache.drop(named.pending.cache_key)
                named.cached = False
            pending = named.pending
            if pending.clash_retried:
                continue
            other = model_id if member != model_id else sorted(partners)[0]
            other_title = self._named[other].pending.model_input.title
            shared = self._keys(member) & self._keys(other)
            title = sorted(shared)[0][1] if shared else ""
            reason = (
                f'Another model by this creator, "{other_title}", also became "{title}"; '
                "keep what sets this model apart."
            )
            pending.clash_retried = True
            pending.clash_reasons = [reason]
            self._retries.append((pending, retry_message(pending.model_input, [reason])))

    def flag_title_clashes(self) -> None:
        """Flag ``title-clash`` on the rows of every model that still shares creator and title with another."""
        with self.lock:
            for model_id, named in self._named.items():
                if self._partners(model_id):
                    for row in named.rows:
                        if row.get("status") in ("change", "unchanged"):
                            _add_flag(row, "title-clash")

    # --- asking ----------------------------------------------------------------

    def add(self, group: ModelGroup) -> None:
        """A cached answer that still passes the checks names the group now; else it waits for the AI.

        One that lost words of a version name, and was never asked about them, is asked now.
        """
        try:
            pending = _prepare(group, self.base_codes, self.clip_name, self.decisions)
            cached = self.cache.get(pending.cache_key)
            answer = None
            if cached is not None and isinstance(cached.get("text"), str):
                answer = parse_answer(cached["text"], pending.model_input)
                if _answer_problems(pending, answer):
                    answer = None  # the checks changed since it was cached: ask again
                elif not cached.get("asked") and (questions := _left_out_questions(pending, answer)):
                    pending.retried = True
                    pending.first_clean = (answer, cached["text"])
                    self._retries.append((pending, retry_message(pending.model_input, questions)))
                    return
        except Exception as exc:  # noqa: BLE001
            self._emit_rows(_error_rows(group, exc))
            return
        if answer is not None:
            self._finish(pending, answer, text=cached["text"], cached=True)
        else:
            self._new.append(pending)

    def has_work(self) -> bool:
        return bool(self._new or self._retries)

    def has_full_call(self) -> bool:
        """Enough waiting for at least one full call (a retry is always a full call)."""
        return bool(self._retries) or len(self._new) >= self.group_size

    def run_batch(self) -> None:
        """One queued ComfyUI job: retries first, each alone, then the new groups ``group_size`` per call."""
        calls: List[Tuple[List[_Pending], str]] = []
        while self._retries and len(calls) < self.batch_size:
            pending, message = self._retries.pop(0)
            calls.append(([pending], message))
        while self._new and len(calls) < self.batch_size:
            chunk, self._new = self._new[: self.group_size], self._new[self.group_size:]
            calls.append((chunk, build_group_message([pending.model_input for pending in chunk])))
        if not calls:
            return
        texts = self.generator.generate(
            [message for _chunk, message in calls],
            max_lengths=[len(chunk) * ANSWER_TOKENS_PER_MODEL for chunk, _message in calls],
        )
        for index, (chunk, _message) in enumerate(calls):
            # A missing output comes back as "": unparsed, so retried, flagged, never cached.
            text = texts[index] if index < len(texts) and isinstance(texts[index], str) else ""
            sections = [text] if len(chunk) == 1 else split_group_answer(text, len(chunk))
            for pending, section in zip(chunk, sections):
                self._check(pending, section)

    def _check(self, pending: _Pending, text: str) -> None:
        model_id = pending.group.model_id
        try:
            answer = parse_answer(text, pending.model_input)
            problems = _answer_problems(pending, answer)
            title_decided = "title" in self.decisions.model(model_id)
            questions = [] if title_decided else _answer_questions(pending, answer)
            questions += _left_out_questions(pending, answer)
        except Exception as exc:  # noqa: BLE001
            if model_id in self._named:
                return  # a re-ask after a title clash: its earlier rows stay
            self._emit_rows(_error_rows(pending.group, exc))
            return
        if (problems or questions) and not pending.retried:
            pending.retried = True
            if not problems:
                pending.first_clean = (answer, text)
            # Retries go into the very next batch; after a clash re-ask the clash stays in the reasons.
            self._retries.append((pending, retry_message(pending.model_input, problems + questions + pending.clash_reasons)))
            return
        if problems and pending.first_clean is not None:
            # The answer to a question came back with a problem: the first answer, which had none, stands.
            answer, text = pending.first_clean
            problems = []
        pending.first_clean = None
        if problems and model_id in self._named:
            return  # the clash re-ask came back worse: the earlier rows stay (and are flagged at the end)
        # Cached per model, as this model's own answer: reusable whatever the group size.
        self._finish(pending, answer, text=None if problems else text)


def _stopped(control) -> bool:
    if control is None:
        return False
    control.wait_if_paused()
    return control.is_cancelled()


def name_groups(
    groups: List[ModelGroup],
    generator,
    *,
    decisions: DecisionStore,
    base_codes: BaseCodeStore,
    cache: AnswerCache,
    clip_name: str,
    progress: Callable[[int, int, str], None],
    emit: Callable[[dict], None],
    control,
    batch_size: int = 8,
    group_size: int = GROUP_SIZE,
) -> None:
    """Ask the AI per model (cached), check every answer, and emit each group's rows once decided.

    A row that later collides with another group's row is flagged in place, so the
    row dicts already emitted are updated too. A ``NamingModelError`` from the
    generator propagates: rows already emitted stay, unanswered groups get none.
    """
    total = len(groups)
    namer = _Namer(
        generator,
        decisions=decisions,
        base_codes=base_codes,
        cache=cache,
        clip_name=clip_name,
        folders=_FolderCheck.for_groups(groups),
        emit=emit,
        batch_size=batch_size,
        group_size=group_size,
    )
    try:
        for group in groups:
            if _stopped(control):
                return
            namer.add(group)
        while namer.has_work():
            if _stopped(control):
                return
            progress(namer.done, total, f"Naming models with the AI ({namer.done} of {total} done)")
            namer.run_batch()
        progress(total, total, f"Named {total} models")
    finally:
        # Whenever naming ends (done, stopped or failed): the rows already out get their flags.
        namer.flag_title_clashes()


def _known_paths(rows: List[dict], listed: Iterable[Path]) -> Set[str]:
    """The files the dry run has: those it covers (``listed``) and those of its rows."""
    return {path_key(str(path)) for path in listed} | {path_key(str(row.get("modelPath") or "")) for row in rows}


def _untracked_row(path: Path, model_type: str) -> dict:
    """A kept row for a model file without Civitai info."""
    entry = Entry(
        path=path, folder=path.parent, stem=path.stem, model_type=model_type, metadata_only=False, info={},
        model_id="", version_id="", sha256="", has_weights=True, identity=_identity(path),
    )
    return _finished_row(entry, path_file_key(path), "kept", UNTRACKED)


def _untracked_rows(rows: List[dict], moves: Dict[str, str], listed: Iterable[Path]) -> List[dict]:
    """A kept row for each model file in a folder that moves which the dry run does not cover
    (``listed`` are the files it does): a file without Civitai info, such as one's own training."""
    known = _known_paths(rows, listed)
    types: Dict[str, str] = {}
    for row in rows:
        types.setdefault(path_key(str(row.get("folder") or "")), str(row.get("modelType") or ""))
    added: List[dict] = []
    for folder in sorted(moves, key=str.casefold):
        try:
            files = sorted((path for path in Path(folder).iterdir() if path.is_file()), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for path in files:
            if path.suffix.lower() in SUPPORTED_MODEL_EXTENSIONS and path_key(str(path)) not in known:
                added.append(_untracked_row(path, types.get(path_key(folder), "")))
    return added


def _two_type_rows(roots: Dict[str, List[Path]], rows: List[dict], listed: Iterable[Path], old_codes) -> List[dict]:
    """A kept row ("No Civitai info") for each model file without Civitai info, anywhere under the renamed
    ``roots``, whose name ends in an old code two types shared (``old_codes``: {old code: the tags it
    became}): such a file is held wherever it is (``rename_folders.plan_moves``), so every dry run lists
    it, not only one whose folder moves."""
    shared = {str(code).lower() for code, tags in (old_codes or {}).items() if len(set(tags)) > 1}
    if not shared:
        return []
    known = _known_paths(rows, listed)
    rename_roots = {model_type: paths for model_type, paths in roots.items() if model_type in RENAME_TYPES}
    return [
        _untracked_row(item["path"], item["modelType"])
        for item in _dedupe_model_files(list_model_files(rename_roots))
        if path_key(str(item["path"])) not in known and parse_stem(item["path"].stem).base.lower() in shared
    ]


def _mark_info_tags(rows: List[dict], entries: List[Entry], base_codes: BaseCodeStore) -> None:
    """The tag of the base a kept file's own sidecar names (``infoTag``): it says which type a name ending
    in an old code two types shared is (``rename_folders``). Only for files that keep their own name."""
    bases = {_entry_key(entry): _text(entry.info.get("baseModel")).strip() for entry in entries}
    for row in rows:
        if row.get("status") != "kept" or row.get("reason") not in OWN_NAME_REASONS:
            continue
        base = bases.get(str(row.get("key") or ""))
        code = base_codes.code(base) if base else None
        if code:
            row["infoTag"] = format_part(code)


def mark_tag_choices(rows: Iterable[dict], decisions: DecisionStore) -> None:
    """Your per-file decision for a file that keeps its own name and ends in an old code two types shared
    (``tagChoice``): the tag you picked for it, or "" to keep it as it is (``DecisionStore.set_file(tag=...)``);
    dropped when there is none. ``rename_folders.plan_moves`` checks the code and the tag."""
    for row in rows:
        if row.get("reason") not in OWN_NAME_REASONS:
            continue
        tag = decisions.file(str(row.get("fileKey") or "")).get("tag")
        if isinstance(tag, str):
            row["tagChoice"] = tag
        else:
            row.pop("tagChoice", None)


def place_moves(
    rows: List[dict],
    roots: Iterable[Path] = (),
    *,
    learned: Optional[Dict[str, str]] = None,
    listed: Iterable[Path] = (),
    old_codes: Optional[Dict[str, Iterable[str]]] = None,
) -> List[dict]:
    """Files filed under another base's folder move to their base's folder; the names
    are then checked against what is already in the folders they move into. ``roots``
    are the model roots: a tag folder never moves one, nor goes outside them all.
    ``learned`` is {base model: its learned code} (``BaseCodeStore.raw_codes``), and
    ``old_codes`` {old code: the tags it became} (``BaseCodeStore.old_codes``): a file
    that keeps its own name may take the current tag for the old code it ends in.

    A folder whose files go along as a whole takes its model files without Civitai
    info too (files not in ``listed``, the files the dry run covers): they are
    added to ``rows`` as kept rows that move with it, and returned.
    """
    tops = [str(root) for root in roots]
    added = _untracked_rows(rows, folder_moves(rows, roots=tops, learned=learned, old_codes=old_codes), listed)
    rows.extend(added)
    plan_moves(rows, roots=tops, learned=learned, old_codes=old_codes)
    # The files that move, and those that keep their own name but take a new tag where they are.
    moving = [row for row in rows if row.get("newFolder") or row.get(BEFORE_MOVE)]
    if not moving:
        return added
    paths: Dict[str, str] = {}
    for row in moving:
        for folder in (str(row["folder"]), str(row.get("newFolder") or "")):
            if folder:
                paths.setdefault(path_key(folder), folder)

    listing = {key: _disk_stems(Path(path)) for key, path in paths.items()}
    recheck_folder_flags(rows, set(paths), listing)
    return added


def _summary(entries: List[Entry], rows: List[dict]) -> dict:
    summary = {"entries": len(entries), "change": 0, "unchanged": 0, "kept": 0, "duplicate": 0, "flagged": 0, "error": 0}
    for row in rows:
        status = row.get("status")
        if status in summary:
            summary[status] += 1
        if status in ("change", "unchanged") and row.get("flags"):
            summary["flagged"] += 1
    return summary


def _local_base_pairs(entries: List[Entry]) -> List[Tuple[str, str]]:
    """Each entry's base model from its own sidecar, with its current stem: no network needed."""
    pairs: List[Tuple[str, str]] = []
    for entry in entries:
        base = _text(entry.info.get("baseModel")).strip()
        if base:
            pairs.append((base, entry.stem))
    return pairs


# How long the naming side waits for the fetch side before it looks at cancel/pause again.
_POLL_SECONDS = 0.1


class _DryRun:
    """What the two sides of a dry run share: the fetch thread (``fetch``) and the naming one (``name``).

    Rows are only emitted under ``lock``, and never after the run returned.
    """

    def __init__(
        self,
        by_model: Dict[str, List[Entry]],
        client,
        decisions: DecisionStore,
        control,
        progress: Callable[[int, int, str], None],
        emit: Callable[[dict], None],
    ) -> None:
        self.by_model = by_model
        self.client = client
        self.decisions = decisions
        self.control = control
        self.progress = progress
        self.emit = emit
        self.total = len(by_model)
        self.rows: List[dict] = []
        self.lock = threading.RLock()
        self.stop = threading.Event()  # set under ``lock`` when the run ends: the fetch side emits nothing after it
        self._fetched = 0
        self._without_group = 0
        # The groups to name, then None; or the error that ended the fetching.
        self._handoff: "queue.Queue[Union[ModelGroup, BaseException, None]]" = queue.Queue()
        self._fetching = True  # the naming side's: False once it took the None

    def keep(self, row: dict) -> None:
        self.rows.append(row)
        self.emit(row)

    def _report(self, namer: _Namer) -> None:
        # Under the lock, and never once the run has ended: a late report from the fetch
        # side must not overwrite the job's last progress.
        with self.lock:
            if self.stop.is_set():
                return
            done, total = namer.done + self._without_group, self.total
            self.progress(done, total, f"Named {done} of {total} · fetched {self._fetched} of {total}")

    def fetch(self, namer: _Namer, folders: _FolderCheck) -> None:
        """The fetch thread's body."""
        try:
            for model_id, model_entries in self.by_model.items():
                if self.stop.is_set() or _stopped(self.control):
                    break
                self._fetch_model(model_id, model_entries, folders)
                self._report(namer)
        except BaseException as exc:  # noqa: BLE001 - handed to the naming side, which raises it
            self._handoff.put(exc)
            return
        self._handoff.put(None)

    def _fetch_model(self, model_id: str, model_entries: List[Entry], folders: _FolderCheck) -> None:
        group, model_rows = _classify_model(model_id, model_entries, self.client, self.decisions)
        renamed = {id(placed.entry) for placed in group.placed} if group is not None else set()
        extra = {row["key"] for row in model_rows if sure_duplicate(row)}
        with self.lock:
            if self.stop.is_set():
                return
            for entry in model_entries:
                if id(entry) not in renamed and _entry_key(entry) not in extra:
                    folders.stays(entry)
            for row in model_rows:
                self.keep(row)
            self._fetched += 1
            if group is None:
                self._without_group += 1
        if group is not None:
            self._handoff.put(group)

    def _take(self, namer: _Namer, wait: bool) -> None:
        """Hand every fetched group to the namer; with ``wait``, wait a moment for the first."""
        while self._fetching:
            try:
                item = self._handoff.get(timeout=_POLL_SECONDS) if wait else self._handoff.get_nowait()
            except queue.Empty:
                return
            wait = False
            if isinstance(item, BaseException):
                raise item
            if item is None:
                self._fetching = False
            else:
                namer.add(item)

    def name(self, namer: _Namer) -> bool:
        """Name the groups as they come. True once all are named, False when stopped."""
        while not _stopped(self.control):
            # Wait for more only while there is not yet a full call to ask.
            self._take(namer, wait=self._fetching and not namer.has_full_call())
            if namer.has_full_call() or (namer.has_work() and not self._fetching):
                self._report(namer)
                namer.run_batch()
                self._report(namer)
            elif not self._fetching:
                return True
        return False


def run_dry_run(
    roots: Dict[str, List[Path]],
    client,
    generator,
    *,
    decisions: DecisionStore,
    base_codes: BaseCodeStore,
    cache: AnswerCache,
    clip_name: str,
    progress: Callable[[int, int, str], None],
    emit: Callable[[dict], None],
    control,
    batch_size: int = 8,
    group_size: int = GROUP_SIZE,
) -> Tuple[dict, List[dict]]:
    """The dry-run job body: collect, seed base codes, then fetch and name at the same time.

    A fetch thread classifies one model at a time, emits its finished rows (kept,
    duplicate, error) at once and hands its group to this thread, which names the
    groups as they come, ``group_size`` per call. Both stop on cancel; an error on
    the fetch thread ends the run as the job's error; a ``NamingModelError`` stops
    both and keeps the rows already emitted.
    """
    entries = collect_entries(roots)
    if _stopped(control):
        return _summary(entries, []), []
    # Before the first question, so no model is named with a code the AI made up.
    local_pairs = _local_base_pairs(entries)
    base_codes.meet(base for base, _stem in local_pairs)
    base_codes.seed(local_pairs)

    run = _DryRun(_by_model(entries), client, decisions, control, progress, emit)
    folders = _FolderCheck(entries)
    namer = _Namer(
        generator,
        decisions=decisions,
        base_codes=base_codes,
        cache=cache,
        clip_name=clip_name,
        folders=folders,
        emit=run.keep,
        batch_size=batch_size,
        group_size=group_size,
        lock=run.lock,
    )
    worker = threading.Thread(target=run.fetch, args=(namer, folders), name="renamer-fetch", daemon=True)
    worker.start()
    finished = False
    try:
        finished = run.name(namer)
    finally:
        with run.lock:
            # Whenever naming ends (done, stopped or failed), before the run's rows are final.
            namer.flag_title_clashes()
            _finish_rows(run, roots, entries, decisions, base_codes)
            run.stop.set()
        # A cancelled fetch ends within a request. After a NamingModelError or a fetch error
        # one Civitai request may still be in flight and outlive the run: the client's
        # should_stop is the job's cancel flag, not ``stop``. It emits nothing once ``stop``
        # is set, so don't wait long for it.
        worker.join(timeout=1.0)
    if finished:
        total = run.total
        progress(total, total, f"Named {total} models · fetched {total} of {total}")
    # Only now: with ``stop`` set no row can be added, so the summary matches the rows returned.
    with run.lock:
        return _summary(entries, run.rows), run.rows


def _finish_rows(
    run: _DryRun, roots: Dict[str, List[Path]], entries: List[Entry], decisions: DecisionStore, base_codes: BaseCodeStore
) -> None:
    """Once every name is out: the files without Civitai info that belong in the list, and the folder moves."""
    rows = run.rows
    listed = [entry.path for entry in entries]
    learned, old_codes = base_codes.raw_codes(), base_codes.old_codes()
    _mark_info_tags(rows, entries, base_codes)
    for row in _two_type_rows(roots, rows, listed, old_codes):
        run.keep(row)  # a file without Civitai info whose name ends in an old code two types shared
    mark_tag_choices(rows, decisions)
    for row in place_moves(rows, renamed_roots(roots), learned=learned, listed=listed, old_codes=old_codes):
        run.emit(row)  # a file without Civitai info, listed because its folder moves
