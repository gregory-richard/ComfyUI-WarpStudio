"""A model from a pasted Civitai link: what it is, where it would go and what it would be called.

An Updates download goes beside a version the user has. A new model has none, so
its type comes from Civitai's listing, its folder from where the files of its base
are (``Library.place``), and its name from the naming model as a dry run gives it
(``propose``), with the name's doubts for the user to judge. Without a naming model
the name is Civitai's own words, to be edited. Nothing here writes a file.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .base_types import tag_for_label, type_by_tag, type_of
from .civitai_client import CivitaiRequestError
from .comfy_queue import NamingModelError
from .constants import INFO_SIDECAR_SUFFIX
from .download_queue import DownloadRequest
from .download_target import (
    OUTSIDE_ROOTS_MESSAGE,
    Held,
    _home_beside,
    _new_home,
    home_rows,
    inside_roots,
    release_base,
    release_rows,
    stem_taken,
    walk_models,
)
from .file_roles import TYPE_FIT
from .jobs import _paid_access_now
from .model_download import DownloadStopped, file_sha256, pick_file
from .naming_ai import without_precision
from .naming_check import base_vocabulary, tidy_version, xl_is_base
from .naming_scheme import (
    FORBIDDEN_CHARS,
    SEPARATOR,
    THREE_PART_TYPES,
    NameParts,
    assemble,
    bare_name,
    cut_short,
    format_part,
    own_name,
    parse_stem,
)
from .release_files import NAME_PRECISIONS, file_by_id, release_files
from .rename_apply import BLOCKING_FLAG_KINDS
from .rename_folders import _norm, home_folders
from .renamer import PRECISION_TYPES, RENAME_TYPES, _find_version, _parts_flags
from .sidecar import read_json, stored_sha256
from .source_links import parse_source_url
from .updater_service import _first_preview, _paid_access

LINK_ERROR = "Paste the link of a Civitai model, such as https://civitai.com/models/123456."
HF_LINK_ERROR = "Only Civitai links can be downloaded here. Hugging Face links can't yet."
GONE_ERROR = "Civitai has no such model. It may have been removed."
TYPE_ERROR = "Civitai lists this as {kind}. Only checkpoints, diffusion models, LoRAs, embeddings and VAEs can be filed here."
NO_FOLDER_ERROR = "ComfyUI has no model folder for this type of model."
BAD_REQUEST_ERROR = "modelId, versionId, modelType and folder are required."
NEW_FOLDER_ERROR = "That folder isn't there and can't be made."
TAG_ERROR = "Type a tag for the base model. It ends the file's name."
FILE_NAME_ERROR = "That can't be a file name."
TAKEN_ERROR = "A file named {stem} is already there."
TOO_LONG_ERROR = "That name is {over} characters too long."
NAMING_FAILED = "The naming model could not name it ({reason}), so this is Civitai's own wording."

# What ComfyUI loads whole, with its text encoder and VAE, from ``checkpoints``.
_WHOLE_CHECKPOINTS = frozenset({"SDXL", "SD15", "SD20", "SD21UnclipH", "SVD_img2vid"})
_REASON_LIMIT = 200
# A file name holds 255 characters, and the info file is written as "<stem>.civitai.info.<32 digits>.tmp" first.
LONGEST_STEM = 255 - len(INFO_SIDECAR_SUFFIX) - len(".tmp") - 33
_SHA256 = re.compile(rb"[0-9a-f]{64}")


class LookupRefused(Exception):
    """The link names nothing that can be downloaded here. The text is what the box shows."""


@dataclass(frozen=True)
class Place:
    folder: Path
    model_type: str
    # The folder is not there yet; the download makes it.
    new: bool


@dataclass(frozen=True)
class Owned:
    """One of the user's files, known by its info file."""

    path: Path  # the weights, or the info file when the weights are gone
    stem: str
    model_type: str
    model_id: str
    version_id: str
    sha256: str
    info_only: bool

    def is_file(self, version_id: str, sha256: str, *, only_file: bool) -> bool:
        """Whether it is this very file: by its hash, or, without one, the only file of its version."""
        if self.sha256 and sha256:
            return self.sha256 == sha256
        return only_file and self.version_id == str(version_id)


