"""The renamer's routes: the dry run, edits of its rows, Apply, recovery, and the naming model's download."""

from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path
from typing import Any

from aiohttp import web

from .comfy_queue import NamingModelError, find_naming_models, has_text_generation, list_naming_models
from .jobs import JOB_NOT_FOUND_ERROR, JOB_RUNNING_ERROR, short_error
from .naming_model_download import (
    NAMING_MODEL_DOWNLOAD_JOB,
    NAMING_MODEL_FILENAME,
    _existing_naming_model,
    download_naming_model,
    text_encoder_folders,
)
from .naming_scheme import NameParts, cut_short, format_part
from .path_identity import path_key
from .path_resolver import resolve_model_roots
from .rename_apply import recover
from .rename_edits import (
    _decision_problem,
    _tag_problem,
    reassemble_rows,
    retag_rows,
    save_decision,
    save_tag_decision,
)
from .rename_run import (
    RENAME_APPLY_JOB,
    RENAME_DRY_RUN_JOB,
    apply_followups,
    dry_run_rows_writer,
    mark_dry_runs_stale,
    recovered_entries,
    rename_job_problem,
    rename_rows_payload,
    restore_last_dry_run,
    run_apply,
    save_finished_dry_run,
)
from .rename_status import journal_status, naming_setup, rename_status
from .rename_store import RenameLog
from .renamer import RENAME_TYPES, _disk_stems, _parts_flags, renamed_roots, run_dry_run
from .routes_files import local_preview_response, reveal_response
from .routes_shared import (
    add_routes,
    clean_id,
    in_held_thread,
    journal_pending_response,
    read_body,
    refused,
    this_pc_only,
)
from .updater_service import client_from_settings

# What holds the job slot while files or decisions change outside a job (JobManager.hold).
RENAME_RECOVERY_HOLD = "rename-recovery"
RENAME_DECISION_HOLD = "rename-decision"
RENAME_BASE_CODE_HOLD = "rename-base-code"


def _register_rename_routes(
    routes, config_store, job_manager, decisions, base_codes, answer_cache, journal, dry_runs=None
) -> None:
    here = RenameRoutes(config_store, job_manager, decisions, base_codes, answer_cache, journal, dry_runs)
    if dry_runs is not None:
        restore_last_dry_run(job_manager, dry_runs, here.applied_jobs)
    add_routes(
        routes,
        ("get", "/warp-studio/updater/rename/status", here.get_status),
        ("post", "/warp-studio/updater/jobs/rename-dry-run", here.start_dry_run),
        ("get", "/warp-studio/updater/rename/rows", here.get_rows),
        ("post", "/warp-studio/updater/rename/decision", here.save_decision),
        ("post", "/warp-studio/updater/rename/base-code", here.save_base_code),
        ("post", "/warp-studio/updater/jobs/rename-apply", this_pc_only(here.start_apply)),
        ("post", "/warp-studio/updater/rename/recover", this_pc_only(here.recover)),
        ("post", "/warp-studio/updater/rename/reveal", here.reveal_row),
        ("post", "/warp-studio/updater/reveal", here.reveal_file),
        ("post", "/warp-studio/updater/local-preview", here.local_preview),
        ("post", "/warp-studio/updater/jobs/download-naming-model", this_pc_only(here.start_model_download)),
    )


