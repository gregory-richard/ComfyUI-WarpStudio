import copy
import os
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from comfy_updater import rename_folders
from comfy_updater.base_types import type_of
from comfy_updater.path_identity import path_key
from comfy_updater.naming_check import base_conflict, base_named_by, needs_review
from comfy_updater.naming_scheme import bare_name, parse_stem
from comfy_updater.rename_apply import apply_steps, plan
from comfy_updater.rename_folders import (
    UNTRACKED,
    _layout,
    _norm,
    folder_moves,
    home_folders,
    plan_moves,
    recheck_folder_flags,
    restore_moved_rows,
    tag_libraries,
)
from comfy_updater.rename_store import RenameJournal
from comfy_updater.renamer import place_moves

ROOT = os.path.join("D:" + os.sep, "models", "loras")


def folder(name: str) -> str:
    return os.path.join(ROOT, name)


def row(name: str, where: str, base: str, *, status: str = "change", old_base: str = "", flags=None) -> dict:
    old = f"maker - {name} ({old_base or base})"
    new = f"maker - {name} ({base})"
    return {
        "key": path_key(os.path.join(folder(where), old + ".safetensors")),
        "modelPath": os.path.join(folder(where), old + ".safetensors"),
        "folder": folder(where),
        "oldStem": old,
        "newStem": new if status == "change" else old,
        "parts": {"creator": "maker", "title": name, "version": "", "precision": "", "base": base},
        "changed": ["base"] if old != new else [],
        "flags": list(flags or []),
        "status": status if old != new or status != "change" else "unchanged",
        "selected": status == "change" and not flags,
    }


def kept_row(stem: str, where: str, *, status: str = "kept", reason: str = "not-on-civitai") -> dict:
    """A row the renamer does not name, shaped like ``renamer._finished_row``."""
    path = os.path.join(folder(where), stem + ".safetensors")
    return {
        "key": path_key(path),
        "modelId": "",
        "versionId": "",
        "fileKey": path_key(path),
        "modelPath": path,
        "folder": folder(where),
        "oldStem": stem,
        "newStem": stem,
        "parts": asdict(parse_stem(stem)),
        "changed": [],
        "flags": [],
        "status": status,
        "reason": reason,
        "selected": False,
        "metadataOnly": False,
    }


def library(*extra) -> list:
    rows = [row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4)]
    rows += [row(f"ill {n}", "ill", "ill", status="unchanged") for n in range(4)]
    return rows + list(extra)


