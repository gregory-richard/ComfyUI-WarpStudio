"""Apply the model renamer's selected renames to the library, with a crash-recovery journal.

Every entry's weights file is renamed together with each file in its folder that
shares its stem (``.civitai.info``, ``.preview.png``, anything another tool left).
An existing target is never overwritten. A file Windows has locked is skipped.
A rename into a name another rename of the run gives up runs after that one; in a
swap (A takes B's name, B takes A's) one side waits under temporary names.
Every step that completes is appended to the rename log (``RenameLog``), if one is given.
A file moving to another folder makes that folder when it is missing; a folder the
files moved out of goes once nothing but empty folders is left in it, unless it is a
model root or above one. Finishing an interrupted run does the same; undoing it makes
the old folders again and removes the new ones it empties, if the run made them.
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
import os
import stat
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .hashing import HashingCancelled, sha256_file
from .constants import INFO_SIDECAR_SUFFIX, PREVIEW_SIDECAR_SUFFIX, SUPPORTED_MODEL_EXTENSIONS
from .naming_scheme import _has_forbidden, stem_problems, target_path
from .path_identity import path_key
from .rename_store import RenameJournal, RenameLog
from .sidecar import read_json, write_json

TMP_MARKER = ".cu-tmp-"
TARGET_EXISTS = "target exists"
SURVIVOR_GONE = "the copy that was to be kept is gone"
SOURCE_MISSING = "source missing"
IN_RECYCLE_BIN = "already in the Recycle Bin; restore it from there"
OWN_FILE_GONE = "its file is gone or was renamed since the dry run; run a new dry run"
CHANGED_SINCE_DRY_RUN = "its file changed since the dry run; run a new dry run"
NOT_A_RENAME = "not a rename in this dry run"
SHARES_SURVIVOR_NAME = "shares its name with the copy that is kept; renamed together"
SAME_FILE = "the same file as the copy that is kept, reached by another path; not removed"
COPY_DIFFERS = "not identical to the copy that is kept; not removed"
COMPARE_STOPPED = "stopped before the copies were compared; not removed"
COMPARE_FAILED = "could not be compared"
# model_actions.WEIGHTS_STILL_THERE's wording; that module imports this one.
STILL_THERE = "could not move to the Recycle Bin (it is still there)"
OLD_NAME_TAKEN = "could not undo: its old name is taken by another file"
UNSAFE_NEW_NAME = "its new name is not a safe file name; not renamed"
BLOCKED_NEW_NAME = "its new name is flagged as unusable; not renamed"
# The flag kinds the panel refuses to apply (web/rename_view.js BLOCKING_KINDS).
BLOCKING_FLAG_KINDS = frozenset({"empty", "forbidden", "separator", "reserved", "trailing", "collision", "exists"})

_STEM_SOURCES = tuple(SUPPORTED_MODEL_EXTENSIONS) + (INFO_SIDECAR_SUFFIX,)
_KNOWN_SUFFIXES = (INFO_SIDECAR_SUFFIX, PREVIEW_SIDECAR_SUFFIX) + tuple(SUPPORTED_MODEL_EXTENSIONS)


# --- siblings and planning -------------------------------------------------


def _norm(path: Any) -> str:
    """A path's identity (``path_key``): two spellings of one file share it where case does not count."""
    return path_key(os.path.normpath(str(path)))


def _is_weights(name: str) -> bool:
    return name.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS))


def assign_siblings(folder: Path) -> dict[str, list[Path]]:
    """Stem (``path_key``) -> its files; each file goes to the longest stem it starts with.

    Suffixes match in any case; the stem before them is the file's identity.
    """
    try:
        files = sorted((p for p in Path(folder).iterdir() if p.is_file()), key=lambda p: p.name.lower())
    except OSError:
        return {}
    stems = set()
    for path in files:
        lower = path.name.lower()
        for suffix in _STEM_SOURCES:
            if lower.endswith(suffix) and len(lower) > len(suffix):
                stems.add(path_key(path.name[: -len(suffix)]))
    longest_first = sorted(stems, key=len, reverse=True)
    result: dict[str, list[Path]] = {}
    for path in files:
        if TMP_MARKER in path.name.lower():
            continue  # A leftover of an interrupted case-only rename belongs to recovery.
        key = path_key(path.name)
        for stem in longest_first:
            if key.startswith(stem + "."):
                result.setdefault(stem, []).append(path)
                break
    return result


def _ordered(files: list[Path], key: str) -> list[Path]:
    """The entry's own file first, then other weights, then the .civitai.info, then the rest."""

    def rank(path: Path) -> tuple:
        lower = path.name.lower()
        if _norm(path) == key:
            first = 0
        elif _is_weights(lower):
            first = 1
        elif lower.endswith(INFO_SIDECAR_SUFFIX):
            first = 2
        else:
            first = 3
        return (first, lower)

    return sorted(files, key=rank)


def removable_copy_files(files: list[Path], stem: str, own: Any, keep: Any, *, shares_stem: bool) -> list[Path]:
    """The files an extra copy's removal takes, in order: its own file first.

    Only the kinds the plugin knows go: the ``.civitai.info``, the preview and
    weights (checked byte-identical before removal). Anything else of that name
    (an archive, a backup) stays. When the sidecars are shared with a model that
    stays (the kept copy has the same name, or other weights share them), only
    its own file goes. The kept copy's file never does.
    """
    stem = str(stem)
    stem_key = path_key(stem)

    def known(name: str) -> bool:
        # The stem is the file's identity; the suffix may be in any case.
        return path_key(name[: len(stem)]) == stem_key and name[len(stem):].lower() in _KNOWN_SUFFIXES

    own_key = _norm(own)
    files = [path for path in files if _norm(path) == own_key or known(path.name)]
    files = _ordered(files, own_key)
    other_weights = [path for path in files if _is_weights(path.name) and _norm(path) != own_key]
    if shares_stem or other_weights:
        files = [path for path in files if _norm(path) == own_key]
    if keep:
        files = [path for path in files if _norm(path) != _norm(keep)]
    return files


def file_identity(path: Any) -> dict:
    """Size and modification time of a file, recorded per row at dry-run time."""
    st = os.stat(path)
    return {"fileSize": st.st_size, "fileMtimeNs": st.st_mtime_ns}


def _identity_problem(row: dict, own: str) -> Optional[str]:
    """Why the row's own file is no longer the file the dry run saw, or None."""
    if "fileSize" not in row and "fileMtimeNs" not in row:
        return None  # A row without a recorded identity (older dry run): the sibling check alone.
    try:
        now = file_identity(own)
    except OSError:
        return OWN_FILE_GONE
    if now["fileSize"] != row.get("fileSize") or now["fileMtimeNs"] != row.get("fileMtimeNs"):
        return CHANGED_SINCE_DRY_RUN
    return None


def _new_stem_problem(row: dict) -> Optional[str]:
    """Why a row's ``newStem`` must not be applied, or None: not a bare file-name stem, or flagged."""
    new = str(row.get("newStem") or "")
    if "/" in new or "\\" in new or _has_forbidden(new) or new.strip() in ("", ".", "..") or stem_problems(new):
        return UNSAFE_NEW_NAME
    if any(str(flag).split(":", 1)[0] in BLOCKING_FLAG_KINDS for flag in row.get("flags") or []):
        return BLOCKED_NEW_NAME
    return None


