"""One download, start to finish: ask Civitai, name it, fetch it, file it, replace the old one.

The order keeps the library safe. The weights come through a ``.part`` file
checked against Civitai's SHA-256 (``download_to``). Only once they are in
place with their info file (and the preview, when Civitai has one) does a
Replace send the old version's files to the Recycle Bin, never one of the new
files: the old weights first, and their sidecars only once the weights are
gone. When the new info file can't be written, the old version is kept, so an
identified version is never swapped for an unidentified one. A failure or a
Stop before that leaves the old version as it was. Once the new weights are in
place, Stop no longer applies: what is left is quick, and stopping half-way
through the Replace would leave both versions half there.
"""

from __future__ import annotations

import errno
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .check_records import check_item_for, downloaded_item, update_check_records
from .civitai_client import CivitaiRequestError
from .constants import INFO_SIDECAR_SUFFIX, PREVIEW_SIDECAR_SUFFIX, SUPPORTED_MODEL_EXTENSIONS
from .download_queue import MB, DownloadRequest
from .download_target import (
    OUTSIDE_ROOTS_MESSAGE,
    ai_stem,
    choose_target,
    civitai_name,
    inside_roots,
    release_base,
    stem_taken,
)
from .file_roles import MAIN_FILE_TYPES, TYPE_FIT
from .jobs import _paid_access_now
from .model_download import (
    NO_SHA_MESSAGE,
    DownloadError,
    DownloadStopped,
    download_to,
    file_sha256,
    pick_file,
)
from .model_files import missing_info, stem_files
from .naming_ai import without_precision
from .naming_check import needs_review
from .naming_scheme import NameParts, assemble, bare_name, format_part, parse_stem
from .new_model import GONE_ERROR, TAKEN_ERROR, precision_of, propose, stem_of, tag_of
from .preview_fallback import SOURCE_TAG
from .release_files import FLAGGED_REASON, NAME_PRECISIONS, file_by_id, file_problem
from .renamer import PRECISION_TYPES
from .rename_apply import send_to_trash
from .sidecar import preview_path_for, read_json, stored_sha256, write_json
from .updater_service import _creator_name, _download_preview_if_needed, _normalize_remote_versions, _paid_access

EARLY_ACCESS_ERROR = "This release is in early access."
RELEASE_GONE_ERROR = "Civitai no longer has this release."
NO_FILE_ERROR = "Civitai lists no model file for this release."
FILE_GONE_ERROR = "Civitai no longer has this file."
PICKED_FILE_GONE_ERROR = "That file is no longer in this release. Press Download again."
INFO_GONE_ERROR = "Its info file is gone, or its weights are already there."
WRONG_TYPE_ERROR = "Civitai no longer lists this as a model for that folder. Look the link up again."
NO_NAME_ERROR = "No name could be made for this file. Look the link up again and type one."
FOLDER_GONE_ERROR = "The folder {folder} is gone. Look the link up again."
CANT_WRITE_ERROR = "A file of that name can't be written there ({reason}). Look the link up again and type a shorter one."
OLD_FILE_GONE_WARNING = "The old version's file was already gone."
NEW_BASE_WARNING = "New base model {base}: its files get the code {code}."
KEPT_WITHOUT_INFO_WARNING = (
    "The old version was kept because the new version's info file could not be written."
)
# The reason when sending the old weights raised nothing but left them in place.
NOT_BINNED = "Could not send {name} to the Recycle Bin: {reason}"
WEIGHTS_STILL_THERE = "it is still there"


def release_is_paid(version: dict) -> bool:
    """Whether the release costs Buzz today: a raw API version, or a check item's version."""
    if not isinstance(version, dict):
        return False
    access = version if "paid" in version else _paid_access(version)
    return bool(_paid_access_now(access).get("paid"))


def info_payload(version: dict, file: dict) -> dict:
    """The ``.civitai.info`` of a download: the version, with the downloaded file first.

    ``stored_sha256`` reads ``files[0]``, so the file that is on disk goes first.
    """
    payload = dict(version)
    files = version.get("files")
    others = [
        entry
        for entry in (files if isinstance(files, list) else [])
        if entry is not file and entry != file
    ]
    payload["files"] = [file, *others]
    payload["extensions"] = {"source": SOURCE_TAG, "updatedAt": _utc_now()}
    return payload


