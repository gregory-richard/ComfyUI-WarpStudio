"""A model from a pasted link: what it is, where it would go and what it would be called."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from comfy_updater.civitai_client import CivitaiClient, CivitaiRequestError
from comfy_updater.comfy_queue import NamingModelError
from comfy_updater.download_queue import DownloadRequest
from comfy_updater.model_download import DownloadStopped
from comfy_updater.new_model import (
    GONE_ERROR,
    HF_LINK_ERROR,
    LINK_ERROR,
    LONGEST_STEM,
    TOO_LONG_ERROR,
    Library,
    LookupRefused,
    look,
    new_model_request,
    propose,
)
from comfy_updater.release_names import ReleaseNameStore
from comfy_updater.rename_store import AnswerCache, BaseCodeStore, DecisionStore

LINK = "https://civitai.com/models/500/soft-window-light?modelVersionId=502"


def model_file(file_id, name, sha="", **fields) -> dict:
    return {
        "id": file_id,
        "name": name,
        "type": "Model",
        "sizeKB": 1024,
        "hashes": {"SHA256": sha or f"{file_id:064X}"},
        "downloadUrl": f"https://civitai.red/api/download/models/{file_id}",
        **fields,
    }


def release(version_id, name, base="Krea 2", files=None, **fields) -> dict:
    return {
        "id": version_id,
        "name": name,
        "baseModel": base,
        "publishedAt": "2026-02-01T00:00:00.000Z",
        "images": [{"type": "image", "url": f"https://image.civitai.com/x/original=true/{version_id}.jpeg"}],
        "files": files if files is not None else [model_file(version_id * 10, f"swl_{name}.safetensors", primary=True)],
        **fields,
    }


def listing(versions, kind="LORA", **fields) -> dict:
    return {
        "id": 500,
        "name": "Soft Window Light",
        "type": kind,
        "nsfw": False,
        "creator": {"username": "DemoMaker"},
        "modelVersions": versions,
        **fields,
    }


class FakeClient:
    def __init__(self, models: dict, versions: dict | None = None) -> None:
        self.models = models
        self.versions = versions or {}

    def get_model(self, model_id, *, raise_on_error=False):
        value = self.models.get(str(model_id))
        if isinstance(value, Exception):
            raise value
        return copy.deepcopy(value)

    def get_version(self, version_id, *, raise_on_error=False):
        return copy.deepcopy(self.versions.get(str(version_id)))

    version_page_url = CivitaiClient.version_page_url
    model_page_url = CivitaiClient.model_page_url


class FakeGenerator:
    def __init__(self, answer) -> None:
        self.answer = answer
        self.calls: list = []

    def generate(self, messages, max_lengths=None):
        self.calls.append(list(messages))
        if isinstance(self.answer, Exception):
            raise self.answer
        return [self.answer for _message in messages]


def touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class _Folders(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.roots = {
            "lora": [self.tmp / "loras"],
            "checkpoint": [self.tmp / "checkpoints"],
            "unet": [self.tmp / "unet", self.tmp / "diffusion_models"],
            "embedding": [self.tmp / "embeddings"],
            "vae": [self.tmp / "vae"],
        }
        for paths in self.roots.values():
            for path in paths:
                path.mkdir()
        self.loras = self.tmp / "loras"
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.base_codes = BaseCodeStore(self.data)
        self.decisions = DecisionStore(self.data)
        self.cache = AnswerCache(self.data)
        self.release_names = ReleaseNameStore(self.data, self.base_codes)

    def library(self, types=None) -> Library:
        return Library({name: self.roots[name] for name in types or self.roots})

    def home(self, folder: Path, tag: str, count: int = 3) -> Path:
        for index in range(count):
            touch(folder / f"maker - a{index} - v1 ({tag}).safetensors")
        return folder

    def mine(self, folder: Path, stem: str, version_id: int, *, sha="", weights=True, model_id=500, **info) -> Path:
        """One of the user's files with its info file."""
        payload = {"id": version_id, "modelId": model_id, "name": "v1", "files": [model_file(1, "x.safetensors", sha)], **info}
        touch(folder / f"{stem}.civitai.info", json.dumps(payload).encode())
        return touch(folder / f"{stem}.safetensors") if weights else folder / f"{stem}.civitai.info"

    def look(self, model: dict, url: str = LINK, archived=(), versions=None) -> dict:
        _model, payload = look(
            FakeClient({"500": model}, versions), url, library_for=self.library, base_codes=self.base_codes, archived=archived
        )
        return payload


