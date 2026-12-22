"""Check with archive: the routes that run it, keep its results apart, and use them."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from comfy_updater.path_identity import path_key
from comfy_updater import routes_check, routes_config
from comfy_updater.archive import ARCHIVE_RESULTS_FILENAME, folder_key, save_archive_results
from comfy_updater.archived_updates import ArchivedUpdateStore
from comfy_updater.config_store import ConfigStore
from comfy_updater.constants import CACHE_SCHEMA_VERSION
from comfy_updater.download_queue import DownloadQueue
from comfy_updater.jobs import NAMING_PHASE, JobManager, JobRecord, _group_items_by_model
from comfy_updater.rename_store import AnswerCache, BaseCodeStore, DecisionStore, RenameJournal
from comfy_updater.download_requests import updates_request
from comfy_updater.routes import register_routes
from comfy_updater.routes_check import _register_check_routes
from comfy_updater.routes_config import _drop_refused_archive_folder
from comfy_updater.routes_jobs import _normalize_job_payload
from comfy_updater.routes_models import _register_model_action_routes
from comfy_updater.sidecar import read_data_file, write_json
from comfy_updater.civitai_client import CivitaiRequestError
from comfy_updater.download_target import NamedRelease
from comfy_updater.naming_phase import NamingDeps
from comfy_updater.naming_scheme import NameParts
from comfy_updater.release_names import ReleaseNameStore

from test_download_target import FakeClient, glow_model
from test_renamer_naming import FakeGenerator

UNREACHABLE = "The archive folder can't be reached."
NO_MODEL_FOLDERS = "No model folders found in the archive folder."
OVERLAPS = "The archive folder overlaps a model folder."
NO_MATCHING_FOLDER = "This archived model has no matching folder on this drive."
CHECK_ROUTE = "/warp-studio/updater/jobs/check-updates"
LAST_CHECK_ROUTE = "/warp-studio/updater/last-check"
STATS_ROUTE = "/warp-studio/updater/model-stats"


def _join_job_threads(timeout: float = 5.0) -> None:
    """Wait for every job thread a JobManager started (they are named after the job)."""
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and thread.name.startswith("civitai-updater-"):
            thread.join(timeout)
            if thread.is_alive():
                raise AssertionError(f"{thread.name} did not finish")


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
    def __init__(self, method: str, payload=None, match_info=None, guarded: bool = True) -> None:
        self.method = method
        self.headers = {"Content-Type": "application/json"}
        if guarded:
            self.headers["X-Civitai-Updater"] = "1"
        self.host = "127.0.0.1:8188"
        self.remote = "127.0.0.1"  # a browser on this PC
        self.match_info = match_info or {}
        self._payload = payload if payload is not None else {}

    async def json(self):
        return self._payload


def _remote(version_id: str, date: str) -> dict:
    return {
        "versionId": version_id,
        "versionName": f"v{version_id}",
        "versionDate": date,
        "paid": "",
        "paidUntil": "",
    }


class _FakeClient(FakeClient):
    """Counts get_model calls; a model it doesn't know is gone from Civitai."""

    def get_model(self, model_id, *, raise_on_error=False):
        if str(model_id) not in self.models:
            raise CivitaiRequestError("not found", status=404)
        return super().get_model(model_id, raise_on_error=raise_on_error)


class _FakeService:
    """Stands in for UpdaterService: the check and the archive pass hand back set items."""

    def __init__(self, job_manager: JobManager) -> None:
        self.job_manager = job_manager
        self.d_items: list = []
        self.archive_items: list = []
        self.files: list = []
        self.current_paths: set = set()
        self.effective_roots: dict = {}
        self.archive_roots: list = []
        self.seeds_after_sync = None  # the job's items once the D walk was synced
        self.stop_during = ""
        self.archive_error = ""  # a pass that failed before any lookup
        self.models: dict = {}  # what the clients made here know, by model id
        self.made: list = []  # the clients make_client built, with the should_stop given
        self.clients: list = []  # the client each pass got

    def make_client(self, should_stop=None):
        client = _FakeClient(self.models)
        self.made.append((client, should_stop))
        return client

    def run_check_updates(
        self, payload, progress, item_callback=None, control=None, files_callback=None, client=None
    ):
        self.clients.append(client)
        if files_callback:
            files_callback(self.files)
        self.seeds_after_sync = [dict(item) for item in self.job_manager.get(control.job_id).items]
        for item in self.d_items:
            item_callback(dict(item))
        if self.stop_during == "check":
            control.cancel()
        summary = {"mode": "check", "total": len(self.d_items), "modelTypes": payload["modelTypes"]}
        return summary, [dict(item) for item in self.d_items]

    def run_archive_check(
        self, payload, progress, item_callback=None, control=None, *, archive_root, client=None
    ):
        self.clients.append(client)
        self.archive_roots.append(archive_root)
        if self.archive_error:
            return {"mode": "archive", "archiveError": self.archive_error}, []
        for item in self.archive_items:
            item_callback(dict(item))
        if self.stop_during == "archive":
            control.cancel()
        summary = {
            "mode": "archive",
            "total": len(self.archive_items),
            "resolved": len(self.archive_items),
            "withUpdates": 1,
            "notFound": 0,
            "errors": 0,
            "withoutInfo": 2,
        }
        return summary, [dict(item) for item in self.archive_items]

    def inspect_current_files(self):
        return set(self.current_paths), []

    def get_effective_roots(self, model_types=None, include_custom_paths=True):
        return self.effective_roots