@dataclass
class DownloadContext:
    config: dict
    data_dir: Path
    job_manager: Any
    decisions: Any
    base_codes: Any
    answer_cache: Any
    make_client: Callable[[Callable[[], bool]], Any]
    # None when no naming model can run.
    make_generator: Optional[Callable[[Callable[[], bool]], Any]]
    clip_name: str
    roots_for: Callable[[str], list]
    lora_roots: Callable[[], list]
    trash: Callable[[str], None] = send_to_trash
    # The names the check gave the releases (a ReleaseNameStore); None asks the AI for each.
    release_names: Any = None


def download_one(request: DownloadRequest, *, report, should_stop, ctx: DownloadContext) -> None:
    """Download one request, or raise ``DownloadError`` (the card shows its text) or a Stop.

    ``request.file_name`` is set once the name is known, and warnings are
    appended to ``request.warnings``.
    """
    if request.source == "gallery":
        _gallery(request, report, should_stop, ctx)
    elif request.source == "new":
        _new(request, report, should_stop, ctx)
    else:
        _updates(request, report, should_stop, ctx)


# --- the three flows -------------------------------------------------------------


def _updates(request: DownloadRequest, report, should_stop, ctx: DownloadContext) -> None:
    client = ctx.make_client(should_stop)
    version = _release(client, request.version_id, report, should_stop)
    file, sha = _picked_file(version, request.file_id)
    roots = ctx.roots_for(request.model_type)
    reference = Path(request.reference_path)
    if not request.reference_path or not inside_roots(reference.parent, roots):
        raise DownloadError(OUTSIDE_ROOTS_MESSAGE)
    if request.replace_path and not inside_roots(Path(request.replace_path), roots):
        raise DownloadError(OUTSIDE_ROOTS_MESSAGE)

    named = ctx.release_names.get(request.version_id) if ctx.release_names is not None else None
    if named is None:
        named = _ai_name(request, version, file, reference, client, report, should_stop, ctx)
    named = _with_precision(named, version, file, request.model_type)
    _stop_if_asked(should_stop)
    code = ctx.base_codes.code(release_base(version, ctx.base_codes)) or ""
    try:
        target = choose_target(
            file,
            reference_folder=reference.parent,
            type_roots=roots,
            named=named,
            fallback_code=code,
        )
    except OSError as exc:
        raise DownloadError(f"Could not look in the model folder: {_reason(exc)}") from exc
    request.file_name = target.path.name

    with _folder_made(target.folder):
        seen = _download(client, target.path, file, sha, report, should_stop, ctx)

    # The new weights are in place and checked; nothing below raises.
    if target.named and named is not None and named.new_base:
        _learn_base_code(ctx, request, named.new_base, named.code)
    info_path = target.folder / (target.stem + INFO_SIDECAR_SUFFIX)
    preview_path = target.folder / (target.stem + PREVIEW_SIDECAR_SUFFIX)
    info_written = _write_info(info_path, version, file, request)
    _fetch_preview(client, preview_path, version)
    remove: list[str] = []
    if request.replace_path and not info_written:
        # An identified old version is never swapped for an unidentified new one.
        request.warnings.append(KEPT_WITHOUT_INFO_WARNING)
    elif request.replace_path:
        report(seen[0], seen[1], "Sending the old version to the Recycle Bin")
        old = Path(request.replace_path)
        _trash_old(old, [target.path, info_path, preview_path], request, ctx)
        # A record goes only with its weights: one the Recycle Bin refused stays listed.
        if not os.path.lexists(old):
            remove.append(request.replace_path)
    _record(
        ctx,
        request,
        remove=remove,
        source=request.check_item,
        weights=target.path,
        info_path=info_path,
        model_type=request.model_type,
    )