class Library:
    """The model folders of some types as they are on disk now, walked once."""

    def __init__(self, roots: dict[str, list[Path]]) -> None:
        self.roots = {kind: [Path(root) for root in paths if Path(root).is_dir()] for kind, paths in roots.items()}
        self._homes: dict[str, dict] = {}
        self._tags: dict[str, Counter] = {}  # files per base tag
        self._held: dict[str, Counter] = {}  # files per folder
        self._folders: dict[str, dict[str, Path]] = {}
        self._infos: list[tuple[str, Path, Held]] = []
        for kind, paths in self.roots.items():
            rows: list[dict] = []
            folders: dict[str, Path] = {}
            counts: Counter = Counter()
            for folder, held in walk_models(paths):
                folders[_norm(folder)] = Path(folder)
                counts[_norm(folder)] = len(held)
                rows.extend(home_rows(folder, held))
                self._infos.extend((kind, Path(folder), model) for model in held if model.info)
            self._homes[kind] = home_folders(rows)
            self._tags[kind] = Counter(format_part(parse_stem(row["oldStem"]).base) for row in rows)
            self._held[kind] = counts
            self._folders[kind] = folders

    # --- folders -------------------------------------------------------------------

    def label(self, kind: str, folder: Path) -> str:
        """The folder as ComfyUI's model folder and the way below it: ``loras\\krea-2``."""
        for root in self.roots.get(kind, []):
            if inside_roots(folder, [root]):
                below = os.path.relpath(str(folder), str(root))
                return root.name if below == os.curdir else os.path.join(root.name, below)
        return str(folder)

    def folders(self, types: Iterable[str]) -> list[dict]:
        """Every folder a file of these types can go to, hidden ones left out, by label."""
        found: dict[str, dict] = {}
        for kind in types:
            for key, folder in self._folders.get(kind, {}).items():
                label = self.label(kind, folder)
                if not any(part.startswith(".") for part in Path(label).parts):
                    found.setdefault(key, {"path": str(folder), "label": label, "modelType": kind})
        return sorted(found.values(), key=lambda entry: entry["label"].casefold())

    def place(self, types: Iterable[str], tag: str, *, file: dict, base_model: str) -> Place | None:
        """Where a new file of this base goes, or None when no folder of these types exists.

        The base's home (the folder most of its files are in), else a folder named after
        the tag; in a library kept one folder per tag a new one of that name, else the
        model folder itself.
        """
        order = self._order([kind for kind in types if self.roots.get(kind)], tag, file, base_model)
        if not order:
            return None
        for kind in order if tag else []:
            home = self._home(kind, tag)
            if home is not None:
                return Place(home, kind, False)
        kind = order[0]
        new = self._new_folder(kind, tag)
        return Place(new, kind, True) if new is not None else Place(self._main_root(kind), kind, False)

    def beside(self, reference: Owned, tag: str) -> Place:
        """Where a new version of a model the user has goes, as an Updates download files it."""
        kind, folder = reference.model_type, reference.path.parent
        if tag:
            homes = self._homes[kind]
            new = _new_home(homes, folder, tag)
            if new is not None and not inside_roots(new, self.roots[kind]):
                new = None
            folder = _home_beside(homes, folder, tag) or new or folder
        return Place(folder, kind, not folder.is_dir())

    def _order(self, types: list[str], tag: str, file: dict, base_model: str) -> list[str]:
        """The types, the likeliest first. Only a Checkpoint listing has two (checkpoints, diffusion models)."""
        if len(types) < 2:
            return types
        if "unet" in types and _unet_only(file):
            return ["unet"]
        base_type = type_of(base_model) or type_by_tag(tag)
        usual = "checkpoint" if base_type is not None and base_type.architecture in _WHOLE_CHECKPOINTS else "unet"
        return sorted(types, key=lambda kind: (-self._tags[kind][tag] if tag else 0, kind != usual))

    def _home(self, kind: str, tag: str) -> Path | None:
        homes = [Path(home) for (_parent, code), home in self._homes[kind].items() if code == tag]
        named = [folder for folder in self._folders[kind].values() if folder.name.lower() == tag.lower()]
        found = homes or named
        return max(found, key=lambda folder: self._held[kind][_norm(str(folder))]) if found else None

    def _new_folder(self, kind: str, tag: str) -> Path | None:
        """``tag`` beside the folders named after their tags, when the library has any; else None."""
        if not bare_name(tag):
            return None
        parents = Counter(
            str(Path(home).parent)
            for (_parent, code), home in self._homes[kind].items()
            if Path(home).name.lower() == code.lower()
        )
        folders = (Path(parent) / tag for parent, _count in parents.most_common())
        return next((folder for folder in folders if inside_roots(folder, self.roots[kind])), None)

    def _main_root(self, kind: str) -> Path:
        """The model folder in use: the one with most files below it; ComfyUI's old ``unet`` last of equals."""

        def files(root: Path) -> int:
            return sum(n for key, n in self._held[kind].items() if inside_roots(self._folders[kind][key], [root]))

        return max(self.roots[kind], key=lambda root: (files(root), root.name.lower() != "unet"))

    # --- the user's files ----------------------------------------------------------

    def owned(self, model_id: str, hashes: Iterable[str]) -> list[Owned]:
        """The files whose info file names this model, or one of these SHA-256 (the same file under another listing)."""
        wanted = {value for value in hashes if value}
        needles = {value.encode() for value in wanted}
        found = []
        for kind, folder, held in self._infos:
            info_path = folder / held.info
            try:
                raw = info_path.read_bytes().lower()
            except OSError:
                continue
            # Only the few that can match are parsed. UTF-16 (a NUL in the first bytes) always is.
            if b"\0" not in raw[:4] and model_id.encode() not in raw and needles.isdisjoint(_SHA256.findall(raw)):
                continue
            info = read_json(info_path)
            if not isinstance(info, dict):
                continue
            sha = stored_sha256(info)
            if str(info.get("modelId") or "") != model_id and sha not in wanted:
                continue
            found.append(
                Owned(
                    path=folder / held.weights if held.weights else info_path,
                    stem=held.stem,
                    model_type=kind,
                    model_id=str(info.get("modelId") or ""),
                    version_id=str(info.get("id") or ""),
                    sha256=sha,
                    info_only=not held.weights,
                )
            )
        return found


