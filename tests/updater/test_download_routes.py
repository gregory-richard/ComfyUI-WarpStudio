from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from comfy_updater.civitai_client import CivitaiRequestError
from comfy_updater import model_files
from comfy_updater.archive import load_archive_results, save_archive_results
from comfy_updater.config_store import ConfigStore
from comfy_updater.download_queue import (
    MODEL_DOWNLOAD_JOB,
    DownloadQueue,
    DownloadRequest,
    run_queue,
)
from comfy_updater.jobs import JobManager, JobRecord
from comfy_updater.model_actions import EARLY_ACCESS_ERROR
from comfy_updater.model_moves import MOVE_BUSY_ERROR
from comfy_updater.naming_ai import SYSTEM_PROMPT
from comfy_updater.release_names import ReleaseNameStore
from comfy_updater.rename_store import AnswerCache, BaseCodeStore, DecisionStore, RenameJournal
from comfy_updater.download_requests import (
    ARCHIVE_READ_ONLY_ERROR,
    DOWNLOAD_BUSY_ERROR,
    REPLACE_HELD_ERROR,
    REPLACE_MOVED_ERROR,
    UNLISTED_FILE_ERROR,
    delete_problem,
    download_problem,
    gallery_request,
    recheck,
    updates_request,
)
from comfy_updater.model_moves import ARCHIVE_UNREACHABLE_ERROR, FILE_GONE_ERROR
from comfy_updater.naming_model_download import NAMING_MODEL_DOWNLOAD_JOB
from comfy_updater.rename_status import JOURNAL_PENDING_ERROR
from comfy_updater.routes_jobs import (
    _PAUSE_ERRORS,
    DOWNLOAD_PAUSE_ERROR,
    MODEL_DOWNLOAD_PAUSE_ERROR,
    _unpausable,
)
from comfy_updater.routes_models import (
    DOWNLOAD_HANDOVER_ERROR,
    _normalize_download_payload,
    _register_model_action_routes,
    download_context,
    submit_download,
)


def _join_job_threads(timeout: float = 5.0) -> None:
    """Wait for every job thread a JobManager started (they are named after the job)."""
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and thread.name.startswith("civitai-updater-"):
            thread.join(timeout)
            if thread.is_alive():
                raise AssertionError(f"{thread.name} did not finish")


def _blocking_runner(event: threading.Event):
    def runner(progress, emit, control):
        event.wait(5)
        return {}, []

    return runner


def _blocking_download(queue: DownloadQueue, event: threading.Event):
    """A download job that runs nothing but, like the real one, leaves nothing waiting.

    A request still waiting when a job ends starts the next job, so a stand-in that
    ignores the queue starts one after another for the rest of the test run.
    """

    def runner(progress, emit, control):
        event.wait(5)
        queue.stop_all()
        return {}, []

    return runner