class _ArchiveRoutesCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.d_lora = self.root / "D" / "Lora"
        self.d_lora.mkdir(parents=True)
        self.archive = self.root / "Z"
        (self.archive / "Lora" / "sdxl").mkdir(parents=True)
        self.d_path = str(self.d_lora / "glow.safetensors")
        self.z_path = str(self.archive / "Lora" / "sdxl" / "old.civitai.info")
        self.config_store = ConfigStore(self.data_dir)
        self.config_store.update({"archiveFolder": str(self.archive)})
        self.jobs = JobManager()
        self.service = _FakeService(self.jobs)
        self.routes = _Routes()
        _register_check_routes(self.routes, self.config_store, self.service, self.jobs)
        self.addCleanup(_join_job_threads)

    # --- items and files ---

    def d_item(self, **fields) -> dict:
        item = {
            "modelPath": self.d_path,
            "filePath": self.d_path,
            "modelType": "lora",
            "metadataOnly": False,
            "modelId": "101",
            "localVersionId": "201",
            "status": "ok",
            "remoteVersions": [_remote("201", "2026-01-01T00:00:00.000Z")],
            "modelStats": {"downloads": 500, "likes": 50, "comments": 5},
        }
        item.update(fields)
        return item

    def z_item(self, **fields) -> dict:
        item = {
            "modelPath": self.z_path,
            "filePath": str(self.archive / "Lora" / "sdxl" / "old.safetensors"),
            "modelType": "lora",
            "metadataOnly": True,
            "archived": True,
            "modelId": "301",
            "localVersionId": "401",
            "status": "ok",
            "hasUpdate": True,
            "remoteVersions": [
                _remote("402", "2026-03-01T00:00:00.000Z"),
                _remote("401", "2026-01-01T00:00:00.000Z"),
            ],
            "modelStats": {"downloads": 9000, "likes": 900, "comments": 90},
        }
        item.update(fields)
        return item

    def write_last_check(self, items: list) -> None:
        write_json(
            self.data_dir / "last_check.json",
            {
                "schemaVersion": CACHE_SCHEMA_VERSION,
                "checkedAt": "2026-11-20T10:00:00+00:00",
                "summary": {"mode": "check", "total": len(items)},
                "items": items,
            },
        )

    def save_archive(self, items: list) -> dict:
        summary = {"mode": "archive", "total": len(items), "withUpdates": 7, "withoutInfo": 0}
        save_archive_results(self.data_dir, str(self.archive), summary, items)
        return read_data_file(self.data_dir / ARCHIVE_RESULTS_FILENAME)

    def last_check(self) -> dict:
        return read_data_file(self.data_dir / "last_check.json")

    def archive_file(self) -> bytes:
        return (self.data_dir / ARCHIVE_RESULTS_FILENAME).read_bytes()

    # --- calling the routes ---

    def call(self, method: str, path: str, payload=None, guarded: bool = True):
        handler = self.routes.handlers[(method, path)]
        response = asyncio.run(handler(_Request(method, payload, guarded=guarded)))
        body = json.loads(response.text)
        # No path in any answer, however it is spelled.
        text = "\n".join(_strings(body))
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(self.root.name, text)
        return response.status, body

    def check(self, **payload) -> JobRecord:
        status, body = self.call("POST", CHECK_ROUTE, payload)
        self.assertEqual(200, status, body)
        _join_job_threads()
        return self.jobs.get(body["jobId"])

    @staticmethod
    def paths(items: list) -> list:
        return sorted(str(item.get("modelPath")) for item in items)


