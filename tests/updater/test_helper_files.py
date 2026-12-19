"""A helper file in another model's listing (a VAE, a LoRA for the text encoder) has no releases of its own."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from comfy_updater.file_roles import is_helper_file
from comfy_updater.jobs import _group_items_by_model, _in_mode
from comfy_updater.sidecar import info_sidecar_path, read_json, write_json
from comfy_updater.updater_service import UpdaterService

MAIN_SHA = "ab" * 32
NEW_MAIN_SHA = "ac" * 32
HELPER_SHA = "cd" * 32


def _file(name, kind, sha, primary=None):
    return {"id": 1, "name": name, "type": kind, "primary": primary, "hashes": {"SHA256": sha.upper()}}


def _version(version_id, date, main_sha, helper_type="Other"):
    return {
        "id": version_id,
        "modelId": 7,
        "name": f"v{version_id}",
        "publishedAt": date,
        "baseModel": "Ideogram 4.0",
        "model": {"name": "Ideogram 4.6", "type": "Checkpoint"},
        "images": [],
        "files": [
            _file("ideogram_int8.safetensors", "Diffusion Model", main_sha, primary=True),
            _file("magic_prompt_lora.safetensors", helper_type, HELPER_SHA),
        ],
    }


class _Client:
    """One checkpoint listing with two releases, each with the same helper beside the model."""

    def __init__(self, helper_type="Other"):
        self.old = _version(10, "2026-12-10T00:00:00Z", MAIN_SHA, helper_type)
        self.new = _version(11, "2026-12-11T00:00:00Z", NEW_MAIN_SHA, helper_type)

    def get_model_versions_for_model(self, model_id):  # noqa: ARG002
        return "maker", [self.new, self.old], False

    def get_version_by_hash(self, sha256_hash, raise_on_error=False):  # noqa: ARG002
        return dict(self.old, files=[dict(entry, hashes=dict(entry["hashes"])) for entry in self.old["files"]])

    def model_stats(self, model_id):  # noqa: ARG002
        return {}

    def model_page_url(self, model_id):
        return f"https://civitai.red/models/{model_id}"

    def version_page_url(self, model_id, version_id):
        return f"https://civitai.red/models/{model_id}?modelVersionId={version_id}"


class HelperRuleTests(unittest.TestCase):
    files = [_file("main", "Diffusion Model", MAIN_SHA, primary=True), _file("helper", "Other", HELPER_SHA)]

    def test_a_lora_beside_a_checkpoint_is_a_helper(self) -> None:
        self.assertTrue(is_helper_file("lora", "Checkpoint", self.files, HELPER_SHA))

    def test_a_vae_or_text_encoder_file_in_a_checkpoint_listing_is_a_helper(self) -> None:
        files = [_file("main", "Model", MAIN_SHA, primary=True), _file("vae", "VAE", HELPER_SHA)]
        self.assertTrue(is_helper_file("vae", "Checkpoint", files, HELPER_SHA))

    def test_a_variant_its_creator_typed_other_is_still_the_model(self) -> None:
        # Lustify's int8 build is uploaded as "Other" beside the bf16 one.
        self.assertFalse(is_helper_file("unet", "Checkpoint", self.files, HELPER_SHA))

    def test_a_lora_that_is_the_model_of_a_mistyped_listing_is_no_helper(self) -> None:
        self.assertFalse(is_helper_file("lora", "Checkpoint", self.files, MAIN_SHA))

    def test_a_file_the_version_no_longer_lists_is_the_model_unless_it_is_a_vae(self) -> None:
        self.assertFalse(is_helper_file("lora", "Checkpoint", self.files, "ef" * 32))
        self.assertTrue(is_helper_file("vae", "Checkpoint", self.files, "ef" * 32))

    def test_a_file_in_a_listing_of_its_own_type_is_no_helper(self) -> None:
        negative = [_file("neg", "Negative", HELPER_SHA, primary=True)]
        self.assertFalse(is_helper_file("embedding", "TextualInversion", negative, HELPER_SHA))
        self.assertFalse(is_helper_file("vae", "VAE", [_file("vae", "VAE", HELPER_SHA)], HELPER_SHA))

    def test_an_unknown_listing_or_folder_type_is_no_helper(self) -> None:
        for listing_type in (None, "", 3):
            self.assertFalse(is_helper_file("lora", listing_type, self.files, HELPER_SHA))
        self.assertFalse(is_helper_file("upscaler", "Checkpoint", self.files, HELPER_SHA))

    def test_damaged_file_lists_are_survived(self) -> None:
        for files in (None, {}, [None, {"hashes": None}, {"hashes": {"SHA256": 5}}]):
            self.assertFalse(is_helper_file("lora", "Checkpoint", files, HELPER_SHA))


class HelperCheckTests(unittest.TestCase):
    def _check(self, sha, model_type, *, with_info=True, client=None):
        client = client or _Client()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "mine.safetensors"
            path.write_bytes(b"weights")
            if with_info:
                mine = next(f for f in client.old["files"] if f["hashes"]["SHA256"] == sha.upper())
                write_json(info_sidecar_path(path), {**client.old, "files": [mine]})
            with patch("comfy_updater.updater_service.sha256_file", return_value=sha):
                item = UpdaterService(None)._process_one(
                    client=client,
                    model_path=path,
                    model_type=model_type,
                    mode="check",
                    refetch_metadata=False,
                    force_rehash=False,
                )
            return item, read_json(info_sidecar_path(path))

    def test_the_listings_new_release_is_not_offered_for_a_helper(self) -> None:
        item, _info = self._check(HELPER_SHA, "lora")
        self.assertEqual("ok", item["status"])
        self.assertTrue(item["helperFile"])
        self.assertFalse(item["hasUpdate"])
        self.assertEqual("", item["latestVersionId"])
        self.assertEqual([], item["remoteVersions"])
        self.assertEqual("2026-12-10T00:00:00Z", item["localVersionDate"])

    def test_the_model_itself_is_still_offered_it(self) -> None:
        item, _info = self._check(MAIN_SHA, "unet")
        self.assertNotIn("helperFile", item)
        self.assertTrue(item["hasUpdate"])
        self.assertEqual("11", item["latestVersionId"])

    def test_a_helper_found_by_its_hash_alone_is_one_too(self) -> None:
        item, _info = self._check(HELPER_SHA, "lora", with_info=False)
        self.assertTrue(item["helperFile"])
        self.assertFalse(item["hasUpdate"])

    def test_the_info_file_of_a_found_file_names_that_file_first(self) -> None:
        # The hash went onto the release's first file, so a helper's info file described the checkpoint.
        _item, info = self._check(HELPER_SHA, "lora", with_info=False)
        self.assertEqual(
            [("magic_prompt_lora.safetensors", HELPER_SHA), ("ideogram_int8.safetensors", MAIN_SHA.upper())],
            [(entry["name"], entry["hashes"]["SHA256"]) for entry in info["files"]],
        )


class HelperCardTests(unittest.TestCase):
    def _row(self, name, model_type, version_id, date, *, helper=False):
        row = {
            "modelId": "7",
            "modelName": "MiniMax H3",
            "modelType": model_type,
            "modelPath": f"C:\\models\\{name}.safetensors",
            "baseModel": "MiniMax H3",
            "localVersionId": version_id,
            "localVersionName": f"v{version_id}",
            "localVersionDate": date,
            "status": "ok",
            "remoteVersions": []
            if helper
            else [
                {"versionId": "11", "versionName": "v11", "versionDate": "2026-12-11T00:00:00Z"},
                {"versionId": "10", "versionName": "v10", "versionDate": "2026-12-10T00:00:00Z"},
            ],
        }
        if helper:
            row["helperFile"] = True
        return row

    def test_a_helper_alone_is_in_neither_updates_nor_issues(self) -> None:
        (card,) = _group_items_by_model([self._row("vae", "vae", "10", "2026-12-10T00:00:00Z", helper=True)])
        self.assertTrue(card["helperFile"])
        self.assertEqual("7", card["modelId"])
        self.assertFalse(_in_mode(card, "updates", False))
        self.assertFalse(_in_mode(card, "issues", False))

    def test_a_helper_of_the_new_release_does_not_hide_that_release_from_the_model(self) -> None:
        helper = self._row("vae", "vae", "11", "2026-12-11T00:00:00Z", helper=True)
        model = self._row("h3", "unet", "10", "2026-12-10T00:00:00Z")
        for rows in ([helper, model], [model, helper]):
            cards = {card["modelType"]: card for card in _group_items_by_model(rows)}
            self.assertEqual({"unet", "vae"}, set(cards))
            self.assertEqual(["11"], [version["versionId"] for version in cards["unet"]["newVersions"]])
            self.assertEqual([model["modelPath"]], [row["modelPath"] for row in cards["unet"]["localVersions"]])
            self.assertFalse(cards["unet"]["helperFile"])


if __name__ == "__main__":
    unittest.main()