class LookTests(_Folders):
    def test_a_link_gives_the_model_its_versions_files_tag_and_folder(self) -> None:
        self.home(self.loras / "krea-2", "krea-2")
        found = self.look(listing([release(502, "v2.0"), release(501, "v1.0", base="Pony")]))
        self.assertEqual(
            ("500", "Soft Window Light", "DemoMaker", "LORA", "", "502"),
            tuple(found[key] for key in ("modelId", "name", "creator", "type", "refused", "versionId")),
        )
        newest, older = found["versions"]
        self.assertEqual(("502", "v2.0", "Krea 2", "krea-2", False, ""),
                         tuple(newest[key] for key in ("versionId", "name", "baseModel", "tag", "newTag", "paid")))
        self.assertEqual("5020", newest["fileId"])
        self.assertEqual(
            {"path": str(self.loras / "krea-2"), "label": str(Path("loras") / "krea-2"), "modelType": "lora", "new": False},
            newest["files"][0]["place"],
        )
        # No Pony folder yet, in a library kept one folder per tag: it gets one.
        self.assertEqual((str(self.loras / "pony"), True),
                         (older["files"][0]["place"]["path"], older["files"][0]["place"]["new"]))
        self.assertIn(str(self.loras / "krea-2"), [folder["path"] for folder in found["folders"]])
        self.assertIsNone(found["own"])

    def test_the_links_version_is_shown_even_when_it_is_paid(self) -> None:
        soon = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        early = release(502, "v2.0", availability="EarlyAccess", earlyAccessDeadline=soon)
        model = listing([early, release(501, "v1.0")])
        self.assertEqual("502", self.look(model)["versionId"])
        self.assertEqual("early", self.look(model)["versions"][0]["paid"])
        # A link to the model alone starts on the first version that is free.
        self.assertEqual("501", self.look(model, "civitai.com/models/500")["versionId"])
        # A version the model no longer has: likewise.
        self.assertEqual("501", self.look(model, "https://civitai.com/models/500?modelVersionId=9")["versionId"])

    def test_an_early_access_window_that_closed_is_free(self) -> None:
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        found = self.look(listing([release(502, "v2.0", availability="EarlyAccess", earlyAccessDeadline=past)]))
        self.assertEqual("", found["versions"][0]["paid"])

    def test_a_version_link_finds_its_model(self) -> None:
        for url in (
            "https://civitai.com/api/download/models/502?type=Model&format=SafeTensor",
            "civitai.com/api/download/models/502",
            "https://civitai.com/api/v1/model-versions/502",
        ):
            with self.subTest(url=url):
                found = self.look(listing([release(502, "v2.0")]), url, versions={"502": {"id": 502, "modelId": 500}})
                self.assertEqual(("500", "502"), (found["modelId"], found["versionId"]))

    def test_links_that_name_no_civitai_model_are_refused(self) -> None:
        for url, message in (
            ("", LINK_ERROR),
            ("hello", LINK_ERROR),
            ("https://civitai.com/user/someone", LINK_ERROR),
            ("https://example.com/models/500", LINK_ERROR),
            ("https://huggingface.co/demo/model", HF_LINK_ERROR),
            ("https://civitai.com/models/77", GONE_ERROR),
        ):
            with self.subTest(url=url), self.assertRaises(LookupRefused) as caught:
                self.look(listing([release(502, "v2.0")]), url)
            self.assertEqual(message, str(caught.exception))

    def test_a_model_civitai_took_down_is_gone_and_a_failure_is_a_failure(self) -> None:
        for error, expected in (
            (CivitaiRequestError("404", status=404), LookupRefused),
            (CivitaiRequestError("busy"), CivitaiRequestError),
        ):
            with self.subTest(error=error), self.assertRaises(expected):
                look(FakeClient({"500": error}), LINK, library_for=self.library, base_codes=self.base_codes)

    def test_a_type_with_no_folder_here_is_refused_in_words(self) -> None:
        found = self.look(listing([release(502, "v2.0")], kind="Workflows"))
        self.assertIn("Workflows", found["refused"])
        self.assertEqual([], found["versions"])

    def test_a_type_whose_folder_is_missing_says_so(self) -> None:
        self.roots["lora"] = [self.tmp / "nowhere"]
        self.assertIn("no model folder", self.look(listing([release(502, "v2.0")]))["refused"])

    def test_the_file_a_version_starts_on_can_be_downloaded(self) -> None:
        files = [
            model_file(1, "a_bf16.safetensors", primary=True, metadata={"fp": "bf16"}, virusScanResult="Danger"),
            model_file(2, "a_int8.safetensors", metadata={"fp": "int8"}),
        ]
        found = self.look(listing([release(502, "v2.0", files=files)], kind="Checkpoint"))
        self.assertEqual("2", found["versions"][0]["fileId"])
        self.assertEqual(["int8", "bf16"], [file["precision"] for file in found["versions"][0]["files"]])

    def test_a_version_starts_on_its_int8_file_before_the_main_one(self) -> None:
        files = [
            model_file(1, "a_bf16.safetensors", primary=True, metadata={"fp": "bf16"}),
            model_file(2, "a_fp8.safetensors", metadata={"fp": "fp8"}),
            model_file(3, "a_int8.safetensors", metadata={"fp": "int8"}),
        ]
        found = self.look(listing([release(502, "v2.0", files=files)], kind="Checkpoint"))
        self.assertEqual("3", found["versions"][0]["fileId"])

    def test_a_base_the_table_does_not_know_gets_a_tag_by_its_rule(self) -> None:
        self.home(self.loras / "krea-2", "krea-2")
        version = self.look(listing([release(502, "v2.0", base="Demo Base 9")]))["versions"][0]
        self.assertEqual(("demo-base-9", True), (version["tag"], version["newTag"]))
        self.assertEqual(str(self.loras / "demo-base-9"), version["files"][0]["place"]["path"])
        self.base_codes.learn("Demo Base 9", "demo9")
        version = self.look(listing([release(502, "v2.0", base="Demo Base 9")]))["versions"][0]
        self.assertEqual(("demo9", False), (version["tag"], version["newTag"]))

    # --- what the user has ---------------------------------------------------------

    def test_a_base_the_versions_own_name_writes_out_wins_over_civitais_field(self) -> None:
        self.home(self.loras / "ideogram-4.6", "ideogram-4.6")
        found = self.look(listing([release(502, "v1.0 Ideogram4.6", base="Other")]))
        version = found["versions"][0]
        self.assertEqual(("ideogram-4.6", "Ideogram 4.6", False), (version["tag"], version["baseModel"], version["newTag"]))
        self.assertEqual(str(self.loras / "ideogram-4.6"), version["files"][0]["place"]["path"])

    def test_the_very_file_is_found_by_its_hash_under_any_listing(self) -> None:
        sha = "ab" * 32
        path = self.mine(self.loras / "krea-2", "repost - swl - v1 (krea-2)", 9001, sha=sha.upper(), model_id=77)
        files = [model_file(5020, "swl.safetensors", sha.upper(), primary=True)]
        file = self.look(listing([release(502, "v2.0", files=files)]))["versions"][0]["files"][0]
        self.assertEqual(
            {"name": path.name, "path": str(path), "label": str(Path("loras") / "krea-2"), "infoOnly": False, "modelType": "lora"},
            file["owned"],
        )

    def test_another_version_is_told_and_the_new_one_goes_beside_it_under_its_name(self) -> None:
        self.mine(self.loras / "My Picks", "my maker - window glow - v1 (krea-2)", 501, sha="cd" * 32)
        found = self.look(listing([release(502, "v2.0"), release(501, "v1.0")]))
        self.assertEqual({"creator": "my maker", "title": "window glow"}, found["own"])
        self.assertEqual([("501", "my maker - window glow - v1 (krea-2).safetensors", False)],
                         [(have["versionId"], have["name"], have["archived"]) for have in found["owned"]])
        newest = found["versions"][0]
        self.assertIsNone(newest["files"][0]["owned"])
        self.assertEqual(str(self.loras / "My Picks"), newest["files"][0]["place"]["path"])

    def test_an_info_file_without_weights_says_so(self) -> None:
        self.mine(self.loras, "demomaker - swl - v2 (krea-2)", 502, sha=f"{5020:064x}", weights=False)
        found = self.look(listing([release(502, "v2.0")]))
        self.assertTrue(found["versions"][0]["files"][0]["owned"]["infoOnly"])

    def test_weights_go_back_beside_the_info_file_wherever_it_is(self) -> None:
        self.home(self.tmp / "diffusion_models" / "flux.1", "flux.1", 5)
        self.mine(self.tmp / "checkpoints", "demomaker - swl - v2 (flux.1)", 502, sha=f"{5020:064x}", weights=False)
        found = self.look(listing([release(502, "v2.0", base="Flux.1 D")], kind="Checkpoint"))
        owned = found["versions"][0]["files"][0]["owned"]
        self.assertEqual((True, "checkpoint"), (owned["infoOnly"], owned["modelType"]))

    def test_another_listings_info_file_takes_no_weights_back(self) -> None:
        sha = "ab" * 32
        self.mine(self.loras, "repost - swl - v1 (krea-2)", 9001, sha=sha, model_id=77, weights=False)
        files = [model_file(5020, "swl.safetensors", sha.upper(), primary=True)]
        self.assertIsNone(self.look(listing([release(502, "v2.0", files=files)]))["versions"][0]["files"][0]["owned"])

    def test_a_checkpoint_stays_with_the_version_the_user_has(self) -> None:
        self.home(self.tmp / "diffusion_models" / "flux.1", "flux.1", 5)
        self.mine(self.tmp / "checkpoints" / "aio", "my maker - window glow - v1 (flux.1)", 501, sha="cd" * 32)
        files = [model_file(1, "swl.safetensors", primary=True), model_file(2, "swl_q8.gguf")]
        found = self.look(listing([release(502, "v2.0", base="Flux.1 D", files=files)], kind="Checkpoint"))
        places = {file["id"]: file["place"]["path"] for file in found["versions"][0]["files"]}
        self.assertEqual(str(self.tmp / "checkpoints" / "aio"), places["1"])
        # A checkpoint loader can't use this one.
        self.assertEqual(str(self.tmp / "diffusion_models" / "flux.1"), places["2"])

    def test_a_file_in_the_archive_is_named_but_not_taken_for_the_file_here(self) -> None:
        row = {"modelId": "500", "localVersionId": "502", "modelPath": "Z:\\loras\\old name.safetensors", "archived": True}
        found = self.look(
            listing([release(502, "v2.0")]), archived=[row, {**row, "deleted": True}, {**row, "modelId": "7"}]
        )
        self.assertEqual([("502", "old name.safetensors", True)],
                         [(have["versionId"], have["name"], have["archived"]) for have in found["owned"]])
        self.assertIsNone(found["versions"][0]["files"][0]["owned"])