class CheckWithArchiveTests(_ArchiveRoutesCase):
    def test_every_route_is_guarded(self) -> None:
        self.assertEqual(
            {("POST", CHECK_ROUTE), ("GET", LAST_CHECK_ROUTE), ("GET", STATS_ROUTE)},
            set(self.routes.handlers),
        )
        for (method, path), _handler in self.routes.handlers.items():
            with self.subTest(path=path, method=method):
                status, body = self.call(method, path, {}, guarded=False)
                self.assertEqual(403, status)
                self.assertIn("X-Civitai-Updater", body["error"])

    def test_check_with_archive_saves_archive_results_apart(self) -> None:
        self.write_last_check([self.d_item()])
        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item()]

        job = self.check(includeArchive=True)

        self.assertEqual([self.archive], self.service.archive_roots)
        self.assertEqual("completed", job.status)
        last = self.last_check()
        self.assertEqual([self.d_path], self.paths(last["items"]))
        self.assertFalse(any(item.get("archived") for item in last["items"]))
        self.assertNotIn("archive", last["summary"])
        self.assertNotIn("archiveError", last["summary"])
        saved = read_data_file(self.data_dir / ARCHIVE_RESULTS_FILENAME)
        self.assertEqual(str(self.archive), saved["archiveFolder"])
        self.assertEqual([self.z_path], self.paths(saved["items"]))
        self.assertEqual("archive", saved["summary"]["mode"])
        self.assertEqual(self.paths([self.d_item(), self.z_item()]), self.paths(job.items))
        self.assertFalse(any(item.get("_seeded") for item in job.items))
        self.assertEqual(
            {"checkedAt": saved["checkedAt"], **saved["summary"]}, job.summary["archive"]
        )
        self.assertNotIn("archiveError", job.summary)

    def test_a_check_of_some_types_keeps_the_other_archived_types(self) -> None:
        checkpoint_path = str(self.archive / "Checkpoints" / "base.civitai.info")
        checkpoint = self.z_item(modelPath=checkpoint_path, modelType="checkpoint", modelId="501")
        self.save_archive([self.z_item(), checkpoint])
        self.service.archive_items = [self.z_item(localVersionId="402", hasUpdate=False, status="not_found")]

        job = self.check(modelTypes=["lora"], includeArchive=True)

        saved = read_data_file(self.data_dir / ARCHIVE_RESULTS_FILENAME)
        self.assertEqual(sorted([self.z_path, checkpoint_path]), self.paths(saved["items"]))
        lora = next(item for item in saved["items"] if item["modelType"] == "lora")
        self.assertEqual("402", lora["localVersionId"])
        # The counts describe both types; withoutInfo is the pass's own (files, not results).
        summary = saved["summary"]
        self.assertEqual(
            (2, 1, 1, 1, 0, 2),
            (
                summary["total"],
                summary["resolved"],
                summary["withUpdates"],
                summary["notFound"],
                summary["errors"],
                summary["withoutInfo"],
            ),
        )
        self.assertEqual({"checkedAt": saved["checkedAt"], **summary}, job.summary["archive"])
        self.assertEqual(sorted([self.z_path, checkpoint_path]), self.paths(job.items))

        # A check of every type replaces them all: the checkpoint is no longer in the archive.
        job = self.check(includeArchive=True)

        saved = read_data_file(self.data_dir / ARCHIVE_RESULTS_FILENAME)
        self.assertEqual([self.z_path], self.paths(saved["items"]))
        self.assertEqual(1, saved["summary"]["total"])
        self.assertEqual([self.z_path], self.paths(job.items))

    def test_unreachable_archive_keeps_the_previous_results(self) -> None:
        self.write_last_check([self.d_item()])
        saved = self.save_archive([self.z_item()])
        before = self.archive_file()
        shutil.rmtree(self.archive)  # the drive is unplugged
        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item(localVersionId="402")]

        job = self.check(includeArchive=True)

        self.assertEqual([], self.service.archive_roots)
        self.assertEqual("completed", job.status)
        self.assertEqual(UNREACHABLE, job.summary["archiveError"])
        self.assertEqual(before, self.archive_file())
        self.assertEqual(saved["checkedAt"], job.summary["archive"]["checkedAt"])
        # Counted from the rows (the saved summary says 7): model 301 has a new version.
        self.assertEqual(1, job.summary["archive"]["withUpdates"])
        self.assertEqual(self.paths([self.d_item(), self.z_item()]), self.paths(job.items))
        archived = [item for item in job.items if item.get("archived")]
        self.assertEqual("401", archived[0]["localVersionId"])
        # The normal part still finished and was saved, without archive fields.
        self.assertEqual([self.d_path], self.paths(self.last_check()["items"]))
        self.assertNotIn("archiveError", self.last_check()["summary"])

    def test_an_archive_without_model_folders_keeps_the_previous_results(self) -> None:
        self.write_last_check([self.d_item()])
        saved = self.save_archive([self.z_item()])
        before = self.archive_file()
        self.service.d_items = [self.d_item(localVersionId="202")]
        self.service.archive_error = NO_MODEL_FOLDERS

        job = self.check(includeArchive=True)

        self.assertEqual([self.archive], self.service.archive_roots)
        self.assertEqual("completed", job.status)
        self.assertEqual(NO_MODEL_FOLDERS, job.summary["archiveError"])
        self.assertEqual(before, self.archive_file())
        self.assertEqual(saved["checkedAt"], job.summary["archive"]["checkedAt"])
        self.assertEqual(self.paths([self.d_item(), self.z_item()]), self.paths(job.items))
        archived = [item for item in job.items if item.get("archived")]
        self.assertEqual(("401", None), (archived[0]["localVersionId"], archived[0].get("_seeded")))
        self.assertEqual("202", self.last_check()["items"][0]["localVersionId"])
        self.assertNotIn("archiveError", self.last_check()["summary"])

    def test_an_archive_folder_over_a_model_folder_fails_the_pass(self) -> None:
        saved = self.save_archive([self.z_item()])
        before = self.archive_file()
        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item(localVersionId="402")]
        # The model folders changed after the archive folder was saved.
        for relation, root in (("equal", self.archive), ("holds", self.archive / "Lora"), ("inside", self.root)):
            with self.subTest(relation=relation):
                self.service.effective_roots = {"vae": [], "lora": [str(root)]}

                job = self.check(includeArchive=True)

                self.assertEqual([], self.service.archive_roots)
                self.assertEqual("completed", job.status)
                self.assertEqual(OVERLAPS, job.summary["archiveError"])
                self.assertEqual(before, self.archive_file())
                self.assertEqual(saved["checkedAt"], job.summary["archive"]["checkedAt"])
                archived = [item for item in job.items if item.get("archived")]
                self.assertEqual(["401"], [item["localVersionId"] for item in archived])

    def test_the_archive_count_is_archived_models_with_a_visible_new_version(self) -> None:
        store = ArchivedUpdateStore(self.data_dir)
        self.jobs.archive_store = store
        d_copy = self.d_item(
            modelPath=str(self.d_lora / "newer.safetensors"),
            modelId="303",
            localVersionId="402",
            remoteVersions=[_remote("402", "2026-03-01T00:00:00.000Z")],
        )
        d_items = [self.d_item(), d_copy]
        self.write_last_check(d_items)
        lora = self.archive / "Lora"
        self.save_archive(  # each row says hasUpdate, and the saved summary says 7
            [
                self.z_item(),  # model 301: its v402 is new
                self.z_item(modelPath=str(lora / "hidden.civitai.info"), modelId="302"),
                self.z_item(modelPath=str(lora / "on_d.civitai.info"), modelId="303"),
            ]
        )
        store.archive("302", ["402"])  # hidden with Hide
        self.service.current_paths = {path_key(str(item["modelPath"])) for item in d_items}

        _status, body = self.call("GET", LAST_CHECK_ROUTE)
        self.assertEqual(1, body["data"]["archive"]["withUpdates"])

        self.service.d_items = d_items
        job = self.check()
        self.assertEqual(1, job.summary["archive"]["withUpdates"])
        # The drive's own count is left as it was: no archived model in it.
        self.assertEqual(0, job.summary["withUpdates"])

    def test_a_plain_check_keeps_the_archived_rows(self) -> None:
        self.write_last_check([self.d_item()])
        saved = self.save_archive([self.z_item()])
        before = self.archive_file()
        self.service.files = [{"path": Path(self.d_path), "modelType": "lora"}]
        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item(localVersionId="402")]

        job = self.check()

        self.assertEqual([], self.service.archive_roots)
        # Started with the saved archive rows, and syncing with D kept them. A plain check
        # never re-checks them, so they are not seeds: their cards aren't provisional.
        seeds = {item["modelPath"]: item for item in self.service.seeds_after_sync}
        self.assertIn(self.z_path, seeds)
        self.assertNotIn("_seeded", seeds[self.z_path])
        self.assertTrue(seeds[self.z_path]["archived"])
        cards = _group_items_by_model(self.service.seeds_after_sync, provisional=True)
        self.assertEqual([False], [card["isProvisional"] for card in cards if card["archived"]])
        self.assertEqual("completed", job.status)
        self.assertEqual(self.paths([self.d_item(), self.z_item()]), self.paths(job.items))
        archived = [item for item in job.items if item.get("archived")]
        self.assertEqual("401", archived[0]["localVersionId"])
        self.assertNotIn("_seeded", archived[0])
        self.assertEqual(saved["checkedAt"], job.summary["archive"]["checkedAt"])
        self.assertNotIn("archiveError", job.summary)
        self.assertEqual(before, self.archive_file())
        last = self.last_check()
        self.assertEqual([self.d_path], self.paths(last["items"]))
        self.assertNotIn("archive", last["summary"])

    def test_fresh_archive_rows_replace_their_seeds(self) -> None:
        self.save_archive([self.z_item()])
        self.service.archive_items = [self.z_item(localVersionId="402")]
        seen: list = []
        service_check = self.service.run_archive_check

        def archive_pass(*args, **kwargs):
            result = service_check(*args, **kwargs)
            control = args[3]
            seen.extend(dict(item) for item in self.jobs.get(control.job_id).items)
            return result

        self.service.run_archive_check = archive_pass

        job = self.check(includeArchive=True)

        # Until the pass re-checks it, the saved row is a seed.
        seeds = {item["modelPath"]: item for item in self.service.seeds_after_sync}
        self.assertTrue(seeds[self.z_path]["_seeded"])
        # One row per archived file while the pass streams, the fresh one.
        self.assertEqual([self.z_path], self.paths(seen))
        self.assertEqual("402", seen[0]["localVersionId"])
        self.assertNotIn("_seeded", seen[0])
        self.assertEqual([self.z_path], self.paths(job.items))

    def test_a_stopped_archive_pass_keeps_the_saved_results(self) -> None:
        self.write_last_check([self.d_item()])
        later_path = str(self.archive / "Lora" / "later.civitai.info")
        self.save_archive([self.z_item(), self.z_item(modelPath=later_path, modelId="302")])
        before = self.archive_file()
        self.service.d_items = [self.d_item(localVersionId="202")]
        # Stopped after the first archived row: the second one was never re-checked.
        self.service.archive_items = [self.z_item(localVersionId="402")]
        self.service.stop_during = "archive"

        job = self.check(includeArchive=True)

        self.assertEqual("cancelled", job.status)
        self.assertEqual(before, self.archive_file())
        # The normal part had finished: its results were saved.
        self.assertEqual("202", self.last_check()["items"][0]["localVersionId"])
        # Like a stopped check, the job keeps what it gathered: the fresh rows and the seeds not yet replaced.
        self.assertEqual(sorted([self.d_path, self.z_path, later_path]), self.paths(job.items))
        rows = {item["modelPath"]: item for item in job.items}
        self.assertEqual(("202", None), (rows[self.d_path]["localVersionId"], rows[self.d_path].get("_seeded")))
        self.assertEqual(("402", None), (rows[self.z_path]["localVersionId"], rows[self.z_path].get("_seeded")))
        self.assertEqual(("401", True), (rows[later_path]["localVersionId"], rows[later_path].get("_seeded")))

    def test_a_stopped_check_skips_the_archive_pass(self) -> None:
        self.save_archive([self.z_item()])
        before = self.archive_file()
        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item(localVersionId="402")]
        self.service.stop_during = "check"

        job = self.check(includeArchive=True)

        self.assertEqual("cancelled", job.status)
        self.assertEqual([], self.service.archive_roots)
        self.assertEqual(before, self.archive_file())

    def test_without_an_archive_folder_checks_behave_as_before(self) -> None:
        self.save_archive([self.z_item()])
        self.config_store.update({"archiveFolder": ""})
        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item()]

        job = self.check(includeArchive=True)

        self.assertEqual([], self.service.archive_roots)
        self.assertEqual([self.d_path], self.paths(job.items))
        self.assertNotIn("archive", job.summary)
        self.assertNotIn("archiveError", job.summary)

    def test_include_archive_needs_a_literal_true(self) -> None:
        self.assertTrue(_normalize_job_payload({"includeArchive": True})["includeArchive"])
        for value in ("true", 1, "yes", None, [True]):
            with self.subTest(value=value):
                self.assertFalse(_normalize_job_payload({"includeArchive": value})["includeArchive"])
        self.assertFalse(_normalize_job_payload({})["includeArchive"])

        self.service.d_items = [self.d_item()]
        self.service.archive_items = [self.z_item()]
        self.check(includeArchive="true")
        self.assertEqual([], self.service.archive_roots)