def _own_file(row: dict) -> str:
    """The file a row refers to: its weights, or its .civitai.info when info-only."""
    return str(row.get("modelPath") or row.get("key") or "")


def _moves_folder(row: dict) -> bool:
    """A file filed under another base's folder moves to its base's (row["newFolder"])."""
    return bool(row.get("newFolder")) and _norm(row["newFolder"]) != _norm(row.get("folder") or "")


def _is_rename(row: dict) -> bool:
    """A ``change`` row that gives its files another name or another folder."""
    old, new = str(row.get("oldStem") or ""), str(row.get("newStem") or "")
    return row.get("status") == "change" and bool(old and new) and (old != new or _moves_folder(row))


def _rename_steps(row: dict, files: list[Path]) -> list[dict]:
    """The renames of one row's files, its own first. ValueError when a new name is not a safe file name."""
    key = row.get("key")
    folder = Path(row["newFolder"] if _moves_folder(row) else row["folder"])
    steps = []
    for path in _ordered(files, _norm(key)):
        suffix = path.name[len(str(row["oldStem"])):]
        target = target_path(folder, str(row["newStem"]), suffix)
        if str(target) != str(path):
            steps.append({"kind": "rename", "from": str(path), "to": str(target), "entry": key, "suffix": suffix})
    return steps


def _same_stem(row: dict, other: dict) -> bool:
    """Both rows' files are in one folder under one stem."""
    return _norm(row.get("folder")) == _norm(other.get("folder")) and path_key(
        str(row.get("oldStem") or "")
    ) == path_key(str(other.get("oldStem") or ""))


def _copy_removal_steps(row: dict, files: list[Path], survivor: Optional[dict], renamed: set) -> list[dict]:
    """The removals of an extra copy; none when its file is one the survivor's rename takes along (same stem).

    A trash step's "to" is the survivor's file, checked before removal. Without
    one the removal is planned anyway, so apply reports it as refused instead of
    dropping it.
    """
    key = row.get("key")
    shares_stem = survivor is not None and _same_stem(survivor, row)
    files = removable_copy_files(files, str(row.get("oldStem") or ""), key, "", shares_stem=shares_stem)
    keep = _own_file(survivor) if survivor is not None and survivor is not row else ""
    if keep:
        protected = renamed | {_norm(keep)}
        files = [path for path in files if _norm(path) not in protected]
    else:
        files = files[:1]
    return [{"kind": "trash", "from": str(path), "to": keep, "entry": key} for path in files]


def plan(
    rows: list[dict], selected_keys: set[str], remove_duplicate_keys: set[str], delete_keys: Any = frozenset()
) -> tuple[list[dict], list[dict]]:
    """Rename steps for selected ``change`` rows, trash steps for chosen duplicates, and the skips.

    Trash steps come first so a survivor can take over a removed copy's name.
    ``delete_keys`` are entries the user deletes outright: their file and its
    sidecars go to the Recycle Bin (steps marked ``delete``), with no kept copy
    to check against, and they are not renamed.
    An entry whose own file is gone, or is not the file the dry run saw, gets no
    steps: it is reported in the skips (``{"entry", "path", "reason"}``) instead.
    """
    cache: dict[str, dict[str, list[Path]]] = {}
    skipped: list[dict] = []

    def skip(row: dict, reason: str) -> None:
        skipped.append({"entry": row.get("key"), "path": _own_file(row), "reason": reason})

    def checked_siblings(row: dict) -> Optional[list[Path]]:
        """The row's files, or None (and a skip) when its own file is not the one the dry run saw."""
        folder = str(row.get("folder") or "")
        if folder not in cache:
            cache[folder] = assign_siblings(Path(folder))
        files = cache[folder].get(path_key(str(row.get("oldStem") or "")), [])
        own = _own_file(row)
        there = any(_norm(path) == _norm(own) for path in files)
        problem = _identity_problem(row, own) if there else OWN_FILE_GONE
        if problem is not None:
            skip(row, problem)
            return None
        return files

    renames: list[dict] = []
    change_keys = set()
    for row in rows:
        key = row.get("key")
        if key in delete_keys or key not in selected_keys or not _is_rename(row):
            continue  # a deleted file is not renamed as well
        change_keys.add(key)
        # The panel refuses these rows; any other caller must not move a file out of its folder.
        problem = _new_stem_problem(row)
        if problem is not None:
            skip(row, problem)
            continue
        files = checked_siblings(row)
        if files is None:
            continue
        try:
            renames.extend(_rename_steps(row, files))
        except ValueError:
            skip(row, UNSAFE_NEW_NAME)
    for key in sorted(k for k in selected_keys if k not in change_keys and k not in delete_keys):
        skipped.append({"entry": key, "path": key, "reason": NOT_A_RENAME})

    renamed = {_norm(step["from"]) for step in renames}
    rows_by_key = {row.get("key"): row for row in rows}
    trashes: list[dict] = []
    for row in rows:
        key = row.get("key")
        deleted = key in delete_keys
        if not deleted and (row.get("status") != "duplicate" or key not in remove_duplicate_keys):
            continue
        files = checked_siblings(row)
        if files is None:
            continue
        if deleted:
            for path in removable_copy_files(files, str(row.get("oldStem") or ""), key, "", shares_stem=False):
                trashes.append({"kind": "trash", "from": str(path), "to": "", "entry": key, "delete": True})
            continue
        removals = _copy_removal_steps(row, files, rows_by_key.get(row.get("survivorKey")), renamed)
        if not removals:
            skip(row, SHARES_SURVIVOR_NAME)
        trashes.extend(removals)
    return trashes + renames, skipped


# --- moving files -----------------------------------------------------------


def send_to_trash(path: str) -> None:
    """Move a file to the Recycle Bin; imported lazily so a missing package only breaks this."""
    try:
        from send2trash import send2trash
    except ImportError as exc:
        raise OSError(f"the send2trash package is not installed ({exc})") from exc
    send2trash(path)


def _same_name(a: Path, b: Path) -> bool:
    """The same path apart from letter case: one file on a case-insensitive volume, maybe two elsewhere.

    Case-insensitive on every platform, unlike ``_norm``: it picks the careful way
    to rename (through a temporary name, never onto a name that is there), right
    on both kinds of volume. A Linux mount of an NTFS drive is the case that needs it.
    """
    return os.path.normpath(str(a)).lower() == os.path.normpath(str(b)).lower()


def _taken(src: Path, dst: Path) -> bool:
    """``dst`` is on disk and is not ``src``'s own file under another spelling.

    The disk answers, not ``_norm``: two spellings are one file exactly when the
    volume says so, whatever the platform.
    """
    if not os.path.lexists(dst):
        return False
    if not _same_name(src, dst):
        return True
    try:
        return not os.path.samefile(src, dst)
    except OSError:
        return False  # ``src`` is gone: nothing of its own to tell apart


def _guess_suffix(name: str) -> str:
    lower = name.lower()
    for suffix in _KNOWN_SUFFIXES:
        if lower.endswith(suffix) and len(lower) > len(suffix):
            return name[-len(suffix):]
    return os.path.splitext(name)[1]


