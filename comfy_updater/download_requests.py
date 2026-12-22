"""What may be downloaded, moved or deleted now: the request for it, or why not as (HTTP status, message)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Callable, Optional

from .archive import ARCHIVE_OVERLAP_ERROR, overlaps_model_root, reachable
from .constants import INFO_SIDECAR_SUFFIX, SUPPORTED_MODEL_EXTENSIONS
from .download_queue import MODEL_DOWNLOAD_JOB, DownloadRequest
from .jobs import CHECK_JOB, JOB_NOT_FOUND_ERROR, NOT_IN_RESULTS_ERROR, job_entry, move_key, same_path
from .model_actions import EARLY_ACCESS_ERROR, INFO_GONE_ERROR, release_is_paid
from .model_files import missing_info, stem_files
from .model_moves import (
    ARCHIVE_UNREACHABLE_ERROR,
    FILE_GONE_ERROR,
    INFO_ONLY_MOVE_ERROR,
    MOVE_BUSY_ERROR,
    NAME_TAKEN_ERROR,
    NO_ARCHIVE_FOLDER_ERROR,
    NO_DRIVE_FOLDER_ERROR,
    NO_TRASH_MOVE_ERROR,
    NOT_IN_ARCHIVE_ERROR,
    NOT_IN_TYPE_FOLDER_ERROR,
    NOT_ON_DRIVE_ERROR,
    UNIDENTIFIED_MOVE_ERROR,
    archive_target,
    parts_under,
    taken_name,
    unarchive_target,
)
from .rename_run import RENAME_APPLY_JOB
from .rename_status import JOURNAL_PENDING_ERROR

DOWNLOAD_BUSY_ERROR = "Another job is running. Try again when it's done."
REPLACE_MOVED_ERROR = "The old version is no longer where it was. Check for updates again."
REPLACE_HELD_ERROR = "That version is already being replaced."
NO_TRASH_DELETE_ERROR = "Delete needs the send2trash package."
LORA_GONE_ERROR = "That LoRA is not there any more."
UNLISTED_FILE_ERROR = "That file is not in the check results."
# An archived row Delete refuses: outside the archive folder set now, or none is set.
ARCHIVE_READ_ONLY_ERROR = "That file isn't in the archive folder set now, so it is left alone."
REPLACE_BUSY_ERROR = "That file is being replaced. Try again when it's done."
ARCHIVED_NO_FOLDER_ERROR = "This archived model has no matching folder on this drive."
PICKED_FILE_ERROR = "That file is not one of this release's."
NOT_OFFERED_ERROR = "That release is not one of this model's."


def is_model_download(job) -> bool:
    return job is not None and getattr(job, "type", None) == MODEL_DOWNLOAD_JOB


# --- a download ------------------------------------------------------------------


def download_problem(active_job, *, journal_pending: bool) -> Optional[tuple]:
    """Why no download may be queued now, as (HTTP status, message), or None.

    A job of another kind doesn't refuse: the download waits for it. A rename
    apply holds the journal while it runs, so the journal only refuses when no
    apply is running: an interrupted rename that still needs recovering.
    """
    if journal_pending and getattr(active_job, "type", None) != RENAME_APPLY_JOB:
        return 409, JOURNAL_PENDING_ERROR
    return None


def recheck(request: DownloadRequest, *, journal_pending: bool) -> str:
    """Why a request that waited may no longer run, as the error text, or "" when it may."""
    if journal_pending:
        return JOURNAL_PENDING_ERROR
    if request.replace_path and not Path(request.replace_path).is_file():
        return REPLACE_MOVED_ERROR
    if request.move_from and not Path(request.move_from).is_file():
        return FILE_GONE_ERROR
    return ""


def updates_request(payload: dict, job, *, can_trash: bool, queue, archive_reference=None) -> DownloadRequest | tuple:
    """The request for a release the check results offer, or why not.

    A release of an archived model is downloaded to this drive, never into the
    archive: ``archive_reference(item)`` gives the reference path on the drive.
    """
    if job is None or getattr(job, "type", None) != CHECK_JOB:
        return 404, JOB_NOT_FOUND_ERROR
    model_id = payload.get("modelId") or ""
    item = _listed_model(job, model_id, payload.get("modelPath") or "")
    if item is None:
        return 400, NOT_IN_RESULTS_ERROR
    version_id = payload.get("versionId") or ""
    version = offered_release(item, version_id)
    if version is None:
        return 400, NOT_OFFERED_ERROR
    if release_is_paid(version):
        return 409, EARLY_ACCESS_ERROR
    file_id = payload.get("fileId") or ""
    if file_id and not (file_id.isascii() and file_id.isdigit()):
        return 400, PICKED_FILE_ERROR
    replace = payload.get("replace") is True
    if replace and (item.get("metadataOnly") or item.get("archived")):
        return 400, "Only a version on this drive can be replaced."
    if replace and not can_trash:
        return 409, "Replace needs the send2trash package."
    if replace and queue.holds(item["modelPath"]):
        return 409, REPLACE_HELD_ERROR
    reference_path = item["modelPath"]
    if item.get("archived"):
        reference = archive_reference(item) if archive_reference is not None else None
        if not reference:
            return 400, ARCHIVED_NO_FOLDER_ERROR
        reference_path = str(reference)
    return DownloadRequest(
        key=f"version:{version_id}",
        source="updates",
        model_id=model_id,
        version_id=version_id,
        model_type=str(item.get("modelType") or ""),
        reference_path=reference_path,
        replace_path=item["modelPath"] if replace else "",
        file_id=file_id,
        # A copy: the check job's records change as downloads land.
        check_item=copy.deepcopy(item),
    )


def _listed_model(job, model_id: str, model_path: str) -> Optional[dict]:
    """The job's item for this file of this model."""
    if not model_id or not model_path:
        return None
    for item in list(job.items):
        if not isinstance(item, dict) or str(item.get("modelId") or "") != model_id:
            continue
        path = item.get("modelPath")
        if isinstance(path, str) and path and same_path(path, model_path):
            return item
    return None