def _unet_only(file: dict) -> bool:
    """No text encoder or VAE in the file: a checkpoint loader can't use it."""
    return _text(file.get("name")).lower().endswith(".gguf") or file.get("type") == "Diffusion Model"


def folder_types(listing_type: object) -> list[str]:
    """The kinds of model folder a Civitai listing's model can go to; none for a type that has no folder here."""
    return [kind for kind, fits in TYPE_FIT.items() if listing_type in fits]


def tag_of(base_codes, base_model: str) -> tuple[str, bool]:
    """(tag, whether it is new) for a base: the library's tag, else the one the table's rule gives."""
    code = base_codes.code(base_model) if base_model else ""
    return (format_part(code), False) if code else (tag_for_label(base_model), True)


def precision_of(file: dict, model_type: str) -> str:
    """The precision a checkpoint's or diffusion model's name carries, from Civitai's data of the file."""
    if model_type not in PRECISION_TYPES:
        return ""
    metadata = file.get("metadata")
    return format_part(_text(metadata.get("fp"))) if isinstance(metadata, dict) else ""


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _uploader(model: dict) -> str:
    creator = model.get("creator")
    return _text(creator.get("username")) if isinstance(creator, dict) else ""


# --- what the link names -----------------------------------------------------------


def look(
    client,
    url: object,
    *,
    library_for: Callable[[list[str]], Library],
    base_codes,
    archived: Iterable[dict] = (),
) -> tuple[dict, dict]:
    """(Civitai's model, what the box shows of it): its versions and files, each with its folder, and what the user has.

    ``library_for(types)`` walks the folders of those types. ``archived``: the archive
    check's rows. Raises ``LookupRefused`` for a link that names no Civitai model;
    any other Civitai error propagates.
    """
    model, linked = _linked_model(client, _text(url))
    kind = _text(model.get("type"))
    payload = {
        "modelId": str(model.get("id") or ""),
        "name": _text(model.get("name")),
        "creator": _uploader(model),
        "type": kind,
        "nsfw": bool(model.get("nsfw")),
        "url": client.model_page_url(model.get("id")),
        "refused": "",
        "versionId": "",
        "versions": [],
        "folders": [],
        "owned": [],
        "own": None,
    }
    types = folder_types(kind)
    if not types:
        payload["refused"] = TYPE_ERROR.format(kind=f'"{kind}"' if kind else "another type")
        return model, payload
    library = library_for(types)
    if not any(library.roots.get(entry) for entry in types):
        payload["refused"] = NO_FOLDER_ERROR
        return model, payload

    versions = [v for v in model.get("modelVersions") or [] if isinstance(v, dict) and v.get("id")]
    hashes = [file_sha256(f) for v in versions for f in v.get("files") or [] if isinstance(f, dict)]
    have = library.owned(payload["modelId"], hashes)
    mine = [own for own in have if own.model_id == payload["modelId"]]
    payload["folders"] = library.folders(types)
    payload["versions"] = [_version_entry(client, model, v, types, library, have, mine, base_codes) for v in versions]
    payload["owned"] = [
        {"versionId": own.version_id, "infoOnly": own.info_only, "archived": False, **_shown(library, own)} for own in mine
    ] + _archived_files(archived, payload["modelId"])
    payload["own"] = _own_names(mine)
    payload["versionId"] = _start_version(payload["versions"], linked)
    return model, payload