def _tmp_path(dst: Path, suffix: Optional[str], run_id: str) -> Path:
    if suffix is None or not dst.name.endswith(suffix) or len(suffix) >= len(dst.name):
        suffix = _guess_suffix(dst.name)
    stem = dst.name[: len(dst.name) - len(suffix)]
    return dst.parent / (stem + TMP_MARKER + run_id[:8] + suffix)


def _find_tmp(step: dict, run_id: str) -> Optional[Path]:
    """A rename step's file under this run's temporary name, or None."""
    src, dst = Path(step["from"]), Path(step["to"])
    if step.get("suffix") is not None:
        # The names _move and _park give; a case-only undo starts from the old spelling.
        for path in (dst, src) if _same_name(src, dst) else (dst,):
            tmp = _tmp_path(path, step["suffix"], run_id)
            if os.path.lexists(tmp):
                return tmp
        return None
    # Journals from before "suffix": found by listing the folder.
    marker = path_key(TMP_MARKER + run_id[:8])
    try:
        names = os.listdir(dst.parent)
    except OSError:
        return None
    for name in names:
        key = path_key(name)
        if marker in key and key.replace(marker, "", 1) == path_key(dst.name):
            return dst.parent / name
    return None


def _actual_name(path: Path) -> Optional[str]:
    """The on-disk spelling of ``path``'s name (case-insensitive match), or None."""
    try:
        names = os.listdir(path.parent)
    except OSError:
        return None
    if path.name in names:
        return path.name
    lower = path.name.lower()
    for name in names:
        if name.lower() == lower:
            return name
    return None


def _exists_as(path: Path) -> bool:
    """``path`` exists under exactly this spelling."""
    return _actual_name(path) == path.name


def _target_exists_error(path: Path) -> FileExistsError:
    return FileExistsError(errno.EEXIST, TARGET_EXISTS, str(path))


def _rename_new(src: Path, dst: Path) -> None:
    """Rename onto a name that must be free, making its folder first when that is missing.

    ``os.rename`` refuses an existing target on Windows; the check covers POSIX,
    where it would overwrite. The folder is made just before the first file goes
    in, so a run, its undo and its recovery all land in a folder that is gone.
    """
    if os.path.lexists(dst):
        raise _target_exists_error(dst)
    folder = Path(dst).parent
    if not os.path.isdir(folder):
        folder.mkdir(parents=True, exist_ok=True)
    os.rename(src, dst)


def _move(src: Path, dst: Path, suffix: Optional[str], run_id: str) -> None:
    """Rename one file; never overwrites; a case-only rename goes through a temporary name."""
    if str(src) == str(dst):
        return
    if not _same_name(src, dst):
        _rename_new(src, dst)
        return
    tmp = _tmp_path(dst, suffix, run_id)
    _rename_new(src, tmp)
    try:
        # Fails on a distinct same-named file (case-sensitive filesystems) too.
        _rename_new(tmp, dst)
    except OSError:
        try:
            _rename_new(tmp, src)
        except OSError:
            pass  # Left under the temporary name; the journal is kept so recovery finds it.
        raise


def _reason(exc: BaseException) -> str:
    if isinstance(exc, FileExistsError):
        return TARGET_EXISTS
    if isinstance(exc, PermissionError):
        return f"file is in use or not permitted ({exc})"
    return f"could not rename ({exc})"


def _stranded(steps: list[dict], run_id: str) -> list[Path]:
    """Files of these steps still under a temporary name."""
    found = []
    for step in steps:
        if step.get("kind") == "rename":
            tmp = _find_tmp(step, run_id)
            if tmp is not None:
                found.append(tmp)
    return found


def _undo_move(step: dict, run_id: str) -> bool:
    """Put one rename step's file back under its old name. True when something moved.

    Safe on steps that never ran or were already undone. Raises OSError on failure.
    """
    src, dst = Path(step["from"]), Path(step["to"])
    tmp = _find_tmp(step, run_id)
    if tmp is not None:
        _rename_new(tmp, src)
        return True
    if _same_name(src, dst):
        # Both spellings there as two files (a case-sensitive volume): this rename never ran.
        if src.name != dst.name and _exists_as(dst) and not _taken(dst, src):
            _move(dst, src, step.get("suffix"), run_id)
            return True
        return False
    if os.path.lexists(dst) and not os.path.lexists(src):
        _move(dst, src, step.get("suffix"), run_id)
        return True
    return False


def _old_name_taken(step: dict, run_id: str) -> bool:
    """A renamed file (``applied``) that cannot go back: another file holds its old name."""
    src, dst = Path(step["from"]), Path(step["to"])
    return bool(
        step.get("applied")
        and _find_tmp(step, run_id) is None
        and os.path.lexists(dst)
        # A case-only rename's old name is taken only by a second file (a case-sensitive volume).
        and _taken(dst, src)
    )


def _undo_entry(
    steps: list[dict], run_id: str, blocked: Optional[list[dict]] = None
) -> tuple[list[dict], list[dict]]:
    """Undo an entry's rename steps in reverse. (the steps whose file was put back, problems).

    With ``blocked``, a renamed file whose old name is taken is collected there
    instead of left as is.
    """
    moved: list[dict] = []
    problems: list[dict] = []
    for step in reversed(steps):
        if step.get("kind") == "trash":
            if _in_recycle_bin(step):
                problems.append({"entry": step.get("entry"), "path": step.get("from"), "reason": IN_RECYCLE_BIN})
            continue
        if blocked is not None and _old_name_taken(step, run_id):
            blocked.append(step)
            continue
        try:
            if _undo_move(step, run_id):
                moved.append(step)
        except OSError as exc:
            problems.append({"entry": step.get("entry"), "path": step.get("to"), "reason": f"could not undo: {_reason(exc)}"})
    return moved, problems


def _in_recycle_bin(step: dict) -> bool:
    """A removal step whose file went to the Recycle Bin.

    A removal given up (its kept copy differs, the Recycle Bin refused) is done
    too, with its file still in place: nothing to restore. A step done without
    ``applied`` whose file is gone (the Recycle Bin took it and then failed, or a
    journal from before ``applied``) counts as removed.
    """
    if not step.get("done"):
        return False
    return bool(step.get("applied")) or not os.path.lexists(step.get("from") or "")


def _group(steps: list[dict]) -> list[tuple[Any, list[int]]]:
    groups: dict[Any, list[int]] = {}
    for index, step in enumerate(steps):
        groups.setdefault(step.get("entry"), []).append(index)
    return list(groups.items())


def _with_problems(reason: str, problems: list[dict]) -> str:
    if problems:
        reason += "; " + "; ".join(f"{p['path']}: {p['reason']}" for p in problems)
    return reason


# --- folders ----------------------------------------------------------------


