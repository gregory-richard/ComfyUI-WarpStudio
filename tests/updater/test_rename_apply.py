from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from comfy_updater import path_identity
from comfy_updater.path_identity import path_key
from comfy_updater import rename_apply
from comfy_updater.rename_apply import (
    apply_steps,
    assign_siblings,
    file_identity,
    plan,
    recover,
    refresh_sidecar_title,
    removable_copy_files,
)
from comfy_updater.rename_store import RenameJournal, RenameLog

SIDECARS = (".safetensors", ".civitai.info", ".preview.png")


def _make(folder: Path, stem: str, suffixes=SIDECARS) -> None:
    for suffix in suffixes:
        (folder / (stem + suffix)).write_text(stem + suffix, encoding="utf-8")


def _row(folder: Path, old: str, new: str, status: str = "change", **extra) -> dict:
    row = {
        "key": path_key(str(folder / (old + ".safetensors"))),
        "folder": str(folder),
        "oldStem": old,
        "newStem": new,
        "status": status,
    }
    row.update(extra)
    return row


def _same_weights(folder: Path, *stems: str) -> None:
    """Duplicate copies are byte-identical; a removal checks that."""
    for stem in stems:
        (folder / (stem + ".safetensors")).write_bytes(b"identical weights")


def _steps(rows: list, selected: set, remove: set) -> list:
    return plan(rows, selected, remove)[0]


def _names(folder: Path) -> set:
    return set(os.listdir(folder))


class _NoTrash:
    def __call__(self, path):  # pragma: no cover - must never be called by rename-only tests
        raise AssertionError(f"unexpected trash of {path}")


class _Stopped(BaseException):
    """ComfyUI is closed: nothing after this line runs."""


def _stop_at(count: int):
    """Stops the run just before its ``count``-th change on disk."""
    seen = [0]

    def wrap(real):
        def call(*args, **kwargs):
            seen[0] += 1
            if seen[0] == count:
                raise _Stopped
            return real(*args, **kwargs)

        return call

    real = {"replace": os.replace, "unlink": os.unlink, "rename": os.rename, "fsync": lambda fileno: None}
    return mock.patch.multiple("os", **{name: wrap(call) for name, call in real.items()})


def _bin(trashed: list):
    """A Recycle Bin stand-in: records the path and takes the file away."""

    def trash(path):
        trashed.append(path)
        os.remove(path)

    return trash


def _link_folder(test: unittest.TestCase, target: Path, link: Path) -> None:
    """A junction on Windows (no rights needed), a symbolic link elsewhere."""
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except (ImportError, AttributeError, OSError, NotImplementedError):
        test.skipTest("this system makes no folder links here")


class ApplyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.folder = root / "loras"
        self.folder.mkdir()
        self.data_dir = root / "data"
        self.data_dir.mkdir()
        self.journal = RenameJournal(self.data_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, rows, selected=None, remove=(), **kwargs):
        selected = {row["key"] for row in rows} if selected is None else selected
        steps, planned_skips = plan(rows, set(selected), set(remove))
        kwargs.setdefault("trash", _NoTrash())
        result = apply_steps(steps, self.journal, **kwargs)
        result["skipped"] = planned_skips + result["skipped"]
        return result

    def test_renames_weights_and_every_sibling(self) -> None:
        old = "fotomax - nikora hyperreal - 1.0 (flux2k9b)"
        new = "fotomax - nikora hyperreal - v1.5 (flux2k9b)"
        _make(self.folder, old)
        result = self._run([_row(self.folder, old, new)])
        self.assertEqual({new + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual([path_key(str(self.folder / (old + ".safetensors")))], result["done"])
        self.assertEqual([], result["skipped"])
        self.assertIsNone(self.journal.pending())
        self.assertFalse((self.data_dir / "rename_journal.json").exists())

    def test_siblings_go_to_the_longest_stem(self) -> None:
        for name in ("flux.safetensors", "flux.civitai.info", "flux.1 dev.safetensors", "flux.1 dev.civitai.info"):
            (self.folder / name).write_text("x", encoding="utf-8")
        siblings = assign_siblings(self.folder)
        self.assertEqual(
            {"flux.safetensors", "flux.civitai.info"}, {p.name for p in siblings["flux"]}
        )
        self.assertEqual(
            {"flux.1 dev.safetensors", "flux.1 dev.civitai.info"}, {p.name for p in siblings["flux.1 dev"]}
        )

    def test_weights_step_comes_first(self) -> None:
        _make(self.folder, "a", (".civitai.info", ".preview.png", ".safetensors"))
        steps = _steps([_row(self.folder, "a", "b")], {path_key(str(self.folder / "a.safetensors"))}, set())
        self.assertEqual(3, len(steps))
        self.assertEqual("a.safetensors", Path(steps[0]["from"]).name)
        self.assertEqual({"rename"}, {s["kind"] for s in steps})

    @mock.patch.object(path_identity, "CASE_SENSITIVE", False)  # Windows and macOS volumes
    def test_case_only_rename(self) -> None:
        old, new = "BustlineXL - v1 (sdxl)", "bustlinexl - v1 (sdxl)"
        _make(self.folder, old)
        result = self._run([_row(self.folder, old, new)])
        self.assertEqual({new + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual(1, len(result["done"]))

    def test_existing_target_skips_the_entry(self) -> None:
        _make(self.folder, "old")
        (self.folder / "new.preview.png").write_text("someone else's", encoding="utf-8")
        before = _names(self.folder)
        result = self._run([_row(self.folder, "old", "new")])
        self.assertEqual(before, _names(self.folder))
        self.assertEqual([], result["done"])
        self.assertEqual(1, len(result["skipped"]))
        self.assertEqual("target exists", result["skipped"][0]["reason"])
        self.assertEqual("someone else's", (self.folder / "new.preview.png").read_text(encoding="utf-8"))

    def test_locked_weights_skip_only_that_entry(self) -> None:
        _make(self.folder, "locked")
        _make(self.folder, "free")
        real_rename = os.rename

        def fake_rename(src, dst):
            if Path(src).name == "locked.safetensors":
                raise PermissionError("in use")
            return real_rename(src, dst)

        rows = [_row(self.folder, "locked", "locked2"), _row(self.folder, "free", "free2")]
        with mock.patch("os.rename", side_effect=fake_rename):
            result = self._run(rows)
        self.assertEqual(
            {"locked" + s for s in SIDECARS} | {"free2" + s for s in SIDECARS}, _names(self.folder)
        )
        self.assertEqual([rows[1]["key"]], result["done"])
        self.assertEqual(rows[0]["key"], result["skipped"][0]["entry"])

    def test_failure_on_a_later_sibling_rolls_the_entry_back(self) -> None:
        _make(self.folder, "old")
        real_rename = os.rename

        def fake_rename(src, dst):
            if Path(src).name == "old.preview.png":
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=fake_rename):
            result = self._run([_row(self.folder, "old", "new")])
        self.assertEqual({"old" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual([], result["done"])
        self.assertEqual(1, len(result["skipped"]))

    def _crash_after_first_entry(self, rows):
        calls = []

        def progress(current, total, message):
            calls.append(current)
            raise RuntimeError("ComfyUI stopped")

        with self.assertRaises(RuntimeError):
            self._run(rows, progress=progress)
        self.assertEqual([1], calls)

    def test_crash_then_undo(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        pending = RenameJournal(self.data_dir).pending()
        self.assertIsNotNone(pending)
        left = [s for s in pending["steps"] if not s["done"]]
        self.assertEqual({rows[1]["key"]}, {s["entry"] for s in left})
        self.assertEqual(3, len(left))

        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual([rows[0]["key"]], result["done"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_crash_then_finish(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual({"a2" + s for s in SIDECARS} | {"b2" + s for s in SIDECARS}, _names(self.folder))
        self.assertIn(rows[1]["key"], result["done"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_with_a_locked_file_can_be_retried(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        real_rename = os.rename

        def locked(src, dst):
            if Path(src).name == "a2.preview.png":
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            first = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual([rows[0]["key"]], [s["entry"] for s in first["skipped"]])
        pending = RenameJournal(self.data_dir).pending()
        self.assertIsNotNone(pending, "the half-undone entry must stay journaled")
        self.assertEqual({rows[0]["key"]}, {s["entry"] for s in pending["steps"]})

        second = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual([], second["skipped"])
        self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_finish_with_a_locked_file_can_be_retried(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        real_rename = os.rename

        def locked(src, dst):
            if Path(src).name == "b.preview.png":
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            first = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual([rows[1]["key"]], [s["entry"] for s in first["skipped"]])
        pending = RenameJournal(self.data_dir).pending()
        self.assertIsNotNone(pending)
        self.assertEqual({rows[1]["key"]}, {s["entry"] for s in pending["steps"]})

        second = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual([rows[1]["key"]], second["done"])
        self.assertEqual({"a2" + s for s in SIDECARS} | {"b2" + s for s in SIDECARS}, _names(self.folder))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_of_a_removed_copy_does_not_keep_the_journal(self) -> None:
        _make(self.folder, "copy")
        _make(self.folder, "keep")
        survivor, dup = self._dup_pair("keep", "keep2", "copy")
        steps = _steps([survivor, dup], {survivor["key"]}, {dup["key"]})
        self.journal.begin(steps)
        self.journal.mark_done_many([i for i, s in enumerate(steps) if s["kind"] == "trash"])
        for name in ("copy" + s for s in SIDECARS):
            os.remove(self.folder / name)
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertIn(rename_apply.IN_RECYCLE_BIN, {s["reason"] for s in result["skipped"]})
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def _strand_case_only_rename(self):
        old, new = "BustlineXL - v1 (sdxl)", "bustlinexl - v1 (sdxl)"
        _make(self.folder, old, (".safetensors",))
        row = _row(self.folder, old, new)
        steps = _steps([row], {row["key"]}, set())
        run_id = self.journal.begin(steps)
        # Crash between the two halves of the case-only rename.
        tmp = self.folder / (new + ".cu-tmp-" + run_id[:8] + ".safetensors")
        os.rename(self.folder / (old + ".safetensors"), tmp)
        return old, new

    @mock.patch.object(path_identity, "CASE_SENSITIVE", False)  # Windows and macOS volumes
    def test_finish_completes_a_stranded_case_only_rename(self) -> None:
        _old, new = self._strand_case_only_rename()
        recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual({new + ".safetensors"}, _names(self.folder))

    @mock.patch.object(path_identity, "CASE_SENSITIVE", False)  # Windows and macOS volumes
    def test_undo_restores_a_stranded_case_only_rename(self) -> None:
        old, _new = self._strand_case_only_rename()
        recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({old + ".safetensors"}, _names(self.folder))

    def test_two_entries_wanting_one_name_keep_the_second_unchanged(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "c"), _row(self.folder, "b", "c")]
        result = self._run(rows)
        self.assertEqual({"c" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual([rows[0]["key"]], result["done"])
        self.assertEqual("target exists", result["skipped"][0]["reason"])
        self.assertEqual("a.safetensors", (self.folder / "c.safetensors").read_text(encoding="utf-8"))

    def _content(self, stem: str) -> str:
        return (self.folder / (stem + ".civitai.info")).read_text(encoding="utf-8")

    def test_a_rename_into_a_name_another_rename_frees_runs_after_it(self) -> None:
        # Listed first, it takes the name the second one gives up.
        _make(self.folder, "grab - two hands")
        _make(self.folder, "grab")
        rows = [_row(self.folder, "grab - two hands", "grab"), _row(self.folder, "grab", "grab - v1")]
        result = self._run(rows)
        self.assertEqual({"grab" + s for s in SIDECARS} | {"grab - v1" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual("grab - two hands.civitai.info", self._content("grab"))
        self.assertEqual("grab.civitai.info", self._content("grab - v1"))
        self.assertEqual([], result["skipped"])
        self.assertEqual({rows[0]["key"], rows[1]["key"]}, set(result["done"]))
        self.assertIsNone(self.journal.pending())

    def test_a_swap_goes_through_temporary_names(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
        result = self._run(rows)
        self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual("b.civitai.info", self._content("a"))
        self.assertEqual("a.civitai.info", self._content("b"))
        self.assertEqual([], result["skipped"])
        self.assertEqual(2, len(result["done"]))
        self.assertIsNone(self.journal.pending())

    def test_a_copy_of_a_file_in_a_swap_is_removed(self) -> None:
        # The removal's "to" is the file it keeps, not a name it takes: that file is moved only afterwards.
        for kept in ("a", "b"):
            with self.subTest(kept=kept):
                for stem in ("a", "b"):
                    _make(self.folder, stem)
                _make(self.folder, "copy", (".safetensors",))
                _same_weights(self.folder, kept, "copy")
                rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
                survivor = path_key(str(self.folder / (kept + ".safetensors")))
                rows.append(_row(self.folder, "copy", "copy", status="duplicate", survivorKey=survivor))
                swapped = {rows[0]["key"], rows[1]["key"]}
                result = self._run(rows, swapped, {rows[2]["key"]}, trash=_bin([]))
                self.assertEqual([], result["skipped"])
                self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
                self.assertEqual("b.civitai.info", self._content("a"))

    def test_a_ring_of_three(self) -> None:
        for stem in ("a", "b", "c"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "c"), _row(self.folder, "c", "a")]
        result = self._run(rows)
        self.assertEqual({stem + s for stem in "abc" for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("c.civitai.info", "a.civitai.info", "b.civitai.info"),
                         (self._content("a"), self._content("b"), self._content("c")))
        self.assertEqual([], result["skipped"])

    def test_a_locked_file_in_a_swap_leaves_both_names(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        real_rename = os.rename

        def fake_rename(src, dst):
            if Path(src).name == "b.safetensors":
                raise PermissionError("in use")
            return real_rename(src, dst)

        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
        with mock.patch("os.rename", side_effect=fake_rename):
            result = self._run(rows)
        self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual("a.civitai.info", self._content("a"))
        self.assertEqual("b.civitai.info", self._content("b"))
        self.assertEqual([], result["done"])
        self.assertEqual(2, len(result["skipped"]))
        self.assertIsNone(self.journal.pending())

    def test_a_swap_held_by_another_file_moves_nothing(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        (self.folder / "c.preview.png").write_text("someone else's", encoding="utf-8")
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "c")]
        result = self._run(rows)
        self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS} | {"c.preview.png"},
                         _names(self.folder))
        self.assertEqual([], result["done"])
        self.assertEqual({"target exists"}, {skip["reason"] for skip in result["skipped"]})

    def test_an_entry_that_could_not_finish_is_never_parked(self) -> None:
        # "a" could free its name for "d" only by parking, but "b" never frees its own:
        # an outsider holds "c". Nothing moves, and nothing is left under a temporary name.
        for stem in ("a", "b", "d"):
            _make(self.folder, stem)
        (self.folder / "c.preview.png").write_text("someone else's", encoding="utf-8")
        before = _names(self.folder)
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "c"), _row(self.folder, "d", "a")]
        result = self._run(rows)
        self.assertEqual(before, _names(self.folder))
        self.assertEqual([], result["done"])
        self.assertEqual(3, len(result["skipped"]))

    def test_cancel_waits_for_a_parked_swap(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]

        class Control:
            def wait_if_paused(self):
                pass

            def is_cancelled(self):
                return any(".cu-tmp-" in name for name in os.listdir(folder))

        folder = self.folder
        result = self._run(rows, control=Control())
        self.assertEqual("b.civitai.info", self._content("a"))
        self.assertEqual("a.civitai.info", self._content("b"))
        self.assertEqual(2, len(result["done"]))
        self.assertIsNone(self.journal.pending())

    def test_refuses_to_start_over_an_unfinished_run(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        with self.assertRaises(RuntimeError):
            self._run([_row(self.folder, "b", "b3")])
        self.assertTrue((self.folder / "b.safetensors").exists())

    def test_cancel_stops_between_entries(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]

        class Control:
            def __init__(self):
                self.checks = 0

            def wait_if_paused(self):
                pass

            def is_cancelled(self):
                self.checks += 1
                return self.checks > 1

        result = self._run(rows, control=Control())
        self.assertEqual({"a2" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual([rows[0]["key"]], result["done"])
        self.assertIsNone(self.journal.pending())

    def _dup_pair(self, survivor_old, survivor_new, copy_old):
        survivor = _row(self.folder, survivor_old, survivor_new)
        dup = _row(self.folder, copy_old, copy_old, status="duplicate", survivorKey=survivor["key"])
        return survivor, dup

    def test_survivor_takes_the_name_its_removed_copy_held(self) -> None:
        canonical = "fotomax - nikora hyperreal - v1 (flux)"
        _make(self.folder, "fotomax - nikra hyperreal")
        _make(self.folder, canonical)
        _same_weights(self.folder, "fotomax - nikra hyperreal", canonical)
        survivor, dup = self._dup_pair("fotomax - nikra hyperreal", canonical, canonical)

        def fake_trash(path):
            os.remove(path)

        result = self._run([survivor, dup], selected={survivor["key"]}, remove={dup["key"]}, trash=fake_trash)
        self.assertEqual({canonical + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual(
            "fotomax - nikra hyperreal.civitai.info",
            (self.folder / (canonical + ".civitai.info")).read_text(encoding="utf-8"),
        )
        self.assertEqual({survivor["key"], dup["key"]}, set(result["done"]))

    def test_survivor_is_not_renamed_onto_a_copy_that_could_not_be_removed(self) -> None:
        canonical = "fotomax - nikora hyperreal - v1 (flux)"
        _make(self.folder, "fotomax - nikra hyperreal")
        _make(self.folder, canonical)
        survivor, dup = self._dup_pair("fotomax - nikra hyperreal", canonical, canonical)

        def failing_trash(path):
            raise OSError("Recycle Bin unavailable")

        before = _names(self.folder)
        result = self._run([survivor, dup], selected={survivor["key"]}, remove={dup["key"]}, trash=failing_trash)
        self.assertEqual(before, _names(self.folder))
        self.assertEqual(canonical + ".safetensors", (self.folder / (canonical + ".safetensors")).read_text(encoding="utf-8"))
        self.assertEqual([], result["done"])
        self.assertEqual({survivor["key"], dup["key"]}, {s["entry"] for s in result["skipped"]})

    def test_duplicate_removal_spares_another_models_weights(self) -> None:
        _make(self.folder, "x")
        (self.folder / "x.ckpt").write_text("other model", encoding="utf-8")
        _make(self.folder, "y")
        _same_weights(self.folder, "x", "y")
        survivor, dup = self._dup_pair("y", "y2", "x")
        trashed = []
        self._run([survivor, dup], selected={survivor["key"]}, remove={dup["key"]}, trash=_bin(trashed))
        self.assertEqual([str(self.folder / "x.safetensors")], trashed)

    def test_missing_send2trash_fails_only_the_removal(self) -> None:
        _make(self.folder, "copy")
        _make(self.folder, "keep")
        _same_weights(self.folder, "copy", "keep")
        survivor, dup = self._dup_pair("keep", "keep2", "copy")
        with mock.patch.dict("sys.modules", {"send2trash": None}):
            result = self._run(
                [survivor, dup], selected={survivor["key"]}, remove={dup["key"]}, trash=rename_apply.send_to_trash
            )
        self.assertEqual([survivor["key"]], result["done"])
        self.assertIn("send2trash", result["skipped"][0]["reason"])
        self.assertTrue((self.folder / "copy.safetensors").exists())

    @mock.patch.object(path_identity, "CASE_SENSITIVE", False)  # Windows and macOS volumes
    def test_stranded_temp_file_keeps_the_journal(self) -> None:
        old, new = "BustlineXL - v1 (sdxl)", "bustlinexl - v1 (sdxl)"
        _make(self.folder, "good", (".safetensors", ".civitai.info"))
        _make(self.folder, old, (".safetensors",))
        real_rename = os.rename

        def fake_rename(src, dst):
            if ".cu-tmp-" in Path(src).name:
                raise PermissionError("scanner holds it")
            return real_rename(src, dst)

        rows = [_row(self.folder, "good", "good2"), _row(self.folder, old, new)]
        with mock.patch("os.rename", side_effect=fake_rename):
            result = self._run(rows)
        self.assertEqual([rows[0]["key"]], result["done"])
        (left,) = _names(self.folder) - {"good2.safetensors", "good2.civitai.info"}
        self.assertIn(".cu-tmp-", left)
        self.assertIn(left, result["skipped"][0]["reason"])
        pending = RenameJournal(self.data_dir).pending()
        self.assertIsNotNone(pending)
        # Only the stuck file stays journaled; the finished entry is out of recovery's reach.
        self.assertEqual({rows[1]["key"]}, {step["entry"] for step in pending["steps"]})

        recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({old + ".safetensors", "good2.safetensors", "good2.civitai.info"}, _names(self.folder))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def _assert_copy_kept(
        self, rows, dup, copy_files, *, remove_before_plan=(), remove_before_apply=(), select_survivor=True
    ):
        survivor = rows[0]
        for name in remove_before_plan:
            os.remove(self.folder / name)
        steps = _steps(rows, {survivor["key"]} if select_survivor else set(), {dup["key"]})
        for name in remove_before_apply:
            os.remove(self.folder / name)
        trashed = []
        result = apply_steps(steps, self.journal, trash=trashed.append)
        self.assertEqual([], trashed)
        reasons = {s["entry"]: s["reason"] for s in result["skipped"]}
        self.assertEqual("the copy that was to be kept is gone", reasons[dup["key"]])
        for name in copy_files:
            self.assertTrue((self.folder / name).exists(), name)

    def test_survivor_info_does_not_stand_in_for_its_missing_weights(self) -> None:
        for when in ("remove_before_plan", "remove_before_apply"):
            with self.subTest(when=when):
                for name in os.listdir(self.folder):
                    os.remove(self.folder / name)
                _make(self.folder, "copy")
                _make(self.folder, "keep")
                survivor, dup = self._dup_pair("keep", "keep2", "copy")
                self.journal.clear()
                self._assert_copy_kept(
                    [survivor, dup], dup, ["copy" + s for s in SIDECARS], **{when: ["keep.safetensors"]}
                )

    def test_shared_stem_copy_never_confirms_itself(self) -> None:
        for when in ("remove_before_plan", "remove_before_apply"):
            with self.subTest(when=when):
                for name in os.listdir(self.folder):
                    os.remove(self.folder / name)
                _make(self.folder, "keep")
                (self.folder / "keep.ckpt").write_text("copy", encoding="utf-8")
                survivor = _row(self.folder, "keep", "keep2")
                dup = {
                    "key": path_key(str(self.folder / "keep.ckpt")),
                    "folder": str(self.folder),
                    "oldStem": "keep",
                    "newStem": "keep",
                    "status": "duplicate",
                    "survivorKey": survivor["key"],
                }
                self.journal.clear()
                # Survivor not selected for renaming, as in the reported case.
                self._assert_copy_kept(
                    [survivor, dup], dup, ["keep.ckpt"], select_survivor=False, **{when: ["keep.safetensors"]}
                )

    def test_duplicate_without_its_survivor_row_is_reported(self) -> None:
        _make(self.folder, "copy")
        dup = _row(self.folder, "copy", "copy", status="duplicate", survivorKey="nowhere")
        trashed = []
        result = apply_steps(_steps([dup], set(), {dup["key"]}), self.journal, trash=trashed.append)
        self.assertEqual([], trashed)
        self.assertEqual([dup["key"]], [s["entry"] for s in result["skipped"]])
        self.assertEqual("the copy that was to be kept is gone", result["skipped"][0]["reason"])

    def test_copy_is_kept_when_its_survivor_is_gone(self) -> None:
        _make(self.folder, "copy")
        _make(self.folder, "keep")
        survivor, dup = self._dup_pair("keep", "keep2", "copy")
        steps = _steps([survivor, dup], {survivor["key"]}, {dup["key"]})
        for name in os.listdir(self.folder):
            if name.startswith("keep."):
                os.remove(self.folder / name)
        trashed = []
        result = apply_steps(steps, self.journal, trash=trashed.append)
        self.assertEqual([], trashed)
        reasons = {s["entry"]: s["reason"] for s in result["skipped"]}
        self.assertEqual("the copy that was to be kept is gone", reasons[dup["key"]])
        self.assertEqual({"copy" + s for s in SIDECARS}, _names(self.folder))

    def test_duplicate_removal_trashes_each_sibling(self) -> None:
        _make(self.folder, "fotomax - nikra hyperreal")
        _make(self.folder, "fotomax - nikora hyperreal")
        _same_weights(self.folder, "fotomax - nikra hyperreal", "fotomax - nikora hyperreal")
        survivor = _row(self.folder, "fotomax - nikora hyperreal", "fotomax - nikora hyperreal - v1 (flux)")
        dup = _row(
            self.folder,
            "fotomax - nikra hyperreal",
            "fotomax - nikra hyperreal",
            status="duplicate",
            survivorKey=survivor["key"],
        )
        trashed = []
        result = self._run([survivor, dup], selected={survivor["key"]}, remove={dup["key"]}, trash=_bin(trashed))
        self.assertEqual(
            sorted(str(self.folder / ("fotomax - nikra hyperreal" + s)) for s in SIDECARS), sorted(trashed)
        )
        self.assertIn(dup["key"], result["done"])
        self.assertIn(survivor["key"], result["done"])

    def test_duplicate_removal_takes_only_known_files(self) -> None:
        _make(self.folder, "keep")
        info = self.folder / "copy.civitai.info"
        preview = self.folder / "copy.preview.png"
        others = [self.folder / ("copy" + s) for s in (".zip", ".7z", ".safetensors.bak", ".onnx", ".txt")]
        for path in [info, preview] + others:
            path.write_text(path.name, encoding="utf-8")
        survivor = _row(self.folder, "keep", "keep", status="unchanged", modelPath=str(self.folder / "keep.safetensors"))
        dup = _row(self.folder, "copy", "copy", status="duplicate", survivorKey=survivor["key"],
                   key=path_key(str(info)), modelPath=str(info))
        trashed = []
        result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=_bin(trashed))
        self.assertEqual(sorted([str(info), str(preview)]), sorted(trashed))
        self.assertIn(dup["key"], result["done"])
        for path in others:
            self.assertTrue(path.exists(), path.name)

    def test_removable_copy_files(self) -> None:
        names = ["copy.civitai.info", "copy.preview.png", "copy.safetensors", "copy.zip", "copy.safetensors.bak"]
        files = [self.folder / name for name in names]
        own = self.folder / "copy.safetensors"
        keep = self.folder / "keep.safetensors"
        self.assertEqual(
            [own, self.folder / "copy.civitai.info", self.folder / "copy.preview.png"],
            removable_copy_files(files, "copy", own, keep, shares_stem=False),
        )
        # Sharing its name with the kept copy: only its own file goes.
        self.assertEqual([own], removable_copy_files(files, "copy", own, keep, shares_stem=True))

    def test_unselected_and_unchanged_rows_have_no_steps(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b", status="unchanged")]
        self.assertEqual([], _steps(rows, set(), set()))
        self.assertEqual([], _steps(rows, {rows[1]["key"]}, set()))

    # --- removing a copy only when it is byte-identical ------------------

    def _copy_and_survivor(self, copy_weights: bytes, keep_weights: bytes, copy_suffixes=SIDECARS):
        _make(self.folder, "copy", copy_suffixes)
        _make(self.folder, "keep")
        if ".safetensors" in copy_suffixes:
            (self.folder / "copy.safetensors").write_bytes(copy_weights)
        (self.folder / "keep.safetensors").write_bytes(keep_weights)
        survivor = _row(self.folder, "keep", "keep", status="unchanged")
        dup = _row(self.folder, "copy", "copy", status="duplicate", survivorKey=survivor["key"])
        return survivor, dup

    def test_identical_copy_is_removed(self) -> None:
        survivor, dup = self._copy_and_survivor(b"same weights", b"same weights")
        trashed = []
        result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=_bin(trashed))
        self.assertEqual([dup["key"]], result["done"])
        self.assertEqual(sorted(str(self.folder / ("copy" + s)) for s in SIDECARS), sorted(trashed))

    def test_copy_of_another_size_is_not_removed_and_not_hashed(self) -> None:
        survivor, dup = self._copy_and_survivor(b"short", b"much longer weights")
        trashed = []
        with mock.patch.object(rename_apply, "sha256_file", side_effect=AssertionError("hashed")):
            result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=trashed.append)
        self.assertEqual([], trashed)
        self.assertEqual([], result["done"])
        self.assertEqual(rename_apply.COPY_DIFFERS, result["skipped"][0]["reason"])

    def test_copy_with_other_bytes_of_the_same_size_is_not_removed(self) -> None:
        survivor, dup = self._copy_and_survivor(b"weights-AAAA", b"weights-BBBB")
        trashed = []
        result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=trashed.append)
        self.assertEqual([], trashed)
        self.assertEqual(rename_apply.COPY_DIFFERS, result["skipped"][0]["reason"])
        self.assertTrue((self.folder / "copy.safetensors").exists())

    def test_unreadable_survivor_refuses_the_removal(self) -> None:
        survivor, dup = self._copy_and_survivor(b"same weights", b"same weights")
        real = rename_apply.sha256_file

        def unreadable(path, **kwargs):
            if Path(path).name == "keep.safetensors":
                raise PermissionError("in use")
            return real(path, **kwargs)

        trashed = []
        with mock.patch.object(rename_apply, "sha256_file", side_effect=unreadable):
            result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=trashed.append)
        self.assertEqual([], trashed)
        self.assertIn("could not be compared", result["skipped"][0]["reason"])

    def test_metadata_only_copy_is_removed_without_hashing(self) -> None:
        survivor, dup = self._copy_and_survivor(b"", b"weights", copy_suffixes=(".civitai.info", ".preview.png"))
        dup["key"] = path_key(str(self.folder / "copy.civitai.info"))
        trashed = []
        with mock.patch.object(rename_apply, "sha256_file", side_effect=AssertionError("hashed")):
            result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=_bin(trashed))
        self.assertEqual([dup["key"]], result["done"])
        self.assertEqual(2, len(trashed))

    def test_stop_while_comparing_keeps_the_copy(self) -> None:
        survivor, dup = self._copy_and_survivor(b"same weights", b"same weights")

        class StopDuringHash:
            def __init__(self):
                self.calls = 0

            def wait_if_paused(self):
                pass

            def is_cancelled(self):
                # The check before the entry passes; the hash then sees the stop.
                self.calls += 1
                return self.calls > 1

        trashed = []
        result = self._run(
            [survivor, dup], selected=set(), remove={dup["key"]}, trash=trashed.append, control=StopDuringHash()
        )
        self.assertEqual([], trashed)
        self.assertEqual(rename_apply.COMPARE_STOPPED, result["skipped"][0]["reason"])

    def test_finish_compares_before_removing(self) -> None:
        survivor, dup = self._copy_and_survivor(b"weights-AAAA", b"weights-BBBB")
        steps = _steps([survivor, dup], set(), {dup["key"]})
        self.journal.begin(steps)
        trashed = []
        result = recover(RenameJournal(self.data_dir), "finish", trash=trashed.append)
        self.assertEqual([], trashed)
        self.assertEqual(rename_apply.COPY_DIFFERS, result["skipped"][0]["reason"])

    # --- identity at plan time (stale dry runs) --------------------------

    def test_own_file_renamed_outside_the_panel_skips_the_entry(self) -> None:
        _make(self.folder, "a")
        row = _row(self.folder, "a", "b", modelPath=str(self.folder / "a.safetensors"))
        os.rename(self.folder / "a.safetensors", self.folder / "elsewhere.safetensors")
        steps, skipped = plan([row], {row["key"]}, set())
        self.assertEqual([], steps)
        self.assertEqual([row["key"]], [s["entry"] for s in skipped])
        self.assertEqual(rename_apply.OWN_FILE_GONE, skipped[0]["reason"])

    def test_changed_size_since_the_dry_run_skips_the_entry(self) -> None:
        _make(self.folder, "a")
        row = _row(self.folder, "a", "b", modelPath=str(self.folder / "a.safetensors"))
        row.update(file_identity(self.folder / "a.safetensors"))
        (self.folder / "a.safetensors").write_text("a different model", encoding="utf-8")
        steps, skipped = plan([row], {row["key"]}, set())
        self.assertEqual([], steps)
        self.assertEqual(rename_apply.CHANGED_SINCE_DRY_RUN, skipped[0]["reason"])

    def test_another_model_moved_into_the_old_name_is_not_renamed(self) -> None:
        # R renamed away by one apply, P renamed into R's old name by another:
        # the old dry run's R row now names P's files.
        _make(self.folder, "r")
        r_row = _row(self.folder, "r", "r-new", modelPath=str(self.folder / "r.safetensors"))
        r_row.update(file_identity(self.folder / "r.safetensors"))
        for suffix in SIDECARS:
            os.rename(self.folder / ("r" + suffix), self.folder / ("r-new" + suffix))
        _make(self.folder, "p")
        old = os.stat(self.folder / "p.safetensors")
        os.utime(self.folder / "p.safetensors", ns=(old.st_atime_ns, old.st_mtime_ns + 5_000_000_000))
        for suffix in SIDECARS:
            os.rename(self.folder / ("p" + suffix), self.folder / ("r" + suffix))
        # Same size on purpose ("p.safetensors" vs "r.safetensors"): only the time tells them apart.
        self.assertEqual(r_row["fileSize"], os.stat(self.folder / "r.safetensors").st_size)
        before = _names(self.folder)
        result = self._run([r_row])
        self.assertEqual(before, _names(self.folder))
        self.assertEqual([], result["done"])
        self.assertEqual(rename_apply.CHANGED_SINCE_DRY_RUN, result["skipped"][0]["reason"])

    def test_unchanged_file_with_identity_is_renamed(self) -> None:
        _make(self.folder, "a")
        row = _row(self.folder, "a", "b", modelPath=str(self.folder / "a.safetensors"))
        row.update(file_identity(self.folder / "a.safetensors"))
        result = self._run([row])
        self.assertEqual([row["key"]], result["done"])
        self.assertEqual({"b" + s for s in SIDECARS}, _names(self.folder))

    def test_selected_key_without_steps_is_reported(self) -> None:
        gone = self.folder / "gone"
        row = _row(gone, "a", "b")
        steps, skipped = plan([row], {row["key"], "not-a-row"}, set())
        self.assertEqual([], steps)
        reasons = {s["entry"]: s["reason"] for s in skipped}
        self.assertEqual(rename_apply.OWN_FILE_GONE, reasons[row["key"]])
        self.assertEqual(rename_apply.NOT_A_RENAME, reasons["not-a-row"])

    def test_chosen_duplicate_with_nothing_left_is_reported(self) -> None:
        _make(self.folder, "keep")
        survivor = _row(self.folder, "keep", "keep2")
        dup = _row(self.folder, "copy", "copy", status="duplicate", survivorKey=survivor["key"])
        steps, skipped = plan([survivor, dup], set(), {dup["key"]})
        self.assertEqual([], steps)
        self.assertEqual([(dup["key"], rename_apply.OWN_FILE_GONE)], [(s["entry"], s["reason"]) for s in skipped])

    def test_shared_stem_copy_renamed_with_its_survivor_is_reported(self) -> None:
        _make(self.folder, "keep")
        (self.folder / "keep.ckpt").write_text("copy", encoding="utf-8")
        survivor = _row(self.folder, "keep", "keep2")
        dup = {
            "key": path_key(str(self.folder / "keep.ckpt")),
            "folder": str(self.folder),
            "oldStem": "keep",
            "newStem": "keep",
            "status": "duplicate",
            "survivorKey": survivor["key"],
        }
        steps, skipped = plan([survivor, dup], {survivor["key"]}, {dup["key"]})
        self.assertEqual({"rename"}, {s["kind"] for s in steps})
        self.assertEqual([(dup["key"], rename_apply.SHARES_SURVIVOR_NAME)], [(s["entry"], s["reason"]) for s in skipped])
        result = self._run([survivor, dup], selected={survivor["key"]}, remove={dup["key"]})
        self.assertIn(dup["key"], [s["entry"] for s in result["skipped"]])

    # --- recovery of deletions, trash that leaves the file, undo order ---

    def test_finish_after_a_crash_in_a_deletion_removes_it(self) -> None:
        _make(self.folder, "unwanted")
        row = _row(self.folder, "unwanted", "unwanted")
        steps, _skipped = plan([row], set(), set(), {row["key"]})
        self.journal.begin(steps)  # crashed before the first file went
        trashed = []
        result = recover(RenameJournal(self.data_dir), "finish", trash=_bin(trashed))
        self.assertEqual([], result["skipped"])
        self.assertEqual([row["key"]], result["done"])
        self.assertEqual(set(), _names(self.folder))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_weights_still_there_after_trash_keep_their_sidecars(self) -> None:
        _make(self.folder, "unwanted")
        row = _row(self.folder, "unwanted", "unwanted")
        trashed = []
        steps, _skipped = plan([row], set(), set(), {row["key"]})
        # send2trash returned, but the file ComfyUI has loaded is still there.
        result = apply_steps(steps, self.journal, trash=trashed.append)
        self.assertEqual([str(self.folder / "unwanted.safetensors")], trashed)
        self.assertEqual([], result["done"])
        self.assertEqual([rename_apply.STILL_THERE], [s["reason"] for s in result["skipped"]])
        self.assertEqual({"unwanted" + s for s in SIDECARS}, _names(self.folder))

    def _deletion_then_crash(self, trash):
        """A deletion applied with ``trash``, then a crash before the rename after it."""
        _make(self.folder, "unwanted")
        _make(self.folder, "a")
        gone, renamed = _row(self.folder, "unwanted", "unwanted"), _row(self.folder, "a", "a2")
        steps, _skipped = plan([gone, renamed], {renamed["key"]}, set(), {gone["key"]})

        def progress(current, total, message):
            raise RuntimeError("ComfyUI stopped")

        with self.assertRaises(RuntimeError):
            apply_steps(steps, self.journal, trash=trash, progress=progress)
        return recover(RenameJournal(self.data_dir), "undo")

    def test_undo_does_not_say_a_removal_given_up_is_in_the_recycle_bin(self) -> None:
        # send2trash returned with the weights still there: nothing went to the Recycle Bin.
        result = self._deletion_then_crash([].append)
        self.assertNotIn(rename_apply.IN_RECYCLE_BIN, {s["reason"] for s in result["skipped"]})
        self.assertEqual({"unwanted" + s for s in SIDECARS} | {"a" + s for s in SIDECARS}, _names(self.folder))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_names_only_the_removed_files_of_a_half_removal(self) -> None:
        trashed = []
        binned = _bin(trashed)

        def weights_only(path):
            if not path.endswith(".safetensors"):
                raise OSError("the Recycle Bin refused it")
            binned(path)

        result = self._deletion_then_crash(weights_only)
        self.assertEqual(
            [(str(self.folder / "unwanted.safetensors"), rename_apply.IN_RECYCLE_BIN)],
            [(s["path"], s["reason"]) for s in result["skipped"]],
        )

    def test_undo_of_a_finished_removal_still_points_at_the_recycle_bin(self) -> None:
        trashed = []
        result = self._deletion_then_crash(_bin(trashed))
        self.assertEqual(
            {str(self.folder / ("unwanted" + s)) for s in SIDECARS},
            {s["path"] for s in result["skipped"] if s["reason"] == rename_apply.IN_RECYCLE_BIN},
        )

    def test_finish_stops_at_weights_still_there(self) -> None:
        _make(self.folder, "unwanted")
        row = _row(self.folder, "unwanted", "unwanted")
        steps, _skipped = plan([row], set(), set(), {row["key"]})
        self.journal.begin(steps)
        trashed = []
        result = recover(RenameJournal(self.data_dir), "finish", trash=trashed.append)
        self.assertEqual([str(self.folder / "unwanted.safetensors")], trashed)
        self.assertEqual([rename_apply.STILL_THERE], [s["reason"] for s in result["skipped"]])
        self.assertEqual({"unwanted" + s for s in SIDECARS}, _names(self.folder))
        self.assertIsNotNone(RenameJournal(self.data_dir).pending())

    def _crash_after(self, rows, entries: int):
        def progress(current, total, message):
            if current == entries:
                raise RuntimeError("ComfyUI stopped")

        with self.assertRaises(RuntimeError):
            self._run(rows, progress=progress)

    def test_undo_of_a_chain_goes_back_last_first(self) -> None:
        # "b" gives up its name for "a": undo must move "a" back before "b" can go back.
        for stem in ("a", "b", "d"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "c"), _row(self.folder, "d", "d2")]
        self._crash_after(rows, 2)
        self.assertEqual("a.civitai.info", self._content("b"))
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({stem + s for stem in "abd" for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("a.civitai.info", "b.civitai.info"), (self._content("a"), self._content("b")))
        self.assertEqual({rows[0]["key"], rows[1]["key"]}, set(result["done"]))
        self.assertEqual([], result["skipped"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_of_a_swap_puts_both_back(self) -> None:
        for stem in ("a", "b", "d"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a"), _row(self.folder, "d", "d2")]
        self._crash_after(rows, 2)
        self.assertEqual("b.civitai.info", self._content("a"))
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({stem + s for stem in "abd" for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("a.civitai.info", "b.civitai.info"), (self._content("a"), self._content("b")))
        self.assertEqual({rows[0]["key"], rows[1]["key"]}, set(result["done"]))
        self.assertEqual([], result["skipped"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_of_a_ring_of_three(self) -> None:
        for stem in ("a", "b", "c", "d"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "c"), _row(self.folder, "c", "a"),
                _row(self.folder, "d", "d2")]
        self._crash_after(rows, 3)
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({stem + s for stem in "abcd" for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("a.civitai.info", "b.civitai.info", "c.civitai.info"),
                         (self._content("a"), self._content("b"), self._content("c")))
        self.assertEqual([], result["skipped"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_never_swaps_a_swap_that_did_not_happen(self) -> None:
        # Both sides of the swap failed (a locked file) and were put back; then a crash.
        for stem in ("a", "b", "d"):
            _make(self.folder, stem)
        real_rename = os.rename

        def fake_rename(src, dst):
            if Path(src).name == "b.safetensors":
                raise PermissionError("in use")
            return real_rename(src, dst)

        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a"), _row(self.folder, "d", "d2")]
        with mock.patch("os.rename", side_effect=fake_rename):
            self._crash_after(rows, 2)
        before = _names(self.folder)
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual(before, _names(self.folder))
        self.assertEqual(("a.civitai.info", "b.civitai.info"), (self._content("a"), self._content("b")))
        self.assertEqual([], result["skipped"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_keeps_a_file_whose_old_name_is_taken(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after(rows, 1)
        (self.folder / "a.safetensors").write_text("someone else's", encoding="utf-8")
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual([(rows[0]["key"], rename_apply.OLD_NAME_TAKEN)],
                         [(s["entry"], s["reason"]) for s in result["skipped"]])
        self.assertEqual([], result["done"])
        self.assertEqual({"a2.safetensors", "a.safetensors", "a.civitai.info", "a.preview.png"}
                         | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual("someone else's", (self.folder / "a.safetensors").read_text(encoding="utf-8"))
        pending = RenameJournal(self.data_dir).pending()
        self.assertIsNotNone(pending, "a file still under its new name must stay journaled")
        self.assertEqual({rows[0]["key"]}, {s["entry"] for s in pending["steps"]})
        # Once the name is free again, undo finishes the job.
        os.remove(self.folder / "a.safetensors")
        second = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual([], second["skipped"])
        self.assertEqual({"a" + s for s in SIDECARS} | {"b" + s for s in SIDECARS}, _names(self.folder))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_finish_after_an_undo_that_found_the_old_name_taken(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after(rows, 1)
        (self.folder / "a.safetensors").write_text("someone else's", encoding="utf-8")
        recover(RenameJournal(self.data_dir), "undo")
        result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual([], result["skipped"])
        self.assertEqual({"a2" + s for s in SIDECARS} | {"b" + s for s in SIDECARS} | {"a.safetensors"},
                         _names(self.folder))
        self.assertEqual("someone else's", (self.folder / "a.safetensors").read_text(encoding="utf-8"))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    # --- an entry half moved -----------------------------------------------

    def _half_moved(self):
        """The preview is locked, and so are the weights by the time they should go back."""
        _make(self.folder, "old")
        rows = [_row(self.folder, "old", "new")]
        real_rename = os.rename

        def locked(src, dst):
            if Path(src).name in ("old.preview.png", "new.safetensors"):
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            result = self._run(rows)
        self.assertEqual({"new.safetensors", "old.civitai.info", "old.preview.png"}, _names(self.folder))
        self.assertEqual([], result["done"])
        self.assertIn("could not undo", result["skipped"][0]["reason"])
        pending = RenameJournal(self.data_dir).pending()
        self.assertIsNotNone(pending, "an entry half moved must stay journaled")
        self.assertEqual(3, len(pending["steps"]))
        return rows[0]["key"]

    def test_an_entry_that_could_not_go_back_can_be_undone(self) -> None:
        key = self._half_moved()
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({"old" + s for s in SIDECARS}, _names(self.folder))
        self.assertEqual(([key], []), (result["done"], result["skipped"]))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_an_entry_that_could_not_go_back_can_be_finished_with_its_sidecars(self) -> None:
        key = self._half_moved()
        (self.folder / "old.safetensors").write_text("another model", encoding="utf-8")
        result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual({"new" + s for s in SIDECARS} | {"old.safetensors"}, _names(self.folder))
        self.assertEqual(([key], []), (result["done"], result["skipped"]))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_a_parked_entry_that_could_not_go_back_stays_journaled(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        real_rename = os.rename

        def locked(src, dst):
            # "b" never moves, and one parked file of "a" is held when it should go back.
            if Path(src).name == "b.safetensors" or (Path(src).name.startswith("b.cu-tmp-") and "info" in str(src)):
                raise PermissionError("in use")
            return real_rename(src, dst)

        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
        with mock.patch("os.rename", side_effect=locked):
            self._run(rows)
        self.assertEqual(1, sum(".cu-tmp-" in name for name in _names(self.folder)))
        self.assertIsNotNone(RenameJournal(self.data_dir).pending())
        recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual({stem + s for stem in "ab" for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("a.civitai.info", "b.civitai.info"), (self._content("a"), self._content("b")))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    # --- finishing a swap --------------------------------------------------

    def test_finish_runs_a_swap_that_had_not_started(self) -> None:
        for stem in ("z", "a", "b", "c"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "z", "z2"), _row(self.folder, "a", "b"), _row(self.folder, "b", "a"),
                _row(self.folder, "c", "c2")]
        self._crash_after_first_entry(rows)
        result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual([], result["skipped"])
        self.assertEqual({row["key"] for row in rows[1:]}, set(result["done"]))
        self.assertEqual({stem + s for stem in ("z2", "a", "b", "c2") for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("b.civitai.info", "a.civitai.info"), (self._content("a"), self._content("b")))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_finish_of_a_swap_with_a_locked_file_leaves_both_names(self) -> None:
        for stem in ("z", "a", "b"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "z", "z2"), _row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
        self._crash_after_first_entry(rows)
        real_rename = os.rename

        def locked(src, dst):
            if Path(src).name == "b.safetensors":
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual({rows[1]["key"], rows[2]["key"]}, {s["entry"] for s in result["skipped"]})
        self.assertEqual(("a.civitai.info", "b.civitai.info"), (self._content("a"), self._content("b")))
        self.assertFalse(any(".cu-tmp-" in name for name in _names(self.folder)))
        second = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual([], second["skipped"])
        self.assertEqual(("b.civitai.info", "a.civitai.info"), (self._content("a"), self._content("b")))

    def test_a_swap_half_finished_twice_can_still_be_finished(self) -> None:
        # The partner is done and out of the journal; one file of the other entry stays held.
        for stem in ("a", "b"):
            _make(self.folder, stem)
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
        real_rename = os.rename

        def locked(src, dst):
            if ".cu-tmp-" in str(src) and "preview" in str(src):
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            self._run(rows)
            for _again in range(2):
                self.assertNotEqual([], recover(RenameJournal(self.data_dir), "finish")["skipped"])
        result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual([], result["skipped"])
        self.assertEqual({stem + s for stem in "ab" for s in SIDECARS}, _names(self.folder))
        self.assertEqual(("b.civitai.info", "a.civitai.info"), (self._content("a"), self._content("b")))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    # --- the journal's two files -------------------------------------------

    def test_a_stop_at_any_moment_can_be_finished_or_undone(self) -> None:
        # Every change on disk in turn: journal writes, marks and the renames themselves.
        for action in ("finish", "undo"):
            count = 1
            while self._stop_and_recover([count], [action]):
                count += 1
            self.assertGreater(count, 15)

    def test_a_recovery_stopped_at_any_moment_can_be_finished_or_undone(self) -> None:
        middle_of_the_swap = 13  # one file of "a" is under its new name, the other under a temporary one
        for first in ("finish", "undo"):
            for action in ("finish", "undo"):
                count = 1
                while self._stop_and_recover([middle_of_the_swap, count], [first, action]):
                    count += 1
                self.assertGreater(count, 5)

    def _stop_and_recover(self, stops: list, actions: list) -> bool:
        """A run and its recoveries, each but the last stopped at its count. False once a stop comes too late."""
        with self.subTest(stops=stops, actions=actions), tempfile.TemporaryDirectory() as tmpdir:
            folder, data_dir = Path(tmpdir) / "loras", Path(tmpdir) / "data"
            folder.mkdir()
            data_dir.mkdir()
            renames = {"z": "z2", "a": "b", "b": "a"}
            suffixes = SIDECARS[:2]
            for stem in renames:
                _make(folder, stem, suffixes)
            rows = [_row(folder, old, new) for old, new in renames.items()]
            steps = _steps(rows, {row["key"] for row in rows}, set())
            runs = [lambda: apply_steps(steps, RenameJournal(data_dir))]
            runs += [lambda action=action: recover(RenameJournal(data_dir), action) for action in actions[:-1]]
            stopped = False
            for run, count in zip(runs, stops):
                stopped = False
                with _stop_at(count):
                    try:
                        run()
                    except _Stopped:
                        stopped = True
            journal = RenameJournal(data_dir)
            pending = journal.pending() is not None
            result = recover(journal, actions[-1])
            self.assertEqual([], result["skipped"])
            self.assertIsNone(RenameJournal(data_dir).pending())
            contents = {path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()}
            old = {stem + s: stem + s for stem in renames for s in suffixes}
            new = {to + s: stem + s for stem, to in renames.items() for s in suffixes}
            if pending:
                self.assertEqual(old if actions[-1] == "undo" else new, contents)
            else:
                self.assertIn(contents, (old, new))  # stopped before the first rename, or once all was done
            return stopped

    def _journal_of_1_3_1(self) -> None:
        """What 1.3.1 leaves when it stops between two entries: one file, the marks in its steps."""
        for stem in ("a2", "b"):
            for suffix in SIDECARS:
                (self.folder / (stem + suffix)).write_text(stem[0] + suffix, encoding="utf-8")
        steps = []
        for stem in "ab":
            for suffix in SIDECARS:
                step = {"kind": "rename", "from": str(self.folder / (stem + suffix)),
                        "to": str(self.folder / (stem + "2" + suffix)), "entry": stem, "suffix": suffix, "done": stem == "a"}
                steps.append(dict(step, applied=True) if stem == "a" else step)
        payload = {"runId": "0123456789abcdef0123456789abcdef", "startedAt": "2026-12-01T10:00:00+00:00",
                   "dryRunJobId": "dry-1", "steps": steps}
        (self.data_dir / "rename_journal.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    def test_a_journal_of_1_3_1_can_be_finished(self) -> None:
        self._journal_of_1_3_1()
        result = recover(RenameJournal(self.data_dir), "finish")
        self.assertEqual((["b"], []), (result["done"], result["skipped"]))
        self.assertEqual({stem + s for stem in ("a2", "b2") for s in SIDECARS}, _names(self.folder))
        self.assertEqual([], os.listdir(self.data_dir))

    def test_a_journal_of_1_3_1_can_be_undone(self) -> None:
        self._journal_of_1_3_1()
        result = recover(RenameJournal(self.data_dir), "undo")
        self.assertEqual((["a"], []), (result["done"], result["skipped"]))
        self.assertEqual({stem + s for stem in "ab" for s in SIDECARS}, _names(self.folder))
        self.assertEqual([], os.listdir(self.data_dir))

    def test_recovery_does_not_list_the_folder_for_every_file(self) -> None:
        rows = []
        for n in range(12):
            _make(self.folder, f"m{n}")
            rows.append(_row(self.folder, f"m{n}", f"n{n}"))
        for action in ("finish", "undo"):
            self.journal.begin(_steps(rows, {row["key"] for row in rows}, set()))
            with mock.patch("os.listdir", side_effect=AssertionError("listed")):
                recover(self.journal, action)
            self.assertIsNone(self.journal.pending())
            if action == "finish":
                rows = [_row(self.folder, f"n{n}", f"m{n}") for n in range(12)]

    # --- a copy that is no second copy -------------------------------------

    def _link_file(self, target: str, link: str) -> None:
        try:
            os.symlink(target, self.folder / link)
        except (OSError, NotImplementedError):
            self.skipTest("this system makes no file links here")

    def test_the_file_a_kept_link_points_at_is_not_removed(self) -> None:
        (self.folder / "copy.safetensors").write_bytes(b"weights")
        self._link_file("copy.safetensors", "keep.safetensors")
        survivor, dup = self._dup_pair("keep", "keep", "copy")
        survivor["status"] = "unchanged"
        result = self._run([survivor, dup], selected=set(), remove={dup["key"]})
        self.assertEqual([rename_apply.SAME_FILE], [s["reason"] for s in result["skipped"]])
        self.assertEqual(b"weights", (self.folder / "keep.safetensors").read_bytes())
        # The same on Finish.
        self.journal.begin(_steps([survivor, dup], set(), {dup["key"]}))
        result = recover(self.journal, "finish", trash=_NoTrash())
        self.assertEqual([rename_apply.SAME_FILE], [s["reason"] for s in result["skipped"]])

    def test_a_link_to_the_kept_file_can_go(self) -> None:
        (self.folder / "keep.safetensors").write_bytes(b"weights")
        self._link_file("keep.safetensors", "copy.safetensors")
        survivor, dup = self._dup_pair("keep", "keep", "copy")
        survivor["status"] = "unchanged"
        trashed = []
        result = self._run([survivor, dup], selected=set(), remove={dup["key"]}, trash=_bin(trashed))
        self.assertEqual([dup["key"]], result["done"])
        self.assertEqual({"keep.safetensors"}, _names(self.folder))

    def test_a_copy_stays_when_the_kept_link_points_at_a_file_that_goes(self) -> None:
        for name in ("copy", "other"):
            (self.folder / (name + ".safetensors")).write_bytes(b"weights")
        self._link_file("other.safetensors", "keep.safetensors")
        survivor, dup = self._dup_pair("keep", "keep", "copy")
        survivor["status"] = "unchanged"
        other = _row(self.folder, "other", "other")
        steps, _skipped = plan([survivor, dup, other], set(), {dup["key"]}, {other["key"]})
        trashed = []
        result = apply_steps(steps, self.journal, trash=_bin(trashed))
        self.assertEqual([rename_apply.SURVIVOR_GONE], [s["reason"] for s in result["skipped"]])
        self.assertEqual([str(self.folder / "other.safetensors")], trashed)
        self.assertTrue((self.folder / "copy.safetensors").exists())

    def test_the_same_file_through_a_linked_folder_is_not_removed(self) -> None:
        (self.folder / "m.safetensors").write_bytes(b"weights")
        linked = self.folder.parent / "linked"
        _link_folder(self, self.folder, linked)
        survivor = _row(linked, "m", "m", status="unchanged")
        dup = _row(self.folder, "m", "m", status="duplicate", survivorKey=survivor["key"])
        result = self._run([survivor, dup], selected=set(), remove={dup["key"]})
        self.assertEqual([rename_apply.SAME_FILE], [s["reason"] for s in result["skipped"]])
        self.assertTrue((self.folder / "m.safetensors").exists())

    # --- new names that are not bare file names --------------------------

    def test_a_new_name_that_leaves_the_folder_is_refused(self) -> None:
        inner = self.folder / "inner"
        inner.mkdir()
        bad = ["..\\..\\x", "../x", "sub/x", "sub\\x", "..", ".", "d:x", "con", "x.", "x ", "tab\there"]
        rows = []
        for n, new in enumerate(bad):
            _make(inner, f"m{n}")
            rows.append(_row(inner, f"m{n}", new))
        before = _names(inner)
        steps, skipped = plan(rows, {row["key"] for row in rows}, set())
        self.assertEqual([], steps)
        self.assertEqual({row["key"] for row in rows}, {s["entry"] for s in skipped})
        self.assertEqual({rename_apply.UNSAFE_NEW_NAME}, {s["reason"] for s in skipped})
        result = self._run(rows)
        self.assertEqual([], result["done"])
        self.assertEqual(before, _names(inner))
        self.assertEqual({"inner"}, _names(self.folder))

    def test_a_row_with_a_blocking_flag_is_refused(self) -> None:
        for flag in ("forbidden:title", "exists", "collision", "empty:creator"):
            with self.subTest(flag=flag):
                _make(self.folder, "a")
                row = _row(self.folder, "a", "b", flags=[flag])
                steps, skipped = plan([row], {row["key"]}, set())
                self.assertEqual([], steps)
                self.assertEqual([(row["key"], rename_apply.BLOCKED_NEW_NAME)],
                                 [(s["entry"], s["reason"]) for s in skipped])
        # A warning flag does not block.
        row = _row(self.folder, "a", "maker - title - v1.5 (sdxl)", flags=["maker-unknown", "invented:v1.5"])
        self.assertEqual(3, len(plan([row], {row["key"]}, set())[0]))

    def test_refresh_sidecar_title(self) -> None:
        info = self.folder / "a.civitai.info"
        info.write_text(json.dumps({"id": 1, "model": {"name": "old", "type": "LORA"}}), encoding="utf-8")
        refresh_sidecar_title(info, "New Title")
        saved = json.loads(info.read_text(encoding="utf-8"))
        self.assertEqual({"name": "New Title", "type": "LORA"}, saved["model"])
        self.assertEqual(1, saved["id"])


if __name__ == "__main__":
    unittest.main()


class RenameLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.folder = root / "loras"
        self.folder.mkdir()
        self.data_dir = root / "data"
        self.data_dir.mkdir()
        self.journal = RenameJournal(self.data_dir)
        self.log = RenameLog(self.data_dir)

    def lines(self) -> list:
        path = self.data_dir / "rename_log.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def _apply(self, rows, selected, remove=(), **kwargs):
        steps = _steps(rows, set(selected), set(remove))
        kwargs.setdefault("trash", _NoTrash())
        return apply_steps(steps, self.journal, log=self.log, dry_run_job_id="dry-1", **kwargs)

    def test_each_renamed_file_gets_a_line(self) -> None:
        _make(self.folder, "old")
        self._apply([_row(self.folder, "old", "new")], {_row(self.folder, "old", "new")["key"]})
        lines = self.lines()
        self.assertEqual(
            sorted((str(self.folder / ("old" + s)), str(self.folder / ("new" + s))) for s in SIDECARS),
            sorted((line["from"], line["to"]) for line in lines),
        )
        for line in lines:
            self.assertEqual({"time", "runId", "dryRunJobId", "kind", "from", "to"}, set(line))
            self.assertEqual(("rename", "dry-1"), (line["kind"], line["dryRunJobId"]))
            self.assertTrue(line["time"].endswith("+00:00"))
        self.assertEqual(1, len({line["runId"] for line in lines}))
        self.assertTrue(lines[0]["runId"])

    def test_a_swap_logs_each_file_once_under_its_real_names(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "b"), _row(self.folder, "b", "a")]
        self._apply(rows, {row["key"] for row in rows})
        expected = sorted(
            (str(self.folder / (old + s)), str(self.folder / (new + s))) for old, new in (("a", "b"), ("b", "a"))
            for s in SIDECARS
        )
        self.assertEqual(expected, sorted((line["from"], line["to"]) for line in self.lines()))

    def test_a_second_apply_appends(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        for old in ("a", "b"):
            row = _row(self.folder, old, old + "2")
            self._apply([row], {row["key"]})
        lines = self.lines()
        self.assertEqual(6, len(lines))
        self.assertEqual(2, len({line["runId"] for line in lines}))

    def test_removed_copy_lines_name_the_kept_file(self) -> None:
        _make(self.folder, "copy")
        _make(self.folder, "keep")
        _same_weights(self.folder, "copy", "keep")
        survivor = _row(self.folder, "keep", "keep", status="unchanged", modelPath=str(self.folder / "keep.safetensors"))
        dup = _row(self.folder, "copy", "copy", status="duplicate", survivorKey=survivor["key"])
        trashed = []
        self._apply([survivor, dup], set(), {dup["key"]}, trash=_bin(trashed))
        self.assertEqual(3, len(trashed))
        lines = self.lines()
        self.assertEqual({"trash"}, {line["kind"] for line in lines})
        self.assertEqual(sorted(trashed), sorted(line["from"] for line in lines))
        self.assertEqual({str(self.folder / "keep.safetensors")}, {line["to"] for line in lines})

    def test_an_entry_that_failed_is_not_logged(self) -> None:
        _make(self.folder, "old")
        (self.folder / "new.civitai.info").write_text("taken", encoding="utf-8")
        row = _row(self.folder, "old", "new")
        self._apply([row], {row["key"]})
        self.assertEqual([], self.lines())

    def _crash_after_first_entry(self, rows):
        def progress(current, total, message):
            raise RuntimeError("ComfyUI stopped")

        with self.assertRaises(RuntimeError):
            self._apply(rows, {row["key"] for row in rows}, progress=progress)

    def test_finish_logs_the_rest_with_the_same_run(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        self.assertEqual({str(self.folder / ("a2" + s)) for s in SIDECARS}, {line["to"] for line in self.lines()})
        recover(RenameJournal(self.data_dir), "finish", log=self.log)
        lines = self.lines()
        self.assertEqual(
            {str(self.folder / (stem + s)) for stem in ("a2", "b2") for s in SIDECARS}, {line["to"] for line in lines}
        )
        self.assertEqual({"dry-1"}, {line["dryRunJobId"] for line in lines})
        self.assertEqual(1, len({line["runId"] for line in lines}))

    def test_undo_logs_the_renames_it_reverses(self) -> None:
        _make(self.folder, "a")
        _make(self.folder, "b")
        rows = [_row(self.folder, "a", "a2"), _row(self.folder, "b", "b2")]
        self._crash_after_first_entry(rows)
        recover(RenameJournal(self.data_dir), "undo", log=self.log)
        undone = [line for line in self.lines() if line["kind"] == "undo"]
        self.assertEqual(
            sorted((str(self.folder / ("a2" + s)), str(self.folder / ("a" + s))) for s in SIDECARS),
            sorted((line["from"], line["to"]) for line in undone),
        )

    def test_a_failing_log_write_does_not_fail_the_apply(self) -> None:
        (self.data_dir / "rename_log.jsonl").mkdir()  # cannot be opened as a file
        _make(self.folder, "old")
        row = _row(self.folder, "old", "new")
        with mock.patch("builtins.print") as printed:
            result = self._apply([row], {row["key"]})
        self.assertEqual([row["key"]], result["done"])
        self.assertEqual({"new" + s for s in SIDECARS}, _names(self.folder))
        self.assertIn("rename log", printed.call_args[0][0])

    def test_a_failing_log_warns_once_per_apply(self) -> None:
        (self.data_dir / "rename_log.jsonl").mkdir()
        rows = []
        for old in ("a", "b", "c"):
            _make(self.folder, old)
            rows.append(_row(self.folder, old, old + "2"))
        with mock.patch("builtins.print") as printed:
            result = self._apply(rows, {row["key"] for row in rows})
        self.assertEqual(3, len(result["done"]))
        self.assertEqual(1, printed.call_count)


class FolderTests(unittest.TestCase):
    """Files moving to a folder named after their tag: it is made when missing, and the old
    folder goes once only empty folders are left in it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.root = base / "loras"  # the model root
        self.old = self.root / "zit"
        self.new = self.root / "z-image-turbo"
        self.old.mkdir(parents=True)
        self.data_dir = base / "data"
        self.data_dir.mkdir()
        self.journal = RenameJournal(self.data_dir)

    def _moving(self, *titles: str) -> list:
        rows = []
        for title in titles:
            _make(self.old, title + " (zit)")
            rows.append(_row(self.old, title + " (zit)", title + " (z-image-turbo)", newFolder=str(self.new)))
        return rows

    def _along(self, stem: str) -> dict:
        """A file the renamer does not name, moving with its folder under its own name."""
        _make(self.old, stem)
        return _row(self.old, stem, stem, newFolder=str(self.new), changed=["folder"])

    def _apply(self, rows, **kwargs):
        steps, _skipped = plan(rows, {row["key"] for row in rows}, set())
        kwargs.setdefault("trash", _NoTrash())
        kwargs.setdefault("roots", [self.root])
        return apply_steps(steps, self.journal, **kwargs)

    @staticmethod
    def _files(*stems: str) -> set:
        return {stem + suffix for stem in stems for suffix in SIDECARS}

    def test_a_move_into_a_missing_folder_creates_it(self) -> None:
        rows = self._moving("maker - a", "maker - b")
        self.assertFalse(self.new.exists())
        result = self._apply(rows)
        self.assertEqual([row["key"] for row in rows], result["done"])
        self.assertEqual([], result["skipped"])
        self.assertEqual(self._files("maker - a (z-image-turbo)", "maker - b (z-image-turbo)"), _names(self.new))
        self.assertEqual("maker - a (zit).civitai.info", (self.new / "maker - a (z-image-turbo).civitai.info").read_text(
            encoding="utf-8"))
        self.assertIsNone(self.journal.pending())

    def test_the_old_folder_goes_when_only_empty_subfolders_are_left(self) -> None:
        rows = self._moving("maker - a") + [self._along("my own training")]
        (self.old / "GR" / "older").mkdir(parents=True)
        result = self._apply(rows)
        self.assertEqual(2, len(result["done"]))
        self.assertFalse(self.old.exists())
        self.assertEqual({"z-image-turbo"}, _names(self.root))
        self.assertEqual(self._files("maker - a (z-image-turbo)", "my own training"), _names(self.new))

    def test_the_old_folder_stays_when_something_else_is_in_it(self) -> None:
        rows = self._moving("maker - a")
        (self.old / "notes.txt").write_text("mine", encoding="utf-8")
        (self.old / "GR").mkdir()
        result = self._apply(rows)
        self.assertEqual(1, len(result["done"]))
        # The folder stays whole: its empty subfolder too.
        self.assertEqual({"notes.txt", "GR"}, _names(self.old))
        self.assertEqual(self._files("maker - a (z-image-turbo)"), _names(self.new))

    def test_the_old_folder_stays_when_a_subfolder_holds_a_file(self) -> None:
        rows = self._moving("maker - a")
        (self.old / "GR").mkdir()
        _make(self.old / "GR", "maker - g (zit)")
        self._apply(rows)
        self.assertEqual({"GR"}, _names(self.old))
        self.assertEqual(self._files("maker - g (zit)"), _names(self.old / "GR"))

    def test_a_model_root_is_never_removed(self) -> None:
        rows = self._moving("maker - a")
        result = self._apply(rows, roots=[self.old])
        self.assertEqual(1, len(result["done"]))
        self.assertTrue(self.old.is_dir())
        self.assertEqual(set(), _names(self.old))
        # Nor a folder above one (here its only content), nor a root given as one of the folders.
        nested = self.old / "nested"
        nested.mkdir()
        self.assertEqual([], rename_apply.remove_emptied_folders([self.old, nested], keep=[nested]))
        self.assertTrue(nested.is_dir())
        self.assertEqual([], rename_apply.remove_emptied_folders([nested], keep=[self.root, nested]))

    @mock.patch.object(path_identity, "CASE_SENSITIVE", False)  # Windows and macOS volumes
    def test_a_model_root_spelled_in_another_case_is_never_removed(self) -> None:
        self.assertEqual([], rename_apply.remove_emptied_folders([self.old], keep=[str(self.old).upper()]))
        self.assertTrue(self.old.is_dir())

    def test_what_went_is_returned(self) -> None:
        (self.old / "GR").mkdir()
        removed = rename_apply.remove_emptied_folders([self.old, self.old, self.new], keep=[self.root])
        self.assertEqual([self.old / "GR", self.old], removed)
        self.assertEqual(set(), _names(self.root))

    def test_a_linked_folder_is_never_followed_or_removed(self) -> None:
        elsewhere = Path(self._tmp.name) / "elsewhere"
        (elsewhere / "empty").mkdir(parents=True)
        _link_folder(self, elsewhere, self.old / "link")
        self.assertEqual([], rename_apply.remove_emptied_folders([self.old], keep=[self.root]))
        self.assertEqual({"link"}, _names(self.old))
        self.assertTrue((elsewhere / "empty").is_dir())
        # A link given as the folder stays too, and what it points at.
        _link_folder(self, elsewhere / "empty", self.root / "linked")
        self.assertEqual([], rename_apply.remove_emptied_folders([self.root / "linked"], keep=[]))
        self.assertTrue(os.path.lexists(self.root / "linked"))
        self.assertTrue((elsewhere / "empty").is_dir())

    def test_moves_into_an_existing_folder(self) -> None:
        self.new.mkdir()
        _make(self.new, "other - c (z-image-turbo)")
        (self.new / "maker - b (z-image-turbo).preview.png").write_text("someone else's", encoding="utf-8")
        rows = self._moving("maker - a", "maker - b")
        result = self._apply(rows)
        self.assertEqual([rows[0]["key"]], result["done"])
        self.assertEqual([(rows[1]["key"], "target exists")], [(s["entry"], s["reason"]) for s in result["skipped"]])
        self.assertEqual(
            self._files("maker - a (z-image-turbo)", "other - c (z-image-turbo)")
            | {"maker - b (z-image-turbo).preview.png"},
            _names(self.new),
        )
        self.assertEqual("someone else's", (self.new / "maker - b (z-image-turbo).preview.png").read_text(
            encoding="utf-8"))
        # The clash keeps its files where they were, and so its folder.
        self.assertEqual(self._files("maker - b (zit)"), _names(self.old))

    def test_a_folder_made_for_a_move_that_failed_is_removed(self) -> None:
        rows = self._moving("maker - a")
        real_rename = os.rename

        def locked(src, dst):
            if Path(src).name == "maker - a (zit).safetensors":
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            result = self._apply(rows)
        self.assertEqual([], result["done"])
        self.assertFalse(self.new.exists())
        self.assertEqual(self._files("maker - a (zit)"), _names(self.old))

    def _crash_after(self, rows, entries: int) -> None:
        def progress(current, total, message):
            if current == entries:
                raise RuntimeError("ComfyUI stopped")

        with self.assertRaises(RuntimeError):
            self._apply(rows, progress=progress)

    def test_undo_recreates_the_old_folder(self) -> None:
        other = self.root / "flux"
        other.mkdir()
        _make(other, "c")
        rows = self._moving("maker - a") + [self._along("my own training"), _row(other, "c", "c2")]
        self._crash_after(rows, 2)
        self.assertFalse(self.old.exists(), "left empty by the first two entries, so removed")
        self.assertIsNotNone(RenameJournal(self.data_dir).pending())

        result = recover(RenameJournal(self.data_dir), "undo", roots=[self.root])
        self.assertEqual(self._files("maker - a (zit)", "my own training"), _names(self.old))
        self.assertEqual("maker - a (zit).civitai.info", (self.old / "maker - a (zit).civitai.info").read_text(
            encoding="utf-8"))
        self.assertFalse(self.new.exists(), "emptied by the undo, so removed")
        self.assertEqual(self._files("c"), _names(other))
        self.assertEqual({rows[0]["key"], rows[1]["key"]}, set(result["done"]))
        self.assertEqual([], result["skipped"])
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_keeps_a_folder_that_was_there_before_the_run(self) -> None:
        self.new.mkdir()  # made by the user, empty, before the run
        other = self.root / "flux"
        other.mkdir()
        _make(other, "c")
        rows = self._moving("maker - a") + [self._along("my own training"), _row(other, "c", "c2")]
        self._crash_after(rows, 2)
        self.assertFalse(self.old.exists())

        result = recover(RenameJournal(self.data_dir), "undo", roots=[self.root])
        self.assertEqual(self._files("maker - a (zit)", "my own training"), _names(self.old))
        self.assertTrue(self.new.is_dir(), "not made by the run: undo leaves it, emptied")
        self.assertEqual(set(), _names(self.new))
        self.assertEqual({rows[0]["key"], rows[1]["key"]}, set(result["done"]))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_undo_leaves_a_folder_that_holds_other_files(self) -> None:
        self.new.mkdir()
        _make(self.new, "other - c (z-image-turbo)")
        other = self.root / "flux"
        other.mkdir()
        _make(other, "d")
        rows = self._moving("maker - a") + [_row(other, "d", "d2")]
        self._crash_after(rows, 1)
        recover(RenameJournal(self.data_dir), "undo", roots=[self.root])
        self.assertEqual(self._files("maker - a (zit)"), _names(self.old))
        self.assertEqual(self._files("other - c (z-image-turbo)"), _names(self.new))

    def test_recovery_finishes_into_a_missing_folder(self) -> None:
        rows = self._moving("maker - a", "maker - b")
        # ComfyUI stops just after the new folder is made, before the first file moves.
        with mock.patch("os.rename", side_effect=RuntimeError("ComfyUI stopped")):
            with self.assertRaises(RuntimeError):
                self._apply(rows)
        self.assertIsNotNone(RenameJournal(self.data_dir).pending())
        if self.new.exists():
            self.new.rmdir()  # the empty folder, removed by hand meanwhile

        result = recover(RenameJournal(self.data_dir), "finish", roots=[self.root])
        self.assertEqual([], result["skipped"])
        self.assertEqual({row["key"] for row in rows}, set(result["done"]))
        self.assertEqual(self._files("maker - a (z-image-turbo)", "maker - b (z-image-turbo)"), _names(self.new))
        self.assertFalse(self.old.exists())
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def _stop_before_the_first_move(self, rows) -> None:
        """ComfyUI stops just after the run made the new folder, before any file went in."""
        with mock.patch("os.rename", side_effect=RuntimeError("ComfyUI stopped")):
            with self.assertRaises(RuntimeError):
                self._apply(rows)
        self.assertTrue(self.new.is_dir(), "made by the run")
        self.assertEqual(set(), _names(self.new))

    def test_undo_removes_an_empty_folder_the_run_made_before_its_first_move(self) -> None:
        rows = self._moving("maker - a")
        self._stop_before_the_first_move(rows)
        result = recover(RenameJournal(self.data_dir), "undo", roots=[self.root])
        self.assertEqual([], result["skipped"])
        self.assertFalse(self.new.exists(), "the run made it, and nothing is in it")
        self.assertEqual(self._files("maker - a (zit)"), _names(self.old))
        self.assertIsNone(RenameJournal(self.data_dir).pending())

    def test_a_failed_finish_removes_an_empty_folder_the_run_made(self) -> None:
        rows = self._moving("maker - a")
        self._stop_before_the_first_move(rows)
        real_rename = os.rename

        def locked(src, dst):
            if Path(src).name == "maker - a (zit).safetensors":
                raise PermissionError("in use")
            return real_rename(src, dst)

        with mock.patch("os.rename", side_effect=locked):
            result = recover(RenameJournal(self.data_dir), "finish", roots=[self.root])
        self.assertEqual([rows[0]["key"]], [problem["entry"] for problem in result["skipped"]])
        self.assertFalse(self.new.exists(), "made by the run, left empty by the failed finish")
        self.assertEqual(self._files("maker - a (zit)"), _names(self.old))

    def test_undo_keeps_an_empty_folder_the_user_had(self) -> None:
        self.new.mkdir()
        rows = self._moving("maker - a")
        with mock.patch("os.rename", side_effect=RuntimeError("ComfyUI stopped")):
            with self.assertRaises(RuntimeError):
                self._apply(rows)
        recover(RenameJournal(self.data_dir), "undo", roots=[self.root])
        self.assertTrue(self.new.is_dir(), "not made by the run")

    def test_finish_removes_a_folder_its_run_emptied_before_the_crash(self) -> None:
        other = self.root / "flux"
        other.mkdir()
        _make(other, "c")
        rows = self._moving("maker - a") + [_row(other, "c", "c2")]
        # ComfyUI stops after the first entry, before its emptied folder goes.
        with mock.patch.object(rename_apply, "remove_emptied_folders", side_effect=RuntimeError("ComfyUI stopped")):
            with self.assertRaises(RuntimeError):
                self._apply(rows)
        self.assertEqual(set(), _names(self.old))
        result = recover(RenameJournal(self.data_dir), "finish", roots=[self.root])
        self.assertEqual([rows[1]["key"]], result["done"])
        self.assertFalse(self.old.exists())
        self.assertEqual(self._files("c2"), _names(other))
        self.assertIsNone(RenameJournal(self.data_dir).pending())
