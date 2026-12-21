from __future__ import annotations

import asyncio
import copy
from dataclasses import asdict
import functools
from datetime import datetime, timezone
import os
from urllib.parse import urlsplit
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterable, Optional

from aiohttp import web

from . import local_ai
from .archive import (
    archive_reference_path,
    drop_deleted_archive_items,
    folder_key,
    load_archive_items,
    load_archive_results,
    load_archive_summary,
    overlaps_model_root,
    save_archive_results,
)
from .check_records import rewrite_saved_paths, save_last_check, update_check_records
from .civitai_client import CivitaiClient, CivitaiRequestError
from .comfy_queue import (
    ComfyTextGenerator,
    NamingModelError,
    comfy_base_url,
    has_text_generation,
    find_naming_models,
    list_naming_models,
)
from .constants import (
    CACHE_SCHEMA_VERSION,
    INFO_SIDECAR_SUFFIX,
    SUPPORTED_MODEL_EXTENSIONS,
    SUPPORTED_MODEL_TYPES,
    USER_AGENT,
)
from .download_queue import MODEL_DOWNLOAD_JOB, DownloadQueue, DownloadRequest, run_queue
from .jobs import MATURE_MODES, NAMING_PHASE, RESULT_MODES, _normalize_cached_item_urls, move_key
from .model_actions import (
    EARLY_ACCESS_ERROR,
    INFO_GONE_ERROR,
    DownloadContext,
    delete_model,
    download_one,
    release_is_paid,
)
from .model_download import DownloadError, DownloadStopped
from .model_moves import (
    ARCHIVE_UNREACHABLE_ERROR,
    FILE_GONE_ERROR,
    INFO_ONLY_MOVE_ERROR,
    MOVE_BUSY_ERROR,
    MOVE_SOURCES,
    NAME_TAKEN_ERROR,
    NO_ARCHIVE_FOLDER_ERROR,
    NO_DRIVE_FOLDER_ERROR,
    NO_TRASH_MOVE_ERROR,
    NOT_IN_ARCHIVE_ERROR,
    NOT_IN_TYPE_FOLDER_ERROR,
    NOT_ON_DRIVE_ERROR,
    UNIDENTIFIED_MOVE_ERROR,
    MoveContext,
    archive_target,
    move_one,
    parts_under,
    taken_name,
    unarchive_target,
)
from .model_files import (
    MODEL_FOLDER_KEYS,
    folder_roots,
    lora_roots,
    missing_info,
    resolve_name,
    stem_files,
)
from .naming_ai import SYSTEM_PROMPT
from .naming_phase import NamingDeps, PhaseControl, naming_tasks, run_naming
from .naming_check import base_named_by, base_vocabulary, name_check_flags, needs_review, users_own_words, xl_is_base
from .naming_scheme import NameParts, assemble, cut_short, format_part, parse_stem
from .new_model import Library, LookupRefused, look, new_model_request, own_payload, propose
from . import path_identity
from .path_identity import path_key
from .release_files import owned_file, release_files
from .path_resolver import custom_path_problem, normalize_model_types, resolve_model_roots
from .rename_apply import (
    apply_steps,
    plan,
    recover,
    refresh_sidecar_title,
    rewrite_paths,
    send2trash_available,
    send_to_trash,
)
from .renamer import (
    RENAME_TYPES,
    _changed,
    _disk_stems,
    _mark_version_clashes,
    _names_from_files,
    _parts_flags,
    keep_own_names,
    mark_tag_choices,
    renamed_roots,
    run_dry_run,
    title_clash_models,
)
from .rename_folders import BEFORE_MOVE, OWN_NAME_REASONS, plan_moves, recheck_folder_flags, restore_moved_rows
from .rename_store import RenameLog
from .request_guard import THIS_PC_ERROR, guarded, this_pc_rejection
from . import source_links
from .fallback_http import FallbackHttp
from .hashing import HashCache, HashingCancelled, sha256_file
from .sidecar import info_sidecar_path, preview_path_for, preview_sidecar_path, read_data_file, read_json
from .updater_service import UpdaterService, sidecar_seed_item

try:
    from server import PromptServer
except ModuleNotFoundError:  # pragma: no cover - only outside ComfyUI
    PromptServer = None


_ROUTES_REGISTERED = False


# Refuse requests that did not come from the panel (see request_guard).
_guarded = guarded


def _this_pc_only(handler):
    """Wrap a route that changes files: only a browser on this PC may use it.

    See request_guard.this_pc_rejection. Refused before the request is read.
    """

    @functools.wraps(handler)
    async def wrapper(request):
        if this_pc_rejection(request):
            return web.json_response({"error": THIS_PC_ERROR}, status=403)
        return await handler(request)

    return wrapper


def register_routes(
    config_store,
    updater_service,
    job_manager,
    archive_store,
    *,
    decisions=None,
    base_codes=None,
    answer_cache=None,
    journal=None,
    dry_runs=None,
    release_names=None,
) -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return
    if PromptServer is None or not getattr(PromptServer, "instance", None):
        print("Civitai updater: PromptServer is not available, routes were not registered.")
        return

    routes = PromptServer.instance.routes

    @routes.get("/warp-studio/updater/config")
    @_guarded
    async def get_config(request):  # noqa: ARG001
        config = config_store.get_public()
        return web.json_response(
            {
                "config": config,
                "supportedModelTypes": list(SUPPORTED_MODEL_TYPES),
                # A folder on a sleeping or offline drive takes its time to answer.
                "effectiveRoots": await asyncio.to_thread(updater_service.get_effective_roots),
            }
        )

    archive_probe = ArchiveProbe()

    @routes.get("/warp-studio/updater/archive-status")
    @_guarded
    async def archive_status(request):
        # Read-only: the panel greys out what needs the archive drive while it is offline.
        folder = _archive_folder(config_store)
        return web.json_response({"folder": folder, "reachable": await archive_probe.reachable(folder)})

    @routes.post("/warp-studio/updater/config")
    @_guarded
    async def save_config(request):
        payload = await _read_json(request)
        incoming = _normalize_config_payload(payload)
        stored = config_store.get()
        # The folders decide where files may be written, moved or deleted: from
        # another machine they stay as they are, unread, and the rest is saved.
        elsewhere = _drop_folder_changes(incoming, stored) if this_pc_rejection(request) else []

        def refuse() -> list[str]:
            # Refused folders are left out and reported; the rest of the
            # settings (API key, other paths) are still saved.
            warnings = _drop_refused_custom_paths(incoming, stored.get("customPaths"))
            warnings += _drop_refused_archive_folder(
                incoming, stored.get("archiveFolder", ""), updater_service.get_effective_roots()
            )
            return warnings

        # The checks look at the disk, which may be a slow or sleeping drive.
        path_warnings = elsewhere + await asyncio.to_thread(refuse)
        updated = config_store.update(incoming)
        public = dict(updated)
        public["apiKey"] = ""
        public["hasApiKey"] = bool(updated.get("apiKey", "").strip())
        return web.json_response(
            {
                "config": public,
                "effectiveRoots": await asyncio.to_thread(updater_service.get_effective_roots),
                "pathWarnings": path_warnings,
            }
        )

    @routes.post("/warp-studio/updater/jobs/scan")
    @_guarded
    async def start_scan_job(request):
        payload = await _read_json(request)
        payload = _normalize_job_payload(payload)
        if interrupted_rename(journal, job_manager):
            # Files are half renamed: a scan would record their temporary names.
            return journal_pending_response(journal)
        job = job_manager.start(
            "scan",
            lambda progress, item, control: updater_service.run_scan(payload, progress, item, control),
        )
        if not job:
            return web.json_response({"error": "A job is already running."}, status=409)
        return web.json_response({"jobId": job.id})

    naming = None
    if None not in (decisions, base_codes, answer_cache, journal, release_names):
        naming = NamingDeps(
            decisions=decisions,
            base_codes=base_codes,
            answer_cache=answer_cache,
            journal=journal,
            release_names=release_names,
        )
    _register_check_routes(routes, config_store, updater_service, job_manager, naming=naming, journal=journal)

    @routes.get("/warp-studio/updater/jobs/active")
    @_guarded
    async def get_active_job(request):  # noqa: ARG001
        active = job_manager.get_active()
        if not active:
            return web.json_response({"job": None})
        return web.json_response({"job": active.as_dict(include_items=False)})

    @routes.get("/warp-studio/updater/jobs/{job_id}")
    @_guarded
    async def get_job(request):
        job_id = request.match_info.get("job_id", "")
        job = job_manager.get(job_id)
        if not job:
            return web.json_response({"error": "job not found"}, status=404)
        include_items = request.query.get("includeItems", "0").lower() in ("1", "true", "yes")
        return web.json_response(job.as_dict(include_items=include_items))

    @routes.get("/warp-studio/updater/jobs/{job_id}/items")
    @_guarded
    async def get_job_items(request):
        job_id = request.match_info.get("job_id", "")
        offset = _read_int_query(request, "offset", default=0, minimum=0, maximum=10_000_000)
        limit = _read_int_query(request, "limit", default=25, minimum=1, maximum=500)
        mode = request.query.get("mode", "").strip().lower() or None
        if mode is not None and mode not in RESULT_MODES:
            return web.json_response({"error": "invalid mode"}, status=400)
        model_types = _read_multi_query(request, "modelType")
        base_models = _read_multi_query(request, "baseModel")
        show_hidden = request.query.get("showHidden", "0").lower() in ("1", "true", "yes")
        sort = request.query.get("sort", "").strip().lower() or None
        group_by = request.query.get("groupBy", "").strip() or None
        then_by = request.query.get("thenBy", "").strip() or None
        collapsed = _read_multi_query(request, "collapsed")
        mature = request.query.get("mature", "").strip().lower()
        if mature not in MATURE_MODES:
            mature = str(config_store.get().get("matureMode") or "show")

        # Regrouping every item is heavy on a big library: off the event loop (get_items takes its own lock).
        result = await asyncio.to_thread(functools.partial(
            job_manager.get_items,
            job_id, offset=offset, limit=limit, mode=mode,
            model_types=model_types, base_models=base_models, sort=sort, show_hidden=show_hidden,
            group_by=group_by, then_by=then_by, mature=mature, collapsed=collapsed,
            find=request.query.get("find", "").strip(),
        ))
        if not result:
            return web.json_response({"error": "job not found"}, status=404)

        return web.json_response(
            {
                "jobId": job_id,
                "totalItems": result["total"],
                "offset": result["offset"],
                "limit": result["limit"],
                "mode": mode,
                "facets": result["facets"],
                "groups": result["groups"],
                "grouping": result["grouping"],
                "startsMidPrimary": result["startsMidPrimary"],
                "startsMidSecondary": result["startsMidSecondary"],
                "matureHidden": result["matureHidden"],
                "matureMode": result["matureMode"],
                "modeCounts": result["modeCounts"],
                "items": result["items"],
            }
        )

    @routes.post("/warp-studio/updater/archived-updates")
    @_guarded
    async def archive_updates(request):
        payload = await _read_json(request)
        model_id, version_ids = _normalize_archive_payload(payload)
        if not model_id or not version_ids:
            return web.json_response({"error": "modelId and versionIds are required"}, status=400)
        archived = archive_store.archive(model_id, version_ids)
        return web.json_response({"modelId": model_id, "archivedVersionIds": archived})

    @routes.post("/warp-studio/updater/archived-updates/restore")
    @_guarded
    async def restore_updates(request):
        payload = await _read_json(request)
        model_id, version_ids = _normalize_archive_payload(payload)
        if not model_id or not version_ids:
            return web.json_response({"error": "modelId and versionIds are required"}, status=400)
        archived = archive_store.restore(model_id, version_ids)
        return web.json_response({"modelId": model_id, "archivedVersionIds": archived})

    @routes.post("/warp-studio/updater/jobs/{job_id}/pause")
    @_guarded
    async def pause_job(request):
        job_id = request.match_info.get("job_id", "")
        existing = job_manager.get(job_id)
        if _unpausable(existing):
            # A paused stream times out on the server's side and the download is lost.
            return web.json_response({"error": _PAUSE_ERRORS[existing.type]}, status=409)
        job = job_manager.pause(job_id)
        if not job:
            return web.json_response({"error": "job not found"}, status=404)
        return web.json_response(job.as_dict(include_items=False))

    @routes.post("/warp-studio/updater/jobs/{job_id}/resume")
    @_guarded
    async def resume_job(request):
        job_id = request.match_info.get("job_id", "")
        job = job_manager.resume(job_id)
        if not job:
            return web.json_response({"error": "job not found"}, status=404)
        return web.json_response(job.as_dict(include_items=False))

    @routes.post("/warp-studio/updater/jobs/{job_id}/stop")
    @_guarded
    async def stop_job(request):
        job_id = request.match_info.get("job_id", "")
        job = job_manager.cancel(job_id)
        if not job:
            return web.json_response({"error": "job not found"}, status=404)
        return web.json_response(job.as_dict(include_items=False))

    _register_source_routes(routes, config_store, job_manager)

    if None not in (decisions, base_codes, answer_cache, journal):
        _register_rename_routes(
            routes, config_store, job_manager, decisions, base_codes, answer_cache, journal, dry_runs
        )
        _register_model_action_routes(
            routes,
            config_store,
            job_manager,
            decisions,
            base_codes,
            answer_cache,
            journal,
            updater_service=updater_service,
            release_names=release_names,
        )
    else:
        print(
            "Civitai updater: the renamer's stores are missing, so its routes and the"
            " download routes were not registered."
        )

    _ROUTES_REGISTERED = True
    print("Civitai updater: routes registered")


async def _read_json(request) -> dict:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        payload = {}
    if not isinstance(payload, dict):
        return {}
    return payload


def _normalize_job_payload(payload: dict) -> dict:
    model_types = normalize_model_types(payload.get("modelTypes"))
    return {
        "modelTypes": model_types,
        "includeCustomPaths": bool(payload.get("includeCustomPaths", True)),
        "refetchMetadata": bool(payload.get("refetchMetadata", False)),
        "forceRehash": bool(payload.get("forceRehash", False)),
        "includeArchive": payload.get("includeArchive") is True,
    }