class PlaceTests(_Folders):
    def place(self, kind_types, tag, base="Krea 2", file=None):
        file = file or model_file(1, "a.safetensors")
        place = self.library(kind_types).place(kind_types, tag, file=file, base_model=base)
        return place and (place.folder.relative_to(self.tmp).as_posix(), place.model_type, place.new)

    def test_the_folder_most_files_of_the_base_are_in_wins_whatever_its_name(self) -> None:
        self.home(self.loras / "Favourites", "krea-2", 5)
        self.assertEqual(("loras/Favourites", "lora", False), self.place(["lora"], "krea-2"))

    def test_a_folder_named_after_the_tag_counts_with_one_file_or_none(self) -> None:
        self.home(self.loras / "pony", "pony")
        (self.loras / "Krea-2").mkdir()
        self.assertEqual(("loras/Krea-2", "lora", False), self.place(["lora"], "krea-2"))

    def test_a_library_without_tag_folders_keeps_files_in_the_model_folder(self) -> None:
        self.home(self.loras, "pony")
        self.assertEqual(("loras", "lora", False), self.place(["lora"], "krea-2"))

    def test_no_folder_is_made_outside_the_model_folders(self) -> None:
        # ComfyUI's folder for LoRAs is itself one base's folder: its sibling is outside.
        pony = self.home(self.tmp / "store" / "pony", "pony")
        self.roots["lora"] = [pony]
        self.assertEqual(("store/pony", "lora", False), self.place(["lora"], "krea-2"))

    def test_a_checkpoint_goes_where_files_of_its_base_are(self) -> None:
        self.home(self.tmp / "diffusion_models" / "krea-2", "krea-2")
        self.home(self.tmp / "checkpoints" / "sdxl", "sdxl")
        both = ["checkpoint", "unet"]
        self.assertEqual(("diffusion_models/krea-2", "unet", False), self.place(both, "krea-2"))
        self.assertEqual(("checkpoints/sdxl", "checkpoint", False), self.place(both, "sdxl", "SDXL 1.0"))
        # Neither is here yet: an SDXL type is a checkpoint, the others are diffusion models.
        self.assertEqual(("checkpoints/pony", "checkpoint", True), self.place(both, "pony", "Pony"))
        self.assertEqual(("diffusion_models/z-image-turbo", "unet", True), self.place(both, "z-image-turbo", "ZImageTurbo"))

    def test_a_diffusion_model_never_goes_to_the_checkpoints(self) -> None:
        self.home(self.tmp / "checkpoints" / "sdxl", "sdxl")
        both = ["checkpoint", "unet"]
        for file in (model_file(1, "a.gguf"), model_file(1, "a.safetensors", type="Diffusion Model")):
            with self.subTest(file=file["name"]):
                self.assertEqual(("diffusion_models", "unet", False), self.place(both, "sdxl", "SDXL 1.0", file))

    def test_the_old_unet_folder_is_not_preferred(self) -> None:
        self.assertEqual(("diffusion_models", "unet", False), self.place(["unet"], "krea-2"))
        touch(self.tmp / "unet" / "a.safetensors")
        self.assertEqual(("unet", "unet", False), self.place(["unet"], "krea-2"))


