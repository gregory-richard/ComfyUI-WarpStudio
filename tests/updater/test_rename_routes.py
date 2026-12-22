from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from comfy_updater import path_identity
from comfy_updater.path_identity import path_key
from comfy_updater.config_store import ConfigStore
from unittest import mock

from comfy_updater.jobs import JobManager, JobRecord
from comfy_updater.rename_store import BaseCodeStore, DecisionStore, DryRunStore, RenameJournal, RenameLog
from comfy_updater.jobs import short_error as _short_error
from comfy_updater.naming_model_download import (
    NAMING_MODEL_FILENAME,
    NAMING_MODEL_URL,
    _existing_naming_model,
    download_naming_model,
)
from comfy_updater.rename_edits import (
    _decision_problem,
    _name_check_flags,
    _tag_problem,
    reassemble_rows,
    retag_rows,
    save_tag_decision,
    save_decision,
)
from comfy_updater.rename_run import (
    STALE_DRY_RUN_ERROR,
    RENAME_DRY_RUN_JOB,
    apply_followups,
    dry_run_rows_writer,
    rename_rows_payload,
    restore_last_dry_run,
    save_finished_dry_run,
    mark_dry_runs_stale,
    run_apply,
    update_check_job_paths,
    recovered_entries,
    rename_job_problem,
)
from comfy_updater.rename_status import (
    RENAME_REASON_NO_MODEL,
    RENAME_REASON_NO_TEXTGEN,
    naming_setup,
    rename_status,
)
from comfy_updater.routes_config import _drop_folder_changes, _normalize_config_payload
from comfy_updater.routes_files import reveal_response
from comfy_updater.routes_rename import (
    _base_code_problem,
    _normalize_apply_payload,
    _normalize_decision_payload,
)
from comfy_updater.show_in_folder import reveal_command


def _row(folder, old, new, *, model_id="1", version_id="10", file_key=None, parts=None, flags=None, status=None, **extra):
    parts = parts or {"creator": "maker", "title": "title", "version": "v1", "precision": "", "base": "sdxl"}
    row = {
        "key": path_key(str(Path(folder) / (old + ".safetensors"))),
        "modelId": model_id,
        "versionId": version_id,
        "fileKey": file_key or f"file:{version_id}",
        "modelPath": str(Path(folder) / (old + ".safetensors")),
        "folder": str(folder),
        "oldStem": old,
        "newStem": new,
        "parts": dict(parts),
        "changed": [],
        "flags": list(flags or []),
        "status": status or ("unchanged" if old == new else "change"),
        "reason": "",
        "selected": True,
        "baseModel": "SDXL 1.0",
        "liveTitle": "Title",
    }
    row.update(extra)
    return row


class RenameRouteHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.folder = self.root / "loras"
        self.folder.mkdir()
        self.decisions = DecisionStore(self.data_dir)
        self.base_codes = BaseCodeStore(self.data_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # --- status ---------------------------------------------------------

    def test_status_without_generate_text(self) -> None:
        status = rename_status({"namingModel": "q.safetensors"}, False, ["q.safetensors"], RenameJournal(self.data_dir))
        self.assertFalse(status["available"])
        self.assertEqual(
            "This ComfyUI has no Generate Text node. Update ComfyUI to use the renamer.", status["reason"]
        )
        self.assertEqual(RENAME_REASON_NO_TEXTGEN, status["reason"])

    def test_status_without_naming_model(self) -> None:
        status = rename_status({"namingModel": ""}, True, ["q.safetensors"], RenameJournal(self.data_dir))
        self.assertFalse(status["available"])
        self.assertEqual("Choose a naming model in the settings, or download one.", status["reason"])
        self.assertEqual(RENAME_REASON_NO_MODEL, status["reason"])
        self.assertEqual(["q.safetensors"], status["namingModels"])

    def test_a_learned_short_code_still_flags_a_version_named_for_it(self) -> None:
        from comfy_updater.naming_scheme import NameParts
        self.base_codes.learn("ZImageTurbo", "zit")
        row = {"baseModel": "ZImageTurbo"}
        parts = NameParts(creator="maker", title="glow", version="v1 zit", precision="", base="z-image-turbo")
        self.assertIn("base-word:zit", _name_check_flags(row, parts, self.base_codes))

    def test_status_with_a_missing_naming_model(self) -> None:
        status = rename_status({"namingModel": "llm\\gone.safetensors"}, True, ["q.safetensors"], RenameJournal(self.data_dir))
        self.assertFalse(status["available"])
        self.assertEqual("The naming model llm\\gone.safetensors is not in your text encoder folders, or its file can't write text.", status["reason"])

    def test_a_local_ai_needs_no_generate_text_and_no_text_encoder(self) -> None:
        journal = RenameJournal(self.data_dir)
        server = {"namingModel": "@server", "namingServerUrl": "http://127.0.0.1:11434/v1"}
        self.assertEqual((True, ""), tuple(rename_status(server, False, [], journal)[k] for k in ("available", "reason")))
        server["namingServerUrl"] = "http://example.com/v1"
        self.assertIn("must be on this PC", rename_status(server, True, [], journal)["reason"])
        llama = rename_status({"namingModel": "@llama.cpp"}, True, ["q.safetensors"], journal)
        self.assertFalse(llama["available"])
        self.assertIn("llama-server", llama["reason"])

    def test_the_setup_of_a_local_ai_keeps_answers_apart_by_model(self) -> None:
        config = {"namingModel": "@server", "namingServerModel": "qwen4"}
        status, make, name = naming_setup(config, RenameJournal(self.data_dir))
        self.assertEqual((True, "@server:qwen4"), (status["available"], name))
        self.assertEqual(("qwen4", ""), (make(None).clip_name, make(None).problem))
        # A server that isn't there says so when it is asked, not before.
        config = {"namingModel": "@server", "namingServerUrl": "http://127.0.0.1:9/v1"}
        _status, make, _name = naming_setup(config, RenameJournal(self.data_dir))
        self.assertIn("can't be reached", make(None).problem)
        self.assertEqual((None, ""), naming_setup({"namingModel": ""}, RenameJournal(self.data_dir))[1:])

    def test_another_device_cannot_change_the_program_or_where_questions_go(self) -> None:
        stored = ConfigStore(self.data_dir / "config").get()
        here = {"namingServerUrl": "http://127.0.0.1:22/v1", "llamaServerPath": "C:/x/llama-server.exe", "llamaModelPath": "C:/x/q.gguf"}
        incoming = _normalize_config_payload({**here, "namingServerModel": "qwen4", "namingModel": "@server"})
        self.assertEqual(3, len(_drop_folder_changes(incoming, stored)))
        self.assertEqual({"namingServerModel": "qwen4", "namingModel": "@server"}, incoming)
        # Its settings page sends them all, unchanged: no complaint.
        self.assertEqual([], _drop_folder_changes(_normalize_config_payload(stored), stored))
        saved = ConfigStore(self.data_dir / "config").update(_normalize_config_payload(here))
        self.assertEqual(here, {key: saved[key] for key in here})

    def test_status_available_with_journal_and_base_codes(self) -> None:
        journal = RenameJournal(self.data_dir)
        journal.begin([{"kind": "rename", "from": "a", "to": "b", "entry": "a"}, {"kind": "rename", "from": "c", "to": "d", "entry": "c"}])
        journal.mark_done_many([0])
        self.base_codes.override("SDXL 1.0", "sdxl")
        status = rename_status(
            {"namingModel": "llm\\q.safetensors"}, True, ["llm\\q.safetensors"], journal, base_codes=self.base_codes
        )
        self.assertTrue(status["available"])
        self.assertEqual("", status["reason"])
        self.assertEqual("llm\\q.safetensors", status["namingModel"])
        self.assertEqual({"pending": True, "steps": 1}, status["journal"])
        self.assertEqual({"SDXL 1.0": "sdxl"}, status["baseCodes"])

    def test_status_tells_the_panel_whether_file_names_are_case_sensitive(self) -> None:
        for case_sensitive in (True, False):
            with mock.patch.object(path_identity, "CASE_SENSITIVE", case_sensitive):
                status = rename_status({}, True, [], RenameJournal(self.data_dir))
            self.assertIs(case_sensitive, status["caseSensitive"])

    def test_status_matches_the_model_regardless_of_slash_and_case(self) -> None:
        status = rename_status({"namingModel": "LLM/Q.safetensors"}, True, ["llm\\q.safetensors"], RenameJournal(self.data_dir))
        self.assertTrue(status["available"])
        self.assertEqual({"pending": False, "steps": 0}, status["journal"])

    # --- payloads -------------------------------------------------------

    def test_normalize_decision_payload(self) -> None:
        payload = _normalize_decision_payload(
            {
                "jobId": "job",
                "modelId": "1",
                "versionId": 10,
                "fileKey": "file:5",
                "title": " New Title ",
                "creator": None,
                "version": "",
                "keep": False,
                "askAgain": "yes",
                "evil": "x",
            }
        )
        self.assertEqual(
            {"jobId": "job", "modelId": "1", "fileKey": "file:5", "title": " New Title ", "version": "", "keep": False},
            payload,
        )

    def test_normalize_decision_payload_drops_empty_ids(self) -> None:
        self.assertEqual({"askAgain": True}, _normalize_decision_payload({"modelId": " ", "jobId": 3, "askAgain": True}))

    def test_normalize_apply_payload_dedupes(self) -> None:
        payload = _normalize_apply_payload(
            {"jobId": "job", "keys": ["a", "b", "a", 3, ""], "removeDuplicates": ["d", "d"], "other": 1}
        )
        self.assertEqual({"jobId": "job", "keys": ["a", "b"], "removeDuplicates": ["d"], "delete": []}, payload)
        self.assertEqual(
            {"jobId": "", "keys": [], "removeDuplicates": [], "delete": []}, _normalize_apply_payload({"keys": "a"})
        )
        self.assertEqual(["x"], _normalize_apply_payload({"delete": ["x", "x"]})["delete"])

    def test_config_payload_takes_naming_model(self) -> None:
        self.assertEqual({"namingModel": "llm\\q.safetensors"}, _normalize_config_payload({"namingModel": "llm\\q.safetensors"}))
        self.assertEqual({"namingModel": ""}, _normalize_config_payload({"namingModel": 5}))

    def test_config_default_naming_model(self) -> None:
        store = ConfigStore(self.data_dir)
        self.assertEqual("", store.get()["namingModel"])
        self.assertEqual("q.safetensors", store.update({"namingModel": "q.safetensors"})["namingModel"])
        self.assertEqual("", store.update({"namingModel": ["x"]})["namingModel"])
        self.assertEqual("", ConfigStore(self.root / "other").get_public()["namingModel"])

    def test_short_error(self) -> None:
        self.assertEqual("short", _short_error("short"))
        long = "x" * 1000
        self.assertLessEqual(len(_short_error(long)), 300)
        self.assertTrue(_short_error(long).endswith("…"))

    # --- reassembling ---------------------------------------------------

    def test_title_decision_applies_to_every_row_and_recomputes_collision(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)", version_id="10")
        b = _row(
            self.folder,
            "old b",
            "maker - title - v2 (sdxl)",
            version_id="11",
            parts={"creator": "maker", "title": "title", "version": "v2", "precision": "", "base": "sdxl"},
        )
        other = _row(
            self.folder,
            "old c",
            "maker - better - v1 (sdxl)",
            model_id="2",
            version_id="20",
            parts={"creator": "maker", "title": "better", "version": "v1", "precision": "", "base": "sdxl"},
        )
        rows = [a, b, other]
        self.decisions.set_model("1", title="Better")
        listing = {path_key(str(self.folder)): {"old a", "old b", "old c"}}
        result = reassemble_rows(rows, self.decisions, self.base_codes, listing, model_id="1")
        # The other model's row changed too (collision), so it comes back with the model's rows.
        self.assertEqual([a, b, other], result)
        self.assertEqual("maker - better - v1 (sdxl)", a["newStem"])
        self.assertEqual("maker - better - v2 (sdxl)", b["newStem"])
        self.assertEqual("better", a["parts"]["title"])
        self.assertIn("title", a["changed"])
        # a now collides with the other model's row; both are flagged and deselected.
        self.assertIn("collision", a["flags"])
        self.assertIn("collision", other["flags"])
        self.assertFalse(a["selected"])
        self.assertFalse(other["selected"])
        self.assertNotIn("collision", b["flags"])
        # The title is now the other model's too.
        self.assertEqual(["title-clash"], b["flags"])
        self.assertFalse(b["selected"])

        # A version decision moves a away again: the collision goes on both rows.
        self.decisions.set_version("10", "v3")
        self.assertEqual([a, b, other], reassemble_rows(rows, self.decisions, self.base_codes, listing, model_id="1"))
        self.assertEqual("maker - better - v3 (sdxl)", a["newStem"])
        self.assertNotIn("collision", a["flags"])
        self.assertNotIn("collision", other["flags"])
        # Same title, different versions: the names differ, so no title clash either.
        self.assertEqual([], a["flags"])
        self.assertTrue(a["selected"])
        # Nothing changed for the other row this time: only the model's rows come back.
        self.decisions.set_version("10", "v4")
        self.assertEqual([a, b], reassemble_rows(rows, self.decisions, self.base_codes, listing, model_id="1"))

    def test_a_recheck_never_moves_a_model_root(self) -> None:
        zit, anima = self.root / "zit", self.root / "anima"
        parts = {"creator": "maker", "title": "t", "version": "", "precision": "", "base": "z-image-turbo"}
        rows = [
            _row(zit, f"maker - t{n} (zit)", f"maker - t{n} (z-image-turbo)", model_id="2", version_id=f"2{n}",
                 parts=dict(parts, title=f"t{n}"))
            for n in range(5)
        ]
        rows += [
            _row(anima, f"maker - a{n} (anima)", f"maker - a{n} (anima)", model_id="3", version_id=f"3{n}",
                 parts=dict(parts, title=f"a{n}", base="anima"))
            for n in range(3)
        ]
        # Each tag folder a model root of its own: z-image-turbo beside zit is outside them all.
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="9", roots=[zit, anima])
        self.assertFalse(any(row.get("newFolder") for row in rows))
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="9", roots=[self.root])
        self.assertEqual({str(self.root / "z-image-turbo")}, {row.get("newFolder") for row in rows[:5]})

    def test_a_recheck_finishes_a_re_sort_by_the_learned_code(self) -> None:
        # A re-sort applied but for one file never named "(zit)", left in zit: zit is no home any more.
        zit, done, anima = self.root / "zit", self.root / "z-image-turbo", self.root / "anima"
        self.base_codes.learn("ZImageTurbo", "zit")

        def parts(title, base):
            return {"creator": "maker", "title": title, "version": "", "precision": "", "base": base}

        rows = [
            _row(done, f"maker - t{n} (z-image-turbo)", f"maker - t{n} (z-image-turbo)", model_id=f"z{n}",
                 version_id=f"z{n}v", parts=parts(f"t{n}", "z-image-turbo"), baseModel="ZImageTurbo")
            for n in range(5)
        ]
        rows += [
            _row(anima, f"maker - a{n} (anima)", f"maker - a{n} (anima)", model_id=f"a{n}", version_id=f"a{n}v",
                 parts=parts(f"a{n}", "anima"), baseModel="Anima")
            for n in range(3)
        ]
        left = _row(zit, "some download", "maker - left (z-image-turbo)", model_id="l", version_id="lv",
                    parts=parts("left", "z-image-turbo"), baseModel="ZImageTurbo")
        rows.append(left)
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="a1", roots=[self.root])
        self.assertEqual(str(done), left["newFolder"])

    def test_keeping_a_file_in_a_moving_folder_can_be_undone(self) -> None:
        zit, anima = self.root / "zit", self.root / "anima"
        moved = str(self.root / "z-image-turbo")

        def parts(title, base):
            return {"creator": "maker", "title": title, "version": "", "precision": "", "base": base}

        rows = [
            _row(zit, f"maker - t{n} (zit)", f"maker - t{n} (z-image-turbo)", model_id=f"z{n}", version_id=f"z{n}v",
                 file_key=f"file:z{n}", parts=parts(f"t{n}", "z-image-turbo"), baseModel="ZImageTurbo")
            for n in range(5)
        ]
        rows += [
            _row(anima, f"maker - a{n} (anima)", f"maker - a{n} (anima)", model_id=f"a{n}", version_id=f"a{n}v",
                 file_key=f"file:a{n}", parts=parts(f"a{n}", "anima"), baseModel="Anima")
            for n in range(3)
        ]
        target = rows[0]
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="z1")
        self.assertEqual(moved, target["newFolder"])

        # Kept: it goes along with its folder under the name it has.
        self.decisions.set_file(target["fileKey"], keep=True)
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="z0")
        self.assertEqual(("change", "kept-by-you", "maker - t0 (zit)", moved),
                         (target["status"], target["reason"], target["newStem"], target["newFolder"]))

        # Kept no more: renamed again, as before it was kept.
        self.decisions.set_file(target["fileKey"], keep=False)
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="z0")
        self.assertEqual(("change", "", "maker - t0 (z-image-turbo)", moved),
                         (target["status"], target["reason"], target["newStem"], target["newFolder"]))
        self.assertNotIn("beforeMove", target)
        self.assertNotIn("beforeKeep", target)

    def test_a_file_going_along_with_its_folder_gets_no_title_clash(self) -> None:
        zit, anima = self.root / "zit", self.root / "anima"

        def parts(title, base):
            return {"creator": "maker", "title": title, "version": "", "precision": "", "base": base}

        rows = [
            _row(zit, f"maker - t{n} (zit)", f"maker - t{n} (z-image-turbo)", model_id=f"z{n}", version_id=f"z{n}v",
                 file_key=f"file:z{n}", parts=parts(f"t{n}", "z-image-turbo"), baseModel="ZImageTurbo")
            for n in range(5)
        ]
        rows += [
            _row(anima, f"maker - a{n} (anima)", f"maker - a{n} (anima)", model_id=f"a{n}", version_id=f"a{n}v",
                 file_key=f"file:a{n}", parts=parts(f"a{n}", "anima"), baseModel="Anima")
            for n in range(3)
        ]
        # Another model named like z0: z0's rows clash. z0's kept file only moves, under its own name.
        rows.append(_row(anima, "other - t0", "maker - t0 (z-image-turbo)", model_id="y", version_id="yv",
                         file_key="file:y", parts=parts("t0", "z-image-turbo"), baseModel="ZImageTurbo"))
        extra = _row(zit, "maker - extra (zit)", "maker - extra (zit)", model_id="z0", version_id="z0x",
                     file_key="file:z0x", parts=parts("extra", "zit"), status="kept", reason="type-mismatch",
                     selected=False)
        rows.append(extra)
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="a1")
        self.assertIn("title-clash", rows[0]["flags"])
        self.assertEqual(("change", str(self.root / "z-image-turbo"), [], True),
                         (extra["status"], extra["newFolder"], extra["flags"], extra["selected"]))

    def test_a_recheck_gives_clashing_versions_the_users_own_names(self) -> None:
        parts = {"creator": "maker", "title": "speed", "version": "v2.2", "precision": "", "base": "sdxl"}
        high = _row(self.folder, "maker - speed - 4steps - high (sdxl)", "maker - speed - v2.2 (sdxl)", version_id="10",
                    parts=parts, flags=["version-clash"], selected=False)
        low = _row(self.folder, "maker - speed - 4steps - low (sdxl)", "maker - speed - v2.2 (sdxl)", version_id="11",
                   parts=parts, flags=["version-clash"], selected=False)
        reassemble_rows([high, low], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - speed - 4steps high (sdxl)", high["newStem"])
        self.assertEqual("maker - speed - 4steps low (sdxl)", low["newStem"])
        self.assertEqual("file", high["nameSource"])
        self.assertTrue(high["selected"])

    def test_a_decided_title_keeps_the_clash_flagged(self) -> None:
        parts = {"creator": "maker", "title": "speed", "version": "v2.2", "precision": "", "base": "sdxl"}
        high = _row(self.folder, "maker - speed - 4steps - high (sdxl)", "maker - speed - v2.2 (sdxl)", version_id="10",
                    parts=parts, flags=["version-clash"])
        low = _row(self.folder, "maker - speed - 4steps - low (sdxl)", "maker - speed - v2.2 (sdxl)", version_id="11",
                   parts=parts, flags=["version-clash"])
        self.decisions.set_model("1", title="Speed")
        reassemble_rows([high, low], self.decisions, self.base_codes, {}, model_id="1")
        self.assertIn("version-clash", high["flags"])
        self.assertNotIn("nameSource", high)

    def test_a_moving_row_stays_a_change_and_keep_cancels_the_move(self) -> None:
        # A library kept per base: "sdxl" files in the sdxl folder, "pony" files in the pony folder,
        # and one sdxl file filed under pony.
        target = self.root / "sdxl"
        pony = self.root / "pony"
        library = [
            _row(target, f"maker - home {n} - v1 (sdxl)", f"maker - home {n} - v1 (sdxl)", model_id=f"s{n}",
                 parts={"creator": "maker", "title": f"home {n}", "version": "v1", "precision": "", "base": "sdxl"})
            for n in range(3)
        ] + [
            _row(pony, f"maker - pony {n} - v1 (pony)", f"maker - pony {n} - v1 (pony)", model_id=f"p{n}",
                 parts={"creator": "maker", "title": f"pony {n}", "version": "v1", "precision": "", "base": "pony"})
            for n in range(3)
        ]
        moving = _row(pony, "maker - title - v1 (sdxl)", "maker - title - v1 (sdxl)")
        rows = library + [moving]
        listing = {path_key(str(pony)): {"maker - title - v1 (sdxl)"}, path_key(str(target)): set()}
        reassemble_rows(rows, self.decisions, self.base_codes, listing, model_id="1")
        # The name stays, the folder changes: still something to apply.
        self.assertEqual("change", moving["status"])
        self.assertIn("folder", moving["changed"])
        self.assertEqual(str(target), moving["newFolder"])
        # Keeping the current name keeps the file where it is too; undoing it brings the move back.
        self.decisions.set_file(moving["fileKey"], keep=True)
        reassemble_rows(rows, self.decisions, self.base_codes, listing, model_id="1")
        self.assertEqual("kept", moving["status"])
        self.assertNotIn("newFolder", moving)
        self.decisions.set_file(moving["fileKey"], keep=False)
        reassemble_rows(rows, self.decisions, self.base_codes, listing, model_id="1")
        self.assertEqual("change", moving["status"])
        self.assertEqual(str(target), moving["newFolder"])

    def test_rows_of_other_folders_are_not_returned(self) -> None:
        elsewhere = self.root / "other"
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        far = _row(elsewhere, "old z", "maker - other - v1 (sdxl)", model_id="2", flags=["collision"], selected=False,
                   parts={"creator": "maker", "title": "other", "version": "v1", "precision": "", "base": "sdxl"})
        self.decisions.set_model("1", title="Better")
        self.assertEqual([a], reassemble_rows([a, far], self.decisions, self.base_codes, {}, model_id="1"))
        self.assertEqual(["collision"], far["flags"])

    # --- title and version clashes ----------------------------------------

    def towel_rows(self):
        elsewhere = self.root / "ill"
        towel = _row(self.folder, "old towel", "bolt - towel - v1 (sdxl)", model_id="1", version_id="10",
                     flags=["title-clash"], selected=False, liveTitle="Towel", uploader="bolt",
                     parts={"creator": "bolt", "title": "towel", "version": "v1", "precision": "", "base": "sdxl"})
        towel2 = _row(elsewhere, "old towel 2", "bolt - towel - v1 (sdxl)", model_id="2", version_id="20",
                      flags=["title-clash"], selected=False, liveTitle="Towel 2", uploader="bolt",
                      parts={"creator": "bolt", "title": "towel", "version": "v1", "precision": "", "base": "sdxl"})
        return towel, towel2

    def test_a_version_named_for_another_base_takes_that_base_on_a_recheck(self) -> None:
        self.base_codes.override("Krea 2", "krea2")
        self.base_codes.override("Flux.1 D", "flux1d")
        row = _row(self.folder, "maker - swim - v1 (krea2)", "maker - swim - v1 (flux1d)", baseModel="Flux.1 D",
                   flags=["base-conflict:krea2"], selected=False,
                   parts={"creator": "maker", "title": "swim", "version": "v1", "precision": "", "base": "flux1d"})
        reassemble_rows([row], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - swim - v1 (krea2)", row["newStem"])
        self.assertEqual("Krea 2", row["baseModel"])
        self.assertEqual("version-name", row["baseFrom"])
        self.assertEqual([], row["flags"])

    def test_a_base_code_windows_would_cut_short_is_refused(self) -> None:
        # A code is a tag folder's name: "..." would be the model root, "x." the folder "x".
        for code in ("...", ".", "x.", "zit.", "zit "):
            self.assertIn("folder name", _base_code_problem(code), code)
        for code in ("zit", "flux.2-klein-9b", "sd-3.5-large"):
            self.assertEqual("", _base_code_problem(code), code)

    def test_a_learned_short_code_names_the_base_of_a_conflict_on_a_recheck(self) -> None:
        self.base_codes.learn("ZImageTurbo", "zit")
        self.base_codes.meet(["ZImageBase"])
        row = _row(self.folder, "maker - swim - v1 (zit)", "maker - swim - v1 (z-image-base)", baseModel="ZImageBase",
                   flags=["base-conflict:zit"], selected=False,
                   parts={"creator": "maker", "title": "swim", "version": "v1", "precision": "", "base": "z-image-base"})
        reassemble_rows([row], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - swim - v1 (z-image-turbo)", row["newStem"])
        self.assertEqual(("ZImageTurbo", "version-name"), (row["baseModel"], row["baseFrom"]))
        self.assertEqual([], row["flags"])

    def test_two_models_of_one_title_with_different_versions_do_not_clash(self) -> None:
        towel, towel2 = self.towel_rows()
        towel2["parts"]["version"] = "v4"
        towel2["newStem"] = "bolt - towel - v4 (sdxl)"
        reassemble_rows([towel, towel2], self.decisions, self.base_codes, {}, model_id="2")
        self.assertNotIn("title-clash", towel["flags"])
        self.assertNotIn("title-clash", towel2["flags"])

    def test_a_checkpoint_and_a_lora_of_one_title_do_not_clash(self) -> None:
        towel, towel2 = self.towel_rows()
        towel["modelType"], towel2["modelType"] = "checkpoint", "lora"
        reassemble_rows([towel, towel2], self.decisions, self.base_codes, {}, model_id="2")
        self.assertEqual([], towel["flags"])
        self.assertEqual([], towel2["flags"])

    def test_title_edit_that_ends_a_title_clash_clears_it_on_both_models(self) -> None:
        towel, towel2 = self.towel_rows()
        rows = [towel, towel2]
        self.decisions.set_model("2", title="towel 2")
        result = reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="2")
        # The other model's row is in another folder, but its flags changed: it comes back too.
        self.assertEqual([towel, towel2], result)
        self.assertEqual([], towel["flags"])
        self.assertTrue(towel["selected"])
        self.assertEqual([], towel2["flags"])
        self.assertEqual("bolt - towel 2 - v1 (sdxl)", towel2["newStem"])
        # The uploader and live title stay on the rows.
        self.assertEqual("bolt", towel2["uploader"])
        self.assertEqual("Towel 2", towel2["liveTitle"])

    def test_title_edit_that_makes_a_title_clash_flags_both_models(self) -> None:
        towel, towel2 = self.towel_rows()
        towel2["parts"]["title"] = "towel 2"
        towel2["newStem"] = "bolt - towel 2 - v1 (sdxl)"
        towel["flags"], towel2["flags"] = [], []
        self.decisions.set_model("2", title="towel")
        reassemble_rows([towel, towel2], self.decisions, self.base_codes, {}, model_id="2")
        self.assertEqual(["title-clash"], towel["flags"])
        self.assertFalse(towel["selected"])
        self.assertEqual(["title-clash"], towel2["flags"])
        # Both titles the user's own: their choice, no clash.
        self.decisions.set_model("1", title="towel")
        reassemble_rows([towel, towel2], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual([], towel["flags"])
        self.assertEqual([], towel2["flags"])

    def test_same_title_under_different_bases_is_no_title_clash(self) -> None:
        towel, towel2 = self.towel_rows()
        towel2["parts"]["base"] = "ill"
        towel2["newStem"] = "bolt - towel - v1 (ill)"
        towel2["baseModel"] = "Illustrious"
        reassemble_rows([towel, towel2], self.decisions, self.base_codes, {}, model_id="2")
        self.assertEqual([], towel["flags"])
        self.assertTrue(towel["selected"])
        self.assertEqual([], towel2["flags"])

    def test_version_edit_that_ends_a_version_clash_clears_it(self) -> None:
        high = _row(self.folder, "hl high", "maker - title - v1 (sdxl)", version_id="10", flags=["version-clash"])
        low = _row(self.root / "low", "hl low", "maker - title - v1 (sdxl)", version_id="11", flags=["version-clash"],
                   file_key="file:11")
        self.decisions.set_version("11", "v1 low")
        reassemble_rows([high, low], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual([], high["flags"])
        self.assertTrue(high["selected"])
        self.assertEqual([], low["flags"])
        self.decisions.set_version("11", "v1")
        reassemble_rows([high, low], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(["version-clash"], high["flags"])
        self.assertEqual(["version-clash"], low["flags"])
        self.assertFalse(low["selected"])

    def test_decided_creator_drops_maker_unknown(self) -> None:
        a = _row(self.folder, "glowbase-4b", "siteofficial - glowbase - 4b (sdxl)",
                 flags=["official-file", "maker-unknown"], selected=False)
        self.decisions.set_model("1", creator="quillworks")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual([], a["flags"])

    # --- whether a dry run may be edited or applied ---------------------

    def test_rename_job_problem(self) -> None:
        dry = JobRecord(id="dry", type="rename-dry-run", status="completed")
        apply_job = JobRecord(id="apply", type="rename-apply", status="running")
        self.assertIsNone(rename_job_problem(dry, active_job=None, applied=set()))
        self.assertEqual(404, rename_job_problem(None, active_job=None, applied=set())[0])
        self.assertEqual(404, rename_job_problem(apply_job, active_job=None, applied=set())[0])
        self.assertEqual((409, STALE_DRY_RUN_ERROR), rename_job_problem(dry, active_job=None, applied={"dry"}))
        self.assertEqual("Run a new dry run.", STALE_DRY_RUN_ERROR.split(". ", 1)[1])
        self.assertEqual((409, "Wait for the dry run to finish."), rename_job_problem(dry, active_job=dry, applied=set()))
        self.assertEqual((409, "A job is already running."), rename_job_problem(dry, active_job=apply_job, applied=set()))
        # A consumed dry run stays refused after its apply finished.
        self.assertEqual(409, rename_job_problem(dry, active_job=apply_job, applied={"dry"})[0])

    def test_decision_ids_must_belong_to_the_model(self) -> None:
        rows = [_row(self.folder, "old a", "x - y (sdxl)", version_id="10", file_key="file:7")]
        self.assertEqual("", _decision_problem({"fileKey": "file:7", "keep": True}, rows))
        self.assertEqual("", _decision_problem({"versionId": "10", "version": "v2"}, rows))
        self.assertEqual("", _decision_problem({"title": "t"}, rows))
        self.assertIn("fileKey", _decision_problem({"fileKey": "file:99", "keep": True}, rows))
        self.assertIn("versionId", _decision_problem({"versionId": "99", "version": "v2"}, rows))
        self.assertTrue(_decision_problem({"version": "v2"}, rows))
        self.assertTrue(_decision_problem({"keep": True}, rows))
        self.assertEqual("", _decision_problem({"askAgain": True, "fileKey": "file:99"}, rows))

    def test_existing_naming_model_anywhere_in_the_folders(self) -> None:
        self.assertEqual(
            r"llm\Qwen3.5_9B_int8_convrot.safetensors",
            _existing_naming_model(["gemma.safetensors", r"llm\Qwen3.5_9B_int8_convrot.safetensors"]),
        )
        self.assertEqual(NAMING_MODEL_FILENAME, _existing_naming_model([NAMING_MODEL_FILENAME]))
        self.assertEqual("", _existing_naming_model(["qwen3.5_9b_int8_convrot.safetensors.bak", "x.safetensors"]))

    def test_config_updates_from_two_threads_keep_both(self) -> None:
        store = ConfigStore(self.data_dir)

        def save(key, values):
            for value in values:
                store.update({key: value})

        threads = [
            threading.Thread(target=save, args=("namingModel", [f"m{i}" for i in range(40)])),
            threading.Thread(target=save, args=("requestDelayMs", list(range(40)))),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual("m39", store.get()["namingModel"])
        self.assertEqual(39, store.get()["requestDelayMs"])

    def test_exists_flag_for_a_file_outside_the_rename_set(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        self.decisions.set_model("1", title="taken")
        listing = {path_key(str(self.folder)): {"old a", "maker - taken - v1 (sdxl)"}}
        reassemble_rows([a], self.decisions, self.base_codes, listing, model_id="1")
        self.assertIn("exists", a["flags"])
        self.assertFalse(a["selected"])

    def test_unchanged_after_a_decision(self) -> None:
        a = _row(self.folder, "maker - title - v1 (sdxl)", "maker - title - v2 (sdxl)", flags=["invented:v2"],
                 parts={"creator": "maker", "title": "title", "version": "v2", "precision": "", "base": "sdxl"})
        self.decisions.set_version("10", "V1")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("unchanged", a["status"])
        self.assertEqual([], a["flags"])
        self.assertFalse(a["selected"])

    def test_decided_parts_drop_their_ai_flags(self) -> None:
        a = _row(
            self.folder,
            "old a",
            "someone - fancy title - v4 (sdxl)",
            flags=["maker-from-description", "maker-not-in-description", "invented:fancy", "invented:v4", "official-file"],
            parts={"creator": "someone", "title": "fancy title", "version": "v4", "precision": "", "base": "sdxl"},
        )
        self.decisions.set_model("1", title="Title", creator="maker")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        # The version is still the AI's, so its invented word stays.
        self.assertEqual(["invented:v4"], a["flags"])
        self.assertEqual("maker - title - v4 (sdxl)", a["newStem"])

    def test_bad_decision_is_flagged(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        self.decisions.set_model("1", title="a - b")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertIn("separator:title", a["flags"])
        self.assertFalse(a["selected"])

    def test_editing_a_base_word_out_makes_the_row_selectable(self) -> None:
        a = _row(self.folder, "old a", "maker - glow sdxl - v1.0 (sdxl)", flags=["base-word:sdxl", "version-format:v1.0"],
                 parts={"creator": "maker", "title": "glow sdxl", "version": "v1.0", "precision": "", "base": "sdxl"},
                 selected=False)
        self.decisions.set_model("1", title="Glow")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(["version-format:v1.0"], a["flags"])
        self.assertFalse(a["selected"])
        self.decisions.set_version("10", "v1")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - glow - v1 (sdxl)", a["newStem"])
        self.assertEqual([], a["flags"])
        self.assertTrue(a["selected"])

    def test_words_the_user_types_get_no_wording_hint(self) -> None:
        a = _row(self.folder, "old a", "maker - glow - v2 (sdxl)",
                 parts={"creator": "maker", "title": "glow", "version": "v2", "precision": "", "base": "sdxl"})
        self.base_codes.override("Krea 2", "krea2")
        self.decisions.set_model("1", title="Glow XL")
        self.decisions.set_version("10", "v2 krea2")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - glow xl - v2 krea2 (sdxl)", a["newStem"])
        self.assertEqual([], a["flags"])
        self.assertTrue(a["selected"])

    def test_the_naming_models_version_is_still_checked_after_a_title_edit(self) -> None:
        a = _row(self.folder, "old a", "maker - glow - v2 krea2 (sdxl)",
                 parts={"creator": "maker", "title": "glow", "version": "v2 krea2", "precision": "", "base": "sdxl"})
        self.base_codes.override("Krea 2", "krea2")
        self.decisions.set_model("1", title="Glow XL")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        # "xl" in the typed title is the user's; "krea2" in the naming model's version is not.
        self.assertEqual(["base-word:krea2"], a["flags"])
        self.assertFalse(a["selected"])

    def test_base_word_vocabulary_includes_the_models_other_bases(self) -> None:
        a = _row(self.folder, "old a", "maker - glow - v2 glimmer (sdxl)", modelBaseModels=["SDXL 1.0", "Glimmer 3"],
                 parts={"creator": "maker", "title": "glow", "version": "v2 glimmer", "precision": "", "base": "sdxl"})
        self.decisions.set_model("1", title="glow")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(["base-word:glimmer"], a["flags"])

    def test_creator_from_file_name_stays_until_the_creator_is_decided(self) -> None:
        a = _row(self.folder, "maker - old - v1 (sdxl)", "maker - title - v1 (sdxl)", flags=["creator-from-file-name"],
                 selected=False)
        self.decisions.set_model("1", title="Title")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(["creator-from-file-name"], a["flags"])
        self.assertTrue(a["selected"])  # information only: stays ticked
        self.decisions.set_model("1", title="Title", creator="maker")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual([], a["flags"])
        self.assertTrue(a["selected"])

    def test_base_code_from_the_table_replaces_a_new_code(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxlx)", flags=["new-base-code"],
                 parts={"creator": "maker", "title": "title", "version": "v1", "precision": "", "base": "sdxlx"})
        self.base_codes.override("SDXL 1.0", "sdxl")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - title - v1 (sdxl)", a["newStem"])
        self.assertEqual([], a["flags"])

    def test_per_file_version_decision_wins(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)", file_key="file:7")
        self.decisions.set_version("10", "v9")
        self.decisions.set_file("file:7", version="v1 identity")
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual("maker - title - v1 identity (sdxl)", a["newStem"])

    def test_keep_and_unkeep(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)", file_key="file:7")
        self.decisions.set_file("file:7", keep=True)
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(("kept", "kept-by-you"), (a["status"], a["reason"]))
        self.assertEqual("old a", a["newStem"])
        self.assertFalse(a["selected"])
        self.decisions.set_file("file:7", keep=False)
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(("change", ""), (a["status"], a["reason"]))
        self.assertEqual("maker - title - v1 (sdxl)", a["newStem"])
        self.assertTrue(a["selected"])

    def test_unkeep_of_a_row_kept_before_the_run(self) -> None:
        a = _row(self.folder, "old a", "old a", status="kept", reason="kept-by-you", selected=False,
                 parts={"creator": "old a", "title": "", "version": "", "precision": "", "base": ""})
        reassemble_rows([a], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(("kept", "dry-run-again"), (a["status"], a["reason"]))
        self.assertFalse(a["selected"])

    def test_an_edit_keeps_the_new_tag_of_a_file_that_keeps_its_own_name(self) -> None:
        # An earlier apply moved it along with its folder but left the old code in its name.
        stem = "me - k (krea2)"
        stuck = _row(self.root / "krea-2", stem, stem, model_id="", version_id="", file_key="path:k", status="kept",
                     reason="not-on-civitai", selected=False,
                     parts={"creator": "me", "title": "k", "version": "", "precision": "", "base": "krea2"})
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        self.base_codes.learn("Krea 2", "krea2")
        self.decisions.set_model("1", title="Better")
        reassemble_rows([a, stuck], self.decisions, self.base_codes, {}, model_id="1")
        self.assertEqual(("change", "me - k (krea-2)"), (stuck["status"], stuck["newStem"]))
        self.assertTrue(stuck["selected"])

    def test_other_statuses_are_left_alone(self) -> None:
        dup = _row(self.folder, "old d", "old d", status="duplicate", reason="duplicate", selected=False)
        before = dict(dup)
        self.decisions.set_model("1", title="Other")
        self.assertEqual([dup], reassemble_rows([dup], self.decisions, self.base_codes, {}, model_id="1"))
        self.assertEqual(before, dup)

    # --- after apply ----------------------------------------------------

    def test_apply_followups(self) -> None:
        old_info = self.folder / "old a.civitai.info"
        new_info = self.folder / "maker - title - v1 (sdxl).civitai.info"
        new_info.write_text(json.dumps({"id": 10, "model": {"name": "Old"}}), encoding="utf-8")
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)", flags=["new-base-code"])
        b = _row(self.folder, "old b", "maker - title - v1 b (sdxl)", version_id="11", file_key="file:8",
                 parts={"creator": "maker", "title": "title", "version": "v1 b", "precision": "", "base": "sdxl"})
        c = _row(self.folder, "old c", "maker - title - v1 c (sdxl)", version_id="11", file_key="file:9",
                 parts={"creator": "maker", "title": "title", "version": "v1 c", "precision": "", "base": "sdxl"})
        skipped = _row(self.folder, "old s", "x - y (sdxl)", model_id="3", version_id="30")
        dup = _row(self.folder, "old d", "old d", status="duplicate", survivorKey=a["key"])
        last_check = {"items": [{"modelPath": a["modelPath"]}, {"modelPath": str(self.folder / "old d.safetensors")}]}
        (self.data_dir / "last_check.json").write_text(json.dumps(last_check), encoding="utf-8")
        steps = [
            {"kind": "trash", "from": str(self.folder / "old d.safetensors"), "to": a["modelPath"], "entry": dup["key"]},
            {"kind": "rename", "from": a["modelPath"], "to": str(self.folder / (a["newStem"] + ".safetensors")), "entry": a["key"]},
            {"kind": "rename", "from": str(old_info), "to": str(new_info), "entry": a["key"]},
            {"kind": "rename", "from": b["modelPath"], "to": str(self.folder / (b["newStem"] + ".safetensors")), "entry": b["key"]},
            {"kind": "rename", "from": skipped["modelPath"], "to": "elsewhere", "entry": skipped["key"]},
        ]
        result = {"done": [dup["key"], a["key"], b["key"]], "skipped": [{"entry": skipped["key"], "path": "p", "reason": "r"}]}
        summary = apply_followups(
            [a, b, c, skipped, dup], steps, result, data_dir=self.data_dir, decisions=self.decisions, base_codes=self.base_codes
        )
        self.assertEqual({"renamed": 2, "removed": 1, "skipped": result["skipped"], "warnings": []}, summary)
        saved = json.loads((self.data_dir / "last_check.json").read_text(encoding="utf-8"))
        # The trash step's "to" (the survivor) is not a rename.
        self.assertEqual(
            [str(self.folder / (a["newStem"] + ".safetensors")), str(self.folder / "old d.safetensors")],
            [item["modelPath"] for item in saved["items"]],
        )
        self.assertEqual("Title", json.loads(new_info.read_text(encoding="utf-8"))["model"]["name"])
        self.assertEqual({"title": "title", "creator": "maker", "locked": True}, self.decisions.model("1"))
        self.assertEqual("v1", self.decisions.version("10"))
        # Version 11 has two files with different versions: remembered per file.
        self.assertIsNone(self.decisions.version("11"))
        self.assertEqual("v1 b", self.decisions.file("file:8").get("version"))
        self.assertEqual({}, self.decisions.file("file:9"))
        self.assertEqual({}, self.decisions.model("3"))
        self.assertEqual("sdxl", self.base_codes.code("SDXL 1.0"))

    def test_apply_followups_save_the_decisions_once(self) -> None:
        rows = [
            _row(self.folder, f"old {n}", f"maker - title {n} - v1 (sdxl)", model_id=str(n), version_id=f"{n}0",
                 parts={"creator": "maker", "title": f"title {n}", "version": "v1", "precision": "", "base": "sdxl"})
            for n in range(1, 6)
        ]
        written = []
        real_write = self.decisions._write
        self.decisions._write = lambda payload: (written.append(1), real_write(payload))
        self._applied(*rows)
        self.assertEqual(1, len(written))
        saved = DecisionStore(self.data_dir)
        self.assertEqual([f"title {n}" for n in range(1, 6)], [saved.model(str(n))["title"] for n in range(1, 6)])
        # A later edit is saved at once again.
        self.decisions.set_version("10", "v2")
        self.assertEqual("v2", DecisionStore(self.data_dir).version("10"))

    def test_apply_followups_report_decisions_that_could_not_be_saved(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        steps = [{"kind": "rename", "from": a["modelPath"], "to": str(self.folder / "x.safetensors"), "entry": a["key"]}]
        with mock.patch.object(self.decisions, "_write", side_effect=OSError("disk full")):
            summary = apply_followups([a], steps, {"done": [a["key"]], "skipped": []}, data_dir=self.data_dir,
                                      decisions=self.decisions, base_codes=self.base_codes)
        self.assertEqual(1, summary["renamed"])
        self.assertEqual(1, len(summary["warnings"]))
        self.assertIn("disk full", summary["warnings"][0])

    def _applied(self, *rows) -> None:
        steps = [
            {"kind": "rename", "from": row["modelPath"], "to": str(Path(row.get("newFolder") or row["folder"]) / (row["newStem"] + ".safetensors")), "entry": row["key"]}
            for row in rows
        ]
        apply_followups(list(rows), steps, {"done": [row["key"] for row in rows], "skipped": []}, data_dir=self.data_dir,
                        decisions=self.decisions, base_codes=self.base_codes)

    def _own_name(self, stem: str, version_id: str, **extra) -> dict:
        """A row that keeps its own file name and only goes along with its folder (``plan_moves``)."""
        parts = {"creator": "dawnreel", "title": "v2", "version": "", "precision": "", "base": "flux2k9b"}
        return _row(self.folder, stem, stem, model_id="7", version_id=version_id, file_key=f"file:{version_id}",
                    parts=parts, status="change", reason="release-gone", changed=["folder"],
                    newFolder=str(self.root / "flux.2-klein-9b"),
                    beforeMove={"status": "kept", "newStem": stem, "parts": dict(parts), "changed": [], "flags": [], "selected": False},
                    **extra)

    def test_the_lock_takes_no_name_from_a_file_that_keeps_its_own(self) -> None:
        # Its old releases are gone, so their files keep their names and only move.
        own = self._own_name("dawnreel - v2 (flux2k9b)", "20")
        named = _row(self.folder, "lumen_works - dawn reel - v3 int8 (krea2)", "lumen_works - dawn reel - v3 int8 (krea-2)",
                     model_id="7", version_id="30", file_key="file:30",
                     parts={"creator": "lumen_works", "title": "dawn reel", "version": "v3", "precision": "int8", "base": "krea-2"})
        self._applied(own, named)
        self.assertEqual({"title": "dawn reel", "creator": "lumen_works", "locked": True}, self.decisions.model("7"))
        self.assertEqual("v3", self.decisions.version("30"))
        self.assertIsNone(self.decisions.version("20"))
        self.assertEqual({}, self.decisions.file("file:20"))

    def test_no_lock_when_only_files_that_keep_their_own_names_moved(self) -> None:
        self._applied(self._own_name("dawnreel - v2 (flux2k9b)", "20"), self._own_name("dawnreel - v1 (zib)", "21"))
        self.assertEqual({}, self.decisions.model("7"))
        self.assertIsNone(self.decisions.version("20"))
        self.assertIsNone(self.decisions.version("21"))

    def test_the_lock_takes_no_name_from_versions_named_after_their_files(self) -> None:
        # The naming model could not tell these versions apart: each keeps the user's own name.
        own = [
            _row(self.folder, f"maker - mine - {v} (sdxl)", f"maker - mine - {v} (sdxl)", version_id=vid, file_key=f"file:{vid}",
                 status="change", newFolder=str(self.root / "sdxl"), nameSource="file",
                 parts={"creator": "maker", "title": "mine", "version": v, "precision": "", "base": "sdxl"})
            for v, vid in (("alpha", "40"), ("beta", "41"))
        ]
        self._applied(*own)
        self.assertEqual({}, self.decisions.model("1"))
        self.assertIsNone(self.decisions.version("40"))
        self.assertIsNone(self.decisions.version("41"))

    def test_apply_followups_skip_title_refresh_without_live_title(self) -> None:
        new_info = self.folder / "maker - title - v1 (sdxl).civitai.info"
        new_info.write_text(json.dumps({"model": {"name": "Old"}}), encoding="utf-8")
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        del a["liveTitle"]
        steps = [{"kind": "rename", "from": str(self.folder / "old a.civitai.info"), "to": str(new_info), "entry": a["key"]}]
        apply_followups([a], steps, {"done": [a["key"]], "skipped": []}, data_dir=self.data_dir,
                        decisions=self.decisions, base_codes=self.base_codes)
        self.assertEqual("Old", json.loads(new_info.read_text(encoding="utf-8"))["model"]["name"])

    # --- final-review fixes ----------------------------------------------

    def _manager_with(self, *records) -> JobManager:
        manager = JobManager()
        for record in records:
            manager._jobs[record.id] = record
        return manager

    def test_every_dry_run_goes_stale_on_apply_or_recover(self) -> None:
        old = JobRecord(id="old", type=RENAME_DRY_RUN_JOB, status="completed")
        newer = JobRecord(id="newer", type=RENAME_DRY_RUN_JOB, status="completed")
        check = JobRecord(id="check", type="check-updates", status="completed")
        applied: set = set()
        mark_dry_runs_stale(self._manager_with(old, newer, check), applied)
        self.assertEqual({"old", "newer"}, applied)
        for job in (old, newer):
            self.assertEqual((409, STALE_DRY_RUN_ERROR), rename_job_problem(job, active_job=None, applied=applied))

    # --- the last dry run across restarts --------------------------------

    def _finished_dry_run(self, rows, job_id="run-1"):
        return {
            "jobId": job_id, "type": RENAME_DRY_RUN_JOB, "status": "completed",
            "startedAt": "2026-11-14T09:00:00+00:00", "finishedAt": "2026-11-14T10:00:00+00:00",
            "progress": len(rows), "total": len(rows), "summary": {"change": len(rows)}, "items": rows,
        }

    def test_restore_registers_the_saved_dry_run_under_its_id(self) -> None:
        rows = [_row(self.folder, "old a", "maker - title - v1 (sdxl)")]
        save_finished_dry_run(DryRunStore(self.data_dir))(self._finished_dry_run(rows))

        manager, applied = JobManager(), set()
        job = restore_last_dry_run(manager, DryRunStore(self.data_dir), applied)
        self.assertIs(job, manager.get("run-1"))
        self.assertEqual(RENAME_DRY_RUN_JOB, job.type)
        self.assertEqual("completed", job.status)
        self.assertEqual(rows, job.items)
        self.assertEqual(set(), applied)
        self.assertIsNone(rename_job_problem(job, active_job=None, applied=applied))
        payload = rename_rows_payload(job, applied)
        self.assertEqual("2026-11-14T10:00:00+00:00", payload["restoredFrom"])
        self.assertFalse(payload["applied"])
        self.assertEqual(rows, payload["rows"])
        self.assertEqual({"change": 1}, payload["summary"])

    def test_nothing_to_restore(self) -> None:
        manager = JobManager()
        self.assertIsNone(restore_last_dry_run(manager, DryRunStore(self.data_dir), set()))
        self.assertEqual([], manager.job_ids(RENAME_DRY_RUN_JOB))

    def test_a_dry_run_of_this_session_is_not_marked_restored(self) -> None:
        job = JobRecord(id="live", type=RENAME_DRY_RUN_JOB, status="completed", items=[{"key": "a"}])
        payload = rename_rows_payload(job, set())
        self.assertIsNone(payload["restoredFrom"])
        self.assertEqual("completed", payload["status"])

    def test_only_a_completed_dry_run_is_saved(self) -> None:
        store = DryRunStore(self.data_dir)
        hook = save_finished_dry_run(store)
        hook(dict(self._finished_dry_run([{"key": "a"}]), status="cancelled"))
        self.assertIsNone(store.load())
        hook(self._finished_dry_run([{"key": "a"}]))
        self.assertEqual("run-1", store.job_id())

    def test_a_restored_applied_dry_run_stays_read_only(self) -> None:
        store = DryRunStore(self.data_dir)
        save_finished_dry_run(store)(self._finished_dry_run([{"key": "a"}]))
        manager, applied = JobManager(), set()
        restore_last_dry_run(manager, store, applied)
        mark_dry_runs_stale(manager, applied)
        self.assertIsNone(store.mark_applied())  # saved: no warning for the panel

        manager, applied = JobManager(), set()  # restart
        job = restore_last_dry_run(manager, DryRunStore(self.data_dir), applied)
        self.assertEqual({"run-1"}, applied)
        self.assertTrue(rename_rows_payload(job, applied)["applied"])
        self.assertEqual((409, STALE_DRY_RUN_ERROR), rename_job_problem(job, active_job=None, applied=applied))

    def test_an_edit_survives_a_restart(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        save_finished_dry_run(DryRunStore(self.data_dir))(self._finished_dry_run([a]))

        store = DryRunStore(self.data_dir)  # first restart
        manager = JobManager()
        job = restore_last_dry_run(manager, store, set())
        self.decisions.set_model("1", title="Better")
        reassemble_rows(job.items, self.decisions, self.base_codes, {path_key(str(self.folder)): {"old a"}}, model_id="1")
        write = dry_run_rows_writer(store, job.id, job.items)
        # The writer holds a copy: rows edited after it was made are not what it writes.
        job.items[0]["newStem"] = "edited later"
        write()

        manager = JobManager()  # second restart
        job = restore_last_dry_run(manager, DryRunStore(self.data_dir), set())
        self.assertEqual("maker - better - v1 (sdxl)", job.items[0]["newStem"])
        self.assertEqual("better", job.items[0]["parts"]["title"])

    def test_edits_of_an_older_dry_run_do_not_replace_the_saved_one(self) -> None:
        store = DryRunStore(self.data_dir)
        save_finished_dry_run(store)(self._finished_dry_run([{"key": "new"}], job_id="run-2"))
        dry_run_rows_writer(store, "run-1", [{"key": "old"}])()
        self.assertEqual([{"key": "new"}], DryRunStore(self.data_dir).load()["rows"])

    @mock.patch.object(path_identity, "CASE_SENSITIVE", False)  # Windows and macOS volumes
    def test_check_jobs_in_memory_get_the_new_paths(self) -> None:
        old, new = str(self.folder / "Old.safetensors"), str(self.folder / "new.safetensors")
        cached = JobRecord(id="cached", type="check-updates", status="completed",
                           items=[{"modelPath": old.lower(), "localVersions": [{"filePath": old}], "modelName": old}])
        session = JobRecord(id="s", type="check-updates", status="completed", items=[{"modelPath": old}])
        dry = JobRecord(id="d", type=RENAME_DRY_RUN_JOB, status="completed", items=[{"modelPath": old}])
        manager = self._manager_with(cached, session, dry)
        update_check_job_paths(manager, {old: new})
        self.assertEqual(new, cached.items[0]["modelPath"])
        self.assertEqual(new, cached.items[0]["localVersions"][0]["filePath"])
        self.assertEqual(old, cached.items[0]["modelName"])
        self.assertEqual(new, session.items[0]["modelPath"])
        self.assertEqual(old, dry.items[0]["modelPath"])

    def test_apply_followups_update_the_check_jobs(self) -> None:
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        target = str(self.folder / (a["newStem"] + ".safetensors"))
        check = JobRecord(id="cached", type="check-updates", status="completed", items=[{"modelPath": a["modelPath"]}])
        steps = [{"kind": "rename", "from": a["modelPath"], "to": target, "entry": a["key"]}]
        apply_followups([a], steps, {"done": [a["key"]], "skipped": []}, data_dir=self.data_dir,
                        decisions=self.decisions, base_codes=self.base_codes, check_jobs=self._manager_with(check))
        self.assertEqual(target, check.items[0]["modelPath"])

    def test_run_apply_reports_planning_skips(self) -> None:
        (self.folder / "old a.safetensors").write_bytes(b"w")
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        gone = _row(self.folder, "gone", "maker - gone - v1 (sdxl)", model_id="2", version_id="20")
        summary = run_apply(
            [a, gone], {a["key"], gone["key"]}, set(), RenameJournal(self.data_dir), data_dir=self.data_dir,
            decisions=self.decisions, base_codes=self.base_codes, progress=lambda *args: None, control=None,
        )
        self.assertEqual(1, summary["renamed"])
        self.assertEqual([gone["key"]], [item["entry"] for item in summary["skipped"]])
        self.assertTrue((self.folder / (a["newStem"] + ".safetensors")).exists())

    def test_run_apply_writes_the_rename_log(self) -> None:
        (self.folder / "old a.safetensors").write_bytes(b"w")
        a = _row(self.folder, "old a", "maker - title - v1 (sdxl)")
        run_apply(
            [a], {a["key"]}, set(), RenameJournal(self.data_dir), data_dir=self.data_dir,
            decisions=self.decisions, base_codes=self.base_codes, progress=lambda *args: None, control=None,
            log=RenameLog(self.data_dir), dry_run_job_id="dry-7",
        )
        lines = [json.loads(line) for line in (self.data_dir / "rename_log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(
            [("rename", "dry-7", str(self.folder / "old a.safetensors"), str(self.folder / (a["newStem"] + ".safetensors")))],
            [(line["kind"], line["dryRunJobId"], line["from"], line["to"]) for line in lines],
        )

    def test_run_apply_keeps_the_model_roots(self) -> None:
        # A folder that is a model root stays when the files leave it.
        old, new = self.folder / "zit", self.folder / "z-image-turbo"
        old.mkdir()
        (old / "old a.safetensors").write_bytes(b"w")
        a = _row(old, "old a", "maker - title - v1 (z-image-turbo)", newFolder=str(new))
        summary = run_apply(
            [a], {a["key"]}, set(), RenameJournal(self.data_dir), data_dir=self.data_dir,
            decisions=self.decisions, base_codes=self.base_codes, progress=lambda *args: None, control=None,
            roots=[old],
        )
        self.assertEqual(1, summary["renamed"])
        self.assertTrue((new / (a["newStem"] + ".safetensors")).exists())
        self.assertTrue(old.is_dir())

    def test_status_says_whether_duplicates_can_be_removed(self) -> None:
        journal = RenameJournal(self.data_dir)
        status = rename_status({"namingModel": ""}, True, [], journal)
        self.assertTrue(status["canRemoveDuplicates"])
        with mock.patch.dict("sys.modules", {"send2trash": None}):
            status = rename_status({"namingModel": ""}, True, [], journal)
        self.assertFalse(status["canRemoveDuplicates"])

    def test_recovered_entries(self) -> None:
        pending = {"runId": "r", "steps": [
            {"kind": "trash", "from": "d", "to": "a", "entry": "d", "done": False},
            {"kind": "rename", "from": "a", "to": "a2", "entry": "a", "done": True, "applied": True},
            {"kind": "rename", "from": "b", "to": "b2", "entry": "b", "done": False},
            # Given up before the interruption and put back under its old name: done, not applied.
            {"kind": "rename", "from": "c", "to": "c2", "entry": "c", "done": True},
        ]}
        self.assertEqual({"a", "d"}, recovered_entries(pending, {"done": ["a", "d"], "skipped": []}))
        # "a" was done before the interruption, so recovery does not list it; it still moved.
        self.assertEqual({"a"}, recovered_entries(pending, {"done": [], "skipped": []}))
        # Unless an undo that stopped halfway had put it back, and it could not move again.
        self.assertEqual(set(), recovered_entries(pending, {"done": [], "skipped": [{"entry": "a"}]}))


class ApplyRoundTripTests(unittest.TestCase):
    """Dry run, edit, Apply, dry run again: what was applied is what the next dry run lists, unchanged."""

    def setUp(self) -> None:
        from comfy_updater.rename_store import AnswerCache

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.data = root / "data"
        self.data.mkdir()
        self.lora = root / "loras"
        self.roots = {"lora": [self.lora]}
        self.decisions = DecisionStore(self.data)
        self.base_codes = BaseCodeStore(self.data)
        self.base_codes.override("Krea 2", "krea2")
        self.cache = AnswerCache(self.data)

    def dry_run(self, models, generator, client=None) -> list:
        from comfy_updater.renamer import run_dry_run
        from test_renamer_naming import FakeClient, no_progress

        _summary, rows = run_dry_run(
            self.roots, client or FakeClient(models), generator, decisions=self.decisions, base_codes=self.base_codes,
            cache=self.cache, clip_name="q.safetensors", progress=no_progress, emit=lambda row: None, control=None,
        )
        return rows

    def edit(self, rows: list, model_id: str, **payload) -> None:
        """What the panel's edit does: the decision saved, the model's rows re-assembled."""
        model_rows = [row for row in rows if str(row.get("modelId")) == model_id]
        save_decision(self.decisions, dict(payload, modelId=model_id), model_rows)
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id=model_id)

    @staticmethod
    def names(rows: list) -> list:
        return sorted((row["newStem"], row["status"], tuple(row["flags"])) for row in rows)

    def apply(self, rows: list, only=None) -> None:
        """What Apply does for the ticked change rows (``only``: of these versions; the rest unticked):
        rename the files, then the follow-ups."""
        steps = []
        for row in rows:
            if row["status"] != "change" or (only is not None and row["versionId"] not in only):
                continue
            folder = Path(row["folder"])
            for suffix in (".safetensors", ".civitai.info"):
                source = folder / (row["oldStem"] + suffix)
                target = Path(row.get("newFolder") or folder) / (row["newStem"] + suffix)
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
                steps.append({"kind": "rename", "from": str(source), "to": str(target), "entry": row["key"]})
        done = sorted({step["entry"] for step in steps})
        apply_followups(rows, steps, {"done": done, "skipped": []}, data_dir=self.data, decisions=self.decisions,
                        base_codes=self.base_codes)

    def pinewave(self) -> tuple:
        """Two versions the naming model cannot tell apart: they keep their own names."""
        from test_renamer_naming import FakeGenerator, live_file, live_model, live_version, write_entry

        write_entry(self.lora, "maker - pine - high (krea2)", 830, 8301, "h1")
        write_entry(self.lora, "maker - pine - low (krea2)", 830, 8302, "h2")
        models = {830: live_model(830, "Pinewave", "maker", "LORA", [
            live_version(8301, "V1 - High", "Krea 2", [live_file(1, "h1")]),
            live_version(8302, "V1 - Low", "Krea 2", [live_file(2, "h2")]),
        ])}
        generator = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1"})
        rows = self.dry_run(models, generator)
        self.assertEqual(["file", "file"], [row.get("nameSource") for row in rows])
        return models, generator, rows

    def test_a_title_you_typed_for_versions_named_after_their_files_stays_applied(self) -> None:
        models, generator, rows = self.pinewave()
        self.decisions.set_model("830", title="Pine Wave")
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id="830")
        self.assertEqual(["maker - pine wave - high (krea2)", "maker - pine wave - low (krea2)"],
                         sorted(row["newStem"] for row in rows))
        self.apply(rows)
        again = self.dry_run(models, generator)
        self.assertEqual([("unchanged", [])] * 2, [(row["status"], row["flags"]) for row in again])
        self.assertEqual(["maker - pine wave - high (krea2)", "maker - pine wave - low (krea2)"],
                         sorted(row["oldStem"] for row in again))

    def test_versions_found_elsewhere_and_named_after_their_files_leave_needs_a_look_once_applied(self) -> None:
        from test_renamer_found import SHA_A, SHA_B, NoCivitai, write_found
        from test_renamer_naming import FakeGenerator

        self.base_codes.learn("Qwen 2", "qwen2.1")
        self.base_codes.learn("Qwen 2.1", "qwen2.1")
        for n, sha in enumerate((SHA_A, SHA_B)):
            write_found(self.lora / "qwen-2.1", f"prunaai - {n}step - v0.2 (qwen2.1)", base="", creator="prunaai",
                        title="pqimage", version=f"pq v{n}", sha256=sha)
        generator = FakeGenerator({"pqimage": "title: pq image\noriginal:\nversion 1: v0.2\nversion 2: v0.2"})
        rows = self.dry_run({}, generator, NoCivitai())
        self.assertEqual([("change", "file")] * 2, [(row["status"], row.get("nameSource")) for row in rows])
        self.apply(rows)
        self.assertEqual({}, self.decisions.model(rows[0]["modelId"]))  # never the model's name
        again = self.dry_run({}, generator, NoCivitai())
        self.assertEqual(
            [("prunaai - 0step - v0.2 (qwen-2.1)", "unchanged", ()), ("prunaai - 1step - v0.2 (qwen-2.1)", "unchanged", ())],
            self.names(again),
        )
        self.assertTrue(all(row["foundUrl"] for row in again))  # still labelled Found

    def renamed_pinewave(self) -> tuple:
        """Two versions named after their files, renamed for the new tag, and applied."""
        from test_renamer_naming import FakeGenerator, live_file, live_model, live_version, write_entry

        write_entry(self.lora, "maker - pine - high (k2)", 830, 8301, "h1")
        write_entry(self.lora, "maker - pine - low (k2)", 830, 8302, "h2")
        models = {830: live_model(830, "Pinewave", "maker", "LORA", [
            live_version(8301, "V1 - High", "Krea 2", [live_file(1, "h1")]),
            live_version(8302, "V1 - Low", "Krea 2", [live_file(2, "h2")]),
        ])}
        generator = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1"})
        rows = self.dry_run(models, generator)
        self.assertEqual([("change", "file")] * 2, [(row["status"], row.get("nameSource")) for row in rows])
        self.apply(rows)
        return models, rows

    def test_an_applied_own_name_stays_when_the_naming_model_tells_the_versions_apart(self) -> None:
        from test_renamer_naming import FakeGenerator

        models, _rows = self.renamed_pinewave()
        self.cache.drop_model("830")
        apart = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1 high\nversion 2: v1 low"})
        again = self.dry_run(models, apart)
        self.assertEqual(
            [("maker - pine - high (krea2)", "unchanged", ()), ("maker - pine - low (krea2)", "unchanged", ())],
            self.names(again),
        )

    def test_a_title_you_type_ends_an_applied_own_name(self) -> None:
        from test_renamer_naming import FakeGenerator

        models, _rows = self.renamed_pinewave()
        rows = self.dry_run(models, FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1"}))
        self.edit(rows, "830", title="Pine Wave")
        self.assertEqual(
            [("maker - pine wave - high (krea2)", "change", ()), ("maker - pine wave - low (krea2)", "change", ())],
            self.names(rows),
        )
        self.assertEqual([{}, {}], [self.decisions.file(row["fileKey"]) for row in rows])

    def test_a_version_you_type_ends_the_own_name_of_its_files_only(self) -> None:
        from test_renamer_naming import FakeGenerator

        models, _rows = self.renamed_pinewave()
        rows = self.dry_run(models, FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1"}))
        high = next(row for row in rows if row["versionId"] == "8301")
        self.edit(rows, "830", versionId="8301", version="v1 high")
        self.assertEqual("maker - pine - v1 high (krea2)", high["newStem"])
        self.assertEqual(
            [{}, {"ownName": True}], [self.decisions.file(row["fileKey"]) for row in sorted(rows, key=lambda r: r["versionId"])]
        )
        low = next(row for row in rows if row["versionId"] == "8302")
        self.edit(rows, "830", fileKey=low["fileKey"], versionId="8302", version="v1 low")
        self.assertEqual({"version": "v1 low"}, self.decisions.file(low["fileKey"]))

    def test_versions_named_after_their_files_keep_their_names_once_a_sibling_is_applied(self) -> None:
        from test_renamer_naming import FakeGenerator, live_file, live_model, live_version, write_entry

        write_entry(self.lora, "me - pine - high (krea2)", 830, 8301, "h1")
        write_entry(self.lora, "me - pine - low (krea2)", 830, 8302, "h2")
        write_entry(self.lora, "me - pine - two (krea2)", 830, 8303, "h3")
        models = {830: live_model(830, "Pinewave", "maker", "LORA", [
            live_version(8301, "V1 - High", "Krea 2", [live_file(1, "h1")]),
            live_version(8302, "V1 - Low", "Krea 2", [live_file(2, "h2")]),
            live_version(8303, "v2", "Krea 2", [live_file(3, "h3")]),
        ])}
        generator = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1\nversion 3: v2"})
        rows = self.dry_run(models, generator)
        self.assertEqual(
            [("maker - pinewave - v2 (krea2)", "change", ()), ("me - pine - high (krea2)", "unchanged", ()),
             ("me - pine - low (krea2)", "unchanged", ())],
            self.names(rows),
        )
        self.apply(rows)  # renames only the Civitai-named one, and locks the model's name
        again = self.dry_run(models, generator)
        expected = [("maker - pinewave - v2 (krea2)", "unchanged", ()), ("me - pine - high (krea2)", "unchanged", ()),
                    ("me - pine - low (krea2)", "unchanged", ())]
        self.assertEqual(expected, self.names(again))
        # An edit of the model's other file re-assembles them all: the own names stay.
        two = next(row for row in again if row["versionId"] == "8303")
        self.edit(again, "830", versionId="8303", version="v2")
        self.assertEqual(expected, self.names(again))
        self.assertEqual("unchanged", two["status"])


    def test_own_names_left_unticked_stay_offered_once_a_sibling_is_applied(self) -> None:
        from test_renamer_naming import FakeGenerator, live_file, live_model, live_version, write_entry

        self.base_codes.learn("Krea 2", "k2")
        write_entry(self.lora, "me - pine - high (k2)", 830, 8301, "h1")
        write_entry(self.lora, "me - pine - low (k2)", 830, 8302, "h2")
        write_entry(self.lora, "me - pine - two (krea2)", 830, 8303, "h3")
        models = {830: live_model(830, "Pinewave", "maker", "LORA", [
            live_version(8301, "V1 - High", "Krea 2", [live_file(1, "h1")]),
            live_version(8302, "V1 - Low", "Krea 2", [live_file(2, "h2")]),
            live_version(8303, "v2", "Krea 2", [live_file(3, "h3")]),
        ])}
        generator = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1\nversion 3: v2"})
        rows = self.dry_run(models, generator)
        offered = [("maker - pinewave - v2 (krea2)", "change", ()), ("me - pine - high (krea2)", "change", ()),
                   ("me - pine - low (krea2)", "change", ())]
        self.assertEqual(offered, self.names(rows))
        self.apply(rows, only={"8303"})  # the two own names left unticked
        again = self.dry_run(models, generator)
        self.assertEqual(
            [("maker - pinewave - v2 (krea2)", "unchanged", ()), ("me - pine - high (krea2)", "change", ()),
             ("me - pine - low (krea2)", "change", ())],
            self.names(again),
        )
        # Even when the naming model now tells them apart: still the names you were shown.
        self.cache.drop_model("830")
        apart = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1: v1 high\nversion 2: v1 low\nversion 3: v2"})
        self.assertEqual(
            ["me - pine - high (krea2)", "me - pine - low (krea2)"],
            sorted(row["newStem"] for row in self.dry_run(models, apart) if row["versionId"] != "8303"),
        )


class HeldFileDecisionTests(unittest.TestCase):
    """A file held for its old code of two types (base-unsure): you pick one of its tags, or keep it as it
    is, per file; Ask again undoes it."""

    def setUp(self) -> None:
        from comfy_updater.civitai_client import CivitaiRequestError
        from comfy_updater.rename_store import AnswerCache
        from test_renamer_naming import live_file, live_model, live_version, write_entry

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        data = root / "data"
        data.mkdir()
        self.lora = root / "loras"
        self.roots = {"lora": [self.lora]}
        self.decisions = DecisionStore(data)
        self.base_codes = BaseCodeStore(data)
        self.base_codes.learn("Flux.2 Klein 9B", "flux2k9b")
        self.base_codes.learn("Flux.2 Klein 9B-base", "flux2k9b")
        self.cache = AnswerCache(data)
        # Lora\flux2, the Klein 9B home (it moves), beside Lora\anima; a file gone from Civitai in it, and
        # one of yours without Civitai info in Lora\Mine, both ending in "flux2k9b".
        flux2, anima, mine = self.lora / "flux2", self.lora / "anima", self.lora / "Mine"
        versions = []
        for n in range(1, 4):
            write_entry(flux2, f"maker - glow - v{n} (flux2k9b)", 600, 6000 + n, f"g{n}", base="Flux.2 Klein 9B")
            versions.append(live_version(6000 + n, f"v{n}", "Flux.2 Klein 9B", [live_file(n, f"g{n}")]))
            write_entry(anima, f"maker - dawn - v{n} (anima)", 601, 6010 + n, f"h{n}", base="Anima")
        write_entry(flux2, "other - gone - v1 (flux2k9b)", 602, 6021, "gz")
        mine.mkdir()
        (mine / "my klein (flux2k9b).safetensors").write_bytes(b"mine")
        self.models = {
            600: live_model(600, "Glow", "maker", "LORA", versions),
            601: live_model(601, "Dawn", "maker", "LORA", [
                live_version(6010 + n, f"v{n}", "Anima", [live_file(10 + n, f"h{n}")]) for n in range(1, 4)
            ]),
            602: CivitaiRequestError("404 Not Found.", status=404),
        }

    def dry_run(self) -> list:
        from comfy_updater.renamer import run_dry_run
        from test_renamer_naming import FakeClient, FakeGenerator, no_progress

        generator = FakeGenerator({
            "Glow": "title: glow\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
            "Dawn": "title: dawn\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
        })
        _summary, rows = run_dry_run(
            self.roots, FakeClient(self.models), generator, decisions=self.decisions, base_codes=self.base_codes,
            cache=self.cache, clip_name="q.safetensors", progress=no_progress, emit=lambda row: None, control=None,
        )
        return rows

    @staticmethod
    def row(rows: list, start: str) -> dict:
        return next(row for row in rows if row["oldStem"].startswith(start))

    def decide(self, rows: list, file_key: str, **payload) -> list:
        """What the panel's choice on the file does: checked, saved, the dry run planned again."""
        payload = _normalize_decision_payload(dict(payload, jobId="j", fileKey=file_key))
        mine = [row for row in rows if row.get("fileKey") == file_key]
        self.assertEqual("", _tag_problem(payload, mine, self.base_codes.old_codes()))
        save_tag_decision(self.decisions, payload)
        return retag_rows(rows, self.decisions, self.base_codes, {}, file_key=file_key)

    def test_a_tag_you_pick_renames_the_file_now_and_on_the_next_dry_run(self) -> None:
        rows = self.dry_run()
        gone = self.row(rows, "other - gone")
        self.assertEqual((["base-unsure:flux2k9b"], ["flux.2-klein-9b", "flux.2-klein-9b-base"]), (gone["flags"], gone["baseTags"]))
        changed = self.decide(rows, gone["fileKey"], tag="flux.2-klein-9b-base")
        self.assertIn(gone, changed)
        # Its folder moves: it goes where its tag's files go, as a named 9B-base file there would.
        picked = ("change", "other - gone - v1 (flux.2-klein-9b-base)", str(self.lora / "flux.2-klein-9b-base"), [], True)
        state = lambda row: (row["status"], row["newStem"], row.get("newFolder"), row["flags"], row["selected"])  # noqa: E731
        self.assertEqual(picked, state(gone))
        self.assertEqual(picked, state(self.row(self.dry_run(), "other - gone")))
        # Ask again on the file: held again, now and on the next dry run.
        self.decide(rows, gone["fileKey"], askAgain=True)
        self.assertEqual(("kept", ["base-unsure:flux2k9b"], None), (gone["status"], gone["flags"], gone.get("tagChoice")))
        self.assertEqual(["base-unsure:flux2k9b"], self.row(self.dry_run(), "other - gone")["flags"])

    def test_a_file_you_keep_as_it_is_leaves_needs_a_look(self) -> None:
        rows = self.dry_run()
        mine = self.row(rows, "my klein")
        self.assertEqual(("no-civitai-info", "", ["base-unsure:flux2k9b"]), (mine["reason"], mine["modelId"], mine["flags"]))
        self.decide(rows, mine["fileKey"], tag="")
        kept = ("kept", "my klein (flux2k9b)", None, [], "")
        state = lambda row: (row["status"], row["newStem"], row.get("newFolder"), row["flags"], row.get("tagChoice"))  # noqa: E731
        self.assertEqual(kept, state(mine))
        self.assertEqual(kept, state(self.row(self.dry_run(), "my klein")))

    def test_ask_again_on_its_model_forgets_the_tag_too(self) -> None:
        rows = self.dry_run()
        gone = self.row(rows, "other - gone")
        self.decide(rows, gone["fileKey"], tag="flux.2-klein-9b")
        model_rows = [row for row in rows if str(row.get("modelId")) == gone["modelId"]]
        save_decision(self.decisions, {"modelId": gone["modelId"], "askAgain": True}, model_rows)
        reassemble_rows(rows, self.decisions, self.base_codes, {}, model_id=gone["modelId"])
        self.assertEqual(("kept", ["base-unsure:flux2k9b"]), (gone["status"], gone["flags"]))

    def test_a_choice_must_be_one_of_the_tags_of_a_held_files_code(self) -> None:
        rows = self.dry_run()
        old = self.base_codes.old_codes()
        gone, glow = self.row(rows, "other - gone"), self.row(rows, "maker - glow - v1")
        self.assertTrue(_tag_problem({"fileKey": gone["fileKey"], "tag": "sdxl"}, [gone], old))
        self.assertTrue(_tag_problem({"fileKey": glow["fileKey"], "tag": "flux.2-klein-9b"}, [glow], old))  # named
        self.assertTrue(_tag_problem({"fileKey": "path:nowhere", "tag": ""}, [], old))
        self.assertEqual("", _tag_problem({"fileKey": gone["fileKey"], "askAgain": True}, [gone], old))
        self.assertEqual("", _tag_problem({"fileKey": gone["fileKey"], "tag": "FLUX.2-Klein-9B"}, [gone], old))
        self.assertEqual({"jobId": "j", "fileKey": "f", "tag": ""}, _normalize_decision_payload({"jobId": "j", "fileKey": "f", "tag": ""}))


class _Response:
    def __init__(self, chunks, status=200, length=None) -> None:
        self.chunks = chunks
        self.status_code = status
        self.ok = status < 400
        self.reason = "Not Found" if status == 404 else "OK"
        total = sum(len(c) for c in chunks) if length is None else length
        self.headers = {"Content-Length": str(total)}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, chunk_size=None):
        yield from self.chunks


class _Control:
    def __init__(self, cancel_after=None) -> None:
        self.cancel_after = cancel_after
        self.checks = 0

    def wait_if_paused(self) -> None:
        pass

    def is_cancelled(self) -> bool:
        self.checks += 1
        return self.cancel_after is not None and self.checks > self.cancel_after


class NamingModelDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name) / "text_encoders"
        self.progress = []
        self.requests = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _get(self, response):
        def get(url, **kwargs):
            self.requests.append((url, kwargs))
            return response

        return get

    def test_downloads_through_a_part_file(self) -> None:
        name = download_naming_model(
            self.folder,
            http_get=self._get(_Response([b"ab", b"cd"])),
            progress=lambda *args: self.progress.append(args),
            control=_Control(),
        )
        self.assertEqual(NAMING_MODEL_FILENAME, name)
        self.assertEqual(b"abcd", (self.folder / NAMING_MODEL_FILENAME).read_bytes())
        self.assertFalse((self.folder / (NAMING_MODEL_FILENAME + ".part")).exists())
        self.assertEqual(NAMING_MODEL_URL, self.requests[0][0])
        self.assertTrue(self.requests[0][1]["stream"])
        self.assertTrue(self.progress)

    def test_refuses_an_existing_file(self) -> None:
        self.folder.mkdir()
        (self.folder / NAMING_MODEL_FILENAME).write_bytes(b"mine")
        with self.assertRaises(FileExistsError):
            download_naming_model(self.folder, http_get=self._get(_Response([b"x"])), progress=lambda *a: None,
                                  control=_Control())
        self.assertEqual([], self.requests)
        self.assertEqual(b"mine", (self.folder / NAMING_MODEL_FILENAME).read_bytes())

    def test_short_download_is_discarded(self) -> None:
        with self.assertRaises(OSError):
            download_naming_model(self.folder, http_get=self._get(_Response([b"ab"], length=10)),
                                  progress=lambda *a: None, control=_Control())
        self.assertEqual([], list(self.folder.iterdir()))

    def test_http_error(self) -> None:
        with self.assertRaises(OSError):
            download_naming_model(self.folder, http_get=self._get(_Response([], status=404)),
                                  progress=lambda *a: None, control=_Control())
        self.assertEqual([], list(self.folder.iterdir()))

    def test_download_never_pauses(self) -> None:
        class NoPause(_Control):
            def wait_if_paused(self) -> None:
                raise AssertionError("a paused stream times out and loses the download")

        name = download_naming_model(self.folder, http_get=self._get(_Response([b"a", b"b"])),
                                     progress=lambda *a: None, control=NoPause())
        self.assertEqual(NAMING_MODEL_FILENAME, name)

    def test_stop_removes_the_part_file(self) -> None:
        name = download_naming_model(self.folder, http_get=self._get(_Response([b"a", b"b", b"c"])),
                                     progress=lambda *a: None, control=_Control(cancel_after=1))
        self.assertEqual("", name)
        self.assertEqual([], list(self.folder.iterdir()))


if __name__ == "__main__":
    unittest.main()


class _RevealRequest:
    def __init__(self, payload, remote="127.0.0.1"):
        self._payload = payload
        self.remote = remote
        self.host = "127.0.0.1:8188"

    async def json(self):
        return self._payload


class RevealRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "loras"
        self.folder.mkdir()
        self.keep = self.folder / "keep.civitai.info"
        self.copy = self.folder / "copy.civitai.info"
        for path in (self.keep, self.copy):
            path.write_text("{}", encoding="utf-8")
        survivor = {"key": path_key(str(self.keep)), "modelPath": str(self.keep), "status": "unchanged"}
        dup = {
            "key": path_key(str(self.copy)), "modelPath": str(self.copy), "status": "duplicate",
            "survivorKey": path_key(str(self.keep)), "survivorPath": str(self.keep),
        }
        self.job = JobRecord(id="dry", type=RENAME_DRY_RUN_JOB, status="completed", items=[survivor, dup])
        self.launched: list = []

    def reveal(self, payload, remote="127.0.0.1", platform="win32"):
        import asyncio

        get_job = lambda job_id: self.job if job_id == "dry" else None  # noqa: E731
        response = asyncio.run(
            reveal_response(_RevealRequest(payload, remote), get_job, launch=self.launched.append, platform=platform)
        )
        return response.status, json.loads(response.text)

    def test_reveals_a_row_of_the_job(self) -> None:
        status, body = self.reveal({"jobId": "dry", "key": path_key(str(self.copy))})
        self.assertEqual(200, status, body)
        self.assertEqual([["explorer", "/select,", str(self.copy)]], self.launched)

    def test_reveals_the_survivor_of_a_duplicate_row(self) -> None:
        status, _body = self.reveal({"jobId": "dry", "key": path_key(str(self.copy)), "survivor": True})
        self.assertEqual(200, status)
        self.assertEqual([["explorer", "/select,", str(self.keep)]], self.launched)

    def test_a_path_in_the_request_is_never_used(self) -> None:
        elsewhere = Path(self._tmp.name) / "secret.txt"
        elsewhere.write_text("x", encoding="utf-8")
        status, _body = self.reveal({"jobId": "dry", "key": path_key(str(elsewhere)), "path": str(elsewhere)})
        self.assertEqual(400, status)
        status, _body = self.reveal({"jobId": "dry", "key": path_key(str(self.keep)), "survivor": True})
        self.assertEqual(400, status)  # not a duplicate row: it has no survivor
        self.assertEqual([], self.launched)

    def test_reveals_a_listed_path(self) -> None:
        status, body = self.reveal({"jobId": "dry", "path": str(self.keep)})
        self.assertEqual(200, status, body)
        self.assertEqual([["explorer", "/select,", str(self.keep)]], self.launched)

    def test_reveals_a_checked_file_of_an_update_check(self) -> None:
        import asyncio

        model = self.folder / "model.safetensors"
        model.write_text("x", encoding="utf-8")
        check = JobRecord(id="check", type="check-updates", status="completed", items=[{"modelPath": str(model)}])
        response = asyncio.run(
            reveal_response(
                _RevealRequest({"jobId": "check", "path": str(model)}),
                lambda job_id: check if job_id == "check" else None, launch=self.launched.append, platform="win32",
            )
        )
        self.assertEqual(200, response.status)
        self.assertEqual([["explorer", "/select,", str(model)]], self.launched)

    def _reveal_in_check(self, items, path):
        import asyncio

        check = JobRecord(id="check", type="check-updates", status="completed", items=items)
        response = asyncio.run(
            reveal_response(
                _RevealRequest({"jobId": "check", "path": str(path)}),
                lambda job_id: check if job_id == "check" else None, launch=self.launched.append, platform="win32",
            )
        )
        return response.status, json.loads(response.text)

    def test_reveals_an_archived_row_by_its_weights_path(self) -> None:
        # The panel's row links name the weights; the item is listed by its info file.
        archive = Path(self._tmp.name) / "Z" / "Lora"
        archive.mkdir(parents=True)
        info = archive / "old.civitai.info"
        weights = archive / "old.safetensors"
        for path in (info, weights):
            path.write_text("x", encoding="utf-8")
        item = {"modelPath": str(info), "filePath": str(weights), "archived": True, "metadataOnly": True}

        status, body = self._reveal_in_check([item], weights)

        self.assertEqual(200, status, body)
        self.assertEqual([["explorer", "/select,", str(weights)]], self.launched)

    def test_an_info_only_row_shows_its_info_file(self) -> None:
        # Only the info file is on the drive: the folder opens with it selected.
        info = self.folder / "stub.civitai.info"
        info.write_text("{}", encoding="utf-8")
        weights = self.folder / "stub.safetensors"
        item = {"modelPath": str(info), "filePath": str(weights), "metadataOnly": True}

        status, body = self._reveal_in_check([item], weights)

        self.assertEqual(200, status, body)
        self.assertEqual([["explorer", "/select,", str(info)]], self.launched)

    def test_unknown_job_and_missing_fields(self) -> None:
        self.assertEqual(404, self.reveal({"jobId": "other", "key": path_key(str(self.copy))})[0])
        self.assertEqual(400, self.reveal({"jobId": "dry"})[0])
        self.assertEqual([], self.launched)

    def test_only_from_the_same_machine(self) -> None:
        for remote in ("::1", "::ffff:127.0.0.1", "127.0.0.2"):
            self.assertEqual(200, self.reveal({"jobId": "dry", "key": path_key(str(self.copy))}, remote=remote)[0], remote)
        for remote in ("192.168.1.20", None, "not an address"):
            status, body = self.reveal({"jobId": "dry", "key": path_key(str(self.copy))}, remote=remote)
            self.assertEqual(403, status)
            self.assertEqual({"error": "Show in folder works only on the computer ComfyUI runs on."}, body)
        self.assertEqual(3, len(self.launched))

    def test_missing_file(self) -> None:
        self.copy.unlink()
        status, body = self.reveal({"jobId": "dry", "key": path_key(str(self.copy))})
        self.assertEqual(404, status)
        self.assertIn("copy.civitai.info", body["error"])
        self.assertEqual([], self.launched)

    def test_commands_per_platform(self) -> None:
        path = self.folder / "a b.safetensors"
        self.assertEqual(["explorer", "/select,", str(path)], reveal_command(path, "win32"))
        self.assertEqual(["open", "-R", str(path)], reveal_command(path, "darwin"))
        self.assertEqual(["xdg-open", str(self.folder)], reveal_command(path, "linux"))

    def test_launch_failure_is_reported(self) -> None:
        import asyncio

        def fail(command):
            raise OSError("no explorer")

        response = asyncio.run(
            reveal_response(
                _RevealRequest({"jobId": "dry", "key": path_key(str(self.copy))}),
                lambda job_id: self.job, launch=fail, platform="win32",
            )
        )
        self.assertEqual(500, response.status)
        self.assertIn("no explorer", json.loads(response.text)["error"])