def _normalize_config_payload(payload: dict) -> dict:
    incoming = {}

    if "apiKey" in payload:
        key = payload.get("apiKey")
        incoming["apiKey"] = key if isinstance(key, str) else ""

    if "cacheTtlMinutes" in payload:
        incoming["cacheTtlMinutes"] = payload.get("cacheTtlMinutes")
    if "requestTimeoutSeconds" in payload:
        incoming["requestTimeoutSeconds"] = payload.get("requestTimeoutSeconds")
    if "maxRetries" in payload:
        incoming["maxRetries"] = payload.get("maxRetries")
    if "requestDelayMs" in payload:
        incoming["requestDelayMs"] = payload.get("requestDelayMs")
    if "useComfyPaths" in payload:
        incoming["useComfyPaths"] = bool(payload.get("useComfyPaths"))
    if "useExtraModelPaths" in payload:
        incoming["useExtraModelPaths"] = bool(payload.get("useExtraModelPaths"))
    if "useCustomPaths" in payload:
        incoming["useCustomPaths"] = bool(payload.get("useCustomPaths"))
    if "treatSidecarsAsInstalled" in payload:
        incoming["treatSidecarsAsInstalled"] = bool(payload.get("treatSidecarsAsInstalled"))
    if "matureMode" in payload:
        incoming["matureMode"] = payload.get("matureMode")
    for key in ("namingModel", "namingServerUrl", "namingServerModel", "llamaServerPath", "llamaModelPath"):
        if key in payload:
            value = payload.get(key)
            incoming[key] = value.strip() if isinstance(value, str) else ""

    # Preview fallback settings; ConfigStore validates and trims them.
    if "fallbackCivarchive" in payload:
        incoming["fallbackCivarchive"] = bool(payload.get("fallbackCivarchive"))
    for key in ("fallbackHuggingFace", "fallbackAiToolkitFolders"):
        if key in payload:
            incoming[key] = _normalize_paths_value(payload.get(key))
    if "fallbackOwnCreator" in payload:
        creator = payload.get("fallbackOwnCreator")
        incoming["fallbackOwnCreator"] = creator if isinstance(creator, str) else ""

    if "archiveFolder" in payload:
        archive_folder = payload.get("archiveFolder")
        incoming["archiveFolder"] = archive_folder.strip() if isinstance(archive_folder, str) else ""

    if "customPaths" in payload:
        custom = payload.get("customPaths")
        if isinstance(custom, dict):
            # Only normalize the model types the client actually sent —
            # filling in missing types as [] would silently wipe their
            # stored custom paths on every settings sync.
            cleaned = {}
            for model_type in SUPPORTED_MODEL_TYPES:
                if model_type in custom:
                    cleaned[model_type] = _normalize_paths_value(custom[model_type])
            if cleaned:
                incoming["customPaths"] = cleaned

    return incoming


def _normalize_paths_value(entries) -> list[str]:
    if isinstance(entries, str):
        raw_parts = entries.replace(";", "\n").splitlines()
        return [item.strip() for item in raw_parts if item.strip()]
    if isinstance(entries, list):
        return [item.strip() for item in entries if isinstance(item, str) and item.strip()]
    return []


FOLDER_SETTINGS = {
    "customPaths": "Custom model folders",
    "archiveFolder": "The archive folder",
    "fallbackAiToolkitFolders": "The ai-toolkit folders",
    # A program to start, and where questions are sent: like the folders, only this PC decides.
    "namingServerUrl": "The local AI server's address",
    "llamaServerPath": "The llama.cpp program",
    "llamaModelPath": "The llama.cpp model",
}


def _folder_setting_key(value):
    """A folder setting as the drive sees it: order, case on Windows and trailing separators don't count."""
    if isinstance(value, str):
        return folder_key(value.strip()) if value.strip() else ""
    if isinstance(value, list):
        return sorted(folder_key(item.strip()) for item in value if isinstance(item, str) and item.strip())
    if isinstance(value, dict):
        keys = {str(name): _folder_setting_key(entries) for name, entries in value.items()}
        return {name: entries for name, entries in keys.items() if entries}
    return None


def _drop_folder_changes(incoming: dict, stored: dict) -> list[str]:
    """Remove every folder setting from a request from another machine; a message for each it would change.

    The stored folders stay exactly as they are, even when the request spells them
    another way, and nothing of the request's is looked at on the disk.
    """
    warnings = []
    for name, label in FOLDER_SETTINGS.items():
        if name not in incoming:
            continue
        if _folder_setting_key(incoming.pop(name)) != _folder_setting_key(stored.get(name)):
            warnings.append(f"{label} can only be changed on the PC running ComfyUI.")
    return warnings


def _drop_refused_custom_paths(incoming: dict, stored_paths=None) -> list[str]:
    """Remove newly added custom paths that may not become scan roots.

    Paths already in the stored config are kept as they are: the panel sends
    the whole list on every settings sync, and a folder that went missing (an
    unplugged drive) must not be dropped from it. Scans skip those anyway.
    Returns a message for each removed path.
    """
    custom_paths = incoming.get("customPaths")
    if not isinstance(custom_paths, dict):
        return []
    known = set()
    if isinstance(stored_paths, dict):
        for entries in stored_paths.values():
            if isinstance(entries, list):
                known.update(path_key(str(entry).strip()) for entry in entries)
    warnings = []
    for model_type, entries in custom_paths.items():
        kept = []
        for entry in entries:
            problem = None if path_key(entry.strip()) in known else custom_path_problem(entry)
            if problem:
                warnings.append(f"Custom {model_type} folder {entry} was not saved: {problem}")
            else:
                kept.append(entry)
        custom_paths[model_type] = kept
    return warnings


def _drop_refused_archive_folder(incoming: dict, stored_folder: str = "", model_roots=None) -> list[str]:
    """Remove a newly set archive folder that is not a real, absolute folder apart from the model folders.

    ``model_roots`` are the effective roots by type: an archive that is one of
    them, lies inside one or holds one would be written to. Like the custom
    paths, the stored value is kept as it is: the panel sends every setting on
    each sync, and an archive drive that is unplugged must not be forgotten.
    An empty value (no archive) is always allowed.
    """
    folder = incoming.get("archiveFolder")
    if not isinstance(folder, str) or not folder.strip():
        return []
    # Compared as the saved archive results are, so "Z:\models\" is still "Z:\models".
    stored = str(stored_folder or "").strip()
    if stored and folder_key(folder.strip()) == folder_key(stored):
        return []
    problem = custom_path_problem(folder)
    if not problem and model_roots and overlaps_model_root(folder, model_roots):
        problem = "it overlaps a model folder."
    if not problem:
        return []
    del incoming["archiveFolder"]
    return [f"Archive folder {folder} was not saved: {problem}"]


def _cached_check_items(cache_data) -> list[dict]:
    """Return the items of a cached check, or nothing for a missing or outdated cache."""
    if not isinstance(cache_data, dict):
        return []
    if int(cache_data.get("schemaVersion") or 0) != CACHE_SCHEMA_VERSION:
        return []
    return [item for item in cache_data.get("items", []) or [] if isinstance(item, dict)]


def _seed_items_from_cache(cache_data) -> list[dict]:
    """Build provisional seed items from a cached check for a new job.

    Each item is marked ``_seeded`` so the job can replace it once the file is
    re-checked. An empty list is returned for missing or outdated caches.
    """
    return _as_seeds(_cached_check_items(cache_data))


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
        for item in _cached_check_items(cache_data)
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