class ProposeTests(_Folders):
    ANSWER = "title: soft window light\noriginal:\nversion 1: v2"

    def propose(self, model=None, *, generator=None, model_type="lora", own=None, version_id="502", should_stop=lambda: False) -> dict:
        return propose(
            model or listing([release(502, "v2.0 Krea2"), release(501, "v1.0")]),
            version_id,
            "",
            model_type=model_type,
            own=own,
            generator=generator,
            decisions=self.decisions,
            base_codes=self.base_codes,
            cache=self.cache,
            release_names=self.release_names,
            clip_name="qwen.safetensors",
            should_stop=should_stop,
        )

    def test_the_naming_model_names_it(self) -> None:
        generator = FakeGenerator(self.ANSWER)
        name = self.propose(generator=generator)
        self.assertEqual(
            {"creator": "demomaker", "title": "soft window light", "version": "v2", "tag": "krea-2", "source": "ai", "flags": [], "note": ""},
            {key: name[key] for key in ("creator", "title", "version", "tag", "source", "flags", "note")},
        )
        self.propose(generator=generator)
        self.assertEqual(1, len(generator.calls))  # the answer is kept

    def test_your_own_creator_and_title_stay(self) -> None:
        name = self.propose(generator=FakeGenerator(self.ANSWER), own={"creator": "my maker", "title": "window glow"})
        self.assertEqual(("my maker", "window glow", "v2"), (name["creator"], name["title"], name["version"]))

    def test_a_name_you_already_decided_needs_no_naming_model(self) -> None:
        self.decisions.lock_applied("500", "window glow", "maker", {"502": "v2"}, {})
        generator = FakeGenerator(self.ANSWER)
        name = self.propose(generator=generator)
        self.assertEqual(("maker", "window glow", "v2", "yours"),
                         (name["creator"], name["title"], name["version"], name["source"]))
        self.assertEqual([], generator.calls)

    def test_a_name_the_naming_model_is_unsure_of_is_given_with_its_doubts(self) -> None:
        name = self.propose(generator=FakeGenerator("title: golden hour\noriginal:\nversion 1: v2"))
        self.assertEqual(("golden hour", "ai"), (name["title"], name["source"]))
        self.assertIn("invented:golden", name["flags"])

    def test_without_a_naming_model_the_name_is_civitais_words(self) -> None:
        model = listing([release(502, "v2.0")], name='Soft: Window | "Light" - ☀ Krea')
        name = self.propose(model)
        self.assertEqual(("demomaker", "soft window light krea", "v2", "plain"),
                         (name["creator"], name["title"], name["version"], name["source"]))

    def test_civitais_words_leave_out_the_precision_the_file_gives(self) -> None:
        def version_for(**metadata):
            files = [model_file(1, "swl.safetensors", primary=True, metadata=metadata)]
            model = listing([release(502, "v2.0 fp16 pruned", base="SDXL 1.0", files=files)], kind="Checkpoint")
            return self.propose(model, model_type="checkpoint")["version"]

        self.assertEqual("v2 pruned", version_for(fp="fp16"))
        self.assertEqual("v2 fp16 pruned", version_for())

    def test_the_tag_is_the_base_the_versions_name_writes_out(self) -> None:
        model = listing([release(502, "v1.0 Ideogram4.6", base="Other")])
        # Without a naming model the version stays Civitai's words, base and all.
        for generator, words in ((None, "v1 ideogram4.6"), (FakeGenerator("title: soft window light\noriginal:\nversion 1: v1"), "v1")):
            name = self.propose(model, generator=generator)
            self.assertEqual((words, "ideogram-4.6", "Ideogram 4.6"), (name["version"], name["tag"], name["baseModel"]))

    def test_a_naming_model_that_fails_costs_only_its_name(self) -> None:
        name = self.propose(generator=FakeGenerator(NamingModelError("out of memory")))
        self.assertEqual("plain", name["source"])
        self.assertIn("out of memory", name["note"])

    def test_a_stop_is_a_stop(self) -> None:
        with self.assertRaises(DownloadStopped):
            self.propose(generator=FakeGenerator(NamingModelError("stopped")), should_stop=lambda: True)

    def test_a_vae_keeps_civitais_file_name(self) -> None:
        model = listing([release(502, "v2.0", files=[model_file(1, "demo_vae.v2.safetensors")])], kind="VAE")
        name = self.propose(model, generator=FakeGenerator(self.ANSWER), model_type="vae")
        self.assertEqual(("demo_vae.v2", "civitai"), (name["fileName"], name["source"]))

    def test_a_new_base_takes_the_tables_tag_rule_not_the_naming_models_code(self) -> None:
        answer = self.ANSWER + "\nbase Demo Base 9: db9"
        name = self.propose(listing([release(502, "v2.0", base="Demo Base 9")]), generator=FakeGenerator(answer))
        self.assertEqual(("demo-base-9", []), (name["tag"], name["flags"]))

    def test_the_name_the_check_gave_the_release_is_used(self) -> None:
        self.release_names.put("500", {"502": SimpleNamespace(
            parts=SimpleNamespace(creator="maker", title="window glow", version="v2", precision="int8", base="krea-2"),
            base_model="Krea 2")})
        generator = FakeGenerator(self.ANSWER)
        name = self.propose(generator=generator)
        self.assertEqual(("maker", "window glow", "v2", "check"),
                         (name["creator"], name["title"], name["version"], name["source"]))
        self.assertEqual([], generator.calls)


