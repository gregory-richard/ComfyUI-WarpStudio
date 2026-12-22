"""The model routes: downloads, a model from a link, Archive and Unarchive, and Delete."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from aiohttp import web

from .archive import archive_reference_path, load_archive_items
from .civitai_client import CivitaiClient, CivitaiRequestError
from .constants import SUPPORTED_MODEL_EXTENSIONS
from .download_queue import MODEL_DOWNLOAD_JOB, DownloadQueue, run_queue
from .download_requests import (
    DOWNLOAD_BUSY_ERROR,
    NOT_OFFERED_ERROR,
    PICKED_FILE_ERROR,
    UNLISTED_FILE_ERROR,
    archived_weights,
    delete_problem,
    download_problem,
    gallery_request,
    is_model_download,
    listed_weights,
    move_request,
    offered_release,
    recheck,
    updates_request,
)
from .jobs import CHECK_JOB, JOB_NOT_FOUND_ERROR, job_entry
from .model_actions import DownloadContext, delete_model, download_one
from .model_download import DownloadError, DownloadStopped
from .model_files import MODEL_FOLDER_KEYS, folder_roots, lora_roots, resolve_name
from .model_moves import FILE_GONE_ERROR, MOVE_SOURCES, MoveContext, move_one
from .new_model import Library, LookupRefused, look, new_model_request, own_payload, propose
from .path_resolver import resolve_model_roots
from .release_files import owned_file, release_files
from .rename_apply import send2trash_available, send_to_trash
from .rename_status import naming_generator, naming_setup
from .routes_shared import (
    LISTED_FILE_REQUIRED_ERROR,
    UNKNOWN_KIND_ERROR,
    add_routes,
    archive_folder_of,
    clean_id,
    in_held_thread,
    read_body,
    refused,
    this_pc_only,
    type_folders,
    while_waited_for,
)
from .updater_service import UpdaterService, client_from_settings

DELETE_HOLD = "delete"
DOWNLOAD_HANDOVER_ERROR = "The download could not start after the other job. Try again."
DOWNLOAD_SOURCE_ERROR = 'source must be "updates", "gallery" or "new"'
OTHER_FILE_ERROR = "Another file of this version is downloading. Try again when it's done."
RELEASE_IDS_REQUIRED_ERROR = "modelId and versionId are required"
MOVE_PAYLOAD_ERROR = 'jobId, the path of a listed file and to ("archive" or "drive") are required'
# Models a pasted link named, kept so their names need no second look-up.
LOOKED_UP_MODELS = 8
RELEASE_FILES_TIMEOUT = 10
_DOWNLOAD_SOURCES = ("updates", "gallery", "new")
_MOVE_PLACES = ("archive", "drive")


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
    here = ModelRoutes(
        config_store, job_manager, decisions, base_codes, answer_cache, journal,
        updater_service or UpdaterService(config_store), release_names,
    )
    job_manager.add_finish_listener(here.forget_moves_after_a_check)
    add_routes(
        routes,
        ("get", "/warp-studio/updater/release-files", here.list_release_files),
        ("post", "/warp-studio/updater/moves", this_pc_only(here.start_move)),
        ("post", "/warp-studio/updater/new-model/look", this_pc_only(here.look_up_model)),
        ("post", "/warp-studio/updater/new-model/name", this_pc_only(here.name_new_model)),
        ("post", "/warp-studio/updater/downloads", this_pc_only(here.start_download)),
        ("get", "/warp-studio/updater/downloads", here.get_downloads),
        ("post", "/warp-studio/updater/downloads/{request_id}/stop", here.stop_download),
        ("post", "/warp-studio/updater/delete-model", this_pc_only(here.delete_library_file)),
        ("post", "/warp-studio/updater/delete-file", this_pc_only(here.delete_listed_file)),
    )
    return here.queue


class ModelRoutes:
    def __init__(
        self, config_store, job_manager, decisions, base_codes, answer_cache, journal, updater_service, release_names
    ) -> None:
        self.config_store = config_store
        self.job_manager = job_manager
        self.decisions = decisions
        self.base_codes = base_codes
        self.answer_cache = answer_cache
        self.journal = journal
        self.updater_service = updater_service
        self.release_names = release_names
        self.queue = DownloadQueue()
        self.looked_up: dict[str, dict] = {}

    # --- the download job ---

    def _run_queue(self, progress, emit, control):  # noqa: ARG002
        return run_queue(self.queue, self._run_request, progress=progress, control=control)

    def _run_request(self, request, report, should_stop) -> None:
        problem = recheck(request, journal_pending=self.journal.pending() is not None)
        if problem:
            raise DownloadError(problem)
        if request.source in MOVE_SOURCES:
            ctx = MoveContext(self.job_manager, self.config_store.data_dir, archive_folder_of(self.config_store))
            move_one(request, report=report, should_stop=should_stop, ctx=ctx)
            # The file's row in its new place may carry the key of its last trip away from it.
            self.queue.forget_moves_from(request.move_to)
            return
        ctx = download_context(
            self.config_store, self.job_manager, self.decisions, self.base_codes, self.answer_cache, self.journal,
            self.release_names,
        )
        download_one(request, report=report, should_stop=should_stop, ctx=ctx)

    def forget_moves_after_a_check(self, record) -> None:
        if record.type == CHECK_JOB and record.status == "completed":
            self.queue.forget_finished_moves()

    # --- what the requests are made from ---

    def _folders_of(self, model_type: str) -> list[Path]:
        return type_folders(self.updater_service, [model_type]).get(model_type, [])

    def _archive_reference(self, item: dict) -> Optional[Path]:
        """The D folder an archived row's archive folder mirrors, as a reference path there."""
        folder = archive_folder_of(self.config_store)
        model_type = str(item.get("modelType") or "")
        if not folder or not model_type:
            return None
        type_roots = type_folders(self.updater_service, [model_type])
        return archive_reference_path(Path(folder), Path(item["modelPath"]), model_type, type_roots)

    def _download_problem(self) -> Optional[tuple]:
        return download_problem(self.job_manager.get_active(), journal_pending=self.journal.pending() is not None)

    async def _submit(self, made) -> web.Response:
        """Queue what was made of a request (or refuse it), and answer with the request held."""
        if isinstance(made, tuple):
            return refused(*made)
        held, job_id = await submit_download(self.queue, self.job_manager, made, self._run_queue)
        if held.file_id != made.file_id:
            return refused(409, OTHER_FILE_ERROR)
        if job_id is None and held.state == "error":
            return refused(409, held.error)
        return web.json_response({"request": held.as_dict(), "jobId": job_id})

    # --- downloads ---

    async def list_release_files(self, request):
        # Read-only: the files of a release the check offers, for Download's list,
        # the one most like the user's own file of the model first.
        job_id, model_id, version_id = (
            clean_id(request.query.get(key)) for key in ("jobId", "modelId", "versionId")
        )
        if not _are_ids(model_id, version_id):
            return refused(400, RELEASE_IDS_REQUIRED_ERROR)
        job = self.job_manager.get(job_id) if job_id else None
        if job is None or job.type != CHECK_JOB:
            return refused(404, JOB_NOT_FOUND_ERROR)
        items = [
            entry
            for entry in list(job.items)
            if isinstance(entry, dict) and str(entry.get("modelId") or "") == model_id
        ]
        if not any(offered_release(item, version_id) for item in items):
            return refused(400, NOT_OFFERED_ERROR)
        # Every file of the model the user has or had (a deleted row still says which). The
        # VAE or text encoder beside it says nothing of which variant of the model they keep.
        variants = [item for item in items if not item.get("helperFile")]
        owned = await asyncio.to_thread(lambda: [owned_file(item) for item in variants])
        # Asked while Download spins: a short wait and one try, then the panel takes the main file.
        client = client_from_settings(self.config_store.get(), max_timeout=RELEASE_FILES_TIMEOUT, max_retries=0)
        try:
            model = await asyncio.to_thread(client.get_model, model_id, raise_on_error=True)
        except CivitaiRequestError as exc:
            return refused(502, str(exc))
        return web.json_response(release_files(model if isinstance(model, dict) else {}, version_id, owned))

    async def start_download(self, request):
        raw = await read_body(request)
        payload = _normalize_download_payload(raw)
        problem = self._download_problem()
        if problem:
            return refused(*problem)
        source = payload["source"]
        # Each looks at the disk for what it names: off the event loop.
        if source == "updates":
            job = self.job_manager.get(payload["jobId"]) if payload["jobId"] else None
            made = await asyncio.to_thread(
                updates_request,
                payload,
                job,
                can_trash=send2trash_available(),
                queue=self.queue,
                archive_reference=self._archive_reference,
            )
        elif source == "gallery":
            made = await asyncio.to_thread(lambda: gallery_request(payload, lora_roots()))
        elif source == "new":
            made = await asyncio.to_thread(new_model_request, raw, roots_for=self._folders_of)
        else:
            return refused(400, DOWNLOAD_SOURCE_ERROR)
        return await self._submit(made)

    async def get_downloads(self, request):  # noqa: ARG002
        active = self.job_manager.get_active()
        records = self.queue.snapshot()
        for record in records:
            if record["source"] == "new" and record["state"] == "done":
                # The box that asked for it says which versions it did not replace.
                record["alsoHere"] = self.job_manager.versions_beside(record["modelId"], record["versionId"])
        return web.json_response(
            {"jobId": _download_job_id(active), "requests": records, "canTrash": send2trash_available()}
        )

    async def stop_download(self, request):
        held = self.queue.stop(request.match_info.get("request_id", ""))
        if held is None:
            return refused(404, "download not found")
        if self.queue.waiting() == 0 and not is_model_download(self.job_manager.get_active()):
            # Nothing waits for the reserved slot any more.
            self.job_manager.release_reservation()
        return web.json_response({"request": held.as_dict()})

    # --- a model from a link ---

    async def look_up_model(self, request):
        # Read-only: what a pasted Civitai link names, where it would go and what the user has of it.
        url = (await read_body(request)).get("url")

        def work():
            archive_folder = archive_folder_of(self.config_store)
            return look(
                _lookup_client(self.config_store.get()),
                url,
                library_for=lambda types: Library(type_folders(self.updater_service, types)),
                base_codes=self.base_codes,
                archived=load_archive_items(self.config_store.data_dir, archive_folder) if archive_folder else (),
            )

        try:
            model, payload = await asyncio.to_thread(work)
        except LookupRefused as exc:
            return refused(400, str(exc))
        except CivitaiRequestError as exc:
            return refused(502, str(exc))
        self.looked_up.pop(payload["modelId"], None)
        self.looked_up[payload["modelId"]] = model
        while len(self.looked_up) > LOOKED_UP_MODELS:
            del self.looked_up[next(iter(self.looked_up))]
        return web.json_response(payload)

    async def name_new_model(self, request):
        # The name suggested for one version of a looked-up model. The naming model works for a
        # while; when the panel no longer waits (another version, the box closed), it stops.
        # It also waits behind a running workflow: "quick" answers at once, without it.
        payload = await read_body(request)
        model_id, version_id, file_id, model_type = (
            clean_id(payload.get(key)) for key in ("modelId", "versionId", "fileId", "modelType")
        )
        if not _are_ids(model_id, version_id):
            return refused(400, RELEASE_IDS_REQUIRED_ERROR)

        def work(unwanted):
            config = self.config_store.get()
            model = self.looked_up.get(model_id) or _lookup_client(config).get_model(model_id, raise_on_error=True)
            quick = payload.get("quick") is True
            generator, clip = (None, "") if quick else naming_generator(config, self.journal, unwanted)
            return propose(
                model if isinstance(model, dict) else {},
                version_id,
                file_id,
                model_type=model_type,
                own=own_payload(payload.get("own")),
                generator=generator,
                decisions=self.decisions,
                base_codes=self.base_codes,
                cache=self.answer_cache,
                release_names=self.release_names,
                clip_name=clip,
                should_stop=unwanted,
            )

        try:
            with while_waited_for(request) as unwanted:
                name = await asyncio.to_thread(work, unwanted)
        except CivitaiRequestError as exc:
            return refused(502, str(exc))
        except DownloadStopped:
            return refused(409, "Stopped")  # nobody reads it
        if name is None:
            return refused(404, PICKED_FILE_ERROR)
        return web.json_response(name)

    # --- Archive and Unarchive ---

    async def start_move(self, request):
        # Archive or Unarchive a version row of an Updates or Issues card: found by the
        # check job's own row, never by the posted path alone.
        payload = _normalize_move_payload(await read_body(request))
        if not all(payload.values()):
            return refused(400, MOVE_PAYLOAD_ERROR)
        problem = self._download_problem()
        if problem:
            return refused(*problem)
        job = self.job_manager.get(payload["jobId"])

        def build():
            # Reads both drives and the model folders: off the event loop.
            return move_request(
                payload,
                job,
                queue=self.queue,
                archive_folder=archive_folder_of(self.config_store),
                roots_for=self._folders_of,
                model_roots=type_folders(self.updater_service),
                can_trash=send2trash_available(),
            )

        return await self._submit(await asyncio.to_thread(build))

    # --- Delete ---

    async def delete_library_file(self, request):
        payload = await read_body(request)
        name = clean_id(payload.get("name"))
        kind = payload.get("kind", "loras")
        if kind not in MODEL_FOLDER_KEYS:
            return refused(400, UNKNOWN_KIND_ERROR)

        def find():
            if not name.lower().endswith(tuple(SUPPORTED_MODEL_EXTENSIONS)):
                return None
            return resolve_name(folder_roots(kind), name)

        weights = await asyncio.to_thread(find)
        problem = delete_problem(
            self.job_manager.get_active(), queue=self.queue, weights=weights, can_trash=send2trash_available()
        )
        if problem:
            return refused(*problem)
        return await self._delete(weights, within=folder_roots(kind))

    async def delete_listed_file(self, request):
        # A version row of an Updates or Issues card: found by the check job's own
        # row, never by the posted path alone. An archived row's file goes to the
        # archive drive's recycle bin, and only from inside the archive folder.
        payload = await read_body(request)
        job_id, wanted = payload.get("jobId"), payload.get("path")
        if not isinstance(job_id, str) or not job_id.strip() or not isinstance(wanted, str) or not wanted.strip():
            return refused(400, LISTED_FILE_REQUIRED_ERROR)
        job = self.job_manager.get(job_id.strip())
        if job is None or job.type != CHECK_JOB:
            return refused(404, JOB_NOT_FOUND_ERROR)
        entry = job_entry(job, wanted)
        if entry is None:
            return refused(404, UNLISTED_FILE_ERROR)
        _listed, item = entry
        archive_folder = ""
        if item.get("archived"):
            archive_folder = archive_folder_of(self.config_store)
            weights = await asyncio.to_thread(archived_weights, item, archive_folder)
            if isinstance(weights, tuple):
                return refused(*weights)
            within = [Path(archive_folder)]
        else:
            weights = await asyncio.to_thread(listed_weights, item, wanted)
            type_roots = await asyncio.to_thread(type_folders, self.updater_service)
            within = [root for roots in type_roots.values() for root in roots]
        problem = delete_problem(
            self.job_manager.get_active(),
            queue=self.queue,
            weights=weights,
            can_trash=send2trash_available(),
            gone_message=FILE_GONE_ERROR,
        )
        if problem:
            return refused(*problem)
        # Once it is gone its release is new again: its card offers Download, not "Downloaded".
        return await self._delete(
            weights, within=within, archive_folder=archive_folder, version_id=str(item.get("localVersionId") or "")
        )

    async def _delete(
        self, weights: Path, *, within: list[Path], archive_folder: str = "", version_id: str = ""
    ) -> web.Response:
        # Beside a download, as delete_problem allows (it refuses a file the queue is
        # replacing or moving); no other job may start while files go to the Recycle Bin.
        hold = self.job_manager.hold(DELETE_HOLD, beside=(MODEL_DOWNLOAD_JOB,))
        if hold is None:
            return refused(409, DOWNLOAD_BUSY_ERROR)

        def work():
            return delete_model(
                weights,
                within=within,
                trash=send_to_trash,
                job_manager=self.job_manager,
                data_dir=self.config_store.data_dir,
                archive_folder=archive_folder,
            )

        with hold:
            try:
                result = await in_held_thread(hold, work)
            except DownloadError as exc:
                return refused(500, str(exc))
        if version_id:
            self.queue.forget_finished(f"version:{version_id}")
        return web.json_response(result)