def _read_int_query(request, key: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(request.query.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _read_multi_query(request, key: str) -> list[str] | None:
    values = [value.strip() for value in request.query.getall(key, []) if value and value.strip()]
    return values if values else None


def _normalize_archive_payload(payload: dict) -> tuple[str, list[str]]:
    model_id = str(payload.get("modelId") or "").strip()
    raw_version_ids = payload.get("versionIds")
    version_ids = []
    if isinstance(raw_version_ids, list):
        normalized = set()
        for version_id in raw_version_ids:
            if version_id is None:
                continue
            cleaned = str(version_id).strip()
            if cleaned:
                normalized.add(cleaned)
        version_ids = sorted(normalized)
    return model_id, version_ids


# --- the check and its saved results ---------------------------------------------

ARCHIVE_OVERLAP_ERROR = "The archive folder overlaps a model folder."
_STAT_KEYS = ("downloads", "likes", "comments", "tipped", "versions")
_STAT_TEXT_KEYS = ("creatorImage", "category")


def _archive_folder(config_store) -> str:
    return str(config_store.get().get("archiveFolder") or "").strip()


def _reachable(folder: Path) -> bool:
    try:
        return folder.is_dir()
    except OSError:
        return False


ARCHIVE_PROBE_SECONDS = 3.0


class ArchiveProbe:
    """Whether the archive folder answers, asked off the event loop within a time limit.

    A network drive that sleeps or is unplugged can take long to answer: past the
    limit it counts as offline. A probe still running is shared, not started again,
    so a panel that asks often never stacks threads behind a silent drive.
    """

    def __init__(self, *, seconds: float = ARCHIVE_PROBE_SECONDS) -> None:
        self.seconds = seconds
        self._running: dict[str, asyncio.Future] = {}

    async def reachable(self, folder: str) -> bool:
        if not folder:
            return False
        loop = asyncio.get_running_loop()
        key = os.path.normcase(folder)
        running = self._running.get(key)
        if running is None or running.done() or running.get_loop() is not loop:
            running = asyncio.ensure_future(asyncio.to_thread(_reachable, Path(folder)))
            self._running[key] = running
        try:
            return bool(await asyncio.wait_for(asyncio.shield(running), self.seconds))
        except asyncio.TimeoutError:
            return False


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


def naming_setup(config: dict, journal) -> tuple[dict, Optional[Callable], str]:
    """The renamer's status, a maker of its AI (``make(should_stop)``) and the name its answers are saved under.

    No maker and "" when none is usable. Reads every text encoder's header or asks the
    user's AI server: not on the event loop. What the maker makes blocks on ComfyUI's
    own server: only for a job thread.
    """
    local = config.get("namingModel") in local_ai.KINDS
    models = [] if local else list_naming_models()
    status = rename_status(config, has_text_generation(), models, journal)
    if not status["available"]:
        return status, None, ""
    if local:
        model, problem = local_ai.find_model(config)

        def make(should_stop):
            return local_ai.LocalAIGenerator(
                comfy_base_url(), model, SYSTEM_PROMPT, problem=problem, should_stop=should_stop
            )

        return status, make, f"{config['namingModel']}:{model}"
    clip = _matching_model(config.get("namingModel", ""), models)
    return (
        status,
        lambda should_stop: ComfyTextGenerator(comfy_base_url(), clip, SYSTEM_PROMPT, should_stop=should_stop),
        clip,
    )


def naming_generator(config: dict, journal, should_stop) -> tuple[Optional[ComfyTextGenerator], str]:
    """The AI that names releases, with the name of its model; ``(None, "")`` when none is usable."""
    _status, make, clip = naming_setup(config, journal)
    return (make(should_stop), clip) if make else (None, "")


def _run_naming_phase(
    naming, config_store, updater_service, job_manager, client, control, progress, rows, archive_folder, job_summary
) -> None:
    """Name the releases the check found new, with the check's own client, and note it in the summary.

    Nothing runs, and no phase is set, when there is nothing to name. The phase starts
    before the AI is looked for, and ends at once when there is none.
    """

    def archive_reference(model_path: str, model_type: str) -> Optional[Path]:
        if not archive_folder:
            return None
        type_roots = {
            name: [Path(path) for path in paths]
            for name, paths in updater_service.get_effective_roots([model_type]).items()
        }
        return archive_reference_path(Path(archive_folder), Path(model_path), model_type, type_roots)

    tasks = naming_tasks(
        job_manager.naming_cards(rows),
        named=naming.release_names.has,
        archive_reference=archive_reference,
    )
    if not tasks:
        return
    phase = PhaseControl(control)
    # Looking for the AI reads every text encoder's header: a Stop meanwhile ends only the
    # naming, not the check. The button counts the releases from here on.
    job_manager.set_phase(control.job_id, NAMING_PHASE)
    progress(0, sum(len(task.version_ids) for task in tasks), "")
    try:
        generator, clip = naming_generator(config_store.get(), naming.journal, phase.is_cancelled)
        if generator is None:
            return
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
        job_manager.set_phase(control.job_id, "")
    job_summary["naming"] = {"named": result["named"], "total": result["total"]}
    if result["error"]:
        job_summary["namingError"] = result["error"]


def _register_check_routes(routes, config_store, updater_service, job_manager, naming=None, journal=None) -> None:
    if journal is None and naming is not None:
        journal = naming.journal

    @routes.post("/warp-studio/updater/jobs/check-updates")
    @_guarded
    async def start_check_updates_job(request):
        payload = await _read_json(request)
        payload = _normalize_job_payload(payload)

        data_dir = config_store.data_dir
        cache_path = data_dir / "last_check.json"
        archive_folder = _archive_folder(config_store)

        # Seed the job with the previous check's results so the panel keeps
        # showing them (marked provisional) while models are re-checked. Every
        # cached item is carried, not just the requested types: a check of one
        # type must not make the other types vanish from the panel.
        cache_data = await asyncio.to_thread(read_data_file, cache_path)
        seed_items = _seed_items_from_cache(cache_data)
        seeded_paths = {path_key(str(item.get("modelPath") or "")) for item in seed_items}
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
            client = updater_service.make_client(lambda: control.is_cancelled() or control.phase_stopped())

            def sync_seeds(files):
                # Without a previous check there is nothing stale to correct.
                if not seed_items:
                    return
                current_paths = {path_key(str(entry["path"])) for entry in files}
                job_manager.sync_seeds_with_disk(
                    control.job_id,
                    payload["modelTypes"],
                    current_paths,
                    _seed_items_for_new_files(files, seeded_paths),
                )

            summary, items = updater_service.run_check_updates(
                payload, progress, item_cb, control, files_callback=sync_seeds,
                client=client,
            )
            # A check of a subset of types replaces only that subset in the
            # cache; the previous results for the other types are kept, so
            # the panel and the file-change detection still cover the whole
            # library.
            items = _merge_check_items(cache_data, items, payload.get("modelTypes"))
            summary = job_manager.summarize_check_items(summary, items)
            summary["total"] = len(items)
            if not control.is_cancelled():
                save_last_check(data_dir, {
                    "schemaVersion": CACHE_SCHEMA_VERSION,
                    "checkedAt": datetime.now(timezone.utc).isoformat(),
                    "summary": summary,
                    "items": items,
                })

            # The archive comes after the drive, and only once the drive's
            # check ran to its end. Its results never go into last_check.json.
            job_summary = dict(summary)
            # A check that doesn't run the pass (plain, or the archive unreachable) ends with the saved rows.
            archive_items = saved_archive_items
            if payload["includeArchive"] and archive_folder and not control.is_cancelled():
                archive_root = Path(archive_folder)
                if overlaps_model_root(archive_folder, updater_service.get_effective_roots()):
                    # The model folders changed since it was saved: the pass would read a model
                    # folder as the archive. Its last results stay.
                    job_summary["archiveError"] = ARCHIVE_OVERLAP_ERROR
                elif not _reachable(archive_root):
                    # An unplugged drive: its last results stay.
                    job_summary["archiveError"] = ARCHIVE_UNREACHABLE_ERROR
                else:
                    archive_summary, fresh_items = updater_service.run_archive_check(
                        payload, progress, item_cb, control,
                        archive_root=archive_root, client=client,
                    )
                    if archive_summary.get("archiveError"):
                        # Nothing was looked up (no model folders in it): its last results stay.
                        job_summary["archiveError"] = archive_summary["archiveError"]
                    # A stopped pass saves nothing, so a reload shows the saved results; like a
                    # stopped check, the job keeps what it gathered (the job ignores what a
                    # cancelled runner returns).
                    elif not control.is_cancelled():
                        archive_summary, archive_items = _merge_archive_results(
                            saved_archive_items, fresh_items, archive_summary, payload["modelTypes"]
                        )
                        save_archive_results(data_dir, archive_folder, archive_summary, archive_items)
            if archive_folder and not control.is_cancelled():
                # A deleted or moved archive row lasts until this check, which has now looked.
                drop_deleted_archive_items(data_dir, archive_folder)
            archive_info = load_archive_summary(data_dir, archive_folder)
            if archive_info:
                # Counted as the Updates list shows them: after Hide, and not when on the drive.
                archive_info["withUpdates"] = job_manager.archived_update_count(items + list(archive_items))
                job_summary["archive"] = archive_info
            if naming is not None and not control.is_cancelled():
                _run_naming_phase(
                    naming, config_store, updater_service, job_manager, client, control, progress,
                    items + list(archive_items), archive_folder, job_summary,
                )
            return job_summary, items + list(archive_items)

        # A plain check never re-checks the archived rows: they join as they are, not as
        # seeds, so their cards don't look provisional for the whole check.
        archive_rows = (
            _as_seeds(saved_archive_items)
            if payload["includeArchive"]
            else [dict(item) for item in saved_archive_items]
        )
        # Asked after the last await, so nothing can leave files half renamed before the start.
        if interrupted_rename(journal, job_manager):
            # The check would save the temporary names as the library.
            return journal_pending_response(journal)
        job_ref = job_manager.start("check-updates", runner, seed_items=seed_items + archive_rows)
        if not job_ref:
            return web.json_response({"error": "A job is already running."}, status=409)
        return web.json_response({"jobId": job_ref.id})

    @routes.get("/warp-studio/updater/last-check")
    @_guarded
    async def get_last_check(request):  # noqa: ARG001
        active = job_manager.get_active()
        # A download, scan or rename dry run is not a check in progress.
        if active is not None and active.type == "check-updates":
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

        cache_path = config_store.data_dir / "last_check.json"
        data = await asyncio.to_thread(read_data_file, cache_path)
        # The inspection walks every model root on disk — keep it off the
        # server event loop so large libraries don't stall other requests.
        current_paths, sidecar_warnings = await asyncio.to_thread(
            updater_service.inspect_current_files
        )
        if not data:
            return web.json_response({"data": None, "sidecarWarnings": sidecar_warnings})
        if int(data.get("schemaVersion") or 0) != CACHE_SCHEMA_VERSION:
            return web.json_response(
                {"data": None, "cacheInvalid": True, "sidecarWarnings": sidecar_warnings}
            )
        data_dir = config_store.data_dir
        archive_folder = _archive_folder(config_store)
        archive_items, archive_info = await asyncio.to_thread(load_archive_results, data_dir, archive_folder)
        job = job_manager.load_cached_check(data, extra_items=archive_items)
        if archive_info:
            # Counted as the Updates list shows them: after Hide, and not when on the drive.
            archive_info["withUpdates"] = await asyncio.to_thread(job_manager.archived_update_count, job.items)

        # Files on D only: the archive's rows are not in last_check.json.
        cached_paths = {
            path_key(str(item.get("modelPath", "")))
            for item in data.get("items", [])
            if item.get("modelPath") and not item.get("deleted")
        }
        added = len(current_paths - cached_paths)
        removed = len(cached_paths - current_paths)

        return web.json_response({
            "sidecarWarnings": sidecar_warnings,
            "data": {
                "jobId": job.id,
                "checkedAt": data.get("checkedAt", ""),
                "summary": data.get("summary", {}),
                "itemCount": len(data.get("items", [])),
                "inProgress": False,
                "filesChanged": added + removed > 0,
                "filesAdded": added,
                "filesRemoved": removed,
                "archive": archive_info or None,
            }
        })

    @routes.get("/warp-studio/updater/model-stats")
    @_guarded
    async def get_model_stats(request):  # noqa: ARG001
        data_dir = config_store.data_dir
        archive_folder = _archive_folder(config_store)

        def collect() -> dict:
            # D's results first: for a model in both, D's numbers win.
            items = _cached_check_items(read_data_file(data_dir / "last_check.json"))
            return _model_stats(items + load_archive_items(data_dir, archive_folder))

        return web.json_response({"stats": await asyncio.to_thread(collect)})


# --- the model renamer ---------------------------------------------------------

RENAME_DRY_RUN_JOB = "rename-dry-run"
RENAME_APPLY_JOB = "rename-apply"
NAMING_MODEL_DOWNLOAD_JOB = "naming-model-download"
NAMING_MODEL_URL = (
    "https://huggingface.co/Comfy-Org/Qwen3.5/resolve/main/text_encoders/qwen3.5_9b_int8_convrot.safetensors"
)
NAMING_MODEL_FILENAME = "qwen3.5_9b_int8_convrot.safetensors"
RENAME_REASON_NO_TEXTGEN = "This ComfyUI has no Generate Text node. Update ComfyUI to use the renamer."
RENAME_REASON_NO_MODEL = "Choose a naming model in the settings, or download one."
JOURNAL_PENDING_ERROR = "An earlier rename was interrupted. Finish or undo it first."
STALE_DRY_RUN_ERROR = "These rows were already applied. Run a new dry run."
DRY_RUN_ACTIVE_ERROR = "Wait for the dry run to finish."
JOB_RUNNING_ERROR = "A job is already running."
# What holds the job slot, for the short file-changing routes that are not jobs (JobManager.hold).
RENAME_RECOVERY_HOLD = "rename-recovery"
RENAME_DECISION_HOLD = "rename-decision"
RENAME_BASE_CODE_HOLD = "rename-base-code"
DELETE_HOLD = "delete"
SOURCE_HOLD = "link-source"
CHECK_JOB = "check-updates"
DOWNLOAD_PAUSE_ERROR = "The naming model download cannot be paused. Stop it to cancel; it then starts over."
ERROR_TEXT_LIMIT = 300
_NAMED_STATUSES = ("change", "unchanged")
_MB = 1024 * 1024


def interrupted_rename(journal, job_manager) -> bool:
    """An interrupted rename waits for Finish or Undo. A running apply or recovery
    holds the journal too: that is the busy slot, which the job's start reports."""
    if journal is None or journal.pending() is None:
        return False
    return job_manager.get_active() is None and job_manager.held_by() is None


def journal_pending_response(journal):
    return web.json_response({"error": JOURNAL_PENDING_ERROR, "journal": _journal_status(journal)}, status=409)


def _register_source_routes(routes, config_store, job_manager) -> None:
    """Choose source: the same file found by its hash on Civitai and Hugging Face, and linking one."""

    def _source_file(payload) -> tuple[Optional[Path], Optional[dict], Optional[web.Response]]:
        """The weights a sources request names, with their check row when there is one.

        A card of Updates or Issues names a file its job listed (jobId, path); a
        Gallery card names it as the library does (name, kind), found only inside
        ComfyUI's folders for that kind, as Delete finds it.
        """
        name, kind = payload.get("name"), payload.get("kind") or "loras"
        if isinstance(name, str) and name.strip():
            if kind not in MODEL_FOLDER_KEYS:
                return None, None, web.json_response({"error": "kind must be one of " + ", ".join(MODEL_FOLDER_KEYS)}, status=400)
            path = resolve_name(folder_roots(kind), name.strip())
            if path is None:
                return None, None, web.json_response({"error": "No such model file in ComfyUI's folders."}, status=404)
            rows = _cached_check_items(read_data_file(config_store.data_dir / "last_check.json"))
            item = next((r for r in rows if isinstance(r, dict) and _same_path(str(r.get("modelPath") or ""), str(path))), None)
            kinds = {"loras": "lora", "embeddings": "embedding", "checkpoints": "checkpoint", "diffusion_models": "unet"}
            return path, item or {"modelType": kinds.get(kind, kind)}, None
        job_id, wanted = payload.get("jobId"), payload.get("path")
        if not isinstance(job_id, str) or not job_id.strip() or not isinstance(wanted, str) or not wanted.strip():
            return None, None, web.json_response({"error": "A listed file (jobId and path) or a library file (name and kind) is required"}, status=400)
        job = job_manager.get(job_id.strip())
        if job is None:
            return None, None, web.json_response({"error": "job not found"}, status=404)
        entry = _job_entry(job, wanted)
        if entry is None:
            return None, None, web.json_response({"error": "That file is not in these results."}, status=400)
        listed, item = entry
        path = Path(item.get("filePath") or listed)
        if item.get("archived") or item.get("metadataOnly") or item.get("deleted") or not path.is_file():
            return None, None, web.json_response({"error": "Only a model file on this drive can get a source."}, status=400)
        return path, item, None

    def _sources_http(should_stop=None) -> FallbackHttp:
        timeout = int(config_store.get().get("requestTimeoutSeconds", 30))
        return FallbackHttp(timeout_seconds=timeout, should_stop=should_stop)

    @routes.post("/warp-studio/updater/sources/find")
    @_guarded
    @_this_pc_only
    async def find_sources(request):
        # The same file on Civitai and Hugging Face, by its SHA256: the card's Source dialog.
        path, _item, problem = await asyncio.to_thread(_source_file, await _read_json(request))
        if problem:
            return problem

        gone = threading.Event()

        def unwanted() -> bool:
            return gone.is_set() or getattr(request, "transport", True) is None

        def work():
            info = read_json(info_sidecar_path(path))
            sha = _file_sha(path, config_store.data_dir, unwanted)
            client = _civitai_client(config_store.get(), should_stop=unwanted)
            http = _sources_http(unwanted)
            terms = source_links.search_terms(path.name, info)
            on_civitai = source_links.civitai_matches(client, sha, terms)
            descriptions = []
            for model_id in dict.fromkeys(match["modelId"] for match in on_civitai):
                try:
                    model = client.get_model(model_id)
                except CivitaiRequestError:
                    continue  # only its links to Hugging Face are missed
                if isinstance(model, dict) and isinstance(model.get("description"), str):
                    descriptions.append(model["description"])
            authors = config_store.get().get("fallbackHuggingFace") or []
            repos = source_links.hf_repo_guesses(http, terms, descriptions, authors)
            on_hf = source_links.hf_matches(http, sha, repos)
            matches = source_links.as_payload(source_links.mark_current(on_civitai + on_hf, info))
            return {"sha256": sha, "matches": matches, "searched": {"names": terms, "repos": repos}}

        try:
            return web.json_response(await asyncio.to_thread(work))
        except HashingCancelled:
            return web.json_response({"error": "Stopped"}, status=409)  # nobody reads it
        except OSError as exc:
            return web.json_response({"error": _short_error(f"{path.name} could not be read: {exc}")}, status=500)
        except CivitaiRequestError as exc:
            return web.json_response({"error": str(exc)}, status=502)
        finally:
            gone.set()  # the dialog was closed: stop hashing and asking

    @routes.post("/warp-studio/updater/sources/link")
    @_guarded
    @_this_pc_only
    async def link_source(request):
        # Write the chosen listing into the file's info file, once it is checked to hold the file.
        payload = await _read_json(request)
        path, item, problem = await asyncio.to_thread(_source_file, payload)
        if problem:
            return problem
        url = payload.get("url")
        target = source_links.parse_source_url(url if isinstance(url, str) else "")
        if target is None:
            return web.json_response({"error": "Paste a link to a Civitai model or version, or a Hugging Face repo or file."}, status=400)

        def work():
            sha = _file_sha(path, config_store.data_dir)
            client = _civitai_client(config_store.get())
            source_links.write_link(
                client=client, http=_sources_http(), target=target, sha=sha, url=url.strip(),
                info_path=info_sidecar_path(path), preview_path=preview_sidecar_path(path), file_name=path.name,
            )
            fresh = UpdaterService(config_store).check_one(client, path, str(item.get("modelType") or ""))
            # A link is no download: the row keeps its check's stamp, or Updates says Downloaded.
            if item.get("lastCheckedAt"):
                fresh["lastCheckedAt"] = item["lastCheckedAt"]
            update_check_records(job_manager, config_store.data_dir, remove=[], add=[fresh])
            return fresh

        # No check or rename may rewrite or move the file while its info file is written.
        hold = job_manager.hold(SOURCE_HOLD)
        if hold is None:
            return web.json_response({"error": JOB_RUNNING_ERROR}, status=409)
        try:
            fresh = await in_held_thread(hold, work)
        except source_links.LinkRefused as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except OSError as exc:
            return web.json_response({"error": _short_error(f"The source could not be saved: {exc}")}, status=500)
        except CivitaiRequestError as exc:
            return web.json_response({"error": str(exc)}, status=502)
        finally:
            hold.release()
        return web.json_response({"item": fresh})


def _register_rename_routes(
    routes, config_store, job_manager, decisions, base_codes, answer_cache, journal, dry_runs=None
) -> None:
    # Dry runs made before the last apply or recovery: their old stems may now name other files.
    applied_jobs: set = set()
    rename_log = RenameLog(config_store.data_dir)
    if dry_runs is not None:
        restore_last_dry_run(job_manager, dry_runs, applied_jobs)

    async def persist_stale() -> Optional[str]:
        """Files are moving: the saved dry run stays read-only after a restart too.

        Returns a warning for the panel when that could not be saved (see DryRunStore.mark_applied).
        """
        if dry_runs is None:
            return None
        return await asyncio.to_thread(dry_runs.mark_applied)

    def busy():
        return web.json_response({"error": JOB_RUNNING_ERROR}, status=409)

    def refused(problem):
        status, message = problem
        return web.json_response({"error": message}, status=status)

    def journal_pending():
        return journal_pending_response(journal)

    def dry_run_job(job_id: str):
        job = job_manager.get(job_id) if job_id else None
        return job if job is not None and job.type == RENAME_DRY_RUN_JOB else None

    @routes.get("/warp-studio/updater/rename/status")
    @_guarded
    async def get_rename_status(request):  # noqa: ARG001
        # Reads every text encoder's header: off the event loop.
        found = await asyncio.to_thread(find_naming_models)
        status = rename_status(config_store.get(), has_text_generation(), list(found), journal, base_codes=base_codes)
        status["weakNamingModels"] = [name for name, weak in found.items() if weak]
        # The dry run saved across restarts, for a panel that has no dry run of its own to show.
        status["lastDryRun"] = dry_runs.job_id() if dry_runs is not None else None
        return web.json_response(status)

    @routes.post("/warp-studio/updater/jobs/rename-dry-run")
    @_guarded
    async def start_rename_dry_run(request):  # noqa: ARG001
        if job_manager.get_active() or job_manager.held_by():
            return busy()
        if journal.pending() is not None:
            return journal_pending()
        config = config_store.get()
        status, make_generator, naming_model = await asyncio.to_thread(naming_setup, config, journal)
        if make_generator is None:
            return web.json_response({"error": status["reason"]}, status=409)

        def runner(progress, emit, control):
            roots = resolve_model_roots(config, list(RENAME_TYPES), include_custom_paths=True)
            client = _civitai_client(config, should_stop=control.is_cancelled)
            generator = make_generator(control.is_cancelled)
            try:
                return run_dry_run(
                    roots,
                    client,
                    generator,
                    decisions=decisions,
                    base_codes=base_codes,
                    cache=answer_cache,
                    clip_name=naming_model,
                    progress=progress,
                    emit=emit,
                    control=control,
                )
            except NamingModelError as exc:
                # ComfyUI's rejection lists every file it has; the panel gets the start.
                raise RuntimeError(_short_error(str(exc))) from exc

        on_complete = save_finished_dry_run(dry_runs) if dry_runs is not None else None
        job = job_manager.start(RENAME_DRY_RUN_JOB, runner, on_complete=on_complete)
        if not job:
            return busy()
        return web.json_response({"jobId": job.id})

    @routes.get("/warp-studio/updater/rename/rows")
    @_guarded
    async def get_rename_rows(request):
        job = dry_run_job(request.query.get("jobId", "").strip())
        if job is None:
            return web.json_response({"error": "job not found"}, status=404)
        return web.json_response(rename_rows_payload(job, applied_jobs))

    @routes.post("/warp-studio/updater/rename/decision")
    @_guarded
    async def save_rename_decision(request):
        payload = _normalize_decision_payload(await _read_json(request))
        model_id = payload.get("modelId", "")
        # A file's own choice (the tag of a file whose old code two types shared): it needs no model.
        tag_choice = not model_id and bool(payload.get("fileKey")) and (
            "tag" in payload or payload.get("askAgain") is True
        )
        if not payload.get("jobId") or not (model_id or tag_choice):
            return web.json_response({"error": "jobId and modelId of a dry run are required"}, status=400)
        job = job_manager.get(payload["jobId"])
        # Any active job refuses: the dry run is still changing its rows, an apply is moving files.
        problem = rename_job_problem(job, active_job=job_manager.get_active(), applied=applied_jobs)
        if problem:
            return refused(problem)
        rows = job.items
        if tag_choice:
            file_rows = [row for row in rows if str(row.get("fileKey") or "") == payload["fileKey"]]
            problem_text = _tag_problem(payload, file_rows, base_codes.old_codes())
            if problem_text:
                return web.json_response({"error": problem_text}, status=400)
            hold = job_manager.hold(RENAME_DECISION_HOLD)
            if hold is None:
                return busy()
            try:
                return await edit_tag(payload, job, rows, file_rows, hold)
            finally:
                hold.release()
        model_rows = [row for row in rows if str(row.get("modelId")) == model_id]
        if not model_rows:
            return web.json_response({"error": "no rows of that model in this dry run"}, status=404)
        problem_text = _decision_problem(payload, model_rows)
        if problem_text:
            return web.json_response({"error": problem_text}, status=400)
        # Held until the rows are saved: an Apply from another tab would otherwise lock
        # rows this edit is still changing (it awaits the disk in between).
        hold = job_manager.hold(RENAME_DECISION_HOLD)
        if hold is None:
            return busy()
        try:
            return await edit_rows(payload, job, rows, model_rows, model_id, hold)
        finally:
            hold.release()

    async def listing_and_roots(edited_rows, hold):
        """What is on disk in the folders the edited rows are in and move into, and the model roots as
        the dry run finds them (a tag folder never moves one)."""
        folders = sorted(
            {str(row.get("folder") or "") for row in edited_rows}
            | {str(row["newFolder"]) for row in edited_rows if row.get("newFolder")}
        )
        listing = await in_held_thread(
            hold, lambda: {path_key(folder): _disk_stems(Path(folder)) for folder in folders}
        )
        config = config_store.get()
        roots = await in_held_thread(
            hold,
            lambda: renamed_roots(resolve_model_roots(config, list(RENAME_TYPES), include_custom_paths=True)),
        )
        return listing, roots

    async def save_edited_rows(job, rows, hold):
        if dry_runs is not None and dry_runs.job_id() == job.id:
            # Copied here, before the next request can edit the rows; written off the loop.
            write = dry_run_rows_writer(dry_runs, job.id, rows)
            try:
                await in_held_thread(hold, write)
            except OSError as exc:
                print(f"Civitai updater: could not save the dry run's edited rows ({exc}).")

    async def edit_rows(payload, job, rows, model_rows, model_id, hold):
        asked_again = payload.get("askAgain") is True
        save_decision(decisions, payload, model_rows)
        if asked_again:
            answer_cache.drop_model(model_id)
        listing, roots = await listing_and_roots(model_rows, hold)
        result = reassemble_rows(
            rows, decisions, base_codes, listing, model_id=model_id, asked_again=asked_again, roots=roots
        )
        await save_edited_rows(job, rows, hold)
        return web.json_response({"rows": result})

    async def edit_tag(payload, job, rows, file_rows, hold):
        save_tag_decision(decisions, payload)
        listing, roots = await listing_and_roots(file_rows, hold)
        result = retag_rows(rows, decisions, base_codes, listing, file_key=payload["fileKey"], roots=roots)
        await save_edited_rows(job, rows, hold)
        return web.json_response({"rows": result})

    @routes.post("/warp-studio/updater/rename/base-code")
    @_guarded
    async def save_base_code(request):
        payload = await _read_json(request)
        base_model = payload.get("baseModel")
        code = payload.get("code")
        if not isinstance(base_model, str) or not base_model.strip() or not isinstance(code, str):
            return web.json_response({"error": "baseModel and code are required"}, status=400)
        code = format_part(code)
        problem = _base_code_problem(code)
        if problem:
            return web.json_response({"error": problem}, status=400)
        # An apply reads and writes the codes while it runs, and a dry run builds names from them.
        hold = job_manager.hold(RENAME_BASE_CODE_HOLD)
        if hold is None:
            return busy()
        try:
            await in_held_thread(hold, lambda: base_codes.override(base_model, code))
        finally:
            hold.release()
        return web.json_response({"baseCodes": base_codes.met()})

    @routes.post("/warp-studio/updater/jobs/rename-apply")
    @_guarded
    @_this_pc_only
    async def start_rename_apply(request):
        payload = _normalize_apply_payload(await _read_json(request))
        job = job_manager.get(payload["jobId"]) if payload["jobId"] else None
        problem = rename_job_problem(job, active_job=job_manager.get_active(), applied=applied_jobs)
        if problem:
            return refused(problem)
        if job_manager.held_by():
            # A decision edit may be changing these rows, or a recovery moving files.
            return busy()
        if journal.pending() is not None:
            return journal_pending()
        # A copy: later edits to the job's rows must not reach what this apply locks.
        rows = copy.deepcopy(list(job.items))
        selected = set(payload["keys"])
        remove = set(payload["removeDuplicates"])
        delete = set(payload["delete"])
        data_dir = config_store.data_dir
        config = config_store.get()

        def runner(progress, emit, control):  # noqa: ARG001
            # The model roots as the dry run finds them: an emptied folder that is one stays.
            roots = renamed_roots(resolve_model_roots(config, list(RENAME_TYPES), include_custom_paths=True))
            summary = run_apply(
                rows, selected, remove, journal, data_dir=data_dir, decisions=decisions, base_codes=base_codes,
                check_jobs=job_manager, progress=progress, control=control,
                log=rename_log, dry_run_job_id=job.id, delete=delete, roots=roots,
            )
            return summary, []

        apply_job = job_manager.start(RENAME_APPLY_JOB, runner)
        if not apply_job:
            return busy()
        # No await since the check above, so no second apply or edit slipped in between.
        # Every dry run held (another tab's too) is stale once files move.
        mark_dry_runs_stale(job_manager, applied_jobs)
        response = {"jobId": apply_job.id}
        warning = await persist_stale()
        if warning:
            response["persistWarning"] = warning
        return web.json_response(response)

    @routes.post("/warp-studio/updater/rename/recover")
    @_guarded
    @_this_pc_only
    async def recover_rename(request):
        payload = await _read_json(request)
        action = payload.get("action")
        if action not in ("finish", "undo"):
            return web.json_response({"error": 'action must be "finish" or "undo"'}, status=400)
        # The slot, not just a flag: no second tab's recovery, and no job (a check would
        # record half-renamed files), delete or decision edit, until the files are settled.
        hold = job_manager.hold(RENAME_RECOVERY_HOLD)
        if hold is None:
            return busy()
        try:
            mark_dry_runs_stale(job_manager, applied_jobs)
            config = config_store.get()

            def run():
                # One thread for all of it: a client gone mid-way leaves the slot held to the end.
                warning = dry_runs.mark_applied() if dry_runs is not None else None
                pending = journal.pending()
                # The model roots as the dry run finds them: an emptied folder that is one stays.
                roots = renamed_roots(resolve_model_roots(config, list(RENAME_TYPES), include_custom_paths=True))
                result = recover(journal, action, log=rename_log, roots=roots)
                if action != "finish" or not pending:
                    return warning, result, []
                # What the apply would have done at its end. Its dry run may be gone: then the paths only.
                dry_run = dry_run_job(str(pending.get("dryRunJobId") or ""))
                followed = apply_followups(
                    dry_run.items if dry_run is not None else [],
                    pending["steps"],
                    {"done": recovered_entries(pending, result)},
                    data_dir=config_store.data_dir,
                    decisions=decisions,
                    base_codes=base_codes,
                    check_jobs=job_manager,
                )
                return warning, result, followed["warnings"]

            try:
                warning, result, warnings = await in_held_thread(hold, run)
            except (OSError, ValueError) as exc:
                return web.json_response(
                    {"error": _short_error(str(exc)), "journal": _journal_status(journal)}, status=500
                )
        finally:
            hold.release()
        response = {
            "done": result["done"],
            "skipped": result["skipped"],
            "warnings": warnings,
            "journal": _journal_status(journal),
        }
        if warning:
            response["persistWarning"] = warning
        return web.json_response(response)

    @routes.post("/warp-studio/updater/rename/reveal")
    @_guarded
    async def reveal_rename_file(request):
        return await reveal_response(request, dry_run_job)

    @routes.post("/warp-studio/updater/reveal")
    @_guarded
    async def reveal_job_file(request):
        # Any job's results: a checked file in Updates or Issues, or a dry run row.
        return await reveal_response(request, job_manager.get)

    @routes.post("/warp-studio/updater/local-preview")
    @_guarded
    async def local_preview(request):
        # The panel fetches this with the guard header and shows a blob URL.
        return await local_preview_response(request, job_manager.get)

    @routes.post("/warp-studio/updater/jobs/download-naming-model")
    @_guarded
    @_this_pc_only
    async def start_naming_model_download(request):  # noqa: ARG001
        if job_manager.get_active():
            return busy()
        models = await asyncio.to_thread(list_naming_models)
        existing = _existing_naming_model(models)
        if existing:
            # Already somewhere in the text encoder folders: no second 9.75 GB download.
            config_store.update({"namingModel": existing})
            return web.json_response({"jobId": None, "namingModel": existing, "reused": True})
        folders = _text_encoder_folders()
        if not folders:
            return web.json_response({"error": "ComfyUI has no text_encoders folder."}, status=409)
        folder = folders[0]
        if os.path.lexists(folder / NAMING_MODEL_FILENAME):
            return web.json_response(
                {"error": f"{NAMING_MODEL_FILENAME} is already in {folder}. Choose it in the settings."},
                status=409,
            )
        if job_manager.get_active():
            return busy()

        def runner(progress, emit, control):  # noqa: ARG001
            name = download_naming_model(folder, progress=progress, control=control)
            if name:
                config_store.update({"namingModel": name})
            return {"namingModel": name, "path": str(folder / name) if name else ""}, []

        job = job_manager.start(NAMING_MODEL_DOWNLOAD_JOB, runner)
        if not job:
            return busy()
        return web.json_response({"jobId": job.id})


# --- model downloads -------------------------------------------------------------

DOWNLOAD_BUSY_ERROR = "Another job is running. Try again when it's done."
MODEL_DOWNLOAD_PAUSE_ERROR = "Downloads cannot be paused. Stop cancels them."
REPLACE_MOVED_ERROR = "The old version is no longer where it was. Check for updates again."
DOWNLOAD_HANDOVER_ERROR = "The download could not start after the other job. Try again."
REPLACE_HELD_ERROR = "That version is already being replaced."
DOWNLOAD_SOURCE_ERROR = 'source must be "updates", "gallery" or "new"'
OTHER_FILE_ERROR = "Another file of this version is downloading. Try again when it's done."
# Models a pasted link named, kept so their names need no second look-up.
LOOKED_UP_MODELS = 8
_DOWNLOAD_SOURCES = ("updates", "gallery", "new")
# The download jobs, each refusing a pause in its own words.
_PAUSE_ERRORS = {
    NAMING_MODEL_DOWNLOAD_JOB: DOWNLOAD_PAUSE_ERROR,
    MODEL_DOWNLOAD_JOB: MODEL_DOWNLOAD_PAUSE_ERROR,
}


def _unpausable(job) -> bool:
    """A download job: a paused stream would time out on the server's side."""
    return job is not None and getattr(job, "type", None) in _PAUSE_ERRORS


def _is_model_download(job) -> bool:
    return job is not None and getattr(job, "type", None) == MODEL_DOWNLOAD_JOB


def _normalize_download_payload(payload: dict) -> dict:
    """Known keys only: the source, stripped strings, and Replace only for a literal true."""
    source = _clean_id(payload.get("source"))
    cleaned = {"source": source if source in _DOWNLOAD_SOURCES else ""}
    for key in ("jobId", "modelId", "versionId", "modelPath", "name", "fileId"):
        cleaned[key] = _clean_id(payload.get(key))
    cleaned["replace"] = payload.get("replace") is True
    return cleaned


def _civitai_client(
    config: dict, *, should_stop=None, max_timeout: Optional[int] = None, max_retries: Optional[int] = None
) -> CivitaiClient:
    """A Civitai client from the settings, its patience capped where somebody waits for the answer."""
    timeout = int(config.get("requestTimeoutSeconds", 30))
    retries = int(config.get("maxRetries", 4))
    return CivitaiClient(
        api_key=config.get("apiKey", ""),
        timeout_seconds=timeout if max_timeout is None else min(timeout, max_timeout),
        max_retries=retries if max_retries is None else min(retries, max_retries),
        should_stop=should_stop,
    )


def _lookup_client(config: dict) -> CivitaiClient:
    """A client for a question the panel waits for: a few tries, not the patience of a check."""
    return _civitai_client(config, max_retries=1)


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


NO_TRASH_DELETE_ERROR = "Delete needs the send2trash package."
LORA_GONE_ERROR = "That LoRA is not there any more."
UNLISTED_FILE_ERROR = "That file is not in the check results."
# An archived row Delete refuses: outside the archive folder set now, or none is set.
ARCHIVE_READ_ONLY_ERROR = "That file isn't in the archive folder set now, so it is left alone."
REPLACE_BUSY_ERROR = "That file is being replaced. Try again when it's done."


def delete_problem(
    active_job, *, queue, weights: Optional[Path], can_trash: bool, gone_message: str = LORA_GONE_ERROR
) -> Optional[tuple]:
    """Why a model can't be deleted now, as (HTTP status, message), or None.

    A download may run beside a delete, unless it is about to replace or move this file.
    """
    if not can_trash:
        return 409, NO_TRASH_DELETE_ERROR
    if active_job is not None and not _is_model_download(active_job):
        return 409, DOWNLOAD_BUSY_ERROR
    if weights is None:
        return 404, gone_message
    if queue.holds(str(weights)):
        return 409, REPLACE_BUSY_ERROR
    if queue.moving(str(weights)):
        return 409, MOVE_BUSY_ERROR
    return None


ARCHIVED_NO_FOLDER_ERROR = "This archived model has no matching folder on this drive."


PICKED_FILE_ERROR = "That file is not one of this release's."
RELEASE_FILES_TIMEOUT = 10


def updates_request(
    payload: dict, job, *, can_trash: bool, queue, archive_reference=None
) -> DownloadRequest | tuple:
    """The request for a release the check results offer, or why not, as (HTTP status, message).

    A release of an archived model is downloaded to this drive, never into the
    archive: ``archive_reference(item)`` gives the reference path on the drive.
    """
    if job is None or getattr(job, "type", None) != CHECK_JOB:
        return 404, "job not found"  # The panel's lost-job recovery reads this text.
    model_id = payload.get("modelId") or ""
    model_path = payload.get("modelPath") or ""
    item = next(
        (
            entry
            for entry in list(job.items)
            if isinstance(entry, dict)
            and model_id
            and model_path
            and str(entry.get("modelId") or "") == model_id
            and isinstance(entry.get("modelPath"), str)
            and entry["modelPath"]
            and _same_path(entry["modelPath"], model_path)
        ),
        None,
    )
    if item is None:
        return 400, "That file is not in these results."
    version_id = payload.get("versionId") or ""
    version = next(
        (
            entry
            for entry in item.get("remoteVersions") or []
            if isinstance(entry, dict)
            and version_id
            and str(entry.get("versionId") or "") == version_id
        ),
        None,
    )
    if version is None:
        return 400, "That release is not one of this model's."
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


MOVE_PAYLOAD_ERROR = 'jobId, the path of a listed file and to ("archive" or "drive") are required'
_MOVE_PLACES = ("archive", "drive")


def _normalize_move_payload(payload: dict) -> dict:
    """Known keys only: the job, the listed path (kept as it is) and the drive it goes to."""
    path = payload.get("path")
    place = _clean_id(payload.get("to"))
    return {
        "jobId": _clean_id(payload.get("jobId")),
        "path": path if isinstance(path, str) and path.strip() else "",
        "to": place if place in _MOVE_PLACES else "",
    }


def _move_weights(item: dict) -> Optional[Path]:
    """The weights a row lists, when they are on disk: the file a move copies."""
    if item.get("deleted"):
        return None  # Moved or deleted since the check.
    path = item.get("filePath") or item.get("modelPath")
    if not isinstance(path, str) or not path.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS)):
        return None
    weights = Path(path)
    return weights if weights.is_file() else None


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
    """The request to move a listed file to the other drive, or why not, as (HTTP status, message).

    Archive (``to: "archive"``) copies a file on this drive into the archive's
    mirror of its folder; Unarchive (``to: "drive"``) brings an archived file
    back. Reads the drives: call it off the event loop.
    """
    if job is None or getattr(job, "type", None) != CHECK_JOB:
        return 404, "job not found"  # The panel's lost-job recovery reads this text.
    entry = _job_entry(job, payload.get("path") or "")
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
    if not _reachable(archive_root):
        return 409, ARCHIVE_UNREACHABLE_ERROR
    to_archive = payload.get("to") == "archive"
    archived = bool(item.get("archived"))
    if to_archive and archived:
        return 400, NOT_ON_DRIVE_ERROR
    if not to_archive and not archived:
        return 400, NOT_IN_ARCHIVE_ERROR
    if not archived and item.get("metadataOnly"):
        return 400, INFO_ONLY_MOVE_ERROR
    if not str(item.get("modelId") or "") or not str(item.get("localVersionId") or ""):
        return 400, UNIDENTIFIED_MOVE_ERROR
    weights = _move_weights(item)
    if weights is None:
        return 404, FILE_GONE_ERROR
    files = stem_files(weights)
    if to_archive and not any(path.name.lower().endswith(INFO_SIDECAR_SUFFIX) for path in files[1:]):
        # Without its info the archive check could not list it, so it would drop out of sight.
        return 400, UNIDENTIFIED_MOVE_ERROR
    roots = roots_for(str(item.get("modelType") or ""))
    if to_archive:
        target = archive_target(weights, archive_root, roots)
        if target is None:
            return 400, NOT_IN_TYPE_FOLDER_ERROR
    else:
        in_archive = parts_under(weights, archive_root)
        if not in_archive or len(in_archive) < 2:
            return 400, NOT_IN_ARCHIVE_ERROR
        target = unarchive_target(weights, archive_root, roots)
        if target is None:
            return 400, NO_DRIVE_FOLDER_ERROR.format(folder=in_archive[0])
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
        model_id=str(item.get("modelId") or ""),
        version_id=str(item.get("localVersionId") or ""),
        model_type=str(item.get("modelType") or ""),
        file_name=weights.name,
        move_from=str(weights),
        move_to=str(target),
        # A copy: the check job's records change as moves land.
        check_item=copy.deepcopy(item),
    )