class RequestTests(_Folders):
    def make(self, **fields) -> DownloadRequest | tuple:
        payload = {
            "modelId": "500",
            "versionId": "502",
            "fileId": "5020",
            "modelType": "lora",
            "folder": str(self.loras / "krea-2"),
            "tag": "krea-2",
            "label": "Soft Window Light · v2.0",
            "newName": {"creator": "DemoMaker", "title": " Soft  Window Light", "version": "v2"},
            **fields,
        }
        return new_model_request(payload, roots_for=lambda model_type: self.roots.get(model_type, []))

    def test_a_request_carries_the_name_and_the_folder(self) -> None:
        request = self.make()
        self.assertEqual(("version:502", "new", "500", "502", "5020", "lora", str(self.loras / "krea-2"), "Soft Window Light · v2.0"),
                         (request.key, request.source, request.model_id, request.version_id, request.file_id,
                          request.model_type, request.folder, request.name))
        self.assertEqual({"creator": "demomaker", "title": "soft window light", "version": "v2", "tag": "krea-2", "baseModel": ""}, request.new_name)
        self.assertEqual("Krea 2", self.make(baseModel="Krea 2").new_name["baseModel"])

    def test_it_says_whether_the_folder_is_still_to_be_made(self) -> None:
        self.assertTrue(self.make().new_folder)
        (self.loras / "krea-2").mkdir(parents=True)
        self.assertFalse(self.make().new_folder)

    def test_a_name_too_long_for_its_info_file_is_refused(self) -> None:
        name = {"creator": "a", "title": "b" * LONGEST_STEM, "version": ""}
        extra = len("a - ") + len(" (krea-2)")
        self.assertEqual((400, TOO_LONG_ERROR.format(over=extra)), self.make(newName=name))
        self.assertIsInstance(self.make(newName={**name, "title": "b" * (LONGEST_STEM - extra)}), DownloadRequest)

    def test_without_a_name_the_server_names_it_later(self) -> None:
        self.assertEqual({"tag": "krea-2", "own": None}, self.make(newName=None).new_name)
        own = {"creator": "My Maker", "title": "window glow"}
        self.assertEqual({"creator": "my maker", "title": "window glow"}, self.make(newName=None, own=own).new_name["own"])

    def test_bad_input_is_refused_before_anything_is_queued(self) -> None:
        good = {"creator": "a", "title": "b", "version": ""}
        for fields in (
            {"versionId": "5x"},
            {"modelId": ""},
            {"fileId": "../1"},
            {"modelType": "wildcards"},
            {"folder": ""},
            {"folder": str(self.tmp / "elsewhere")},
            {"folder": str(self.loras / ".." / "elsewhere")},
            {"folder": str(self.loras / "two" / "new")},
            {"folder": str(self.loras / "x.")},
            {"newName": {**good, "title": ""}},
            {"newName": {**good, "creator": "  "}},
            {"newName": {**good, "title": "a/b"}},
            {"newName": {**good, "title": "..\\up"}},
            {"newName": {**good, "title": "a - b"}},
            {"newName": good, "tag": ""},
            {"newName": good, "tag": "a:b"},
            {"modelType": "vae", "folder": str(self.tmp / "vae"), "newName": {"fileName": "a/b"}},
            {"modelType": "vae", "folder": str(self.tmp / "vae"), "newName": {"fileName": "con"}},
        ):
            with self.subTest(fields=fields):
                made = self.make(**fields)
                self.assertIsInstance(made, tuple)
                self.assertEqual(400, made[0])

    def test_a_name_that_is_taken_is_refused(self) -> None:
        touch(self.loras / "krea-2" / "demomaker - soft window light - v2 (krea-2).safetensors")
        status, message = self.make()
        self.assertEqual(409, status)
        self.assertIn("already there", message)

    def test_a_file_name_is_enough_for_a_vae(self) -> None:
        request = self.make(modelType="vae", folder=str(self.tmp / "vae"), newName={"fileName": " demo vae "})
        self.assertEqual({"fileName": "demo vae", "tag": "krea-2", "baseModel": ""}, request.new_name)


if __name__ == "__main__":
    unittest.main()