def _linked_model(client, url: str) -> tuple[dict, str]:
    """(the model a link names, the version it names or "")."""
    link = parse_source_url(url)
    if link is None:
        raise LookupRefused(LINK_ERROR)
    if link["source"] != "civitai":
        raise LookupRefused(HF_LINK_ERROR)
    model_id, version_id = link["modelId"], link["versionId"]
    try:
        if not model_id:
            version = client.get_version(version_id, raise_on_error=True)
            model_id = str(version.get("modelId") or "") if isinstance(version, dict) else ""
        model = client.get_model(model_id, raise_on_error=True) if model_id else None
    except CivitaiRequestError as exc:
        if exc.status == 404:
            raise LookupRefused(GONE_ERROR) from exc
        raise
    if not isinstance(model, dict):
        raise LookupRefused(GONE_ERROR)
    return model, version_id


def _version_entry(client, model, version, types, library, have, mine, base_codes) -> dict:
    """One version for the box. ``have``: the user's files of it or of the same hash; ``mine``: those of this model."""
    version_id = str(version["id"])
    base_model = release_base(version, base_codes)
    tag, new_tag = tag_of(base_codes, base_model)
    preview, preview_type = _first_preview(version)
    variants = [{"versionId": own.version_id, "sha256": own.sha256} for own in mine]
    files = release_files(model, version_id, variants)["files"]
    # A new version goes beside the user's, best one of the same base.
    weights = sorted((own for own in mine if not own.info_only), key=lambda own: parse_stem(own.stem).base != tag)
    for entry in files:
        file = file_by_id(version, entry["id"]) or {}
        place = library.place(types, tag, file=file, base_model=base_model)
        mate = next((own for own in weights if own.model_type != "checkpoint" or not _unet_only(file)), None)
        # A checkpoint of the same base stays in the kind of folder the user loads it from.
        if mate and place and (mate.model_type == place.model_type or parse_stem(mate.stem).base == tag):
            place = library.beside(mate, tag)
        same = [
            own
            for own in have
            if own.is_file(version_id, file_sha256(file), only_file=len(files) == 1)
            # Weights can only go back beside this version's own info file, not another listing's.
            and (not own.info_only or own.version_id == version_id)
        ]
        # Weights first: an info file without them matters only when there are none.
        own = min(same, key=lambda own: own.info_only, default=None)
        entry["precision"] = precision_of(file, types[0])
        entry["place"] = _placed(library, place)
        entry["owned"] = (
            {"path": str(own.path), "infoOnly": own.info_only, "modelType": own.model_type, **_shown(library, own)}
            if own
            else None
        )
    return {
        "versionId": version_id,
        "name": _text(version.get("name")),
        "baseModel": base_model,
        "tag": tag,
        "newTag": new_tag,
        "date": _text(version.get("publishedAt") or version.get("createdAt"))[:10],
        "url": client.version_page_url(model.get("id"), version_id),
        "previewUrl": preview,
        "previewType": preview_type,
        "files": files,
        "fileId": _start_file(files),
        **_paid_access_now(_paid_access(version)),
    }