def _archived_weights(item: dict, folder: str) -> Path | tuple | None:
    """The weights of an archived row that Delete may send to the archive drive's recycle bin.

    Only a file inside the archive folder set now; any other archived row stays
    read-only. None when its weights aren't there (an info-only row).
    """
    file_path = item.get("filePath")
    if not folder or not isinstance(file_path, str) or not parts_under(Path(file_path), Path(folder)):
        return 409, ARCHIVE_READ_ONLY_ERROR
    if not _reachable(Path(folder)):
        return 409, ARCHIVE_UNREACHABLE_ERROR
    if item.get("deleted") or not file_path.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS)):
        return None
    weights = Path(file_path)
    return weights if weights.is_file() else None


async def submit_download(
    queue, job_manager, request, runner, *, attempts: int = 20, delay: float = 0.05
) -> tuple:
    """Queue the request and start the download job when none drains the queue.

    Returns the request held (one already queued for the same release wins)
    and the download job's id. A job that has drained the queue is still
    active for a moment while it closes, so its successor's start is tried
    again meanwhile, up to ``attempts`` times ``delay`` apart. When a job of
    another kind is running, or a delete or such holds the slot, the request
    waits (``waitingFor`` names it) and a finish listener starts the download
    job when that ends; the id is None until then.
    """
    held, needs_job = queue.submit(request)
    if not needs_job:
        active = job_manager.get_active()
        if held.state != "waiting":
            # The finish listener's job already took it while this one was closing.
            return held, active.id if _is_model_download(active) else None
        taker = _slot_taker(job_manager, active)
        if taker:
            job_manager.reserve(MODEL_DOWNLOAD_JOB)
            queue.wait_for(taker)
            _ensure_finish_listener(queue, job_manager, runner)
            # That job may have ended before the listener was there to hear it.
            job = _start_waiting(queue, job_manager, runner)
            if job is not None:
                return held, job.id
            active = job_manager.get_active()
        return held, active.id if _is_model_download(active) else None
    for attempt in range(max(1, attempts)):
        try:
            job = job_manager.start(MODEL_DOWNLOAD_JOB, runner)
        except Exception as exc:  # noqa: BLE001 - the queue would count on a job that never runs
            print(f"Civitai updater: could not start the download job ({exc}).")
            queue.abandon(held, DOWNLOAD_HANDOVER_ERROR)
            job_manager.release_reservation()
            return held, None
        if job is not None:
            return held, job.id
        active = job_manager.get_active()
        if held.state != "waiting":
            # The finish listener's job already took it while this one was closing.
            return held, active.id if _is_model_download(active) else None
        taker = _slot_taker(job_manager, active)
        if taker:
            job_manager.reserve(MODEL_DOWNLOAD_JOB)
            queue.wait_for(taker)
            _ensure_finish_listener(queue, job_manager, runner)
            # That job may have ended before the listener was there to hear it.
            job = _start_waiting(queue, job_manager, runner)
            return held, job.id if job is not None else None
        if attempt + 1 < attempts:
            await asyncio.sleep(delay)
    queue.abandon(held, DOWNLOAD_BUSY_ERROR)
    job_manager.release_reservation()
    return held, None