def remove_emptied_folders(folders: Iterable[Path], keep: Iterable[Path]) -> list[Path]:
    """Remove each folder that holds nothing but empty folders: those bottom-up, then it.

    Returns what went, in the order it went. A folder holding anything else (a
    file, a link, a folder with a file in it) stays whole, its empty folders
    included. A folder in ``keep`` (the model roots) or above one never goes, nor
    does a link or junction, nor anything it points at.
    """
    kept = [_norm(path) for path in keep]

    def protected(path: Path) -> bool:
        key = _norm(path)
        below = key if key.endswith(os.sep) else key + os.sep
        return any(root == key or root.startswith(below) for root in kept)

    removed: list[Path] = []
    seen: set = set()
    for folder in folders:
        folder = Path(folder)
        if _norm(folder) in seen:
            continue
        seen.add(_norm(folder))
        tree = _empty_tree(folder, protected)
        for path in tree or ():
            try:
                os.rmdir(path)
            except OSError:
                break  # in use, or something arrived meanwhile: the rest stays
            removed.append(path)
    return removed


def _empty_tree(folder: Path, protected: Callable[[Path], bool]) -> Optional[list[Path]]:
    """``folder`` and every folder in it, deepest first, when nothing else is in them; else None."""
    if protected(folder) or not _plain_folder(folder):
        return None
    children: list[Path] = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                child = Path(entry.path)
                if protected(child) or not _plain_folder(child):
                    return None  # a file (usually the first entry), a link, a root
                children.append(child)
    except OSError:
        return None
    tree: list[Path] = []
    for child in children:
        below = _empty_tree(child, protected)
        if below is None:
            return None
        tree.extend(below)
    tree.append(folder)
    return tree


def _plain_folder(path: Path) -> bool:
    """A folder itself, not a link or junction to one somewhere else."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _moved_folders(steps: Iterable[dict], side: str) -> list[Path]:
    """The ``side`` ("from" or "to") folders of the rename steps that move a file to another folder."""
    found: dict[str, Path] = {}
    for step in steps:
        if step.get("kind") != "rename":
            continue
        source, target = Path(step["from"]).parent, Path(step["to"]).parent
        if _norm(source) != _norm(target):
            folder = source if side == "from" else target
            found.setdefault(_norm(folder), folder)
    return list(found.values())


def _missing(folders: Iterable[Path]) -> list[Path]:
    """The folders not on disk: any a run makes and then leaves empty goes again at its end."""
    return [folder for folder in folders if not os.path.isdir(folder)]


# --- applying ---------------------------------------------------------------


@dataclass(frozen=True)
class _Run:
    """What the entries of one run, or of its recovery, share."""

    run_id: str
    steps: list[dict]
    journal: RenameJournal
    record: Callable[..., None]  # ``_recorder``'s
    trash: Callable[[str], Any]

    def of(self, indices: Iterable[int]) -> list[dict]:
        return [self.steps[index] for index in indices]


def apply_steps(
    steps: list[dict],
    journal: RenameJournal,
    *,
    trash: Callable[[str], Any] = send_to_trash,
    progress: Optional[Callable[[int, int, str], Any]] = None,
    control: Any = None,
    log: Optional[RenameLog] = None,
    dry_run_job_id: str = "",
    roots: Iterable[Path] = (),
) -> dict:
    """Run planned steps entry by entry. ``{"done": [entry…], "skipped": [{"entry", "path", "reason"}]}``.

    A folder an entry's files left goes once only empty folders are left in it;
    a folder made for files that then could not move goes at the end. ``roots``
    (the model roots) never go.
    """
    keep = list(roots)
    if journal.pending() is not None:
        raise RuntimeError("An earlier rename run did not finish; finish or undo it first.")
    steps, parked, skipped = _runnable_steps(steps)
    made = _missing(_moved_folders(steps, "to"))
    # Journaled: undo removes only a folder the run made, never one the user had.
    made_keys = {_norm(folder) for folder in made}
    for step in steps:
        if step.get("kind") == "rename" and _norm(Path(step["to"]).parent) in made_keys:
            step["madeFolder"] = True
    run_id = journal.begin(steps, dry_run_job_id)
    run = _Run(run_id, steps, journal, _recorder(log, run_id, dry_run_job_id), trash)
    groups = _group(steps)
    indices_of = dict(groups)
    # A swap's parked entry moves to temporary names just before the first entry that takes one of its names.
    park_owner = {_norm(step["from"]): entry for entry in parked for step in run.of(indices_of[entry])}
    parked_now: set = set()
    done: list = []
    still_open: list[int] = []
    for position, (entry, indices) in enumerate(groups):
        if control is not None:
            control.wait_if_paused()
            # A parked entry is always finished first: its files are under temporary names.
            if control.is_cancelled() and not parked_now:
                break
        for step in run.of(indices):
            # A removal's "to" is the file it keeps, not a name it takes.
            owner = park_owner.get(_norm(step["to"])) if step.get("kind") == "rename" else None
            if owner is not None and owner != entry:
                if _park(run.of(indices_of[owner]), run_id):
                    parked_now.add(owner)
                park_owner = {source: other for source, other in park_owner.items() if other != owner}
        problem = _apply_entry(run, indices, control, parked=entry in parked_now)
        parked_now.discard(entry)
        if problem is None:
            done.append(entry)
            # Journaled as moved: should the run stop here, undo makes the folder again.
            remove_emptied_folders(_moved_folders(run.of(indices), "from"), keep)
        else:
            still_open.extend(problem.pop("openSteps", []))
            skipped.append(problem)
        if progress is not None:
            progress(position + 1, len(groups), f"Renamed {position + 1} of {len(groups)}")
    remove_emptied_folders(made, keep)
    if still_open:
        # Only the stuck files stay journaled: recovery must not touch finished entries.
        journal.keep_only(still_open)
    else:
        journal.clear()
    return {"done": done, "skipped": skipped}


def _runnable_steps(steps: list[dict]) -> tuple[list[dict], set, list[dict]]:
    """Copies of the steps in the order they run, the entries parked to break a swap,
    and the problems of the entries that cannot run.

    Entries blocked from the start stay out of the journal: recovery must never
    take a file that sits at a skipped entry's target for one of ours.
    """
    leaving = _leaving(steps)
    removals: list[dict] = []
    renames: list[tuple[Any, list[dict]]] = []
    skipped: list[dict] = []
    for entry, indices in _group(steps):
        entry_steps = [dict(steps[index]) for index in indices]
        # A removal whose survivor is gone (or is itself being removed) never starts.
        problem = _survivor_problem(entry_steps, leaving)
        if problem is not None:
            skipped.append(problem)
        elif entry_steps[0].get("kind") == "trash":
            removals.extend(entry_steps)
        else:
            renames.append((entry, entry_steps))
    # Names a removed duplicate frees in this run; a survivor may plan to take one.
    freed = {_norm(step["from"]) for step in removals}
    ordered, parked, problems = _rename_order(renames, freed)
    # Removals run first so the names they free are free when a survivor is renamed.
    return removals + [step for _entry, entry_steps in ordered for step in entry_steps], parked, skipped + problems


def _recorder(log: Optional[RenameLog], run_id: str, dry_run_job_id: str) -> Callable[..., None]:
    """Appends completed steps to the rename log; does nothing without one.

    A log that cannot be written is reported once per run, not once per entry.
    """
    warned = False

    def record(steps: list[dict], kind: Optional[str] = None) -> None:
        nonlocal warned
        if log is None or not steps:
            return
        warning = log.append(run_id, dry_run_job_id, steps, kind)
        if warning and not warned:
            warned = True
            print(warning)

    return record


def _sources(entry_steps: list[dict]) -> set:
    return {_norm(step["from"]) for step in entry_steps if step.get("kind") == "rename"}


def _targets(entry_steps: list[dict]) -> set:
    return {_norm(step["to"]) for step in entry_steps if step.get("kind") == "rename"}


def _held_by(entry_steps: list[dict], free: set) -> set:
    """The entry's targets that are taken: on disk, not freed, and not its own file under another case."""
    return {
        _norm(step["to"])
        for step in entry_steps
        if step.get("kind") == "rename"
        and _taken(Path(step["from"]), Path(step["to"]))
        and _norm(step["to"]) not in free
    }