def _shown(library: Library, own: Owned) -> dict:
    return {"name": own.path.name, "label": library.label(own.model_type, own.path.parent)}


def _placed(library: Library, place: Place | None) -> dict | None:
    if place is None:
        return None
    label = library.label(place.model_type, place.folder)
    return {"path": str(place.folder), "label": label, "modelType": place.model_type, "new": place.new}


def _start_file(files: list[dict]) -> str:
    """The file picked at first: int8, else the variant the user keeps, the main one, or any that can be had."""
    ready = [file for file in files if file["checked"]]
    best = [file for file in ready if file["guess"]] or [file for file in ready if file["primary"]] or ready or files
    return best[0]["id"] if best else ""


def _start_version(versions: list[dict], linked: str) -> str:
    """The version the link names, else the first (Civitai's order) that is free and has a file to take."""
    if linked and any(version["versionId"] == linked for version in versions):
        return linked
    ready = [v for v in versions if not v["paid"] and any(file["checked"] for file in v["files"])]
    return (ready or versions)[0]["versionId"] if versions else ""


def _archived_files(rows: Iterable[dict], model_id: str) -> list[dict]:
    return [
        {
            "versionId": str(row.get("localVersionId") or ""),
            "infoOnly": False,
            "archived": True,
            "name": re.split(r"[\\/]", str(row["modelPath"]))[-1],
            "label": "",
        }
        for row in rows
        if row.get("modelPath") and not row.get("deleted") and str(row.get("modelId") or "") == model_id
    ]


def _own_names(mine: list[Owned]) -> dict | None:
    """The creator and title the user's files of the model carry."""
    for own in mine:
        parts = own_name([own.stem], three_parts=own.model_type in THREE_PART_TYPES)
        if parts is not None:
            return {"creator": parts.creator, "title": parts.title}
    return None


# --- its name ----------------------------------------------------------------------


def propose(
    model: dict,
    version_id: str,
    file_id: str,
    *,
    model_type: str,
    own: dict | None,
    generator,
    decisions,
    base_codes,
    cache,
    release_names,
    clip_name: str,
    should_stop: Callable[[], bool],
) -> dict | None:
    """The name suggested for one version: its creator, title, version and tag, and what to look at.

    ``source`` says whose it is: "yours" (decided before), "check" (the check named the
    release), "ai", "plain" (Civitai's words: no naming model, or it failed, see
    ``note``) or "civitai" (a type the renamer does not name keeps its file name, in
    ``fileName``). ``flags`` are the renamer's, for the panel's words. ``own``: the
    creator and title of the user's files of this model. ``generator`` is None without a
    naming model. None when the model has no such version or file. A stop raises
    ``DownloadStopped``.
    """
    version = _find_version(model, str(version_id))
    file = (file_by_id(version, file_id) if file_id else pick_file(version)) if version else None
    if version is None or file is None:
        return None
    base_model = release_base(version, base_codes)
    tag, new_tag = tag_of(base_codes, base_model)
    result = {"tag": tag, "baseModel": base_model, "uploader": _uploader(model), "flags": [], "note": ""}
    if model_type not in RENAME_TYPES:
        return {**result, "fileName": os.path.splitext(_text(file.get("name")))[0], "source": "civitai"}

    decided = decisions.model(str(model.get("id")))
    known = {name: decided.get(name) or (own or {}).get(name) for name in ("creator", "title")}
    known["version"] = decisions.version(str(version_id))
    known = {name: format_part(value) for name, value in known.items() if isinstance(value, str)}
    if len(known) == 3:
        return {**result, **known, "source": "yours"}

    checked = _checked_name(release_names, version_id)
    if checked is not None:
        parts = {"creator": checked.creator, "title": checked.title, "version": checked.version, **known}
        return {**result, **parts, "tag": tag if new_tag else checked.base or tag, "source": "check"}

    plain = _plain_parts(model, version, file, model_type, base_codes)
    note = ""
    if generator is not None:
        pair = (known["creator"], known["title"]) if {"creator", "title"} <= known.keys() else None
        stores = {"decisions": decisions, "base_codes": base_codes, "cache": cache, "clip_name": clip_name}
        row, note = _ai_row(model, version, file, model_type, pair, generator, should_stop, stores)
        if row is not None:
            parts = row["parts"]
            return {
                **result,
                "creator": parts["creator"] or plain.creator,
                "title": parts["title"] or plain.title,
                "version": parts["version"],
                # "krea2 v1" listed as Flux.1 D is a Krea 2 file. A new base's tag is the table's, to be edited.
                "tag": format_part(parts["base"]) if row.get("baseFrom") == "version-name" else tag,
                "baseModel": row.get("baseModel") or base_model,
                "flags": [flag for flag in row.get("flags") or [] if not flag.startswith(("new-base-code", "empty:"))],
                "source": "ai",
            }
    parts = {"creator": plain.creator, "title": plain.title, "version": plain.version, **known}
    return {**result, **parts, "note": note, "source": "plain"}


