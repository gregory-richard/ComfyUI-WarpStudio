from __future__ import annotations

import asyncio
import json
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import test_archive_routes as archive_tests
from multidict import MultiDict
from comfy_updater.config_store import _int_in_range
from comfy_updater.path_resolver import normalize_model_types
from comfy_updater.routes import register_routes
from comfy_updater.constants import SUPPORTED_MODEL_TYPES

CHECK_ROUTE = archive_tests.CHECK_ROUTE
LAST_CHECK_ROUTE = archive_tests.LAST_CHECK_ROUTE


class _QueryRequest(archive_tests._Request):
    def __init__(self, method, match_info=None):
        super().__init__(method, match_info=match_info)
        self.query = MultiDict()


class CheckInProgressTests(archive_tests._ArchiveRoutesCase):
    def _hold_job(self, job_type: str):
        release = threading.Event()
        job = self.jobs.start(job_type, lambda progress, item, control: release.wait(5) or ({}, []))
        self.addCleanup(release.set)
        return job

    def test_other_running_job_is_not_reported_as_a_check(self) -> None:
        self.assertIsNotNone(self._hold_job("scan"))

        status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        self.assertFalse((body.get("data") or {}).get("inProgress"))

    def test_running_check_is_reported(self) -> None:
        job = self._hold_job("check-updates")

        status, body = self.call("GET", LAST_CHECK_ROUTE)

        self.assertEqual(200, status)
        self.assertTrue(body["data"]["inProgress"])
        self.assertEqual(job.id, body["data"]["jobId"])


class JobItemsOffLoopTests(archive_tests._ArchiveRoutesCase):
    def test_items_are_built_off_the_event_loop(self) -> None:
        routes = archive_tests._Routes()
        server = SimpleNamespace(instance=SimpleNamespace(routes=routes))
        with mock.patch("comfy_updater.routes.PromptServer", server), mock.patch(
            "comfy_updater.routes._ROUTES_REGISTERED", False
        ):
            register_routes(self.config_store, self.service, self.jobs, None)
        job = self.jobs.start("scan", lambda progress, item, control: ({}, []))
        archive_tests._join_job_threads()

        threads = []
        found = []
        real = self.jobs.get_items

        def spy(*args, **kwargs):
            threads.append(threading.current_thread())
            found.append(kwargs.get("find"))
            return real(*args, **kwargs)

        handler = routes.handlers[("GET", "/warp-studio/updater/jobs/{job_id}/items")]
        request = _QueryRequest("GET", match_info={"job_id": job.id})
        request.query["find"] = "500"
        with mock.patch.object(self.jobs, "get_items", spy):
            response = asyncio.run(handler(request))

        self.assertEqual(200, response.status, response.text)
        self.assertEqual(job.id, json.loads(response.text)["jobId"])
        self.assertEqual(1, len(threads))
        self.assertIsNot(threading.main_thread(), threads[0])
        self.assertEqual(["500"], found)  # the page of one model, for Show in Updates


class InputGuardTests(unittest.TestCase):
    def test_model_types_that_are_not_a_list_mean_all_types(self) -> None:
        for raw in (5, "lora", {"a": 1}, 1.5, True):
            self.assertEqual(list(SUPPORTED_MODEL_TYPES), normalize_model_types(raw), raw)

    def test_model_type_entries_that_are_not_strings_are_skipped(self) -> None:
        self.assertEqual(list(SUPPORTED_MODEL_TYPES), normalize_model_types([1, None, [], {}]))
        self.assertEqual(["lora"], normalize_model_types([1, " LoRA ", None]))

    def test_int_in_range_survives_infinity_and_nan(self) -> None:
        self.assertEqual(30, _int_in_range(float("inf"), 30, 1, 120))
        self.assertEqual(30, _int_in_range(float("-inf"), 30, 1, 120))
        self.assertEqual(30, _int_in_range(float("nan"), 30, 1, 120))
        self.assertEqual(30, _int_in_range(json.loads("1e999"), 30, 1, 120))
        self.assertEqual(120, _int_in_range(500, 30, 1, 120))


if __name__ == "__main__":
    unittest.main()
