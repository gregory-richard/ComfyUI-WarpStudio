from __future__ import annotations

import json
from pathlib import Path
import re
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

from comfy_updater.path_identity import path_key
from comfy_updater.civitai_client import CivitaiRequestError
from comfy_updater.comfy_queue import NamingModelError
from comfy_updater.naming_ai import GROUP_INTRO
from comfy_updater.new_model import tag_of
from comfy_updater.rename_apply import apply_steps, plan
from comfy_updater.rename_store import AnswerCache, BaseCodeStore, DecisionStore, RenameJournal
from comfy_updater.rename_status import rename_status
from comfy_updater import renamer
from comfy_updater.renamer import collect_entries, name_groups, run_dry_run

from test_renamer_classify import classify


def write_safetensors(path: Path, tensors: dict) -> None:
    header = {name: {"dtype": dtype, "shape": list(shape), "data_offsets": [0, 0]} for name, (dtype, shape) in tensors.items()}
    raw = json.dumps(header).encode("utf-8")
    with open(path, "wb") as handle:
        handle.write(struct.pack("<Q", len(raw)))
        handle.write(raw)
        handle.write(b"\x00" * 16)


def write_entry(folder: Path, stem: str, model_id, version_id, sha256: str, weights=True, base=None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    info = {"modelId": model_id, "id": version_id, "files": [{"id": 1, "type": "Model", "hashes": {"SHA256": sha256}}]}
    if base is not None:
        info["baseModel"] = base
    (folder / (stem + ".civitai.info")).write_text(json.dumps(info), encoding="utf-8")
    path = folder / (stem + ".safetensors")
    if weights is True:
        path.write_bytes(b"weights")
    elif callable(weights):
        weights(path)
    return path


def live_model(model_id, name, creator, model_type, versions, description="") -> dict:
    return {
        "id": model_id,
        "name": name,
        "type": model_type,
        "creator": {"username": creator},
        "description": description,
        "modelVersions": versions,
    }


def live_version(version_id, name, base, files) -> dict:
    return {"id": version_id, "name": name, "baseModel": base, "files": files}


def live_file(file_id, sha256, name="", file_type="Model", fp=None) -> dict:
    item = {"id": file_id, "name": name or f"file{file_id}.safetensors", "type": file_type, "hashes": {"SHA256": sha256.upper()}}
    if fp:
        item["metadata"] = {"fp": fp}
    return item


GROUP_HEADER = re.compile(r"^Model (\d+):\n", re.MULTILINE)


class FakeClient:
    def __init__(self, models: dict) -> None:
        self.models = {str(k): v for k, v in models.items()}

    def get_model(self, model_id, *, raise_on_error=False):
        value = self.models[str(model_id)]
        if isinstance(value, Exception):
            raise value
        return value


class FakeGenerator:
    """Records every batch; answers from a script per model title found in the message."""

    def __init__(self, script: dict, fail_on_call: int = 0) -> None:
        self.script = {key: list(value) if isinstance(value, list) else [value] for key, value in script.items()}
        self.calls: list = []
        self.max_lengths: list = []
        self.fail_on_call = fail_on_call

    def generate(self, messages, max_lengths=None):
        self.calls.append(list(messages))
        self.max_lengths.append(max_lengths)
        if self.fail_on_call and len(self.calls) == self.fail_on_call:
            raise NamingModelError("ComfyUI failed in TextGenerateV2: out of memory")
        answers = []
        for message in messages:
            if message.startswith(GROUP_INTRO):
                message = message[len(GROUP_INTRO):].lstrip("\n")  # the worked example is not a question
            sections = GROUP_HEADER.split(message)
            if len(sections) == 1:
                answers.append(self.answer(message))
                continue
            # A grouped question: answer every "Model N:" section under the same header.
            numbers, bodies = sections[1::2], sections[2::2]
            answers.append("\n\n".join(f"Model {n}:\n{self.answer(body)}" for n, body in zip(numbers, bodies)))
        return answers

    def answer(self, message):
        for key, queue in self.script.items():
            if f"Model title: {key}\n" in message:
                return queue.pop(0) if len(queue) > 1 else queue[0]
        return ""

    @property
    def messages(self):
        return [m for batch in self.calls for m in batch]


def no_progress(current, total, message):
    pass


LUMEGRID = "Lumegrid (Krea 2 / Z-Image / Qwen) - Realism LoRA"
QSD = "QSD Speed LoRA [SDXL, Pony, Illustrious]"
AURA = "Aura By Calm Ridge Krea2"


class NamingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.lora = self.root / "loras"
        self.unet = self.root / "unet"
        self.roots = {"lora": [self.lora], "unet": [self.unet]}
        self.decisions = DecisionStore(self.data)
        self.base_codes = BaseCodeStore(self.data)
        self.base_codes.override("Krea 2", "krea2")
        self.base_codes.override("SDXL 1.0", "sdxl")
        self.cache = AnswerCache(self.data)
        self.emitted: list = []

    def dry_run(self, models: dict, generator, **kwargs):
        return run_dry_run(
            self.roots,
            FakeClient(models),
            generator,
            decisions=self.decisions,
            base_codes=self.base_codes,
            cache=self.cache,
            clip_name="qwen3.safetensors",
            progress=no_progress,
            emit=self.emitted.append,
            control=None,
            **kwargs,
        )

    def lumegrid(self) -> dict:
        write_entry(self.lora, "tidemint - lumegrid (krea2)", 100, 1001, "aa")
        return {
            100: live_model(100, LUMEGRID, "tidemint", "LORA", [
                live_version(1001, "Krea 2 Zest Preview FIX", "Krea 2", [live_file(5001, "aa")]),
            ]),
        }

    def row(self, rows, stem_start: str) -> dict:
        matches = [r for r in rows if r["oldStem"].startswith(stem_start)]
        self.assertEqual(len(matches), 1, rows)
        return matches[0]

    def test_the_folder_moves_know_the_model_roots(self) -> None:
        # A tag folder never moves a model root, nor goes outside them all (rename_folders.plan_moves).
        models = self.lumegrid()
        generator = FakeGenerator({LUMEGRID: "title: lumegrid realism\noriginal:\nversion 1: zest preview fix"})
        with mock.patch.object(renamer, "plan_moves") as plan_moves:
            self.dry_run(models, generator)
        self.assertEqual([str(self.lora), str(self.unet)], plan_moves.call_args.kwargs["roots"])

    def test_lumegrid_row(self) -> None:
        models = self.lumegrid()
        generator = FakeGenerator({LUMEGRID: "title: lumegrid realism\noriginal:\nversion 1: zest preview fix"})
        summary, rows = self.dry_run(models, generator)
        row = self.row(rows, "tidemint - lumegrid")
        self.assertEqual(row["newStem"], "tidemint - lumegrid realism - zest preview fix (krea2)")
        self.assertEqual(row["status"], "change")
        self.assertEqual(row["flags"], [])
        self.assertTrue(row["selected"])
        self.assertEqual(row["parts"], {
            "creator": "tidemint", "title": "lumegrid realism", "version": "zest preview fix",
            "precision": "", "base": "krea2",
        })
        self.assertEqual(row["changed"], ["title", "version"])
        self.assertEqual(row["fileKey"], "file:5001")
        # Carried for re-assembly after an edit and for the sidecar title after apply.
        self.assertEqual(row["baseModel"], "Krea 2")
        self.assertEqual(row["liveTitle"], LUMEGRID)
        self.assertFalse(row["metadataOnly"])
        self.assertEqual(row["key"], path_key(str(self.lora / "tidemint - lumegrid (krea2).safetensors")))
        self.assertEqual(summary["entries"], 1)
        self.assertEqual(summary["change"], 1)
        self.assertEqual(summary["flagged"], 0)
        self.assertEqual(self.emitted, rows)
        message = generator.messages[0]
        self.assertIn("Creator: tidemint\n", message)
        self.assertIn("1. Krea 2 Zest Preview FIX [base: Krea 2]", message)
        self.assertNotIn("New base models", message)

    def qsd(self) -> dict:
        write_entry(self.lora, "qsd 4step fp16 (sdxl)", 200, 2001, "bb")
        return {
            200: live_model(200, QSD, "7qX", "LORA", [
                live_version(2001, "qsd_sdxl_4step_lora_fp16", "SDXL 1.0", [live_file(6001, "bb")]),
            ], description="<p>Re-upload. <b>Original</b> model by fernwick, see the paper.</p>"),
        }

    def test_invented_version_gets_one_retry_then_flag(self) -> None:
        models = self.qsd()
        answer = "title: qsd speed\noriginal:\nversion 1: v4"
        generator = FakeGenerator({QSD: [answer, answer]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.calls), 2)
        self.assertEqual(len(generator.messages), 2)
        self.assertIn("\"v4\"", generator.messages[1])
        self.assertNotIn("\"v4\"", generator.messages[0])
        row = self.row(rows, "qsd")
        self.assertEqual(row["newStem"], "7qx - qsd speed - v4 (sdxl)")
        self.assertIn("invented:v4", row["flags"])
        self.assertFalse(row["selected"])
        self.assertEqual(self.cache._answers, {})

    def test_retry_that_fixes_the_answer_is_cached(self) -> None:
        models = self.qsd()
        generator = FakeGenerator({QSD: ["title: qsd speed\noriginal:\nversion 1: v4",
                                         "title: qsd speed\noriginal:\nversion 1: 4step"]})
        _summary, rows = self.dry_run(models, generator)
        row = self.row(rows, "qsd")
        self.assertEqual(row["newStem"], "7qx - qsd speed - 4step (sdxl)")
        self.assertEqual(row["flags"], [])
        self.assertTrue(row["selected"])
        self.assertEqual(len(self.cache._answers), 1)

    def test_empty_output_is_unparsed_retried_and_never_cached(self) -> None:
        models = self.qsd()
        generator = FakeGenerator({})  # every answer ""
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        row = self.row(rows, "qsd")
        self.assertIn("unparsed", row["flags"])
        self.assertFalse(row["selected"])
        self.assertEqual(self.cache._answers, {})

    def test_maker_from_description_until_confirmed(self) -> None:
        models = self.qsd()
        answer = "title: qsd speed\noriginal: fernwick\nversion 1: 4step"
        _summary, rows = self.dry_run(models, FakeGenerator({QSD: answer}))
        row = self.row(rows, "qsd")
        self.assertEqual(row["parts"]["creator"], "fernwick")
        self.assertEqual(row["newStem"], "fernwick - qsd speed - 4step (sdxl)")
        self.assertIn("maker-from-description", row["flags"])
        self.assertTrue(row["selected"])  # information only: stays ticked

        self.decisions.set_model(200, creator="fernwick")
        self.emitted = []
        _summary, rows = self.dry_run(models, FakeGenerator({QSD: answer}))
        row = self.row(rows, "qsd")
        self.assertEqual(row["parts"]["creator"], "fernwick")
        self.assertNotIn("maker-from-description", row["flags"])
        self.assertTrue(row["selected"])

    def test_maker_not_in_description_is_retried_and_flagged(self) -> None:
        models = self.qsd()
        answer = "title: qsd speed\noriginal: stabilityai\nversion 1: 4step"
        generator = FakeGenerator({QSD: [answer, answer]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        self.assertIn("\"stabilityai\"", generator.messages[1])
        row = self.row(rows, "qsd")
        self.assertIn("maker-not-in-description", row["flags"])

    def test_maker_check_reads_the_credit_lines_past_the_excerpt(self) -> None:
        models = self.qsd()
        models[200]["description"] = "<p>" + "filler words " * 400 + "</p><p>Original by fernwick.</p>"
        answer = "title: qsd speed\noriginal: fernwick\nversion 1: 4step"
        generator = FakeGenerator({QSD: answer})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 1)
        self.assertIn("Credit lines (only for the original line): Original by fernwick.", generator.messages[0])
        self.assertNotIn("maker-not-in-description", self.row(rows, "qsd")["flags"])

    def test_maker_only_outside_the_credit_lines_is_retried_and_flagged(self) -> None:
        models = self.qsd()
        # "fernwick" is in the description, but not in a sentence the AI saw.
        models[200]["description"] = "<p>Thanks to fernwick for the paper.</p><p>Re-upload, see the paper.</p>"
        answer = "title: qsd speed\noriginal: fernwick\nversion 1: 4step"
        generator = FakeGenerator({QSD: [answer, answer]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        self.assertIn("maker-not-in-description", self.row(rows, "qsd")["flags"])

    def test_decision_title_wins_and_locked_matching_stem_is_unchanged(self) -> None:
        models = self.lumegrid()
        answer = "title: lumegrid realism\noriginal:\nversion 1: zest preview fix"
        self.decisions.set_model(100, title="lumegrid")
        _summary, rows = self.dry_run(models, FakeGenerator({LUMEGRID: answer}))
        row = self.row(rows, "tidemint")
        self.assertEqual(row["newStem"], "tidemint - lumegrid - zest preview fix (krea2)")
        self.assertEqual(row["changed"], ["version"])

        self.decisions.lock_applied(100, "lumegrid", "tidemint", {"1001": ""}, {})
        # A ComfyUI restart: the lock, including its empty version, must survive the reload.
        self.decisions = DecisionStore(self.data)
        self.emitted = []
        summary, rows = self.dry_run(models, FakeGenerator({LUMEGRID: answer}))
        row = self.row(rows, "tidemint")
        self.assertEqual(row["newStem"], "tidemint - lumegrid (krea2)")
        self.assertEqual(row["status"], "unchanged")
        self.assertFalse(row["selected"])
        self.assertEqual(row["changed"], [])
        self.assertEqual(summary["unchanged"], 1)

    def test_cache_hit_skips_the_ai(self) -> None:
        models = self.lumegrid()
        answer = "title: lumegrid realism\noriginal:\nversion 1: zest preview fix"
        self.dry_run(models, FakeGenerator({LUMEGRID: answer}))
        generator = FakeGenerator({LUMEGRID: answer})
        self.emitted = []
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(generator.calls, [])
        self.assertEqual(self.row(rows, "tidemint")["newStem"], "tidemint - lumegrid realism - zest preview fix (krea2)")

    def test_cache_key_includes_the_naming_model(self) -> None:
        models = self.lumegrid()
        answer = "title: lumegrid realism\noriginal:\nversion 1: zest preview fix"
        self.dry_run(models, FakeGenerator({LUMEGRID: answer}))
        generator = FakeGenerator({LUMEGRID: answer})
        groups, _rows = classify(collect_entries(self.roots), FakeClient(models), self.decisions)
        name_groups(groups, generator, decisions=self.decisions, base_codes=self.base_codes, cache=self.cache,
                    clip_name="gemma.safetensors", progress=no_progress, emit=self.emitted.append, control=None)
        self.assertEqual(len(generator.calls), 1)

    def test_two_groups_with_the_same_stem_collide(self) -> None:
        write_entry(self.lora, "a one", 300, 3001, "c1")
        write_entry(self.lora, "a two", 301, 3011, "c2")
        models = {
            300: live_model(300, "Same Thing", "maker", "LORA", [live_version(3001, "v1", "Krea 2", [live_file(1, "c1")])]),
            301: live_model(301, "Same Thing!", "maker", "LORA", [live_version(3011, "v1", "Krea 2", [live_file(2, "c2")])]),
        }
        answer = "title: same thing\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Same Thing": answer, "Same Thing!": answer})
        summary, rows = self.dry_run(models, generator, batch_size=1)
        for stem in ("a one", "a two"):
            row = self.row(rows, stem)
            self.assertEqual(row["newStem"], "maker - same thing - v1 (krea2)")
            self.assertIn("collision", row["flags"])
            self.assertFalse(row["selected"])
        self.assertEqual(summary["flagged"], 2)
        # The earlier group's row was emitted before the collision was known; it is updated in place.
        self.assertTrue(all("collision" in r["flags"] for r in self.emitted))

    def test_existing_file_outside_the_rename_set(self) -> None:
        models = self.lumegrid()
        (self.lora / "tidemint - lumegrid realism - zest preview fix (krea2).safetensors").write_bytes(b"x")
        answer = "title: lumegrid realism\noriginal:\nversion 1: zest preview fix"
        _summary, rows = self.dry_run(models, FakeGenerator({LUMEGRID: answer}))
        row = self.row(rows, "tidemint - lumegrid (krea2)")
        self.assertIn("exists", row["flags"])
        self.assertFalse(row["selected"])

    def _twins(self, sha256: str) -> dict:
        """The raw download, and a copy already named as the dry run would name it. The user's title and
        version make the raw one's name the closer match, so that one is kept."""
        write_entry(self.lora, "Glow v1", 300, 3001, sha256)
        write_entry(self.lora, "ann - soft light (krea2)", 300, 3001, sha256)
        self.decisions.set_model(300, title="soft light", creator="ann")
        return {300: live_model(300, "Glow", "maker", "LORA", [live_version(3001, "", "Krea 2", [])])}

    def test_the_kept_copy_may_take_the_name_of_an_extra_copy_that_goes(self) -> None:
        _summary, rows = self.dry_run(self._twins("ab"), FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1:"}))
        kept, extra = self.row(rows, "Glow v1"), self.row(rows, "ann")
        self.assertEqual(("duplicate", "hash"), (extra["status"], extra["sameFileBy"]))
        self.assertEqual("ann - soft light (krea2)", kept["newStem"])
        self.assertEqual((["file-not-in-release"], True), (kept["flags"], kept["selected"]))
        # Ticked for the Recycle Bin or not, Apply never writes over the copy.
        journal = RenameJournal(self.data)
        steps, _skipped = plan(rows, {kept["key"]}, set())
        done = apply_steps(steps, journal)
        self.assertEqual(["target exists"], [item["reason"] for item in done["skipped"]])
        steps, _skipped = plan(rows, {kept["key"]}, {extra["key"]})
        binned = []
        done = apply_steps(steps, journal, trash=lambda path: (binned.append(Path(path).name), Path(path).unlink()))
        self.assertEqual([], done["skipped"])
        self.assertEqual(
            {"ann - soft light (krea2).safetensors", "ann - soft light (krea2).civitai.info"},
            {path.name for path in self.lora.iterdir()},
        )
        self.assertIn("ann - soft light (krea2).safetensors", binned)

    def test_the_name_of_a_copy_that_may_be_another_file_stays_taken(self) -> None:
        _summary, rows = self.dry_run(self._twins(""), FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1:"}))
        kept, extra = self.row(rows, "Glow v1"), self.row(rows, "ann")
        self.assertEqual("none", extra["sameFileBy"])
        self.assertEqual((["exists"], False), (kept["flags"], kept["selected"]))

    def test_case_only_change_is_not_a_collision(self) -> None:
        write_entry(self.lora, "Maker - BustlineXL - v1 (krea2)", 400, 4001, "dd")
        models = {400: live_model(400, "BustlineXL", "Maker", "LORA", [live_version(4001, "v1", "Krea 2", [live_file(1, "dd")])])}
        _summary, rows = self.dry_run(models, FakeGenerator({"BustlineXL": "title: bustlinexl\noriginal:\nversion 1: v1"}))
        row = self.row(rows, "Maker")
        self.assertEqual(row["newStem"], "maker - bustlinexl - v1 (krea2)")
        self.assertEqual(row["status"], "change")
        self.assertEqual(row["flags"], [])
        self.assertTrue(row["selected"])

    def test_naming_model_error_stops_the_run_after_emitted_rows(self) -> None:
        models = self.lumegrid()
        models.update(self.qsd())
        generator = FakeGenerator(
            {LUMEGRID: "title: lumegrid realism\noriginal:\nversion 1: zest preview fix",
             QSD: "title: qsd speed\noriginal:\nversion 1: 4step"},
            fail_on_call=2,
        )
        with self.assertRaises(NamingModelError) as caught:
            self.dry_run(models, generator, batch_size=1, group_size=1)
        self.assertIn("out of memory", str(caught.exception))
        first_title = LUMEGRID if f"Model title: {LUMEGRID}\n" in generator.calls[0][0] else QSD
        first_id, first_stem, other_id = (100, "tidemint", 200) if first_title == LUMEGRID else (200, "qsd", 100)
        named = [r for r in self.emitted if r["status"] in ("change", "unchanged")]
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0]["modelId"], str(first_id))
        self.assertTrue(named[0]["oldStem"].startswith(first_stem))
        cached = AnswerCache(self.data)._answers
        self.assertTrue(any(key.startswith(f"{first_id}:") for key in cached), cached)
        self.assertFalse(any(key.startswith(f"{other_id}:") for key in cached), cached)

    def aura(self, folder: Path, model_type: str, header_dtype="I8") -> dict:
        write_entry(folder, "aura v4", 500, 5001, "ee",
                    weights=lambda p: write_safetensors(p, {"w": (header_dtype, [4096, 4096]), "s": ("F32", [4096])}))
        return {500: live_model(500, AURA, "calm_ridge", model_type, [
            live_version(5001, "v4.0 INT8 Expanded", "Krea 2", [live_file(1, "ee", fp="bf16")]),
        ])}

    def test_unet_gets_precision_from_its_header(self) -> None:
        models = self.aura(self.unet, "Checkpoint")
        answer = "title: aura\noriginal:\nversion 1: v4 expanded"
        _summary, rows = self.dry_run(models, FakeGenerator({AURA: answer}))
        row = self.row(rows, "aura v4")
        self.assertEqual(row["newStem"], "calm_ridge - aura - v4 expanded int8 (krea2)")
        self.assertEqual(row["parts"]["precision"], "int8")

    def test_lora_gets_no_precision(self) -> None:
        models = self.aura(self.lora, "LORA")
        answer = "title: aura\noriginal:\nversion 1: v4 expanded"
        _summary, rows = self.dry_run(models, FakeGenerator({AURA: answer}))
        self.assertEqual(self.row(rows, "aura v4")["newStem"], "calm_ridge - aura - v4 expanded (krea2)")

    def test_metadata_only_unet_uses_civitai_fp_for_a_single_main_file(self) -> None:
        write_entry(self.unet, "aura v4", 500, 5001, "ee", weights=False)
        models = {500: live_model(500, AURA, "calm_ridge", "Checkpoint", [
            live_version(5001, "v4.0 INT8 Expanded", "Krea 2", [live_file(1, "ee", fp="fp8"), live_file(2, "ff", file_type="VAE")]),
        ])}
        answer = "title: aura\noriginal:\nversion 1: v4 expanded"
        _summary, rows = self.dry_run(models, FakeGenerator({AURA: answer}))
        self.assertEqual(self.row(rows, "aura v4")["newStem"], "calm_ridge - aura - v4 expanded fp8 (krea2)")
        self.assertTrue(self.row(rows, "aura v4")["metadataOnly"])

    def test_metadata_only_unet_with_two_main_files_gets_no_precision(self) -> None:
        write_entry(self.unet, "aura v4", 500, 5001, "ee", weights=False)
        models = {500: live_model(500, AURA, "calm_ridge", "Checkpoint", [
            live_version(5001, "v4.0 INT8 Expanded", "Krea 2", [live_file(1, "ee", fp="fp8"), live_file(2, "ff", fp="bf16")]),
        ])}
        answer = "title: aura\noriginal:\nversion 1: v4 expanded"
        _summary, rows = self.dry_run(models, FakeGenerator({AURA: answer}))
        self.assertEqual(self.row(rows, "aura v4")["newStem"], "calm_ridge - aura - v4 expanded (krea2)")

    def _new_base(self, base: str, answer: str) -> dict:
        write_entry(self.lora, "x", 600, 6001, "gg")
        models = {600: live_model(600, "Glow", "maker", "LORA", [live_version(6001, "v1", base, [live_file(1, "gg")])])}
        generator = FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1: v1" + answer})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(1, len(generator.messages))
        self.assertIsNone(self.base_codes.code(base))  # learned once applied
        return self.row(rows, "x")

    def test_a_base_the_table_does_not_know_takes_the_tag_of_its_rule(self) -> None:
        # The tag Get a model gives it too (new_model.tag_of), whatever the AI says.
        row = self._new_base("Krea 5", "\nbase Krea 5: krea5")
        self.assertEqual("maker - glow - v1 (krea-5)", row["newStem"])
        self.assertEqual(tag_of(self.base_codes, "Krea 5"), (row["parts"]["base"], True))
        self.assertIn("new-base-code", row["flags"])

    def test_a_new_base_the_rule_gives_no_tag_is_left_to_the_user(self) -> None:
        row = self._new_base("\u6df7\u5143", "\nbase \u6df7\u5143: hunyuan")
        self.assertEqual("", row["parts"]["base"])
        self.assertIn("new-base-code", row["flags"])
        self.assertIn("empty:base", row["flags"])

    def test_an_ordinary_word_in_a_version_does_not_move_a_file_to_another_base(self) -> None:
        # "alpha" is a table base word (PixArt a), but this library has only met SDXL.
        self.base_codes.learn("SDXL 1.0", "sdxl")
        write_entry(self.lora, "maker - glow - v1 alpha (sdxl)", 600, 6001, "gg")
        models = {600: live_model(600, "Glow", "maker", "LORA", [live_version(6001, "v1 alpha", "SDXL 1.0", [live_file(1, "gg")])])}
        generator = FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1: v1 alpha"})
        _summary, rows = self.dry_run(models, generator)
        row = self.row(rows, "maker - glow - v1 alpha (sdxl)")
        self.assertEqual("maker - glow - v1 alpha (sdxl)", row["newStem"])
        self.assertEqual("SDXL 1.0", row["baseModel"])
        self.assertNotIn("base-conflict", row["flags"])

    def test_a_learned_short_code_in_a_version_name_names_its_base(self) -> None:
        # Civitai lists a Turbo LoRA as Base; its own name says "ZIT", this library's old code for Turbo.
        self.base_codes.learn("ZImageTurbo", "zit")
        self.base_codes.learn("ZImageBase", "zib")
        write_entry(self.lora, "maker - swim - v1.0 (zib)", 600, 6001, "gg", base="ZImageBase")
        models = {600: live_model(600, "Swim", "maker", "LORA", [
            live_version(6001, "ZIT v1.0", "ZImageBase", [live_file(1, "gg")]),
        ])}
        _summary, rows = self.dry_run(models, FakeGenerator({"Swim": "title: swim\noriginal:\nversion 1: v1.0"}))
        row = self.row(rows, "maker - swim")
        self.assertEqual("ZImageTurbo", row["baseModel"])
        self.assertEqual("z-image-turbo", row["parts"]["base"])
        self.assertEqual(("ZImageBase", "version-name"), (row["civitaiBaseModel"], row["baseFrom"]))
        self.assertNotIn("base-conflict:zit", row["flags"])

    def test_a_short_code_two_types_shared_is_flagged_and_stays(self) -> None:
        # Pony and NoobAI were both "pny" in this library: "pny" names neither on its own.
        self.base_codes.learn("Pony", "pny")
        self.base_codes.learn("NoobAI", "pny")
        self.base_codes.learn("Illustrious", "ill")
        write_entry(self.lora, "maker - swim - v2 (ill)", 600, 6001, "gg", base="Illustrious")
        models = {600: live_model(600, "Swim", "maker", "LORA", [
            live_version(6001, "pny v2", "Illustrious", [live_file(1, "gg")]),
        ])}
        _summary, rows = self.dry_run(models, FakeGenerator({"Swim": "title: swim\noriginal:\nversion 1: v2"}))
        row = self.row(rows, "maker - swim")
        self.assertIn("base-conflict:pny", row["flags"])
        self.assertEqual("Illustrious", row["baseModel"])
        self.assertFalse(row["selected"])
        self.assertNotIn("newFolder", row)

    def test_a_base_written_out_in_the_version_name_needs_no_meeting(self) -> None:
        # Civitai has no "Ideogram 4.6" for the uploader to pick yet; this library has met only 4.0.
        self.base_codes.learn("Ideogram 4.0", "ideogram-4.0")
        write_entry(self.lora, "maker - lens - v1 (other)", 600, 6001, "gg", base="Other")
        models = {600: live_model(600, "Lens", "maker", "LORA", [
            live_version(6001, "v1.0 Ideogram4.6", "Other", [live_file(1, "gg")]),
        ])}
        _summary, rows = self.dry_run(models, FakeGenerator({"Lens": "title: lens\noriginal:\nversion 1: v1"}))
        row = self.row(rows, "maker - lens")
        self.assertEqual("maker - lens - v1 (ideogram-4.6)", row["newStem"])
        self.assertEqual(("Ideogram 4.6", "Other", "version-name"), (row["baseModel"], row["civitaiBaseModel"], row["baseFrom"]))
        self.assertEqual([], row["flags"])

    def test_the_named_base_is_left_out_of_the_version(self) -> None:
        write_entry(self.lora, "maker - lens - v1 (other)", 600, 6001, "gg", base="Other")
        models = {600: live_model(600, "Lens", "maker", "LORA", [
            live_version(6001, "v1.0 Ideogram4.6", "Other", [live_file(1, "gg")]),
        ])}
        generator = FakeGenerator({"Lens": ["title: lens\noriginal:\nversion 1: v1 ideogram4.6",
                                            "title: lens\noriginal:\nversion 1: v1"]})
        _summary, rows = self.dry_run(models, generator)
        self.assertIn('"ideogram4.6" is a base model name', generator.messages[1])
        self.assertEqual("maker - lens - v1 (ideogram-4.6)", self.row(rows, "maker - lens")["newStem"])

    def face_swap(self, name: str = "H3 Face Motion v1.0") -> dict:
        write_entry(self.lora, "maker - face swap (minimax-h3)", 700, 7001, "hh", base="MiniMax H3")
        return {700: live_model(700, "Face Swap", "maker", "LORA", [
            live_version(7001, name, "MiniMax H3", [live_file(1, "hh")]),
        ])}

    def test_words_left_out_of_a_version_are_asked_about_once(self) -> None:
        models = self.face_swap()
        generator = FakeGenerator({"Face Swap": ["title: face swap\noriginal:\nversion 1: v1",
                                                 "title: face swap\noriginal:\nversion 1: motion v1"]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(2, len(generator.messages))
        self.assertIn('"H3 Face Motion v1.0"', generator.messages[1].split("problems:")[1])
        self.assertIn('leaves out "motion"', generator.messages[1])
        row = self.row(rows, "maker - face swap")
        self.assertEqual(("maker - face swap - motion v1 (minimax-h3)", []), (row["newStem"], row["flags"]))
        again = FakeGenerator({})
        self.dry_run(models, again)
        self.assertEqual([], again.calls)

    def test_a_naming_model_that_leaves_the_words_out_again_is_not_asked_forever(self) -> None:
        models = self.face_swap()
        generator = FakeGenerator({"Face Swap": "title: face swap\noriginal:\nversion 1: v1"})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(2, len(generator.messages))
        self.assertEqual("maker - face swap - v1 (minimax-h3)", self.row(rows, "maker - face swap")["newStem"])
        again = FakeGenerator({})
        self.dry_run(models, again)
        self.assertEqual([], again.calls)

    def test_a_kept_answer_from_before_the_question_is_asked_about_too(self) -> None:
        models = self.face_swap()
        self.dry_run(models, FakeGenerator({"Face Swap": "title: face swap\noriginal:\nversion 1: v1"}))
        for answer in self.cache._answers.values():
            answer.pop("asked")
        generator = FakeGenerator({"Face Swap": "title: face swap\noriginal:\nversion 1: motion v1"})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(1, len(generator.messages))
        self.assertIn('leaves out "motion"', generator.messages[0])
        self.assertEqual("maker - face swap - motion v1 (minimax-h3)", self.row(rows, "maker - face swap")["newStem"])

    def test_a_version_you_decided_is_not_asked_about(self) -> None:
        models = self.face_swap()
        self.decisions.lock_applied("700", "face swap", "maker", {"7001": "v1"}, {})
        generator = FakeGenerator({"Face Swap": "title: face swap\noriginal:\nversion 1: v1"})
        self.dry_run(models, generator)
        self.assertEqual(1, len(generator.messages))

    def three_looks(self) -> dict:
        names = ("KreaLife2", "KreaGlam1", "KreaPhoto3")
        for n, _name in enumerate(names, 1):
            write_entry(self.lora, f"maker - big heart {n}", 800, 8000 + n, f"h{n}", base="Krea 2")
        return {800: live_model(800, "Big Heart", "maker", "LORA", [
            live_version(8000 + n, name, "Krea 2", [live_file(n, f"h{n}")]) for n, name in enumerate(names, 1)
        ])}

    def test_versions_that_slipped_a_line_are_asked_again(self) -> None:
        models = self.three_looks()
        generator = FakeGenerator({"Big Heart": [
            "title: big heart\noriginal:\nversion 1: kreaglam1\nversion 2: kreaphoto3\nversion 3:",
            "title: big heart\noriginal:\nversion 1: krealife2\nversion 2: kreaglam1\nversion 3: kreaphoto3",
        ]})
        _summary, rows = self.dry_run(models, generator)
        self.assertIn('"kreaglam1" is in version 2 ("KreaGlam1"), not in version 1 ("KreaLife2")', generator.messages[1])
        self.assertEqual(["krealife2", "kreaglam1", "kreaphoto3"], [row["parts"]["version"] for row in rows])
        self.assertEqual([[], [], []], [row["flags"] for row in rows])

    def test_versions_that_slip_again_are_flagged_and_not_kept(self) -> None:
        models = self.three_looks()
        generator = FakeGenerator({"Big Heart":
            "title: big heart\noriginal:\nversion 1: kreaglam1\nversion 2: kreaphoto3\nversion 3:"})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(["other-version:kreaglam1"], rows[0]["flags"])
        self.assertFalse(rows[0]["selected"])
        self.assertEqual({}, self.cache._answers)

    def test_a_dry_run_meets_the_bases_of_the_library(self) -> None:
        base_codes = BaseCodeStore(self.root / "fresh-met")
        self.base_codes = base_codes
        write_entry(self.lora, "maker - glow - v1", 600, 6001, "gg", base="Anima")
        models = {600: live_model(600, "Glow", "maker", "LORA", [live_version(6001, "v1", "Anima", [live_file(1, "gg")])])}
        self.dry_run(models, FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1: v1"}))
        self.assertEqual({"Anima": "anima"}, base_codes.met())
        status = rename_status({}, True, [], RenameJournal(self.root / "fresh-met"), base_codes=base_codes)
        self.assertEqual({"Anima": "anima"}, status["baseCodes"])

    def test_a_file_without_civitai_info_moves_with_its_folder(self) -> None:
        zit, anima = self.lora / "zit", self.lora / "anima"
        versions = []
        for n in range(1, 4):
            write_entry(zit, f"maker - glow - v{n} (zit)", 600, 6000 + n, f"g{n}", base="ZImageTurbo")
            versions.append(live_version(6000 + n, f"v{n}", "ZImageTurbo", [live_file(n, f"g{n}")]))
            write_entry(anima, f"maker - dawn - v{n} (anima)", 601, 6010 + n, f"h{n}", base="Anima")
        models = {
            600: live_model(600, "Glow", "maker", "LORA", versions),
            601: live_model(601, "Dawn", "maker", "LORA", [
                live_version(6010 + n, f"v{n}", "Anima", [live_file(10 + n, f"h{n}")]) for n in range(1, 4)
            ]),
        }
        (zit / "my training.safetensors").write_bytes(b"mine")
        generator = FakeGenerator({
            "Glow": "title: glow\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
            "Dawn": "title: dawn\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
        })
        summary, rows = self.dry_run(models, generator)
        own = self.row(rows, "my training")
        self.assertEqual(("change", "no-civitai-info"), (own["status"], own["reason"]))
        self.assertEqual(str(self.lora / "z-image-turbo"), own["newFolder"])
        self.assertEqual("lora", own["modelType"])
        self.assertTrue(own["selected"])
        self.assertEqual(str(self.lora / "z-image-turbo"), self.row(rows, "maker - glow - v1")["newFolder"])
        self.assertEqual(rows, self.emitted)
        self.assertEqual(6, summary["entries"])

    def test_a_file_that_keeps_its_own_name_takes_the_new_tag_as_it_moves(self) -> None:
        zit, anima = self.lora / "zit", self.lora / "anima"
        versions = []
        for n in range(1, 4):
            write_entry(zit, f"maker - glow - v{n} (zit)", 600, 6000 + n, f"g{n}", base="ZImageTurbo")
            versions.append(live_version(6000 + n, f"v{n}", "ZImageTurbo", [live_file(n, f"g{n}")]))
            write_entry(anima, f"maker - dawn - v{n} (anima)", 601, 6010 + n, f"h{n}", base="Anima")
        write_entry(zit, "other - gone - v1 (zit)", 602, 6021, "gz", base="ZImageTurbo")
        models = {
            600: live_model(600, "Glow", "maker", "LORA", versions),
            601: live_model(601, "Dawn", "maker", "LORA", [
                live_version(6010 + n, f"v{n}", "Anima", [live_file(10 + n, f"h{n}")]) for n in range(1, 4)
            ]),
            602: CivitaiRequestError("404 Not Found.", status=404),
        }
        generator = FakeGenerator({
            "Glow": "title: glow\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
            "Dawn": "title: dawn\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
        })
        _summary, rows = self.dry_run(models, generator)
        gone = self.row(rows, "other - gone")
        self.assertEqual(("change", "not-on-civitai"), (gone["status"], gone["reason"]))
        self.assertEqual("other - gone - v1 (z-image-turbo)", gone["newStem"])
        self.assertEqual(str(self.lora / "z-image-turbo"), gone["newFolder"])
        self.assertTrue(gone["selected"])

    def klein_library(self) -> dict:
        """Lora\\flux2, the Klein 9B home (it moves to flux.2-klein-9b), beside Lora\\anima; "flux2k9b" was the
        code of Klein 9B and Klein 9B-base before the table."""
        self.base_codes.learn("Flux.2 Klein 9B", "flux2k9b")
        self.base_codes.learn("Flux.2 Klein 9B-base", "flux2k9b")
        flux2, anima = self.lora / "flux2", self.lora / "anima"
        versions = []
        for n in range(1, 4):
            write_entry(flux2, f"maker - glow - v{n} (flux2k9b)", 600, 6000 + n, f"g{n}", base="Flux.2 Klein 9B")
            versions.append(live_version(6000 + n, f"v{n}", "Flux.2 Klein 9B", [live_file(n, f"g{n}")]))
            write_entry(anima, f"maker - dawn - v{n} (anima)", 601, 6010 + n, f"h{n}", base="Anima")
        return {
            600: live_model(600, "Glow", "maker", "LORA", versions),
            601: live_model(601, "Dawn", "maker", "LORA", [
                live_version(6010 + n, f"v{n}", "Anima", [live_file(10 + n, f"h{n}")]) for n in range(1, 4)
            ]),
            602: CivitaiRequestError("404 Not Found.", status=404),
            603: CivitaiRequestError("404 Not Found.", status=404),
        }

    KLEIN_ANSWERS = {
        "Glow": "title: glow\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
        "Dawn": "title: dawn\noriginal:\nversion 1: v1\nversion 2: v2\nversion 3: v3",
    }

    def test_a_file_in_an_old_code_of_two_types_takes_the_tag_its_own_info_names(self) -> None:
        models = self.klein_library()
        write_entry(self.lora / "flux2", "other - gone - v1 (flux2k9b)", 602, 6021, "gz", base="Flux.2 Klein 9B-base")
        write_entry(self.lora / "flux2", "other - lost - v1 (flux2k9b)", 603, 6031, "gy")  # its info names no base
        _summary, rows = self.dry_run(models, FakeGenerator(self.KLEIN_ANSWERS))
        gone, lost = self.row(rows, "other - gone"), self.row(rows, "other - lost")
        self.assertEqual(("change", "other - gone - v1 (flux.2-klein-9b-base)", str(self.lora / "flux.2-klein-9b-base")),
                         (gone["status"], gone["newStem"], gone["newFolder"]))
        self.assertTrue(gone["selected"])
        self.assertEqual(("kept", ["base-unsure:flux2k9b"], False), (lost["status"], lost["flags"], lost["selected"]))
        self.assertNotIn("newFolder", lost)

    def test_a_file_without_civitai_info_in_an_old_code_of_two_types_is_listed_wherever_it_is(self) -> None:
        models = self.klein_library()
        mine = self.lora / "Mine"
        mine.mkdir()
        (mine / "my klein (flux2k9b).safetensors").write_bytes(b"mine")
        (mine / "my anima (anima).safetensors").write_bytes(b"mine")  # nothing to say about it: not listed
        (self.lora / "flux2" / "raw klein (flux2k9b).safetensors").write_bytes(b"mine")
        summary, rows = self.dry_run(models, FakeGenerator(self.KLEIN_ANSWERS))
        for stem in ("my klein", "raw klein"):
            own = self.row(rows, stem)
            self.assertEqual(("kept", "no-civitai-info", ["base-unsure:flux2k9b"]), (own["status"], own["reason"], own["flags"]))
            self.assertNotIn("newFolder", own)
        self.assertEqual([], [row for row in rows if row["oldStem"].startswith("my anima")])
        self.assertEqual(rows, self.emitted)

    def test_seed_runs_before_naming(self) -> None:
        base_codes = BaseCodeStore(self.root / "fresh")
        self.base_codes = base_codes
        # Seeded from the local sidecars: also from entries that are not renamed (here: gone from Civitai).
        write_entry(self.lora, "maker - glow - v1 (ill)", 600, 6001, "gg", base="Illustrious")
        write_entry(self.lora, "maker - glow - v2", 600, 6002, "gi")
        write_entry(self.lora, "other - gone - v1 (pny)", 601, 6011, "gh", base="Pony")
        models = {
            600: live_model(600, "Glow", "maker", "LORA", [
                live_version(6001, "v1", "Illustrious", [live_file(1, "gg")]),
                live_version(6002, "v2", "Pony", [live_file(2, "gi")]),
            ]),
            601: CivitaiRequestError("404 Not Found.", status=404),
        }
        generator = FakeGenerator({"Glow": "title: glow\noriginal:\nversion 1: v1\nversion 2: v2"})
        _summary, rows = self.dry_run(models, generator)
        # Seeded from the sidecars' tags, but the table's tag wins for a base it knows.
        self.assertEqual(base_codes.met(), {"Illustrious": "illustrious", "Pony": "pony"})
        self.assertNotIn("New base models", generator.messages[0])
        self.assertEqual(self.row(rows, "maker - glow - v1")["newStem"], "maker - glow - v1 (illustrious)")
        self.assertEqual(self.row(rows, "maker - glow - v2")["newStem"], "maker - glow - v2 (pony)")

    def test_unsafe_parts_are_flagged(self) -> None:
        write_entry(self.lora, "x", 700, 7001, "hh")
        models = {700: live_model(700, "Glow \U0001F525 Up", "maker", "LORA", [live_version(7001, "v1", "Krea 2", [live_file(1, "hh")])])}
        answer = "title: glow \U0001F525 up -\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Glow \U0001F525 Up": [answer, answer]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        flags = self.row(rows, "x")["flags"]
        self.assertIn("non-ascii", flags)
        self.assertIn("separator", flags)

    def test_official_file_and_file_not_in_release(self) -> None:
        write_entry(self.unet, "Flux1-Dev-FP8", 800, 8001, "ii")
        write_entry(self.lora, "stale", 801, 8011, "zz")
        models = {
            800: live_model(800, "FLUX.1 dev", "bflmirror", "Checkpoint", [
                live_version(8001, "fp8", "Krea 2", [live_file(1, "ii", name="flux1-dev-fp8.safetensors")])]),
            801: live_model(801, "Stale", "maker", "LORA", [live_version(8011, "v1", "Krea 2", [live_file(2, "other")])]),
        }
        generator = FakeGenerator({"FLUX.1 dev": "title: flux.1 dev\noriginal:\nversion 1:",
                                   "Stale": "title: stale\noriginal:\nversion 1: v1"})
        _summary, rows = self.dry_run(models, generator)
        # A file that kept its download name is renamed like any other.
        self.assertNotIn("official-file", self.row(rows, "Flux1")["flags"])
        stale = self.row(rows, "stale")
        self.assertIn("file-not-in-release", stale["flags"])
        self.assertTrue(stale["fileKey"].startswith("path:"))

    def test_odd_model_data_becomes_error_rows(self) -> None:
        models = self.lumegrid()
        write_entry(self.unet, "odd", 900, 9001, "jj")
        models[900] = live_model(900, "Odd", "maker", "Checkpoint", [live_version(9001, "v1", "Krea 2", [live_file(1, "jj")])])
        generator = FakeGenerator({LUMEGRID: "title: lumegrid realism\noriginal:\nversion 1: zest preview fix",
                                   "Odd": "title: odd\noriginal:\nversion 1: v1"})
        # Only the checkpoint/unet entry reads its precision; make that blow up.
        with mock.patch.object(renamer, "read_precision", side_effect=RuntimeError("unexpected data")):
            summary, rows = self.dry_run(models, generator)
        self.assertEqual(self.row(rows, "odd")["reason"], "unexpected data")
        self.assertEqual(self.row(rows, "odd")["status"], "error")
        self.assertEqual(self.row(rows, "tidemint")["status"], "change")
        self.assertEqual(summary["error"], 1)

    def test_batches_hold_batch_size_messages_and_retries_go_next(self) -> None:
        for n in range(3):
            write_entry(self.lora, f"m{n}", 1000 + n, 10000 + n, f"k{n}")
        models = {
            1000 + n: live_model(1000 + n, f"Model {n}", "maker", "LORA",
                                 [live_version(10000 + n, "v1", "Krea 2", [live_file(n + 1, f"k{n}")])])
            for n in range(3)
        }
        generator = FakeGenerator({
            "Model 0": ["title: model 0 extra\noriginal:\nversion 1: v1", "title: model 0\noriginal:\nversion 1: v1"],
            "Model 1": "title: model 1\noriginal:\nversion 1: v1",
            "Model 2": "title: model 2\noriginal:\nversion 1: v1",
        })
        _summary, rows = self.dry_run(models, generator, batch_size=2, group_size=1)
        self.assertEqual([len(batch) for batch in generator.calls], [2, 2])
        self.assertIn("Your last answer had these problems", generator.calls[1][0])
        self.assertIn("Model title: Model 2\n", generator.calls[1][1])
        self.assertEqual(self.row(rows, "m0")["newStem"], "maker - model 0 - v1 (krea2)")

    def three_models(self, count: int = 3) -> dict:
        for n in range(count):
            write_entry(self.lora, f"m{n}", 1000 + n, 10000 + n, f"k{n}")
        return {
            1000 + n: live_model(1000 + n, f"Glow {n}", "maker", "LORA",
                                 [live_version(10000 + n, "v1", "Krea 2", [live_file(n + 1, f"k{n}")])])
            for n in range(count)
        }

    def glow_script(self, count: int = 3) -> dict:
        return {f"Glow {n}": f"title: glow {n}\noriginal:\nversion 1: v1" for n in range(count)}

    def test_group_size_puts_several_models_in_one_call(self) -> None:
        models = self.three_models()
        generator = FakeGenerator(self.glow_script())
        _summary, rows = self.dry_run(models, generator, group_size=3)
        self.assertEqual([len(batch) for batch in generator.calls], [1])
        message = generator.calls[0][0]
        for number in (1, 2, 3):
            self.assertIn(f"Model {number}:\nCreator: maker\n", message)
        # The answer room grows with the models in the call.
        self.assertEqual(generator.max_lengths, [[3 * renamer.ANSWER_TOKENS_PER_MODEL]])
        for n in range(3):
            row = self.row(rows, f"m{n}")
            self.assertEqual(row["newStem"], f"maker - glow {n} - v1 (krea2)")
            self.assertEqual(row["flags"], [])

    def test_group_size_splits_into_calls_and_keeps_the_batch(self) -> None:
        models = self.three_models(5)
        generator = FakeGenerator(self.glow_script(5))
        self.dry_run(models, generator, group_size=2, batch_size=8)
        # One queued job holding three calls: 2 + 2 + 1 models; a call of one model has no header.
        self.assertEqual([len(batch) for batch in generator.calls], [3])
        self.assertNotIn("Model 1:", generator.calls[0][2])
        self.assertEqual(generator.max_lengths[0][2], renamer.ANSWER_TOKENS_PER_MODEL)

    def test_grouped_cache_is_per_model_whatever_the_group_size(self) -> None:
        models = self.three_models()
        self.dry_run(models, FakeGenerator(self.glow_script()), group_size=3)
        self.assertEqual(len(self.cache._answers), 3)
        # Asked one by one, every model is a cache hit.
        generator = FakeGenerator(self.glow_script())
        self.emitted = []
        _summary, rows = self.dry_run(models, generator, group_size=1)
        self.assertEqual(generator.calls, [])
        self.assertEqual(self.row(rows, "m1")["newStem"], "maker - glow 1 - v1 (krea2)")

    def test_grouped_model_that_fails_its_check_is_retried_alone(self) -> None:
        models = self.three_models()
        script = self.glow_script()
        script["Glow 1"] = ["title: glow 1 extra\noriginal:\nversion 1: v1", "title: glow 1\noriginal:\nversion 1: v1"]
        generator = FakeGenerator(script)
        _summary, rows = self.dry_run(models, generator, group_size=3)
        self.assertEqual([len(batch) for batch in generator.calls], [1, 1])
        retry = generator.calls[1][0]
        self.assertNotIn("Model 1:", retry)
        self.assertIn("Model title: Glow 1\n", retry)
        self.assertIn("Your last answer had these problems", retry)
        self.assertNotIn("Glow 0", retry)
        self.assertEqual(generator.max_lengths[1], [renamer.ANSWER_TOKENS_PER_MODEL])
        self.assertEqual(self.row(rows, "m1")["newStem"], "maker - glow 1 - v1 (krea2)")
        self.assertEqual(len(self.cache._answers), 3)

    def test_models_are_asked_in_file_name_order_whatever_order_the_folder_lists_them(self) -> None:
        # ext4, exFAT and network shares don't list a folder by name the way NTFS does.
        models = self.three_models()
        generator = FakeGenerator(self.glow_script())
        real_rglob = Path.rglob

        def backwards_rglob(path, pattern):
            return iter(sorted(real_rglob(path, pattern), key=lambda item: str(item).lower(), reverse=True))

        with mock.patch.object(Path, "rglob", backwards_rglob):
            self.dry_run(models, generator, group_size=3)
        message = generator.calls[0][0]
        positions = [message.index(f"Model title: Glow {n}\n") for n in range(3)]
        self.assertEqual(positions, sorted(positions))

    def test_grouped_answer_missing_a_section_retries_that_model_alone(self) -> None:
        models = self.three_models()
        generator = FakeGenerator(self.glow_script())
        real = generator.generate

        def drop_model_two(messages, max_lengths=None):
            texts = real(messages, max_lengths)
            return [re.sub(r"Model 2:\n[^\n]*\n[^\n]*\n[^\n]*", "", text) for text in texts]

        generator.generate = drop_model_two
        _summary, rows = self.dry_run(models, generator, group_size=3)
        self.assertEqual(len(generator.calls), 2)
        self.assertIn("Model title: Glow 1\n", generator.calls[1][0])
        self.assertNotIn("Glow 2", generator.calls[1][0])
        self.assertEqual(self.row(rows, "m1")["flags"], [])

    # --- base words and version format ------------------------------------

    def glide(self, creator="brightfern", stem="brightfern - deep glide - v1 (anima)", description="") -> dict:
        self.base_codes.override("Anima", "anima")
        write_entry(self.lora, stem, 900, 9001, "g9")
        return {900: live_model(900, "Deep Glide", creator, "LORA", [
            live_version(9001, "v1.0 Anima", "Anima", [live_file(1, "g9")]),
        ], description=description)}

    def test_base_word_gets_one_retry_then_flags_and_code_writes_v1(self) -> None:
        models = self.glide()
        answer = "title: deep glide\noriginal:\nversion 1: v1.0 anima"
        generator = FakeGenerator({"Deep Glide": [answer, answer]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        retry = generator.messages[1]
        self.assertIn('"anima" is a base model name; leave it out of the title and version.', retry)
        self.assertNotIn('"v1.0"', retry)  # code writes "v1" itself
        row = self.row(rows, "brightfern")
        self.assertEqual(row["newStem"], "brightfern - deep glide - v1 anima (anima)")
        self.assertIn("base-word:anima", row["flags"])
        self.assertNotIn("version-format:v1.0", row["flags"])
        self.assertFalse(row["selected"])
        self.assertEqual(self.cache._answers, {})

    def test_answer_without_base_words_is_cached_and_unflagged(self) -> None:
        models = self.glide()
        generator = FakeGenerator({"Deep Glide": ["title: deep glide\noriginal:\nversion 1: v1.0 anima",
                                                  "title: deep glide\noriginal:\nversion 1: v1"]})
        _summary, rows = self.dry_run(models, generator)
        row = self.row(rows, "brightfern")
        self.assertEqual(row["flags"], [])
        self.assertEqual(row["status"], "unchanged")
        self.assertEqual(len(self.cache._answers), 1)

    def test_xl_is_a_base_word_on_an_sdxl_family_base(self) -> None:
        write_entry(self.lora, "maker - glow xl - v2 (pony)", 910, 9101, "x9")
        self.base_codes.override("Pony", "pony")
        models = {910: live_model(910, "Glow XL", "maker", "LORA", [live_version(9101, "v2", "Pony", [live_file(1, "x9")])])}
        answer = "title: glow xl\noriginal:\nversion 1: v2"
        _summary, rows = self.dry_run(models, FakeGenerator({"Glow XL": [answer, answer]}))
        self.assertIn("base-word:xl", self.row(rows, "maker")["flags"])

    def test_cached_answer_failing_the_base_check_is_asked_again(self) -> None:
        models = self.glide()
        answer = "title: deep glide\noriginal:\nversion 1: v1 anima"
        # Cached while the base check did not exist yet.
        with mock.patch("comfy_updater.renamer.name_check_flags", return_value=[]):
            self.dry_run(models, FakeGenerator({"Deep Glide": answer}))
        self.assertEqual(len(self.cache._answers), 1)
        generator = FakeGenerator({"Deep Glide": "title: deep glide\noriginal:\nversion 1: v1"})
        self.emitted = []
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 1)
        self.assertEqual(self.row(rows, "brightfern")["flags"], [])

    # --- creator fallback ---------------------------------------------------

    def test_no_live_creator_takes_the_creator_from_the_file_name(self) -> None:
        models = self.glide(creator=None)
        _summary, rows = self.dry_run(models, FakeGenerator({"Deep Glide": "title: deep glide\noriginal:\nversion 1: v1"}))
        row = self.row(rows, "brightfern")
        self.assertEqual(row["parts"]["creator"], "brightfern")
        self.assertIn("creator-from-file-name", row["flags"])
        self.assertNotIn("empty:creator", row["flags"])
        self.assertFalse(row["selected"])

    def test_no_creator_anywhere_stays_empty(self) -> None:
        models = self.glide(creator=None, stem="deep glide v1")
        _summary, rows = self.dry_run(models, FakeGenerator({"Deep Glide": "title: deep glide\noriginal:\nversion 1: v1"}))
        row = self.row(rows, "deep glide")
        self.assertEqual(row["parts"]["creator"], "")
        self.assertIn("empty:creator", row["flags"])
        self.assertNotIn("creator-from-file-name", row["flags"])
        self.assertFalse(row["selected"])

    def test_decision_or_original_beats_the_file_name_creator(self) -> None:
        models = self.glide(creator=None, description="<p>Original by fernwick.</p>")
        answer = "title: deep glide\noriginal: fernwick\nversion 1: v1"
        _summary, rows = self.dry_run(models, FakeGenerator({"Deep Glide": answer}))
        row = self.row(rows, "brightfern")
        self.assertEqual(row["parts"]["creator"], "fernwick")
        self.assertIn("maker-from-description", row["flags"])
        self.assertNotIn("creator-from-file-name", row["flags"])

        self.decisions.set_model(900, creator="someone")
        self.emitted = []
        _summary, rows = self.dry_run(models, FakeGenerator({"Deep Glide": answer}))
        row = self.row(rows, "brightfern")
        self.assertEqual(row["parts"]["creator"], "someone")
        self.assertEqual(row["flags"], [])
        self.assertTrue(row["selected"])

    # --- uploader and maker-unknown ------------------------------------------

    def official(self, description="") -> dict:
        write_entry(self.unet, "glowbase-4b", 820, 8201, "o1")
        return {820: live_model(820, "Glowbase 4B", "siteofficial", "Checkpoint", [
            live_version(8201, "4B", "Krea 2", [live_file(1, "o1", name="glowbase-4b.safetensors")]),
        ], description=description)}

    def test_rows_carry_the_uploader(self) -> None:
        models = self.lumegrid()
        _summary, rows = self.dry_run(models, FakeGenerator({LUMEGRID: "title: lumegrid\noriginal:\nversion 1: zest"}))
        self.assertEqual(self.row(rows, "tidemint")["uploader"], "tidemint")

    def test_official_file_without_a_maker_is_flagged_maker_unknown(self) -> None:
        models = self.official()
        _summary, rows = self.dry_run(models, FakeGenerator({"Glowbase 4B": "title: glowbase\noriginal:\nversion 1: 4b"}))
        row = self.row(rows, "glowbase")
        self.assertEqual(row["parts"]["creator"], "siteofficial")
        self.assertNotIn("official-file", row["flags"])
        self.assertIn("maker-unknown", row["flags"])
        self.assertFalse(row["selected"])

    def test_official_file_with_a_maker_from_a_link_is_not_maker_unknown(self) -> None:
        models = self.official('<p>Originally Posted; <a href="https://huggingface.co/quillworks-lab/Glowbase-4B">here</a></p>')
        generator = FakeGenerator({"Glowbase 4B": "title: glowbase\noriginal: quillworks lab\nversion 1: 4b"})
        _summary, rows = self.dry_run(models, generator)
        self.assertIn("Links: huggingface.co/quillworks-lab", generator.messages[0])
        self.assertEqual(len(generator.messages), 1)
        row = self.row(rows, "glowbase")
        self.assertEqual(row["parts"]["creator"], "quillworks lab")
        self.assertIn("maker-from-description", row["flags"])
        self.assertNotIn("maker-not-in-description", row["flags"])
        self.assertNotIn("maker-unknown", row["flags"])

    def test_official_file_gets_link_owners_without_a_credit_sentence(self) -> None:
        models = self.official('<p>4B weights: <a href="https://huggingface.co/quillworks-lab/Glowbase-4B">here</a></p>')
        generator = FakeGenerator({"Glowbase 4B": "title: glowbase\noriginal: quillworks lab\nversion 1: 4b"})
        _summary, rows = self.dry_run(models, generator)
        self.assertIn("Credit lines (only for the original line): Links: huggingface.co/quillworks-lab", generator.messages[0])
        self.assertEqual(len(generator.messages), 1)
        self.assertNotIn("maker-not-in-description", self.row(rows, "glowbase")["flags"])

    def test_lora_linking_only_its_tools_gets_no_link_owners(self) -> None:
        models = self.lumegrid()
        models[100]["description"] = '<p>Made with <a href="https://github.com/kohya-trainer/sd-scripts">this</a>.</p>'
        generator = FakeGenerator({LUMEGRID: "title: lumegrid\noriginal:\nversion 1: zest"})
        self.dry_run(models, generator)
        self.assertIn("Credit lines (only for the original line): none", generator.messages[0])

    def test_decided_creator_is_not_maker_unknown(self) -> None:
        models = self.official()
        self.decisions.set_model(820, creator="siteofficial")
        _summary, rows = self.dry_run(models, FakeGenerator({"Glowbase 4B": "title: glowbase\noriginal:\nversion 1: 4b"}))
        self.assertNotIn("maker-unknown", self.row(rows, "glowbase")["flags"])

    # --- version clash within one model --------------------------------------

    def high_low(self, folder=None) -> dict:
        folder = folder or self.lora
        write_entry(folder, "hl high", 830, 8301, "h1")
        write_entry(folder, "hl low", 830, 8302, "h2")
        return {830: live_model(830, "Pinewave", "maker", "LORA", [
            live_version(8301, "V1 - High", "Krea 2", [live_file(1, "h1")]),
            live_version(8302, "V1 - Low", "Krea 2", [live_file(2, "h2")]),
        ])}

    def test_version_clash_gets_one_retry_that_resolves_it(self) -> None:
        models = self.high_low()
        generator = FakeGenerator({"Pinewave": [
            "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1",
            "title: pinewave\noriginal:\nversion 1: v1 high\nversion 2: v1 low",
        ]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        self.assertIn(
            'Versions "V1 - High" and "V1 - Low" both became "v1"; keep the words that tell them apart: '
            '"high" only in "V1 - High"; "low" only in "V1 - Low".',
            generator.messages[1],
        )
        self.assertEqual(self.row(rows, "hl high")["newStem"], "maker - pinewave - v1 high (krea2)")
        self.assertEqual(self.row(rows, "hl low")["flags"], [])
        self.assertEqual(len(self.cache._answers), 1)

    def test_version_clash_still_there_after_the_retry_is_flagged(self) -> None:
        # In two folders, so it is not a folder collision: the clash check alone must catch it.
        models = self.high_low()
        write_entry(self.root / "loras2", "hl low", 830, 8302, "h2")
        (self.lora / "hl low.safetensors").unlink()
        (self.lora / "hl low.civitai.info").unlink()
        self.roots["lora"].append(self.root / "loras2")
        answer = "title: pinewave\noriginal:\nversion 1: v1\nversion 2: v1"
        generator = FakeGenerator({"Pinewave": [answer, answer]})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 2)
        for stem in ("hl high", "hl low"):
            row = self.row(rows, stem)
            self.assertIn("version-clash", row["flags"])
            self.assertNotIn("collision", row["flags"])
            self.assertFalse(row["selected"])
        self.assertEqual(self.cache._answers, {})

    def test_versions_told_apart_by_precision_do_not_clash(self) -> None:
        write_entry(self.unet, "pw fp8", 840, 8401, "p1", weights=False)
        write_entry(self.unet, "pw bf16", 840, 8402, "p2", weights=False)
        models = {840: live_model(840, "Pinewave", "maker", "Checkpoint", [
            live_version(8401, "fp8", "Krea 2", [live_file(1, "p1", fp="fp8")]),
            live_version(8402, "bf16", "Krea 2", [live_file(2, "p2", fp="bf16")]),
        ])}
        generator = FakeGenerator({"Pinewave": "title: pinewave\noriginal:\nversion 1:\nversion 2:"})
        _summary, rows = self.dry_run(models, generator)
        self.assertEqual(len(generator.messages), 1)
        self.assertEqual(self.row(rows, "pw fp8")["newStem"], "maker - pinewave - fp8 (krea2)")
        self.assertNotIn("version-clash", self.row(rows, "pw bf16")["flags"])

    # --- title clash across models -------------------------------------------

    def towels(self, same_folder=False) -> dict:
        write_entry(self.lora, "bolt - towel - v1 (krea2)", 850, 8501, "t1")
        write_entry(self.lora if same_folder else self.root / "ill", "bolt - towel 2 - v1 (krea2)", 851, 8511, "t2")
        if not same_folder:
            self.roots["lora"].append(self.root / "ill")
        return {
            850: live_model(850, "Towel", "bolt", "LORA", [live_version(8501, "v1", "Krea 2", [live_file(1, "t1")])]),
            851: live_model(851, "Towel 2", "bolt", "LORA", [live_version(8511, "v1", "Krea 2", [live_file(2, "t2")])]),
        }

    def test_title_clash_across_folders_re_asks_both_once_and_resolves(self) -> None:
        models = self.towels()
        same = "title: towel\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Towel": [same, same], "Towel 2": [same, "title: towel 2\noriginal:\nversion 1: v1"]})
        summary, rows = self.dry_run(models, generator, group_size=1)
        retries = [m for m in generator.messages if "Your last answer had these problems" in m]
        self.assertEqual(len(retries), 2)
        towel_retry = next(m for m in retries if "Model title: Towel\n" in m)
        towel2_retry = next(m for m in retries if "Model title: Towel 2\n" in m)
        self.assertIn('Another model by this creator, "Towel 2", also became "towel"; keep what sets this model apart.',
                      towel_retry)
        self.assertIn('Another model by this creator, "Towel", also became "towel"', towel2_retry)
        self.assertEqual(len(generator.messages), 4)
        first = self.row(rows, "bolt - towel - v1")
        second = self.row(rows, "bolt - towel 2")
        self.assertEqual(first["status"], "unchanged")
        self.assertEqual(second["newStem"], "bolt - towel 2 - v1 (krea2)")
        self.assertEqual(first["flags"], [])
        self.assertEqual(second["flags"], [])
        # The emitted rows are the replaced ones: one row per entry, no stale copy.
        self.assertEqual(self.emitted, rows)
        self.assertEqual(len(rows), 2)
        self.assertEqual(summary["flagged"], 0)
        # Both answers are cached once the clash is gone.
        self.assertEqual(len(self.cache._answers), 2)

    def test_title_clash_still_there_is_flagged_on_both_and_not_cached(self) -> None:
        models = self.towels()
        same = "title: towel\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Towel": same, "Towel 2": same})
        summary, rows = self.dry_run(models, generator, group_size=1)
        self.assertEqual(len(generator.messages), 4)  # each asked, then re-asked once
        for stem in ("bolt - towel - v1", "bolt - towel 2"):
            row = self.row(rows, stem)
            self.assertIn("title-clash", row["flags"])
            self.assertFalse(row["selected"])
        self.assertEqual(summary["flagged"], 2)
        self.assertEqual(self.cache._answers, {})

    def test_per_base_twins_are_not_a_title_clash(self) -> None:
        # One idea released per base: the base codes already keep the names apart.
        models = self.towels()
        models[851]["modelVersions"][0]["baseModel"] = "SDXL 1.0"
        same = "title: towel\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Towel": same, "Towel 2": same})
        summary, rows = self.dry_run(models, generator, group_size=1)
        self.assertEqual(len(generator.messages), 2)
        self.assertEqual(self.row(rows, "bolt - towel 2")["newStem"], "bolt - towel - v1 (sdxl)")
        for stem in ("bolt - towel - v1", "bolt - towel 2"):
            self.assertNotIn("title-clash", self.row(rows, stem)["flags"])
        self.assertEqual(summary["flagged"], 0)
        self.assertEqual(len(self.cache._answers), 2)

    def test_decided_title_is_not_re_asked(self) -> None:
        models = self.towels()
        self.decisions.set_model(850, title="towel")
        same = "title: towel\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Towel": same, "Towel 2": [same, "title: towel 2\noriginal:\nversion 1: v1"]})
        _summary, rows = self.dry_run(models, generator, group_size=1)
        retries = [m for m in generator.messages if "Your last answer had these problems" in m]
        self.assertEqual(len(retries), 1)
        self.assertIn("Model title: Towel 2\n", retries[0])
        self.assertEqual(self.row(rows, "bolt - towel 2")["newStem"], "bolt - towel 2 - v1 (krea2)")
        self.assertEqual(self.row(rows, "bolt - towel - v1")["flags"], [])

    def test_resolved_title_clash_clears_the_folder_collision(self) -> None:
        models = self.towels(same_folder=True)
        same = "title: towel\noriginal:\nversion 1: v1"
        generator = FakeGenerator({"Towel": same, "Towel 2": [same, "title: towel 2\noriginal:\nversion 1: v1"]})
        _summary, rows = self.dry_run(models, generator, group_size=1)
        first = self.row(rows, "bolt - towel - v1")
        second = self.row(rows, "bolt - towel 2")
        self.assertEqual(first["flags"], [])
        self.assertEqual(second["flags"], [])
        self.assertFalse(first["selected"])  # unchanged
        self.assertEqual(second["status"], "unchanged")

    def test_unresolved_clash_is_asked_afresh_on_the_next_run(self) -> None:
        models = self.towels()
        same = "title: towel\noriginal:\nversion 1: v1"
        self.dry_run(models, FakeGenerator({"Towel": same, "Towel 2": same}), group_size=1)
        generator = FakeGenerator({"Towel": same, "Towel 2": "title: towel 2\noriginal:\nversion 1: v1"})
        self.emitted = []
        _summary, rows = self.dry_run(models, generator, group_size=1)
        self.assertEqual(self.row(rows, "bolt - towel 2")["flags"], [])
        self.assertEqual(self.row(rows, "bolt - towel - v1")["flags"], [])