def _checked_name(release_names, version_id: str) -> NameParts | None:
    """The check's name for the release in parts, without the precision (the file picked gives it)."""
    named = release_names.get(str(version_id)) if release_names is not None else None
    if named is None:
        return None
    parts = parse_stem(named.stem)
    if assemble(parts) != named.stem or not parts.creator or not parts.title:
        return None
    words = parts.version.split()
    if words and words[-1] in NAME_PRECISIONS:
        words.pop()
    return NameParts(parts.creator, parts.title, " ".join(words), "", parts.base)


def _ai_row(model, version, file, model_type, own, generator, should_stop, stores) -> tuple[dict | None, str]:
    """(the renamer's row for the release or None, why the naming model gave none)."""
    try:
        rows = release_rows(
            str(model.get("id")),
            model,
            [(version, file)],
            model_type=model_type,
            folder=Path("."),
            # No name yet. Civitai's own file name would read as an official model's, and ask who made it.
            stem="",
            own=own,
            generator=generator,
            should_stop=should_stop,
            **stores,
        )
    except NamingModelError as exc:
        if should_stop():
            raise DownloadStopped() from exc
        return None, NAMING_FAILED.format(reason=str(exc)[:_REASON_LIMIT])
    if should_stop():
        raise DownloadStopped()
    return next((row for row in rows if row.get("status") == "change" and row.get("parts")), None), ""


def _plain_parts(model: dict, version: dict, file: dict, model_type: str, base_codes) -> NameParts:
    """Civitai's creator, title and version in the scheme's shape, with no words judged."""
    base_model = release_base(version, base_codes)
    met = base_codes.met()
    vocabulary = base_vocabulary([base_model, *met, *(tag for tag in met.values() if tag)])
    words = _text(version.get("name"))
    if precision_of(file, model_type):
        words = without_precision(words)  # the file's own comes after the version
    words = _plain(words)
    return NameParts(
        creator=_plain(_uploader(model)),
        title=_plain(_text(model.get("name"))) or _plain(os.path.splitext(_text(file.get("name")))[0]),
        version=tidy_version(words, vocabulary, base_model=base_model, xl_base=xl_is_base(base_model)),
    )


