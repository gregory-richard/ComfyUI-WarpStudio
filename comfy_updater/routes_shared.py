"""What the groups of routes share: registering behind the guard, reading a request, refusing one."""

from __future__ import annotations

import asyncio
import functools
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .model_files import MODEL_FOLDER_KEYS
from .rename_status import JOURNAL_PENDING_ERROR, journal_status
from .request_guard import THIS_PC_ERROR, guarded, this_pc_rejection

LISTED_FILE_REQUIRED_ERROR = "jobId and the path of a listed file are required"
UNKNOWN_KIND_ERROR = "kind must be one of " + ", ".join(MODEL_FOLDER_KEYS)


def add_routes(routes, *table) -> None:
    """Register each ``(method, path, handler)``, refusing requests that did not come from the panel.

    See request_guard. A route that changes files gets its handler through ``this_pc_only``.
    """
    for method, path, handler in table:
        getattr(routes, method)(path)(guarded(handler))


def this_pc_only(handler):
    """Wrap a route that changes files: only a browser on this PC may use it.

    See request_guard.this_pc_rejection. Refused before the request is read.
    """

    @functools.wraps(handler)
    async def wrapper(request):
        if this_pc_rejection(request):
            return refused(403, THIS_PC_ERROR)
        return await handler(request)

    return wrapper


def refused(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def journal_pending_response(journal) -> web.Response:
    return web.json_response({"error": JOURNAL_PENDING_ERROR, "journal": journal_status(journal)}, status=409)


async def read_body(request) -> dict:
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return payload if isinstance(payload, dict) else {}


def clean_id(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def archive_folder_of(config_store) -> str:
    """The archive folder set now, "" for none."""
    return str(config_store.get().get("archiveFolder") or "").strip()


def type_folders(updater_service, model_types=None) -> dict[str, list[Path]]:
    """The model folders by type, as the check walks them."""
    roots = updater_service.get_effective_roots(model_types)
    return {name: [Path(path) for path in paths] for name, paths in roots.items()}


@contextmanager
def while_waited_for(request):
    """Gives ``unwanted()``, true once nobody waits for the answer any more: the client went away
    (the dialog was closed) or the handler returned. Whatever still works for it then stops."""
    gone = threading.Event()
    try:
        yield lambda: gone.is_set() or getattr(request, "transport", True) is None
    finally:
        gone.set()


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