def _are_ids(*values: str) -> bool:
    return all(value.isascii() and value.isdigit() for value in values)


def _normalize_download_payload(payload: dict) -> dict:
    """Known keys only: the source, stripped strings, and Replace only for a literal true."""
    source = clean_id(payload.get("source"))
    cleaned = {"source": source if source in _DOWNLOAD_SOURCES else ""}
    for key in ("jobId", "modelId", "versionId", "modelPath", "name", "fileId"):
        cleaned[key] = clean_id(payload.get(key))
    cleaned["replace"] = payload.get("replace") is True
    return cleaned


def _normalize_move_payload(payload: dict) -> dict:
    """Known keys only: the job, the listed path (kept as it is) and the drive it goes to."""
    path = payload.get("path")
    place = clean_id(payload.get("to"))
    return {
        "jobId": clean_id(payload.get("jobId")),
        "path": path if isinstance(path, str) and path.strip() else "",
        "to": place if place in _MOVE_PLACES else "",
    }


def _lookup_client(config: dict) -> CivitaiClient:
    """A client for a question the panel waits for: a few tries, not the patience of a check."""
    return client_from_settings(config, max_retries=1)


def download_context(
    config_store, job_manager, decisions, base_codes, answer_cache, journal, release_names=None
) -> DownloadContext:
    """What one download needs, built on the job thread: it reads the naming models' headers."""
    config = config_store.get()
    _status, make_generator, clip = naming_setup(config, journal)

    def make_client(should_stop):
        # A new client for every download: nothing of an earlier lookup is kept,
        # so early access is asked again.
        return client_from_settings(config, should_stop=should_stop)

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