def _swap_entry(waiting: dict, free: set, banned: set) -> Any:
    """A waiting entry to park under temporary names, or None.

    It is held back only by names other waiting entries give up, and it holds
    one of them back: a swap (A takes B's name, B takes A's), or a ring of them.
    """
    sources = {entry: _sources(entry_steps) for entry, entry_steps in waiting.items()}
    for entry, entry_steps in waiting.items():
        if entry in banned or any(
            not os.path.lexists(step["from"]) for step in entry_steps if step.get("kind") == "rename"
        ):
            continue
        others = set().union(*(names for other, names in sources.items() if other != entry))
        held = _held_by(entry_steps, free)
        if not held or not held <= others:
            continue
        if any(_held_by(waiting[other], free) & sources[entry] for other in waiting if other != entry):
            return entry
    return None


def _rename_order(entries: list[tuple[Any, list[dict]]], freed: set) -> tuple[list, set, list[dict]]:
    """The rename entries in the order they can run, the entries parked to break a swap,
    and the problems of the entries that cannot run.

    An entry whose target is the current name of another entry's file runs after
    that entry. In a swap one entry first moves to temporary names, so the others
    can take its names, and finishes after them. ``freed`` holds the names the
    run's removals free.
    """
    steps_of = dict(entries)
    runnable, parked, free = _runnable_entries(steps_of, freed)
    problems = [
        problem for entry, entry_steps in entries
        if entry not in runnable and (problem := _blocked(entry_steps, free)) is not None
    ]
    # Who gives up each name now, among the entries that run (a parked entry gives its up when parked).
    giver = {source: entry for entry in runnable - parked for source in _sources(steps_of[entry])}
    order: list = []
    seen: set = set()

    def visit(entry: Any) -> None:
        if entry in seen:
            return
        seen.add(entry)
        for step in steps_of[entry]:
            before = giver.get(_norm(step.get("to") or "")) if step.get("kind") == "rename" else None
            if before is not None and before != entry:
                visit(before)
        order.append(entry)
        # A parked entry whose name this one takes finishes right after it.
        taken = _targets(steps_of[entry])
        for other in sorted(parked, key=str):
            if other not in seen and _sources(steps_of[other]) & taken:
                visit(other)

    for entry, _entry_steps in entries:
        if entry in runnable:
            visit(entry)
    return [(entry, steps_of[entry]) for entry in order], parked, problems


def _runnable_entries(steps_of: dict[Any, list[dict]], freed: set) -> tuple[set, set, set]:
    """The entries that can run, those of them parked to break a swap, and the names free once all have run."""
    banned: set = set()
    while True:
        free = set(freed)
        waiting = dict(steps_of)
        parked: set = set()
        while waiting:
            ready = [entry for entry, entry_steps in waiting.items() if _blocked(entry_steps, free) is None]
            for entry in ready:
                free |= _sources(waiting.pop(entry))
            if ready:
                continue
            swap = _swap_entry(waiting, free, banned | parked)
            if swap is None:
                break
            parked.add(swap)
            free |= _sources(waiting[swap])
        stuck = parked & set(waiting)
        if not stuck:
            return set(steps_of) - set(waiting), parked, free
        banned |= stuck  # a parked entry that still cannot run frees nothing


def _park(entry_steps: list[dict], run_id: str) -> bool:
    """Move an entry's files to temporary names, freeing its names for a swap. False (nothing moved) on failure."""
    moved: list[tuple[Path, Path]] = []
    for step in entry_steps:
        if step.get("kind") != "rename":
            continue
        src = Path(step["from"])
        tmp = _tmp_path(Path(step["to"]), step.get("suffix"), run_id)
        try:
            _rename_new(src, tmp)
        except OSError:
            for done_src, done_tmp in reversed(moved):
                try:
                    _rename_new(done_tmp, done_src)
                except OSError:
                    pass  # left under the temporary name; its turn or recovery finishes it
            return False
        moved.append((src, tmp))
    return True


def _place(path: Any) -> str:
    """Where a file itself is, links in its folder followed; a file that is a link stays the link."""
    folder, name = os.path.split(os.path.abspath(str(path)))
    return _norm(os.path.join(os.path.realpath(folder), name))


def _leaving(steps: Iterable[dict]) -> set:
    """The files the run's removals take, as ``_place``."""
    return {_place(step["from"]) for step in steps if step.get("kind") == "trash"}


def _survivor_problem(entry_steps: list[dict], leaving: set) -> Optional[dict]:
    """A removal needs the survivor's own file on disk, and neither it nor what it links to among the files removed.

    A survivor that is this entry's own file under another path is ``_copy_problem``'s to refuse.
    """
    first = entry_steps[0]
    if first.get("kind") != "trash" or first.get("delete"):
        return None  # a deletion keeps no copy
    keep = first.get("to")
    others = leaving - _leaving(entry_steps)
    if (
        not keep
        or not os.path.exists(keep)
        or _norm(keep) in {_norm(step["from"]) for step in entry_steps}
        or _place(keep) in others
        or _norm(os.path.realpath(keep)) in others
    ):
        return {"entry": first.get("entry"), "path": str(keep or ""), "reason": SURVIVOR_GONE}
    return None


def _one_file(src: Path, keep: Path) -> bool:
    """Two paths to one file: a link, a linked folder, a drive mounted twice. Two hard links are two copies."""
    if _norm(os.path.realpath(src)) == _norm(os.path.realpath(keep)):
        return True
    a, b = os.stat(src), os.stat(keep)
    return bool(a.st_ino) and os.path.samestat(a, b) and a.st_nlink < 2


def _blocked(entry_steps: list[dict], freed: Optional[set] = None, run_id: str = "") -> Optional[dict]:
    """Why an entry's renames cannot start, or None. Targets in ``freed`` count as free.

    With ``run_id``, a file parked under this run's temporary name counts as there.
    """
    for step in entry_steps:
        if step.get("kind") != "rename":
            continue
        src, dst = Path(step["from"]), Path(step["to"])
        if not os.path.lexists(src) and not (run_id and _find_tmp(step, run_id) is not None):
            return {"entry": step.get("entry"), "path": str(src), "reason": SOURCE_MISSING}
        if _taken(src, dst) and _norm(dst) not in (freed or ()):
            return {"entry": step.get("entry"), "path": str(dst), "reason": TARGET_EXISTS}
    return None


