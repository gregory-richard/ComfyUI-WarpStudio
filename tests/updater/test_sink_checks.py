"""Each file and network action checks its own input, right where it acts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from comfy_updater.civitai_client import CivitaiClient, CivitaiRequestError, _refuse_foreign_redirect
from comfy_updater.jobs import JobManager
from comfy_updater.model_actions import OUTSIDE_FOLDERS_ERROR, delete_model
from comfy_updater.model_download import DownloadError
from comfy_updater.naming_model_download import NAMING_MODEL_URL, download_naming_model

FOREIGN = ("https://evil.example/a.png", "http://civitai.red/x", "file:///C:/Windows/win.ini", "https://civitai.red@evil.example/")


class _Control:
    def should_stop(self) -> bool:
        return False


class DeleteChecksItsFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.models = self.root / "models"
        self.elsewhere = self.root / "Startup"
        self.models.mkdir()
        self.elsewhere.mkdir()
        self.trashed: list = []

    def delete(self, weights, within):
        return delete_model(
            weights,
            within=within,
            trash=self.trashed.append,
            job_manager=JobManager(),
            data_dir=self.root / "data",
        )

    def test_a_file_outside_the_given_folders_is_never_touched(self) -> None:
        weights = self.elsewhere / "x.safetensors"
        weights.write_bytes(b"w")
        with self.assertRaises(DownloadError) as caught:
            self.delete(weights, [self.models])
        self.assertEqual(OUTSIDE_FOLDERS_ERROR, str(caught.exception))
        self.assertEqual([], self.trashed)

    def test_a_way_out_of_the_folder_is_refused(self) -> None:
        weights = self.elsewhere / "x.safetensors"
        weights.write_bytes(b"w")
        with self.assertRaises(DownloadError):
            self.delete(self.models / ".." / "Startup" / "x.safetensors", [self.models])
        self.assertEqual([], self.trashed)

    def test_a_file_inside_goes(self) -> None:
        weights = self.models / "sub" / "x.safetensors"
        weights.parent.mkdir()
        weights.write_bytes(b"w")

        def trash(path):
            self.trashed.append(path)
            Path(path).unlink()

        result = delete_model(
            weights, within=[self.models], trash=trash, job_manager=JobManager(), data_dir=self.root / "data"
        )
        self.assertEqual(["x.safetensors"], result["removed"])


class CivitaiClientChecksItsUrlsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = CivitaiClient(api_key="secret", timeout_seconds=5, max_retries=0)
        self.client.session = mock.MagicMock()
        self.client.session.get.side_effect = AssertionError("nothing may be fetched")

    def test_downloads_refuse_anything_but_civitai_over_https(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for url in FOREIGN:
                with self.subTest(url=url):
                    self.assertFalse(self.client.download_file(url, Path(tmp) / "p.png"))
                    self.assertIsNone(self.client._download_bytes(url, 100))

    def test_api_calls_refuse_anything_but_civitai_over_https(self) -> None:
        for url in FOREIGN:
            with self.subTest(url=url):
                self.assertIsNone(self.client._get_json(url))
                with self.assertRaises(CivitaiRequestError):
                    self.client._get_json(url, raise_on_error=True)

    def test_api_calls_refuse_redirects_off_civitai(self) -> None:
        response = mock.MagicMock(ok=True, status_code=200)
        response.json.return_value = {"items": []}
        self.client.session.get.side_effect = None
        self.client.session.get.return_value = response

        self.assertEqual({"items": []}, self.client._get_json("https://civitai.red/api/v1/models/1"))

        hooks = self.client.session.get.call_args.kwargs.get("hooks") or {}
        self.assertIs(_refuse_foreign_redirect, hooks.get("response"))


class NamingModelDownloadChecksItsUrlTests(unittest.TestCase):
    def test_only_the_naming_models_own_address_is_fetched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for url in ("https://evil.example/x.safetensors", "http://huggingface.co/x", NAMING_MODEL_URL.replace("https", "http")):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    download_naming_model(
                        Path(tmp),
                        url=url,
                        http_get=mock.MagicMock(side_effect=AssertionError("fetched")),
                        progress=lambda *a: None,
                        control=_Control(),
                    )


if __name__ == "__main__":
    unittest.main()