def offered_release(item: dict, version_id: str) -> Optional[dict]:
    """The release of the item's model with this id, as the check found it on Civitai."""
    releases = [entry for entry in item.get("remoteVersions") or [] if isinstance(entry, dict)]
    return next((entry for entry in releases if version_id and str(entry.get("versionId") or "") == version_id), None)


def gallery_request(payload: dict, roots: list) -> DownloadRequest | tuple:
    """The request for a LoRA whose info file has no weights beside it, or why not."""
    name = payload.get("name") or ""
    if not name:
        return 400, "The name of a LoRA is required."
    found = missing_info(roots, name)
    if found is None:
        return 404, INFO_GONE_ERROR
    info_path, info = found
    return DownloadRequest(
        key=f"gallery:{name}",
        source="gallery",
        model_id=str(info.get("modelId")),
        version_id=str(info.get("id")),
        model_type="lora",
        name=name,
        reference_path=str(info_path),
    )


# --- a move ----------------------------------------------------------------------


def move_request(
    payload: dict,
    job,
    *,
    queue,
    archive_folder: str,
    roots_for: Callable[[str], list],
    model_roots: dict,
    can_trash: bool,
) -> DownloadRequest | tuple:
    """The request to move a listed file to the other drive, or why not.

    Archive (``to: "archive"``) copies a file on this drive into the archive's
    mirror of its folder; Unarchive (``to: "drive"``) brings an archived file
    back. Reads the drives: call it off the event loop.
    """
    if job is None or getattr(job, "type", None) != CHECK_JOB:
        return 404, JOB_NOT_FOUND_ERROR
    entry = job_entry(job, payload.get("path") or "")
    if entry is None:
        return 404, UNLISTED_FILE_ERROR
    _listed, item = entry
    if not can_trash:
        return 409, NO_TRASH_MOVE_ERROR
    if not archive_folder:
        return 409, NO_ARCHIVE_FOLDER_ERROR
    if overlaps_model_root(archive_folder, model_roots):
        return 409, ARCHIVE_OVERLAP_ERROR
    archive_root = Path(archive_folder)
    if not reachable(archive_root):
        return 409, ARCHIVE_UNREACHABLE_ERROR
    to_archive = payload.get("to") == "archive"
    archived = bool(item.get("archived"))
    if to_archive == archived:
        return 400, NOT_ON_DRIVE_ERROR if to_archive else NOT_IN_ARCHIVE_ERROR
    if not archived and item.get("metadataOnly"):
        return 400, INFO_ONLY_MOVE_ERROR
    model_id, version_id = str(item.get("modelId") or ""), str(item.get("localVersionId") or "")
    if not model_id or not version_id:
        return 400, UNIDENTIFIED_MOVE_ERROR
    weights = _move_weights(item)
    if weights is None:
        return 404, FILE_GONE_ERROR
    files = stem_files(weights)
    if to_archive and not any(path.name.lower().endswith(INFO_SIDECAR_SUFFIX) for path in files[1:]):
        # Without its info the archive check could not list it, so it would drop out of sight.
        return 400, UNIDENTIFIED_MOVE_ERROR
    model_type = str(item.get("modelType") or "")
    target = _move_target(weights, archive_root, roots_for(model_type), to_archive=to_archive)
    if isinstance(target, tuple):
        return target
    try:
        taken = taken_name(files, target.parent)
    except OSError as exc:  # its words only: str(exc) would carry the path
        reason = exc.strerror or type(exc).__name__
        return 409, f"Could not look in the folder {target.parent.name}: {reason}"
    if taken:
        return 409, NAME_TAKEN_ERROR.format(name=taken)
    key = move_key(item["modelPath"])
    if (
        queue.moving(str(weights), other_than=key)
        or queue.moving(str(target), other_than=key)
        or queue.holds(str(weights))
    ):
        return 409, MOVE_BUSY_ERROR
    return DownloadRequest(
        key=key,
        source="archive" if to_archive else "unarchive",
        model_id=model_id,
        version_id=version_id,
        model_type=model_type,
        file_name=weights.name,
        move_from=str(weights),
        move_to=str(target),
        # A copy: the check job's records change as moves land.
        check_item=copy.deepcopy(item),
    )


