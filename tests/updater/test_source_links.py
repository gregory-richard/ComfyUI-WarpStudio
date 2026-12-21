"""A file's source: found by hash on Civitai and Hugging Face, chosen, and kept by later scans."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from comfy_updater import source_links
from comfy_updater.fallback_types import SourceUnavailable
from comfy_updater.hashing import HashingCancelled
from comfy_updater.sidecar import info_sidecar_path, preview_sidecar_path, read_json, write_json
from comfy_updater.source_links import _swap_preview, hf_file_url
from comfy_updater.updater_service import UpdaterService


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeCivitai:
    """Civitai with a repost answering the hash lookup and the official listing found by name."""

    def __init__(self, sha: str) -> None:
        self.sha = sha
        self.calls: list[str] = []
        mine = {"name": "official.safetensors", "hashes": {"SHA256": sha.upper()}}
        self.repost = {"id": 10, "modelId": 1, "name": "2.1", "baseModel": "Qwen 2",
                       "files": [{"name": "repost.safetensors", "hashes": {"SHA256": sha.upper()}}]}
        self.official = {"id": 20, "modelId": 2, "name": "v2.1", "baseModel": "Qwen 2.1",
                         "files": [{"name": "vae.safetensors", "hashes": {"SHA256": "AB" * 32}}, mine]}

    def get_version_by_hash(self, sha256, raise_on_error=False):  # noqa: ARG002
        self.calls.append("by-hash")
        return dict(self.repost) if sha256.lower() == self.sha else None

    def get_version(self, version_id, raise_on_error=False):  # noqa: ARG002
        self.calls.append(f"version {version_id}")
        return {"20": dict(self.official), "10": dict(self.repost)}.get(str(version_id))

    def get_model(self, model_id, raise_on_error=False):  # noqa: ARG002
        models = {
            "1": {"id": 1, "name": "Qwen Image 2.1", "creator": {"username": "8stepmafia"},
                  "modelVersions": [{**self.repost, "files": []}]},  # Civitai lists it without its files
            "2": {"id": 2, "name": "Qwen Image 2.1", "creator": {"username": "CivitaiOfficial"}, "modelVersions": [self.official]},
        }
        return models.get(str(model_id))

    def search_models(self, query, limit=20):  # noqa: ARG002
        return [self.get_model(2)]

    def get_model_versions_for_model(self, model_id):  # noqa: ARG002
        return "someone", [], False

    def model_page_url(self, model_id, nsfw=False):  # noqa: ARG002
        return f"https://civitai.red/models/{model_id}"

    def version_page_url(self, model_id, version_id=None, nsfw=False):  # noqa: ARG002
        return f"https://civitai.red/models/{model_id}?modelVersionId={version_id}"

    def download_image_as_png(self, url, target):  # noqa: ARG002
        return False

    def model_stats(self, model_id):  # noqa: ARG002
        return {}


class FakeHf:
    def __init__(self, sha: str) -> None:
        self.sha = sha

    def get_json(self, url: str):
        if "/api/models/Comfy-Org/Qwen-Image-2.1" in url:
            return {
                "id": "Comfy-Org/Qwen-Image-2.1",
                "cardData": {"base_model": "Qwen/Qwen-Image-2.1"},
                "siblings": [
                    {"rfilename": "diffusion_models/qwen_int8.safetensors", "lfs": {"sha256": self.sha}},
                    {"rfilename": "vae/vae.safetensors", "lfs": {"sha256": "cd" * 32}},
                ],
            }
        if "/api/models?" in url:
            return [{"id": "Comfy-Org/Qwen-Image-2.1"}]
        raise SourceUnavailable("no such repo", status=404)

    def download(self, url, max_bytes=0):  # noqa: ARG002
        raise SourceUnavailable("no picture")


class ParseLinks(unittest.TestCase):
    def test_civitai_and_hugging_face_links(self) -> None:
        cases = {
            "https://civitai.com/models/2954443/qwen-image-21?modelVersionId=3352534":
                {"source": "civitai", "modelId": "2954443", "versionId": "3352534"},
            "civitai.red/models/2954443": {"source": "civitai", "modelId": "2954443", "versionId": ""},
            "https://civitai.com/api/v1/model-versions/3352534": {"source": "civitai", "modelId": "", "versionId": "3352534"},
            "https://huggingface.co/Comfy-Org/Qwen-Image-2.1":
                {"source": "huggingface", "repo": "Comfy-Org/Qwen-Image-2.1", "path": ""},
            "https://huggingface.co/Comfy-Org/Qwen-Image-2.1/blob/main/vae/a b.safetensors":
                {"source": "huggingface", "repo": "Comfy-Org/Qwen-Image-2.1", "path": "vae/a b.safetensors"},
            # As a browser copies it, and as the dialog's own matches link it.
            hf_file_url("Comfy-Org/Qwen-Image-2.1", "vae/ä b (1)+.safetensors"):
                {"source": "huggingface", "repo": "Comfy-Org/Qwen-Image-2.1", "path": "vae/ä b (1)+.safetensors"},
        }
        for url, expected in cases.items():
            self.assertEqual(expected, source_links.parse_source_url(url), url)
        for bad in ("", "https://example.com/models/1", "https://huggingface.co/spaces/a/b", "https://civitai.com/user/x"):
            self.assertIsNone(source_links.parse_source_url(bad), bad)


class FindAndLink(unittest.TestCase):
    def setUp(self) -> None:
        self.sha = _sha(b"weights")
        self.civitai = FakeCivitai(self.sha)
        self.hf = FakeHf(self.sha)

    def test_finds_the_same_file_on_civitai_and_hugging_face(self) -> None:
        terms = source_links.search_terms("8stepmafia - qwen image 2.1 - v2.1 int8 (qwen-2.1).safetensors", None)
        self.assertEqual(["qwen image 2.1"], terms)
        found = source_links.civitai_matches(self.civitai, self.sha, terms)
        self.assertEqual({"10", "20"}, {m["versionId"] for m in found})
        repos = source_links.hf_repo_guesses(self.hf, terms, ["Repost From Huggingface https://huggingface.co/Qwen/Qwen-Image-2.1"], [])
        self.assertEqual("Qwen/Qwen-Image-2.1", repos[0])
        self.assertIn("Comfy-Org/Qwen-Image-2.1", repos)
        on_hf = source_links.hf_matches(self.hf, self.sha, repos)
        self.assertEqual(["diffusion_models/qwen_int8.safetensors"], [m["file"] for m in on_hf])
        self.assertEqual("Qwen 2.1", on_hf[0]["baseModel"])

    def test_a_civitai_version_without_the_file_is_refused(self) -> None:
        with self.assertRaises(source_links.LinkRefused):
            source_links.civitai_info(FakeCivitai(_sha(b"other")), {"versionId": "20"}, self.sha, "")

    def test_a_civitai_link_puts_the_file_first_and_marks_the_choice(self) -> None:
        info = source_links.civitai_info(self.civitai, {"modelId": "2", "versionId": ""}, self.sha, "u")
        self.assertEqual(20, info["id"])
        self.assertEqual("official.safetensors", info["files"][0]["name"])
        self.assertEqual("civitai", info["extensions"]["linked"]["source"])

    def test_a_hugging_face_file_with_other_bytes_is_refused(self) -> None:
        with self.assertRaises(source_links.LinkRefused):
            source_links.hf_info(self.hf, {"repo": "Comfy-Org/Qwen-Image-2.1", "path": "vae/vae.safetensors"}, self.sha, "m")

    def test_a_hugging_face_link_is_written_like_a_find_there(self) -> None:
        info, _image = source_links.hf_info(self.hf, {"repo": "Comfy-Org/Qwen-Image-2.1", "path": ""}, self.sha, "m")
        self.assertEqual(("", ""), (info["id"], info["modelId"]))
        self.assertEqual("Comfy-Org", info["creator"]["username"])
        self.assertEqual("huggingface", info["extensions"]["fallback"]["source"])
        self.assertEqual(self.sha, info["extensions"]["linked"]["sha256"])


class ScansKeepTheChoice(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.model = Path(self.tmp.name) / "qwen (qwen-2.1).safetensors"
        self.model.write_bytes(b"weights")
        self.sha = _sha(b"weights")
        self.info_path = info_sidecar_path(self.model)
        self.civitai = FakeCivitai(self.sha)

    def _scan(self, *, force_rehash: bool, refetch: bool = True) -> dict:
        return UpdaterService(None)._process_one(
            client=self.civitai, model_path=self.model, model_type="unet", mode="scan",
            refetch_metadata=refetch, force_rehash=force_rehash,
        )

    def test_force_rehash_keeps_the_listing_of_an_unchanged_file(self) -> None:
        write_json(self.info_path, source_links.civitai_info(self.civitai, {"versionId": "20"}, self.sha, "u"))
        item = self._scan(force_rehash=True)
        info = read_json(self.info_path)
        self.assertEqual("20", str(item["localVersionId"]))
        self.assertNotIn("by-hash", self.civitai.calls)
        self.assertEqual("official.safetensors", info["files"][0]["name"])
        self.assertEqual("civitai", info["extensions"]["linked"]["source"])

    def test_a_changed_file_is_identified_again(self) -> None:
        write_json(self.info_path, source_links.civitai_info(self.civitai, {"versionId": "20"}, self.sha, "u"))
        self.model.write_bytes(b"new weights")
        self.civitai.sha = _sha(b"new weights")
        item = self._scan(force_rehash=True)
        self.assertEqual("10", str(item["localVersionId"]))

    def test_a_source_chosen_off_civitai_is_not_replaced_by_the_hash_lookup(self) -> None:
        info, _ = source_links.hf_info(FakeHf(self.sha), {"repo": "Comfy-Org/Qwen-Image-2.1", "path": ""}, self.sha, "m")
        write_json(self.info_path, info)
        for force in (False, True):
            item = self._scan(force_rehash=force)
            self.assertEqual("not_found", item["status"])
            self.assertEqual("huggingface", item["fallbackSource"])
        self.assertNotIn("by-hash", self.civitai.calls)
        self.assertEqual(info, read_json(self.info_path))

    def test_a_refetch_keeps_the_choice_and_the_hash(self) -> None:
        write_json(self.info_path, source_links.civitai_info(self.civitai, {"versionId": "20"}, self.sha, "u"))
        self._scan(force_rehash=False)
        info = read_json(self.info_path)
        self.assertEqual(20, info["id"])
        self.assertEqual(self.sha.upper(), info["files"][0]["hashes"]["SHA256"].upper())
        self.assertEqual("civitai", info["extensions"]["linked"]["source"])


if __name__ == "__main__":
    unittest.main()


class SourceRoutes(unittest.TestCase):
    """The two routes end to end, with Civitai and Hugging Face faked."""

    def setUp(self) -> None:
        from unittest import mock

        from comfy_updater.config_store import ConfigStore
        from comfy_updater.constants import CACHE_SCHEMA_VERSION
        from comfy_updater.jobs import JobManager
        from comfy_updater import routes as routes_module
        from test_archive_routes import _Routes

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.model = root / "unet" / "qwen (qwen-2.1).safetensors"
        self.model.parent.mkdir()
        self.model.write_bytes(b"weights")
        self.sha = _sha(b"weights")
        write_json(info_sidecar_path(self.model), dict(FakeCivitai(self.sha).repost))
        self.config = ConfigStore(root / "data")
        write_json(
            self.config.data_dir / "last_check.json",
            {
                "schemaVersion": CACHE_SCHEMA_VERSION,
                "checkedAt": "2026-11-20T10:00:00+00:00",
                "summary": {"mode": "check", "total": 1},
                "items": [{"modelPath": str(self.model), "filePath": str(self.model), "modelType": "unet", "lastCheckedAt": "2026-11-20T10:00:00+00:00"}],
            },
        )
        self.routes = _Routes()
        self.jobs = JobManager()
        routes_module._register_source_routes(self.routes, self.config, self.jobs)
        civitai = FakeCivitai(self.sha)
        patches = [
            mock.patch.object(routes_module, "CivitaiClient", lambda **kwargs: civitai),
            mock.patch.object(routes_module, "FallbackHttp", lambda **kwargs: FakeHf(self.sha)),
            mock.patch.object(routes_module, "folder_roots", lambda kind: [self.model.parent]),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, path: str, payload: dict):
        import asyncio
        import json

        from test_archive_routes import _Request

        response = asyncio.run(self.routes.handlers[("POST", path)](_Request("POST", payload)))
        return response.status, json.loads(response.text)

    def test_find_then_link_from_a_gallery_card(self) -> None:
        target = {"name": self.model.name, "kind": "diffusion_models"}
        status, body = self.call("/warp-studio/updater/sources/find", target)
        self.assertEqual(200, status, body)
        self.assertEqual(["10", "20"], sorted(m.get("versionId", "") for m in body["matches"] if m["source"] == "civitai"))
        self.assertTrue(next(m for m in body["matches"] if m.get("versionId") == "10")["current"])
        self.assertIn("huggingface", {m["source"] for m in body["matches"]})

        url = "https://civitai.red/models/2?modelVersionId=20"
        status, body = self.call("/warp-studio/updater/sources/link", {**target, "url": url})
        self.assertEqual(200, status, body)
        self.assertEqual("20", str(body["item"]["localVersionId"]))
        # Linked, not downloaded: the row keeps its check's stamp.
        self.assertEqual("2026-11-20T10:00:00+00:00", body["item"]["lastCheckedAt"])
        self.assertEqual(20, read_json(info_sidecar_path(self.model))["id"])

    def test_a_link_to_a_listing_without_the_file_is_refused(self) -> None:
        target = {"name": self.model.name, "kind": "diffusion_models", "url": "https://huggingface.co/Comfy-Org/Qwen-Image-2.1/blob/main/vae/vae.safetensors"}
        status, body = self.call("/warp-studio/updater/sources/link", target)
        self.assertEqual(400, status)
        self.assertIn("not your file", body["error"])
        self.assertEqual(10, read_json(info_sidecar_path(self.model))["id"])


    def test_a_preview_that_is_open_elsewhere_keeps_the_link(self) -> None:
        # Windows refuses to replace a file another program shows.
        preview = preview_sidecar_path(self.model)
        preview.write_bytes(b"old picture")
        tmp = preview.with_suffix(".tmp.png")
        tmp.write_bytes(b"new picture")
        with mock.patch.object(Path, "replace", side_effect=PermissionError(5, "in use")):
            with self.assertLogs("comfy_updater.source_links", "WARNING"):
                _swap_preview(tmp, preview)
        self.assertEqual(b"old picture", preview.read_bytes())
        self.assertFalse(tmp.exists())

    def test_an_info_file_that_cannot_be_written_says_so(self) -> None:
        target = {"name": self.model.name, "kind": "diffusion_models", "url": "https://civitai.red/models/2?modelVersionId=20"}
        with mock.patch("comfy_updater.source_links.write_json", side_effect=PermissionError(13, "denied")):
            status, body = self.call("/warp-studio/updater/sources/link", target)
        self.assertEqual(500, status)
        self.assertIn("could not be saved", body["error"])
        self.assertIsNone(self.jobs.get_active())

    def test_a_file_the_check_hashed_is_not_read_again(self) -> None:
        from comfy_updater import routes as routes_module
        from comfy_updater.hashing import HashCache

        hashes = HashCache(self.config.data_dir)
        hashes.sha256(self.model, lambda: "ab" * 32)
        hashes.save()
        with mock.patch.object(routes_module, "sha256_file", side_effect=AssertionError("read again")):
            status, body = self.call("/warp-studio/updater/sources/find", {"name": self.model.name, "kind": "diffusion_models"})
        self.assertEqual((200, "ab" * 32), (status, body["sha256"]))

    def test_a_closed_dialog_stops_the_hashing(self) -> None:
        from comfy_updater import routes as routes_module

        with mock.patch.object(routes_module, "sha256_file", side_effect=HashingCancelled("x")) as hashed:
            status, _body = self.call("/warp-studio/updater/sources/find", {"name": self.model.name, "kind": "diffusion_models"})
        self.assertEqual(409, status)
        # The handler has returned, so whatever still runs is told to stop.
        self.assertTrue(hashed.call_args.kwargs["should_stop"]())


class HfBaseFromTheRepo(unittest.TestCase):
    def test_a_base_models_own_repo_is_named_by_its_id(self) -> None:
        from comfy_updater.source_links import _hf_base

        self.assertEqual("Flux.2 Klein 9B", _hf_base({"id": "black-forest-labs/FLUX.2-klein-9b-fp8", "cardData": {}}))
        self.assertEqual("Qwen 2.1", _hf_base({"id": "Qwen/Qwen-Image-2.1"}))
        # A card's base wins over the name; a name no type knows says nothing.
        self.assertEqual("Qwen 2.1", _hf_base({"id": "x/FLUX.2-klein-9b", "cardData": {"base_model": "Qwen/Qwen-Image-2.1"}}))
        self.assertEqual("", _hf_base({"id": "someone/my-vae-collection"}))
        # Civitai's spelling, as an info file has it.
        self.assertEqual("ZImageTurbo", _hf_base({"id": "Comfy-Org/Z-Image-Turbo"}))
        self.assertEqual("Flux.2 D", _hf_base({"id": "black-forest-labs/FLUX.2-dev"}))

    def test_flux_3_image_klein_is_klein_not_the_online_flux_3(self) -> None:
        from comfy_updater.source_links import _hf_base

        # BFL writes "FLUX 3 Image Klein": the word "Image" hid Klein, and the
        # shorter "Flux 3" named the online-only model, which no file can be.
        self.assertEqual("Flux.3 Klein", _hf_base({"id": "black-forest-labs/flux-3-image-klein-comfy"}))
        self.assertEqual("Flux.3 Klein", _hf_base({"id": "black-forest-labs/flux-3-image-klein"}))
        self.assertEqual("Flux.3 Klein-base", _hf_base({"id": "black-forest-labs/flux-3-image-klein-base"}))
        self.assertEqual("Flux.3 Klein", _hf_base({"id": "ml-resources/flux-3-image-klein-comfy"}))
        self.assertEqual("", _hf_base({"id": "someone/flux-3-prompts"}))
        # "Image" stays where it names a type of its own.
        self.assertEqual("MiniMax H3 Image", _hf_base({"id": "Comfy-Org/MiniMax-H3-Image"}))


class SourceRoutesBusy(SourceRoutes):
    def test_no_link_while_a_job_runs(self) -> None:
        import threading

        release = threading.Event()
        self.addCleanup(release.set)
        job = self.jobs.start("check-updates", lambda progress, item, control: release.wait(5) or ({}, []))
        self.assertIsNotNone(job)
        target = {"name": self.model.name, "kind": "diffusion_models", "url": "https://civitai.red/models/2?modelVersionId=20"}
        status, body = self.call("/warp-studio/updater/sources/link", target)
        self.assertEqual(409, status, body)
        self.assertEqual(10, read_json(info_sidecar_path(self.model))["id"])
