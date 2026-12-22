"""The job routes: start a scan, follow, page through, pause and stop any job, and hide releases."""

from __future__ import annotations

import asyncio

from aiohttp import web

from .download_queue import MODEL_DOWNLOAD_JOB
from .jobs import JOB_NOT_FOUND_ERROR, JOB_RUNNING_ERROR, MATURE_MODES, RESULT_MODES
from .naming_model_download import NAMING_MODEL_DOWNLOAD_JOB
from .path_resolver import normalize_model_types
from .rename_status import interrupted_rename
from .routes_shared import add_routes, journal_pending_response, read_body, refused

DOWNLOAD_PAUSE_ERROR = "The naming model download cannot be paused. Stop it to cancel; it then starts over."
MODEL_DOWNLOAD_PAUSE_ERROR = "Downloads cannot be paused. Stop cancels them."
# The download jobs, each refusing a pause in its own words.
_PAUSE_ERRORS = {
    NAMING_MODEL_DOWNLOAD_JOB: DOWNLOAD_PAUSE_ERROR,
    MODEL_DOWNLOAD_JOB: MODEL_DOWNLOAD_PAUSE_ERROR,
}


def _register_job_routes(routes, config_store, updater_service, job_manager, archive_store, journal=None) -> None:
    here = JobRoutes(config_store, updater_service, job_manager, archive_store, journal)
    add_routes(
        routes,
        ("post", "/warp-studio/updater/jobs/scan", here.start_scan),
        # Before the job by its id, which would take "active" for one.
        ("get", "/warp-studio/updater/jobs/active", here.get_active),
        ("get", "/warp-studio/updater/jobs/{job_id}", here.get),
        ("get", "/warp-studio/updater/jobs/{job_id}/items", here.get_items),
        ("post", "/warp-studio/updater/jobs/{job_id}/pause", here.pause),
        ("post", "/warp-studio/updater/jobs/{job_id}/resume", here.resume),
        ("post", "/warp-studio/updater/jobs/{job_id}/stop", here.stop),
        ("post", "/warp-studio/updater/archived-updates", here.archive_updates),
        ("post", "/warp-studio/updater/archived-updates/restore", here.restore_updates),
    )


class JobRoutes:
    def __init__(self, config_store, updater_service, job_manager, archive_store, journal) -> None:
        self.config_store = config_store
        self.updater_service = updater_service
        self.job_manager = job_manager
        self.archive_store = archive_store
        self.journal = journal

    async def start_scan(self, request):
        payload = _normalize_job_payload(await read_body(request))
        if interrupted_rename(self.journal, self.job_manager):
            # Files are half renamed: a scan would record their temporary names.
            return journal_pending_response(self.journal)
        job = self.job_manager.start(
            "scan",
            lambda progress, item, control: self.updater_service.run_scan(payload, progress, item, control),
        )
        if not job:
            return refused(409, JOB_RUNNING_ERROR)
        return web.json_response({"jobId": job.id})

    async def get_active(self, request):  # noqa: ARG002
        active = self.job_manager.get_active()
        return web.json_response({"job": active.as_dict(include_items=False) if active else None})

    async def get(self, request):
        return _job_response(self.job_manager.get(_job_id(request)), include_items=_flag(request, "includeItems"))

    async def get_items(self, request):
        job_id = _job_id(request)
        query = request.query
        mode = query.get("mode", "").strip().lower() or None
        if mode is not None and mode not in RESULT_MODES:
            return refused(400, "invalid mode")
        mature = query.get("mature", "").strip().lower()
        if mature not in MATURE_MODES:
            mature = str(self.config_store.get().get("matureMode") or "show")

        # Regrouping every item is heavy on a big library: off the event loop (get_items takes its own lock).
        result = await asyncio.to_thread(
            self.job_manager.get_items,
            job_id,
            offset=_read_int_query(request, "offset", default=0, minimum=0, maximum=10_000_000),
            limit=_read_int_query(request, "limit", default=25, minimum=1, maximum=500),
            mode=mode,
            model_types=_read_multi_query(request, "modelType"),
            base_models=_read_multi_query(request, "baseModel"),
            sort=query.get("sort", "").strip().lower() or None,
            show_hidden=_flag(request, "showHidden"),
            group_by=query.get("groupBy", "").strip() or None,
            then_by=query.get("thenBy", "").strip() or None,
            mature=mature,
            collapsed=_read_multi_query(request, "collapsed"),
            find=query.get("find", "").strip(),
        )
        if not result:
            return refused(404, JOB_NOT_FOUND_ERROR)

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

    async def pause(self, request):
        job_id = _job_id(request)
        existing = self.job_manager.get(job_id)
        if _unpausable(existing):
            # A paused stream times out on the server's side and the download is lost.
            return refused(409, _PAUSE_ERRORS[existing.type])
        return _job_response(self.job_manager.pause(job_id))

    async def resume(self, request):
        return _job_response(self.job_manager.resume(_job_id(request)))

    async def stop(self, request):
        return _job_response(self.job_manager.cancel(_job_id(request)))

    async def archive_updates(self, request):
        return await _hide_or_restore(request, self.archive_store.archive)

    async def restore_updates(self, request):
        return await _hide_or_restore(request, self.archive_store.restore)


def _job_id(request) -> str:
    return request.match_info.get("job_id", "")


def _job_response(job, *, include_items: bool = False) -> web.Response:
    if not job:
        return refused(404, JOB_NOT_FOUND_ERROR)
    return web.json_response(job.as_dict(include_items=include_items))


async def _hide_or_restore(request, change) -> web.Response:
    model_id, version_ids = _normalize_archive_payload(await read_body(request))
    if not model_id or not version_ids:
        return refused(400, "modelId and versionIds are required")
    return web.json_response({"modelId": model_id, "archivedVersionIds": change(model_id, version_ids)})


def _unpausable(job) -> bool:
    """A download job: a paused stream would time out on the server's side."""
    return job is not None and getattr(job, "type", None) in _PAUSE_ERRORS


def _normalize_job_payload(payload: dict) -> dict:
    model_types = normalize_model_types(payload.get("modelTypes"))
    return {
        "modelTypes": model_types,
        "includeCustomPaths": bool(payload.get("includeCustomPaths", True)),
        "refetchMetadata": bool(payload.get("refetchMetadata", False)),
        "forceRehash": bool(payload.get("forceRehash", False)),
        "includeArchive": payload.get("includeArchive") is True,
    }


def _flag(request, key: str) -> bool:
    return request.query.get(key, "0").lower() in ("1", "true", "yes")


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
    raw = payload.get("versionIds")
    version_ids = {str(value).strip() for value in raw if value is not None} if isinstance(raw, list) else set()
    return model_id, sorted(version_ids - {""})
