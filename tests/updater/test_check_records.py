from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from comfy_updater import check_records
from comfy_updater.archive import ARCHIVE_RESULTS_FILENAME, load_archive_results
from comfy_updater.check_records import (
    check_item_for,
    downloaded_item,
    edit_check_items,
    update_check_records,
)
from comfy_updater.constants import CACHE_SCHEMA_VERSION
from comfy_updater.jobs import JobManager


def remote_versions() -> list[dict]:
    return [
        {"versionId": "202", "versionName": "v2", "versionDate": "2026-02-01T00:00:00.000Z"},
        {"versionId": "201", "versionName": "v1", "versionDate": "2026-01-01T00:00:00.000Z"},
    ]


def v1_item(path: Path) -> dict:
    return {
        "modelPath": str(path),
        "filePath": str(path),
        "modelType": "lora",
        "metadataOnly": False,
        "modelId": "101",
        "modelName": "Glow",
        "baseModel": "Pony",
        "status": "ok",
        "hasUpdate": True,
        "localVersionId": "201",
        "localVersionName": "v1",
        "localVersionDate": "2026-01-01T00:00:00.000Z",
        "creatorName": "maker",
        "modelUrl": "https://civitai.red/models/101",
        "nsfw": False,
        "remoteVersions": remote_versions(),
    }


def v2_info() -> dict:
    return {
        "id": 202,
        "modelId": 101,
        "name": "v2",
        "baseModel": "Illustrious",
        "publishedAt": "2026-02-01T00:00:00.000Z",
        "model": {"name": "Glow", "type": "LORA", "nsfw": False},
        "images": [{"type": "image", "url": "https://image.civitai.red/glow-v2.jpeg"}],
        "files": [{"name": "glowV2.safetensors", "primary": True, "hashes": {"SHA256": "AB12"}}],
    }


class CheckRecordsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "loras"
        self.v1 = self.root / "pony" / "maker - glow - v1 (pony).safetensors"
        self.v2 = self.root / "ill" / "glowV2.safetensors"
        self.v2_info = self.root / "ill" / "glowV2.civitai.info"
        self.v2_info.parent.mkdir(parents=True)
        self.v2_info.write_text(json.dumps(v2_info()), encoding="utf-8")
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.manager = JobManager()

    def restore(
        self, items: list[dict], job_id: str = "j1", when: str = "2026-03-01T00:00:00+00:00"
    ):
        return self.manager.restore_job(
            "check-updates",
            job_id,
            startedAt=when,
            finishedAt=when,
            summary={"total": len(items), "withUpdates": 1},
            items=items,
        )

    def save_check(self, items: list[dict], schema: int = CACHE_SCHEMA_VERSION) -> Path:
        path = self.data / "last_check.json"
        path.write_text(
            json.dumps(
                {
                    "schemaVersion": schema,
                    "checkedAt": "2026-03-01T00:00:00+00:00",
                    "summary": {"total": len(items), "withUpdates": 1},
                    "items": items,
                }
            ),
            encoding="utf-8",
        )
        return path

    def test_edit_check_items_marks_removed_files_deleted_and_adds(self) -> None:
        info = self.root / "pony" / "maker - c - v1 (pony).civitai.info"
        items = [
            v1_item(self.v1),
            {"modelPath": str(info), "filePath": str(self.root / "pony" / "c.safetensors")},
            {"modelPath": str(self.root / "kept.safetensors")},
            {"modelPath": str(self.v2), "localVersionId": "old"},
        ]
        # Another spelling of the same paths still matches.
        weights_spelled = os.path.join(str(self.root), "pony", ".", self.v1.name)
        new = {"modelPath": str(self.v2), "localVersionId": "202"}
        extra = {"modelPath": str(self.root / "extra.safetensors")}

        changed = edit_check_items(
            items,
            remove=[weights_spelled, str(self.root / "pony" / "c.safetensors")],
            add=[new, extra],
        )

        self.assertTrue(changed)
        # A removed file keeps its row, marked deleted, until the next check.
        self.assertEqual(
            [item["modelPath"] for item in items],
            [
                str(self.v1),
                str(info),
                str(self.root / "kept.safetensors"),
                str(self.v2),
                str(self.root / "extra.safetensors"),
            ],
        )
        self.assertEqual([bool(item.get("deleted")) for item in items], [True, True, False, False, False])
        self.assertEqual(items[3]["localVersionId"], "202")

    def test_marking_a_deleted_row_again_is_no_change(self) -> None:
        items = [v1_item(self.v1)]
        self.assertTrue(edit_check_items(items, remove=[str(self.v1)], add=[]))
        self.assertFalse(edit_check_items(items, remove=[str(self.v1)], add=[]))
        self.assertTrue(items[0]["deleted"])

    def test_a_download_to_a_deleted_rows_path_replaces_the_row(self) -> None:
        items = [v1_item(self.v1)]
        edit_check_items(items, remove=[str(self.v1)], add=[])
        edit_check_items(items, remove=[], add=[{"modelPath": str(self.v1), "localVersionId": "9"}])
        self.assertEqual(items, [{"modelPath": str(self.v1), "localVersionId": "9"}])

    def test_edit_check_items_reports_no_change(self) -> None:
        items = [v1_item(self.v1)]
        self.assertFalse(edit_check_items(items, remove=[str(self.v2)], add=[]))
        self.assertEqual(items, [v1_item(self.v1)])

    def test_downloaded_item_carries_the_models_releases(self) -> None:
        source = v1_item(self.v1)

        item = downloaded_item(source, weights=self.v2, info_path=self.v2_info, model_type="lora")

        self.assertEqual(item["modelPath"], str(self.v2))
        self.assertEqual(item["filePath"], str(self.v2))
        self.assertEqual(item["localVersionId"], "202")
        self.assertEqual(item["modelId"], "101")
        self.assertIs(item["metadataOnly"], False)
        self.assertEqual(item["remoteVersions"], remote_versions())
        self.assertIsNot(item["remoteVersions"], source["remoteVersions"])
        self.assertEqual(item["creatorName"], "maker")
        self.assertEqual(item["modelUrl"], "https://civitai.red/models/101")
        self.assertIs(item["hasLocalPreview"], False)
        self.assertEqual(item["fallbackSource"], "")
        self.assertTrue(item["lastCheckedAt"])

    def test_downloaded_item_sees_the_new_preview(self) -> None:
        (self.root / "ill" / "glowV2.preview.png").write_bytes(b"png")
        item = downloaded_item({}, weights=self.v2, info_path=self.v2_info, model_type="lora")
        self.assertIs(item["hasLocalPreview"], True)
        self.assertEqual(item["remoteVersions"], [])

    def test_downloaded_item_takes_nothing_from_another_model(self) -> None:
        source = dict(v1_item(self.v1), modelId="999", creatorName="studio-k")
        item = downloaded_item(source, weights=self.v2, info_path=self.v2_info, model_type="lora")
        self.assertEqual(item["remoteVersions"], [])
        self.assertNotEqual(item.get("creatorName"), "studio-k")

    def test_downloaded_item_is_none_without_an_identifying_info(self) -> None:
        self.v2_info.write_text(json.dumps({"name": "no ids"}), encoding="utf-8")
        self.assertIsNone(
            downloaded_item({}, weights=self.v2, info_path=self.v2_info, model_type="lora")
        )
        missing = self.root / "ill" / "gone.civitai.info"
        self.assertIsNone(
            downloaded_item({}, weights=self.v2, info_path=missing, model_type="lora")
        )

    def test_update_check_records_edits_held_jobs_and_the_saved_check(self) -> None:
        job = self.restore([v1_item(self.v1)])
        cached = self.manager.load_cached_check({"items": [v1_item(self.v1)], "summary": {}})
        saved = self.save_check([v1_item(self.v1)])
        new = downloaded_item(
            v1_item(self.v1), weights=self.v2, info_path=self.v2_info, model_type="lora"
        )

        update_check_records(self.manager, self.data, remove=[str(self.v1)], add=[new])

        deleted = {**v1_item(self.v1), "deleted": True}
        self.assertEqual(job.items, [deleted, new])
        self.assertEqual([item.get("deleted") for item in cached.items], [True, None])
        self.assertEqual(cached.items[1], new)
        self.assertIsNot(job.items[1], cached.items[1])
        payload = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual(payload["items"], [deleted, new])
        self.assertEqual(payload["schemaVersion"], CACHE_SCHEMA_VERSION)
        self.assertEqual(payload["summary"]["withUpdates"], 0)
        self.assertEqual(payload["summary"]["total"], 1)

    def test_saved_results_are_written_on_one_line(self) -> None:
        # Indented, the results of a large library take seconds to write at every delete.
        saved = self.save_check([v1_item(self.v1)])
        archived = {**v1_item(self.v2), "archived": True}
        update_check_records(
            self.manager, self.data, remove=[str(self.v1)], add=[archived], archive_folder=str(self.tmp / "Z")
        )
        results = self.data / ARCHIVE_RESULTS_FILENAME
        self.assertNotIn(b"\n", saved.read_bytes())
        self.assertNotIn(b"\n", results.read_bytes())

        update_check_records(
            self.manager, self.data, remove=[str(self.v2)], add=[], archive_folder=str(self.tmp / "Z")
        )
        self.assertIn(b'"deleted":true', results.read_bytes())
        check_records.save_last_check(self.data, {"items": [v1_item(self.v1)]})
        self.assertNotIn(b"\n", saved.read_bytes())

    def test_two_concurrent_updates_both_land(self) -> None:
        other = self.root / "pony" / "maker - glow - other (pony).safetensors"
        self.save_check([v1_item(self.v1), v1_item(other)])
        real_write = check_records.write_json

        def slow_write(path, payload, **kwargs):
            time.sleep(0.05)  # Widens the window between one read and its write.
            real_write(path, payload, **kwargs)

        def remove(path: Path) -> None:
            update_check_records(self.manager, self.data, remove=[str(path)], add=[])

        with mock.patch.object(check_records, "write_json", side_effect=slow_write):
            threads = [threading.Thread(target=remove, args=(path,)) for path in (self.v1, other)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        payload = json.loads((self.data / "last_check.json").read_text(encoding="utf-8"))
        self.assertEqual([item.get("deleted") for item in payload["items"]], [True, True])
        self.assertEqual(payload["summary"]["total"], 0)

    def test_an_outdated_saved_check_is_left_alone(self) -> None:
        saved = self.save_check([v1_item(self.v1)], schema=CACHE_SCHEMA_VERSION - 1)
        before = saved.read_bytes()
        update_check_records(self.manager, self.data, remove=[str(self.v1)], add=[])
        self.assertEqual(saved.read_bytes(), before)

    def test_no_saved_check_is_not_created(self) -> None:
        update_check_records(self.manager, self.data, remove=[str(self.v1)], add=[])
        self.assertFalse((self.data / "last_check.json").exists())

    def test_check_item_for_copies_from_the_newest_check_job(self) -> None:
        older = dict(v1_item(self.v1), localVersionName="older")
        self.restore([older], job_id="old", when="2026-01-01T00:00:00+00:00")
        newest = self.restore([v1_item(self.v1)], job_id="new")

        found = check_item_for(self.manager, os.path.join(str(self.v1.parent), ".", self.v1.name))

        self.assertEqual(found, v1_item(self.v1))
        found["remoteVersions"].clear()
        self.assertEqual(newest.items[0]["remoteVersions"], remote_versions())
        self.assertIsNone(check_item_for(self.manager, str(self.v2)))

    def test_check_item_for_without_a_check_job(self) -> None:
        self.assertIsNone(check_item_for(self.manager, str(self.v1)))

    def test_the_records_do_not_share_the_added_item(self) -> None:
        job = self.restore([])
        new = {"modelPath": str(self.v2), "remoteVersions": remote_versions()}
        original = copy.deepcopy(new)
        update_check_records(self.manager, self.data, remove=[], add=[new])
        job.items[0]["remoteVersions"].clear()
        self.assertEqual(new, original)


class ArchiveRecordsTests(unittest.TestCase):
    """The archive drive's rows: kept in archive_check.json, never in last_check.json."""

    restore = CheckRecordsTests.restore
    save_check = CheckRecordsTests.save_check

    def setUp(self) -> None:
        CheckRecordsTests.setUp(self)
        self.archive = self.tmp / "Z" / "models"
        self.archive.mkdir(parents=True)
        self.z_info = self.archive / "Lora" / "pony" / "maker - glow - v1 (pony).civitai.info"
        self.z_weights = self.z_info.with_name("maker - glow - v1 (pony).safetensors")

    def z_item(self, **fields) -> dict:
        item = dict(
            v1_item(self.z_weights),
            modelPath=str(self.z_info),
            metadataOnly=True,
            archived=True,
        )
        item.update(fields)
        return item

    def save_archive(self, items: list[dict], *, folder: str = "", schema: int = CACHE_SCHEMA_VERSION) -> Path:
        path = self.data / ARCHIVE_RESULTS_FILENAME
        path.write_text(
            json.dumps(
                {
                    "schemaVersion": schema,
                    "archiveFolder": folder or str(self.archive),
                    "checkedAt": "2026-03-02T00:00:00+00:00",
                    "summary": {"mode": "archive", "total": len(items), "withoutInfo": 3},
                    "items": items,
                }
            ),
            encoding="utf-8",
        )
        return path

    def archive_payload(self) -> dict:
        return json.loads((self.data / ARCHIVE_RESULTS_FILENAME).read_text(encoding="utf-8"))

    def test_a_deleted_archive_row_is_marked_in_the_archive_results(self) -> None:
        job = self.restore([v1_item(self.v1), self.z_item()])
        saved = self.save_check([v1_item(self.v1)])
        before = saved.read_bytes()
        self.save_archive([self.z_item()])

        update_check_records(
            self.manager,
            self.data,
            remove=[str(self.z_weights)],
            add=[],
            archive_folder=str(self.archive),
        )

        self.assertEqual([None, True], [item.get("deleted") for item in job.items])
        payload = self.archive_payload()
        self.assertEqual([True], [item.get("deleted") for item in payload["items"]])
        self.assertEqual(0, payload["summary"]["total"])
        self.assertEqual(3, payload["summary"]["withoutInfo"])
        self.assertEqual("2026-03-02T00:00:00+00:00", payload["checkedAt"])
        self.assertEqual(before, saved.read_bytes())

    def test_an_added_archive_row_goes_to_the_archive_results_never_last_check(self) -> None:
        job = self.restore([v1_item(self.v1)])
        self.save_check([v1_item(self.v1)])
        self.save_archive([])
        added = self.z_item(movedAt="2026-11-25T10:00:00+00:00")

        update_check_records(
            self.manager,
            self.data,
            remove=[str(self.v1)],
            add=[added],
            archive_folder=str(self.archive),
            moved=True,
        )

        self.assertEqual([str(self.v1), str(self.z_info)], [item["modelPath"] for item in job.items])
        last = json.loads((self.data / "last_check.json").read_text(encoding="utf-8"))
        self.assertEqual([str(self.v1)], [item["modelPath"] for item in last["items"]])
        self.assertTrue(last["items"][0]["deleted"])
        self.assertEqual([added], self.archive_payload()["items"])
        self.assertEqual(1, self.archive_payload()["summary"]["total"])

    def test_without_the_archive_folder_the_archive_results_are_left_alone(self) -> None:
        self.restore([self.z_item()])
        path = self.save_archive([self.z_item()])
        before = path.read_bytes()

        update_check_records(self.manager, self.data, remove=[str(self.z_weights)], add=[self.z_item()])

        self.assertEqual(before, path.read_bytes())

    def test_the_archive_results_are_made_for_a_first_archived_row(self) -> None:
        added = self.z_item(movedAt="2026-11-25T10:00:00+00:00")
        for label, setup in (
            ("missing", lambda: None),
            ("outdated", lambda: self.save_archive([self.z_item(modelId="9")], schema=CACHE_SCHEMA_VERSION - 1)),
            ("another folder", lambda: self.save_archive([self.z_item(modelId="9")], folder=str(self.tmp / "Y"))),
        ):
            with self.subTest(label):
                (self.data / ARCHIVE_RESULTS_FILENAME).unlink(missing_ok=True)
                setup()

                update_check_records(
                    self.manager, self.data, remove=[], add=[added], archive_folder=str(self.archive)
                )

                self.assertEqual(
                    {
                        "schemaVersion": CACHE_SCHEMA_VERSION,
                        "archiveFolder": str(self.archive),
                        "checkedAt": "",
                        "summary": {"mode": "archive", "total": 1},
                        "items": [added],
                    },
                    self.archive_payload(),
                )
                items, summary = load_archive_results(self.data, str(self.archive))
                self.assertEqual([added], items)
                self.assertEqual("", summary["checkedAt"])

    def test_no_archive_results_are_made_without_an_archived_row(self) -> None:
        update_check_records(
            self.manager,
            self.data,
            remove=[str(self.z_weights)],
            add=[v1_item(self.v1)],
            archive_folder=str(self.archive),
        )
        self.assertFalse((self.data / ARCHIVE_RESULTS_FILENAME).exists())

    def test_unreadable_archive_results_are_never_replaced(self) -> None:
        path = self.data / ARCHIVE_RESULTS_FILENAME
        path.write_text("{not json", encoding="utf-8")

        update_check_records(
            self.manager, self.data, remove=[], add=[self.z_item()], archive_folder=str(self.archive)
        )

        self.assertEqual("{not json", path.read_text(encoding="utf-8"))

    def test_moved_rows_are_marked_moved(self) -> None:
        items = [v1_item(self.v1), v1_item(self.v2)]
        self.assertTrue(edit_check_items(items, remove=[str(self.v1)], add=[], moved=True))
        self.assertTrue(edit_check_items(items, remove=[str(self.v2)], add=[]))
        self.assertEqual([True, True], [item["deleted"] for item in items])
        self.assertEqual([True, None], [item.get("moved") for item in items])

        job = self.restore([v1_item(self.v1), self.z_item()])
        self.save_check([v1_item(self.v1)])
        self.save_archive([self.z_item()])
        update_check_records(
            self.manager,
            self.data,
            remove=[str(self.v1), str(self.z_info)],
            add=[],
            archive_folder=str(self.archive),
            moved=True,
        )
        last = json.loads((self.data / "last_check.json").read_text(encoding="utf-8"))
        for label, rows in (
            ("job", job.items),
            ("last check", last["items"]),
            ("archive check", self.archive_payload()["items"]),
        ):
            with self.subTest(label):
                self.assertEqual([True], list({row.get("moved") for row in rows}))
                self.assertEqual([True], list({row.get("deleted") for row in rows}))


if __name__ == "__main__":
    unittest.main()
