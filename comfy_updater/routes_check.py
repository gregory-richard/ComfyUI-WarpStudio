"""Check for Updates: the check job (the drive, then the archive, then naming), and its saved results."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from aiohttp import web

from .archive import (
    ARCHIVE_OVERLAP_ERROR,
    archive_reference_path,
    drop_deleted_archive_items,
    load_archive_items,
    load_archive_results,
    load_archive_summary,
    overlaps_model_root,
    reachable,
    save_archive_results,
)
from .check_records import LAST_CHECK_FILENAME, cached_check_items, save_last_check
from .constants import CACHE_SCHEMA_VERSION
from .jobs import CHECK_JOB, JOB_RUNNING_ERROR, NAMING_PHASE, _normalize_cached_item_urls
from .model_moves import ARCHIVE_UNREACHABLE_ERROR
from .naming_phase import PhaseControl, naming_tasks, run_naming
from .path_identity import path_key
from .rename_status import interrupted_rename, naming_generator
from .routes_jobs import _normalize_job_payload
from .routes_shared import (
    add_routes,
    archive_folder_of,
    journal_pending_response,
    read_body,
    refused,
    type_folders,
)
from .sidecar import read_data_file
from .updater_service import sidecar_seed_item

_STAT_KEYS = ("downloads", "likes", "comments", "tipped", "versions")
_STAT_TEXT_KEYS = ("creatorImage", "category")


def _register_check_routes(routes, config_store, updater_service, job_manager, naming=None, journal=None) -> None:
    if journal is None and naming is not None:
        journal = naming.journal
    here = CheckRoutes(config_store, updater_service, job_manager, naming, journal)
    add_routes(
        routes,
        ("post", "/warp-studio/updater/jobs/check-updates", here.start),
        ("get", "/warp-studio/updater/last-check", here.get_last),
        ("get", "/warp-studio/updater/model-stats", here.get_model_stats),
    )


class CheckRoutes:
    def __init__(self, config_store, updater_service, job_manager, naming, journal) -> None:
        self.config_store = config_store
        self.updater_service = updater_service
        self.job_manager = job_manager
        self.naming = naming
        self.journal = journal

    async def start(self, request):
        payload = _normalize_job_payload(await read_body(request))
        data_dir = self.config_store.data_dir
        archive_folder = archive_folder_of(self.config_store)

        # Seed the job with the previous check's results so the panel keeps
        # showing them (marked provisional) while models are re-checked. Every
        # cached item is carried, not just the requested types: a check of one
        # type must not make the other types vanish from the panel.
        cache_data = await asyncio.to_thread(read_data_file, data_dir / LAST_CHECK_FILENAME)
        seed_items = _seed_items_from_cache(cache_data)
        # The last archive results are seeded too, and are kept by a check that
        # doesn't look at the archive: they are saved apart, in their own file.
        saved_archive_items = [
            _normalize_cached_item_urls(item)
            for item in await asyncio.to_thread(load_archive_items, data_dir, archive_folder)
            if isinstance(item, dict) and not item.get("deleted")
        ]

        def runner(progress, item_cb, control):
            # One client for the D walk, the archive pass and the naming: what it has fetched
            # about a model on the drive is not asked for again.
            client = self.updater_service.make_client(lambda: control.is_cancelled() or control.phase_stopped())
            summary, items = self._check_drive(
                payload, cache_data, seed_items, client=client, progress=progress, item_cb=item_cb, control=control
            )

            # The archive comes after the drive, and only once the drive's
            # check ran to its end. Its results never go into last_check.json.
            job_summary = dict(summary)
            # A check that doesn't run the pass (plain, or the archive unreachable) ends with the saved rows.
            archive_items = saved_archive_items
            if payload["includeArchive"] and archive_folder and not control.is_cancelled():
                archive_items, error = self._check_archive(
                    payload, archive_folder, saved_archive_items,
                    client=client, progress=progress, item_cb=item_cb, control=control,
                )
                if error:
                    job_summary["archiveError"] = error
            if archive_folder and not control.is_cancelled():
                # A deleted or moved archive row lasts until this check, which has now looked.
                drop_deleted_archive_items(data_dir, archive_folder)
            rows = items + archive_items
            archive_info = load_archive_summary(data_dir, archive_folder)
            if archive_info:
                # Counted as the Updates list shows them: after Hide, and not when on the drive.
                archive_info["withUpdates"] = self.job_manager.archived_update_count(rows)
                job_summary["archive"] = archive_info
            if self.naming is not None and not control.is_cancelled():
                job_summary.update(self._name_new_releases(rows, archive_folder, client, progress, control))
            return job_summary, rows

        # A plain check never re-checks the archived rows: they join as they are, not as
        # seeds, so their cards don't look provisional for the whole check.
        archive_rows = (
            _as_seeds(saved_archive_items)
            if payload["includeArchive"]
            else [dict(item) for item in saved_archive_items]
        )
        # Asked after the last await, so nothing can leave files half renamed before the start.
        if interrupted_rename(self.journal, self.job_manager):
            # The check would save the temporary names as the library.
            return journal_pending_response(self.journal)
        job = self.job_manager.start(CHECK_JOB, runner, seed_items=seed_items + archive_rows)
        if not job:
            return refused(409, JOB_RUNNING_ERROR)
        return web.json_response({"jobId": job.id})

    def _check_drive(
        self, payload: dict, cache_data, seed_items: list[dict], *, client, progress, item_cb, control
    ) -> tuple[dict, list[dict]]:
        """Check the model folders and save last_check.json: (its summary, its items)."""
        seeded_paths = {path_key(str(item.get("modelPath") or "")) for item in seed_items}

        def sync_seeds(files):
            # Without a previous check there is nothing stale to correct.
            if not seed_items:
                return
            self.job_manager.sync_seeds_with_disk(
                control.job_id,
                payload["modelTypes"],
                {path_key(str(entry["path"])) for entry in files},
                _seed_items_for_new_files(files, seeded_paths),
            )

        summary, fresh_items = self.updater_service.run_check_updates(
            payload, progress, item_cb, control, files_callback=sync_seeds, client=client
        )
        # A check of a subset of types replaces only that subset in the
        # cache; the previous results for the other types are kept, so
        # the panel and the file-change detection still cover the whole
        # library.
        items = _merge_check_items(cache_data, fresh_items, payload["modelTypes"])
        summary = self.job_manager.summarize_check_items(summary, items)
        summary["total"] = len(items)
        if not control.is_cancelled():
            save_last_check(self.config_store.data_dir, {
                "schemaVersion": CACHE_SCHEMA_VERSION,
                "checkedAt": datetime.now(timezone.utc).isoformat(),
                "summary": summary,
                "items": items,
            })
        return summary, items

    def _check_archive(
        self, payload: dict, archive_folder: str, saved_items: list[dict], *, client, progress, item_cb, control
    ) -> tuple[list[dict], str]:
        """Check the archive folder and save its results: (its items, why its last results stay or "")."""
        archive_root = Path(archive_folder)
        if overlaps_model_root(archive_folder, self.updater_service.get_effective_roots()):
            # The model folders changed since it was saved: the pass would read a model
            # folder as the archive.
            return saved_items, ARCHIVE_OVERLAP_ERROR
        if not reachable(archive_root):
            return saved_items, ARCHIVE_UNREACHABLE_ERROR  # an unplugged drive
        summary, fresh_items = self.updater_service.run_archive_check(
            payload, progress, item_cb, control, archive_root=archive_root, client=client
        )
        if summary.get("archiveError"):
            # Nothing was looked up (no model folders in it).
            return saved_items, summary["archiveError"]
        if control.is_cancelled():
            # A stopped pass saves nothing, so a reload shows the saved results; like a
            # stopped check, the job keeps what it gathered (the job ignores what a
            # cancelled runner returns).
            return saved_items, ""
        summary, items = _merge_archive_results(saved_items, fresh_items, summary, payload["modelTypes"])
        save_archive_results(self.config_store.data_dir, archive_folder, summary, items)
        return items, ""

    def _name_new_releases(self, rows: list[dict], archive_folder: str, client, progress, control) -> dict:
        """Name the releases the check found new, with the check's own client: what the summary says of it.

        Nothing runs, and no phase is set, when there is nothing to name. The phase starts
        before the AI is looked for, and ends at once when there is none.
        """
        naming = self.naming

        def archive_reference(model_path: str, model_type: str) -> Optional[Path]:
            if not archive_folder:
                return None
            type_roots = type_folders(self.updater_service, [model_type])
            return archive_reference_path(Path(archive_folder), Path(model_path), model_type, type_roots)

        tasks = naming_tasks(
            self.job_manager.naming_cards(rows),
            named=naming.release_names.has,
            archive_reference=archive_reference,
        )
        if not tasks:
            return {}
        phase = PhaseControl(control)
        # Looking for the AI reads every text encoder's header: a Stop meanwhile ends only the
        # naming, not the check. The button counts the releases from here on.
        self.job_manager.set_phase(control.job_id, NAMING_PHASE)
        progress(0, sum(len(task.version_ids) for task in tasks), "")
        try:
            generator, clip = naming_generator(self.config_store.get(), naming.journal, phase.is_cancelled)
            if generator is None:
                return {}
            result = run_naming(
                tasks,
                client=client,
                generator=generator,
                decisions=naming.decisions,
                base_codes=naming.base_codes,
                cache=naming.answer_cache,
                clip_name=clip,
                store=naming.release_names,
                progress=progress,
                control=phase,
            )
        finally:
            self.job_manager.set_phase(control.job_id, "")
        named = {"naming": {"named": result["named"], "total": result["total"]}}
        if result["error"]:
            named["namingError"] = result["error"]
        return named

    async def get_last(self, request):  # noqa: ARG002
        active = self.job_manager.get_active()
        # A download, scan or rename dry run is not a check in progress.
        if active is not None and active.type == CHECK_JOB:
            return web.json_response({
                "sidecarWarnings": active.summary.get("sidecarWarnings", []),
                "data": {
                    "jobId": active.id,
                    "checkedAt": active.startedAt or "",
                    "summary": active.summary,
                    "itemCount": len(active.items),
                    "inProgress": True,
                }
            })

        data_dir = self.config_store.data_dir
        data = await asyncio.to_thread(read_data_file, data_dir / LAST_CHECK_FILENAME)
        # The inspection walks every model root on disk — keep it off the
        # server event loop so large libraries don't stall other requests.
        current_paths, sidecar_warnings = await asyncio.to_thread(self.updater_service.inspect_current_files)
        if not data:
            return web.json_response({"data": None, "sidecarWarnings": sidecar_warnings})
        if int(data.get("schemaVersion") or 0) != CACHE_SCHEMA_VERSION:
            return web.json_response({"data": None, "cacheInvalid": True, "sidecarWarnings": sidecar_warnings})
        archive_folder = archive_folder_of(self.config_store)
        archive_items, archive_info = await asyncio.to_thread(load_archive_results, data_dir, archive_folder)
        job = self.job_manager.load_cached_check(data, extra_items=archive_items)
        if archive_info:
            # Counted as the Updates list shows them: after Hide, and not when on the drive.
            archive_info["withUpdates"] = await asyncio.to_thread(self.job_manager.archived_update_count, job.items)

        # Files on D only: the archive's rows are not in last_check.json.
        cached_paths = {
            path_key(str(item.get("modelPath", "")))
            for item in data.get("items", [])
            if item.get("modelPath") and not item.get("deleted")
        }
        return web.json_response({
            "sidecarWarnings": sidecar_warnings,
            "data": {
                "jobId": job.id,
                "checkedAt": data.get("checkedAt", ""),
                "summary": data.get("summary", {}),
                "itemCount": len(data.get("items", [])),
                "inProgress": False,
                "filesChanged": current_paths != cached_paths,
                "filesAdded": len(current_paths - cached_paths),
                "filesRemoved": len(cached_paths - current_paths),
                "archive": archive_info or None,
            }
        })

    async def get_model_stats(self, request):  # noqa: ARG002
        data_dir = self.config_store.data_dir
        archive_folder = archive_folder_of(self.config_store)

        def collect() -> dict:
            # D's results first: for a model in both, D's numbers win.
            items = cached_check_items(read_data_file(data_dir / LAST_CHECK_FILENAME))
            return _model_stats(items + load_archive_items(data_dir, archive_folder))

        return web.json_response({"stats": await asyncio.to_thread(collect)})


def _seed_items_from_cache(cache_data) -> list[dict]:
    """Build provisional seed items from a cached check for a new job.

    Each item is marked ``_seeded`` so the job can replace it once the file is
    re-checked. An empty list is returned for missing or outdated caches.
    """
    return _as_seeds(cached_check_items(cache_data))


def _as_seeds(items: list) -> list[dict]:
    seeded: list[dict] = []
    for item in items:
        # A deleted file's row lasts until the next check: that check starts without it.
        if not isinstance(item, dict) or item.get("deleted"):
            continue
        entry = dict(_normalize_cached_item_urls(item))
        entry["_seeded"] = True
        seeded.append(entry)
    return seeded


def _merge_check_items(cache_data, fresh_items: list[dict], model_types: list[str] | None) -> list[dict]:
    """Combine a check of ``model_types`` with the cached results of the rest.

    Items of a checked type come only from the fresh run, so files that were
    deleted drop out; items of any other type are carried over unchanged.
    """
    checked_types = set(model_types or [])
    if not checked_types:
        return list(fresh_items)
    carried = [
        _normalize_cached_item_urls(item)
        for item in cached_check_items(cache_data)
        if item.get("modelType") not in checked_types and not item.get("deleted")
    ]
    return carried + list(fresh_items)


def _seed_items_for_new_files(files: list[dict], known_paths: set[str]) -> list[dict]:
    """Seed items for files the previous check never saw.

    Built from each file's .civitai.info so the provisional view already knows
    which versions are installed; files without a usable sidecar get no seed
    and simply appear once they are checked.
    """
    seeded: list[dict] = []
    for entry in files:
        if path_key(str(entry["path"])) in known_paths:
            continue
        seed = sidecar_seed_item(entry)
        if seed:
            seed["_seeded"] = True
            seeded.append(seed)
    return seeded


def _merge_archive_results(
    saved_items: list[dict], fresh_items: list[dict], fresh_summary: dict, model_types: list[str] | None
) -> tuple[dict, list[dict]]:
    """Combine an archive pass over ``model_types`` with the saved archive results of the rest.

    As for last_check.json, items of a checked type come only from the fresh
    pass and the other types' are kept. The counts are made over the merged
    items; withoutInfo (weights without an info file) stays the pass's own,
    since it counts files of the folders this pass walked, not results.
    """
    checked_types = set(model_types or [])
    carried = [item for item in saved_items if checked_types and item.get("modelType") not in checked_types]
    items = carried + list(fresh_items)

    def count(status: str) -> int:
        return sum(1 for item in items if item.get("status") == status)

    summary = dict(fresh_summary or {})
    summary.update(
        total=len(items),
        resolved=count("ok"),
        withUpdates=sum(1 for item in items if item.get("hasUpdate")),
        notFound=count("not_found"),
        errors=count("error"),
    )
    return summary, items


def _model_stats(items: list) -> dict:
    """Each model's Civitai numbers by model id; the first item that has them wins."""
    stats: dict = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("modelId") or "")
        numbers = item.get("modelStats")
        if not model_id or model_id in stats or not isinstance(numbers, dict):
            continue
        entry = {key: numbers.get(key, 0) for key in _STAT_KEYS}
        for key in _STAT_TEXT_KEYS:
            value = numbers.get(key)
            entry[key] = value if isinstance(value, str) else ""
        bases = numbers.get("bases")
        entry["bases"] = [base for base in bases if isinstance(base, str)] if isinstance(bases, list) else []
        stats[model_id] = entry
    return stats