class CheckNamingPhaseTests(_ArchiveRoutesCase):
    """The check ends by naming the new releases with the AI; the AI is a fake here."""

    def setUp(self) -> None:
        super().setUp()
        self.routes = _Routes()
        self.base_codes = BaseCodeStore(self.data_dir)
        self.base_codes.override("Illustrious", "ill")
        self.release_names = ReleaseNameStore(self.data_dir, self.base_codes)
        self.jobs = JobManager(release_names=self.release_names)
        self.service = _FakeService(self.jobs)
        self.service.models = {"101": glow_model()}
        naming = NamingDeps(
            decisions=DecisionStore(self.data_dir),
            base_codes=self.base_codes,
            answer_cache=AnswerCache(self.data_dir),
            journal=RenameJournal(self.data_dir),
            release_names=self.release_names,
        )
        _register_check_routes(self.routes, self.config_store, self.service, self.jobs, naming=naming)
        self.generator = FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1: v2"})
        self.phases_seen: list = []
        real_generate = self.generator.generate

        def generate(messages, max_lengths=None):
            self.phases_seen.append(self.jobs.get_active().phase)
            return real_generate(messages, max_lengths)

        self.generator.generate = generate
        patcher = mock.patch.object(routes_check, "naming_generator", return_value=(self.generator, "clip"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service.d_items = [
            self.d_item(
                remoteVersions=[
                    _remote("202", "2026-02-01T00:00:00.000Z"),
                    _remote("201", "2026-01-01T00:00:00.000Z"),
                ],
                hasUpdate=True,
            )
        ]

    def test_the_check_ends_with_the_naming_phase(self) -> None:
        job = self.check()
        self.assertEqual(["naming"], self.phases_seen)
        self.assertEqual("", job.phase)
        self.assertEqual("completed", job.status)
        self.assertEqual({"named": 1, "total": 1}, job.summary["naming"])
        self.assertNotIn("namingError", job.summary)
        self.assertTrue(self.release_names.has("202"))

    def test_the_results_are_saved_before_the_naming_starts(self) -> None:
        saved_before_naming: list = []
        real_generate = self.generator.generate

        def generate(messages, max_lengths=None):
            saved_before_naming.append((self.data_dir / "last_check.json").exists())
            return real_generate(messages, max_lengths)

        self.generator.generate = generate
        self.check()
        self.assertEqual([True], saved_before_naming)

    def test_one_client_serves_the_check_the_archive_and_the_naming(self) -> None:
        self.service.archive_items = [self.z_item()]
        self.check(includeArchive=True)
        self.assertEqual(2, len(self.service.clients))
        self.assertEqual(1, len({id(client) for client in self.service.clients}))
        self.assertEqual(1, len(self.service.made))
        client, should_stop = self.service.made[0]
        self.assertIs(client, self.service.clients[0])
        self.assertIn("101", client.calls)
        self.assertFalse(should_stop())

    def test_a_stopped_check_names_nothing(self) -> None:
        self.service.stop_during = "check"
        job = self.check()
        self.assertEqual("cancelled", job.status)
        self.assertEqual([], self.generator.calls)
        self.assertNotIn("naming", job.summary)

    def test_without_a_naming_model_the_check_skips_naming(self) -> None:
        routes_check.naming_generator.return_value = (None, "")
        job = self.check()
        self.assertEqual([], self.phases_seen)
        self.assertNotIn("naming", job.summary)
        self.assertEqual("", job.phase)
        self.assertEqual("completed", job.status)

    def test_a_stop_while_the_naming_model_is_looked_for_ends_only_the_naming(self) -> None:
        # Looking for the naming model reads every text encoder's header, which takes a while.
        looked: list = []

        def stopped_while_looking(config, journal, should_stop):
            job = self.jobs.get_active()
            looked.append(job.phase)
            self.jobs.cancel(job.id)
            looked.append(should_stop())
            return self.generator, "clip"

        routes_check.naming_generator.side_effect = stopped_while_looking
        job = self.check()
        self.assertEqual([NAMING_PHASE, True], looked)
        self.assertEqual(("completed", "Completed"), (job.status, job.message))
        self.assertFalse(job.control.is_cancelled())
        self.assertEqual([], self.generator.calls)
        self.assertEqual("", job.phase)
        self.assertTrue((self.data_dir / "last_check.json").exists())

    def test_a_naming_stopped_during_a_models_call_ends_completed(self) -> None:
        # Not with the count it had reached: the check is done, as any completed check.
        other = str(self.d_lora / "other.safetensors")
        second = self.d_item(
            modelPath=other,
            filePath=other,
            modelId="301",
            remoteVersions=[
                _remote("302", "2026-02-01T00:00:00.000Z"),
                _remote("301", "2026-01-01T00:00:00.000Z"),
            ],
            localVersionId="301",
            hasUpdate=True,
        )
        self.service.d_items.append(second)
        real_generate = self.generator.generate
        messages: list = []

        def generate(messages_in, max_lengths=None):
            job = self.jobs.get_active()
            messages.append(self.jobs.cancel(job.id).message)
            return real_generate(messages_in, max_lengths)

        self.generator.generate = generate
        job = self.check()
        self.assertEqual(["Stopping the naming"], messages)
        self.assertEqual(("completed", "Completed"), (job.status, job.message))
        self.assertEqual(1, len(self.generator.calls))

    def test_the_phase_ends_when_no_naming_model_is_found(self) -> None:
        looked: list = []

        def none_found(config, journal, should_stop):
            job = self.jobs.get_active()
            looked.append((job.phase, job.progress, job.total))
            return None, ""

        routes_check.naming_generator.side_effect = none_found
        job = self.check()
        # The button counts the releases to name, not the files checked, while it looks.
        self.assertEqual([(NAMING_PHASE, 0, 1)], looked)
        self.assertEqual(("", "completed"), (job.phase, job.status))
        self.assertNotIn("naming", job.summary)

    def test_a_check_with_nothing_to_name_skips_naming(self) -> None:
        named = NamedRelease(NameParts("maker", "glow", "v2", "", "ill"), "Illustrious", "")
        self.release_names.put("101", {"202": named})
        job = self.check()
        self.assertEqual([], self.phases_seen)
        self.assertNotIn("naming", job.summary)

    def test_a_naming_error_is_in_the_summary(self) -> None:
        self.generator.fail_on_call = 1
        job = self.check()
        self.assertEqual("completed", job.status)
        self.assertEqual({"named": 0, "total": 1}, job.summary["naming"])
        self.assertIn("out of memory", job.summary["namingError"])

    def test_deleted_archive_rows_last_until_the_next_check(self) -> None:
        gone = self.z_item(deleted=True)
        kept = self.z_item(modelPath=str(self.archive / "Lora" / "sdxl" / "kept.civitai.info"), modelId="302")
        saved = self.save_archive([gone, kept])

        job = self.check()

        self.assertNotIn(self.z_path, self.paths(job.items))
        now = read_data_file(self.data_dir / ARCHIVE_RESULTS_FILENAME)
        self.assertEqual([kept["modelPath"]], self.paths(now["items"]))
        self.assertEqual(saved["checkedAt"], now["checkedAt"])
        self.assertEqual(1, now["summary"]["total"])
        self.assertEqual(7, now["summary"]["withUpdates"])


class LastCheckAndStatsTests(_ArchiveRoutesCase):
    def test_a_deleted_row_is_not_a_change_on_the_drive(self) -> None:
        gone = self.d_item(modelPath=self.d_path + ".old", filePath=self.d_path + ".old", deleted=True)
        self.write_last_check([self.d_item(), gone])
        self.service.current_paths = {path_key(self.d_path)}

        status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        self.assertEqual((0, 0), (body["data"]["filesAdded"], body["data"]["filesRemoved"]))
        self.assertFalse(body["data"]["filesChanged"])

    def test_last_check_shows_archived_rows_and_the_archive_summary(self) -> None:
        self.write_last_check([self.d_item()])
        saved = self.save_archive([self.z_item()])
        self.service.current_paths = {path_key(self.d_path)}

        status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        data = body["data"]
        # withUpdates counts the archived models with a new version the list shows.
        self.assertEqual(
            {"checkedAt": saved["checkedAt"], **saved["summary"], "withUpdates": 1}, data["archive"]
        )
        # The archive is not a change on D.
        self.assertFalse(data["filesChanged"])
        self.assertEqual((0, 0), (data["filesAdded"], data["filesRemoved"]))
        self.assertNotIn("archive", data["summary"])
        cached = self.jobs.get(data["jobId"])
        self.assertEqual(self.paths([self.d_item(), self.z_item()]), self.paths(cached.items))

    def test_last_check_reads_the_archive_results_once(self) -> None:
        self.write_last_check([self.d_item()])
        self.save_archive([self.z_item()])

        with mock.patch("comfy_updater.archive.read_data_file", wraps=read_data_file) as read:
            status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        self.assertEqual(1, read.call_count)
        self.assertEqual(self.paths([self.d_item(), self.z_item()]), self.paths(self.jobs.get("cached").items))
        self.assertIn("checkedAt", body["data"]["archive"])

    def test_last_check_without_an_archive_folder(self) -> None:
        self.write_last_check([self.d_item()])
        self.save_archive([self.z_item()])
        self.config_store.update({"archiveFolder": ""})
        self.service.current_paths = {path_key(self.d_path)}

        status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        self.assertIsNone(body["data"]["archive"])
        self.assertEqual([self.d_path], self.paths(self.jobs.get(body["data"]["jobId"]).items))

    def test_archive_results_alone_are_not_a_last_check(self) -> None:
        self.save_archive([self.z_item()])

        status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        self.assertIsNone(body["data"])

    def test_model_stats_route_merges_d_and_archive(self) -> None:
        self.write_last_check(
            [
                self.d_item(),
                # Checked before the numbers were kept: the archive's count.
                self.d_item(modelPath=str(self.d_lora / "plain.safetensors"), modelId="102", modelStats=None),
            ]
        )
        no_stats = self.z_item(modelPath=str(self.archive / "Lora" / "x.civitai.info"), modelId="302")
        del no_stats["modelStats"]
        self.save_archive(
            [
                self.z_item(modelId="101"),  # also on D: D's numbers win
                self.z_item(modelId="102", modelStats={"downloads": 2, "likes": 1, "comments": 0}),
                self.z_item(modelId="301"),
                no_stats,
            ]
        )

        status, body = self.call("GET", STATS_ROUTE)

        self.assertEqual(200, status)
        # An old last_check.json has none of the card info: it reads as empty.
        empty = {"tipped": 0, "versions": 0, "creatorImage": "", "category": "", "bases": []}
        self.assertEqual(
            {
                "stats": {
                    "101": {"downloads": 500, "likes": 50, "comments": 5, **empty},
                    "102": {"downloads": 2, "likes": 1, "comments": 0, **empty},
                    "301": {"downloads": 9000, "likes": 900, "comments": 90, **empty},
                }
            },
            body,
        )

    def test_model_stats_route_passes_the_card_info_through(self) -> None:
        card = {
            "downloads": 1,
            "likes": 2,
            "comments": 3,
            "tipped": 4,
            "versions": 5,
            "creatorImage": "https://image.civitai.com/a.jpeg",
            "category": "style",
            "bases": ["Pony", "SDXL 1.0"],
        }
        self.write_last_check([self.d_item(modelStats=card)])

        _status, body = self.call("GET", STATS_ROUTE)

        self.assertEqual({"101": card}, body["stats"])

    def test_model_stats_without_any_results(self) -> None:
        self.assertEqual((200, {"stats": {}}), self.call("GET", STATS_ROUTE))


class ArchivedDownloadTests(_ArchiveRoutesCase):
    def setUp(self) -> None:
        super().setUp()
        (self.d_lora / "sdxl").mkdir()
        self.service.effective_roots = {"lora": [str(self.d_lora)]}
        self.queue = _register_model_action_routes(
            self.routes,
            self.config_store,
            self.jobs,
            DecisionStore(self.data_dir),
            BaseCodeStore(self.data_dir),
            AnswerCache(self.data_dir),
            RenameJournal(self.data_dir),
            updater_service=self.service,
        )
        self.jobs.restore_job(
            "check-updates", "check-1", startedAt="", finishedAt="", summary={}, items=[self.z_item()]
        )
        self.requests: list = []

        def fake_download(request, *, report, should_stop, ctx):
            self.requests.append(request)

        patches = [
            mock.patch("comfy_updater.routes_models.download_one", fake_download),
            mock.patch("comfy_updater.routes_models.send2trash_available", return_value=True),
            mock.patch("comfy_updater.rename_status.list_naming_models", return_value=[]),
            mock.patch("comfy_updater.rename_status.has_text_generation", return_value=False),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(_join_job_threads)

    def post_download(self, **fields):
        payload = {
            "source": "updates",
            "jobId": "check-1",
            "modelId": "301",
            "versionId": "402",
            "modelPath": self.z_path,
        }
        payload.update(fields)
        return self.call("POST", "/warp-studio/updater/downloads", payload)

    def test_download_from_an_archived_row_targets_d(self) -> None:
        status, body = self.post_download()
        self.assertEqual(200, status, body)
        _join_job_threads()

        self.assertEqual(1, len(self.requests))
        reference = Path(self.requests[0].reference_path)
        self.assertEqual(self.d_lora / "sdxl" / "old.civitai.info", reference)
        self.assertFalse(reference.is_relative_to(self.archive))
        self.assertEqual("", self.requests[0].replace_path)

    def test_download_from_an_archived_row_works_with_the_archive_unplugged(self) -> None:
        shutil.rmtree(self.archive)

        status, body = self.post_download()
        self.assertEqual(200, status, body)
        _join_job_threads()

        self.assertEqual(
            [self.d_lora / "sdxl" / "old.civitai.info"],
            [Path(request.reference_path) for request in self.requests],
        )

    def test_register_routes_gives_downloads_the_archive_reference(self) -> None:
        routes = _Routes()
        server = SimpleNamespace(instance=SimpleNamespace(routes=routes))
        with mock.patch("comfy_updater.routes.PromptServer", server), mock.patch(
            "comfy_updater.routes._ROUTES_REGISTERED", False
        ):
            register_routes(
                self.config_store,
                self.service,
                self.jobs,
                None,
                decisions=DecisionStore(self.data_dir),
                base_codes=BaseCodeStore(self.data_dir),
                answer_cache=AnswerCache(self.data_dir),
                journal=RenameJournal(self.data_dir),
            )
        payload = {
            "source": "updates",
            "jobId": "check-1",
            "modelId": "301",
            "versionId": "402",
            "modelPath": self.z_path,
        }

        handler = routes.handlers[("POST", "/warp-studio/updater/downloads")]
        response = asyncio.run(handler(_Request("POST", payload)))
        self.assertEqual(200, response.status, response.text)
        _join_job_threads()

        self.assertEqual(
            [self.d_lora / "sdxl" / "old.civitai.info"],
            [Path(request.reference_path) for request in self.requests],
        )

    def test_replace_of_an_archived_row_is_refused(self) -> None:
        status, body = self.post_download(replace=True)

        self.assertEqual(400, status)
        self.assertEqual("Only a version on this drive can be replaced.", body["error"])
        self.assertEqual([], self.queue.snapshot())

    def test_an_archived_row_without_a_matching_folder_is_refused(self) -> None:
        self.service.effective_roots = {"lora": [str(self.root / "D" / "Loras")]}

        status, body = self.post_download()

        self.assertEqual((400, {"error": NO_MATCHING_FOLDER}), (status, body))
        self.assertEqual([], self.requests)

    def test_updates_request_needs_an_archive_reference_for_archived_rows(self) -> None:
        job = JobRecord(id="check-1", type="check-updates", status="completed", items=[self.z_item()])
        payload = {"modelId": "301", "versionId": "402", "modelPath": self.z_path, "replace": False}

        self.assertEqual(
            (400, NO_MATCHING_FOLDER),
            updates_request(payload, job, can_trash=True, queue=DownloadQueue()),
        )
        self.assertEqual(
            (400, NO_MATCHING_FOLDER),
            updates_request(
                payload, job, can_trash=True, queue=DownloadQueue(), archive_reference=lambda item: None
            ),
        )
        made = updates_request(
            payload,
            job,
            can_trash=True,
            queue=DownloadQueue(),
            archive_reference=lambda item: self.d_lora / "old.civitai.info",
        )
        self.assertEqual(str(self.d_lora / "old.civitai.info"), made.reference_path)


class RegisteredRoutesTests(unittest.TestCase):
    def test_register_routes_adds_the_check_routes_and_the_config_answers_carry_the_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Z"
            archive.mkdir()
            store = ConfigStore(Path(tmp) / "data")
            jobs = JobManager()
            routes = _Routes()
            server = SimpleNamespace(instance=SimpleNamespace(routes=routes))
            with mock.patch("comfy_updater.routes.PromptServer", server), mock.patch(
                "comfy_updater.routes._ROUTES_REGISTERED", False
            ):
                register_routes(store, _FakeService(jobs), jobs, None)

            for key in (("POST", CHECK_ROUTE), ("GET", LAST_CHECK_ROUTE), ("GET", STATS_ROUTE)):
                self.assertIn(key, routes.handlers)
            save = routes.handlers[("POST", "/warp-studio/updater/config")]
            body = json.loads(asyncio.run(save(_Request("POST", {"archiveFolder": str(archive)}))).text)
            self.assertEqual((str(archive), []), (body["config"]["archiveFolder"], body["pathWarnings"]))
            load = routes.handlers[("GET", "/warp-studio/updater/config")]
            body = json.loads(asyncio.run(load(_Request("GET"))).text)
            self.assertEqual(str(archive), body["config"]["archiveFolder"])

    def test_saving_refuses_an_archive_folder_over_a_model_folder_and_checks_off_the_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            (models / "Lora").mkdir(parents=True)
            vae = Path(tmp) / "vae"
            vae.mkdir()
            store = ConfigStore(Path(tmp) / "data")
            jobs = JobManager()
            service = _FakeService(jobs)
            service.effective_roots = {"lora": [str(models / "Lora")]}
            routes = _Routes()
            server = SimpleNamespace(instance=SimpleNamespace(routes=routes))
            with mock.patch("comfy_updater.routes.PromptServer", server), mock.patch(
                "comfy_updater.routes._ROUTES_REGISTERED", False
            ):
                register_routes(store, service, jobs, None)
            save = routes.handlers[("POST", "/warp-studio/updater/config")]
            threads: list = []
            real_problem = routes_config.custom_path_problem
            real_overlap = routes_config.overlaps_model_root

            def problem(path):
                threads.append(("problem", threading.current_thread()))
                return real_problem(path)

            def overlap(folder, roots):
                threads.append(("overlap", threading.current_thread()))
                return real_overlap(folder, roots)

            with mock.patch("comfy_updater.routes_config.custom_path_problem", problem), mock.patch(
                "comfy_updater.routes_config.overlaps_model_root", overlap
            ):
                payload = {"archiveFolder": str(models), "customPaths": {"vae": [str(vae)]}}
                body = json.loads(asyncio.run(save(_Request("POST", payload))).text)

            self.assertEqual("", body["config"]["archiveFolder"])
            self.assertEqual([str(vae)], body["config"]["customPaths"]["vae"])
            self.assertEqual(
                [f"Archive folder {models} was not saved: it overlaps a model folder."], body["pathWarnings"]
            )
            # The checks look at the disk: never on the server's event loop (this thread).
            self.assertEqual({"problem", "overlap"}, {name for name, _thread in threads})
            self.assertNotIn(threading.current_thread(), [thread for _name, thread in threads])


class ArchiveFolderSettingTests(unittest.TestCase):
    def test_a_trailing_separator_leaves_the_folder_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stored = str(Path(tmp) / "unplugged" / "models")  # not there: the drive is off
            incoming = {"archiveFolder": stored + os.sep}
            self.assertEqual([], _drop_refused_archive_folder(incoming, stored))
            self.assertEqual(stored + os.sep, incoming["archiveFolder"])

            other = {"archiveFolder": str(Path(tmp) / "unplugged" / "other")}
            self.assertEqual(1, len(_drop_refused_archive_folder(other, stored)))
            self.assertNotIn("archiveFolder", other)

        if os.name == "nt":
            self.assertEqual([], _drop_refused_archive_folder({"archiveFolder": "Z:\\models\\"}, "Z:\\models"))
            self.assertEqual([], _drop_refused_archive_folder({"archiveFolder": "z:\\Models"}, "Z:\\models"))

    def test_no_stored_folder_compares_with_nothing(self) -> None:
        # "." would otherwise share the empty value's key and skip the check.
        self.assertEqual(1, len(_drop_refused_archive_folder({"archiveFolder": "."}, "")))

    def test_the_folder_key_ignores_a_trailing_separator(self) -> None:
        folder = os.path.join("archive", "models")
        self.assertEqual(folder_key(folder), folder_key(folder + os.sep))



ARCHIVE_STATUS_ROUTE = "/warp-studio/updater/archive-status"


class ArchiveStatusTests(unittest.TestCase):
    """The panel asks whether the archive drive answers, so it can grey out what needs it."""

    def _status(self, folder: str, guarded: bool = True):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "data")
            store.update({"archiveFolder": folder})
            jobs = JobManager()
            routes = _Routes()
            server = SimpleNamespace(instance=SimpleNamespace(routes=routes))
            with mock.patch("comfy_updater.routes.PromptServer", server), mock.patch(
                "comfy_updater.routes._ROUTES_REGISTERED", False
            ):
                register_routes(store, _FakeService(jobs), jobs, None)
            handler = routes.handlers[("GET", ARCHIVE_STATUS_ROUTE)]
            response = asyncio.run(handler(_Request("GET", guarded=guarded)))
            return response.status, json.loads(response.text)

    def test_a_folder_that_is_there_is_reachable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual((200, {"folder": tmp, "reachable": True}), self._status(tmp))

    def test_a_folder_that_is_not_there_is_unreachable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gone = str(Path(tmp) / "unplugged")
            self.assertEqual((200, {"folder": gone, "reachable": False}), self._status(gone))

    def test_without_an_archive_folder_nothing_is_reachable(self) -> None:
        self.assertEqual((200, {"folder": "", "reachable": False}), self._status(""))

    def test_the_route_is_guarded(self) -> None:
        status, body = self._status("", guarded=False)
        self.assertEqual(403, status)
        self.assertIn("X-Civitai-Updater", body["error"])

    def test_a_drive_slow_to_answer_counts_as_offline_and_is_asked_once(self) -> None:
        release = threading.Event()
        calls: list = []

        def slow(folder):
            calls.append(folder)
            release.wait(5)
            return True

        probe = routes_config.ArchiveProbe(seconds=0.05)

        async def ask_twice():
            try:
                return await asyncio.gather(probe.reachable("Z:/models"), probe.reachable("Z:/models"))
            finally:
                # Let the silent drive answer, so the loop's shutdown doesn't wait for it.
                release.set()

        with mock.patch("comfy_updater.routes_config.reachable", slow):
            self.assertEqual([False, False], asyncio.run(ask_twice()))
        self.assertEqual(1, len(calls))

    def test_a_finished_probe_is_not_its_answer_forever(self) -> None:
        answers = [False, True]
        probe = routes_config.ArchiveProbe(seconds=1)

        async def ask_twice():
            first = await probe.reachable("Z:/models")
            second = await probe.reachable("Z:/models")
            return [first, second]

        with mock.patch("comfy_updater.routes_config.reachable", lambda folder: answers.pop(0)):
            self.assertEqual([False, True], asyncio.run(ask_twice()))


if __name__ == "__main__":
    unittest.main()