def _copy_problem(entry_steps: list[dict], should_stop: Optional[Callable[[], bool]] = None) -> Optional[dict]:
    """A copy with weights goes only when it is byte-identical to the survivor's file.

    The Recycle Bin can delete a file outright (over its quota, a drive without
    one), so the kept copy must really be the same model, and a file of its own.
    Sidecars need no comparing.
    """
    for step in entry_steps:
        if step.get("kind") != "trash" or step.get("done") or step.get("delete"):
            continue
        src, keep = Path(step["from"]), Path(step.get("to") or "")
        if not os.path.lexists(src):
            continue

        def problem(reason: str) -> dict:
            return {"entry": step.get("entry"), "path": str(src), "reason": reason}

        try:
            if _one_file(src, keep):
                if os.path.islink(src) and not os.path.islink(keep):
                    continue  # only the link goes
                return problem(SAME_FILE)
            if not _is_weights(src.name):
                continue
            if os.path.getsize(src) != os.path.getsize(keep):
                return problem(COPY_DIFFERS)
            if sha256_file(src, should_stop=should_stop) != sha256_file(keep, should_stop=should_stop):
                return problem(COPY_DIFFERS)
        except HashingCancelled:
            return problem(COMPARE_STOPPED)
        except OSError as exc:
            return problem(f"{COMPARE_FAILED} with the copy that is kept ({exc}); not removed")
    return None


def _trash_file(trash: Callable[[str], Any], path: str) -> Optional[str]:
    """Send one file to the Recycle Bin. Why it did not go, or None."""
    try:
        trash(path)
    except OSError as exc:
        return f"could not move to the Recycle Bin ({exc})"
    # send2trash can return while a file ComfyUI has loaded stays: its sidecars stay too.
    return STILL_THERE if os.path.lexists(path) else None


def _apply_entry(run: _Run, indices: list[int], control: Any, parked: bool) -> Optional[dict]:
    """Run one entry. None once it went through, else its problem (``_give_up``)."""
    if run.steps[indices[0]].get("kind") == "trash":
        return _apply_removals(run, indices, control)
    return _apply_renames(run, indices, parked)


def _apply_removals(run: _Run, indices: list[int], control: Any) -> Optional[dict]:
    entry_steps = run.of(indices)
    problem = _survivor_problem(entry_steps, _leaving(entry_steps))
    if problem is None:
        problem = _copy_problem(entry_steps, control.is_cancelled if control is not None else None)
    if problem is not None:
        return _give_up(run, indices, problem["path"], problem["reason"])
    binned: list[int] = []
    for index in indices:
        path = run.steps[index]["from"]
        if not os.path.lexists(path):
            continue
        reason = _trash_file(run.trash, path)
        if reason is not None:
            problem = _give_up(run, indices, path, reason, binned)
            run.record(run.of(binned))  # those are in the Recycle Bin all the same
            return problem
        binned.append(index)
    run.journal.mark_done_many(indices, applied_to=binned)
    run.record(run.of(binned))
    return None


def _apply_renames(run: _Run, indices: list[int], parked: bool) -> Optional[dict]:
    # Checked again with nothing counted as freed: an earlier entry may have taken
    # a target, or a duplicate's removal may have failed.
    problem = _blocked(run.of(indices), run_id=run.run_id if parked else "")
    if problem is not None:
        reason = problem["reason"]
        if parked:
            # Back from the temporary names, where its old names are still free.
            _moved, problems = _undo_entry(run.of(indices), run.run_id)
            reason = _with_problems(reason, problems)
        return _give_up(run, indices, problem["path"], reason)

    finished: list[int] = []  # indices of the steps under their new names
    for index in indices:
        step = run.steps[index]
        try:
            if parked:
                _finish_move(step, run.run_id)  # from its temporary name
            else:
                _move(Path(step["from"]), Path(step["to"]), step.get("suffix"), run.run_id)
        except OSError as exc:
            if parked:
                # Its old names may be taken by now: what is left stays under the
                # temporary names, open for recovery.
                return _give_up(run, indices, step["to"], _reason(exc), finished)
            moved, problems = _undo_entry(run.of(finished), run.run_id)
            back = {id(step) for step in moved}
            stuck = [i for i in finished if id(run.steps[i]) not in back]
            reason = _with_problems(_reason(exc), problems)
            return _give_up(run, indices, step["from"], reason, stuck, half_moved=bool(stuck))
        finished.append(index)
    run.journal.mark_done_many(indices, applied=True)
    run.record(run.of(indices))
    return None


def _give_up(
    run: _Run, indices: list[int], path: Any, reason: str, went_through: Iterable[int] = (), half_moved: bool = False
) -> dict:
    """Journal an entry that did not go through, and return its problem.

    Its steps are settled (not to be run by "finish"), unless one of its files is
    not back under its old name (``half_moved``, or stranded under a temporary
    one): then all its renames stay open (``openSteps``), so recovery keeps them
    together. ``went_through``: removals that did reach the Recycle Bin and files
    under their new names, for undo.
    """
    problem = {"entry": run.steps[indices[0]].get("entry"), "path": str(path), "reason": reason}
    stranded = _stranded(run.of(indices), run.run_id)
    if stranded:
        problem["reason"] += "; left under the temporary name " + ", ".join(str(p) for p in stranded)
    if stranded or half_moved:
        run.journal.mark_done_many([], applied_to=went_through)
        problem["openSteps"] = indices
    else:
        run.journal.mark_done_many(indices, applied_to=went_through)
    return problem


# --- recovery ---------------------------------------------------------------


def recover(
    journal: RenameJournal,
    action: str,
    *,
    trash: Callable[[str], Any] = send_to_trash,
    log: Optional[RenameLog] = None,
    roots: Iterable[Path] = (),
) -> dict:
    """Finish or undo an interrupted run, then clear the journal.

    The journal keeps the steps of every entry that could not be finished or
    undone (a locked file), and any file still under a temporary name, so the
    same action can be tried again. A folder the files moved out of goes once
    only empty folders are left in it, as does a folder made for files that then
    could not move; ``roots`` (the model roots) never go. Undo removes a new folder
    only when the journal marks it as made by the run (``madeFolder``).
    """
    if action not in ("finish", "undo"):
        raise ValueError(f"unknown recovery action {action!r}")
    data = journal.pending()
    if data is None:
        journal.clear()
        return {"done": [], "skipped": []}
    run_id = data["runId"]
    steps = data["steps"]
    run = _Run(run_id, steps, journal, _recorder(log, run_id, str(data.get("dryRunJobId") or "")), trash)
    _settle_places(run)
    # The folders a recovery may have to make: the old ones for undo, the new ones for finish.
    made = _missing(_moved_folders(steps, "from" if action == "undo" else "to"))
    put_back: set = set()
    if action == "undo":
        done, skipped, retry, put_back = _undo_run(run)
        # Of the folders the files went back out of, only those the run made; one the user had stays.
        left = _moved_folders([step for step in run.of(sorted(put_back)) if step.get("madeFolder")], "to")
    else:
        done, skipped, retry, finished = _finish_run(run)
        left = _moved_folders(finished, "from")
    # Also a folder the run made and left empty, should it have stopped before the first move.
    run_made = _moved_folders([step for step in steps if step.get("madeFolder")], "to")
    remove_emptied_folders(left + made + run_made, list(roots))
    stranded = {
        index: str(tmp)
        for index, step in enumerate(steps)
        if step.get("kind") == "rename" and (tmp := _find_tmp(step, run_id)) is not None
    }
    if stranded:
        paths = list(stranded.values())
        skipped.append(
            {"entry": None, "path": paths[0], "reason": "still under a temporary name: " + ", ".join(paths)}
        )
        retry.update(stranded)
    if retry:
        journal.keep_only(sorted(retry), put_back)
    else:
        journal.clear()
    return {"done": done, "skipped": skipped}