def _slot_taker(job_manager, active) -> str:
    """What a download waits for: the type of the ``active`` job, or the name of a hold; "" for neither.

    A download job counts as neither: it closes in a moment.
    """
    if active is not None:
        return "" if _is_model_download(active) else active.type
    return job_manager.held_by() or ""


def _start_waiting(queue, job_manager, runner):
    """Start the download job for waiting requests; None when nothing waits or the slot is taken.

    What else has the slot becomes what the requests wait for.
    """
    if queue.waiting() == 0:
        job_manager.release_reservation()
        return None
    try:
        job = job_manager.start(MODEL_DOWNLOAD_JOB, runner)
    except Exception as exc:  # noqa: BLE001 - a waiting request must never be stranded
        print(f"Civitai updater: could not start the download job ({exc}).")
        queue.abandon_waiting(DOWNLOAD_HANDOVER_ERROR)
        job_manager.release_reservation()
        return None
    if job is not None:
        return job
    taker = _slot_taker(job_manager, job_manager.get_active())
    if taker:
        queue.wait_for(taker)
    return None


def _ensure_finish_listener(queue, job_manager, runner) -> None:
    """Register, once per queue, the listener that starts waiting downloads after another job."""
    if not queue.claim_listener():
        return

    def listener(record) -> None:
        # A download job's end too: requests that came in as it closed still wait,
        # and with none left a stale reservation is let go.
        try:
            _start_waiting(queue, job_manager, runner)
        except Exception as exc:  # noqa: BLE001 - a waiting request must never be stranded
            print(f"Civitai updater: the download hand-over failed ({exc}).")
            queue.abandon_waiting(DOWNLOAD_HANDOVER_ERROR)
            job_manager.release_reservation()

    job_manager.add_finish_listener(listener)


def download_context(
    config_store, job_manager, decisions, base_codes, answer_cache, journal, release_names=None
) -> DownloadContext:
    """What one download needs, built on the job thread: it reads the naming models' headers."""
    config = config_store.get()
    _status, make_generator, clip = naming_setup(config, journal)

    def make_client(should_stop):
        # A new client for every download: nothing of an earlier lookup is kept,
        # so early access is asked again.
        return _civitai_client(config, should_stop=should_stop)

    return DownloadContext(
        config=config,
        data_dir=config_store.data_dir,
        job_manager=job_manager,
        decisions=decisions,
        base_codes=base_codes,
        answer_cache=answer_cache,
        make_client=make_client,
        make_generator=make_generator,
        clip_name=clip,
        roots_for=lambda model_type: resolve_model_roots(
            config, [model_type], include_custom_paths=True
        ).get(model_type, []),
        lora_roots=lora_roots,
        release_names=release_names,
    )


