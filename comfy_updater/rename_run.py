"""A dry run after it finished: saved, restored after a restart, applied, and what an apply leaves behind."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .check_records import rewrite_saved_paths
from .constants import INFO_SIDECAR_SUFFIX
from .jobs import CHECK_JOB, JOB_NOT_FOUND_ERROR, JOB_RUNNING_ERROR, short_error
from .rename_apply import apply_steps, plan, refresh_sidecar_title, rewrite_paths, send_to_trash
from .rename_edits import NAMED_STATUSES
from .rename_folders import BEFORE_MOVE

RENAME_DRY_RUN_JOB = "rename-dry-run"
RENAME_APPLY_JOB = "rename-apply"
STALE_DRY_RUN_ERROR = "These rows were already applied. Run a new dry run."
DRY_RUN_ACTIVE_ERROR = "Wait for the dry run to finish."


def mark_dry_runs_stale(job_manager, applied: set) -> None:
    """Every dry run held now (up to five finished, any tab's) may name files that are about to move."""
    applied.update(job_manager.job_ids(RENAME_DRY_RUN_JOB))


def restore_last_dry_run(job_manager, dry_runs, applied: set):
    """Bring the dry run saved before a restart back under its id; returns its job or None."""
    saved = dry_runs.load()
    if saved is None:
        return None
    job = job_manager.restore_job(
        RENAME_DRY_RUN_JOB,
        saved["jobId"],
        startedAt=saved["startedAt"],
        finishedAt=saved["finishedAt"],
        summary=saved["summary"],
        items=saved["rows"],
    )
    if saved["applied"]:
        applied.add(job.id)
    return job


def save_finished_dry_run(dry_runs) -> Callable[[dict], None]:
    """The dry run job's on_complete: a completed run replaces the saved one."""

    def save(snapshot: dict) -> None:
        if snapshot.get("status") == "completed":
            dry_runs.save(snapshot)

    return save


def dry_run_rows_writer(dry_runs, job_id: str, rows: list[dict]) -> Callable[[], None]:
    """Copy the rows and take a revision now; the returned call writes them (in a thread)."""
    snapshot = copy.deepcopy(rows)
    revision = dry_runs.next_revision()
    return lambda: dry_runs.update_rows(job_id, snapshot, revision)


def rename_rows_payload(job, applied: set) -> dict:
    return {
        "rows": list(job.items),
        "status": job.status,
        "progress": job.progress,
        "total": job.total,
        "summary": job.summary,
        "errors": [short_error(error) for error in job.errors],
        "applied": job.id in applied,
        "finishedAt": job.finishedAt,
        # When it came back from disk after a restart: the finish time, else None.
        "restoredFrom": job.restoredFrom,
    }


def update_check_job_paths(job_manager, mapping: dict) -> None:
    """Point the check results held in memory (cached and this session's) at the new paths."""
    if mapping:
        job_manager.edit_items(CHECK_JOB, lambda items: rewrite_paths(items, mapping))


def run_apply(
    rows: list[dict],
    selected: set,
    remove: set,
    journal,
    *,
    data_dir,
    decisions,
    base_codes,
    progress: Callable[[int, int, str], Any],
    control,
    check_jobs=None,
    trash: Callable[[str], Any] = send_to_trash,
    log=None,
    dry_run_job_id: str = "",
    delete: Any = frozenset(),
    roots: Iterable = (),
) -> dict:
    """The apply job body: plan, apply, then the follow-ups. Returns the job summary.

    ``roots`` are the model roots: no folder the files leave is removed if it is one.
    """
    progress(0, 0, "Planning the renames")
    steps, planned_skips = plan(rows, selected, remove, delete)
    result = apply_steps(
        steps, journal, trash=trash, progress=progress, control=control, log=log, dry_run_job_id=dry_run_job_id,
        roots=roots,
    )
    result["skipped"] = planned_skips + list(result.get("skipped") or [])
    return apply_followups(
        rows, steps, result, data_dir=data_dir, decisions=decisions, base_codes=base_codes, check_jobs=check_jobs
    )


def rename_job_problem(job, *, active_job, applied: set) -> Optional[tuple]:
    """Why this dry run's rows may not be edited or applied now, as (HTTP status, message)."""
    if job is None or getattr(job, "type", None) != RENAME_DRY_RUN_JOB:
        return 404, JOB_NOT_FOUND_ERROR
    if job.id in applied:
        return 409, STALE_DRY_RUN_ERROR
    if active_job is not None:
        if getattr(active_job, "id", None) == job.id:
            return 409, DRY_RUN_ACTIVE_ERROR
        return 409, JOB_RUNNING_ERROR
    return None


def apply_followups(
    rows: list[dict], steps: list[dict], result: dict, *, data_dir, decisions, base_codes, check_jobs=None
) -> dict:
    """After an apply: saved paths, sidecar titles, locked names, new base codes. Returns the job summary."""
    done = set(result.get("done") or [])
    rows_by_key = {row.get("key"): row for row in rows}
    # Only renames: a trash step's "to" is the survivor's path, not a new name.
    renames_of: dict = {}
    mapping: dict = {}
    for step in steps:
        if step.get("kind") == "rename" and step.get("entry") in done:
            renames_of.setdefault(step["entry"], []).append(step)
            mapping[step["from"]] = step["to"]
    removed = {
        step["entry"] for step in steps
        if step.get("kind") == "trash" and step.get("entry") in done and step["entry"] not in renames_of
    }
    warnings: list = []

    def attempt(what: str, action: Callable[[], Any]) -> None:
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - the files are renamed; report, don't fail the job
            warnings.append(short_error(f"{what}: {exc}"))

    attempt("Saved check results were not updated", lambda: rewrite_saved_paths(Path(data_dir), mapping))
    if check_jobs is not None:
        attempt("The check results shown were not updated", lambda: update_check_job_paths(check_jobs, mapping))
    for entry, renames in renames_of.items():
        _refresh_titles(rows_by_key.get(entry) or {}, renames, attempt)
    renamed = [rows_by_key[entry] for entry in renames_of if entry in rows_by_key]
    attempt("The names were not remembered", lambda: _remember_names(rows, renamed, decisions, base_codes, attempt))

    return {
        "renamed": len(renames_of),
        "removed": len(removed),
        "skipped": list(result.get("skipped") or []),
        "warnings": warnings,
    }


def _refresh_titles(row: dict, renames: list[dict], attempt) -> None:
    """Give the renamed info files of a row the model's title as Civitai had it in the dry run."""
    title = row.get("liveTitle")
    if not isinstance(title, str) or not title:
        return  # Never fetched here: without the dry run's title the sidecar keeps its own.
    for step in renames:
        if str(step["to"]).lower().endswith(INFO_SIDECAR_SUFFIX):
            info_path = Path(step["to"])
            attempt(
                f"The title in {info_path.name} was not updated", lambda: refresh_sidecar_title(info_path, title)
            )


def _remember_names(rows: list[dict], renamed: list[dict], decisions, base_codes, attempt) -> None:
    """Lock the names of the renamed rows (``rows`` is the whole dry run) and learn the codes of new bases."""
    versions_seen: dict = {}
    own_of_model: dict = {}
    for row in rows:
        if _named_by_civitai_or_you(row):
            versions_seen.setdefault(str(row.get("versionId")), set()).add(_part(row, "version"))
        if _keeps_own_name(row):
            own_of_model.setdefault(str(row.get("modelId")), []).append(row)
    by_model: dict = {}
    for row in renamed:
        if row.get("modelId"):
            by_model.setdefault(str(row["modelId"]), []).append(row)

    with decisions.saved_once():
        for model_id, model_rows in by_model.items():
            # Only names that came from Civitai (or the info found elsewhere) or from the user are
            # remembered: a file that keeps its own name says nothing about the model's.
            named = [row for row in model_rows if _named_by_civitai_or_you(row)]
            if named:
                attempt(
                    f"The names of model {model_id} were not remembered",
                    lambda: _lock_names(model_id, named, versions_seen, decisions),
                )
            # A file that keeps its own name keeps it per file, never as the model's: the ones renamed, and,
            # once the model's name is locked (which would end them), all the model's others, applied or not:
            # the lock only keeps the name you were shown.
            own = [row for row in model_rows if _keeps_own_name(row)]
            if named:
                own += own_of_model.get(model_id, [])
            if own:
                keys = sorted({str(row.get("fileKey")) for row in own})
                attempt(
                    f"The own names of model {model_id}'s files were not remembered",
                    lambda: decisions.lock_own_names(keys),
                )
            for row in model_rows:
                base_model, code = row.get("baseModel") or "", _part(row, "base")
                is_new = "new-base-code" in (row.get("flags") or [])
                if is_new and base_model and code and base_codes.code(base_model) is None:
                    attempt(
                        f"The base code for {base_model} was not saved", lambda: base_codes.learn(base_model, code)
                    )


def _lock_names(model_id: str, named: list[dict], versions_seen: dict, decisions) -> None:
    """Remember a model's creator and title, and each version's name; a version whose files carry
    different version parts (``versions_seen``) is remembered per file."""
    versions: dict = {}
    files: dict = {}
    for row in named:
        version_id = str(row.get("versionId"))
        if len(versions_seen.get(version_id, ())) > 1:
            files[str(row.get("fileKey"))] = _part(row, "version")
        else:
            versions[version_id] = _part(row, "version")
    decisions.lock_applied(
        model_id, _part(named[0], "title"), _part(named[0], "creator"), versions=versions, files=files
    )


def _part(row: dict, name: str) -> str:
    return (row.get("parts") or {}).get(name, "")


def _is_named(row: dict) -> bool:
    """Whether the dry run gave the row a name: not a file that only goes along with its folder."""
    return row.get("status") in NAMED_STATUSES and not isinstance(row.get(BEFORE_MOVE), dict)


def _named_by_civitai_or_you(row: dict) -> bool:
    """Whether a row's name came from Civitai's data (or the info found elsewhere) or from the user's
    decisions: not versions the naming model could not tell apart, which keep the user's own names
    (``nameSource`` "file")."""
    return _is_named(row) and row.get("nameSource") != "file"


def _keeps_own_name(row: dict) -> bool:
    """Whether a named row is one of the versions named after their own files (``nameSource`` "file")."""
    return _is_named(row) and row.get("nameSource") == "file"


def recovered_entries(pending: dict, result: dict) -> set:
    """The entries of an interrupted apply that went through, before the interruption or by its "finish"."""
    by_entry: dict = {}
    for step in pending.get("steps", []):
        by_entry.setdefault(step.get("entry"), []).append(step)
    # Those done before the interruption never got their follow-ups either. "Done" alone also
    # marks an entry given up and put back under its old names: only one whose renames carry
    # ``applied`` really moved.
    moved = {
        entry for entry, entry_steps in by_entry.items()
        if all(step.get("done") and (step.get("applied") or step.get("kind") != "rename") for step in entry_steps)
    }
    return (moved - {item.get("entry") for item in result.get("skipped") or []}) | set(result.get("done") or [])