def _settle_places(run: _Run) -> None:
    """Mark where each rename's file really is, before a recovery moves anything.

    The run may have stopped between a move and its mark. When only one of a
    step's two names is there, the disk answers. In a swap both are, each entry's
    old name holding the other's file. Then the marks answer, the newest first:
    only the entry the run stopped in can have moved without one.
    """
    steps = run.steps
    moved: dict[int, bool] = {}  # step -> its file is under its new name
    surety: dict[int, tuple] = {}
    back: list[int] = []
    for index, step in enumerate(steps):
        applied = bool(step.get("applied"))
        if step.get("kind") != "rename" or _same_name(Path(step["from"]), Path(step["to"])):
            continue
        if _find_tmp(step, run.run_id) is not None:
            if applied:
                back.append(index)  # an undo that stopped halfway: not finished any more
            continue
        old, new = os.path.lexists(step["from"]), os.path.lexists(step["to"])
        if step.get("done") and not applied or not (old or new):
            continue  # given up and put back, or gone
        moved[index] = applied if old and new else new
        surety[index] = (not (old and new), step.get("mark", 0), applied)
    holder: set = set()
    for index in sorted(moved, key=surety.__getitem__, reverse=True):
        names = _norm(steps[index]["from"]), _norm(steps[index]["to"])
        if names[moved[index]] in holder:
            moved[index] = not moved[index]
        holder.add(names[moved[index]])
    arrived = [index for index, new in moved.items() if new and not steps[index].get("applied")]
    back += [index for index, new in moved.items() if not new and steps[index].get("applied")]
    run.journal.mark_done_many([], applied_to=arrived, back=back)
    for step in run.of(arrived):
        step["applied"] = True
    for step in run.of(back):
        step.pop("applied")
        step["done"] = False


def _finish_run(run: _Run) -> tuple[list, list[dict], set, list[dict]]:
    """Finish every entry left open, in the run's order.

    (finished entries, problems, steps to keep, the steps of every entry that is through).
    """
    steps, run_id = run.steps, run.run_id
    leaving = _leaving(steps)
    groups = _group(steps)
    pending = [(entry, indices) for entry, indices in groups if not all(step.get("done") for step in run.of(indices))]
    problems: dict = {}  # entry -> its problem, or None once it is through
    done: list = []

    def finish(entries: list[tuple[Any, list[int]]]) -> None:
        for entry, indices in entries:
            problems[entry] = _finish_entry(run, indices, leaving)
            if problems[entry] is None:
                done.append(entry)

    finish(pending)
    waiting = _swap_left(run, [(entry, indices) for entry, indices in pending if problems[entry] is not None])
    # All of them under temporary names first: then every name they take is free.
    if waiting and _park([step for _entry, indices in waiting for step in _in_place(run.of(indices), run_id)], run_id):
        finish(waiting)
    skipped: list[dict] = []
    retry: set = set()
    through: list[dict] = []
    for entry, indices in groups:
        problem = problems.get(entry)
        if problem is not None:
            skipped.append(problem)
            # A removal already done stays out: it cannot be redone or undone.
            retry.update(index for index in indices if steps[index].get("kind") == "rename" or not steps[index].get("done"))
        elif entry in problems:
            through.extend(run.of(indices))
        else:
            through.extend(step for step in run.of(indices) if step.get("applied"))  # moved before the interruption
    return done, skipped, retry, through


def _in_place(entry_steps: list[dict], run_id: str) -> list[dict]:
    """The steps whose file is still under its old name."""
    return [step for step in entry_steps if not step.get("applied") and _find_tmp(step, run_id) is None]


def _swap_left(run: _Run, entries: list[tuple[Any, list[int]]]) -> list[tuple[Any, list[int]]]:
    """Of the entries that could not finish, those held back only by each other: a swap not begun, or begun in part."""
    waiting = [
        (entry, indices) for entry, indices in entries if all(step.get("kind") == "rename" for step in run.of(indices))
    ]
    while True:
        giver = {
            _norm(step["from"]): entry
            for entry, indices in waiting
            for step in _in_place(run.of(indices), run.run_id)
            if os.path.lexists(step["from"])
        }
        left = []
        needed: set = set()
        for entry, indices in waiting:
            open_steps = [step for step in run.of(indices) if not step.get("applied")]
            held = {_norm(step["to"]) for step in open_steps if _taken(Path(step["from"]), Path(step["to"]))}
            there = all(_norm(step["from"]) in giver or _find_tmp(step, run.run_id) is not None for step in open_steps)
            if there and held <= set(giver):
                left.append((entry, indices))
                needed |= {giver[name] for name in held} | ({entry} if held else set())
        if len(left) == len(waiting):
            # The others are held back by something else (a file in use).
            return [(entry, indices) for entry, indices in left if entry in needed]
        waiting = left


def _undo_run(run: _Run) -> tuple[list, list[dict], set, set]:
    """Undo every entry, the last one first. (done entries, problems, steps to keep, steps put back).

    An entry that took a name another gave up goes back first, freeing it. Passes
    repeat while files move. In a swap or ring every old name is held by another
    entry's renamed file: one entry waits under temporary names, as in apply.
    An entry whose renamed file cannot go back stays journaled, with a problem.
    """
    steps, run_id = run.steps, run.run_id
    # Names that change hands: only there can the disk not tell, should the undo stop too, whose file is where.
    shared = _sources(steps) & _targets(steps)
    groups = list(reversed(_group(steps)))
    outcome: dict = {}  # entry -> (problems, blocked steps) of its last pass
    restored: set = set()
    put_back: set = set()
    parked: dict = {}  # entry -> its steps waiting under temporary names ([] when parking failed)
    left = groups
    while left:
        progress = False
        for entry, indices in left:
            back, problems, blocked = _undo_pass(run, indices, shared)
            outcome[entry] = (problems, blocked)
            if back:
                progress = True
                restored.add(entry)
                put_back.update(back)
        left = [(entry, indices) for entry, indices in left if _undo_open(*outcome[entry])]
        if progress:
            continue
        ring = _ring_entry(left, outcome, parked)
        if ring is None:
            break
        blocked = outcome[ring][1]
        # Its files move to the temporary names apply parks under; their undo then finds them there.
        stand_ins = [{"kind": "rename", "from": s["to"], "to": s["to"], "suffix": s.get("suffix")} for s in blocked]
        parked[ring] = blocked if _park(stand_ins, run_id) else []
    for step in (step for entry_steps in parked.values() for step in entry_steps):
        tmp = _find_tmp(step, run_id)
        if tmp is not None:
            try:
                _rename_new(tmp, Path(step["to"]))  # the ring did not close: back under the new name
            except OSError:
                pass  # left under the temporary name; reported and kept below
    done: list = []
    skipped: list[dict] = []
    retry: set = set()
    for entry, indices in groups:
        problems, blocked = outcome[entry]
        skipped.extend(problems)
        skipped.extend({"entry": entry, "path": step["to"], "reason": OLD_NAME_TAKEN} for step in blocked)
        if _undo_open(problems, blocked):
            # Half undone: its renames stay journaled so undo can run again.
            retry.update(index for index in indices if steps[index].get("kind") == "rename")
        elif entry in restored:
            done.append(entry)
    return done, skipped, retry, put_back