def _register_model_action_routes(
    routes,
    config_store,
    job_manager,
    decisions,
    base_codes,
    answer_cache,
    journal,
    *,
    updater_service=None,
    release_names=None,
) -> DownloadQueue:
    queue = DownloadQueue()

    def work(request, report, should_stop):
        problem = recheck(request, journal_pending=journal.pending() is not None)
        if problem:
            raise DownloadError(problem)
        if request.source in MOVE_SOURCES:
            move_ctx = MoveContext(job_manager, config_store.data_dir, _archive_folder(config_store))
            move_one(request, report=report, should_stop=should_stop, ctx=move_ctx)
            # The file's row in its new place may carry the key of its last trip away from it.
            queue.forget_moves_from(request.move_to)
            return
        ctx = download_context(
            config_store, job_manager, decisions, base_codes, answer_cache, journal, release_names
        )
        download_one(request, report=report, should_stop=should_stop, ctx=ctx)

    def runner(progress, emit, control):  # noqa: ARG001
        return run_queue(queue, work, progress=progress, control=control)

    def forget_moves_after_a_check(record) -> None:
        if record.type == CHECK_JOB and record.status == "completed":
            queue.forget_finished_moves()

    job_manager.add_finish_listener(forget_moves_after_a_check)

    def refused(problem):
        status, message = problem
        return web.json_response({"error": message}, status=status)

    def hold_for_delete():
        # Beside a download, as delete_problem allows (it refuses a file the queue is
        # replacing or moving); no other job may start while files go to the Recycle Bin.
        return job_manager.hold(DELETE_HOLD, beside=(MODEL_DOWNLOAD_JOB,))

    def archive_reference(item) -> Optional[Path]:
        """The D folder an archived row's archive folder mirrors, as a reference path there."""
        folder = _archive_folder(config_store)
        model_type = str(item.get("modelType") or "")
        if not folder or not model_type or updater_service is None:
            return None
        type_roots = {
            name: [Path(path) for path in paths]
            for name, paths in updater_service.get_effective_roots([model_type]).items()
        }
        return archive_reference_path(Path(folder), Path(item["modelPath"]), model_type, type_roots)

    looked_up: dict[str, dict] = {}

    def type_roots_of(model_type: str) -> list:
        return effective_roots([model_type]).get(model_type, [])

    def effective_roots(model_types=None) -> dict:
        """The model folders by type, as the check walks them."""
        if updater_service is not None:
            roots = updater_service.get_effective_roots(model_types)
        else:
            roots = resolve_model_roots(
                config_store.get(), normalize_model_types(model_types), include_custom_paths=True
            )
        return {name: [Path(path) for path in paths] for name, paths in roots.items()}

    @routes.get("/warp-studio/updater/release-files")
    @_guarded
    async def list_release_files(request):
        # Read-only: the files of a release the check offers, for Download's list,
        # the one most like the user's own file of the model first.
        query = request.query
        job_id = _clean_id(query.get("jobId"))
        model_id = _clean_id(query.get("modelId"))
        version_id = _clean_id(query.get("versionId"))
        if not all(value.isascii() and value.isdigit() for value in (model_id, version_id)):
            return web.json_response({"error": "modelId and versionId are required"}, status=400)
        job = job_manager.get(job_id) if job_id else None
        if job is None or job.type != CHECK_JOB:
            return web.json_response({"error": "job not found"}, status=404)
        items = [
            entry
            for entry in list(job.items)
            if isinstance(entry, dict) and str(entry.get("modelId") or "") == model_id
        ]
        offered = any(
            isinstance(version, dict) and str(version.get("versionId") or "") == version_id
            for item in items
            for version in item.get("remoteVersions") or []
        )
        if not offered:
            return web.json_response({"error": "That release is not one of this model's."}, status=400)
        # Every file of the model the user has or had (a deleted row still says which). The
        # VAE or text encoder beside it says nothing of which variant of the model they keep.
        variants = [item for item in items if not item.get("helperFile")]
        owned = await asyncio.to_thread(lambda: [owned_file(item) for item in variants])
        config = config_store.get()
        # Asked while Download spins: a short wait and one try, then the panel takes the main file.
        client = _civitai_client(config, max_timeout=RELEASE_FILES_TIMEOUT, max_retries=0)
        try:
            model = await asyncio.to_thread(client.get_model, model_id, raise_on_error=True)
        except CivitaiRequestError as exc:
            return web.json_response({"error": str(exc)}, status=502)
        return web.json_response(release_files(model if isinstance(model, dict) else {}, version_id, owned))

    @routes.post("/warp-studio/updater/moves")
    @_guarded
    @_this_pc_only
    async def start_move(request):
        # Archive or Unarchive a version row of an Updates or Issues card: found by the
        # check job's own row, never by the posted path alone.
        payload = _normalize_move_payload(await _read_json(request))
        if not payload["jobId"] or not payload["path"] or not payload["to"]:
            return web.json_response({"error": MOVE_PAYLOAD_ERROR}, status=400)
        problem = download_problem(
            job_manager.get_active(), journal_pending=journal.pending() is not None
        )
        if problem:
            return refused(problem)
        job = job_manager.get(payload["jobId"])

        def build():
            # Reads both drives and the model folders: off the event loop.
            return move_request(
                payload,
                job,
                queue=queue,
                archive_folder=_archive_folder(config_store),
                roots_for=type_roots_of,
                model_roots=effective_roots(),
                can_trash=send2trash_available(),
            )

        made = await asyncio.to_thread(build)
        if isinstance(made, tuple):
            return refused(made)
        held, job_id = await submit_download(queue, job_manager, made, runner)
        if job_id is None and held.state == "error":
            return web.json_response({"error": held.error}, status=409)
        return web.json_response({"request": held.as_dict(), "jobId": job_id})

    @routes.post("/warp-studio/updater/new-model/look")
    @_guarded
    @_this_pc_only
    async def look_up_model(request):
        # Read-only: what a pasted Civitai link names, where it would go and what the user has of it.
        url = (await _read_json(request)).get("url")

        def work():
            archive_folder = _archive_folder(config_store)
            return look(
                _lookup_client(config_store.get()),
                url,
                library_for=lambda types: Library(effective_roots(types)),
                base_codes=base_codes,
                archived=load_archive_items(config_store.data_dir, archive_folder) if archive_folder else (),
            )

        try:
            model, payload = await asyncio.to_thread(work)
        except LookupRefused as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except CivitaiRequestError as exc:
            return web.json_response({"error": str(exc)}, status=502)
        looked_up.pop(payload["modelId"], None)
        looked_up[payload["modelId"]] = model
        while len(looked_up) > LOOKED_UP_MODELS:
            del looked_up[next(iter(looked_up))]
        return web.json_response(payload)

    @routes.post("/warp-studio/updater/new-model/name")
    @_guarded
    @_this_pc_only
    async def name_new_model(request):
        # The name suggested for one version of a looked-up model. The naming model works for a
        # while; when the panel no longer waits (another version, the box closed), it stops.
        # It also waits behind a running workflow: "quick" answers at once, without it.
        payload = await _read_json(request)
        model_id, version_id, file_id, model_type = (
            _clean_id(payload.get(key)) for key in ("modelId", "versionId", "fileId", "modelType")
        )
        if not all(value.isascii() and value.isdigit() for value in (model_id, version_id)):
            return web.json_response({"error": "modelId and versionId are required"}, status=400)
        gone = threading.Event()

        def unwanted() -> bool:
            return gone.is_set() or getattr(request, "transport", True) is None

        def work():
            config = config_store.get()
            model = looked_up.get(model_id) or _lookup_client(config).get_model(model_id, raise_on_error=True)
            quick = payload.get("quick") is True
            generator, clip = (None, "") if quick else naming_generator(config, journal, unwanted)
            return propose(
                model if isinstance(model, dict) else {},
                version_id,
                file_id,
                model_type=model_type,
                own=own_payload(payload.get("own")),
                generator=generator,
                decisions=decisions,
                base_codes=base_codes,
                cache=answer_cache,
                release_names=release_names,
                clip_name=clip,
                should_stop=unwanted,
            )

        try:
            name = await asyncio.to_thread(work)
        except CivitaiRequestError as exc:
            return web.json_response({"error": str(exc)}, status=502)
        except DownloadStopped:
            return web.json_response({"error": "Stopped"}, status=409)  # nobody reads it
        finally:
            gone.set()
        if name is None:
            return web.json_response({"error": PICKED_FILE_ERROR}, status=404)
        return web.json_response(name)

    @routes.post("/warp-studio/updater/downloads")
    @_guarded
    @_this_pc_only
    async def start_download(request):
        raw = await _read_json(request)
        payload = _normalize_download_payload(raw)
        problem = download_problem(
            job_manager.get_active(), journal_pending=journal.pending() is not None
        )
        if problem:
            return refused(problem)
        if payload["source"] == "updates":
            job = job_manager.get(payload["jobId"]) if payload["jobId"] else None
            # An archived row looks for its subfolder in the model folders: off the event loop.
            made = await asyncio.to_thread(
                updates_request,
                payload,
                job,
                can_trash=send2trash_available(),
                queue=queue,
                archive_reference=archive_reference,
            )
        elif payload["source"] == "gallery":
            # Looks in the LoRA folders: off the event loop.
            made = await asyncio.to_thread(lambda: gallery_request(payload, lora_roots()))
        elif payload["source"] == "new":
            # Its folder and whether the name is free: off the event loop.
            made = await asyncio.to_thread(lambda: new_model_request(raw, roots_for=type_roots_of))
        else:
            return web.json_response({"error": DOWNLOAD_SOURCE_ERROR}, status=400)
        if isinstance(made, tuple):
            return refused(made)
        held, job_id = await submit_download(queue, job_manager, made, runner)
        if held.file_id != made.file_id:
            return refused((409, OTHER_FILE_ERROR))
        if job_id is None and held.state == "error":
            return web.json_response({"error": held.error}, status=409)
        return web.json_response({"request": held.as_dict(), "jobId": job_id})

    @routes.get("/warp-studio/updater/downloads")
    @_guarded
    async def get_downloads(request):  # noqa: ARG001
        active = job_manager.get_active()
        records = queue.snapshot()
        for record in records:
            if record["source"] == "new" and record["state"] == "done":
                # The box that asked for it says which versions it did not replace.
                record["alsoHere"] = job_manager.versions_beside(record["modelId"], record["versionId"])
        return web.json_response(
            {
                "jobId": active.id if _is_model_download(active) else None,
                "requests": records,
                "canTrash": send2trash_available(),
            }
        )

    @routes.post("/warp-studio/updater/downloads/{request_id}/stop")
    @_guarded
    async def stop_download(request):
        held = queue.stop(request.match_info.get("request_id", ""))
        if held is None:
            return web.json_response({"error": "download not found"}, status=404)
        if queue.waiting() == 0 and not _is_model_download(job_manager.get_active()):
            # Nothing waits for the reserved slot any more.
            job_manager.release_reservation()
        return web.json_response({"request": held.as_dict()})

    @routes.post("/warp-studio/updater/delete-model")
    @_guarded
    @_this_pc_only
    async def delete_lora(request):
        raw = await _read_json(request)
        payload = _normalize_download_payload(raw)
        name = payload["name"]
        kind = raw.get("kind", "loras")
        if kind not in MODEL_FOLDER_KEYS:
            return web.json_response(
                {"error": "kind must be one of " + ", ".join(MODEL_FOLDER_KEYS)}, status=400
            )

        def find():
            if not any(name.lower().endswith(ext) for ext in SUPPORTED_MODEL_EXTENSIONS):
                return None
            return resolve_name(folder_roots(kind), name)

        weights = await asyncio.to_thread(find)
        problem = delete_problem(
            job_manager.get_active(),
            queue=queue,
            weights=weights,
            can_trash=send2trash_available(),
        )
        if problem:
            return refused(problem)
        hold = hold_for_delete()
        if hold is None:
            return refused((409, DOWNLOAD_BUSY_ERROR))
        try:
            result = await in_held_thread(
                hold,
                functools.partial(
                    delete_model,
                    weights,
                    within=folder_roots(kind),
                    trash=send_to_trash,
                    job_manager=job_manager,
                    data_dir=config_store.data_dir,
                ),
            )
        except DownloadError as exc:
            return web.json_response({"error": str(exc)}, status=500)
        finally:
            hold.release()
        return web.json_response(result)

    @routes.post("/warp-studio/updater/delete-file")
    @_guarded
    @_this_pc_only
    async def delete_listed_file(request):
        # A version row of an Updates or Issues card: found by the check job's own
        # row, never by the posted path alone. An archived row's file goes to the
        # archive drive's recycle bin, and only from inside the archive folder.
        payload = await _read_json(request)
        job_id = payload.get("jobId")
        wanted = payload.get("path")
        if not isinstance(job_id, str) or not job_id.strip() or not isinstance(wanted, str) or not wanted.strip():
            return web.json_response({"error": "jobId and the path of a listed file are required"}, status=400)
        job = job_manager.get(job_id.strip())
        if job is None or job.type != CHECK_JOB:
            return web.json_response({"error": "job not found"}, status=404)
        entry = _job_entry(job, wanted)
        if entry is None:
            return web.json_response({"error": UNLISTED_FILE_ERROR}, status=404)
        _listed, item = entry
        archive_folder = ""
        if item.get("archived"):
            archive_folder = _archive_folder(config_store)
            weights = await asyncio.to_thread(_archived_weights, item, archive_folder)
            if isinstance(weights, tuple):
                return refused(weights)
            within = [Path(archive_folder)] if archive_folder else []
        else:
            weights = await asyncio.to_thread(_listed_weights, item, wanted)
            within = [root for roots in (await asyncio.to_thread(effective_roots)).values() for root in roots]
        problem = delete_problem(
            job_manager.get_active(),
            queue=queue,
            weights=weights,
            can_trash=send2trash_available(),
            gone_message=FILE_GONE_ERROR,
        )
        if problem:
            return refused(problem)
        hold = hold_for_delete()
        if hold is None:
            return refused((409, DOWNLOAD_BUSY_ERROR))
        try:
            result = await in_held_thread(
                hold,
                functools.partial(
                    delete_model,
                    weights,
                    within=within,
                    trash=send_to_trash,
                    job_manager=job_manager,
                    data_dir=config_store.data_dir,
                    archive_folder=archive_folder,
                ),
            )
        except DownloadError as exc:
            return web.json_response({"error": str(exc)}, status=500)
        finally:
            hold.release()
        version_id = str(item.get("localVersionId") or "")
        if version_id:
            # Its release is new again: its card offers Download, not "Downloaded".
            queue.forget_finished(f"version:{version_id}")
        return web.json_response(result)

    return queue


def _listed_weights(item: dict, wanted: str) -> Optional[Path]:
    """The weights a check row lists, when ``wanted`` names them and they are on disk.

    An info file alone (``metadataOnly``) has no weights to delete, even when a
    file by the weights' name has appeared since.
    """
    model_path = item.get("modelPath")
    if item.get("metadataOnly") or not isinstance(model_path, str) or not _same_path(model_path, wanted):
        return None
    if not any(model_path.lower().endswith(ext) for ext in SUPPORTED_MODEL_EXTENSIONS):
        return None
    path = Path(model_path)
    return path if path.is_file() else None


REVEAL_REMOTE_ERROR = "Show in folder works only on the computer ComfyUI runs on."


def reveal_command(path: Path, platform: str) -> list:
    """The file manager command that shows ``path`` (an argument list, run without a shell)."""
    if platform.startswith("win"):
        # Explorer reads "/select," and the path as one switch; the path stays its own argument.
        return ["explorer", "/select,", str(path)]
    if platform == "darwin":
        return ["open", "-R", str(path)]
    return ["xdg-open", str(Path(path).parent)]


def _launch_detached(command: list) -> None:
    """Start the file manager and don't wait for it; on Windows, bring its window to the front."""
    before = _explorer_windows() if sys.platform.startswith("win") else None
    subprocess.Popen(  # noqa: S603 - fixed program, path from the job's own results
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    if before is not None and len(command) >= 3:
        folder = Path(command[-1]).parent.name
        threading.Thread(target=_focus_explorer, args=(before, folder), daemon=True).start()


def _explorer_windows() -> Optional[dict]:
    """Explorer's open folder windows, {hwnd: title}; None where that can't be read."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found: dict = {}
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _param):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            if name.value == "CabinetWClass":
                length = user32.GetWindowTextLengthW(hwnd)
                title = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, title, length + 1)
                found[int(hwnd or 0)] = title.value
            return True

        user32.EnumWindows(enum_proc(visit), 0)
        return found
    except Exception:  # noqa: BLE001 - focusing is a nicety; the folder opens anyway
        return None


def _focus_explorer(before: dict, folder: str, timeout: float = 3.0) -> None:
    """Bring the Explorer window that just opened ``folder`` to the front.

    Windows keeps a window started by a background process (ComfyUI) behind the
    browser; joining the foreground window's input for a moment lets this one
    take the focus. Explorer may also reuse a window it already had open.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        for name in ("SetForegroundWindow", "BringWindowToTop", "IsIconic"):
            getattr(user32, name).argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]

        user32.IsWindowVisible.argtypes = [wintypes.HWND]

        # "anima - File Explorer", or "anima and 2 more tabs - File Explorer".
        wanted = folder.lower()

        def names_folder(title: str) -> bool:
            title = title.lower()
            return title == wanted or title.startswith(wanted + " - ") or title.startswith(wanted + " and ")

        # A new window starts as an empty "File Explorer" frame; it can only take
        # the focus once it shows the folder.
        deadline = time.monotonic() + timeout
        target = None
        fallback = None
        while time.monotonic() < deadline:
            time.sleep(0.1)
            now = _explorer_windows() or {}
            fresh = [hwnd for hwnd in now if hwnd not in before]
            named = [hwnd for hwnd in fresh if names_folder(now[hwnd]) and user32.IsWindowVisible(hwnd)]
            if named:
                target = named[0]
                break
            fallback = fallback or (fresh[0] if fresh else None)
        if target is None:
            # No new window: Explorer may have opened the folder in a window it had open.
            now = _explorer_windows() or {}
            target = fallback or next((hwnd for hwnd, title in now.items() if names_folder(title)), None)
        if target is None:
            return
        for _attempt in range(5):
            foreground = user32.GetForegroundWindow()
            if foreground and int(foreground) == int(target):
                return
            other = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
            this = kernel32.GetCurrentThreadId()
            attached = bool(other and other != this and user32.AttachThreadInput(this, other, True))
            try:
                if user32.IsIconic(target):
                    user32.ShowWindow(target, 9)  # SW_RESTORE
                user32.BringWindowToTop(target)
                user32.SetForegroundWindow(target)
            finally:
                if attached:
                    user32.AttachThreadInput(this, other, False)
            time.sleep(0.2)
    except Exception:  # noqa: BLE001 - focusing is a nicety; the folder is open anyway
        return


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _file_sha(path: Path, data_dir: Path, should_stop: Optional[Callable[[], bool]] = None) -> str:
    """The file's real SHA256, not its info file's: what a link is checked against.

    Kept with the checks' hashes: the Source dialog finds, then links, without hashing twice.
    """
    hashes = HashCache(data_dir)
    sha = hashes.sha256(path, lambda: sha256_file(path, should_stop=should_stop))
    hashes.save()
    return sha