class RenameRoutes:
    def __init__(self, config_store, job_manager, decisions, base_codes, answer_cache, journal, dry_runs) -> None:
        self.config_store = config_store
        self.job_manager = job_manager
        self.decisions = decisions
        self.base_codes = base_codes
        self.answer_cache = answer_cache
        self.journal = journal
        self.dry_runs = dry_runs
        self.log = RenameLog(config_store.data_dir)
        # Dry runs made before the last apply or recovery: their old stems may now name other files.
        self.applied_jobs: set = set()

    def _dry_run_job(self, job_id: str):
        job = self.job_manager.get(job_id) if job_id else None
        return job if job is not None and job.type == RENAME_DRY_RUN_JOB else None

    async def get_status(self, request):  # noqa: ARG002
        # Reads every text encoder's header: off the event loop.
        found = await asyncio.to_thread(find_naming_models)
        status = rename_status(
            self.config_store.get(), has_text_generation(), list(found), self.journal, base_codes=self.base_codes
        )
        status["weakNamingModels"] = [name for name, weak in found.items() if weak]
        # The dry run saved across restarts, for a panel that has no dry run of its own to show.
        status["lastDryRun"] = self.dry_runs.job_id() if self.dry_runs is not None else None
        return web.json_response(status)

    # --- the dry run ---

    async def start_dry_run(self, request):  # noqa: ARG002
        if self.job_manager.get_active() or self.job_manager.held_by():
            return _busy()
        if self.journal.pending() is not None:
            return journal_pending_response(self.journal)
        config = self.config_store.get()
        status, make_generator, naming_model = await asyncio.to_thread(naming_setup, config, self.journal)
        if make_generator is None:
            return refused(409, status["reason"])

        def runner(progress, emit, control):
            roots = resolve_model_roots(config, list(RENAME_TYPES), include_custom_paths=True)
            client = client_from_settings(config, should_stop=control.is_cancelled)
            generator = make_generator(control.is_cancelled)
            try:
                return run_dry_run(
                    roots,
                    client,
                    generator,
                    decisions=self.decisions,
                    base_codes=self.base_codes,
                    cache=self.answer_cache,
                    clip_name=naming_model,
                    progress=progress,
                    emit=emit,
                    control=control,
                )
            except NamingModelError as exc:
                # ComfyUI's rejection lists every file it has; the panel gets the start.
                raise RuntimeError(short_error(str(exc))) from exc

        on_complete = save_finished_dry_run(self.dry_runs) if self.dry_runs is not None else None
        job = self.job_manager.start(RENAME_DRY_RUN_JOB, runner, on_complete=on_complete)
        if not job:
            return _busy()
        return web.json_response({"jobId": job.id})

    async def get_rows(self, request):
        job = self._dry_run_job(request.query.get("jobId", "").strip())
        if job is None:
            return refused(404, JOB_NOT_FOUND_ERROR)
        return web.json_response(rename_rows_payload(job, self.applied_jobs))

    # --- editing its rows ---

    async def save_decision(self, request):
        payload = _normalize_decision_payload(await read_body(request))
        model_id = payload.get("modelId", "")
        # A file's own choice (the tag of a file whose old code two types shared): it needs no model.
        tag_choice = not model_id and bool(payload.get("fileKey")) and (
            "tag" in payload or payload.get("askAgain") is True
        )
        if not payload.get("jobId") or not (model_id or tag_choice):
            return refused(400, "jobId and modelId of a dry run are required")
        job = self.job_manager.get(payload["jobId"])
        # Any active job refuses: the dry run is still changing its rows, an apply is moving files.
        problem = rename_job_problem(job, active_job=self.job_manager.get_active(), applied=self.applied_jobs)
        if problem:
            return refused(*problem)
        rows = job.items
        if tag_choice:
            mine = [row for row in rows if str(row.get("fileKey") or "") == payload["fileKey"]]
            problem_text = _tag_problem(payload, mine, self.base_codes.old_codes())
        else:
            mine = [row for row in rows if str(row.get("modelId")) == model_id]
            if not mine:
                return refused(404, "no rows of that model in this dry run")
            problem_text = _decision_problem(payload, mine)
        if problem_text:
            return refused(400, problem_text)
        # Held until the rows are saved: an Apply from another tab would otherwise lock
        # rows this edit is still changing (it awaits the disk in between).
        hold = self.job_manager.hold(RENAME_DECISION_HOLD)
        if hold is None:
            return _busy()
        with hold:
            edit = self._edit_tag if tag_choice else self._edit_model
            result = await edit(payload, rows, mine, hold)
            await self._save_edited_rows(job.id, rows, hold)
            return web.json_response({"rows": result})

    async def _edit_model(self, payload: dict, rows: list[dict], mine: list[dict], hold) -> list[dict]:
        model_id = payload["modelId"]
        asked_again = payload.get("askAgain") is True
        save_decision(self.decisions, payload, mine)
        if asked_again:
            self.answer_cache.drop_model(model_id)
        listing, roots = await self._listing_and_roots(mine, hold)
        return reassemble_rows(
            rows, self.decisions, self.base_codes, listing, model_id=model_id, asked_again=asked_again, roots=roots
        )

    async def _edit_tag(self, payload: dict, rows: list[dict], mine: list[dict], hold) -> list[dict]:
        save_tag_decision(self.decisions, payload)
        listing, roots = await self._listing_and_roots(mine, hold)
        return retag_rows(rows, self.decisions, self.base_codes, listing, file_key=payload["fileKey"], roots=roots)

    async def _listing_and_roots(self, edited_rows: list[dict], hold) -> tuple[dict, list]:
        """What is on disk in the folders the edited rows are in and move into, and the model roots."""
        folders = sorted(
            {str(row.get("folder") or "") for row in edited_rows}
            | {str(row["newFolder"]) for row in edited_rows if row.get("newFolder")}
        )
        config = self.config_store.get()
        return await in_held_thread(
            hold,
            lambda: ({path_key(folder): _disk_stems(Path(folder)) for folder in folders}, _model_roots(config)),
        )

    async def _save_edited_rows(self, job_id: str, rows: list[dict], hold) -> None:
        if self.dry_runs is None or self.dry_runs.job_id() != job_id:
            return
        # Copied here, before the next request can edit the rows; written off the loop.
        write = dry_run_rows_writer(self.dry_runs, job_id, rows)
        try:
            await in_held_thread(hold, write)
        except OSError as exc:
            print(f"Civitai updater: could not save the dry run's edited rows ({exc}).")

    async def save_base_code(self, request):
        payload = await read_body(request)
        base_model, code = payload.get("baseModel"), payload.get("code")
        if not isinstance(base_model, str) or not base_model.strip() or not isinstance(code, str):
            return refused(400, "baseModel and code are required")
        code = format_part(code)
        problem = _base_code_problem(code)
        if problem:
            return refused(400, problem)
        # An apply reads and writes the codes while it runs, and a dry run builds names from them.
        hold = self.job_manager.hold(RENAME_BASE_CODE_HOLD)
        if hold is None:
            return _busy()
        with hold:
            await in_held_thread(hold, lambda: self.base_codes.override(base_model, code))
        return web.json_response({"baseCodes": self.base_codes.met()})

    # --- moving the files ---

    async def start_apply(self, request):
        payload = _normalize_apply_payload(await read_body(request))
        job = self.job_manager.get(payload["jobId"]) if payload["jobId"] else None
        problem = rename_job_problem(job, active_job=self.job_manager.get_active(), applied=self.applied_jobs)
        if problem:
            return refused(*problem)
        if self.job_manager.held_by():
            # A decision edit may be changing these rows, or a recovery moving files.
            return _busy()
        if self.journal.pending() is not None:
            return journal_pending_response(self.journal)
        # A copy: later edits to the job's rows must not reach what this apply locks.
        rows = copy.deepcopy(list(job.items))
        config = self.config_store.get()

        def runner(progress, emit, control):  # noqa: ARG001
            summary = run_apply(
                rows, set(payload["keys"]), set(payload["removeDuplicates"]), self.journal,
                data_dir=self.config_store.data_dir, decisions=self.decisions, base_codes=self.base_codes,
                check_jobs=self.job_manager, progress=progress, control=control,
                log=self.log, dry_run_job_id=job.id, delete=set(payload["delete"]), roots=_model_roots(config),
            )
            return summary, []

        apply_job = self.job_manager.start(RENAME_APPLY_JOB, runner)
        if not apply_job:
            return _busy()
        # No await since the check above, so no second apply or edit slipped in between.
        # Every dry run held (another tab's too) is stale once files move.
        mark_dry_runs_stale(self.job_manager, self.applied_jobs)
        response = {"jobId": apply_job.id}
        if self.dry_runs is not None:
            _add_warning(response, await asyncio.to_thread(self.dry_runs.mark_applied))
        return web.json_response(response)

    async def recover(self, request):
        action = (await read_body(request)).get("action")
        if action not in ("finish", "undo"):
            return refused(400, 'action must be "finish" or "undo"')
        # The slot, not just a flag: no second tab's recovery, and no job (a check would
        # record half-renamed files), delete or decision edit, until the files are settled.
        hold = self.job_manager.hold(RENAME_RECOVERY_HOLD)
        if hold is None:
            return _busy()
        with hold:
            mark_dry_runs_stale(self.job_manager, self.applied_jobs)
            config = self.config_store.get()
            try:
                # One thread for all of it: a client gone mid-way leaves the slot held to the end.
                response = await in_held_thread(hold, lambda: self._recover(action, config))
            except (OSError, ValueError) as exc:
                return web.json_response(
                    {"error": short_error(str(exc)), "journal": journal_status(self.journal)}, status=500
                )
        return web.json_response(response)

    def _recover(self, action: str, config: dict) -> dict:
        """Finish or undo the interrupted rename, with what the apply would have done at its end."""
        persist_warning = self.dry_runs.mark_applied() if self.dry_runs is not None else None
        pending = self.journal.pending()
        result = recover(self.journal, action, log=self.log, roots=_model_roots(config))
        warnings = []
        if action == "finish" and pending:
            # Its dry run may be gone: then the paths only.
            dry_run = self._dry_run_job(str(pending.get("dryRunJobId") or ""))
            warnings = apply_followups(
                dry_run.items if dry_run is not None else [],
                pending["steps"],
                {"done": recovered_entries(pending, result)},
                data_dir=self.config_store.data_dir,
                decisions=self.decisions,
                base_codes=self.base_codes,
                check_jobs=self.job_manager,
            )["warnings"]
        response = {
            "done": result["done"],
            "skipped": result["skipped"],
            "warnings": warnings,
            "journal": journal_status(self.journal),
        }
        _add_warning(response, persist_warning)
        return response

    # --- files of any job's results ---

    async def reveal_row(self, request):
        return await reveal_response(request, self._dry_run_job)

    async def reveal_file(self, request):
        # Any job's results: a checked file in Updates or Issues, or a dry run row.
        return await reveal_response(request, self.job_manager.get)

    async def local_preview(self, request):
        # The panel fetches this with the guard header and shows a blob URL.
        return await local_preview_response(request, self.job_manager.get)

    # --- the naming model ---

    async def start_model_download(self, request):  # noqa: ARG002
        if self.job_manager.get_active():
            return _busy()
        existing = _existing_naming_model(await asyncio.to_thread(list_naming_models))
        if existing:
            # Already somewhere in the text encoder folders: no second 9.75 GB download.
            self.config_store.update({"namingModel": existing})
            return web.json_response({"jobId": None, "namingModel": existing, "reused": True})
        folders = text_encoder_folders()
        if not folders:
            return refused(409, "ComfyUI has no text_encoders folder.")
        folder = folders[0]
        if os.path.lexists(folder / NAMING_MODEL_FILENAME):
            return refused(409, f"{NAMING_MODEL_FILENAME} is already in {folder}. Choose it in the settings.")

        def runner(progress, emit, control):  # noqa: ARG001
            name = download_naming_model(folder, progress=progress, control=control)
            if name:
                self.config_store.update({"namingModel": name})
            return {"namingModel": name, "path": str(folder / name) if name else ""}, []

        job = self.job_manager.start(NAMING_MODEL_DOWNLOAD_JOB, runner)
        if not job:
            return _busy()
        return web.json_response({"jobId": job.id})