def _undo_pass(run: _Run, indices: list[int], shared: set) -> tuple[list[int], list[dict], list[dict]]:
    """One try at undoing an entry, logged and marked. (steps put back, problems, blocked steps)."""
    blocked: list[dict] = []
    moved, problems = _undo_entry(run.of(indices), run.run_id, blocked)
    # Only renames the log holds (done steps) are logged as reversed.
    run.record([{"from": step["to"], "to": step["from"]} for step in moved if step.get("done")], "undo")
    for step in moved:
        step.pop("applied", None)  # under its old name again
    ids = {id(step) for step in moved}
    back = [index for index in indices if id(run.steps[index]) in ids]
    if (_sources(moved) | _targets(moved)) & shared:
        run.journal.mark_done_many([], back=back)
    return back, problems, blocked


def _undo_open(problems: list[dict], blocked: list[dict]) -> bool:
    """An undone entry with a renamed file still to put back; a file in the Recycle Bin is not one."""
    return bool(blocked) or any(problem["reason"] != IN_RECYCLE_BIN for problem in problems)


def _ring_entry(left: list, outcome: dict, tried: dict) -> Any:
    """An entry whose every blocked old name is held by another blocked entry's file, or None."""
    held: dict = {}
    for entry, _indices in left:
        for step in outcome[entry][1]:
            held.setdefault(_norm(step["to"]), set()).add(entry)
    for entry, _indices in left:
        problems, blocked = outcome[entry]
        if entry in tried or not blocked or _undo_open(problems, []):
            continue
        if all(held.get(_norm(step["from"]), set()) - {entry} for step in blocked):
            return entry
    return None


def _finish_entry(run: _Run, indices: list[int], leaving: set) -> Optional[dict]:
    """Finish one entry's steps left open. None once it is through, else its problem."""
    entry_steps = run.of(indices)
    entry = entry_steps[0].get("entry")
    open_removals = [
        step for step in entry_steps
        if step.get("kind") == "trash" and not step.get("done") and os.path.lexists(step["from"])
    ]
    problem = _survivor_problem(open_removals, leaving) if open_removals else None
    problem = problem or _copy_problem(entry_steps)
    if problem is not None:
        return problem
    trashed: list[int] = []
    renamed: list[int] = []
    for index in indices:
        step = run.steps[index]
        if step.get("done"):
            continue
        if step.get("kind") == "trash":
            path = step["from"]
            if not os.path.lexists(path):
                continue
            problem = _survivor_problem([step], leaving)
            if problem is None:
                reason = _trash_file(run.trash, path)
                problem = {"entry": entry, "path": path, "reason": reason} if reason is not None else None
            if problem is not None:
                run.record(run.of(trashed))  # the rest of the entry stays as well
                return problem
            trashed.append(index)
            continue
        try:
            _finish_move(step, run.run_id)
        except OSError as exc:
            problems = _put_back(run, indices, renamed)
            run.record(run.of(trashed))
            return {"entry": entry, "path": step["to"], "reason": _with_problems(_reason(exc), problems)}
        renamed.append(index)
    # Every rename of the entry is under its new name now; a removal only when this run binned it.
    went_through = [index for index in indices if run.steps[index].get("kind") == "rename" or index in trashed]
    run.journal.mark_done_many(indices, applied_to=went_through)
    run.record(run.of(trashed + renamed))
    return None


def _put_back(run: _Run, indices: list[int], renamed: list[int]) -> list[dict]:
    """Undo an entry that could not be finished, and mark where its files are. The problems of the undo.

    What could not go back (of ``renamed``) is under its new name: a later try
    must not take the file that holds its old name for it.
    """
    moved, problems = _undo_entry(run.of(indices), run.run_id)
    ids = {id(step) for step in moved}
    back = [index for index in indices if id(run.steps[index]) in ids]
    stuck = [index for index in renamed if index not in back]
    for step in run.of(stuck):
        step["applied"] = True
    for step in run.of(back):
        step.pop("applied", None)
        step["done"] = False
    run.journal.mark_done_many([], applied_to=stuck, back=back)
    return problems


def _finish_move(step: dict, run_id: str) -> None:
    src, dst = Path(step["from"]), Path(step["to"])
    tmp = _find_tmp(step, run_id)
    if tmp is not None:
        _rename_new(tmp, dst)
        return
    if _same_name(src, dst):
        if _exists_as(dst) and not _taken(src, dst):
            return  # Already renamed (not a second file of that spelling on a case-sensitive volume).
        if not os.path.lexists(src):
            raise FileNotFoundError(errno.ENOENT, SOURCE_MISSING, str(src))
        _move(src, dst, step.get("suffix"), run_id)
        return
    if step.get("applied") and os.path.lexists(dst):
        return  # Renamed; an undo found its old name taken by another file.
    if os.path.lexists(src):
        _move(src, dst, step.get("suffix"), run_id)
        return
    if os.path.lexists(dst):
        return  # Renamed before the crash, not yet marked.
    raise FileNotFoundError(errno.ENOENT, SOURCE_MISSING, str(src))


# --- records that store paths ---------------------------------------------


def send2trash_available() -> bool:
    """Whether duplicates can be sent to the Recycle Bin (the package may be missing)."""
    try:
        import send2trash  # noqa: F401
    except ImportError:
        return False
    return True


def rewrite_paths(value: Any, mapping: dict[str, str]) -> bool:
    """Point every ``...Path`` value in ``value`` (in place) that names an old path at its new one."""
    lookup = {_norm(old): new for old, new in mapping.items()}
    return bool(lookup) and _rewrite_paths(value, lookup, False)


def _rewrite_paths(value: Any, lookup: dict[str, str], under_path_key: bool) -> bool:
    """``under_path_key``: ``value`` belongs to a ``...Path`` key, so the strings of a list are paths."""
    if isinstance(value, dict):
        items = [(key, item, isinstance(key, str) and key.endswith("Path")) for key, item in value.items()]
    else:
        items = [(position, item, under_path_key) for position, item in enumerate(value)]
    changed = False
    for key, item, is_path in items:
        if isinstance(item, str):
            new = lookup.get(_norm(item)) if is_path else None
            if new is not None and new != item:
                value[key] = new
                changed = True
        elif isinstance(item, (dict, list)):
            # Only a list directly under the key holds paths, not one inside another list.
            changed = _rewrite_paths(item, lookup, is_path and isinstance(value, dict)) or changed
    return changed


def refresh_sidecar_title(info_path: Path, live_title: str) -> None:
    """Bring the ``.civitai.info``'s saved model title up to date."""
    info = read_json(Path(info_path))
    if info is None:
        return
    model = info.get("model")
    if not isinstance(model, dict):
        model = {}
        info["model"] = model
    if model.get("name") == live_title:
        return
    model["name"] = live_title
    write_json(Path(info_path), info)