def _job_entry(job, wanted: str) -> Optional[tuple[str, dict]]:
    """``wanted`` as the job's own results list it, with the item that lists it.

    That is a checked file or the weights it names (an info file alone on this
    drive, an archived row), a dry run row or its kept copy.
    """
    for item in job.items:
        if not isinstance(item, dict):
            continue
        for field in ("modelPath", "filePath", "survivorPath"):
            value = item.get(field)
            if isinstance(value, str) and value and _same_path(value, wanted):
                return value, item
    return None


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_LOCAL_PREVIEW_BYTES = 20 * 1024 * 1024


def _read_capped(path: Path, limit: int) -> Optional[bytes]:
    """Up to ``limit`` + 1 bytes of the file, or None when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            return handle.read(limit + 1)
    except OSError:
        return None


async def local_preview_response(request, get_job) -> web.Response:
    """Send the ``.preview.png`` of a file the job's results list, as image bytes.

    The picture is always the one next to the listed file, never the posted
    path itself. Open to any browser that passes the guard, like ComfyUI's own
    model previews.
    """
    payload = await _read_json(request)
    job_id = payload.get("jobId")
    wanted = payload.get("path")
    if not isinstance(job_id, str) or not job_id.strip() or not isinstance(wanted, str) or not wanted.strip():
        return web.json_response({"error": "jobId and the path of a listed file are required"}, status=400)
    job = get_job(job_id.strip())
    if job is None:
        return web.json_response({"error": "job not found"}, status=404)
    entry = _job_entry(job, wanted)
    if entry is None:
        return web.json_response({"error": "That file is not in these results."}, status=400)
    listed, item = entry
    # Of the archive only its .civitai.info files are read, never a preview.
    data = None
    if not item.get("archived"):
        data = await asyncio.to_thread(_read_capped, preview_path_for(Path(listed)), _MAX_LOCAL_PREVIEW_BYTES)
    if data is None:
        return web.json_response({"error": "This file has no local preview."}, status=404)
    if len(data) > _MAX_LOCAL_PREVIEW_BYTES:
        return web.json_response({"error": "The local preview is too large to show."}, status=413)
    if not data.startswith(_PNG_SIGNATURE):
        return web.json_response({"error": "The local preview is not a PNG image."}, status=415)
    return web.Response(body=data, content_type="image/png", headers={"Cache-Control": "no-cache"})


async def reveal_response(request, get_job, *, launch=_launch_detached, platform: str = sys.platform):
    """Show a file from a job's results in the file manager.

    The file is named by ``path`` (it must be one the job itself listed) or by a
    dry run row's ``key`` (with ``survivor`` for its kept copy). Only for a
    browser on the machine ComfyUI runs on.
    """
    if this_pc_rejection(request):
        return web.json_response({"error": REVEAL_REMOTE_ERROR}, status=403)

    async def there(file) -> bool:
        # An archive drive that sleeps takes seconds to answer: off the event loop.
        return await asyncio.to_thread(os.path.lexists, file)

    payload = await _read_json(request)
    job_id = payload.get("jobId")
    key = payload.get("key")
    wanted = payload.get("path")
    by_path = isinstance(wanted, str) and bool(wanted)
    if not isinstance(job_id, str) or not job_id.strip() or not (by_path or (isinstance(key, str) and key)):
        return web.json_response({"error": "jobId and the path or key of a listed file are required"}, status=400)
    job = get_job(job_id.strip())
    if job is None:
        return web.json_response({"error": "job not found"}, status=404)
    if by_path:
        entry = _job_entry(job, wanted)
        if entry is None:
            return web.json_response({"error": "That file is not in these results."}, status=400)
        target, item = entry
        info = item.get("modelPath")
        # The weights of an info file alone on the drive aren't there: show the info file.
        if target == item.get("filePath") and isinstance(info, str) and info and not await there(target):
            target = info
    else:
        row = next((item for item in job.items if isinstance(item, dict) and item.get("key") == key), None)
        if row is None:
            return web.json_response({"error": "That file is not in this dry run."}, status=400)
        if payload.get("survivor") is True:
            target = row.get("survivorPath") if row.get("status") == "duplicate" else None
            if not target:
                return web.json_response({"error": "That row has no kept copy."}, status=400)
        else:
            target = row.get("modelPath")
    if not isinstance(target, str) or not target:
        return web.json_response({"error": "That row has no file."}, status=400)
    path = Path(target)
    if not await there(path):
        return web.json_response(
            {"error": f"{path.name} is not there any more. Run a new dry run to see your files as they are now."},
            status=404,
        )
    try:
        await asyncio.to_thread(launch, reveal_command(path, platform))
    except (OSError, ValueError) as exc:
        return web.json_response({"error": _short_error(f"Could not open the folder: {exc}")}, status=500)
    return web.json_response({"ok": True})


async def in_held_thread(hold, work: Callable[[], Any]) -> Any:
    """Run ``work`` on a thread of its own while ``hold`` (a ``JobManager.hold``) stays taken.

    A cancelled handler (the client went away) stops waiting, but the files are
    still being changed: the hold frees only once ``work`` has returned. A thread
    of its own, not the default pool, so the work can't sit queued (and the slot
    held) behind other threads.
    """
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def settle(outcome) -> None:
        if future.cancelled():
            return
        ok, value = outcome
        if ok:
            future.set_result(value)
        else:
            future.set_exception(value)

    def run() -> None:
        try:
            outcome = (True, work())
        except BaseException as exc:  # noqa: BLE001 - handed to the waiting handler
            outcome = (False, exc)
        finally:
            hold.end_work()
        try:
            loop.call_soon_threadsafe(settle, outcome)
        except RuntimeError:
            pass  # The loop is gone: nobody waits for the answer.

    hold.begin_work()
    try:
        threading.Thread(target=run, daemon=True, name=f"civitai-updater-hold-{hold.name}").start()
    except BaseException:
        hold.end_work()
        raise
    return await future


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
        "errors": [_short_error(error) for error in job.errors],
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
        return 404, "job not found"
    if job.id in applied:
        return 409, STALE_DRY_RUN_ERROR
    if active_job is not None:
        if getattr(active_job, "id", None) == job.id:
            return 409, DRY_RUN_ACTIVE_ERROR
        return 409, JOB_RUNNING_ERROR
    return None


def _decision_problem(payload: dict, model_rows: list) -> str:
    """A decision's ids must belong to that model's rows in the dry run."""
    if payload.get("askAgain") is True:
        return ""
    file_keys = {str(row.get("fileKey")) for row in model_rows}
    version_ids = {str(row.get("versionId")) for row in model_rows}
    if "fileKey" in payload and payload["fileKey"] not in file_keys:
        return "That fileKey is not one of this model's rows."
    if "versionId" in payload and payload["versionId"] not in version_ids:
        return "That versionId is not one of this model's rows."
    if "version" in payload and not (payload.get("fileKey") or payload.get("versionId")):
        return "A version needs a versionId or fileKey."
    if "keep" in payload and not payload.get("fileKey"):
        return "Keep needs a fileKey."
    return ""


def _existing_naming_model(models: list) -> str:
    """A listed text encoder that already is the downloadable naming model (any subfolder)."""
    for model in models:
        if str(model).replace("\\", "/").rsplit("/", 1)[-1].lower() == NAMING_MODEL_FILENAME:
            return model
    return ""


def _text_encoder_folders() -> list[Path]:
    try:
        import folder_paths  # type: ignore
    except ImportError:
        return []
    try:
        return [Path(path) for path in folder_paths.get_folder_paths("text_encoders")]
    except Exception:  # noqa: BLE001 - an older ComfyUI without the folder key
        return []


def _short_error(text: str, limit: int = ERROR_TEXT_LIMIT) -> str:
    """Error text cut to a readable length; ComfyUI's rejections list every file it has."""
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _model_key(name: str) -> str:
    return str(name or "").replace("\\", "/").strip().lower()


def _matching_model(name: str, models: list[str]) -> str:
    """The listed spelling of the configured naming model (CLIPLoader checks it exactly)."""
    key = _model_key(name)
    return next((model for model in models if _model_key(model) == key), name)


def _journal_status(journal) -> dict:
    pending = journal.pending()
    if pending is None:
        return {"pending": False, "steps": 0}
    return {"pending": True, "steps": sum(1 for step in pending.get("steps", []) if not step.get("done"))}


def rename_status(config: dict, has_textgen: bool, models: list[str], journal, *, base_codes=None) -> dict:
    """What the Rename view needs before a dry run: can it run, and why not."""
    naming_model = str(config.get("namingModel") or "").strip()
    if naming_model in local_ai.KINDS:
        reason = local_ai.settings_problem(config)
    elif not has_textgen:
        reason = RENAME_REASON_NO_TEXTGEN
    elif not naming_model:
        reason = RENAME_REASON_NO_MODEL
    elif _model_key(naming_model) not in {_model_key(model) for model in models}:
        reason = f"The naming model {naming_model} is not in your text encoder folders, or its file can't write text."
    else:
        reason = ""
    return {
        "available": not reason,
        "reason": reason,
        "namingModels": list(models),
        "namingModel": naming_model,
        "journal": _journal_status(journal),
        "baseCodes": base_codes.met() if base_codes is not None else {},
        "canRemoveDuplicates": send2trash_available(),
        # The panel's collision check compares names the way this PC's disks do.
        "caseSensitive": path_identity.CASE_SENSITIVE,
    }