# --- starting the download job ---------------------------------------------------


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
        # When it no longer waits, the finish listener's job already took it while this one was closing.
        taker = _slot_taker(job_manager, active) if held.state == "waiting" else ""
        if taker:
            job = _wait_behind(taker, queue, job_manager, runner)
            if job is not None:
                return held, job.id
            active = job_manager.get_active()
        return held, _download_job_id(active)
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
            return held, _download_job_id(active)
        taker = _slot_taker(job_manager, active)
        if taker:
            job = _wait_behind(taker, queue, job_manager, runner)
            return held, job.id if job is not None else None
        if attempt + 1 < attempts:
            await asyncio.sleep(delay)
    queue.abandon(held, DOWNLOAD_BUSY_ERROR)
    job_manager.release_reservation()
    return held, None


def _download_job_id(active) -> Optional[str]:
    return active.id if is_model_download(active) else None


def _wait_behind(taker: str, queue, job_manager, runner):
    """Let the download job start next, once ``taker`` is done; returns the job if it could start now."""
    job_manager.reserve(MODEL_DOWNLOAD_JOB)
    queue.wait_for(taker)
    _ensure_finish_listener(queue, job_manager, runner)
    # That job may have ended before the listener was there to hear it.
    return _start_waiting(queue, job_manager, runner)


def _slot_taker(job_manager, active) -> str:
    """What a download waits for: the type of the ``active`` job, or the name of a hold; "" for neither.

    A download job counts as neither: it closes in a moment.
    """
    if active is not None:
        return "" if is_model_download(active) else active.type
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
