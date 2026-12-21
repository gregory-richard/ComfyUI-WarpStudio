from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from comfy_updater.path_identity import path_key
from comfy_updater.archived_updates import ArchivedUpdateStore
from comfy_updater.base_types import UNKNOWN_FAMILY
from comfy_updater.jobs import JobManager, JobRecord


def item(model_id, name, model_type, base, nsfw=False, new_bases=None, local_date="2024-01-01T00:00:00Z"):
    """One local file with optional newer remote releases."""
    remote = []
    for index, new_base in enumerate(new_bases or []):
        remote.append({
            "versionId": f"{model_id}-n{index}",
            "versionName": f"new {index}",
            "versionDate": f"2025-0{index + 1}-01T00:00:00Z",
            "baseModel": new_base,
            "previewUrl": "",
            "previewType": "image",
            "versionUrl": "",
            "downloadUrl": "",
        })
    return {
        "modelId": model_id,
        "modelName": name,
        "modelType": model_type,
        "creatorName": "artist",
        "modelUrl": f"https://civitai.red/models/{model_id}",
        "modelPath": f"C:\\models\\{model_id}.safetensors",
        "baseModel": base,
        "localVersionId": f"{model_id}-local",
        "localVersionName": "local",
        "localVersionDate": local_date,
        "localPreviewUrl": "",
        "localPreviewType": "image",
        "remoteVersions": remote,
        "hasUpdate": bool(remote),
        "status": "ok",
        "nsfw": nsfw,
    }


class BaseTypeGroupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.manager = JobManager(ArchivedUpdateStore(Path(self.tmpdir.name)))
        self.job = JobRecord(id="job-1", type="check-updates", status="completed")
        self.manager._jobs["job-1"] = self.job

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def groups_for(self, bases):
        self.job.items = [
            item(f"m{i}", f"Model {i}", "checkpoint", base, new_bases=[base])
            for i, base in enumerate(bases)
        ]
        result = self.manager.get_items("job-1", mode="updates", group_by="baseFamily", limit=50)
        return [g["label"] for g in result["groups"]]

    def test_turbo_and_base_are_two_groups(self) -> None:
        self.assertEqual(
            ["Z-Image Base", "Z-Image Turbo"], self.groups_for(["ZImageTurbo", "ZImageBase"])
        )

    def test_each_ideogram_version_is_its_own_group(self) -> None:
        self.assertEqual(
            ["Ideogram 4.0", "Ideogram 4.5", "Ideogram 4.6"],
            self.groups_for(["Ideogram 4.6", "Ideogram 4.0", "Ideogram 4.5"]),
        )

    def test_unknown_values_keep_their_own_group_and_empty_sorts_last(self) -> None:
        self.assertEqual(
            ["Brand New Model 9", "SDXL", UNKNOWN_FAMILY],
            self.groups_for(["", "SDXL 1.0", "Brand New Model 9"]),
        )


class GroupingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.manager = JobManager(ArchivedUpdateStore(Path(self.tmpdir.name)))
        self.job = JobRecord(id="job-1", type="check-updates", status="completed")
        self.manager._jobs["job-1"] = self.job

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_two_level_grouping_orders_types_then_families(self) -> None:
        self.job.items = [
            item("m1", "Lora A", "lora", "Flux.1 D", new_bases=["Flux.1 D"]),
            item("m2", "Check A", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"]),
            item("m3", "Check B", "checkpoint", "Flux.2 Klein 9B", new_bases=["Flux.2 Klein 9B"]),
        ]

        result = self.manager.get_items(
            "job-1", mode="updates", group_by="type", then_by="baseFamily", limit=50
        )

        # Checkpoints come before LoRA, matching how the library is organised.
        self.assertEqual(["Checkpoint", "Lora"], [g["label"] for g in result["groups"]])
        checkpoint = result["groups"][0]
        self.assertEqual(2, checkpoint["models"])
        self.assertEqual(2, checkpoint["releases"])
        self.assertEqual(["Flux.2 Klein 9B", "SDXL"], [s["label"] for s in checkpoint["subgroups"]])
        # Every card carries the group it belongs to.
        self.assertEqual(
            [("Checkpoint", "Flux.2 Klein 9B"), ("Checkpoint", "SDXL"), ("Lora", "Flux.1")],
            [(c["groupPrimary"], c["groupSecondary"]) for c in result["items"]],
        )

    def test_card_is_filed_under_the_base_of_its_newest_release(self) -> None:
        # Local file is SDXL 1.0 but the newest release is Flux: the card is
        # filed under what is waiting for you, not what you already have.
        self.job.items = [item("m1", "Mixed", "checkpoint", "SDXL 1.0", new_bases=["Flux.1 D"])]

        result = self.manager.get_items("job-1", mode="updates", group_by="baseFamily", limit=50)

        self.assertEqual("Flux.1", result["items"][0]["groupPrimary"])
        self.assertEqual("Flux.1", result["items"][0]["baseFamily"])

    def test_group_counts_cover_every_page_not_just_this_one(self) -> None:
        self.job.items = [
            item(f"m{i}", f"Model {i}", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"])
            for i in range(7)
        ]

        page2 = self.manager.get_items(
            "job-1", mode="updates", group_by="type", then_by="none", offset=3, limit=3
        )

        self.assertEqual(7, page2["total"])
        self.assertEqual(7, page2["groups"][0]["models"])
        self.assertEqual(3, len(page2["items"]))
        # The group started before this page, so the header repeats as "cont."
        self.assertTrue(page2["startsMidPrimary"])

    def test_first_page_is_not_a_continuation(self) -> None:
        self.job.items = [
            item(f"m{i}", f"Model {i}", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"])
            for i in range(4)
        ]

        page1 = self.manager.get_items(
            "job-1", mode="updates", group_by="type", offset=0, limit=2
        )

        self.assertFalse(page1["startsMidPrimary"])

    def test_the_page_of_one_model_can_be_asked_for(self) -> None:
        self.job.items = [
            item(f"m{i}", f"Model {i}", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"])
            for i in range(7)
        ]

        page = self.manager.get_items("job-1", mode="updates", limit=3, find="m4")

        self.assertEqual((3, ["m3", "m4", "m5"]), (page["offset"], [card["modelId"] for card in page["items"]]))

    def test_a_model_the_filters_hide_leaves_the_page_asked_for(self) -> None:
        self.job.items = [
            item("m1", "A", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"]),
            item("m2", "B", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"]),
            item("m3", "C", "lora", "SDXL 1.0", new_bases=["SDXL 1.0"]),
        ]

        page = self.manager.get_items(
            "job-1", mode="updates", offset=1, limit=1, find="m3", model_types=["checkpoint"]
        )

        self.assertEqual((1, ["m2"]), (page["offset"], [card["modelId"] for card in page["items"]]))

    def test_collapsed_group_drops_its_cards_but_keeps_its_counts(self) -> None:
        self.job.items = [
            item("m1", "Check A", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"]),
            item("m2", "Lora A", "lora", "SDXL 1.0", new_bases=["SDXL 1.0"]),
        ]

        result = self.manager.get_items(
            "job-1", mode="updates", group_by="type", collapsed=["Checkpoint"], limit=50
        )

        self.assertEqual(1, result["total"])
        self.assertEqual("Lora", result["items"][0]["groupPrimary"])
        self.assertEqual(
            {"Checkpoint": 1, "Lora": 1},
            {g["label"]: g["models"] for g in result["groups"]},
        )

    def test_mature_hide_filters_and_reports_the_count(self) -> None:
        self.job.items = [
            item("m1", "Safe", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"]),
            item("m2", "Mature", "checkpoint", "SDXL 1.0", nsfw=True, new_bases=["SDXL 1.0"]),
        ]

        hidden = self.manager.get_items("job-1", mode="updates", mature="hide", limit=50)
        shown = self.manager.get_items("job-1", mode="updates", mature="show", limit=50)

        self.assertEqual(1, hidden["total"])
        self.assertEqual(1, hidden["matureHidden"])
        self.assertEqual("Safe", hidden["items"][0]["modelName"])
        # Blur is a display choice, so it must not remove anything.
        self.assertEqual(2, shown["total"])
        self.assertEqual(0, shown["matureHidden"])

    def test_furthest_behind_sort_leads_with_the_biggest_gap(self) -> None:
        self.job.items = [
            item("m1", "Recent", "checkpoint", "SDXL 1.0",
                 new_bases=["SDXL 1.0"], local_date="2024-12-01T00:00:00Z"),
            item("m2", "Ancient", "checkpoint", "SDXL 1.0",
                 new_bases=["SDXL 1.0"], local_date="2020-01-01T00:00:00Z"),
        ]

        result = self.manager.get_items("job-1", mode="updates", sort="behind", limit=50)

        self.assertEqual(["Ancient", "Recent"], [c["modelName"] for c in result["items"]])
        self.assertGreater(result["items"][0]["daysBehind"], result["items"][1]["daysBehind"])

    def test_grouping_off_leaves_a_flat_list(self) -> None:
        self.job.items = [item("m1", "A", "checkpoint", "SDXL 1.0", new_bases=["SDXL 1.0"])]

        result = self.manager.get_items("job-1", mode="updates", group_by="none", limit=50)

        self.assertEqual([], result["groups"])
        self.assertEqual("", result["items"][0]["groupPrimary"])

    # --- archive folder -------------------------------------------------

    @staticmethod
    def _remote(version_id, date):
        return {
            "versionId": version_id, "versionName": f"v{version_id}", "versionDate": date,
            "baseModel": "SDXL 1.0", "previewUrl": "", "previewType": "image",
            "versionUrl": "", "downloadUrl": "",
        }

    def _archived(self, model_id, version_id, date, status="ok", remote=None, name="Model"):
        return {
            "modelId": model_id, "modelName": name, "modelType": "lora",
            "creatorName": "artist", "modelUrl": f"https://civitai.red/models/{model_id}",
            "modelPath": f"E:\\archive\\{name}-{version_id}.safetensors.civitai.info",
            "filePath": f"E:\\archive\\{name}-{version_id}.safetensors",
            "baseModel": "SDXL 1.0", "localVersionId": version_id, "localVersionName": f"v{version_id}",
            "localVersionDate": date, "remoteVersions": remote or [], "status": status,
            "archived": True, "metadataOnly": True,
        }

    def _on_d(self, model_id, version_id, date, remote=None, name="Model"):
        entry = item(model_id, name, "lora", "SDXL 1.0", local_date=date)
        entry["localVersionId"] = version_id
        entry["modelPath"] = f"C:\\models\\{name}-{version_id}.safetensors"
        entry["remoteVersions"] = remote or []
        return entry

    def _groups(self, items, **kwargs):
        from comfy_updater.jobs import _group_items_by_model
        return _group_items_by_model(items, **kwargs)

    def test_a_version_in_the_archive_is_not_offered_as_new(self) -> None:
        remote = [self._remote("1", "2026-01-01T00:00:00Z"), self._remote("2", "2026-03-01T00:00:00Z")]
        groups = self._groups([
            self._on_d("m1", "1", "2026-01-01T00:00:00Z", remote),
            self._archived("m1", "2", "2026-03-01T00:00:00Z", remote=remote),
        ])

        self.assertEqual(1, len(groups))
        self.assertFalse(groups[0]["hasUpdate"])
        self.assertFalse(groups[0]["archived"])

    def test_an_archive_only_model_with_a_newer_release_is_an_archived_update(self) -> None:
        remote = [self._remote("1", "2026-01-01T00:00:00Z"), self._remote("2", "2026-03-01T00:00:00Z")]
        groups = self._groups([self._archived("m1", "1", "2026-01-01T00:00:00Z", remote=remote)])

        self.assertTrue(groups[0]["archived"])
        self.assertTrue(groups[0]["hasUpdate"])
        self.assertEqual(0, groups[0]["issueCount"])
        self.assertTrue(groups[0]["localVersions"][0]["archived"])

    def test_archived_lookup_errors_never_become_issues(self) -> None:
        groups = self._groups([
            self._archived("m1", "1", "2026-01-01T00:00:00Z", status="error"),
            self._archived("m2", "2", "2026-01-01T00:00:00Z", status="not_found"),
        ])

        self.assertEqual([0, 0], [g["issueCount"] for g in groups])
        result = self.manager
        self.job.items = [self._archived("m1", "1", "2026-01-01T00:00:00Z", status="error")]
        self.assertEqual(0, result.get_items("job-1", mode="issues", limit=50)["total"])

    def test_the_same_version_on_d_and_in_the_archive_is_an_issue(self) -> None:
        groups = self._groups([
            self._on_d("m1", "7", "2026-01-01T00:00:00Z"),
            self._archived("m1", "7", "2026-01-01T00:00:00Z", name="Copy"),
        ])

        group = groups[0]
        self.assertFalse(group["archived"])
        self.assertEqual(1, group["issueCount"])
        by_archived = {v["archived"]: v for v in group["localVersions"]}
        self.assertEqual("Copy-7.safetensors", by_archived[False]["alsoArchived"])
        self.assertNotIn("alsoArchived", by_archived[True])
        # The drive holds the weights: a duplicate, not an info file alone.
        self.assertNotIn("infoOnly", by_archived[False])

    def _info_stub_on_d(self, model_id, version_id, date, name="Model"):
        """What an archived model leaves behind on D: its .civitai.info, no weights."""
        entry = self._on_d(model_id, version_id, date, name=name)
        entry["metadataOnly"] = True
        entry["modelPath"] = f"C:\\models\\{name}-{version_id}.civitai.info"
        entry["filePath"] = f"C:\\models\\{name}-{version_id}.safetensors"
        return entry

    def test_an_info_file_on_d_of_an_archived_version_is_an_info_only_issue(self) -> None:
        groups = self._groups([
            self._info_stub_on_d("m1", "7", "2026-01-01T00:00:00Z"),
            self._archived("m1", "7", "2026-01-01T00:00:00Z", name="Copy"),
        ])

        group = groups[0]
        self.assertFalse(group["archived"])
        self.assertEqual(1, group["issueCount"])
        by_archived = {v["archived"]: v for v in group["localVersions"]}
        self.assertEqual("Copy-7.safetensors", by_archived[False]["alsoArchived"])
        self.assertTrue(by_archived[False]["infoOnly"])
        self.assertNotIn("infoOnly", by_archived[True])

    def _found(self, model_id, source, status="not_found", **extra):
        """A drive file Civitai doesn't know, identified by another source."""
        entry = self._on_d(model_id, "", "2026-01-01T00:00:00Z", name=f"Found{model_id}")
        entry.update({"status": status, "fallbackSource": source, **extra})
        return entry

    def test_a_found_file_is_not_an_issue(self) -> None:
        self.job.items = [self._found("m1", "huggingface"), self._found("m2", "ai-toolkit"), self._found("m3", "civarchive")]
        groups = self._groups(self.job.items)
        self.assertEqual([0, 0, 0], [g["issueCount"] for g in groups])
        self.assertEqual([0], [g["issueCount"] for g in self._groups([self._found("", "huggingface")])])
        result = self.manager.get_items("job-1", mode="issues", limit=50)
        self.assertEqual(0, result["total"])
        self.assertEqual(0, result["modeCounts"]["issues"])

    def test_a_grouped_found_file_is_not_an_issue(self) -> None:
        groups = self._groups([self._found("m1", "huggingface")])
        self.assertEqual(0, groups[0]["issueCount"])

    def test_a_found_file_that_is_also_archived_stays_an_issue(self) -> None:
        groups = self._groups([
            self._found("m1", "huggingface", localVersionId="7"),
            self._archived("m1", "7", "2026-01-01T00:00:00Z", name="Copy"),
        ])
        self.assertEqual(1, groups[0]["issueCount"])

    def test_a_failed_lookup_stays_an_issue_whatever_found_it(self) -> None:
        groups = self._groups([self._found("", "civarchive", status="error"), self._found("m2", "civarchive", status="error")])
        self.assertEqual([1, 1], [g["issueCount"] for g in groups])

    def test_not_found_without_a_source_stays_an_issue(self) -> None:
        groups = self._groups([self._found("", ""), self._found("m2", "")])
        self.assertEqual([1, 1], [g["issueCount"] for g in groups])

    def test_a_deleted_row_stays_on_its_card_marked_deleted(self) -> None:
        remote = [self._remote("1", "2026-01-01T00:00:00Z"), self._remote("2", "2026-03-01T00:00:00Z")]
        old = {**self._on_d("m1", "1", "2026-01-01T00:00:00Z", remote), "deleted": True}
        new = self._on_d("m1", "2", "2026-03-01T00:00:00Z", remote)
        groups = self._groups([old, new])
        self.assertEqual(1, len(groups))
        rows = {v["versionId"]: v["deleted"] for v in groups[0]["localVersions"]}
        self.assertEqual({"1": True, "2": False}, rows)
        self.assertEqual(0, groups[0]["issueCount"])

    def test_a_deleted_version_is_new_again(self) -> None:
        remote = [self._remote("1", "2026-01-01T00:00:00Z"), self._remote("2", "2026-03-01T00:00:00Z")]
        kept = self._on_d("m1", "1", "2026-01-01T00:00:00Z", remote)
        gone = {**self._on_d("m1", "2", "2026-03-01T00:00:00Z", remote), "deleted": True}
        groups = self._groups([kept, gone])
        self.assertTrue(groups[0]["hasUpdate"])
        self.assertEqual(["2"], [v["versionId"] for v in groups[0]["newVersions"]])

    def test_a_deleted_issue_stays_listed_in_issues_but_is_not_counted(self) -> None:
        self.job.items = [
            {**self._on_d("m1", "7", "2026-01-01T00:00:00Z"), "deleted": True},
            self._archived("m1", "7", "2026-01-01T00:00:00Z", name="Copy"),
            {**self._found("m2", ""), "deleted": True},
        ]
        result = self.manager.get_items("job-1", mode="issues", limit=50)
        self.assertEqual(2, result["total"])
        self.assertEqual(0, result["modeCounts"]["issues"])
        deleted = [v for card in result["items"] for v in card["localVersions"] if v.get("deleted")]
        self.assertEqual(2, len(deleted))
        self.assertTrue(all(v.get("issueWas") for v in deleted))

    def test_duplicates_and_info_only_files_both_show_in_issues(self) -> None:
        self.job.items = [
            self._on_d("m1", "7", "2026-01-01T00:00:00Z"),
            self._archived("m1", "7", "2026-01-01T00:00:00Z", name="Copy"),
            self._info_stub_on_d("m2", "8", "2026-01-01T00:00:00Z", name="Stub"),
            self._archived("m2", "8", "2026-01-01T00:00:00Z", name="Moved"),
        ]

        result = self.manager.get_items("job-1", mode="issues", limit=50)

        self.assertEqual(2, result["total"])
        self.assertEqual(2, result["modeCounts"]["issues"])
        rows = {
            v["alsoArchived"]: bool(v.get("infoOnly"))
            for card in result["items"]
            for v in card["localVersions"]
            if not v["archived"]
        }
        self.assertEqual({"Copy-7.safetensors": False, "Moved-8.safetensors": True}, rows)

    def test_archived_items_without_a_model_id_are_dropped(self) -> None:
        stray = self._archived("", "1", "2026-01-01T00:00:00Z", status="not_found")
        stray["modelUrl"] = ""

        self.assertEqual([], self._groups([stray]))

    def test_hidden_archived_versions_stay_hidden(self) -> None:
        # "Archived" in the Hide list means hidden; it is unrelated to the archive folder.
        remote = [self._remote("1", "2026-01-01T00:00:00Z"), self._remote("2", "2026-03-01T00:00:00Z")]
        groups = self._groups(
            [self._archived("m1", "1", "2026-01-01T00:00:00Z", remote=remote)],
            archived_versions={"m1": {"2"}},
        )

        self.assertFalse(groups[0]["hasUpdate"])
        self.assertTrue(groups[0]["hasHiddenUpdates"])

    def test_seed_sync_keeps_archived_seeds(self) -> None:
        archived = self._archived("m1", "1", "2026-01-01T00:00:00Z")
        archived["_seeded"] = True
        gone = self._on_d("m2", "2", "2026-01-01T00:00:00Z")
        gone["_seeded"] = True
        self.job.items = [archived, gone]
        self.job.seededPaths = {path_key(archived["modelPath"]), path_key(gone["modelPath"])}

        self.manager.sync_seeds_with_disk("job-1", ["lora"], set(), [])

        self.assertEqual([archived], self.job.items)

    # --- downloaded since the check ---------------------------------------

    CHECK_END = "2026-11-23T18:48:58.471822+00:00"
    BEFORE = "2026-11-23T18:40:00+00:00"
    AFTER = "2026-11-23T18:59:48.459546+00:00"

    def _two_versions(self, downloaded_at, archived=False):
        """An old version from the check and the newest one, stamped ``downloaded_at``."""
        remote = [self._remote("1", "2026-01-01T00:00:00Z"), self._remote("2", "2026-03-01T00:00:00Z")]
        old = self._on_d("m1", "1", "2026-01-01T00:00:00Z", remote)
        old["lastCheckedAt"] = self.BEFORE
        new = (
            self._archived("m1", "2", "2026-03-01T00:00:00Z", remote=remote)
            if archived
            else self._on_d("m1", "2", "2026-03-01T00:00:00Z", remote)
        )
        new["lastCheckedAt"] = downloaded_at
        return [old, new]

    def _downloaded_rows(self, group):
        return {v["versionId"]: v["downloaded"] for v in group["localVersions"]}

    def test_a_row_added_after_the_check_counts_as_downloaded(self) -> None:
        from comfy_updater.jobs import _parse_iso

        groups = self._groups(self._two_versions(self.AFTER), downloaded_after=_parse_iso(self.CHECK_END))

        self.assertTrue(groups[0]["downloaded"])
        self.assertEqual({"1": False, "2": True}, self._downloaded_rows(groups[0]))

    def test_an_archived_row_never_counts_as_downloaded(self) -> None:
        from comfy_updater.jobs import _parse_iso

        groups = self._groups(
            self._two_versions(self.AFTER, archived=True), downloaded_after=_parse_iso(self.CHECK_END)
        )

        self.assertFalse(groups[0]["downloaded"])
        self.assertEqual({"1": False, "2": False}, self._downloaded_rows(groups[0]))

    def test_without_a_reference_time_nothing_is_downloaded(self) -> None:
        groups = self._groups(self._two_versions(self.AFTER), downloaded_after=None)

        self.assertFalse(groups[0]["downloaded"])
        self.assertEqual({"1": False, "2": False}, self._downloaded_rows(groups[0]))

    def test_updates_keep_a_model_downloaded_since_the_check(self) -> None:
        self.job.finishedAt = "2026-11-23T18:56:36+00:00"
        self.job.items = self._two_versions(self.AFTER)

        result = self.manager.get_items("job-1", mode="updates", limit=50)

        self.assertEqual(["m1"], [card["modelId"] for card in result["items"]])
        self.assertEqual([], result["items"][0]["newVersions"])
        # The tab's number counts models with a new version only.
        self.assertEqual(0, result["modeCounts"]["updates"])

    def test_the_next_check_lets_a_downloaded_model_go(self) -> None:
        self.job.finishedAt = "2026-11-23T19:30:00+00:00"
        self.job.items = self._two_versions(self.AFTER)

        result = self.manager.get_items("job-1", mode="updates", limit=50)

        self.assertEqual([], result["items"])

    def test_a_restored_last_check_keeps_downloaded_but_not_archived_rows(self) -> None:
        # After a restart: checkedAt is the end of the drive's pass, and the
        # archive pass stamped its rows after it.
        archived_only = self._archived("m9", "5", "2026-01-01T00:00:00Z")
        archived_only["lastCheckedAt"] = "2026-11-23T18:55:00+00:00"
        self.manager.load_cached_check(
            {"checkedAt": self.CHECK_END, "items": self._two_versions(self.AFTER)},
            extra_items=[archived_only],
        )

        result = self.manager.get_items("cached", mode="updates", limit=50)

        self.assertEqual(["m1"], [card["modelId"] for card in result["items"]])


if __name__ == "__main__":
    unittest.main()