def _clean_id(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_decision_payload(payload: dict) -> dict:
    """Known keys only: ids as non-empty strings, name parts as strings, flags as booleans."""
    cleaned: dict = {}
    for key in ("jobId", "modelId", "versionId", "fileKey"):
        value = _clean_id(payload.get(key))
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
        "jobId": _clean_id(payload.get("jobId")),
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


# Flags that come from the parts themselves and are recomputed on every re-assembly.
_PARTS_FLAG_KINDS = {
    "empty", "forbidden", "separator", "non-ascii", "reserved", "trailing", "base-word", "version-format",
    "type-word", "base-number", "creator-in-title", "title-in-version", "noise-word",
}
_FOLDER_FLAGS = {"exists", "collision"}
# Clashes with the model's other versions, or with another model's title: rechecked on every re-assembly.
_CLASH_FLAGS = {"version-clash", "title-clash"}
# Where the creator came from: dropped once the user decides the creator.
_MAKER_FLAGS = {"maker-from-description", "maker-not-in-description", "creator-from-file-name", "maker-unknown"}
_ASSEMBLED_KEYS = ("newStem", "newFolder", "parts", "changed", "flags", "status")


def reassemble_rows(
    rows: list[dict],
    decisions,
    base_codes,
    folder_listing: dict,
    *,
    model_id: str,
    asked_again: bool = False,
    roots: Iterable = (),
) -> list[dict]:
    """Rebuild one model's rows from their parts and the saved decisions; no AI.

    ``rows`` is the whole dry run (its dicts are updated in place, so the job keeps
    the result); ``folder_listing`` maps each lowercased folder of the model to the
    lowercased stems on disk there; ``roots`` are the model roots, which no tag
    folder moves or leaves (``plan_moves``). Collisions and existing names are rechecked for
    every row in those folders, version clashes for the model's rows, and title
    clashes for every row. Returns the model's rows plus every other row whose
    name, flags or selection changed (other models' rows in the same folders, or
    of the same creator and title).
    """
    model_id = str(model_id)
    mine = [row for row in rows if str(row.get("modelId")) == model_id]
    folders = {path_key(str(row.get("folder") or "")) for row in mine}
    folders |= {path_key(str(row["newFolder"])) for row in mine if row.get("newFolder")}
    before = {id(row): _row_state(row) for row in rows}
    # Files that only go along with their folder are what the dry run listed until planned again
    # below: a kept file is kept (and can be un-kept), an unnamed one is not re-assembled.
    moved_before = restore_moved_rows(rows)
    model_decision = decisions.model(model_id)
    for row in mine:
        status = row.get("status")
        if status in _NAMED_STATUSES or (status == "kept" and row.get("reason") in ("kept-by-you", "dry-run-again")):
            _reassemble_row(row, model_decision, decisions, base_codes)
        if asked_again and row.get("status") in _NAMED_STATUSES and "ask-again" not in row["flags"]:
            # The AI names it afresh on the next dry run.
            row["flags"].append("ask-again")
    _mark_version_clashes(mine)

    def decided(row: dict) -> bool:
        file_version = decisions.file(row.get("fileKey") or "").get("version")
        return bool(set(model_decision) & {"title", "creator"}) or file_version is not None             or decisions.version(row.get("versionId") or "") is not None

    # Versions still alike: the user's own names, as on the dry run.
    _names_from_files(mine, decided)
    keep_own_names(mine, lambda row: decisions.file(row.get("fileKey") or "").get("ownName") is True)
    # Before the moves: a file that only goes along with its folder keeps its name, so no title clash.
    _recheck_title_clashes(rows, decisions)
    mark_tag_choices(mine, decisions)
    return _replan(rows, mine, folders, folder_listing, base_codes, roots, moved_before, before)


def retag_rows(
    rows: list[dict], decisions, base_codes, folder_listing: dict, *, file_key: str, roots: Iterable = ()
) -> list[dict]:
    """Plan the dry run again after your choice for one file whose name ends in an old code two types
    shared (``save_tag_decision``): the tag you picked, kept as it is, or asked again. Like
    ``reassemble_rows``, for that file's rows; returns them plus every other row that changed."""
    mine = [row for row in rows if str(row.get("fileKey") or "") == file_key]
    folders = {path_key(str(row.get("folder") or "")) for row in mine}
    folders |= {path_key(str(row["newFolder"])) for row in mine if row.get("newFolder")}
    before = {id(row): _row_state(row) for row in rows}
    moved_before = restore_moved_rows(rows)
    mark_tag_choices(mine, decisions)
    return _replan(rows, mine, folders, folder_listing, base_codes, roots, moved_before, before)


def _replan(rows, mine, folders, folder_listing, base_codes, roots, earlier, before) -> list[dict]:
    """Plan the moves again (a base that changed moves the file as on the dry run), recheck the names in
    the folders of ``mine`` and where they go; return ``mine`` and every other row that changed."""
    plan_moves(
        rows, roots=[str(root) for root in roots], learned=base_codes.raw_codes(), earlier=earlier,
        old_codes=base_codes.old_codes(),
    )
    for row in mine:
        target = str(row.get("newFolder") or "")
        if target:
            folders.add(path_key(target))
            if path_key(target) not in folder_listing:
                folder_listing[path_key(target)] = _disk_stems(Path(target))
    _recheck_folders(rows, folders, folder_listing)
    mine_ids = {id(row) for row in mine}
    return [
        row for row in rows
        if id(row) in mine_ids or (id(row) in before and before[id(row)] != _row_state(row))
    ]


def save_tag_decision(decisions, payload: dict) -> None:
    """Remember your choice for a file whose name ends in an old code two types shared (a payload
    ``_tag_problem`` passed): the tag you picked, "" to keep it as it is, or Ask again to forget it."""
    if payload.get("askAgain") is True:
        decisions.forget_tag(payload["fileKey"])
    else:
        decisions.set_file(payload["fileKey"], tag=format_part(payload["tag"]))


def _tag_problem(payload: dict, file_rows: list, old_codes: dict) -> str:
    """A choice for a file must name a file of the dry run that keeps its own name and ends in an old code
    two types shared, and one of the tags that code became ("" keeps it as it is)."""
    if not file_rows:
        return "That fileKey is not one of this dry run's rows."
    if payload.get("askAgain") is True:
        return ""
    if "tag" not in payload:
        return "A tag (or \"\" to keep the file as it is) is required."
    for row in file_rows:
        if row.get("reason") not in OWN_NAME_REASONS:
            return "Only a file that keeps its own name takes a tag you pick."
        code = parse_stem(str(row.get("oldStem") or "")).base.lower()
        tags = {format_part(str(tag)) for tag in old_codes.get(code) or ()}
        if len(tags) < 2:
            return "Its name ends in no old code of more than one base type."
        if payload["tag"] and format_part(payload["tag"]) not in tags:
            return f'"{payload["tag"]}" is not one of the tags "{code}" became: {", ".join(sorted(tags))}.'
    return ""


def save_decision(decisions, payload: dict, model_rows: list[dict]) -> None:
    """Remember one edit of the Rename panel (a normalised decision payload) for the model of ``model_rows``.

    A file whose own name an Apply kept (``DecisionStore.lock_own_names``) takes the name
    you type for its model, its version or itself from then on.
    """
    model_id = str(payload.get("modelId") or "")
    if payload.get("askAgain") is True:
        decisions.ask_again(
            model_id,
            sorted({str(row.get("versionId")) for row in model_rows}),
            sorted({str(row.get("fileKey")) for row in model_rows}),
        )
        return
    yours: set = set()
    if "title" in payload or "creator" in payload:
        decisions.set_model(model_id, title=payload.get("title"), creator=payload.get("creator"))
        yours.update(str(row.get("fileKey")) for row in model_rows)
    if "version" in payload:
        if payload.get("fileKey"):
            decisions.set_file(payload["fileKey"], version=payload["version"])
            yours.add(str(payload["fileKey"]))
        else:
            decisions.set_version(payload["versionId"], payload["version"])
            yours.update(
                str(row.get("fileKey")) for row in model_rows if str(row.get("versionId")) == str(payload["versionId"])
            )
    if "keep" in payload:
        decisions.set_file(payload["fileKey"], keep=payload["keep"])
    decisions.forget_own_names(sorted(yours))


def _row_state(row: dict) -> tuple:
    return (row.get("newStem"), row.get("status"), row.get("selected"), tuple(row.get("flags") or ()))


def _reassemble_row(row: dict, model_decision: dict, decisions, base_codes) -> None:
    file_decision = decisions.file(row.get("fileKey") or "")
    old_stem = str(row.get("oldStem") or "")
    if file_decision.get("keep") is True:
        if row.get("status") != "kept":
            # Remembered so "keep" can be undone without asking the AI again.
            row["beforeKeep"] = {key: row.get(key) for key in _ASSEMBLED_KEYS}
        row.update(
            status="kept", reason="kept-by-you", newStem=old_stem, parts=asdict(parse_stem(old_stem)),
            changed=[], flags=[], selected=False,
        )
        row.pop("newFolder", None)  # kept where it is, under its name
        return
    if row.get("status") == "kept":
        before = row.pop("beforeKeep", None)
        if not isinstance(before, dict):
            # Kept before this dry run, so the AI never named it: the next run will.
            row.update(reason="dry-run-again", selected=False)
            return
        row.update(before)
        if not row.get("newFolder"):
            row.pop("newFolder", None)
        row["reason"] = ""

    parts = dict(row.get("parts") or {})
    decided = set()
    # An own name an Apply kept stays (``keep_own_names``): the model's name is not this file's.
    own_name = file_decision.get("ownName") is True
    for name in ("creator", "title"):
        if name in model_decision and not own_name:
            parts[name] = format_part(model_decision[name])
            decided.add(name)
    if decided:
        # The model's name is yours now, no longer the file's: Apply locks it as for any name you typed.
        row.pop("nameSource", None)
    version = file_decision.get("version")
    if version is None:
        version = decisions.version(row.get("versionId") or "")
    if version is not None and not own_name:
        parts["version"] = format_part(version)
        decided.add("version")
    flags = list(row.get("flags") or [])
    # An older dry run flagged a version named for another base; it now takes that base.
    for flag in list(flags):
        kind, _, word = flag.partition(":")
        if kind != "base-conflict":
            continue
        named = base_named_by(
            word, base_codes.met(), exclude=str(row.get("baseModel") or ""), aliases=base_codes.raw_codes()
        )
        if named:
            row["civitaiBaseModel"] = row.get("baseModel")
            row["baseModel"] = named
            row["baseFrom"] = "version-name"
            flags.remove(flag)
    base_model = row.get("baseModel") or ""
    code = base_codes.code(base_model) if base_model else None
    if code is not None:
        parts["base"] = format_part(code)
        flags = [flag for flag in flags if flag != "new-base-code"]

    undecided_words = set()
    for name in ("title", "version"):
        if name not in decided:
            undecided_words.update(format_part(str(parts.get(name) or "")).split())
    kept_flags = []
    for flag in flags:
        kind, _, word = flag.partition(":")
        if kind in _PARTS_FLAG_KINDS or flag in _FOLDER_FLAGS or flag in _CLASH_FLAGS or flag == "official-file":
            # (official-file: older dry runs flagged files that kept their download name; no longer.)
            continue
        if flag in _MAKER_FLAGS and "creator" in decided:
            continue
        if kind == "glued-name" and "title" in decided:
            continue
        if kind == "invented" and word.lower() not in undecided_words:
            continue
        if flag == "unparsed" and {"title", "version"} <= decided:
            continue
        kept_flags.append(flag)

    name_parts = NameParts(
        creator=str(parts.get("creator") or ""),
        title=str(parts.get("title") or ""),
        version=str(parts.get("version") or ""),
        precision=str(parts.get("precision") or ""),
        base=str(parts.get("base") or ""),
    )
    kept_flags.extend(_parts_flags(name_parts))
    kept_flags.extend(users_own_words(_name_check_flags(row, name_parts, base_codes), decided, name_parts.title, name_parts.version))
    new_stem = assemble(name_parts)
    moves = bool(row.get("newFolder"))
    changed = _changed(old_stem, name_parts) + (["folder"] if moves else [])
    row.update(
        newStem=new_stem,
        parts=asdict(name_parts),
        changed=changed,
        flags=list(dict.fromkeys(kept_flags)),
        status="unchanged" if new_stem == old_stem and not moves else "change",
        reason="",
    )


def _name_check_flags(row: dict, parts: NameParts, base_codes) -> list:
    """The renamer's base-word and version-format check, on the parts as they are now."""
    base_model = str(row.get("baseModel") or "")
    names = [base_model, parts.base]
    names.extend(name for name in row.get("modelBaseModels") or [] if isinstance(name, str))
    for known, code in base_codes.met().items():
        names.extend((known, code))
    names.extend(base_codes.raw_codes().values())
    return name_check_flags(
        parts.title, parts.version, base_vocabulary(names), xl_base=xl_is_base(base_model), base_model=base_model,
        creator=parts.creator,
    )


def _recheck_title_clashes(rows: list[dict], decisions) -> None:
    """Recompute "title-clash" on every named row, and the selection of rows whose flags changed."""
    clashing = title_clash_models(rows, lambda model_id: "title" in decisions.model(model_id))
    for row in rows:
        if row.get("status") not in _NAMED_STATUSES:
            continue
        old = list(row.get("flags") or [])
        flags = [flag for flag in old if flag != "title-clash"]
        if str(row.get("modelId")) in clashing:
            flags.append("title-clash")
        if flags != old:
            row["flags"] = flags
            row["selected"] = row.get("status") == "change" and not needs_review(flags)


def _recheck_folders(rows: list[dict], folders: set, folder_listing: dict) -> None:
    """Recompute "exists" and "collision" for the named rows from or into these folders, and their selection."""
    recheck_folder_flags(rows, folders, folder_listing)


def _named_by_civitai_or_you(row: dict) -> bool:
    """Whether a row's name came from Civitai's data (or the info found elsewhere) or from the user's
    decisions: not a file that keeps its own name and only goes along with its folder, nor versions
    the naming model could not tell apart, which keep the user's own names (``nameSource`` "file")."""
    return (
        row.get("status") in _NAMED_STATUSES
        and not isinstance(row.get(BEFORE_MOVE), dict)
        and row.get("nameSource") != "file"
    )


def _keeps_own_name(row: dict) -> bool:
    """Whether a named row is one of the versions named after their own files (``nameSource`` "file")."""
    return (
        row.get("status") in _NAMED_STATUSES
        and not isinstance(row.get(BEFORE_MOVE), dict)
        and row.get("nameSource") == "file"
    )


def apply_followups(
    rows: list[dict], steps: list[dict], result: dict, *, data_dir, decisions, base_codes, check_jobs=None
) -> dict:
    """After an apply: saved paths, sidecar titles, locked names, new base codes. Returns the job summary."""
    done = set(result.get("done") or [])
    rows_by_key = {row.get("key"): row for row in rows}
    rename_steps = [step for step in steps if step.get("kind") == "rename" and step.get("entry") in done]
    steps_of: dict = {}
    for step in rename_steps:
        steps_of.setdefault(step["entry"], []).append(step)
    renamed = list(steps_of)
    removed = {
        step["entry"] for step in steps
        if step.get("kind") == "trash" and step.get("entry") in done and step["entry"] not in steps_of
    }
    warnings: list = []

    def attempt(what: str, action: Callable[[], Any]) -> None:
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - the files are renamed; report, don't fail the job
            warnings.append(_short_error(f"{what}: {exc}"))

    # Only renames: a trash step's "to" is the survivor's path, not a new name.
    mapping = {step["from"]: step["to"] for step in rename_steps}
    attempt("Saved check results were not updated", lambda: rewrite_saved_paths(Path(data_dir), mapping))
    if check_jobs is not None:
        attempt("The check results shown were not updated", lambda: update_check_job_paths(check_jobs, mapping))

    for entry in renamed:
        row = rows_by_key.get(entry) or {}
        live_title = row.get("liveTitle")
        if not isinstance(live_title, str) or not live_title:
            continue  # Never fetched here: without the dry run's title the sidecar keeps its own.
        for step in steps_of[entry]:
            if str(step["to"]).lower().endswith(INFO_SIDECAR_SUFFIX):
                info_path = Path(step["to"])
                attempt(
                    f"The title in {info_path.name} was not updated",
                    lambda path=info_path, title=live_title: refresh_sidecar_title(path, title),
                )

    # A version whose files carry different version parts is remembered per file.
    versions_seen: dict = {}
    own_of_model: dict = {}
    for row in rows:
        if _named_by_civitai_or_you(row):
            versions_seen.setdefault(str(row.get("versionId")), set()).add((row.get("parts") or {}).get("version", ""))
        if _keeps_own_name(row):
            own_of_model.setdefault(str(row.get("modelId")), []).append(row)
    by_model: dict = {}
    for entry in renamed:
        row = rows_by_key.get(entry)
        if row and row.get("modelId"):
            by_model.setdefault(str(row["modelId"]), []).append(row)

    @decisions.saved_once()
    def remember_names() -> None:
        for model_id, model_rows in by_model.items():
            # Only names that came from Civitai (or the info found elsewhere) or from the user are
            # remembered: a file that keeps its own name says nothing about the model's.
            named = [row for row in model_rows if _named_by_civitai_or_you(row)]
            if named:
                parts = named[0].get("parts") or {}
                versions: dict = {}
                files: dict = {}
                for row in named:
                    version = (row.get("parts") or {}).get("version", "")
                    version_id = str(row.get("versionId"))
                    if len(versions_seen.get(version_id, ())) > 1:
                        files[str(row.get("fileKey"))] = version
                    else:
                        versions[version_id] = version
                attempt(
                    f"The names of model {model_id} were not remembered",
                    lambda m=model_id, p=parts, v=versions, f=files: decisions.lock_applied(
                        m, p.get("title", ""), p.get("creator", ""), versions=v, files=f
                    ),
                )
            # A file that keeps its own name keeps it per file, never as the model's: the ones renamed, and,
            # once the model's name is locked (which would end them), all the model's others, applied or not:
            # the lock only keeps the name you were shown.
            own = [row for row in model_rows if _keeps_own_name(row)]
            if named:
                own += own_of_model.get(model_id, [])
            if own:
                attempt(
                    f"The own names of model {model_id}'s files were not remembered",
                    lambda keys=sorted({str(row.get("fileKey")) for row in own}): decisions.lock_own_names(keys),
                )
            for row in model_rows:
                base_model = row.get("baseModel") or ""
                code = (row.get("parts") or {}).get("base", "")
                if "new-base-code" in (row.get("flags") or []) and base_model and code and base_codes.code(base_model) is None:
                    attempt(
                        f"The base code for {base_model} was not saved",
                        lambda b=base_model, c=code: base_codes.learn(b, c),
                    )

    attempt("The names were not remembered", remember_names)

    return {
        "renamed": len(renamed),
        "removed": len(removed),
        "skipped": list(result.get("skipped") or []),
        "warnings": warnings,
    }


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


def _is_naming_model_url(url: str) -> bool:
    """Whether ``url`` is on Hugging Face over https, as the naming model's own address is."""
    if not isinstance(url, str) or "\\" in url:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == "huggingface.co" and not (parts.username or parts.password)


def download_naming_model(
    folder: Path,
    *,
    progress: Callable[[int, int, str], Any],
    control,
    http_get: Optional[Callable[..., Any]] = None,
    url: str = NAMING_MODEL_URL,
    filename: str = NAMING_MODEL_FILENAME,
    chunk_size: int = 8 * _MB,
) -> str:
    """Stream the naming model into ``folder`` through a ``.part`` file.

    Returns the file name, or "" when stopped. Never replaces an existing file.
    """
    if not _is_naming_model_url(url):
        raise ValueError(f"Refused to download the naming model from {url}")
    folder = Path(folder)
    target = folder / filename
    part = folder / (filename + ".part")
    if os.path.lexists(target):
        raise FileExistsError(f"{target} already exists")
    if http_get is None:
        import requests

        http_get = requests.get
    folder.mkdir(parents=True, exist_ok=True)
    stopped = False
    try:
        with http_get(url, stream=True, timeout=60, headers={"User-Agent": USER_AGENT}) as response:
            if not response.ok:
                raise OSError(f"The naming model download failed (HTTP {response.status_code} {response.reason}).")
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            written = 0
            with part.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    # Never paused: a stalled stream times out and the download is lost.
                    if control.is_cancelled():
                        stopped = True
                        break
                    if not chunk:
                        continue
                    fh.write(chunk)
                    written += len(chunk)
                    progress(
                        written // _MB,
                        total // _MB,
                        f"Downloading the naming model: {written // _MB} of {total // _MB} MB",
                    )
        if stopped:
            part.unlink(missing_ok=True)
            return ""
        if total and written != total:
            raise OSError(f"The naming model download stopped early ({written} of {total} bytes).")
        if os.path.lexists(target):
            raise FileExistsError(f"{target} already exists")
        part.rename(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return filename