def _gallery(request: DownloadRequest, report, should_stop, ctx: DownloadContext) -> None:
    roots = ctx.lora_roots()
    found = missing_info(roots, request.name)
    if found is None:
        raise DownloadError(INFO_GONE_ERROR)
    info_path, info = found
    client = ctx.make_client(should_stop)
    version = _release(client, str(info.get("id")), report, should_stop)
    wanted = stored_sha256(info)
    file = pick_file(version, wanted)
    if file is None:
        raise DownloadError(FILE_GONE_ERROR if wanted else NO_FILE_ERROR)
    sha = _usable_sha(file)
    name = file.get("name") if isinstance(file.get("name"), str) else ""
    suffix = os.path.splitext(name)[1]
    if suffix.lower() not in SUPPORTED_MODEL_EXTENSIONS:
        raise DownloadError(f"Civitai's file name can't be used: {name}")
    # Beside the info file, under its name; the info file is left as it is.
    target = info_path.parent / (info_path.name[: -len(INFO_SIDECAR_SUFFIX)] + suffix)
    if not inside_roots(target, roots):
        raise DownloadError(OUTSIDE_ROOTS_MESSAGE)
    request.file_name = target.name

    _download(client, target, file, sha, report, should_stop, ctx)

    _fetch_preview(client, preview_path_for(info_path), version)
    source = check_item_for(ctx.job_manager, str(info_path))
    if source is not None:
        _record(
            ctx,
            request,
            remove=[str(info_path)],
            source=source,
            weights=target,
            info_path=info_path,
            model_type=source.get("modelType") or request.model_type,
        )


def _new(request: DownloadRequest, report, should_stop, ctx: DownloadContext) -> None:
    """A version from a pasted link, under the name the box showed, in the folder picked there."""
    client = ctx.make_client(should_stop)
    version = _release(client, request.version_id, report, should_stop)
    file, sha = _picked_file(version, request.file_id)
    model = _listing(client, request, should_stop)
    roots = ctx.roots_for(request.model_type)
    _, suffix = civitai_name(file)

    if request.reference_path:
        name = {}
        info_path = _info_without_weights(request, roots)
    else:
        name = request.new_name if _is_whole(request.new_name) else _new_name(request, model, file, report, should_stop, ctx)
        info_path = _new_info_path(request, stem_of(name, precision_of(file, request.model_type)), suffix, roots)
    target = info_path.with_name(info_path.name[: -len(INFO_SIDECAR_SUFFIX)] + suffix)
    request.file_name = target.name
    _stop_if_asked(should_stop)

    with _folder_made(info_path.parent):
        if not request.reference_path:
            _try_name(info_path)
        _download(client, target, file, sha, report, should_stop, ctx)

    # The weights are in place and checked; nothing below raises.
    if not request.reference_path:
        _write_info(info_path, version, file, request)
        _remember_name(request, name, version, ctx)
    _fetch_preview(client, preview_path_for(info_path), version)
    _record(
        ctx,
        request,
        remove=[str(info_path)] if request.reference_path else [],
        source=_model_record(client, request, model),
        weights=target,
        info_path=info_path,
        model_type=request.model_type,
    )


# --- the steps of a new model ----------------------------------------------------


def _info_without_weights(request: DownloadRequest, roots: list) -> Path:
    """The user's info file of this version, whose weights are gone: they go back under its name."""
    info_path = Path(request.reference_path)
    info = read_json(info_path) if inside_roots(info_path, roots) else None
    if not isinstance(info, dict) or str(info.get("id") or "") != request.version_id:
        raise DownloadError(INFO_GONE_ERROR)
    folder, stem = info_path.parent, info_path.name[: -len(INFO_SIDECAR_SUFFIX)]
    if any(os.path.lexists(folder / (stem + known)) for known in SUPPORTED_MODEL_EXTENSIONS):
        raise DownloadError(INFO_GONE_ERROR)
    return info_path