def _move_target(weights: Path, archive_root: Path, roots: list, *, to_archive: bool) -> Path | tuple:
    """Where a move puts the weights: the mirror of their folder on the other drive."""
    if to_archive:
        return archive_target(weights, archive_root, roots) or (400, NOT_IN_TYPE_FOLDER_ERROR)
    in_archive = parts_under(weights, archive_root)
    if not in_archive or len(in_archive) < 2:
        return 400, NOT_IN_ARCHIVE_ERROR
    target = unarchive_target(weights, archive_root, roots)
    return target or (400, NO_DRIVE_FOLDER_ERROR.format(folder=in_archive[0]))


def _move_weights(item: dict) -> Optional[Path]:
    """The weights a row lists, when they are on disk: the file a move copies."""
    if item.get("deleted"):
        return None  # Moved or deleted since the check.
    path = item.get("filePath") or item.get("modelPath")
    if not isinstance(path, str) or not path.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS)):
        return None
    weights = Path(path)
    return weights if weights.is_file() else None


# --- a delete --------------------------------------------------------------------


def delete_problem(
    active_job, *, queue, weights: Optional[Path], can_trash: bool, gone_message: str = LORA_GONE_ERROR
) -> Optional[tuple]:
    """Why a model can't be deleted now, as (HTTP status, message), or None.

    A download may run beside a delete, unless it is about to replace or move this file.
    """
    if not can_trash:
        return 409, NO_TRASH_DELETE_ERROR
    if active_job is not None and not is_model_download(active_job):
        return 409, DOWNLOAD_BUSY_ERROR
    if weights is None:
        return 404, gone_message
    if queue.holds(str(weights)):
        return 409, REPLACE_BUSY_ERROR
    if queue.moving(str(weights)):
        return 409, MOVE_BUSY_ERROR
    return None


def archived_weights(item: dict, folder: str) -> Path | tuple | None:
    """The weights of an archived row that Delete may send to the archive drive's recycle bin.

    Only a file inside the archive folder set now; any other archived row stays
    read-only. None when its weights aren't there (an info-only row).
    """
    file_path = item.get("filePath")
    if not folder or not isinstance(file_path, str) or not parts_under(Path(file_path), Path(folder)):
        return 409, ARCHIVE_READ_ONLY_ERROR
    if not reachable(Path(folder)):
        return 409, ARCHIVE_UNREACHABLE_ERROR
    if item.get("deleted") or not file_path.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS)):
        return None
    weights = Path(file_path)
    return weights if weights.is_file() else None


def listed_weights(item: dict, wanted: str) -> Optional[Path]:
    """The weights a check row lists, when ``wanted`` names them and they are on disk.

    An info file alone (``metadataOnly``) has no weights to delete, even when a
    file by the weights' name has appeared since.
    """
    model_path = item.get("modelPath")
    if item.get("metadataOnly") or not isinstance(model_path, str) or not same_path(model_path, wanted):
        return None
    if not model_path.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS)):
        return None
    path = Path(model_path)
    return path if path.is_file() else None