def _model_roots(config: dict) -> list:
    """The model roots as the dry run finds them: an emptied folder that is one stays, and
    a tag folder never moves one."""
    return renamed_roots(resolve_model_roots(config, list(RENAME_TYPES), include_custom_paths=True))


def _busy() -> web.Response:
    return refused(409, JOB_RUNNING_ERROR)


def _add_warning(response: dict, warning) -> None:
    """Files are moving, so the saved dry run stays read-only after a restart too: ``warning``
    says when that could not be saved (see DryRunStore.mark_applied)."""
    if warning:
        response["persistWarning"] = warning


def _normalize_decision_payload(payload: dict) -> dict:
    """Known keys only: ids as non-empty strings, name parts as strings, flags as booleans."""
    cleaned: dict = {}
    for key in ("jobId", "modelId", "versionId", "fileKey"):
        value = clean_id(payload.get(key))
        if value:
            cleaned[key] = value
    for key in ("title", "creator", "version", "tag"):
        # "" is a decision too (a version-less name; a file kept as it is).
        if isinstance(payload.get(key), str):
            cleaned[key] = payload[key]
    for key in ("keep", "askAgain"):
        if isinstance(payload.get(key), bool):
            cleaned[key] = payload[key]
    return cleaned


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    items = [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return list(dict.fromkeys(items))


def _normalize_apply_payload(payload: dict) -> dict:
    return {
        "jobId": clean_id(payload.get("jobId")),
        "keys": _string_list(payload.get("keys")),
        "removeDuplicates": _string_list(payload.get("removeDuplicates")),
        "delete": _string_list(payload.get("delete")),
    }


def _base_code_problem(code: str) -> str:
    if not code:
        return "The base code is empty."
    if cut_short(code):
        # The code names the base's folder too: Windows would make "x." of "x", "..." the folder above.
        return f'"{code}" cannot be a folder name: it ends in a dot or a space.'
    if _parts_flags(NameParts(creator="creator", title="title", base=code)):
        return f'"{code}" cannot be used in a file name.'
    return ""