def zit_library(*extra) -> list:
    """``zit`` (named after its old tag) whose files take the tag z-image-turbo, beside ``anima``."""
    rows = [row(f"zit {n}", "zit", "z-image-turbo", old_base="zit") for n in range(5)]
    rows += [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
    return rows + list(extra)


def homes_that_move(rows: list, roots=()) -> dict:
    return _layout(rows, roots).moving


class HomeFolderTests(unittest.TestCase):
    def test_each_base_has_the_folder_holding_most_of_its_files(self) -> None:
        homes = home_folders(library())
        parent = os.path.normcase(os.path.normpath(ROOT))
        self.assertEqual(folder("pony"), homes[(parent, "pony")])
        self.assertEqual(folder("ill"), homes[(parent, "ill")])

    def test_a_few_files_make_no_home(self) -> None:
        rows = library(row("a", "mixed", "sdxl", status="unchanged"), row("b", "mixed", "sdxl", status="unchanged"))
        self.assertNotIn("sdxl", {code for (_parent, code) in home_folders(rows)})


class PlanMovesTests(unittest.TestCase):
    def test_a_pony_file_in_the_ill_folder_moves_to_pony(self) -> None:
        stray = row("stray", "ill", "pony", old_base="ill")
        rows = library(stray)
        plan_moves(rows)
        self.assertEqual(folder("pony"), stray["newFolder"])
        self.assertIn("folder", stray["changed"])

    def test_a_file_that_only_moves_becomes_a_change(self) -> None:
        stray = row("stray", "pony", "ill", status="unchanged")
        rows = library(stray)
        plan_moves(rows)
        self.assertEqual("change", stray["status"])
        self.assertEqual(folder("ill"), stray["newFolder"])
        self.assertTrue(stray["selected"])

    def test_files_outside_base_folders_stay(self) -> None:
        own = row("training", "GR", "pony")
        rows = library(own)
        plan_moves(rows)
        self.assertNotIn("newFolder", own)

    def test_no_home_no_move_outside_a_tag_library(self) -> None:
        # (In a library kept one folder per tag the file gets a folder of its own: see the split test.)
        odd = row("odd", "Anime stuff", "chroma", old_base="ill")
        rows = [row(f"pony {n}", "Horses", "pony", status="unchanged") for n in range(4)]
        rows += [row(f"ill {n}", "Anime stuff", "ill", status="unchanged") for n in range(4)]
        plan_moves(rows + [odd])
        self.assertNotIn("newFolder", odd)

    def test_a_doubtful_base_stays(self) -> None:
        doubtful = row("doubt", "ill", "pony", old_base="ill", flags=["base-conflict:krea2"])
        rows = library(doubtful)
        plan_moves(rows)
        self.assertNotIn("newFolder", doubtful)

    def test_planning_again_drops_an_old_move(self) -> None:
        stray = row("stray", "pony", "ill", status="unchanged")
        rows = library(stray)
        plan_moves(rows)
        stray["parts"]["base"] = "pony"
        plan_moves(rows)
        self.assertNotIn("newFolder", stray)
        self.assertEqual("unchanged", stray["status"])
        self.assertNotIn("folder", stray["changed"])


class TagFolderTests(unittest.TestCase):
    """Folders follow tags in a library kept one folder per tag."""

    def test_a_home_named_after_its_old_tag_moves_to_its_new_tag(self) -> None:
        rows = zit_library()
        plan_moves(rows)
        for moved in rows[:5]:
            self.assertEqual(folder("z-image-turbo"), moved["newFolder"])
            self.assertIn("folder", moved["changed"])
            self.assertEqual("change", moved["status"])
        for anima in rows[5:]:
            self.assertNotIn("newFolder", anima)
            self.assertEqual("unchanged", anima["status"])

    def test_a_home_with_another_name_follows_in_a_tag_library(self) -> None:
        klein = [row(f"klein {n}", "flux2", "flux.2-klein-9b", old_base="flux2k9b") for n in range(4)]
        rows = klein + [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        rows += [row(f"sdxl {n}", "sdxl", "sdxl", status="unchanged") for n in range(3)]
        plan_moves(rows)
        for moved in klein:
            self.assertEqual(folder("flux.2-klein-9b"), moved["newFolder"])
        self.assertFalse(any(r.get("newFolder") for r in rows[4:]))

    def test_user_named_folders_are_left_alone(self) -> None:
        rows = [row(f"ill {n}", "Illustrious XL", "illustrious", old_base="ill") for n in range(4)]
        rows += [row(f"char {n}", "Characters", "pony", old_base="pny") for n in range(4)]
        rows += [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        plan_moves(rows)
        self.assertFalse(any("newFolder" in r for r in rows))
        self.assertEqual(set(), tag_libraries(home_folders(rows), rows))

    def test_a_split_type_gets_a_folder_beside_its_home(self) -> None:
        klein = [row(f"klein {n}", "flux2", "flux.2-klein-9b", old_base="flux2k9b") for n in range(5)]
        base = row("klein base", "flux2", "flux.2-klein-9b-base", old_base="flux2k9b")
        rows = klein + [base] + [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        plan_moves(rows)
        self.assertEqual(folder("flux.2-klein-9b-base"), base["newFolder"])
        self.assertEqual({folder("flux.2-klein-9b")}, {r["newFolder"] for r in klein})

    def test_a_split_out_of_a_home_that_stays(self) -> None:
        odd = row("odd", "ill", "chroma", old_base="ill")
        plan_moves(library(odd))
        self.assertEqual(folder("chroma"), odd["newFolder"])

    def test_files_the_renamer_does_not_name_move_with_their_folder(self) -> None:
        own = kept_row("me - my training (zit)", "zit")
        bare = kept_row("some download", "zit", reason="type-mismatch")
        error = kept_row("maker - lost (zit)", "zit", status="error", reason="Civitai did not answer")
        rows = zit_library(own, bare, error)
        plan_moves(rows)
        for moving in (own, bare, error):
            self.assertEqual("change", moving["status"])
            self.assertEqual(moving["oldStem"], moving["newStem"])
            self.assertEqual(folder("z-image-turbo"), moving["newFolder"])
            self.assertEqual(["folder"], moving["changed"])
            self.assertTrue(moving["selected"])
        self.assertEqual("zit", own["parts"]["base"])  # keeps its old tag until the renamer names it

    def test_files_the_renamer_does_not_name_stay_in_a_folder_that_stays(self) -> None:
        own = kept_row("me - my training (anima)", "anima")
        plan_moves(zit_library(own))
        self.assertNotIn("newFolder", own)
        self.assertEqual("kept", own["status"])

    def test_a_doubtful_base_stays_in_a_folder_that_moves(self) -> None:
        doubtful = row("doubt", "zit", "z-image-turbo", old_base="zit", flags=["base-conflict:zib"])
        plan_moves(zit_library(doubtful))
        self.assertNotIn("newFolder", doubtful)

    def test_a_duplicate_in_a_moving_home_stays_a_duplicate(self) -> None:
        # Offered for the Recycle Bin instead; a move would take that offer away.
        copy = kept_row("maker - zit 0 copy (zit)", "zit", status="duplicate", reason="duplicate")
        plan_moves(zit_library(copy))
        self.assertNotIn("newFolder", copy)
        self.assertEqual("duplicate", copy["status"])

    def test_a_folder_named_after_its_tag_in_another_case_stays(self) -> None:
        anima = [row(f"anima {n}", "Anima", "anima", status="unchanged") for n in range(3)]
        rows = anima + [row(f"zit {n}", "zit", "z-image-turbo", old_base="zit") for n in range(5)]
        plan_moves(rows)
        self.assertFalse(any("newFolder" in r for r in anima))
        self.assertEqual(folder("z-image-turbo"), rows[-1]["newFolder"])

    def test_an_existing_tag_folder_is_used(self) -> None:
        old = [row(f"krea {n}", "krea2", "krea-2", old_base="krea2") for n in range(5)]
        new = [row(f"krea new {n}", "krea-2", "krea-2", status="unchanged") for n in range(3)]
        rows = old + new
        plan_moves(rows)
        self.assertEqual({folder("krea-2")}, {r["newFolder"] for r in old})
        self.assertFalse(any("newFolder" in r for r in new))

    def test_a_tag_that_is_no_plain_folder_name_moves_nothing(self) -> None:
        rows = [row(f"odd {n}", "old", "aux", old_base="old") for n in range(4)]
        rows += [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        self.assertFalse(bare_name("aux"))
        self.assertEqual({}, homes_that_move(rows))
        plan_moves(rows)
        self.assertFalse(any("newFolder" in r for r in rows))

    def test_the_folder_moves_of_a_library(self) -> None:
        rows = zit_library()
        self.assertEqual({_norm(ROOT)}, tag_libraries(home_folders(rows), rows))
        self.assertEqual({_norm(folder("zit")): folder("z-image-turbo")}, homes_that_move(rows))

    def test_a_folder_of_files_with_a_stale_tag_stays(self) -> None:
        # Only the user's own trainings still end in "(zit)": GR is the home of a tag no named
        # file carries any more, and must not move to a "zit" folder (the one being emptied).
        own = [kept_row(f"GR - my training {n} (zit)", "GR") for n in range(4)]
        own.append(kept_row("GR - my anima (anima)", "GR"))
        named = row("stray", "GR", "anima", old_base="anima", status="unchanged")
        rows = zit_library(*own)
        self.assertEqual({_norm(folder("zit")): folder("z-image-turbo")}, homes_that_move(rows))
        plan_moves(rows + [named])
        self.assertFalse(any("newFolder" in r for r in own[:4]))
        self.assertEqual({"kept"}, {r["status"] for r in own[:4]})
        self.assertEqual(folder("anima"), named["newFolder"])  # a named stray still goes to its tag's home
        self.assertEqual(folder("anima"), own[4]["newFolder"])  # and so does a file of yours of that tag

    def test_a_split_never_leaves_a_folder_of_files_with_a_stale_tag(self) -> None:
        own = [kept_row(f"GR - my training {n} (zit)", "GR") for n in range(4)]
        lone = row("lone", "GR", "chroma", old_base="chroma", status="unchanged")
        plan_moves(zit_library(*own, lone))
        self.assertNotIn("newFolder", lone)

    def test_a_home_never_moves_onto_another_home(self) -> None:
        # Two tags swapped their folders' names: moving either would pour it into the other.
        rows = [row(f"a {n}", "a", "b", old_base="a") for n in range(3)]
        rows += [row(f"b {n}", "b", "a", old_base="b") for n in range(3)]
        self.assertEqual({}, homes_that_move(rows))
        plan_moves(rows)
        self.assertFalse(any("newFolder" in r for r in rows))

    def test_a_home_that_is_a_model_root_never_moves(self) -> None:
        # Each tag folder registered as a model root of its own (extra_model_paths): a folder
        # beside one is outside every root, so neither the home nor a split leaves it.
        own = kept_row("me - my training (zit)", "zit")
        base = row("klein base", "zit", "flux.2-klein-9b-base", old_base="zit")
        rows = zit_library(own, base)
        roots = [folder("zit"), folder("anima")]
        self.assertEqual({}, homes_that_move(rows, roots))
        plan_moves(rows, roots=roots)
        self.assertFalse(any("newFolder" in r for r in rows))
        self.assertTrue(all(r["folder"] == folder("zit") for r in rows[:5] + [own, base]))
        self.assertEqual("kept", own["status"])

    def test_a_tag_home_under_a_model_root_still_moves(self) -> None:
        base = row("klein base", "zit", "flux.2-klein-9b-base", old_base="zit")
        rows = zit_library(base)
        plan_moves(rows, roots=[ROOT.upper()])  # the root in another case: one folder on Windows and macOS
        if path_key("A") == path_key("a"):
            self.assertEqual({folder("z-image-turbo")}, {r["newFolder"] for r in rows[:5]})
            self.assertEqual(folder("flux.2-klein-9b-base"), base["newFolder"])
        plan_moves(rows, roots=[ROOT])
        self.assertEqual({folder("z-image-turbo")}, {r["newFolder"] for r in rows[:5]})
        self.assertEqual(folder("flux.2-klein-9b-base"), base["newFolder"])

    def test_a_named_file_follows_its_home_to_its_new_folder(self) -> None:
        stray = row("stray", "anima", "z-image-turbo", old_base="anima")
        plan_moves(zit_library(stray))
        self.assertEqual(folder("z-image-turbo"), stray["newFolder"])

    def test_planning_again_keeps_a_file_moving_with_its_folder(self) -> None:
        own = kept_row("me - my training (zit)", "zit")
        rows = zit_library(own)
        plan_moves(rows)
        own["flags"] = ["exists"]  # as recheck_folder_flags finds the name taken in the new folder
        own["selected"] = False
        plan_moves(rows)
        self.assertEqual("change", own["status"])
        self.assertEqual(folder("z-image-turbo"), own["newFolder"])
        self.assertEqual(["exists"], own["flags"])
        self.assertFalse(own["selected"])

    def test_planning_again_undoes_a_new_name_given_to_a_file_moving_with_its_folder(self) -> None:
        own = kept_row("me - my training (zit)", "zit")
        rows = zit_library(own)
        plan_moves(rows)
        # As a model edit re-assembles the model's "change" rows (routes.reassemble_rows).
        own.update(newStem="me - other (z-image-turbo)", parts=dict(own["parts"], base="z-image-turbo"), reason="")
        own.update(changed=["title", "base"], flags=["maker-unknown"])
        plan_moves(rows)
        self.assertEqual(own["oldStem"], own["newStem"])
        self.assertEqual("zit", own["parts"]["base"])
        self.assertEqual("not-on-civitai", own["reason"])
        self.assertEqual(["folder"], own["changed"])
        self.assertEqual([], own["flags"])
        self.assertEqual(folder("z-image-turbo"), own["newFolder"])

    def test_a_file_moving_with_its_folder_is_kept_again_when_the_folder_stays(self) -> None:
        own = kept_row("me - my training (zit)", "zit")
        rows = zit_library(own)
        plan_moves(rows)
        own["flags"] = ["exists"]
        for named in rows[:5]:
            named["parts"]["base"] = "zit"  # the user typed "zit" back as the base's code
        plan_moves(rows)
        self.assertEqual(kept_row("me - my training (zit)", "zit"), own)


class PartlySortedTests(unittest.TestCase):
    """A re-sort that only partly happened: the next plan finishes it. ``zit`` is no home any more,
    but it is named after the old tag of the files still in it."""

    @staticmethod
    def library(*extra) -> list:
        rows = [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        return rows + list(extra)

    @staticmethod
    def sorted_rows(count: int) -> list:
        """Files the earlier apply already moved and renamed."""
        return [row(f"done {n}", "z-image-turbo", "z-image-turbo", status="unchanged") for n in range(count)]

    @staticmethod
    def left_rows(count: int) -> list:
        """Files the earlier apply left in zit, still named "(zit)"."""
        return [row(f"left {n}", "zit", "z-image-turbo", old_base="zit") for n in range(count)]

    def test_rows_left_unticked_move_on_the_next_plan(self) -> None:
        # Rows that needed a look started unticked; the clean ones were applied first.
        left = self.left_rows(2)
        rows = self.library(*self.sorted_rows(6), *left)
        self.assertNotIn(_norm(folder("zit")), {_norm(home) for home in home_folders(rows).values()})
        plan_moves(rows)
        self.assertEqual({folder("z-image-turbo")}, {r.get("newFolder") for r in left})
        self.assertTrue(all("folder" in r["changed"] for r in left))
        self.assertFalse(any(r.get("newFolder") for r in rows if r not in left))

    def test_an_apply_stopped_halfway_finishes_on_the_next_plan(self) -> None:
        # Neither folder holds 60% of the tag's files, so neither is its home.
        left = self.left_rows(5)
        own = kept_row("me - my training (zit)", "zit")
        rows = self.library(*self.sorted_rows(4), *left, own)
        self.assertNotIn("z-image-turbo", {code for (_parent, code) in home_folders(rows)})
        plan_moves(rows)
        self.assertEqual({folder("z-image-turbo")}, {r.get("newFolder") for r in left})
        # The rest of the folder goes along, under its own name.
        self.assertEqual(folder("z-image-turbo"), own["newFolder"])
        self.assertEqual(["folder"], own["changed"])
        self.assertEqual(own["oldStem"], own["newStem"])

    def test_an_old_folder_made_again_after_the_move_is_sorted_again(self) -> None:
        # An unarchive recreated Lora\zit with a few files of the old tag.
        back = self.left_rows(2)
        own = kept_row("me - my training (zit)", "zit")
        rows = self.library(*self.sorted_rows(8), *back, own)
        plan_moves(rows)
        self.assertEqual({folder("z-image-turbo")}, {r.get("newFolder") for r in back + [own]})

    def test_the_old_tag_is_also_the_bases_learned_code(self) -> None:
        # A file never named "(zit)", in the folder named after its base's learned code.
        bare = dict(row("bare", "zit", "z-image-turbo"), oldStem="some download", baseModel="ZImageTurbo")
        rows = self.library(*self.sorted_rows(6), bare)
        plan_moves(rows)
        self.assertNotIn("newFolder", bare)
        plan_moves(rows, learned={"ZImageTurbo": "zit"})
        self.assertEqual(folder("z-image-turbo"), bare["newFolder"])

    def test_files_the_renamer_does_not_name_follow_once_the_rest_has_gone(self) -> None:
        # Only unnamed files are left in zit; the named ones carry the base's learned code.
        done = [dict(r, baseModel="ZImageTurbo") for r in self.sorted_rows(6)]
        own = [kept_row(f"me - my training {n} (zit)", "zit") for n in range(3)]
        rows = self.library(*done, *own)
        plan_moves(rows)
        self.assertFalse(any(r.get("newFolder") for r in own))
        plan_moves(rows, learned={"ZImageTurbo": "zit"})
        self.assertEqual({folder("z-image-turbo")}, {r.get("newFolder") for r in own})

    def test_a_folder_of_the_old_tag_needs_a_tag_library(self) -> None:
        left = [row(f"left {n}", "zit", "z-image-turbo", old_base="zit") for n in range(2)]
        rows = [row(f"done {n}", "Turbo stuff", "z-image-turbo", status="unchanged") for n in range(6)]
        rows += [row(f"anima {n}", "My anime", "anima", status="unchanged") for n in range(3)]
        plan_moves(rows + left)
        self.assertFalse(any(r.get("newFolder") for r in left))

    def test_a_live_home_never_follows_the_old_tag_of_another_base(self) -> None:
        # NoobAI files used to be tagged "pony" too; the pony folder is still Pony's home.
        pony = [dict(r, baseModel="Pony") for r in (row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4))]
        noob = [dict(r, baseModel="NoobAI") for r in (row(f"noob {n}", "noobai", "noobai", status="unchanged") for n in range(3))]
        own = kept_row("me - my pony training (pony)", "pony")
        rows = pony + noob + [own]
        plan_moves(rows, learned={"Pony": "pony", "NoobAI": "pony"})
        self.assertFalse(any(r.get("newFolder") for r in rows))

    def test_a_named_stray_in_an_old_tag_folder_goes_to_its_own_home(self) -> None:
        stray = row("stray", "zit", "anima", old_base="anima")
        rows = self.library(*self.sorted_rows(6), *self.left_rows(2), stray)
        plan_moves(rows)
        self.assertEqual(folder("anima"), stray["newFolder"])

    def test_a_folder_of_the_old_tag_that_is_a_model_root_stays(self) -> None:
        left = self.left_rows(2)
        own = kept_row("me - my training (zit)", "zit")
        rows = self.library(*self.sorted_rows(6), *left, own)
        plan_moves(rows, roots=[folder("zit"), folder("z-image-turbo"), folder("anima")])
        self.assertFalse(any(r.get("newFolder") for r in left + [own]))


class _TypedRows:
    """Rows that say their Civitai base model, beside a sdxl and an illustrious folder."""

    @staticmethod
    def based(rows: list, base_model: str) -> list:
        for r in rows:
            r["baseModel"] = base_model
        return rows

    def others(self) -> list:
        rows = self.based([row(f"sdxl {n}", "sdxl", "sdxl", status="unchanged") for n in range(4)], "SDXL 1.0")
        return rows + self.based([row(f"ill {n}", "illustrious", "illustrious", status="unchanged") for n in range(4)], "Illustrious")

    def noobai(self) -> list:
        return self.based([row(f"noob {n}", "noobai", "noobai", status="unchanged") for n in range(4)], "NoobAI")


class CurrentTagTests(_TypedRows, unittest.TestCase):
    """A folder named after a tag some base still carries keeps its files: finishing a re-sort
    (PartlySortedTests) only empties folders named after a tag that is gone."""

    def assert_nothing_moves(self, rows: list, learned=None) -> None:
        self.assertEqual({}, folder_moves(rows, roots=[ROOT], learned=learned))
        plan_moves(rows, roots=[ROOT], learned=learned)
        self.assertEqual([], [(r["folder"], r["newFolder"]) for r in rows if r.get("newFolder")])

    def test_files_in_the_folder_of_their_current_tag_stay_when_their_home_is_elsewhere(self) -> None:
        # SDXL's home is the user's own "My trainings" (6 own "(sdxl)" files, none named, so no live home);
        # the 2 Civitai SDXL LoRAs in "sdxl" are where their tag says, and nothing follows them back.
        rows = self.based([row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(4)], "Anima")
        rows += self.based([row(f"krea {n}", "krea2", "krea-2", old_base="krea2") for n in range(4)], "Krea 2")
        sdxl = self.based([row(f"sdxl {n}", "sdxl", "sdxl", status="unchanged") for n in range(2)], "SDXL 1.0")
        own = [kept_row(f"me - training {n} (sdxl)", "My trainings") for n in range(6)]
        rows += sdxl + own
        self.assertEqual(folder("My trainings"), home_folders(rows)[(_norm(ROOT), "sdxl")])
        self.assertEqual({folder("krea2"): folder("krea-2")}, folder_moves(rows, roots=[ROOT]))
        plan_moves(rows, roots=[ROOT])
        self.assertFalse(any(r.get("newFolder") for r in sdxl + own))

    def test_the_same_for_a_tag_another_base_once_shared(self) -> None:
        # Pony's home is "Characters"; its LoRAs in "pony" stay, though NoobAI's old code was "pony".
        pony = self.based([row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(2)], "Pony")
        own = [kept_row(f"me - char {n} (pony)", "Characters") for n in range(5)]
        self.assert_nothing_moves(self.others() + pony + own + self.noobai(), {"Pony": "pony", "NoobAI": "pony"})

    def test_a_folder_of_a_code_another_base_shared_stays_while_its_own_base_carries_it(self) -> None:
        # Only the user's own Pony trainings are in "pony"; NoobAI's learned code was "pony" too.
        own = [kept_row(f"me - pony training {n} (pony)", "pony") for n in range(3)]
        rows = self.others() + own + self.noobai()
        self.assert_nothing_moves(rows, {"Pony": "pony", "NoobAI": "pony"})
        # The table's tag for Pony is "pony" whether or not this library learned it.
        self.assert_nothing_moves(rows, {"NoobAI": "pony"})

    def test_a_small_folder_of_a_code_another_base_shared_stays(self) -> None:
        own = kept_row("me - pony training (pony)", "pony")
        civitai = self.based([row("pony civitai", "pony", "pony", status="unchanged")], "Pony")
        self.assert_nothing_moves(self.others() + [own] + civitai + self.noobai(), {"Pony": "pony", "NoobAI": "pony"})

    def test_an_old_code_two_types_shared_names_neither(self) -> None:
        # "pny" was Pony's and NoobAI's; only NoobAI LoRAs are named, so who the own "(pny)" trainings belong to is unknown.
        own = [kept_row(f"me - pony training {n} (pny)", "pny") for n in range(3)]
        self.assert_nothing_moves(self.others() + own + self.noobai(), {"Pony": "pny", "NoobAI": "pny"})

    def test_a_file_listed_only_for_its_unsure_code_makes_no_folder_follow(self) -> None:
        # "krea2" holds no file the dry run covers, only one without Civitai info listed because its name
        # ends in a code two types shared (renamer._two_type_rows): nothing there goes along on its account.
        done = self.based([row(f"krea {n}", "krea-2", "krea-2", status="unchanged") for n in range(6)], "Krea 2")
        raw = kept_row("me - raw (flux2k9b)", "krea2", reason=UNTRACKED)
        rows = self.others() + done + [raw]
        learned, old = {"Krea 2": "krea2"}, {"flux2k9b": {"flux.2-klein-9b", "flux.2-klein-9b-base"}}
        self.assertEqual({}, folder_moves(rows, roots=[ROOT], learned=learned, old_codes=old))
        plan_moves(rows, roots=[ROOT], learned=learned, old_codes=old)
        self.assertEqual(["base-unsure:flux2k9b"], raw["flags"])

    def test_an_old_code_two_bases_of_one_type_shared_still_follows(self) -> None:
        # Krea 2 and Krea 2 Turbo were both "krea2"; both are type krea-2 now.
        done = self.based([row(f"krea {n}", "krea-2", "krea-2", status="unchanged") for n in range(6)], "Krea 2")
        own = [kept_row(f"me - krea training {n} (krea2)", "krea2") for n in range(3)]
        rows = self.others() + done + own
        learned = {"Krea 2": "krea2", "Krea 2 Turbo": "krea2"}
        self.assertEqual({folder("krea2"): folder("krea-2")}, folder_moves(rows, roots=[ROOT], learned=learned))
        plan_moves(rows, roots=[ROOT], learned=learned)
        self.assertEqual({folder("krea-2")}, {r.get("newFolder") for r in own})


class TypeNamedHomeTests(_TypedRows, unittest.TestCase):
    """A home already named after a type's tag never moves as a whole: the files of other types split
    out of it to their own tag's folder; its own type's files and the unnamed ones stay."""

    LEARNED = {"Pony": "pony", "NoobAI": "pony"}

    def pony_folder(self, pony: int = 2) -> tuple:
        """``pony``: mostly NoobAI LoRAs still ending "(pony)", a few Civitai Pony LoRAs, own trainings."""
        noob = self.based([row(f"noob {n}", "pony", "noobai", old_base="pony") for n in range(8)], "NoobAI")
        civitai = self.based([row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(pony)], "Pony")
        unnamed = [kept_row(f"me - pony training {n} (pony)", "pony") for n in range(3)]
        unnamed += [kept_row("broken (pony)", "pony", status="error", reason="read-failed")]
        unnamed += [kept_row("me - no info (pony)", "pony", reason=UNTRACKED)]
        return noob, civitai, unnamed

    def test_a_home_named_after_another_types_tag_stays_and_the_other_type_splits_out(self) -> None:
        noob, civitai, unnamed = self.pony_folder()
        rows = self.others() + noob + civitai + unnamed
        self.assertEqual(folder("pony"), home_folders(rows)[(_norm(ROOT), "noobai")])
        for learned in (self.LEARNED, None):
            with self.subTest(learned=learned):
                self.assertEqual({}, folder_moves(rows, roots=[ROOT], learned=learned))
                plan_moves(rows, roots=[ROOT], learned=learned)
                self.assertEqual({folder("noobai")}, {r.get("newFolder") for r in noob})
                self.assertFalse(any(r.get("newFolder") for r in civitai + unnamed))
                self.assertEqual({"kept", "error"}, {r["status"] for r in unnamed})

    def test_its_own_types_files_stay_though_their_home_is_elsewhere(self) -> None:
        # Pony's home is the user's "Characters" (a live home that cannot become "pony": that folder is taken).
        noob, civitai, unnamed = self.pony_folder()
        characters = self.based([row(f"char {n}", "Characters", "pony", status="unchanged") for n in range(8)], "Pony")
        rows = self.others() + noob + civitai + unnamed + characters
        plan_moves(rows, roots=[ROOT], learned=self.LEARNED)
        self.assertFalse(any(r.get("newFolder") for r in civitai + unnamed + characters))
        self.assertEqual({folder("noobai")}, {r.get("newFolder") for r in noob})

    def test_a_stray_of_the_other_type_goes_to_its_own_tag_folder_not_into_that_home(self) -> None:
        noob, civitai, unnamed = self.pony_folder()
        stray = self.based([row("noob stray", "sdxl", "noobai", old_base="pony")], "NoobAI")
        plan_moves(self.others() + noob + civitai + unnamed + stray, roots=[ROOT], learned=self.LEARNED)
        self.assertEqual(folder("noobai"), stray[0]["newFolder"])

    def test_a_home_named_after_an_old_tag_still_moves(self) -> None:
        rows = zit_library(kept_row("me - my training (zit)", "zit"))
        self.assertEqual({folder("zit"): folder("z-image-turbo")}, folder_moves(rows, roots=[ROOT]))
        plan_moves(rows, roots=[ROOT])
        self.assertEqual({folder("z-image-turbo")}, {r.get("newFolder") for r in rows if r["folder"] == folder("zit")})

    def test_a_home_the_user_named_still_follows_its_tag(self) -> None:
        characters = self.based([row(f"char {n}", "Characters", "illustrious", old_base="ill") for n in range(4)], "Illustrious")
        own = kept_row("me - char (ill)", "Characters")
        rows = self.based([row(f"sdxl {n}", "sdxl", "sdxl", status="unchanged") for n in range(4)], "SDXL 1.0")
        rows += self.based([row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)], "Anima")
        rows += characters + [own]
        self.assertEqual({folder("Characters"): folder("illustrious")}, folder_moves(rows, roots=[ROOT]))
        plan_moves(rows, roots=[ROOT])
        self.assertEqual({folder("illustrious")}, {r.get("newFolder") for r in characters + [own]})


class OwnNameTagTests(unittest.TestCase):
    """A file that keeps its own name takes the current tag for the old code its name ends in when it
    moves or sits in a folder named after a current tag, and only where that tag is certain."""

    OLD = {"zit": {"z-image-turbo"}, "krea2": {"krea-2"}, "flux2k9b": {"flux.2-klein-9b", "flux.2-klein-9b-base"}}

    def test_a_file_moving_with_its_folder_takes_the_new_tag(self) -> None:
        reasons = ("not-on-civitai", "release-gone", "not-main-file", "type-mismatch", UNTRACKED)
        moving = [kept_row(f"me - training {n} (zit)", "zit", reason=reason) for n, reason in enumerate(reasons)]
        plan_moves(zit_library(*moving), old_codes=self.OLD)
        for n, (own, reason) in enumerate(zip(moving, reasons)):
            with self.subTest(reason=reason):
                self.assertEqual(f"me - training {n} (z-image-turbo)", own["newStem"])
                self.assertEqual(folder("z-image-turbo"), own["newFolder"])
                self.assertEqual(("change", reason), (own["status"], own["reason"]))
                self.assertEqual(["base", "folder"], own["changed"])
                self.assertEqual("z-image-turbo", own["parts"]["base"])
                self.assertTrue(own["selected"])

    def test_a_file_in_the_folder_of_a_current_tag_takes_it(self) -> None:
        # An earlier apply moved it along with its folder but left the old code in its name.
        stuck = kept_row("me - my krea (krea2)", "krea-2")
        plan_moves(zit_library(stuck), old_codes=self.OLD)
        self.assertEqual("me - my krea (krea-2)", stuck["newStem"])
        self.assertNotIn("newFolder", stuck)
        self.assertEqual(("change", ["base"]), (stuck["status"], stuck["changed"]))
        self.assertTrue(stuck["selected"])

    def klein_rows(self, *own) -> list:
        """Lora\\flux2, the Klein 9B home (it moves to flux.2-klein-9b), beside anima; and ``own``."""
        klein = [row(f"klein {n}", "flux2", "flux.2-klein-9b", old_base="flux2k9b") for n in range(4)]
        return klein + [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)] + list(own)

    def test_an_old_code_of_two_types_is_never_guessed_wherever_the_file_is(self) -> None:
        # Moving with a Klein 9B folder, in the 9B-base folder, in a folder of your own: nothing says which.
        along = kept_row("me - klein (flux2k9b)", "flux2")
        sits = kept_row("me - klein base (flux2k9b)", "flux.2-klein-9b-base")
        elsewhere = kept_row("me - klein mine (flux2k9b)", "Mine")
        untracked = kept_row("me - klein raw (flux2k9b)", "flux2", reason=UNTRACKED)
        plan_moves(self.klein_rows(along, sits, elsewhere, untracked), old_codes=self.OLD)
        for own in (along, sits, elsewhere, untracked):
            with self.subTest(own["oldStem"]):
                self.assertEqual((own["oldStem"], "kept", ["base-unsure:flux2k9b"], False),
                                 (own["newStem"], own["status"], own["flags"], own["selected"]))
                self.assertNotIn("newFolder", own)

    def test_its_own_info_settles_an_old_code_of_two_types(self) -> None:
        # Its sidecar names the 9B-base (infoTag, from BaseCodeStore.code): it is that type's, wherever it is.
        along = dict(kept_row("me - klein (flux2k9b)", "flux2"), infoTag="flux.2-klein-9b-base")
        sits = dict(kept_row("me - klein base (flux2k9b)", "flux.2-klein-9b-base"), infoTag="flux.2-klein-9b-base")
        elsewhere = dict(kept_row("me - klein mine (flux2k9b)", "Mine"), infoTag="flux.2-klein-9b-base")
        odd = dict(kept_row("me - klein odd (flux2k9b)", "Mine"), infoTag="sdxl")  # not one of its types: unsure
        plan_moves(self.klein_rows(along, sits, elsewhere, odd), old_codes=self.OLD)
        self.assertEqual((folder("flux.2-klein-9b-base"), "me - klein (flux.2-klein-9b-base)", True),
                         (along["newFolder"], along["newStem"], along["selected"]))
        self.assertEqual(("me - klein base (flux.2-klein-9b-base)", None), (sits["newStem"], sits.get("newFolder")))
        # Settled, but in a folder of your own that stays: it keeps its name there, like "(zit)" in Lora\\GR.
        self.assertEqual(([], "me - klein mine (flux2k9b)"), (elsewhere["flags"], elsewhere["newStem"]))
        self.assertEqual(["base-unsure:flux2k9b"], odd["flags"])

    def test_a_held_file_offers_the_tags_its_code_became(self) -> None:
        held = kept_row("me - klein (flux2k9b)", "Mine")
        rows = self.klein_rows(held)
        plan_moves(rows, old_codes=self.OLD)
        self.assertEqual(["flux.2-klein-9b", "flux.2-klein-9b-base"], held["baseTags"])
        restore_moved_rows(rows)
        self.assertEqual(kept_row("me - klein (flux2k9b)", "Mine"), held)

    def test_a_tag_you_picked_renames_the_file_and_files_it_like_that_tag(self) -> None:
        # tagChoice is your per-file decision (DecisionStore.set_file(tag=...)): wherever the file is.
        pick = "flux.2-klein-9b-base"
        along = dict(kept_row("me - klein (flux2k9b)", "flux2"), tagChoice=pick)  # its folder moves: it splits out
        mine = dict(kept_row("me - klein mine (flux2k9b)", "Mine"), tagChoice=pick)  # no folder of its tag yet
        favorite = dict(kept_row("me - klein fav (flux2k9b)", "Favorites"), tagChoice="FLUX.2-Klein-9B")
        fav = [row("fav anima", "Favorites", "anima", status="unchanged")]
        plan_moves(self.klein_rows(along, mine, favorite, *fav), old_codes=self.OLD)
        self.assertEqual((folder(pick), "me - klein (flux.2-klein-9b-base)", ["base", "folder"], [], True),
                         (along["newFolder"], along["newStem"], along["changed"], along["flags"], along["selected"]))
        for renamed, tag in ((mine, pick), (favorite, "flux.2-klein-9b")):  # renamed where they are
            with self.subTest(renamed["oldStem"]):
                self.assertEqual(("change", ["base"], [], True), (renamed["status"], renamed["changed"], renamed["flags"], renamed["selected"]))
                self.assertTrue(renamed["newStem"].endswith(f"({tag})"))
                self.assertNotIn("newFolder", renamed)

    def test_a_file_you_keep_as_it_is_stays_where_it_is_under_its_name(self) -> None:
        kept = dict(kept_row("me - klein (flux2k9b)", "flux2"), tagChoice="")  # though its folder moves
        mine = dict(kept_row("me - klein mine (flux2k9b)", "Mine", reason=UNTRACKED), tagChoice="")
        plan_moves(self.klein_rows(kept, mine), old_codes=self.OLD)
        self.assertEqual(dict(kept_row("me - klein (flux2k9b)", "flux2"), tagChoice=""), kept)
        self.assertEqual(dict(kept_row("me - klein mine (flux2k9b)", "Mine", reason=UNTRACKED), tagChoice=""), mine)

    def test_a_choice_that_is_no_tag_of_the_code_holds_it_still(self) -> None:
        odd = dict(kept_row("me - klein (flux2k9b)", "Mine"), tagChoice="sdxl")
        rows = self.klein_rows(odd)
        plan_moves(rows, old_codes=self.OLD)
        self.assertEqual(["base-unsure:flux2k9b"], odd["flags"])
        # Ask again: the choice forgotten, the next plan holds the file again.
        picked = dict(kept_row("me - klein mine (flux2k9b)", "Mine"), tagChoice="flux.2-klein-9b")
        rows = self.klein_rows(picked)
        plan_moves(rows, old_codes=self.OLD)
        self.assertEqual("change", picked["status"])
        picked.pop("tagChoice")
        plan_moves(rows, old_codes=self.OLD)
        self.assertEqual(("kept", ["base-unsure:flux2k9b"]), (picked["status"], picked["flags"]))

    def test_a_file_of_yours_ending_in_a_current_tag_stays_where_named_files_of_its_tag_stay(self) -> None:
        # Lora\\Favorites is a folder of yours holding named LoRAs of several tags, and no home: they stay,
        # and so do your files of those tags beside them. No folder is made for them.
        fav = [row("fav anima", "Favorites", "anima", status="unchanged"), row("fav sdxl", "Favorites", "sdxl", status="unchanged")]
        fav.append(row("fav pony", "Favorites", "pony", status="unchanged"))
        gone = kept_row("maker - gone one (anima)", "Favorites")
        lost = kept_row("maker - gone two (sdxl)", "Favorites", reason="release-gone")
        plan_moves(zit_library(*fav, gone, lost), old_codes=self.OLD)
        for stays in fav + [gone, lost]:
            with self.subTest(stays["oldStem"]):
                self.assertNotIn("newFolder", stays)
        self.assertEqual(("kept", []), (gone["status"], gone["changed"]))

    def test_a_file_of_yours_leaves_a_folder_without_named_files_only_for_a_folder_of_its_tag(self) -> None:
        # Lora\\Mine holds no named file and is no home: what an Apply leaves of an old folder looks the same.
        # A file of yours ending in a current tag goes to that tag's home, or a folder of it the rows know;
        # for one whose tag has neither ("chroma" here) no folder is made: it stays.
        mine = kept_row("me - style (anima)", "Mine")
        astray = kept_row("me - other style (anima)", "z-image-turbo", reason="release-gone")
        lone = kept_row("me - lone (chroma)", "Mine")
        home = kept_row("me - third style (anima)", "anima")
        yours = kept_row("me - kept (anima)", "Mine", reason="kept-by-you")  # a name you chose to keep
        stale = kept_row("me - stale (zit)", "Mine")  # an old code: like "(zit)" in Lora\\GR
        plan_moves(zit_library(mine, astray, lone, home, yours, stale), old_codes=self.OLD)
        self.assertEqual((folder("anima"), "me - style (anima)", ["folder"], True),
                         (mine["newFolder"], mine["newStem"], mine["changed"], mine["selected"]))
        self.assertEqual(folder("anima"), astray["newFolder"])
        for stays in (lone, home, yours, stale):
            with self.subTest(stays["oldStem"]):
                self.assertNotIn("newFolder", stays)
                self.assertEqual("kept", stays["status"])

    def test_a_lone_file_left_in_an_old_folder_goes_to_its_tags_folder(self) -> None:
        # Unet\\flux2k after an Apply: only realdream is left, given its tag since. The 9B-base folder holds
        # one named file (no home), but the rows know it: realdream goes there.
        realdream = kept_row("realdream - v2 (flux.2-klein-9b-base)", "flux2k", reason="release-gone")
        rows = [row(f"klein {n}", "flux.2-klein-9b", "flux.2-klein-9b", status="unchanged") for n in range(4)]
        rows.append(row("klein base", "flux.2-klein-9b-base", "flux.2-klein-9b-base", status="unchanged"))
        rows += [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        plan_moves(rows + [realdream], old_codes=self.OLD)
        self.assertEqual((folder("flux.2-klein-9b-base"), "realdream - v2 (flux.2-klein-9b-base)"),
                         (realdream["newFolder"], realdream["newStem"]))

    def test_everything_else_in_the_name_stays(self) -> None:
        own = kept_row("Me -  My Training_V2  (zit)", "zit")
        plan_moves(zit_library(own), old_codes=self.OLD)
        self.assertEqual("Me -  My Training_V2  (z-image-turbo)", own["newStem"])

    def test_what_keeps_its_name(self) -> None:
        yours = kept_row("me - kept (zit)", "zit", reason="kept-by-you")
        unknown = kept_row("me - odd (zitty)", "zit")
        error = kept_row("maker - lost (zit)", "zit", status="error", reason="Civitai did not answer")
        plan_moves(zit_library(yours, unknown, error), old_codes=self.OLD)
        for moving in (yours, unknown, error):
            self.assertEqual(moving["oldStem"], moving["newStem"])
            self.assertEqual(folder("z-image-turbo"), moving["newFolder"])
            self.assertEqual(["folder"], moving["changed"])

    def test_a_file_in_a_folder_of_its_own_that_stays_keeps_its_name(self) -> None:
        # The user's own folder holds files of an old tag: nothing about it is certain enough.
        own = [kept_row(f"GR - my training {n} (zit)", "GR") for n in range(4)]
        plan_moves(zit_library(*own), old_codes=self.OLD)
        self.assertEqual([kept_row(f"GR - my training {n} (zit)", "GR") for n in range(4)], own)

    def test_planning_again_keeps_the_new_tag_and_its_flags(self) -> None:
        stuck = kept_row("me - my krea (krea2)", "krea-2")
        rows = zit_library(stuck)
        plan_moves(rows, old_codes=self.OLD)
        stuck["flags"] = ["exists"]  # as recheck_folder_flags finds the new name taken
        stuck["selected"] = False
        plan_moves(rows, old_codes=self.OLD)
        self.assertEqual(("me - my krea (krea-2)", ["exists"], False), (stuck["newStem"], stuck["flags"], stuck["selected"]))
        plan_moves(rows)  # without the old codes: as the dry run listed it
        self.assertEqual(kept_row("me - my krea (krea2)", "krea-2"), stuck)

    def test_a_new_name_already_on_disk_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "loras"
            krea = root / "krea-2"
            krea.mkdir(parents=True)
            for stem in ("me - k (krea2)", "me - k (krea-2)"):
                (krea / (stem + ".safetensors")).write_text("x", encoding="utf-8")
            path = str(krea / "me - k (krea2).safetensors")
            stuck = dict(kept_row("me - k (krea2)", "krea-2"), key=path_key(path), modelPath=path, folder=str(krea))
            rows = [stuck]
            place_moves(rows, [root], listed=[Path(path)], old_codes=self.OLD)
            self.assertEqual("me - k (krea-2)", stuck["newStem"])
            self.assertIn("exists", stuck["flags"])
            self.assertFalse(stuck["selected"])


class TaglessRowTests(unittest.TestCase):
    """A named file whose info has no base takes the tag of the folder named after a current tag it moves into."""

    OLD = {"qwen2.1": {"qwen-2", "qwen-2.1"}}

    def tagless(self, where: str) -> dict:
        found = row("lightning", where, "", flags=["empty:base", "found:huggingface"], old_base="qwen2.1")
        found["newStem"] = "lightx2v - lightning"
        found["parts"]["creator"] = "lightx2v"
        return found

    def qwen_library(self, *extra) -> list:
        rows = [row(f"qwen {n}", "qwen2.1", "qwen-2.1", old_base="qwen2.1") for n in range(4)]
        rows += [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        return rows + list(extra)

    def test_it_takes_the_tag_of_the_folder_it_moves_into(self) -> None:
        found = self.tagless("qwen2.1")
        plan_moves(self.qwen_library(found), old_codes=self.OLD)
        self.assertEqual(folder("qwen-2.1"), found["newFolder"])
        self.assertEqual("lightx2v - lightning (qwen-2.1)", found["newStem"])
        self.assertEqual("qwen-2.1", found["parts"]["base"])
        # The tag is the folder's it moves into, not its own folder's ("qwen2.1").
        self.assertEqual(["found:huggingface", "base-from-new-folder"], found["flags"])
        self.assertEqual(["base", "folder"], found["changed"])
        self.assertFalse(found["selected"])  # found elsewhere: still the user's to judge
        self.assertFalse(needs_review(["base-from-new-folder"]))  # only a hint

    def test_a_tag_taken_from_the_folder_is_undone_when_planned_again(self) -> None:
        found = self.tagless("qwen2.1")
        listed = copy.deepcopy(found)
        rows = self.qwen_library(found)
        plan_moves(rows, old_codes=self.OLD)
        restore_moved_rows(rows)
        self.assertEqual(listed, found)
        # Planned again where the folder no longer moves (its Qwen files went elsewhere): no tag.
        plan_moves(rows, old_codes=self.OLD)
        plan_moves([found] + rows[4:], old_codes=self.OLD)
        self.assertEqual(listed, found)

    def test_a_file_whose_info_names_a_base_takes_no_folder_tag(self) -> None:
        # Its base ("Zork 9") has no tag yet: the folder's is not its own, and would be learned for it on Apply.
        rows = [row(f"ill {n}", "chars", "illustrious", old_base="ill") for n in range(4)]
        rows += [row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4)]
        zork = row("zork thing", "chars", "", old_base="zork", flags=["new-base-code", "empty:base"])
        zork.update(baseModel="Zork 9", newStem="maker - zork thing")
        plan_moves(rows + [zork])
        self.assertEqual(("maker - zork thing", ""), (zork["newStem"], zork["parts"]["base"]))
        self.assertEqual(["new-base-code", "empty:base"], zork["flags"])

    def test_a_folder_that_stays_gives_no_tag(self) -> None:
        found = self.tagless("misc")
        plan_moves(self.qwen_library(found), old_codes=self.OLD)
        self.assertNotIn("newFolder", found)
        self.assertEqual(("lightx2v - lightning", ""), (found["newStem"], found["parts"]["base"]))
        self.assertIn("empty:base", found["flags"])

    def test_a_folder_of_your_own_moving_to_its_tag_gives_that_tag(self) -> None:
        # Lora\chars is the Illustrious home and becomes Lora\illustrious.
        found = self.tagless("chars")
        rows = [row(f"ill {n}", "chars", "illustrious", old_base="ill") for n in range(4)]
        rows += [row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4)]
        plan_moves(rows + [found])
        self.assertEqual(folder("illustrious"), rows[0]["newFolder"])
        self.assertEqual(folder("illustrious"), found["newFolder"])
        self.assertEqual("lightx2v - lightning (illustrious)", found["newStem"])


class MixedFolderTests(unittest.TestCase):
    """Lora\flux2 holds Klein 9B, 9B-base and 4B LoRAs, one Z-Image Base LoRA and files that keep their own
    names. Where its files go must not depend on whether an earlier dry run renamed them."""

    OLD = {"flux2k9b": {"flux.2-klein-9b", "flux.2-klein-9b-base"}}
    # Klein 9B is a clear majority, as in the real Lora\flux2 (29 of about 44): a file of yours you give a
    # current tag counts for that tag's home, and must not tip the folder out of being Klein 9B's.
    TAGS = {"flux.2-klein-9b": 10, "flux.2-klein-9b-base": 3, "flux.2-klein-4b": 1, "z-image-base": 1}

    def named(self, renamed: bool) -> list:
        """The named rows; ``renamed``: an earlier apply already gave them their new tag (but moved nothing)."""
        rows = []
        for tag, count in self.TAGS.items():
            old_base = tag if renamed else ("zib" if tag == "z-image-base" else "flux2k9b")
            rows += [row(f"{tag} {n}", "flux2", tag, old_base=old_base, status="unchanged" if renamed else "change")
                     for n in range(count)]
        return rows

    def others(self) -> list:
        rows = [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        return rows + [row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4)]

    def plan(self, named: list, own: list) -> dict:
        plan_moves(named + own + self.others(), old_codes=self.OLD)
        return {r["oldStem"]: (r.get("newFolder"), r["newStem"]) for r in named + own}

    def stale(self) -> list:
        """Files that keep their own names, still ending in the old code (or an unknown one)."""
        return [kept_row(f"me - klein {n} (flux2k9b)", "flux2") for n in range(4)] + [kept_row("me - odd (flux1k9b)", "flux2")]

    def test_the_first_dry_run_splits_the_folder(self) -> None:
        named = self.named(renamed=False)
        own = self.stale()
        planned = self.plan(named, own)
        for r in named:
            with self.subTest(r["oldStem"]):
                self.assertEqual(folder(r["parts"]["base"]), r["newFolder"])
        # The folder becomes Klein 9B's, but held 9B-base files too: a file whose old code was both
        # types' is not guessed into either. It stays, for you to look at.
        unsure = own[0]
        self.assertEqual((None, "me - klein 0 (flux2k9b)"), planned["me - klein 0 (flux2k9b)"])
        self.assertEqual(("kept", ["base-unsure:flux2k9b"], False), (unsure["status"], unsure["flags"], unsure["selected"]))
        self.assertTrue(needs_review(unsure["flags"]))
        # A code that is no old code goes along under its own name, as before.
        self.assertEqual((folder("flux.2-klein-9b"), "me - odd (flux1k9b)"), planned["me - odd (flux1k9b)"])

    def test_a_file_unsure_of_its_type_is_listed_as_it_was_when_planned_again(self) -> None:
        own = self.stale()
        rows = self.named(renamed=False) + own + self.others()
        plan_moves(rows, old_codes=self.OLD)
        restore_moved_rows(rows)  # as every later plan (or an edit) starts
        self.assertEqual(kept_row("me - klein 0 (flux2k9b)", "flux2"), own[0])
        plan_moves(rows, old_codes=self.OLD)
        plan_moves(rows)  # without the old codes: nothing is known about "flux2k9b", so nothing holds it
        self.assertEqual([], own[0]["flags"])

    def test_a_file_in_a_tag_folder_that_holds_both_its_types_keeps_its_tag(self) -> None:
        # Lora\flux.2-klein-9b holds a 9B-base file too (it splits out): "flux2k9b" is not certain there.
        named = [row(f"klein {n}", "flux.2-klein-9b", "flux.2-klein-9b", status="unchanged") for n in range(4)]
        named.append(row("klein base", "flux.2-klein-9b", "flux.2-klein-9b-base", old_base="flux.2-klein-9b"))
        sits = kept_row("me - klein (flux2k9b)", "flux.2-klein-9b")
        plan_moves(named + [sits] + self.others(), old_codes=self.OLD)
        self.assertEqual(("kept", "me - klein (flux2k9b)", ["base-unsure:flux2k9b"]), (sits["status"], sits["newStem"], sits["flags"]))
        self.assertNotIn("newFolder", sits)

    def test_a_later_dry_run_plans_the_same(self) -> None:
        first = self.plan(self.named(renamed=False), self.stale())
        again = self.plan(self.named(renamed=True), self.stale())
        for tag, count in self.TAGS.items():
            for n in range(count):
                old_base = "zib" if tag == "z-image-base" else "flux2k9b"
                self.assertEqual(first[f"maker - {tag} {n} ({old_base})"][0], again[f"maker - {tag} {n} ({tag})"][0])
        self.assertEqual({k: v for k, v in first.items() if k.startswith("me -")},
                         {k: v for k, v in again.items() if k.startswith("me -")})

    def applied(self) -> list:
        """The named rows once the first dry run was applied: renamed, in their tags' folders."""
        return [row(f"{tag} {n}", tag, tag, status="unchanged") for tag, count in self.TAGS.items() for n in range(count)]

    def test_a_held_file_is_held_after_the_rest_was_applied(self) -> None:
        own = self.stale()
        plan_moves(self.named(renamed=False) + own + self.others(), old_codes=self.OLD)
        self.assertEqual(["base-unsure:flux2k9b"] * 4, [flags for each in own[:4] for flags in each["flags"]])
        # Applied: the named files left Lora\\flux2, which no longer moves; the held files are still there.
        own = self.stale()
        plan_moves(self.applied() + own + self.others(), old_codes=self.OLD)
        for held in own[:4]:
            self.assertEqual(("kept", ["base-unsure:flux2k9b"], False), (held["status"], held["flags"], held["selected"]))
            self.assertNotIn("newFolder", held)

    def test_a_held_file_you_gave_its_tag_goes_to_its_folder_after_the_rest_was_applied(self) -> None:
        own = [kept_row("me - klein 0 (flux.2-klein-9b-base)", "flux2")] + self.stale()[1:]
        for named in (self.named(renamed=False), self.applied()):  # before and after the rest was applied
            with self.subTest(applied=named[0]["status"] == "unchanged"):
                own = [kept_row("me - klein 0 (flux.2-klein-9b-base)", "flux2")] + self.stale()[1:]
                plan_moves(named + own + self.others(), old_codes=self.OLD)
                self.assertEqual((folder("flux.2-klein-9b-base"), "me - klein 0 (flux.2-klein-9b-base)", []),
                                 (own[0]["newFolder"], own[0]["newStem"], own[0]["flags"]))
                self.assertEqual(["base-unsure:flux2k9b"], own[1]["flags"])
                if named[0]["status"] == "change":  # before: Lora\flux2 is still Klein 9B's home, and splits
                    self.assertEqual([folder(r["parts"]["base"]) for r in named], [r["newFolder"] for r in named])

    def test_files_you_gave_a_current_tag_go_to_their_tags_folder(self) -> None:
        # Between the runs the user retagged the files that keep their own names.
        own = [kept_row(f"me - klein {n} (flux.2-klein-9b)", "flux2") for n in range(2)]
        own += [kept_row(f"me - klein base {n} (flux.2-klein-9b-base)", "flux2") for n in range(2)]
        own.append(kept_row("me - odd (flux1k9b)", "flux2"))
        named = self.named(renamed=False)
        planned = self.plan(named, own)
        first = self.plan(self.named(renamed=False), self.stale())
        self.assertEqual({r["oldStem"]: first[r["oldStem"]] for r in named}, {r["oldStem"]: planned[r["oldStem"]] for r in named})
        self.assertEqual(folder("flux.2-klein-9b"), planned["me - klein 0 (flux.2-klein-9b)"][0])
        self.assertEqual((folder("flux.2-klein-9b-base"), "me - klein base 0 (flux.2-klein-9b-base)"),
                         planned["me - klein base 0 (flux.2-klein-9b-base)"])
        self.assertEqual(["folder"], own[2]["changed"])

    def test_files_of_an_old_code_count_for_no_base(self) -> None:
        # Counted as Turbo's, your own folder of "(zit)" trainings would hold too many of its files
        # for Lora\zit to stay Turbo's home, and nothing would move.
        mine = [kept_row(f"GR - mine {n} (zit)", "GR") for n in range(4)]
        rows = zit_library(*mine)
        plan_moves(rows, old_codes={"zit": {"z-image-turbo"}})
        self.assertEqual(folder("z-image-turbo"), rows[0]["newFolder"])
        self.assertEqual([kept_row(f"GR - mine {n} (zit)", "GR") for n in range(4)], mine)

    def test_your_own_folder_of_an_old_code_takes_no_home_from_the_real_one(self) -> None:
        # Lora\Turbo holds the Turbo LoRAs (it is no old tag's folder, so only being the home moves it);
        # Lora\GR holds more of your own "(zit)" trainings than it holds LoRAs.
        rows = [row(f"zit {n}", "Turbo", "z-image-turbo", old_base="zit") for n in range(5)]
        rows += [row(f"anima {n}", "anima", "anima", status="unchanged") for n in range(3)]
        mine = [kept_row(f"GR - mine {n} (zit)", "GR") for n in range(6)]
        plan_moves(rows + mine, old_codes={"zit": {"z-image-turbo"}})
        self.assertEqual(folder("z-image-turbo"), rows[0]["newFolder"])
        self.assertEqual([kept_row(f"GR - mine {n} (zit)", "GR") for n in range(6)], mine)


class TagSpellingTests(unittest.TestCase):
    """A tag read off a file or folder name is the canonical tag whatever its case: "(SDXL)" and
    Lora\\SDXL mean sdxl, and never make a second folder."""

    @staticmethod
    def layout(root: str, join) -> tuple:
        def at(where: str) -> str:
            return join(root, where)

        def named(name: str, where: str, base: str, old_base: str, status: str = "change") -> dict:
            old = f"maker - {name} ({old_base})"
            return {"key": join(at(where), old), "folder": at(where), "oldStem": old, "newStem": f"maker - {name} ({base})",
                    "parts": {"creator": "maker", "title": name, "version": "", "precision": "", "base": base},
                    "changed": ["base"], "flags": [], "status": status, "selected": True}

        def own(stem: str, where: str) -> dict:
            return {"key": join(at(where), stem), "folder": at(where), "oldStem": stem, "newStem": stem, "parts": {},
                    "changed": [], "flags": [], "status": "kept", "reason": "not-on-civitai", "selected": False}

        rows = [named(f"ill {n}", "Characters", "illustrious", "ill") for n in range(5)]
        rows += [named(f"sdxl {n}", "sdxl", "sdxl", "sdxl", status="unchanged") for n in range(4)]
        rows += [named(f"pony {n}", "pony", "pony", "pony", status="unchanged") for n in range(4)]
        upper, lower = own("me - my char (SDXL)", "Characters"), own("me - my char2 (sdxl)", "Characters")
        return rows + [upper, lower], upper, lower, at

    def test_a_tag_in_capitals_goes_to_the_tags_folder(self) -> None:
        # Lora\\Characters is the Illustrious home and becomes Lora\\illustrious; your SDXL trainings in it
        # go to the SDXL folder, however their names spell the tag.
        import ntpath
        import posixpath
        import types
        for system, join, case_sensitive in (("windows", ntpath.join, False), ("posix", posixpath.join, True)):
            with self.subTest(system):
                fake_os = types.SimpleNamespace(path=ntpath if system == "windows" else posixpath,
                                                sep="\\" if system == "windows" else "/",
                                                stat=mock.Mock(side_effect=OSError))
                keep_case = (lambda text: text) if case_sensitive else (lambda text: text.lower())
                with mock.patch.object(rename_folders, "os", fake_os), mock.patch.object(rename_folders, "path_key", keep_case):
                    root = "D:\\models\\loras" if system == "windows" else "/models/loras"
                    rows, upper, lower, at = self.layout(root, join)
                    plan_moves(rows)
                self.assertEqual(at("illustrious"), rows[0]["newFolder"])
                self.assertEqual((at("sdxl"), "me - my char (SDXL)"), (upper.get("newFolder"), upper["newStem"]))
                self.assertEqual(at("sdxl"), lower.get("newFolder"))

    def test_a_tag_taken_from_a_folder_in_capitals_is_the_canonical_tag(self) -> None:
        # Lora\\xl (an old tag) follows into the SDXL home, spelled Lora\\SDXL.
        rows = [row(f"sdxl {n}", "SDXL", "sdxl", status="unchanged") for n in range(4)]
        rows += [row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4)]
        rows += [row(f"xl {n}", "xl", "sdxl", old_base="xl") for n in range(2)]
        found = row("lightning", "xl", "", flags=["empty:base", "found:huggingface"], old_base="xl")
        found["newStem"] = "maker - lightning"
        plan_moves(rows + [found])
        self.assertEqual(folder("SDXL"), found["newFolder"])
        self.assertEqual(("maker - lightning (sdxl)", "sdxl"), (found["newStem"], found["parts"]["base"]))

    def test_an_old_code_takes_the_tag_as_names_carry_it(self) -> None:
        own = kept_row("me - mine (xl)", "xl")
        rows = [row(f"xl {n}", "xl", "sdxl", old_base="xl") for n in range(4)]
        rows += [row(f"pony {n}", "pony", "pony", status="unchanged") for n in range(4)]
        plan_moves(rows + [own], old_codes={"xl": {"SDXL"}})  # a tag typed "SDXL" in the Base codes list
        self.assertEqual("me - mine (sdxl)", own["newStem"])


class OldCodeOwnFilesTests(unittest.TestCase):
    """Your own files ending in an old code that became one tag count for that tag: their name says it."""

    LEARNED = {"ZImageTurbo": "zit", "Illustrious": "ill"}
    OLD = {"zit": {"z-image-turbo"}, "ill": {"illustrious"}}

    def library(self, own_tag: str) -> list:
        rows = [row(f"t{n}", "zit", "z-image-turbo", old_base="zit") for n in range(2)]
        rows += [kept_row(f"me - mine {n} ({own_tag})", "zit") for n in range(5)]
        rows += [row(f"s{n}", "sdxl", "sdxl", status="unchanged") for n in range(4)]
        rows += [row(f"c{n}", "Characters", "illustrious", old_base="ill") for n in range(4)]
        rows += [row(f"p{n}", "Styles", "pony", status="unchanged") for n in range(4)]
        for each in rows:
            each["baseModel"] = {"z-image-turbo": "ZImageTurbo", "sdxl": "SDXL 1.0", "illustrious": "Illustrious",
                                 "pony": "Pony"}.get(each["parts"].get("base", ""), "")
        return rows

    def test_a_folder_mostly_of_your_files_in_an_old_code_is_still_its_tags_home(self) -> None:
        # Lora\zit holds 2 Turbo LoRAs and 5 of your own "(zit)" trainings: it is the Turbo home, so the
        # library is kept one folder per tag and is re-sorted.
        expected = {folder("zit"): folder("z-image-turbo"), folder("Characters"): folder("illustrious"),
                    folder("Styles"): folder("pony")}
        for own_tag in ("zit", "z-image-turbo"):  # before and after a dry run swapped the old code
            with self.subTest(own_tag):
                moves = folder_moves(self.library(own_tag), learned=self.LEARNED, old_codes=self.OLD)
                self.assertEqual(expected, moves)


class RenamedInPlaceTests(unittest.TestCase):
    """An apply that renamed the files of an old tag's folder but moved none: the next plan still moves them."""

    def test_a_folder_named_after_the_old_code_of_its_files_base_still_moves(self) -> None:
        rows = [row(f"zit {n}", "zit", "z-image-turbo", old_base=tag, status=status)
                for n, (tag, status) in enumerate([("zit", "change")] * 3)]
        renamed = [row(f"zit {n}", "zit", "z-image-turbo", status="unchanged") for n in range(3)]
        for r in rows + renamed:
            r["baseModel"] = "ZImageTurbo"
        learned = {"ZImageTurbo": "zit"}
        plan_moves(rows, learned=learned, old_codes={"zit": {"z-image-turbo"}})
        plan_moves(renamed, learned=learned, old_codes={"zit": {"z-image-turbo"}})
        self.assertEqual([folder("z-image-turbo")] * 3, [r.get("newFolder") for r in rows])
        self.assertEqual([folder("z-image-turbo")] * 3, [r.get("newFolder") for r in renamed])


class OtherDriveTests(unittest.TestCase):
    """A folder that is a link to another drive: no file can be renamed into it or out of it."""

    def _plan(self, rows: list, far: str) -> None:
        def drive(path: str) -> int:
            return 2 if _norm(path).startswith(_norm(folder(far))) else 1

        with mock.patch.object(rename_folders, "_drive", drive):
            plan_moves(rows)

    def test_a_home_on_another_drive_keeps_its_folder_and_its_files_their_new_names(self) -> None:
        rows = zit_library(kept_row("me - my training (zit)", "zit"))
        self._plan(rows, "zit")
        self.assertFalse(any("newFolder" in r for r in rows))
        self.assertEqual({"change"}, {r["status"] for r in rows[:5]})
        self.assertEqual("maker - zit 0 (z-image-turbo)", rows[0]["newStem"])
        # The same library on one drive moves.
        rows = zit_library()
        self._plan(rows, "elsewhere")
        self.assertEqual({folder("z-image-turbo")}, {r.get("newFolder") for r in rows[:5]})

    def test_a_file_stays_when_its_bases_home_is_on_another_drive(self) -> None:
        for far in ("pony", "ill"):
            stray = row("stray", "ill", "pony", old_base="ill")
            self._plan(library(stray), far)
            self.assertNotIn("newFolder", stray)

    def test_the_drive_of_a_folder_not_made_yet_is_its_parents(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            here = os.stat(tmpdir).st_dev
            self.assertEqual(here, rename_folders._drive(tmpdir))
            self.assertEqual(here, rename_folders._drive(os.path.join(tmpdir, "new", "tag")))


class FolderFlagTests(unittest.TestCase):
    def _twins(self, same_file_by: str) -> tuple:
        """The kept copy takes the name its extra copy holds."""
        keep = dict(row("glow", "pony", "pony", old_base="pny"), oldStem="Glow raw")
        copy_ = dict(kept_row("maker - glow (pony)", "pony", status="duplicate", reason="duplicate"),
                     survivorKey=keep["key"], survivorPath=keep["modelPath"], sameFileBy=same_file_by)
        listing = {path_key(folder("pony")): {path_key("Glow raw"), path_key("maker - glow (pony)")}}
        recheck_folder_flags([keep, copy_], {path_key(folder("pony"))}, listing)
        return keep, copy_

    def test_the_kept_copy_may_take_the_name_of_an_extra_copy_that_goes(self) -> None:
        for known_by in ("file", "hash"):
            keep, _copy = self._twins(known_by)
            self.assertEqual(([], True), (keep["flags"], keep["selected"]))

    def test_the_name_of_a_copy_that_may_be_another_file_stays_taken(self) -> None:
        keep, _copy = self._twins("none")
        self.assertEqual((["exists"], False), (keep["flags"], keep["selected"]))

    def test_one_folder_of_many_files_is_checked_quickly(self) -> None:
        rows = [row(f"m{n}", "pony", "pony", old_base="pny") for n in range(20)]

        class Stems(set):
            """Fails when the whole folder is gone through for one file."""

            def __iter__(self):
                raise AssertionError("went through every name")

        key = path_key(folder("pony"))
        recheck_folder_flags(rows, {key}, {key: Stems(path_key(r["oldStem"]) for r in rows)})
        self.assertTrue(all(r["selected"] for r in rows))

    def test_a_name_taken_in_the_target_folder_is_flagged(self) -> None:
        stray = row("stray", "ill", "pony", old_base="ill")
        rows = library(stray)
        plan_moves(rows)
        listing = {path_key(folder("pony")): {"maker - stray (pony)"}, path_key(folder("ill")): {"maker - stray (ill)"}}
        recheck_folder_flags(rows, {path_key(folder("pony")), path_key(folder("ill"))}, listing)
        self.assertIn("exists", stray["flags"])
        self.assertFalse(stray["selected"])

    def test_two_files_moving_onto_one_name_collide(self) -> None:
        a = row("same", "ill", "pony", old_base="ill")
        b = dict(row("same", "ill", "pony", old_base="ill"), key="other", oldStem="maker - same copy (ill)")
        rows = library(a, b)
        plan_moves(rows)
        recheck_folder_flags(rows, {path_key(folder("pony")), path_key(folder("ill"))}, {})
        self.assertIn("collision", a["flags"])
        self.assertIn("collision", b["flags"])


class BaseConflictTests(unittest.TestCase):
    """As the renamer calls them: the table's tags of the bases this library has met (``met``),
    and the codes the library learned for them before the table (``raw_codes``)."""

    CODES = {
        "Flux.1 D": "flux1d", "Krea 2": "krea2", "ZImageBase": "zib", "ZImageTurbo": "zit",
        "Wan Video 2.2 I2V-A14B": "wan2.2 14b i2v", "Wan Video 2.2 T2V-A14B": "wan2.2 14b t2v",
        "Pony": "pny", "Illustrious": "ill", "NoobAI": "pny",
    }
    TAGS = {base: type_of(base).tag for base in CODES}

    def conflict(self, version: str, base: str) -> str:
        return base_conflict(version, base, self.TAGS, aliases=self.CODES)

    def test_a_version_named_for_another_base(self) -> None:
        self.assertEqual("krea2", self.conflict("krea2 v1.0", "Flux.1 D"))
        self.assertEqual("t2v", self.conflict("Wan2.2 T2V high", "Wan Video 2.2 I2V-A14B"))

    def test_the_learned_short_codes_still_name_a_base(self) -> None:
        # The table's tags alone ("z-image-turbo", "illustrious") have no "zit" or "ill" in them.
        self.assertEqual("", base_conflict("ZIT v1.0", "ZImageBase", self.TAGS))
        self.assertEqual("zit", self.conflict("ZIT v1.0", "ZImageBase"))
        self.assertEqual("ZImageTurbo", base_named_by("zit", self.TAGS, exclude="ZImageBase", aliases=self.CODES))
        self.assertEqual("ill", self.conflict("ill v3", "Pony"))
        self.assertEqual("Illustrious", base_named_by("ill", self.TAGS, exclude="Pony", aliases=self.CODES))

    def test_a_code_two_types_shared_names_neither(self) -> None:
        # Pony and NoobAI once shared "pny"; they are two types now.
        self.assertEqual("pny", self.conflict("pny v2", "Illustrious"))
        self.assertEqual("", base_named_by("pny", self.TAGS, exclude="Illustrious", aliases=self.CODES))

    def test_only_the_bases_given_count(self) -> None:
        # A learned code of a base this library has not met is no word of any base.
        self.assertEqual("", base_conflict("ZIT v1.0", "ZImageBase", {"ZImageBase": "z-image-base"}, aliases=self.CODES))

    def test_names_that_fit_their_base(self) -> None:
        for version, base in (
            ("ZIT and ZIB v2.0", "ZImageBase"),
            ("ZIT - V2", "ZImageTurbo"),
            ("Wan2.2 I2V Highnoise", "Wan Video 2.2 I2V-A14B"),
            ("v1.0", "Pony"),
            ("v1.2 FLUX", "Flux.1 D"),
            ("Illustrious2+NoobAI v.4", "Illustrious"),
            ("", "Pony"),
        ):
            self.assertEqual("", self.conflict(version, base), version)


class ApplyMoveTests(unittest.TestCase):
    def test_a_moving_file_and_its_sidecars_go_to_the_new_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ill, pony = Path(tmp) / "ill", Path(tmp) / "pony"
            ill.mkdir()
            pony.mkdir()
            stem = "maker - stray (pony)"
            for suffix in (".safetensors", ".civitai.info", ".preview.png"):
                (ill / (stem + suffix)).write_text("x", encoding="utf-8")
            own = ill / (stem + ".safetensors")
            moving = {
                "key": path_key(str(own)), "modelPath": str(own), "folder": str(ill), "newFolder": str(pony),
                "oldStem": stem, "newStem": stem, "status": "change", "flags": [],
            }
            steps, skipped = plan([moving], {moving["key"]}, set())
            self.assertEqual([], skipped)
            self.assertEqual(
                sorted(str(pony / (stem + s)) for s in (".safetensors", ".civitai.info", ".preview.png")),
                sorted(step["to"] for step in steps),
            )


class UntrackedFileTests(unittest.TestCase):
    """A model file the dry run does not cover (no Civitai info) goes along with a home that moves."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "loras"
        self.zit, self.anima, self.new = self.root / "zit", self.root / "anima", self.root / "z-image-turbo"
        self.zit.mkdir(parents=True)
        self.anima.mkdir()
        self.journal = RenameJournal(Path(self._tmp.name))
        self.rows = [self._named(self.zit, f"zit {n}", "z-image-turbo", "zit") for n in range(3)]
        self.rows += [self._named(self.anima, f"anima {n}", "anima", "anima") for n in range(3)]

    def _named(self, where: Path, title: str, base: str, old_base: str) -> dict:
        old, new = f"maker - {title} ({old_base})", f"maker - {title} ({base})"
        for suffix in (".safetensors", ".civitai.info"):
            (where / (old + suffix)).write_text("x", encoding="utf-8")
        path = str(where / (old + ".safetensors"))
        return {
            "key": path_key(path), "modelId": "1", "modelPath": path, "folder": str(where), "modelType": "lora",
            "oldStem": old, "newStem": new, "status": "change" if old != new else "unchanged",
            "parts": {"creator": "maker", "title": title, "version": "", "precision": "", "base": base},
            "changed": ["base"] if old != new else [], "flags": [], "selected": old != new,
        }

    def _listed(self) -> list:
        return [Path(row["modelPath"]) for row in self.rows]

    def test_a_file_without_info_moves_with_its_folder_and_the_old_folder_goes(self) -> None:
        for name in ("my training.safetensors", "my training.preview.png"):
            (self.zit / name).write_text("mine", encoding="utf-8")
        added = place_moves(self.rows, [self.root], listed=self._listed())
        self.assertEqual(1, len(added))
        own = added[0]
        self.assertIn(own, self.rows)
        self.assertEqual(("change", UNTRACKED), (own["status"], own["reason"]))
        self.assertEqual(("my training", "my training"), (own["oldStem"], own["newStem"]))
        self.assertEqual(str(self.new), own["newFolder"])
        self.assertEqual(["folder"], own["changed"])
        self.assertEqual("lora", own["modelType"])
        self.assertTrue(own["selected"])

        selected = {row["key"] for row in self.rows if row.get("selected")}
        steps, skipped = plan(self.rows, selected, set())
        self.assertEqual([], skipped)
        result = apply_steps(steps, self.journal, roots=[self.root])
        self.assertEqual([], result["skipped"])
        self.assertFalse(self.zit.exists(), "nothing the dry run does not list is left in it")
        self.assertTrue({"my training.safetensors", "my training.preview.png"} <= {p.name for p in self.new.iterdir()})

    def test_a_file_without_info_in_a_folder_that_stays_is_not_listed(self) -> None:
        (self.anima / "my training.safetensors").write_text("mine", encoding="utf-8")
        self.assertEqual([], place_moves(self.rows, [self.root], listed=self._listed()))
        self.assertEqual(6, len(self.rows))

    def test_a_file_the_dry_run_lists_is_never_listed_again(self) -> None:
        # A stopped dry run: this entry has no row yet, but it is not a file without Civitai info.
        (self.zit / "maker - later (zit).safetensors").write_text("x", encoding="utf-8")
        listed = self._listed() + [self.zit / "maker - later (zit).safetensors"]
        self.assertEqual([], place_moves(self.rows, [self.root], listed=listed))

    def test_a_file_without_info_never_says_where_a_home_is(self) -> None:
        # Many untracked "(zit)" files would make zit the home of the old tag, not of z-image-turbo.
        for n in range(8):
            (self.zit / f"old {n} (zit).safetensors").write_text("x", encoding="utf-8")
        added = place_moves(self.rows, [self.root], listed=self._listed())
        self.assertEqual(8, len(added))
        self.assertEqual({str(self.new)}, {row.get("newFolder") for row in self.rows if row["folder"] == str(self.zit)})


class DeleteTests(unittest.TestCase):
    def test_a_deleted_entry_sends_its_file_and_sidecars_to_the_bin_and_is_not_renamed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = "maker - unwanted (pony)"
            for suffix in (".safetensors", ".civitai.info", ".preview.png", ".zip"):
                (folder / (stem + suffix)).write_text("x", encoding="utf-8")
            own = folder / (stem + ".safetensors")
            row = {
                "key": path_key(str(own)), "modelPath": str(own), "folder": str(folder),
                "oldStem": stem, "newStem": "maker - wanted (pony)", "status": "change", "flags": [],
            }
            steps, skipped = plan([row], {row["key"]}, set(), {row["key"]})
            self.assertEqual([], skipped)
            self.assertEqual({"trash"}, {step["kind"] for step in steps})
            self.assertTrue(all(step["delete"] and step["to"] == "" for step in steps))
            # Only the kinds the plugin knows go; the zip of that name stays.
            self.assertEqual(
                sorted(str(folder / (stem + s)) for s in (".safetensors", ".civitai.info", ".preview.png")),
                sorted(step["from"] for step in steps),
            )

    def test_a_deletion_needs_no_kept_copy(self) -> None:
        from comfy_updater.rename_apply import _copy_problem, _survivor_problem

        step = {"kind": "trash", "from": "a.safetensors", "to": "", "entry": "a", "delete": True}
        self.assertIsNone(_survivor_problem([step], {"a.safetensors"}))
        self.assertIsNone(_copy_problem([step]))


if __name__ == "__main__":
    unittest.main()