def _new_info_path(request: DownloadRequest, stem: str, suffix: str, roots: list) -> Path:
    """Where the info file of a new model goes, once its folder and its name can be used."""
    folder = Path(request.folder)
    if not bare_name(stem + suffix):
        raise DownloadError(NO_NAME_ERROR)
    if not inside_roots(folder, roots) or not (folder.is_dir() or inside_roots(folder.parent, roots)):
        raise DownloadError(OUTSIDE_ROOTS_MESSAGE)
    if not request.new_folder and not folder.is_dir():
        # Renamed or removed while the request waited, by a rename for one: never made again.
        raise DownloadError(FOLDER_GONE_ERROR.format(folder=folder.name))
    if stem_taken(folder, stem):
        raise DownloadError(TAKEN_ERROR.format(stem=stem))
    return folder / (stem + INFO_SIDECAR_SUFFIX)


def _is_whole(name: dict) -> bool:
    """Whether the request brought the name the user saw, not only its tag."""
    return "title" in name or "fileName" in name


def _try_name(info_path: Path) -> None:
    """Refuse a name the drive can't take, before gigabytes are fetched for it.

    The info file's temporary name is the longest one written.
    """
    trial = info_path.with_name(f"{info_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        trial.open("xb").close()
        trial.unlink()
    except OSError as exc:
        raise DownloadError(CANT_WRITE_ERROR.format(reason=_reason(exc))) from exc


def _listing(client, request: DownloadRequest, should_stop) -> dict:
    """The model as Civitai lists it now, which still has to fit the folder it goes to."""
    try:
        model = client.get_model(request.model_id, raise_on_error=True)
    except CivitaiRequestError as exc:
        _stop_if_asked(should_stop)
        raise DownloadError(GONE_ERROR if exc.status == 404 else str(exc)) from exc
    if not isinstance(model, dict):
        raise DownloadError(GONE_ERROR)
    if model.get("type") not in TYPE_FIT.get(request.model_type, ()):
        raise DownloadError(WRONG_TYPE_ERROR)
    return model


def _new_name(request: DownloadRequest, model: dict, file: dict, report, should_stop, ctx: DownloadContext) -> dict:
    """The name for a download started before the box had one, as the box would have suggested it.

    Nobody has looked at it, so a name the naming model is unsure of gives way to Civitai's own words.
    """

    def suggestion(generator) -> Optional[dict]:
        return propose(
            model,
            request.version_id,
            str(file.get("id") or ""),
            model_type=request.model_type,
            own=request.new_name.get("own"),
            generator=generator,
            decisions=ctx.decisions,
            base_codes=ctx.base_codes,
            cache=ctx.answer_cache,
            release_names=ctx.release_names,
            clip_name=ctx.clip_name,
            should_stop=should_stop,
        )

    report(0, 0, f"Naming {file.get('name') or ''} with the AI")
    name = None
    if ctx.make_generator is not None:
        try:
            name = suggestion(ctx.make_generator(should_stop))
        except DownloadStopped:
            raise
        except Exception as exc:  # noqa: BLE001 - no AI name is not a failed download
            print(f"Civitai updater: could not name {file.get('name')} with the AI ({exc})")
        _stop_if_asked(should_stop)
    if name is None or needs_review(name["flags"]):
        name = suggestion(None)
    if name is None:
        raise DownloadError(PICKED_FILE_GONE_ERROR)
    if request.new_name.get("tag"):
        # The tag the box showed stands, with the base it showed it for.
        version = next((v for v in model.get("modelVersions") or [] if str(v.get("id")) == request.version_id), {})
        name = {**name, "tag": request.new_name["tag"], "baseModel": release_base(version, ctx.base_codes)}
    if "fileName" not in name and not (name["creator"] and name["title"] and name["tag"]):
        raise DownloadError(NO_NAME_ERROR)
    return name


def _remember_name(request: DownloadRequest, name: dict, version: dict, ctx: DownloadContext) -> None:
    """Keep a name the user saw as Apply keeps it, and the tag of a base that had none.

    The version is kept without the file's precision, which the renamer reads off the
    file. A tag that came from another base than the listing's teaches nothing.
    """
    base_model = version.get("baseModel") if isinstance(version.get("baseModel"), str) else ""
    try:
        if "title" in request.new_name:
            words = name["version"]
            if request.model_type in PRECISION_TYPES:
                words = without_precision(words)
            ctx.decisions.lock_applied(request.model_id, name["title"], name["creator"], {request.version_id: words}, {})
        if base_model and "title" in name and name.get("baseModel") == base_model and tag_of(ctx.base_codes, base_model)[1]:
            ctx.base_codes.learn(base_model, name["tag"])
    except OSError as exc:
        request.warnings.append(f"Could not remember the name: {_reason(exc)}")


def _model_record(client, request: DownloadRequest, model: dict) -> dict:
    """What the new file's record says of its model until the next check: the releases and the creator."""
    return {
        "modelId": request.model_id,
        "remoteVersions": _normalize_remote_versions(client, request.model_id, model.get("modelVersions")),
        "creatorName": _creator_name(model),
        "modelUrl": client.model_page_url(request.model_id),
        "nsfw": bool(model.get("nsfw")),
    }


# --- the steps -----------------------------------------------------------------


def _release(client, version_id: str, report, should_stop) -> dict:
    """The release as Civitai has it now, refused when gone or in early access."""
    report(0, 0, "Asking Civitai for the release")
    try:
        version = client.get_version(version_id, raise_on_error=True)
    except CivitaiRequestError as exc:
        _stop_if_asked(should_stop)  # A lookup cut short by Stop is a stop.
        if exc.status == 404:
            raise DownloadError(RELEASE_GONE_ERROR) from exc
        raise DownloadError(str(exc)) from exc
    _stop_if_asked(should_stop)
    if not isinstance(version, dict):
        raise DownloadError(RELEASE_GONE_ERROR)
    if release_is_paid(version):
        raise DownloadError(EARLY_ACCESS_ERROR)
    return version


def _picked_file(version: dict, file_id: str) -> tuple[dict, str]:
    """(the file of the release the user picked, or its main one, and its SHA-256); refused when it can't be had."""
    if file_id:
        file = file_by_id(version, file_id)
        if file is None:
            raise DownloadError(PICKED_FILE_GONE_ERROR)
    else:
        file = pick_file(version)
        if file is None:
            raise DownloadError(NO_FILE_ERROR)
    return file, _usable_sha(file)


def _usable_sha(file: dict) -> str:
    """The file's SHA-256; refused when Civitai flagged the file, or gives no hash to check it by."""
    if file_problem(file) == FLAGGED_REASON:
        raise DownloadError(FLAGGED_REASON)
    sha = file_sha256(file)
    if not sha:
        raise DownloadError(NO_SHA_MESSAGE)
    return sha


def _with_precision(named, version: dict, file: dict, model_type: str):
    """A release with several weights files is named without a precision: the file taken gives it.

    The precision follows the version, as the renamer writes it ("beta7 int8"); a
    name given when the release had one file says that file's precision, which the
    file taken replaces. A name that doesn't split back into its parts stays.
    """
    if named is None or model_type not in PRECISION_TYPES:
        return named
    files = version.get("files") if isinstance(version.get("files"), list) else []
    mains = [f for f in files if isinstance(f, dict) and f.get("type") in MAIN_FILE_TYPES]
    if len(mains) < 2:
        return named
    metadata = file.get("metadata") if isinstance(file.get("metadata"), dict) else {}
    fp = format_part(metadata.get("fp")) if isinstance(metadata.get("fp"), str) else ""
    parts = parse_stem(named.stem)
    if not fp or assemble(parts) != named.stem:
        return named
    words = parts.version.split()
    if words and words[-1] in NAME_PRECISIONS:
        if words[-1] == fp:
            return named
        words = words[:-1]
    stem = assemble(NameParts(parts.creator, parts.title, " ".join(words), fp, parts.base))
    return named._replace(stem=stem)


def _ai_name(request, version, file, reference, client, report, should_stop, ctx):
    """The dry run's name for the release, or None (no naming model, or it failed)."""
    if ctx.make_generator is None:
        return None
    file_name = file.get("name") or ""
    report(0, 0, f"Naming {file_name} with the AI")
    try:
        generator = ctx.make_generator(should_stop)
        if generator is None:
            return None
        return ai_stem(
            request.model_id or str(version.get("modelId") or ""),
            version,
            file,
            model_type=request.model_type,
            reference=reference,
            client=client,
            generator=generator,
            decisions=ctx.decisions,
            base_codes=ctx.base_codes,
            cache=ctx.answer_cache,
            clip_name=ctx.clip_name,
            should_stop=should_stop,
        )
    except DownloadStopped:
        raise
    except Exception as exc:  # noqa: BLE001 - no AI name is not a failed download
        print(f"Civitai updater: could not name {file_name} with the AI ({exc})")
        return None


@contextmanager
def _folder_made(folder: Path):
    """Make the folder a download goes to when it isn't there, and remove it again when nothing came."""
    made = _make_folder(folder)
    try:
        yield
    except BaseException:
        if made:
            _remove_if_empty(folder)
        raise


def _make_folder(folder: Path) -> bool:
    """Make a new base's folder (its parent is the old version's); True when made here."""
    if folder.is_dir():
        return False
    try:
        folder.mkdir()
    except FileExistsError:
        return False
    except OSError as exc:
        raise DownloadError(f"Could not make the folder {folder.name}: {_reason(exc)}") from exc
    return True


def _remove_if_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass


def _learn_base_code(ctx, request, base_model: str, code: str) -> None:
    """Keep the code a new base got, so the next release of that base gets the same one."""
    try:
        ctx.base_codes.learn(base_model, code)
    except OSError as exc:
        print(f"Civitai updater: could not save the code {code} for {base_model} ({exc})")
    request.warnings.append(NEW_BASE_WARNING.format(base=base_model, code=code))


def _download(client, target: Path, file: dict, sha: str, report, should_stop, ctx) -> tuple:
    """Stream the weights into place; returns the last (written, total) reported."""
    name = target.name
    seen = [0, 0]

    def on_progress(written: int, total: int) -> None:
        seen[0], seen[1] = written, total
        report(written, total, f"Downloading {name}: {written // MB} of {total // MB} MB")

    _stop_if_asked(should_stop)
    try:
        # Inside the roots (checked above); download_to leaves the folder to its caller.
        target.parent.mkdir(parents=True, exist_ok=True)
        download_to(
            target,
            str(file.get("downloadUrl") or ""),
            sha,
            session=client.session,
            api_key=str(ctx.config.get("apiKey") or "").strip(),
            timeout=_timeout(ctx.config),
            should_stop=should_stop,
            on_progress=on_progress,
            expected_size=_expected_size(file),
        )
    except FileExistsError as exc:
        raise DownloadError(f"A file named {name} is already there.") from exc
    except OSError as exc:
        raise DownloadError(f"Could not write {name}: {_reason(exc)}") from exc
    return seen[0], seen[1]


def _write_info(info_path: Path, version: dict, file: dict, request: DownloadRequest) -> bool:
    """Write the new info file; False (with a warning) when it could not be written."""
    try:
        if info_path.exists():  # Never overwritten, even one that turned up meanwhile.
            raise FileExistsError(errno.EEXIST, "a file of that name is already there")
        write_json(info_path, info_payload(version, file))
    except OSError as exc:
        request.warnings.append(f"Could not write {info_path.name}: {_reason(exc)}")
        return False
    return True


def _fetch_preview(client, preview_path: Path, version: dict) -> None:
    """Civitai's preview when there is none yet; a failure is silent, as in scans."""
    try:
        _download_preview_if_needed(client, preview_path, version)
    except Exception as exc:  # noqa: BLE001
        print(f"Civitai updater: could not fetch the preview {preview_path.name} ({exc})")


def _trash_old(old: Path, new_files: list, request: DownloadRequest, ctx: DownloadContext) -> None:
    """Send the old version's files to the Recycle Bin, never one of the new files.

    The weights go first and on their own. Their sidecars follow only once
    they are gone, so weights the Recycle Bin refused (a file ComfyUI holds
    open) keep their info file and preview.
    """
    files = stem_files(old)
    if not files:
        request.warnings.append(OLD_FILE_GONE_WARNING)
        return
    keep = {_norm(path) for path in new_files}
    weights, sidecars = files[0], files[1:]
    if _norm(weights) in keep:
        return  # Never the case (the new name was free); nothing of it is touched.
    refused = _trash_weights(weights, ctx.trash)
    if refused:  # the old version stays whole
        request.warnings.append(NOT_BINNED.format(name=weights.name, reason=refused))
        return
    _trash_sidecars([path for path in sidecars if _norm(path) not in keep], ctx.trash, request.warnings)


def _trash_weights(weights: Path, trash: Callable[[str], None]) -> str:
    """Send a weights file to the Recycle Bin; why it is still there, or ""."""
    try:
        trash(str(weights))
    except Exception as exc:  # noqa: BLE001 - the caller says so
        return _reason(exc)
    return WEIGHTS_STILL_THERE if os.path.lexists(weights) else ""


def _trash_sidecars(paths: list, trash: Callable[[str], None], warnings: list) -> list[str]:
    """Send the files beside deleted weights after them; the names of those that went."""
    removed = []
    for path in paths:
        try:
            trash(str(path))
            removed.append(path.name)
        except Exception as exc:  # noqa: BLE001 - the rest still go
            warnings.append(NOT_BINNED.format(name=path.name, reason=_reason(exc)))
    return removed


def _record(
    ctx: DownloadContext,
    request: DownloadRequest,
    *,
    remove: list,
    source: dict,
    weights: Path,
    info_path: Path,
    model_type: str,
) -> None:
    """Give the new file its record in the check results; a failure costs only a warning.

    No record is added when the new info file can't be read; ``remove`` still goes.
    """
    try:
        item = downloaded_item(source, weights=weights, info_path=info_path, model_type=model_type)
        add = [item] if item else []
        if remove or add:
            update_check_records(ctx.job_manager, ctx.data_dir, remove=remove, add=add)
    except Exception as exc:  # noqa: BLE001
        print(f"Civitai updater: could not update the check results ({exc})")
        request.warnings.append(f"Could not update the check results: {_reason(exc)}")


OUTSIDE_FOLDERS_ERROR = "That file is not in your model folders."


def delete_model(
    weights: Path,
    *,
    within,
    trash: Callable[[str], None],
    job_manager,
    data_dir: Path,
    archive_folder: str = "",
) -> dict:
    """Send a LoRA's weights and every sidecar to the Recycle Bin.

    The weights go first and on their own. If they can't go, ``DownloadError``
    is raised and nothing else is touched, so weights ComfyUI holds open keep
    their info file and preview. A sidecar that can't go is only a warning.
    The file then leaves the check results; with ``archive_folder`` (a file on
    the archive drive, sent to that drive's recycle bin), the saved archive
    results too. ``weights`` must lie in one of the folders ``within`` (the model
    folders, or the archive): anything else is refused before a file is touched.
    """
    if not inside_roots(Path(weights), [Path(folder) for folder in within]):
        raise DownloadError(OUTSIDE_FOLDERS_ERROR)
    files = stem_files(weights)
    if not files:
        return {"removed": [], "warnings": []}
    weights = files[0]
    refused = _trash_weights(weights, trash)
    if refused:
        raise DownloadError(NOT_BINNED.format(name=weights.name, reason=refused))
    warnings: list[str] = []
    removed = [weights.name, *_trash_sidecars(files[1:], trash, warnings)]
    try:
        update_check_records(
            job_manager, data_dir, remove=[str(weights)], add=[], archive_folder=archive_folder
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Civitai updater: could not update the check results ({exc})")
        warnings.append(f"Could not update the check results: {_reason(exc)}")
    return {"removed": removed, "warnings": warnings}


# --- small helpers -------------------------------------------------------------


def _stop_if_asked(should_stop) -> None:
    if should_stop():
        raise DownloadStopped()


def _timeout(config: dict) -> float:
    try:
        value = float(config.get("requestTimeoutSeconds", 30))
    except (TypeError, ValueError):
        return 30.0
    return value if value > 0 else 30.0


def _expected_size(file: dict) -> int:
    try:
        return max(int(float(file.get("sizeKB") or 0) * 1024), 0)
    except (TypeError, ValueError):
        return 0


def _reason(exc: BaseException) -> str:
    """An error's own words, without the path an ``OSError`` carries."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc) or type(exc).__name__


def _norm(path: object) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