class _CountingJobManager(JobManager):
    """A real JobManager that remembers every start it was asked for, and the ones it granted."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list = []
        self.started: list = []

    def start(self, job_type, runner, seed_items=None, on_complete=None):
        self.asked.append(job_type)
        job = super().start(job_type, runner, seed_items=seed_items, on_complete=on_complete)
        if job is not None:
            self.started.append(job.id)
        return job


def _request(version_id: str) -> DownloadRequest:
    return DownloadRequest(
        key=f"version:{version_id}",
        source="updates",
        model_id="101",
        version_id=version_id,
        model_type="lora",
    )


def _remote(version_id: str, paid: str = "", paid_until: str = "") -> dict:
    return {
        "versionId": version_id,
        "versionName": f"v{version_id[-1]}",
        "versionDate": f"2026-0{version_id[-1]}-01T00:00:00.000Z",
        "paid": paid,
        "paidUntil": paid_until,
    }


def _iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).isoformat()


class _Dirs(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.folder = self.root / "loras"
        self.folder.mkdir()
        self.v1 = str(self.folder / "glow.safetensors")

    def item(self, **fields) -> dict:
        item = {
            "modelPath": self.v1,
            "filePath": self.v1,
            "modelType": "lora",
            "metadataOnly": False,
            "modelId": "101",
            "localVersionId": "201",
            "status": "ok",
            "remoteVersions": [_remote("203"), _remote("202"), _remote("201")],
        }
        item.update(fields)
        return item

    def check_job(self, items, job_id: str = "check-1") -> JobRecord:
        return JobRecord(id=job_id, type="check-updates", status="completed", items=items)

    def payload(self, **fields) -> dict:
        payload = {
            "source": "updates",
            "jobId": "check-1",
            "modelId": "101",
            "versionId": "202",
            "modelPath": self.v1,
            "name": "",
            "replace": False,
        }
        payload.update(fields)
        return _normalize_download_payload(payload)


class DownloadHelperTests(_Dirs):
    def tearDown(self) -> None:
        _join_job_threads()

    def test_a_job_of_another_kind_no_longer_refuses_a_download(self) -> None:
        manager = JobManager()
        release = threading.Event()
        try:
            manager.start("check-updates", _blocking_runner(release))
            active = manager.get_active()
            self.assertIsNone(download_problem(active, journal_pending=False))
            # An interrupted rename still refuses, whatever job runs.
            self.assertEqual(
                (409, JOURNAL_PENDING_ERROR), download_problem(active, journal_pending=True)
            )
        finally:
            release.set()
            _join_job_threads()
        apply_job = JobRecord(id="a", type="rename-apply", status="running")
        # A running apply holds the journal itself: the download waits for the job.
        self.assertIsNone(download_problem(apply_job, journal_pending=True))
        scan = JobRecord(id="s", type="scan", status="running")
        self.assertEqual((409, JOURNAL_PENDING_ERROR), download_problem(scan, journal_pending=True))
        self.assertEqual((409, JOURNAL_PENDING_ERROR), download_problem(None, journal_pending=True))
        self.assertIsNone(download_problem(None, journal_pending=False))

        release = threading.Event()
        try:
            manager.start(MODEL_DOWNLOAD_JOB, _blocking_runner(release))
            self.assertIsNone(download_problem(manager.get_active(), journal_pending=False))
        finally:
            release.set()

    def test_an_updates_request_carries_the_file_picked(self) -> None:
        job = self.check_job([self.item()])
        queue = DownloadQueue()
        made = updates_request(self.payload(fileId="2021"), job, can_trash=True, queue=queue)
        self.assertEqual("2021", made.file_id)
        self.assertEqual("", updates_request(self.payload(), job, can_trash=True, queue=queue).file_id)
        self.assertEqual(
            (400, "That file is not one of this release's."),
            updates_request(self.payload(fileId="20x1"), job, can_trash=True, queue=queue),
        )
        self.assertEqual(
            (400, "That file is not one of this release's."),
            updates_request(self.payload(fileId="2\u00b2"), job, can_trash=True, queue=queue),
        )

    def test_an_updates_request_is_checked_against_the_check_results(self) -> None:
        queue = DownloadQueue()
        held = DownloadRequest(
            key="version:203",
            source="updates",
            model_id="101",
            version_id="203",
            model_type="lora",
            replace_path=self.v1,
        )
        cases = [
            ("no job", None, self.payload(), True, (404, "job not found")),
            (
                "not a check",
                JobRecord(id="check-1", type="rename-dry-run", items=[self.item()]),
                self.payload(),
                True,
                (404, "job not found"),
            ),
            (
                "another file",
                self.check_job([self.item()]),
                self.payload(modelPath=str(self.folder / "glowV2.safetensors")),
                True,
                (400, "That file is not in these results."),
            ),
            (
                "another model",
                self.check_job([self.item()]),
                self.payload(modelId="102"),
                True,
                (400, "That file is not in these results."),
            ),
            (
                "no path",
                self.check_job([self.item()]),
                self.payload(modelPath=""),
                True,
                (400, "That file is not in these results."),
            ),
            (
                "another release",
                self.check_job([self.item()]),
                self.payload(versionId="999"),
                True,
                (400, "That release is not one of this model's."),
            ),
            (
                "paid for good",
                self.check_job([self.item(remoteVersions=[_remote("202", "permanent")])]),
                self.payload(),
                True,
                (409, EARLY_ACCESS_ERROR),
            ),
            (
                "early access",
                self.check_job(
                    [self.item(remoteVersions=[_remote("202", "early", _iso(timedelta(days=1)))])]
                ),
                self.payload(),
                True,
                (409, EARLY_ACCESS_ERROR),
            ),
            (
                "replace of metadata only",
                self.check_job([self.item(metadataOnly=True)]),
                self.payload(replace=True),
                True,
                (400, "Only a version on this drive can be replaced."),
            ),
            (
                "replace without the recycle bin",
                self.check_job([self.item()]),
                self.payload(replace=True),
                False,
                (409, "Replace needs the send2trash package."),
            ),
        ]
        for name, job, payload, can_trash, expected in cases:
            with self.subTest(name):
                self.assertEqual(
                    expected, updates_request(payload, job, can_trash=can_trash, queue=queue)
                )

        queue.submit(held)
        with self.subTest("held by another replace"):
            self.assertEqual(
                (409, REPLACE_HELD_ERROR),
                updates_request(
                    self.payload(replace=True),
                    self.check_job([self.item()]),
                    can_trash=True,
                    queue=queue,
                ),
            )

        item = self.item()
        job = self.check_job([self.item(modelPath=str(self.folder / "other.safetensors")), item])
        # The path as the panel sent it may be spelled differently; the item's own path is used.
        sent = os.path.join(str(self.folder), ".", "glow.safetensors")
        made = updates_request(
            self.payload(modelPath=sent), job, can_trash=False, queue=DownloadQueue()
        )
        self.assertIsInstance(made, DownloadRequest)
        self.assertEqual("version:202", made.key)
        self.assertEqual("updates", made.source)
        self.assertEqual("101", made.model_id)
        self.assertEqual("202", made.version_id)
        self.assertEqual("lora", made.model_type)
        self.assertEqual("", made.name)
        self.assertEqual(self.v1, made.reference_path)
        self.assertEqual("", made.replace_path)
        self.assertEqual(item, made.check_item)
        self.assertIsNot(item, made.check_item)
        self.assertIsNot(item["remoteVersions"], made.check_item["remoteVersions"])
        self.assertEqual("waiting", made.state)

        replace = updates_request(
            self.payload(replace=True), job, can_trash=True, queue=DownloadQueue()
        )
        self.assertEqual(self.v1, replace.replace_path)
        self.assertEqual(self.v1, replace.reference_path)

        metadata_only = self.item(
            metadataOnly=True, modelPath=str(self.folder / "glow.civitai.info")
        )
        made = updates_request(
            self.payload(modelPath=metadata_only["modelPath"]),
            self.check_job([metadata_only]),
            can_trash=True,
            queue=DownloadQueue(),
        )
        self.assertIsInstance(made, DownloadRequest)
        self.assertEqual("", made.replace_path)

    def test_an_early_access_window_that_ended_allows_the_download(self) -> None:
        ended = self.item(remoteVersions=[_remote("202", "early", _iso(timedelta(days=-1)))])
        made = updates_request(
            self.payload(), self.check_job([ended]), can_trash=True, queue=DownloadQueue()
        )
        self.assertIsInstance(made, DownloadRequest)
        self.assertEqual("version:202", made.key)

    def test_a_second_replace_of_the_same_file_is_refused(self) -> None:
        queue = DownloadQueue()
        job = self.check_job([self.item()])
        first = updates_request(
            self.payload(versionId="202", replace=True), job, can_trash=True, queue=queue
        )
        self.assertIsInstance(first, DownloadRequest)
        _held, needs_job = queue.submit(first)
        self.assertTrue(needs_job)

        self.assertEqual(
            (409, REPLACE_HELD_ERROR),
            updates_request(
                self.payload(versionId="203", replace=True), job, can_trash=True, queue=queue
            ),
        )
        self.assertEqual("That version is already being replaced.", REPLACE_HELD_ERROR)
        download = updates_request(self.payload(versionId="203"), job, can_trash=True, queue=queue)
        self.assertIsInstance(download, DownloadRequest)
        self.assertEqual("", download.replace_path)

        # Once the first replace is over, the file can be replaced again.
        queue.finish(queue.take_next(), "error", "failed")
        again = updates_request(
            self.payload(versionId="203", replace=True), job, can_trash=True, queue=queue
        )
        self.assertIsInstance(again, DownloadRequest)

    def test_a_gallery_request_names_a_missing_lora(self) -> None:
        other_root = self.root / "more-loras"
        other_root.mkdir()
        sub = self.folder / "studio-k"
        sub.mkdir()
        info_path = sub / "glow.civitai.info"
        info_path.write_text(
            json.dumps({"id": 202, "modelId": 101, "name": "v2"}), encoding="utf-8"
        )
        roots = [other_root, self.folder]
        name = os.path.join("studio-k", "glow.safetensors")

        self.assertEqual(
            (400, "The name of a LoRA is required."),
            gallery_request(
                _normalize_download_payload({"source": "gallery", "name": "  "}), roots
            ),
        )
        made = gallery_request(
            _normalize_download_payload({"source": "gallery", "name": f" {name} "}), roots
        )
        self.assertIsInstance(made, DownloadRequest)
        self.assertEqual(f"gallery:{name}", made.key)
        self.assertEqual("gallery", made.source)
        self.assertEqual("101", made.model_id)
        self.assertEqual("202", made.version_id)
        self.assertEqual("lora", made.model_type)
        self.assertEqual(name, made.name)
        self.assertEqual(str(info_path), made.reference_path)
        self.assertEqual("", made.replace_path)

        gone = (404, "Its info file is gone, or its weights are already there.")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "glow.civitai.info").write_text(
            json.dumps({"id": 202, "modelId": 101}), encoding="utf-8"
        )
        escaping = os.path.join("..", "elsewhere", "glow.safetensors")
        self.assertEqual(
            gone, gallery_request(_normalize_download_payload({"name": escaping}), roots)
        )
        (sub / "glow.safetensors").write_bytes(b"weights")
        self.assertEqual(gone, gallery_request(_normalize_download_payload({"name": name}), roots))

    def test_the_first_click_starts_the_job_and_the_next_ones_queue(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        release = threading.Event()
        ran: list = []

        def work(request, report, should_stop):
            release.wait(5)
            ran.append(request.key)

        def runner(progress, emit, control):
            return run_queue(queue, work, progress=progress, control=control)

        try:
            first, first_id = asyncio.run(submit_download(queue, manager, _request("202"), runner))
            second, second_id = asyncio.run(
                submit_download(queue, manager, _request("203"), runner)
            )
            again, again_id = asyncio.run(submit_download(queue, manager, _request("203"), runner))
        finally:
            release.set()
            _join_job_threads()
        self.assertIsNotNone(first_id)
        self.assertEqual(first_id, second_id)
        self.assertEqual(first_id, again_id)
        self.assertIs(second, again)
        self.assertEqual([MODEL_DOWNLOAD_JOB], manager.asked)
        self.assertEqual([first_id], manager.started)
        self.assertEqual(["version:202", "version:203"], ran)
        self.assertEqual(("done", "done"), (first.state, second.state))
        self.assertEqual(
            {"downloaded": 2, "moved": 0, "failed": 0, "stopped": 0}, manager.get(first_id).summary
        )

    def test_a_click_as_the_last_download_finishes_starts_a_new_job(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        drained = threading.Event()
        closing = threading.Event()
        ran: list = []

        def work(request, report, should_stop):
            ran.append(request.key)

        def runner(progress, emit, control):
            result = run_queue(queue, work, progress=progress, control=control)
            drained.set()
            # The job's closing tail: the queue is idle, JobManager still says running.
            closing.wait(5)
            return result

        timer = threading.Timer(0.1, closing.set)
        try:
            _first, first_id = asyncio.run(submit_download(queue, manager, _request("202"), runner))
            self.assertTrue(drained.wait(5))
            self.assertEqual("running", manager.get(first_id).status)
            timer.start()
            second, second_id = asyncio.run(
                submit_download(queue, manager, _request("203"), runner)
            )
        finally:
            closing.set()
            timer.cancel()
            timer.join(5)
            _join_job_threads()
        self.assertIsNotNone(second_id)
        self.assertNotEqual(first_id, second_id)
        self.assertEqual([first_id, second_id], manager.started)
        self.assertGreater(len(manager.asked), 2)  # refused while the first job was closing
        self.assertEqual(["version:202", "version:203"], ran)
        self.assertEqual("done", second.state)
        self.assertEqual("completed", manager.get(second_id).status)

    def test_a_click_while_another_kind_of_job_runs_waits(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        release = threading.Event()
        try:
            manager.start("check-updates", _blocking_runner(release))
            started = time.monotonic()
            request, job_id = asyncio.run(
                submit_download(
                    queue, manager, _request("202"), _blocking_download(queue, release), delay=1.0
                )
            )
            elapsed = time.monotonic() - started
            waits = (request.state, request.waiting_for)
        finally:
            release.set()
            _join_job_threads()
        self.assertIsNone(job_id)
        self.assertEqual(("waiting", "check-updates"), waits)
        self.assertLess(elapsed, 0.5)  # no polling: only a closing download job is waited for

    def test_one_listener_serves_every_waiting_download(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        release = threading.Event()
        ran: list = []

        def work(request, report, should_stop):
            ran.append(request.key)

        def runner(progress, emit, control):
            return run_queue(queue, work, progress=progress, control=control)

        try:
            manager.start("check-updates", _blocking_runner(release))
            first, _ = asyncio.run(submit_download(queue, manager, _request("202"), runner))
            second, _ = asyncio.run(submit_download(queue, manager, _request("203"), runner))
            self.assertEqual(1, len(manager._finish_listeners))
            self.assertEqual("check-updates", second.waiting_for)
        finally:
            release.set()
            _join_job_threads()
        _join_job_threads()
        self.assertEqual(["version:202", "version:203"], ran)
        self.assertEqual(("done", "done"), (first.state, second.state))

    def test_a_listener_firing_during_a_download_does_nothing(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        check = threading.Event()
        download = threading.Event()
        try:
            manager.start("check-updates", _blocking_runner(check))
            asyncio.run(
                submit_download(
                    queue, manager, _request("202"), _blocking_download(queue, download)
                )
            )
            listener = manager._finish_listeners[0]
            check.set()
            end = time.monotonic() + 5
            while len(manager.started) < 2 and time.monotonic() < end:
                time.sleep(0.005)
            self.assertEqual(2, len(manager.started))  # the check, then the download job
            queue.submit(_request("204"))
            listener(JobRecord(id="x", type="scan", status="completed"))
            self.assertEqual(2, len(manager.started))  # the running download job was left alone
        finally:
            check.set()
            download.set()
            _join_job_threads()

    def test_a_job_started_in_the_gap_does_not_take_the_slot_from_a_waiting_download(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        check = threading.Event()
        gap_job: list = []
        ran: list = []

        def gap_listener(record):
            # Runs before the download's listener, after the check's final status.
            if gap_job:
                return
            gap_job.append(manager.start("scan", lambda p, e, c: ({}, [])))

        manager.add_finish_listener(gap_listener)

        def work(request, report, should_stop):
            ran.append(request.key)

        def runner(progress, emit, control):
            return run_queue(queue, work, progress=progress, control=control)

        try:
            manager.start("check-updates", _blocking_runner(check))
            held, _ = asyncio.run(submit_download(queue, manager, _request("202"), runner))
            check.set()
            _join_job_threads()
            _join_job_threads()
        finally:
            check.set()
            _join_job_threads()
        self.assertEqual([None], gap_job)  # refused: the slot was reserved
        self.assertEqual(["version:202"], ran)
        self.assertEqual("done", held.state)

    def test_a_stale_reservation_does_not_outlive_the_download_job(self) -> None:
        queue = DownloadQueue()
        check = threading.Event()
        download = threading.Event()

        class _Manager(_CountingJobManager):
            hook = None

            def get_active(self):
                hook, self.hook = self.hook, None
                return hook() if hook else super().get_active()

        manager = _Manager()

        def work(request, report, should_stop):
            download.wait(5)

        def runner(progress, emit, control):
            return run_queue(queue, work, progress=progress, control=control)

        try:
            check_job = manager.start("check-updates", _blocking_runner(check))
            asyncio.run(submit_download(queue, manager, _request("202"), runner))

            def stale_read():
                # The check ends and its listener starts the download job before
                # the handler goes on with what it read: the check as still active.
                check.set()
                end = time.monotonic() + 5
                while len(manager.started) < 2 and time.monotonic() < end:
                    time.sleep(0.005)
                return check_job

            manager.hook = stale_read
            late, _ = asyncio.run(submit_download(queue, manager, _request("203"), runner))
            download.set()
            _join_job_threads()
            _join_job_threads()
        finally:
            check.set()
            download.set()
            _join_job_threads()
        self.assertEqual("done", late.state)
        self.assertIsNotNone(manager.start("scan", lambda p, e, c: ({}, [])))
        _join_job_threads()

    def test_a_request_is_not_stranded_when_the_other_job_ended_before_the_listener(self) -> None:
        queue = DownloadQueue()
        manager = _CountingJobManager()
        ran: list = []

        def work(request, report, should_stop):
            ran.append(request.key)

        def runner(progress, emit, control):
            return run_queue(queue, work, progress=progress, control=control)

        queue.submit(_request("201"))  # the queue is busy, but no listener and no job exist yet
        stale = JobRecord(id="gone", type="check-updates", status="running")

        class _Stale(_CountingJobManager):
            armed = True

            def get_active(self):
                if self.armed:
                    self.armed = False
                    return stale
                return super().get_active()

        manager = _Stale()
        try:
            held, job_id = asyncio.run(submit_download(queue, manager, _request("202"), runner))
            _join_job_threads()
        finally:
            _join_job_threads()
        self.assertIsNotNone(job_id)
        self.assertEqual("done", held.state)
        self.assertIn("version:202", ran)

    def test_a_listener_that_cannot_start_the_job_fails_the_waiting_requests(self) -> None:
        queue = DownloadQueue()

        class _Manager(_CountingJobManager):
            fail = False
            released = 0

            def start(self, job_type, runner, **kwargs):
                if self.fail and job_type == MODEL_DOWNLOAD_JOB:
                    raise RuntimeError("no thread")
                return super().start(job_type, runner, **kwargs)

            def release_reservation(self):
                self.released += 1
                super().release_reservation()

        manager = _Manager()
        check = threading.Event()
        try:
            manager.start("check-updates", _blocking_runner(check))
            held, _ = asyncio.run(submit_download(queue, manager, _request("202"), None))
            manager.fail = True
            check.set()
            _join_job_threads()
        finally:
            check.set()
            _join_job_threads()
        self.assertEqual("error", held.state)
        self.assertEqual(DOWNLOAD_HANDOVER_ERROR, held.error)
        self.assertGreaterEqual(manager.released, 1)
        self.assertIsNotNone(manager.start("scan", lambda p, e, c: ({}, [])))  # not reserved
        _join_job_threads()

    def _draining(self, queue: DownloadQueue) -> tuple:
        """(the keys downloaded, a download job's runner that notes them)."""
        ran: list = []

        def runner(progress, emit, control):
            return run_queue(
                queue, lambda request, report, should_stop: ran.append(request.key), progress=progress, control=control
            )

        return ran, runner

    def test_a_click_while_a_delete_holds_the_slot_waits_for_it(self) -> None:
        queue, manager = DownloadQueue(), JobManager()
        ran, runner = self._draining(queue)
        hold = manager.hold("delete")
        try:
            first, first_id = asyncio.run(
                submit_download(queue, manager, _request("202"), runner, attempts=2, delay=0.001)
            )
            second, second_id = asyncio.run(submit_download(queue, manager, _request("203"), runner))
            self.assertEqual([None, None], [first_id, second_id])
            self.assertEqual([("waiting", "delete")] * 2, [(r.state, r.waiting_for) for r in (first, second)])
        finally:
            hold.release()
            _join_job_threads()
        self.assertEqual(["version:202", "version:203"], ran)
        self.assertEqual(["done", "done"], [first.state, second.state])
        self.assertIsNotNone(manager.start("scan", lambda p, e, c: ({}, [])))  # nothing stays reserved
        _join_job_threads()

    def test_a_click_whose_job_cannot_start_fails_and_the_next_one_runs(self) -> None:
        queue, manager = DownloadQueue(), JobManager()
        ran, runner = self._draining(queue)
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            held, job_id = asyncio.run(submit_download(queue, manager, _request("202"), runner))
        self.assertIsNone(job_id)
        self.assertEqual(("error", DOWNLOAD_HANDOVER_ERROR), (held.state, held.error))

        held, job_id = asyncio.run(submit_download(queue, manager, _request("202"), runner))
        _join_job_threads()
        self.assertIsNotNone(job_id)
        self.assertEqual(("done", ["version:202"]), (held.state, ran))

    def test_a_click_that_outlasts_a_closing_download_job_is_abandoned(self) -> None:
        queue = DownloadQueue()

        class _Manager:
            def start(self, job_type, runner, **kwargs):
                return None

            def get_active(self):
                return JobRecord(id="closing", type=MODEL_DOWNLOAD_JOB)

            def release_reservation(self):
                pass

        request, job_id = asyncio.run(
            submit_download(queue, _Manager(), _request("202"), None, attempts=3, delay=0.001)
        )
        self.assertIsNone(job_id)
        self.assertEqual(("error", DOWNLOAD_BUSY_ERROR), (request.state, request.error))

    def test_a_request_waiting_behind_a_retrying_click_waits_too(self) -> None:
        queue = DownloadQueue()

        class _Manager:
            def __init__(self):
                self.starts = 0
                self.active = JobRecord(id="closing", type=MODEL_DOWNLOAD_JOB)

            def start(self, job_type, runner, **kwargs):
                self.starts += 1
                return None

            def get_active(self):
                return self.active

            def add_finish_listener(self, listener):
                pass

            def reserve(self, job_type):
                pass

            def release_reservation(self):
                pass

        manager = _Manager()
        outcome: list = []

        def first_click():
            outcome.append(
                asyncio.run(
                    submit_download(queue, manager, _request("202"), None, attempts=500, delay=0.01)
                )
            )

        thread = threading.Thread(target=first_click)
        thread.start()
        try:
            end = time.monotonic() + 5
            while manager.starts < 2 and time.monotonic() < end:
                time.sleep(0.005)
            self.assertGreaterEqual(manager.starts, 2)  # the first click is retrying
            second, _second_id = asyncio.run(submit_download(queue, manager, _request("203"), None))
            manager.active = JobRecord(id="other", type="check-updates")
        finally:
            thread.join(5)
        self.assertFalse(thread.is_alive())
        first, first_id = outcome[0]
        self.assertIsNone(first_id)
        self.assertEqual(("waiting", "check-updates"), (first.state, first.waiting_for))
        self.assertEqual("waiting", second.state)

    def test_a_click_on_a_request_already_taken_by_the_job_joins_it(self) -> None:
        queue = DownloadQueue()
        queue.submit(_request("202"))
        taken = queue.take_next()  # the download job took it: no longer waiting
        calls: list = []

        class _Manager:
            def __init__(self, active):
                self.active = active

            def start(self, job_type, runner, **kwargs):
                calls.append("start")

            def get_active(self):
                return self.active

            def reserve(self, job_type):
                calls.append("reserve")

            def release_reservation(self):
                calls.append("release")

        running = JobRecord(id="drain", type=MODEL_DOWNLOAD_JOB)
        held, job_id = asyncio.run(
            submit_download(queue, _Manager(running), _request("202"), None)
        )
        self.assertIs(taken, held)
        self.assertEqual("drain", job_id)
        held, job_id = asyncio.run(submit_download(queue, _Manager(None), _request("202"), None))
        self.assertIs(taken, held)
        self.assertIsNone(job_id)
        self.assertEqual([], calls)  # nothing started, reserved or released

    def test_a_refused_start_returns_when_the_job_took_the_request_meanwhile(self) -> None:
        queue = DownloadQueue()
        calls: list = []
        taken = threading.Event()

        class _Manager:
            def start(self, job_type, runner, **kwargs):
                # The listener's job takes the request between the refusal and the read.
                queue.take_next()
                taken.set()
                return None

            def get_active(self):
                return JobRecord(id="drain", type=MODEL_DOWNLOAD_JOB)

            def reserve(self, job_type):
                calls.append("reserve")

            def release_reservation(self):
                calls.append("release")

        held, job_id = asyncio.run(
            submit_download(queue, _Manager(), _request("202"), None, attempts=3, delay=0.001)
        )
        self.assertTrue(taken.wait(5))
        self.assertEqual("downloading", held.state)
        self.assertEqual("drain", job_id)
        self.assertEqual([], calls)  # it neither waited nor was abandoned

    def test_recheck_reports_a_moved_old_version(self) -> None:
        moved = _request("202")
        moved.replace_path = str(self.folder / "gone.safetensors")
        self.assertEqual(REPLACE_MOVED_ERROR, recheck(moved, journal_pending=False))
        self.assertEqual(
            "The old version is no longer where it was. Check for updates again.",
            REPLACE_MOVED_ERROR,
        )
        (self.folder / "gone.safetensors").write_bytes(b"x")
        self.assertEqual("", recheck(moved, journal_pending=False))
        self.assertEqual(JOURNAL_PENDING_ERROR, recheck(moved, journal_pending=True))
        self.assertEqual("", recheck(_request("203"), journal_pending=False))

    def test_downloads_cannot_be_paused(self) -> None:
        self.assertTrue(_unpausable(JobRecord(id="a", type=MODEL_DOWNLOAD_JOB)))
        self.assertTrue(_unpausable(JobRecord(id="b", type=NAMING_MODEL_DOWNLOAD_JOB)))
        self.assertFalse(_unpausable(JobRecord(id="c", type="scan")))
        self.assertFalse(_unpausable(None))
        self.assertEqual(
            "Downloads cannot be paused. Stop cancels them.", MODEL_DOWNLOAD_PAUSE_ERROR
        )
        self.assertEqual(MODEL_DOWNLOAD_PAUSE_ERROR, _PAUSE_ERRORS[MODEL_DOWNLOAD_JOB])
        self.assertEqual(DOWNLOAD_PAUSE_ERROR, _PAUSE_ERRORS[NAMING_MODEL_DOWNLOAD_JOB])

    def test_normalize_download_payload(self) -> None:
        self.assertEqual(
            {
                "source": "updates",
                "jobId": "check-1",
                "modelId": "101",
                "versionId": "202",
                "modelPath": "C:/loras/glow.safetensors",
                "name": "glow.safetensors",
                "fileId": "2021",
                "replace": False,
            },
            _normalize_download_payload(
                {
                    "source": " updates ",
                    "jobId": " check-1 ",
                    "modelId": " 101",
                    "versionId": "202 ",
                    "modelPath": "  C:/loras/glow.safetensors ",
                    "name": "\tglow.safetensors\n",
                    "fileId": " 2021 ",
                    "replace": "yes",
                    "extra": "dropped",
                }
            ),
        )
        self.assertTrue(_normalize_download_payload({"replace": True})["replace"])
        self.assertFalse(_normalize_download_payload({"replace": 1})["replace"])
        normalized = _normalize_download_payload(
            {"source": "elsewhere", "modelId": 101, "jobId": None}
        )
        self.assertEqual(
            ("", "", ""), (normalized["source"], normalized["modelId"], normalized["jobId"])
        )
        self.assertEqual("gallery", _normalize_download_payload({"source": "gallery"})["source"])
        self.assertEqual("", _normalize_download_payload({})["name"])

    def test_the_download_context_builds_fresh_clients_and_the_naming_model(self) -> None:
        data_dir = self.root / "data"
        data_dir.mkdir()
        config_store = ConfigStore(data_dir)
        config_store.update(
            {
                "apiKey": "test-key",
                "requestTimeoutSeconds": 12,
                "maxRetries": 2,
                "namingModel": "llm\\q.safetensors",
            }
        )
        journal = RenameJournal(data_dir)
        stores = (DecisionStore(data_dir), BaseCodeStore(data_dir), AnswerCache(data_dir))
        stop = lambda: False  # noqa: E731

        with (
            mock.patch("comfy_updater.rename_status.has_text_generation", return_value=False),
            mock.patch(
                "comfy_updater.rename_status.list_naming_models", return_value=["llm/Q.safetensors"]
            ),
        ):
            ctx = download_context(config_store, "jobs", *stores, journal)
        self.assertIsNone(ctx.make_generator)
        self.assertEqual(data_dir, ctx.data_dir)
        self.assertEqual("jobs", ctx.job_manager)
        self.assertIs(stores[0], ctx.decisions)
        self.assertIs(stores[1], ctx.base_codes)
        self.assertIs(stores[2], ctx.answer_cache)
        self.assertIs(model_files.lora_roots, ctx.lora_roots)
        self.assertEqual("test-key", ctx.config["apiKey"])
        client = ctx.make_client(stop)
        self.assertIsNot(client, ctx.make_client(stop))  # no release data kept between downloads
        self.assertEqual((12, 2), (client.timeout_seconds, client.max_retries))
        self.assertIs(stop, client.should_stop)

        lora_folders = {"lora": [self.folder]}
        with (
            mock.patch("comfy_updater.rename_status.has_text_generation", return_value=True),
            mock.patch(
                "comfy_updater.rename_status.list_naming_models", return_value=["llm/Q.safetensors"]
            ),
            mock.patch(
                "comfy_updater.routes_models.resolve_model_roots", return_value=lora_folders
            ) as roots,
        ):
            ctx = download_context(config_store, "jobs", *stores, journal)
            self.assertEqual([self.folder], ctx.roots_for("lora"))
            roots.assert_called_once_with(ctx.config, ["lora"], include_custom_paths=True)
            roots.return_value = {}
            self.assertEqual([], ctx.roots_for("checkpoint"))
        self.assertEqual("llm/Q.safetensors", ctx.clip_name)
        generator = ctx.make_generator(stop)
        self.assertEqual("llm/Q.safetensors", generator.clip_name)
        self.assertEqual(SYSTEM_PROMPT, generator.system_prompt)
        self.assertIs(stop, generator.should_stop)


# --- the routes ------------------------------------------------------------------


def _strings(value) -> list:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for key, item in value.items() for text in _strings(key) + _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


class _Routes:
    def __init__(self) -> None:
        self.handlers: dict = {}

    def _add(self, method: str, path: str):
        def register(handler):
            self.handlers[(method, path)] = handler
            return handler

        return register

    def get(self, path: str):
        return self._add("GET", path)

    def post(self, path: str):
        return self._add("POST", path)


class _Request:
    def __init__(self, method: str, payload=None, match_info=None, guarded: bool = True, query=None) -> None:
        self.method = method
        self.query = query or {}
        self.headers = {"Content-Type": "application/json"}
        if guarded:
            self.headers["X-Civitai-Updater"] = "1"
        self.host = "127.0.0.1:8188"
        self.remote = "127.0.0.1"  # a browser on this PC
        self.match_info = match_info or {}
        self._payload = payload if payload is not None else {}

    async def json(self):
        return self._payload


class DownloadRouteTests(_Dirs):
    def setUp(self) -> None:
        super().setUp()
        data_dir = self.root / "data"
        data_dir.mkdir()
        self.config_store = ConfigStore(data_dir)
        self.jobs = JobManager()
        self.journal = RenameJournal(data_dir)
        self.routes = _Routes()
        base_codes = BaseCodeStore(data_dir)
        self.release_names = ReleaseNameStore(data_dir, base_codes)
        self.queue = _register_model_action_routes(
            self.routes,
            self.config_store,
            self.jobs,
            DecisionStore(data_dir),
            base_codes,
            AnswerCache(data_dir),
            self.journal,
            release_names=self.release_names,
        )
        self.jobs.restore_job(
            "check-updates", "check-1", startedAt="", finishedAt="", summary={}, items=[self.item()]
        )
        self.release = threading.Event()
        self.contexts: list = []

        def fake_download(request, *, report, should_stop, ctx):
            self.contexts.append(ctx)
            self.release.wait(5)

        patches = [
            mock.patch("comfy_updater.routes_models.download_one", fake_download),
            mock.patch("comfy_updater.routes_models.send2trash_available", return_value=True),
            mock.patch("comfy_updater.rename_status.list_naming_models", return_value=[]),
            mock.patch("comfy_updater.rename_status.has_text_generation", return_value=False),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        # Cleanups run last first: the jobs end before the fakes are taken away.
        self.addCleanup(_join_job_threads)
        self.addCleanup(self.release.set)

    def call(self, method: str, path: str, payload=None, match_info=None, guarded: bool = True):
        handler = self.routes.handlers[(method, path)]
        response = asyncio.run(handler(_Request(method, payload, match_info, guarded)))
        body = json.loads(response.text)
        text = "\n".join(_strings(body))
        # No path in any answer, however it is spelled.
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(self.root.name, text)
        return response.status, body

    def post_download(self, **fields):
        payload = {
            "source": "updates",
            "jobId": "check-1",
            "modelId": "101",
            "versionId": "202",
            "modelPath": self.v1,
        }
        payload.update(fields)
        return self.call("POST", "/warp-studio/updater/downloads", payload)

    def stop(self, request_id: str):
        return self.call(
            "POST",
            "/warp-studio/updater/downloads/{request_id}/stop",
            match_info={"request_id": request_id},
        )

    # --- a model from a link -----------------------------------------------------

    GLOW = {
        "id": 500,
        "name": "Soft Window Light",
        "type": "LORA",
        "creator": {"username": "DemoMaker"},
        "modelVersions": [
            {
                "id": 502,
                "name": "v2.0",
                "baseModel": "Krea 2",
                "publishedAt": "2026-02-01T00:00:00.000Z",
                "files": [
                    {"id": 1, "name": "swl.safetensors", "type": "Model", "primary": True, "sizeKB": 20,
                     "hashes": {"SHA256": "B1"}},
                    {"id": 2, "name": "swl_small.safetensors", "type": "Model", "sizeKB": 10,
                     "hashes": {"SHA256": "B2"}},
                ],
            }
        ],
    }

    def new_model(self, route: str, payload: dict, model=None):
        with mock.patch("comfy_updater.updater_service.CivitaiClient.get_model", return_value=model or self.GLOW) as asked:
            handler = self.routes.handlers[("POST", f"/warp-studio/updater/{route}")]
            response = asyncio.run(handler(_Request("POST", payload)))
        self.asked = asked.call_count
        return response.status, json.loads(response.text)

    def new_roots(self):
        loras = self.root / "new-loras"
        loras.mkdir(exist_ok=True)
        patch = mock.patch("comfy_updater.updater_service.resolve_model_roots", return_value={"lora": [str(loras)]})
        patch.start()
        self.addCleanup(patch.stop)
        return loras

    def test_a_pasted_link_is_looked_up_and_named_with_one_question_to_civitai(self) -> None:
        loras = self.new_roots()
        status, found = self.new_model("new-model/look", {"url": "https://civitai.com/models/500"})
        self.assertEqual((200, "500", "502", "1"),
                         (status, found["modelId"], found["versionId"], found["versions"][0]["fileId"]))
        self.assertEqual(str(loras), found["versions"][0]["files"][0]["place"]["path"])
        self.assertEqual(1, self.asked)
        status, name = self.new_model(
            "new-model/name", {"modelId": "500", "versionId": "502", "fileId": "1", "modelType": "lora"}
        )
        self.assertEqual((200, "demomaker", "soft window light", "v2", "krea-2", "plain"),
                         (status, *(name[key] for key in ("creator", "title", "version", "tag", "source"))))
        self.assertEqual(0, self.asked)

    def test_a_link_to_something_else_says_so(self) -> None:
        status, body = self.new_model("new-model/look", {"url": "https://example.com/x"})
        self.assertEqual(400, status)
        self.assertIn("Civitai", body["error"])
        self.assertEqual(404, self.new_model("new-model/name", {"modelId": "500", "versionId": "9"})[0])
        self.assertEqual(400, self.new_model("new-model/name", {"modelId": "x", "versionId": "9"})[0])

    def test_a_name_nobody_waits_for_stops_the_naming_model(self) -> None:
        stops = []

        def generator(config, journal, should_stop):  # noqa: ARG001
            stops.append(should_stop)
            return None, ""

        with mock.patch("comfy_updater.routes_models.naming_generator", generator):
            self.new_model("new-model/name", {"modelId": "500", "versionId": "502", "modelType": "lora"})
        self.assertTrue(stops[0]())  # answered: whatever still asks may stop

    def test_a_quick_name_does_not_ask_the_naming_model(self) -> None:
        # The naming model waits behind a running workflow: the box shows Civitai's words until then.
        with mock.patch("comfy_updater.routes_models.naming_generator", side_effect=AssertionError("asked")):
            status, name = self.new_model(
                "new-model/name", {"modelId": "500", "versionId": "502", "modelType": "lora", "quick": True}
            )
        self.assertEqual((200, "demomaker", "soft window light", "v2", "plain"),
                         (status, *(name[key] for key in ("creator", "title", "version", "source"))))

    def test_a_new_model_is_queued_with_its_name_and_folder(self) -> None:
        loras = self.new_roots()
        fields = {
            "source": "new",
            "modelId": "500",
            "versionId": "502",
            "fileId": "1",
            "modelType": "lora",
            "folder": str(loras),
            "tag": "krea-2",
            "newName": {"creator": "demomaker", "title": "soft window light", "version": "v2"},
        }
        status, body = self.call("POST", "/warp-studio/updater/downloads", fields)
        self.assertEqual((200, "new", "version:502"), (status, body["request"]["source"], body["request"]["key"]))
        # Another file of the version can't join the download of the first.
        status, body = self.call("POST", "/warp-studio/updater/downloads", {**fields, "fileId": "2"})
        self.assertEqual(409, status)
        status, body = self.call("POST", "/warp-studio/updater/downloads", {**fields, "versionId": "503", "folder": ""})
        self.assertEqual(400, status)

    def test_every_route_is_guarded(self) -> None:
        self.assertEqual(
            {
                ("GET", "/warp-studio/updater/downloads"),
                ("POST", "/warp-studio/updater/downloads"),
                ("POST", "/warp-studio/updater/downloads/{request_id}/stop"),
                ("POST", "/warp-studio/updater/delete-model"),
                ("POST", "/warp-studio/updater/delete-file"),
                ("POST", "/warp-studio/updater/moves"),
                ("GET", "/warp-studio/updater/release-files"),
                ("POST", "/warp-studio/updater/new-model/look"),
                ("POST", "/warp-studio/updater/new-model/name"),
            },
            set(self.routes.handlers),
        )
        for (method, path), _handler in self.routes.handlers.items():
            with self.subTest(path=path, method=method):
                status, body = self.call(method, path, {}, {"request_id": "x"}, guarded=False)
                self.assertEqual(403, status)
                self.assertIn("X-Civitai-Updater", body["error"])

    def release_files(self, **query):
        handler = self.routes.handlers[("GET", "/warp-studio/updater/release-files")]
        wanted = {"jobId": "check-1", "modelId": "101", "versionId": "202"}
        wanted.update(query)
        response = asyncio.run(handler(_Request("GET", query=wanted)))
        return response.status, json.loads(response.text)

    def test_release_files_lists_the_release_your_variant_first(self) -> None:
        self.jobs.restore_job(
            "check-updates",
            "check-1",
            startedAt="",
            finishedAt="",
            summary={},
            items=[
                self.item(localHash="aa"),
                self.item(modelPath=self.v1 + "x", localVersionId="200", localHash="zz", deleted=True),
            ],
        )
        model = {
            "id": 101,
            "modelVersions": [
                {
                    "id": 202,
                    "name": "v2",
                    "files": [
                        {"id": 1, "name": "g_v2.safetensors", "type": "Model", "primary": True, "sizeKB": 20,
                         "hashes": {"SHA256": "B1"}, "metadata": {"fp": "bf16"}},
                        {"id": 2, "name": "g_v2_int8.safetensors", "type": "Model", "sizeKB": 10,
                         "hashes": {"SHA256": "B2"}, "metadata": {"fp": "int8"}},
                    ],
                },
                {
                    "id": 201,
                    "name": "v1",
                    "files": [
                        {"id": 3, "name": "g_v1_int8.safetensors", "type": "Model", "sizeKB": 10,
                         "hashes": {"SHA256": "AA"}, "metadata": {"fp": "int8"}},
                    ],
                },
            ],
        }
        asked: list = []

        class _Client:
            def __init__(self, **kwargs):
                asked.append(kwargs.get("api_key"))
                # The list is asked for while a button spins: a short wait, one try.
                asked.append((kwargs.get("timeout_seconds"), kwargs.get("max_retries")))

            def get_model(self, model_id, *, raise_on_error=False):
                asked.append((str(model_id), raise_on_error))
                return model

        self.config_store.update({"apiKey": "k"})
        with mock.patch("comfy_updater.updater_service.CivitaiClient", _Client):
            status, body = self.release_files()
        self.assertEqual(200, status, body)
        self.assertEqual(["2", "1"], [f["id"] for f in body["files"]])
        self.assertEqual("v1", body["like"])
        self.assertEqual(["k", (10, 0), ("101", True)], asked)

    def test_release_files_takes_no_hint_from_a_helper_file_of_the_listing(self) -> None:
        # The VAE on a checkpoint's page is bf16; that says nothing of the checkpoint's variant.
        self.jobs.restore_job(
            "check-updates",
            "check-1",
            startedAt="",
            finishedAt="",
            summary={},
            items=[
                self.item(localHash="nowhere"),
                self.item(modelPath=self.v1 + "x", localHash="va", helperFile=True),
            ],
        )

        def weights(file_id, fp, sha, kind="Model"):
            return {"id": file_id, "name": f"g_{fp}.safetensors", "type": kind, "sizeKB": 9,
                    "hashes": {"SHA256": sha}, "metadata": {"fp": fp}}

        model = {
            "id": 101,
            "modelVersions": [
                {"id": 202, "name": "v2", "files": [weights(1, "int8", "B1"), weights(2, "bf16", "B2")]},
                {"id": 201, "name": "v1", "files": [weights(3, "bf16", "VA", "VAE")]},
            ],
        }
        with mock.patch("comfy_updater.updater_service.CivitaiClient") as client:
            client.return_value.get_model.return_value = model
            status, body = self.release_files()
        self.assertEqual(200, status, body)
        self.assertEqual(["1", "2"], [f["id"] for f in body["files"]])
        self.assertEqual("", body["like"])

    def test_release_files_only_for_a_release_the_results_offer(self) -> None:
        with mock.patch("comfy_updater.updater_service.CivitaiClient") as client:
            self.assertEqual(404, self.release_files(jobId="nope")[0])
            self.assertEqual(400, self.release_files(versionId="999")[0])
            self.assertEqual(400, self.release_files(modelId="")[0])
            self.assertEqual(400, self.release_files(versionId="2x2")[0])
            self.assertEqual(400, self.release_files(versionId="20\u00b2")[0])
        client.assert_not_called()

    def test_release_files_reports_civitai_failing(self) -> None:
        class _Client:
            def __init__(self, **kwargs):
                pass

            def get_model(self, model_id, *, raise_on_error=False):
                raise CivitaiRequestError("Civitai is down.", status=503)

        with mock.patch("comfy_updater.updater_service.CivitaiClient", _Client):
            self.assertEqual((502, {"error": "Civitai is down."}), self.release_files())

    def test_the_routes_queue_follow_and_stop_downloads(self) -> None:
        self.assertEqual(
            (200, {"jobId": None, "requests": [], "canTrash": True}),
            self.call("GET", "/warp-studio/updater/downloads"),
        )
        Path(self.v1).write_bytes(b"old")  # a request that waited re-checks its old version
        status, body = self.post_download(replace=True)
        self.assertEqual(200, status, body)
        job_id = body["jobId"]
        self.assertEqual(MODEL_DOWNLOAD_JOB, self.jobs.get(job_id).type)
        first = body["request"]
        self.assertEqual(
            ("version:202", "updates", "101", "202"),
            (first["key"], first["source"], first["modelId"], first["versionId"]),
        )
        self.assertTrue(first["replace"])

        status, body = self.post_download(versionId="203")
        self.assertEqual(200, status, body)
        self.assertEqual(job_id, body["jobId"])
        second = body["request"]
        self.assertEqual("waiting", second["state"])

        status, body = self.call("GET", "/warp-studio/updater/downloads")
        self.assertEqual(200, status)
        self.assertEqual(job_id, body["jobId"])
        self.assertEqual(
            ["version:202", "version:203"], [record["key"] for record in body["requests"]]
        )

        status, body = self.stop(second["id"])
        self.assertEqual(200, status)
        self.assertEqual("stopped", body["request"]["state"])
        self.assertEqual((404, {"error": "download not found"}), self.stop("nope"))

        self.release.set()
        _join_job_threads()
        status, body = self.call("GET", "/warp-studio/updater/downloads")
        self.assertIsNone(body["jobId"])
        self.assertEqual(["done", "stopped"], [record["state"] for record in body["requests"]])
        self.assertEqual(1, len(self.contexts))  # the stopped one never ran
        self.assertEqual(self.config_store.data_dir, self.contexts[0].data_dir)
        self.assertEqual(
            {"downloaded": 1, "moved": 0, "failed": 0, "stopped": 0}, self.jobs.get(job_id).summary
        )

    def test_the_download_context_carries_the_release_names(self) -> None:
        self.post_download()
        self.release.set()
        _join_job_threads()
        self.assertIs(self.release_names, self.contexts[0].release_names)

    def test_delete_problem(self) -> None:
        queue = DownloadQueue()
        weights = Path(self.v1)
        other_job = JobRecord(id="x", type="scan", status="running")
        download_job = JobRecord(id="d", type=MODEL_DOWNLOAD_JOB, status="running")
        queue.submit(
            DownloadRequest(
                key="version:202",
                source="updates",
                model_id="101",
                version_id="202",
                model_type="lora",
                replace_path=self.v1,
            )
        )
        no_bin = (409, "Delete needs the send2trash package.")
        held = (409, "That file is being replaced. Try again when it's done.")
        gone = (404, "That LoRA is not there any more.")
        cases = [
            ("no recycle bin", (other_job, queue, None, False), no_bin),
            ("other job", (other_job, queue, weights, True), (409, DOWNLOAD_BUSY_ERROR)),
            ("no weights", (download_job, queue, None, True), gone),
            ("held", (download_job, queue, weights, True), held),
            ("another file", (download_job, queue, self.folder / "b.safetensors", True), None),
            ("idle", (None, DownloadQueue(), weights, True), None),
        ]
        for label, (job, held_queue, path, can_trash), expected in cases:
            with self.subTest(label):
                self.assertEqual(
                    expected,
                    delete_problem(job, queue=held_queue, weights=path, can_trash=can_trash),
                )

    def test_a_download_during_a_check_waits(self) -> None:
        self.jobs.start("check-updates", _blocking_runner(self.release))
        status, body = self.post_download()
        self.assertEqual(200, status, body)
        self.assertIsNone(body["jobId"])
        self.assertEqual("waiting", body["request"]["state"])
        self.assertEqual("check-updates", body["request"]["waitingFor"])
        status, body = self.call("GET", "/warp-studio/updater/downloads")
        self.assertEqual("check-updates", body["requests"][0]["waitingFor"])

    def test_waiting_download_starts_after_the_check(self) -> None:
        self.jobs.start("check-updates", _blocking_runner(self.release))
        self.post_download()
        self.release.set()
        _join_job_threads()
        _join_job_threads()  # the job the listener started
        downloads = [j for j in self.jobs._jobs.values() if j.type == MODEL_DOWNLOAD_JOB]
        self.assertEqual(1, len(downloads))
        (record,) = self.queue.snapshot()
        self.assertEqual(("done", ""), (record["state"], record["waitingFor"]))
        self.assertEqual(1, len(self.contexts))

    def test_waiting_download_starts_after_a_cancelled_job(self) -> None:
        job = self.jobs.start("check-updates", _blocking_runner(self.release))
        self.post_download()
        self.jobs.cancel(job.id)
        self.release.set()
        _join_job_threads()
        _join_job_threads()
        self.assertEqual("cancelled", self.jobs.get(job.id).status)
        downloads = [j for j in self.jobs._jobs.values() if j.type == MODEL_DOWNLOAD_JOB]
        self.assertEqual(1, len(downloads))
        self.assertEqual("done", self.queue.snapshot()[0]["state"])

    def test_waiting_download_starts_after_a_failed_job(self) -> None:
        def failing(progress, emit, control):
            self.release.wait(5)
            raise RuntimeError("boom")

        job = self.jobs.start("check-updates", failing)
        self.post_download()
        self.release.set()
        _join_job_threads()
        _join_job_threads()
        self.assertEqual("failed", self.jobs.get(job.id).status)
        self.assertEqual("done", self.queue.snapshot()[0]["state"])

    def test_a_download_waits_for_a_running_apply_that_holds_the_journal(self) -> None:
        def apply_like(progress, emit, control):
            self.journal.begin([{"kind": "rename", "from": "a", "to": "b", "entry": "a"}])
            self.release.wait(5)
            self.journal.clear()
            return {}, []

        self.jobs.start("rename-apply", apply_like)
        end = time.monotonic() + 5
        while self.journal.pending() is None and time.monotonic() < end:
            time.sleep(0.005)
        self.assertIsNotNone(self.journal.pending())
        status, body = self.post_download()
        self.assertEqual(200, status, body)
        request = body["request"]
        self.assertEqual(("waiting", "rename-apply"), (request["state"], request["waitingFor"]))
        self.release.set()
        _join_job_threads()
        _join_job_threads()
        (record,) = self.queue.snapshot()
        self.assertEqual("done", record["state"])

    def test_stopping_the_last_waiting_download_releases_the_slot_reservation(self) -> None:
        self.jobs.start("check-updates", _blocking_runner(self.release))
        _status, body = self.post_download()
        self.assertIsNone(self.jobs.start("scan", lambda p, e, c: ({}, [])))  # reserved
        self.stop(body["request"]["id"])
        self.release.set()
        _join_job_threads()
        started = self.jobs.start("scan", lambda p, e, c: ({}, []))
        self.assertIsNotNone(started)
        _join_job_threads()

    def test_journal_pending_still_refuses(self) -> None:
        self.journal.begin([{"kind": "rename", "from": "a", "to": "b", "entry": "a"}])
        self.assertEqual((409, {"error": JOURNAL_PENDING_ERROR}), self.post_download())

    def test_a_request_that_waited_ends_in_error_when_the_journal_became_pending(self) -> None:
        self.jobs.start("check-updates", _blocking_runner(self.release))
        self.post_download()
        self.journal.begin([{"kind": "rename", "from": "a", "to": "b", "entry": "a"}])
        self.release.set()
        _join_job_threads()
        _join_job_threads()
        (record,) = self.queue.snapshot()
        self.assertEqual(("error", JOURNAL_PENDING_ERROR), (record["state"], record["error"]))

    def test_the_download_route_answers_the_helpers_refusals(self) -> None:
        self.assertEqual(
            (400, {"error": 'source must be "updates", "gallery" or "new"'}),
            self.post_download(source="elsewhere"),
        )
        self.assertEqual((404, {"error": "job not found"}), self.post_download(jobId="gone"))
        self.assertEqual(
            (400, {"error": "That release is not one of this model's."}),
            self.post_download(versionId="999"),
        )
        with mock.patch("comfy_updater.routes_models.lora_roots", return_value=[self.folder]):
            self.assertEqual(
                (404, {"error": "Its info file is gone, or its weights are already there."}),
                self.post_download(source="gallery", name="glow.safetensors"),
            )
        self.journal.begin([{"kind": "rename", "from": "a", "to": "b", "entry": "a"}])
        self.assertEqual((409, {"error": JOURNAL_PENDING_ERROR}), self.post_download())
        self.assertEqual([], self.queue.snapshot())

    def test_a_gallery_download_is_queued_through_the_route(self) -> None:
        info = self.folder / "glow.civitai.info"
        info.write_text(json.dumps({"id": 202, "modelId": 101}), encoding="utf-8")
        with mock.patch("comfy_updater.routes_models.lora_roots", return_value=[self.folder]):
            status, body = self.post_download(source="gallery", name="glow.safetensors")
        self.assertEqual(200, status, body)
        self.assertEqual("gallery:glow.safetensors", body["request"]["key"])
        self.assertEqual("glow.safetensors", body["request"]["name"])
        self.assertEqual(MODEL_DOWNLOAD_JOB, self.jobs.get(body["jobId"]).type)

    def delete(self, name: str, kind=None, roots=None):
        bin_folder = self.root / "bin"
        bin_folder.mkdir(exist_ok=True)

        def fake_trash(path: str) -> None:
            os.replace(path, bin_folder / Path(path).name)

        by_kind = roots if roots is not None else {"loras": [self.folder]}
        payload = {"name": name} if kind is None else {"name": name, "kind": kind}
        with mock.patch(
            "comfy_updater.routes_models.folder_roots", side_effect=lambda k: by_kind.get(k, [])
        ):
            with mock.patch("comfy_updater.routes_models.send_to_trash", fake_trash):
                return self.call("POST", "/warp-studio/updater/delete-model", payload)

    # --- delete-file: a file the check lists ------------------------------

    def delete_file(self, path, job_id="check-1"):
        bin_folder = self.root / "bin"
        bin_folder.mkdir(exist_ok=True)

        def fake_trash(target: str) -> None:
            os.replace(target, bin_folder / Path(target).name)

        with mock.patch("comfy_updater.routes_models.send_to_trash", fake_trash), mock.patch(
            "comfy_updater.updater_service.resolve_model_roots", return_value={"lora": [self.folder]}
        ):
            return self.call(
                "POST", "/warp-studio/updater/delete-file", {"jobId": job_id, "path": path}
            )

    def listed_job(self, *items, finished_at=""):
        self.jobs.restore_job(
            "check-updates", "check-2", startedAt="", finishedAt=finished_at, summary={}, items=list(items)
        )

    def test_delete_file_sends_a_listed_file_to_the_bin(self) -> None:
        weights = Path(self.v1)
        weights.write_bytes(b"x")
        weights.with_suffix(".civitai.info").write_text("{}", encoding="utf-8")
        weights.with_suffix(".preview.png").write_bytes(b"png")

        status, body = self.delete_file(self.v1)

        self.assertEqual(200, status, body)
        self.assertEqual("glow.safetensors", body["removed"][0])
        self.assertEqual(3, len(body["removed"]))
        self.assertFalse(weights.exists())
        # The row stays, marked deleted, until the next check.
        self.assertEqual([True], [item.get("deleted") for item in self.jobs.get("check-1").items])

    def test_delete_file_refuses_a_path_the_check_does_not_list(self) -> None:
        other = self.folder / "other.safetensors"
        other.write_bytes(b"x")

        status, body = self.delete_file(str(other))

        self.assertEqual((404, UNLISTED_FILE_ERROR), (status, body["error"]))
        self.assertTrue(other.exists())

    def archived_files(self, folder: Path) -> tuple:
        """An archived version's weights, info and preview in ``folder``, and its check row."""
        folder.mkdir(parents=True, exist_ok=True)
        weights = folder / "glow.safetensors"
        weights.write_bytes(b"x")
        info = folder / "glow.civitai.info"
        info.write_text("{}", encoding="utf-8")
        (folder / "glow.preview.png").write_bytes(b"png")
        row = self.item(
            modelPath=str(info), filePath=str(weights), metadataOnly=True, archived=True
        )
        return weights, info, row

    def test_delete_file_sends_an_archived_rows_weights_to_the_recycle_bin(self) -> None:
        archive = self.root / "Z" / "models"
        weights, info, row = self.archived_files(archive / "Lora" / "sdxl")
        self.config_store.update({"archiveFolder": str(archive)})
        self.listed_job(row)
        save_archive_results(self.config_store.data_dir, str(archive), {"total": 1}, [row])

        status, body = self.delete_file(str(info), job_id="check-2")

        self.assertEqual(200, status, body)
        self.assertEqual(
            ["glow.safetensors", "glow.civitai.info", "glow.preview.png"], body["removed"]
        )
        self.assertEqual([], list((archive / "Lora" / "sdxl").iterdir()))
        self.assertTrue((self.root / "bin" / "glow.safetensors").is_file())
        self.assertEqual([True], [item.get("deleted") for item in self.jobs.get("check-2").items])
        saved, _summary = load_archive_results(self.config_store.data_dir, str(archive))
        self.assertEqual([True], [item.get("deleted") for item in saved])

    def test_delete_file_refuses_an_archived_row_outside_the_archive_folder(self) -> None:
        archive = self.root / "Z" / "models"
        archive.mkdir(parents=True)
        weights, info, row = self.archived_files(self.root / "elsewhere")
        self.listed_job(row)

        for folder in ("", str(archive)):
            with self.subTest(folder=bool(folder)):
                self.config_store.update({"archiveFolder": folder})
                for posted in (str(info), str(weights)):
                    status, body = self.delete_file(posted, job_id="check-2")
                    self.assertEqual((409, ARCHIVE_READ_ONLY_ERROR), (status, body["error"]))
        self.assertTrue(weights.exists())
        self.assertTrue(info.exists())

    def test_delete_file_refuses_an_archived_row_while_the_archive_is_unplugged(self) -> None:
        archive = self.root / "Z" / "models"
        weights, info, row = self.archived_files(archive / "Lora")
        self.listed_job(row)
        self.config_store.update({"archiveFolder": str(archive)})

        with mock.patch("comfy_updater.download_requests.reachable", return_value=False):
            status, body = self.delete_file(str(info), job_id="check-2")

        self.assertEqual((409, ARCHIVE_UNREACHABLE_ERROR), (status, body["error"]))
        self.assertTrue(weights.exists())

    def test_delete_file_refuses_an_archived_row_without_its_weights(self) -> None:
        archive = self.root / "Z" / "models"
        weights, info, row = self.archived_files(archive / "Lora")
        weights.unlink()
        self.listed_job(row)
        self.config_store.update({"archiveFolder": str(archive)})

        status, body = self.delete_file(str(info), job_id="check-2")

        self.assertEqual((404, FILE_GONE_ERROR), (status, body["error"]))
        self.assertTrue(info.exists())

    def test_a_file_being_moved_cannot_be_deleted(self) -> None:
        Path(self.v1).write_bytes(b"x")
        self.queue.submit(
            DownloadRequest(
                key="move:1",
                source="archive",
                model_id="101",
                version_id="201",
                model_type="lora",
                move_from=self.v1,
                move_to=str(self.root / "Z" / "glow.safetensors"),
            )
        )

        status, body = self.delete_file(self.v1)

        self.assertEqual((409, MOVE_BUSY_ERROR), (status, body["error"]))
        self.assertTrue(Path(self.v1).exists())
        self.assertEqual(
            (409, MOVE_BUSY_ERROR),
            delete_problem(None, queue=self.queue, weights=Path(self.v1), can_trash=True),
        )

    def test_delete_file_refuses_an_info_only_row(self) -> None:
        weights = Path(self.v1)
        info = weights.with_suffix(".civitai.info")
        info.write_text("{}", encoding="utf-8")
        weights.write_bytes(b"x")  # even when a file by the weights' name appeared since
        self.listed_job(self.item(modelPath=str(info), filePath=self.v1, metadataOnly=True))

        for posted in (str(info), self.v1):
            with self.subTest(posted=posted):
                status, body = self.delete_file(posted, job_id="check-2")
                self.assertEqual((404, FILE_GONE_ERROR), (status, body["error"]))
        self.assertTrue(info.exists())
        self.assertTrue(weights.exists())

    def test_delete_file_waits_for_a_running_check(self) -> None:
        Path(self.v1).write_bytes(b"x")
        release = threading.Event()
        try:
            self.jobs.start("check-updates", _blocking_runner(release))

            status, body = self.delete_file(self.v1)
        finally:
            release.set()

        self.assertEqual((409, DOWNLOAD_BUSY_ERROR), (status, body["error"]))
        self.assertTrue(Path(self.v1).exists())

    def test_delete_file_needs_a_job_and_a_path(self) -> None:
        for payload in ({}, {"jobId": "check-1"}, {"path": self.v1}, {"jobId": 5, "path": self.v1}):
            with self.subTest(payload=payload):
                status, _body = self.call("POST", "/warp-studio/updater/delete-file", payload)
                self.assertEqual(400, status)
        status, body = self.delete_file(self.v1, job_id="no-such-job")
        self.assertEqual((404, "job not found"), (status, body["error"]))

    def test_deleting_the_downloaded_version_shows_the_release_as_new_again(self) -> None:
        old = self.item(
            localVersionDate="2026-01-01T00:00:00.000Z",
            lastCheckedAt="2026-11-23T18:40:00+00:00",
            remoteVersions=[_remote("202"), _remote("201")],
        )
        new_path = self.folder / "glow v2.safetensors"
        new_path.write_bytes(b"x")
        new = self.item(
            modelPath=str(new_path),
            filePath=str(new_path),
            localVersionId="202",
            localVersionDate="2026-02-01T00:00:00.000Z",
            lastCheckedAt="2026-11-23T18:59:48+00:00",
            remoteVersions=[_remote("202"), _remote("201")],
        )
        self.listed_job(old, new, finished_at="2026-11-23T18:56:36+00:00")
        before = self.jobs.get_items("check-2", mode="updates", limit=50)["items"]
        self.assertEqual([[]], [card["newVersions"] for card in before])

        status, body = self.delete_file(str(new_path), job_id="check-2")

        self.assertEqual(200, status, body)
        after = self.jobs.get_items("check-2", mode="updates", limit=50)["items"]
        self.assertEqual([["202"]], [[v["versionId"] for v in card["newVersions"]] for card in after])

    def test_delete_file_serves_only_a_check_job(self) -> None:
        Path(self.v1).write_bytes(b"x")
        self.jobs.restore_job(
            "rename-dry-run", "dry-1", startedAt="", finishedAt="", summary={}, items=[self.item()]
        )

        status, body = self.delete_file(self.v1, job_id="dry-1")

        self.assertEqual((404, "job not found"), (status, body["error"]))
        self.assertTrue(Path(self.v1).exists())

    def finished_download(self, version_id: str, source: str = "updates") -> None:
        request = DownloadRequest(
            key=f"version:{version_id}", source=source, model_id="101", version_id=version_id, model_type="lora"
        )
        self.queue.submit(request)
        self.queue.take_next()
        self.queue.finish(request, "done")
        self.queue.take_next()

    def test_deleting_a_downloaded_version_forgets_its_finished_download(self) -> None:
        # Its row is new again: it must offer Download, not say Downloaded.
        new_path = self.folder / "glow v2.safetensors"
        new_path.write_bytes(b"x")
        self.listed_job(self.item(modelPath=str(new_path), filePath=str(new_path), localVersionId="202"))
        self.finished_download("202")
        self.finished_download("203")

        status, body = self.delete_file(str(new_path), job_id="check-2")

        self.assertEqual(200, status, body)
        _status, downloads = self.call("GET", "/warp-studio/updater/downloads")
        self.assertEqual(["version:203"], [record["key"] for record in downloads["requests"]])

    def test_a_finished_download_from_a_link_names_the_versions_beside_it(self) -> None:
        self.finished_download("202")
        self.finished_download("203", source="new")
        with mock.patch.object(self.jobs, "versions_beside", side_effect=lambda *of: [" ".join(of)]):
            _status, body = self.call("GET", "/warp-studio/updater/downloads")
        self.assertEqual([None, ["101 203"]], [record.get("alsoHere") for record in body["requests"]])

    def test_delete_resolves_in_the_kind_folder(self) -> None:
        diffusion = self.root / "diffusion_models"
        diffusion.mkdir()
        name = "maker - base (zit).safetensors"
        (diffusion / name).write_bytes(b"x")
        (self.folder / name).write_bytes(b"x")

        status, body = self.delete(
            name, kind="diffusion_models", roots={"diffusion_models": [diffusion]}
        )

        self.assertEqual(200, status, body)
        self.assertEqual([name], body["removed"])
        self.assertFalse((diffusion / name).exists())
        self.assertTrue((self.folder / name).exists())

    def test_delete_refuses_an_unknown_kind(self) -> None:
        (self.folder / "glow.safetensors").write_bytes(b"x")
        for kind in ("vae", "missing", 5):
            with self.subTest(kind=kind):
                self.assertEqual(
                    (
                        400,
                        {
                            "error": "kind must be one of loras, embeddings, "
                            "checkpoints, diffusion_models"
                        },
                    ),
                    self.delete("glow.safetensors", kind=kind),
                )
        self.assertTrue((self.folder / "glow.safetensors").exists())

    def test_delete_answers_without_raising_for_a_body_that_is_not_an_object(self) -> None:
        (self.folder / "glow.safetensors").write_bytes(b"x")
        for payload in (["glow.safetensors"], "glow.safetensors", 5):
            with self.subTest(payload=payload):
                with mock.patch("comfy_updater.routes_models.folder_roots", return_value=[self.folder]):
                    status, _body = self.call("POST", "/warp-studio/updater/delete-model", payload)
                self.assertIn(status, (400, 404))
        for kind in (["loras"], {"loras": 1}, None):
            with self.subTest(kind=kind):
                status, _body = self.call(
                    "POST",
                    "/warp-studio/updater/delete-model",
                    {"name": "glow.safetensors", "kind": kind},
                )
                self.assertEqual(400, status)
        self.assertTrue((self.folder / "glow.safetensors").exists())

    def test_the_delete_route_sends_a_lora_to_the_recycle_bin(self) -> None:
        sub = self.folder / "studio-k"
        sub.mkdir()
        for suffix in (".safetensors", ".civitai.info", ".preview.png"):
            (sub / f"glow{suffix}").write_bytes(b"x")
        name = os.path.join("studio-k", "glow.safetensors")

        status, body = self.delete(name)

        self.assertEqual(200, status, body)
        self.assertEqual("glow.safetensors", body["removed"][0])
        self.assertEqual(
            ["glow.civitai.info", "glow.preview.png", "glow.safetensors"], sorted(body["removed"])
        )
        self.assertEqual([], body["warnings"])
        self.assertEqual([], list(sub.iterdir()))

    def test_the_delete_route_refuses_what_is_not_a_lora_in_the_folders(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "glow.safetensors").write_bytes(b"x")
        (self.folder / "glow.civitai.info").write_bytes(b"{}")
        gone = (404, {"error": "That LoRA is not there any more."})
        for name in (
            "",
            "missing.safetensors",
            os.path.join("..", "elsewhere", "glow.safetensors"),
            str(elsewhere / "glow.safetensors"),
            "glow.civitai.info",
        ):
            with self.subTest(name=name):
                self.assertEqual(gone, self.delete(name))
        self.assertTrue((elsewhere / "glow.safetensors").exists())
        self.assertTrue((self.folder / "glow.civitai.info").exists())

    def test_the_delete_route_answers_a_refused_trash_with_500(self) -> None:
        (self.folder / "glow.safetensors").write_bytes(b"x")

        def refuse(path: str) -> None:
            raise OSError("in use")

        with mock.patch("comfy_updater.routes_models.folder_roots", return_value=[self.folder]):
            with mock.patch("comfy_updater.routes_models.send_to_trash", refuse):
                status, body = self.call(
                    "POST", "/warp-studio/updater/delete-model", {"name": "glow.safetensors"}
                )
        self.assertEqual(
            (500, {"error": "Could not send glow.safetensors to the Recycle Bin: in use"}),
            (status, body),
        )
        self.assertTrue((self.folder / "glow.safetensors").exists())

    def test_the_delete_route_waits_for_another_kind_of_job(self) -> None:
        (self.folder / "glow.safetensors").write_bytes(b"x")
        try:
            self.jobs.start("scan", _blocking_runner(self.release))
            self.assertEqual((409, {"error": DOWNLOAD_BUSY_ERROR}), self.delete("glow.safetensors"))
        finally:
            self.release.set()
            _join_job_threads()
        self.assertTrue((self.folder / "glow.safetensors").exists())


if __name__ == "__main__":
    unittest.main()