class GatedClient(FakeClient):
    """Fetches in order; before fetching ``gate_model`` it waits (bounded) for ``gate``."""

    def __init__(self, models: dict, gate_model=None, gate=None, delay: float = 0.0) -> None:
        super().__init__(models)
        self.gate_model = str(gate_model) if gate_model is not None else None
        self.gate = gate
        self.delay = delay
        self.fetched: list = []
        self.finished = threading.Event()

    def get_model(self, model_id, *, raise_on_error=False):
        if str(model_id) == self.gate_model:
            self.gate.wait(5)
        if self.delay:
            time.sleep(self.delay)
        self.fetched.append(str(model_id))
        if len(self.fetched) == len(self.models):
            self.finished.set()
        return super().get_model(model_id, raise_on_error=raise_on_error)


class Control:
    def __init__(self) -> None:
        self.cancelled = threading.Event()

    def wait_if_paused(self) -> None:
        pass

    def is_cancelled(self) -> bool:
        return self.cancelled.is_set()


class PipelineTests(unittest.TestCase):
    """The dry run names models while it is still fetching the rest from Civitai."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.lora = self.root / "loras"
        self.roots = {"lora": [self.lora]}
        self.decisions = DecisionStore(self.data)
        self.base_codes = BaseCodeStore(self.data)
        self.base_codes.override("Krea 2", "krea2")
        self.cache = AnswerCache(self.data)
        self.emitted: list = []
        self.progress: list = []

    def models(self, count: int) -> dict:
        for n in range(count):
            write_entry(self.lora, f"m{n}", 1000 + n, 10000 + n, f"k{n}")
        return {
            1000 + n: live_model(1000 + n, f"Glow {n}", "maker", "LORA",
                                 [live_version(10000 + n, "v1", "Krea 2", [live_file(n + 1, f"k{n}")])])
            for n in range(count)
        }

    def script(self, count: int) -> dict:
        return {f"Glow {n}": f"title: glow {n}\noriginal:\nversion 1: v1" for n in range(count)}

    def run_bounded(self, client, generator, control=None, **kwargs):
        """run_dry_run on a thread, so a hang fails the test instead of blocking it."""
        result: dict = {}

        def body():
            try:
                result["value"] = run_dry_run(
                    self.roots, client, generator, decisions=self.decisions, base_codes=self.base_codes,
                    cache=self.cache, clip_name="q", progress=lambda c, t, m: self.progress.append((c, t, m)),
                    emit=self.emitted.append, control=control, **kwargs,
                )
            except BaseException as exc:  # noqa: BLE001
                result["error"] = exc

        thread = threading.Thread(target=body, daemon=True)
        thread.start()
        thread.join(10)
        self.assertFalse(thread.is_alive(), "the dry run hung")
        if "error" in result:
            raise result["error"]
        return result["value"]

    def test_naming_starts_before_fetching_ends(self) -> None:
        models = self.models(4)
        named = threading.Event()
        client = GatedClient(models, gate_model=1003, gate=named)
        generator = FakeGenerator(self.script(4))
        seen_finished = []
        real = generator.generate

        def generate(messages, max_lengths=None):
            seen_finished.append(client.finished.is_set())
            named.set()
            return real(messages, max_lengths)

        generator.generate = generate
        summary, rows = self.run_bounded(client, generator, group_size=1)
        self.assertEqual(seen_finished[0], False)
        self.assertEqual(summary["change"], 4)
        self.assertEqual(sorted(r["oldStem"] for r in rows), ["m0", "m1", "m2", "m3"])
        self.assertEqual(self.emitted, rows)
        self.assertEqual(self.progress[-1][:2], (4, 4))
        self.assertIn("fetched 4 of 4", self.progress[-1][2])

    def test_finished_rows_are_emitted_while_the_ai_is_busy(self) -> None:
        models = self.models(1)
        write_entry(self.lora, "zgone", 2000, 20000, "zz")  # listed, so fetched, after m0
        models[2000] = CivitaiRequestError("404 Not Found.", status=404)
        asked = threading.Event()
        gone_emitted = threading.Event()
        self.emitted = EventList(gone_emitted, lambda row: row["oldStem"] == "zgone")
        client = GatedClient(models, gate_model=2000, gate=asked)
        generator = FakeGenerator(self.script(1))
        real = generator.generate
        fetched_when_asked = []

        def generate(messages, max_lengths=None):
            fetched_when_asked.append(list(client.fetched))
            asked.set()
            gone_emitted.wait(5)  # the AI is busy until the fetch side has emitted its row
            return real(messages, max_lengths)

        generator.generate = generate
        summary, rows = self.run_bounded(client, generator, group_size=1)
        self.assertEqual(fetched_when_asked[0], ["1000"])
        stems = [row["oldStem"] for row in self.emitted]
        self.assertEqual(stems, ["zgone", "m0"])
        self.assertEqual(summary["kept"], 1)
        self.assertEqual(summary["change"], 1)

    def test_kept_entry_decided_after_a_row_still_flags_exists(self) -> None:
        # "m0" is named to "maker - glow 0 - v1 (krea2)"; that stem already belongs to an
        # entry Civitai no longer has, which stays on disk under its name.
        models = self.models(1)
        write_entry(self.lora, "maker - glow 0 - v1 (krea2)", 2000, 20000, "zz")
        models[2000] = CivitaiRequestError("404 Not Found.", status=404)
        for gate_first in (False, True):
            with self.subTest(gate_first=gate_first):
                self.cache = AnswerCache(self.root / f"cache{gate_first}")
                self.emitted = []
                named = threading.Event()
                client = GatedClient(models, gate_model=2000 if gate_first else None, gate=named)
                generator = FakeGenerator(self.script(1))
                real = generator.generate

                def generate(messages, max_lengths=None, real=real, named=named):
                    texts = real(messages, max_lengths)
                    named.set()
                    return texts

                generator.generate = generate
                _summary, rows = self.run_bounded(client, generator, group_size=1)
                row = [r for r in rows if r["oldStem"] == "m0"][0]
                self.assertIn("exists", row["flags"])
                self.assertFalse(row["selected"])

    def test_cancel_stops_fetching_and_naming(self) -> None:
        models = self.models(20)
        control = Control()
        client = GatedClient(models, delay=0.02)
        generator = FakeGenerator(self.script(20))
        real = generator.generate

        def generate(messages, max_lengths=None):
            control.cancelled.set()
            return real(messages, max_lengths)

        generator.generate = generate
        summary, rows = self.run_bounded(client, generator, control=control, group_size=1)
        self.assertEqual(len(generator.calls), 1)
        self.assertLess(len(client.fetched), 20)
        count = len(self.emitted)
        progress_count = len(self.progress)
        time.sleep(0.1)
        self.assertEqual(len(self.emitted), count, "rows emitted after the run returned")
        self.assertEqual(len(self.progress), progress_count, "progress reported after the run returned")
        # The summary counts exactly the rows returned.
        self.assertEqual(summary["change"] + summary["unchanged"] + summary["kept"], len(rows))
        self.assertEqual(rows, self.emitted)

    def test_fetch_side_progress_never_lands_after_the_run_returned(self) -> None:
        models = self.models(3)
        control = Control()
        returned = threading.Event()
        late: list = []

        def progress(current, total, message):
            if threading.current_thread().name == "renamer-fetch" and "fetched 1 of" in message:
                control.cancelled.set()
                returned.wait(2)  # the fetch side is slow to report; the run is cancelled meanwhile
            if returned.is_set():
                late.append(message)

        run_dry_run(
            self.roots, GatedClient(models), FakeGenerator(self.script(3)), decisions=self.decisions,
            base_codes=self.base_codes, cache=self.cache, clip_name="q", progress=progress,
            emit=self.emitted.append, control=control, group_size=3,
        )
        returned.set()
        time.sleep(0.2)
        self.assertEqual(late, [])

    def test_cancelled_summary_is_taken_after_the_fetch_side_stopped(self) -> None:
        models = self.models(3)
        models[1001] = CivitaiRequestError("404 Not Found.", status=404)  # a kept row, emitted by the fetch side
        control = Control()
        release = threading.Event()

        class CancelInFlight(GatedClient):
            """The job is cancelled while model 1001 is being fetched; the fetch ends after the summary."""

            def get_model(self, model_id, *, raise_on_error=False):
                if str(model_id) == "1001":
                    control.cancelled.set()
                return super().get_model(model_id, raise_on_error=raise_on_error)

        client = CancelInFlight(models, gate_model=1001, gate=release)

        def cancel_then_release(current, total, message):
            self.progress.append((current, total, message))

        original = renamer._summary

        def slow_summary(entries, rows):
            result = original(entries, rows)
            release.set()  # the fetch side may now finish its model: it must not add a row after the summary
            time.sleep(0.2)
            return result

        with mock.patch.object(renamer, "_summary", side_effect=slow_summary):
            summary, rows = run_dry_run(
                self.roots, client, FakeGenerator(self.script(3)), decisions=self.decisions,
                base_codes=self.base_codes, cache=self.cache, clip_name="q", progress=cancel_then_release,
                emit=self.emitted.append, control=control, group_size=3,
            )
        time.sleep(0.2)
        self.assertEqual(sum(summary[k] for k in ("change", "unchanged", "kept", "duplicate", "error")), len(rows))
        self.assertEqual(rows, self.emitted)

    def test_cancel_before_the_start_does_not_seed_or_fetch(self) -> None:
        models = self.models(2)
        control = Control()
        control.cancelled.set()
        base_codes = BaseCodeStore(self.root / "fresh")
        self.base_codes = base_codes
        client = GatedClient(models)
        self.run_bounded(client, FakeGenerator({}), control=control)
        self.assertEqual(client.fetched, [])
        self.assertEqual(base_codes.met(), {})

    def test_fetch_thread_error_fails_the_run(self) -> None:
        models = self.models(3)
        client = GatedClient(models)
        real_get = client.get_model

        def get_model(model_id, *, raise_on_error=False):
            if str(model_id) == "1001":
                raise RuntimeError("socket exploded")
            return real_get(model_id, raise_on_error=raise_on_error)

        client.get_model = get_model
        with self.assertRaises(RuntimeError) as caught:
            self.run_bounded(client, FakeGenerator(self.script(3)), group_size=1)
        self.assertIn("socket exploded", str(caught.exception))

    def test_naming_model_error_stops_both_sides_and_keeps_emitted_rows(self) -> None:
        models = self.models(20)
        write_entry(self.lora, "gone", 2000, 20000, "zz")
        models[2000] = CivitaiRequestError("404 Not Found.", status=404)
        client = GatedClient(models, delay=0.01)
        generator = FakeGenerator(self.script(20), fail_on_call=2)
        with self.assertRaises(NamingModelError):
            self.run_bounded(client, generator, group_size=1, batch_size=1)
        named = [r for r in self.emitted if r["status"] in ("change", "unchanged")]
        self.assertEqual(len(named), 1)
        count = len(self.emitted)
        time.sleep(0.15)
        self.assertEqual(len(self.emitted), count, "rows emitted after the run failed")
        self.assertLess(len(client.fetched), 21)


class EventList(list):
    """A list that sets ``event`` once an appended item matches."""

    def __init__(self, event, match) -> None:
        super().__init__()
        self.event = event
        self.match = match

    def append(self, item) -> None:
        super().append(item)
        if self.match(item):
            self.event.set()


if __name__ == "__main__":
    unittest.main()
