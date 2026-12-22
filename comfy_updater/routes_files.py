"""A file of a job's results, on this PC: shown in its folder, or its local preview sent as an image."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Optional

from aiohttp import web

from .jobs import JOB_NOT_FOUND_ERROR, NOT_IN_RESULTS_ERROR, job_entry, short_error
from .request_guard import this_pc_rejection
from .routes_shared import LISTED_FILE_REQUIRED_ERROR, read_body, refused
from .show_in_folder import launch_detached, reveal_command
from .sidecar import preview_path_for

REVEAL_REMOTE_ERROR = "Show in folder works only on the computer ComfyUI runs on."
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
    payload = await read_body(request)
    job_id, wanted = payload.get("jobId"), payload.get("path")
    if not isinstance(job_id, str) or not job_id.strip() or not isinstance(wanted, str) or not wanted.strip():
        return refused(400, LISTED_FILE_REQUIRED_ERROR)
    job = get_job(job_id.strip())
    if job is None:
        return refused(404, JOB_NOT_FOUND_ERROR)
    entry = job_entry(job, wanted)
    if entry is None:
        return refused(400, NOT_IN_RESULTS_ERROR)
    listed, item = entry
    # Of the archive only its .civitai.info files are read, never a preview.
    data = None
    if not item.get("archived"):
        data = await asyncio.to_thread(_read_capped, preview_path_for(Path(listed)), _MAX_LOCAL_PREVIEW_BYTES)
    if data is None:
        return refused(404, "This file has no local preview.")
    if len(data) > _MAX_LOCAL_PREVIEW_BYTES:
        return refused(413, "The local preview is too large to show.")
    if not data.startswith(_PNG_SIGNATURE):
        return refused(415, "The local preview is not a PNG image.")
    return web.Response(body=data, content_type="image/png", headers={"Cache-Control": "no-cache"})


async def reveal_response(request, get_job, *, launch=launch_detached, platform: str = sys.platform):
    """Show a file from a job's results in the file manager.

    The file is named by ``path`` (it must be one the job itself listed) or by a
    dry run row's ``key`` (with ``survivor`` for its kept copy). Only for a
    browser on the machine ComfyUI runs on.
    """
    if this_pc_rejection(request):
        return refused(403, REVEAL_REMOTE_ERROR)
    payload = await read_body(request)
    job_id, key, wanted = payload.get("jobId"), payload.get("key"), payload.get("path")
    by_path = isinstance(wanted, str) and bool(wanted)
    if not isinstance(job_id, str) or not job_id.strip() or not (by_path or (isinstance(key, str) and key)):
        return refused(400, "jobId and the path or key of a listed file are required")
    job = get_job(job_id.strip())
    if job is None:
        return refused(404, JOB_NOT_FOUND_ERROR)
    if by_path:
        target, problem = await _listed_target(job, wanted)
    else:
        target, problem = _row_target(job, key, survivor=payload.get("survivor") is True)
    if problem:
        return refused(400, problem)
    path = Path(target)
    if not await _is_there(path):
        return refused(404, f"{path.name} is not there any more. Run a new dry run to see your files as they are now.")
    try:
        await asyncio.to_thread(launch, reveal_command(path, platform))
    except (OSError, ValueError) as exc:
        return refused(500, short_error(f"Could not open the folder: {exc}"))
    return web.json_response({"ok": True})


async def _is_there(file) -> bool:
    # An archive drive that sleeps takes seconds to answer: off the event loop.
    return await asyncio.to_thread(os.path.lexists, file)


async def _listed_target(job, wanted: str) -> tuple[str, str]:
    """The file to show for a path the job lists, or "" and why there is none."""
    entry = job_entry(job, wanted)
    if entry is None:
        return "", NOT_IN_RESULTS_ERROR
    listed, item = entry
    info = item.get("modelPath")
    # The weights of an info file alone on the drive aren't there: show the info file.
    if listed == item.get("filePath") and isinstance(info, str) and info and not await _is_there(listed):
        return info, ""
    return listed, ""


def _row_target(job, key: str, *, survivor: bool) -> tuple[str, str]:
    """The file to show for a dry run row (or its kept copy), or "" and why there is none."""
    row = next((item for item in job.items if isinstance(item, dict) and item.get("key") == key), None)
    if row is None:
        return "", "That file is not in this dry run."
    if survivor:
        target = row.get("survivorPath") if row.get("status") == "duplicate" else None
        if not target:
            return "", "That row has no kept copy."
    else:
        target = row.get("modelPath")
    if not isinstance(target, str) or not target:
        return "", "That row has no file."
    return target, ""