def _plain(text: str) -> str:
    """The text as a part of a file name: plain letters, nothing Windows refuses, no " - " of its own."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = format_part("".join(" " if ch in FORBIDDEN_CHARS or ord(ch) < 32 else ch for ch in text))
    while SEPARATOR in text:
        text = text.replace(SEPARATOR, " ")
    return text.strip(" .-_")


# --- the request -------------------------------------------------------------------


def new_model_request(payload: dict, *, roots_for: Callable[[str], list[Path]]) -> DownloadRequest | tuple[int, str]:
    """The download of a version from a link, or why not, as (HTTP status, message).

    ``newName`` is the name the box showed (creator, title, version; or fileName for a
    type the renamer doesn't name), and ``baseModel`` the base its tag stands for. Without
    a name the server names the file as it downloads, with the creator and title in
    ``own``. ``infoPath``: the user's info file of this version whose weights are gone; the
    weights go back beside it, under its name.
    """
    model_id, version_id, file_id = (str(payload.get(key) or "") for key in ("modelId", "versionId", "fileId"))
    kind = _text(payload.get("modelType"))
    if not _is_id(model_id) or not _is_id(version_id) or (file_id and not _is_id(file_id)) or kind not in TYPE_FIT:
        return 400, BAD_REQUEST_ERROR
    request = DownloadRequest(
        key=f"version:{version_id}",
        source="new",
        model_id=model_id,
        version_id=version_id,
        model_type=kind,
        name=_text(payload.get("label"))[:200],
        file_id=file_id,
    )
    roots = roots_for(kind)
    info_path = _text(payload.get("infoPath"))
    if info_path:
        if not info_path.lower().endswith(INFO_SIDECAR_SUFFIX) or not inside_roots(Path(info_path), roots):
            return 400, OUTSIDE_ROOTS_MESSAGE
        request.reference_path = info_path
        return request

    folder_text = _text(payload.get("folder"))
    if not folder_text or not os.path.isabs(folder_text):
        return 400, BAD_REQUEST_ERROR
    folder = Path(os.path.abspath(folder_text))
    if not inside_roots(folder, roots):
        return 400, OUTSIDE_ROOTS_MESSAGE
    # Only one new folder, under one that is there; never a name Windows would cut short.
    if not folder.is_dir() and not (
        bare_name(Path(folder_text).name) and inside_roots(folder.parent, roots) and folder.parent.is_dir()
    ):
        return 400, NEW_FOLDER_ERROR
    request.folder = str(folder)
    request.new_folder = not folder.is_dir()

    tag = format_part(_text(payload.get("tag")))
    typed = payload.get("newName")
    if not isinstance(typed, dict):
        request.new_name = {"tag": tag, "own": own_payload(payload.get("own"))}
        return request
    named = _typed_name(typed, tag, kind)
    if isinstance(named, str):
        return 400, named
    stem = stem_of(named, _precision_payload(payload.get("precision")))
    if len(stem) > LONGEST_STEM:
        return 400, TOO_LONG_ERROR.format(over=len(stem) - LONGEST_STEM)
    if stem_taken(folder, stem):
        return 409, TAKEN_ERROR.format(stem=stem)
    request.new_name = {**named, "baseModel": _text(payload.get("baseModel"))}
    return request


def stem_of(new_name: dict, precision: str) -> str:
    """The stem of a name in parts (creator, title, version, tag; or fileName), with the file's precision."""
    if "fileName" in new_name:
        return new_name["fileName"]
    words = new_name["version"].split()
    if precision and words and words[-1] == precision:
        words.pop()  # typed into the version too
    return assemble(NameParts(new_name["creator"], new_name["title"], " ".join(words), precision, new_name["tag"]))


def own_payload(value: object) -> dict | None:
    """The creator and title the box found on the user's files, as sent back by it."""
    if not isinstance(value, dict):
        return None
    own = {name: format_part(_text(value.get(name))) for name in ("creator", "title")}
    return own if all(own.values()) else None


def _typed_name(typed: dict, tag: str, kind: str) -> dict | str:
    """The typed name in the scheme's form, or what is wrong with it."""
    if kind not in RENAME_TYPES:
        stem = " ".join(_text(typed.get("fileName")).split())
        return {"fileName": stem, "tag": tag} if stem and bare_name(stem) else FILE_NAME_ERROR
    parts = NameParts(*(format_part(_text(typed.get(name))) for name in ("creator", "title", "version")), base=tag)
    if not tag or cut_short(tag):
        return TAG_ERROR
    problem = next((flag for flag in _parts_flags(parts) if flag.split(":", 1)[0] in BLOCKING_FLAG_KINDS), "")
    if problem:
        return _problem_text(problem)
    return {"creator": parts.creator, "title": parts.title, "version": parts.version, "tag": tag}


def _problem_text(flag: str) -> str:
    what, _, part = flag.partition(":")
    part = {"base": "tag", "": "name"}.get(part, part)
    if what == "empty":
        return f"Type a {part}."
    if what == "forbidden":
        return f"The {part} has a character Windows does not allow in file names."
    if what == "separator":
        return f'The {part} has a " - " too many: it separates the parts of a name.'
    return FILE_NAME_ERROR


def _precision_payload(value: object) -> str:
    text = format_part(_text(value))
    return text if text in NAME_PRECISIONS else ""


def _is_id(value: str) -> bool:
    return value.isascii() and value.isdigit()
