from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from comfy_updater import path_resolver
from comfy_updater.config_store import ConfigStore
from comfy_updater.constants import SUPPORTED_MODEL_EXTENSIONS
from comfy_updater.path_resolver import list_model_files
from comfy_updater.sidecar import (
    SIDECAR_ERROR_INVALID_ENCODING,
    SIDECAR_ERROR_INVALID_JSON,
    SIDECAR_ERROR_SAFETENSORS,
    SIDECAR_ERROR_TOO_LARGE,
    read_data_file,
    read_json,
    read_json_diagnostic,
    write_json,
)


class SidecarDiscoveryTests(unittest.TestCase):
    def test_sidecar_setting_defaults_true_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            store = ConfigStore(data_dir)
            self.assertTrue(store.get()["treatSidecarsAsInstalled"])

            store.update({"treatSidecarsAsInstalled": False})

            self.assertFalse(ConfigStore(data_dir).get()["treatSidecarsAsInstalled"])

    def test_valid_orphan_sidecar_is_discovered_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            info_path = root / "tracked.civitai.info"
            preview_path = root / "tracked.preview.png"
            write_json(info_path, {"id": 456, "modelId": 123})
            preview_path.write_bytes(b"preview")

            files = list_model_files({"lora": [root]}, include_sidecar_only=True)

            self.assertEqual(1, len(files))
            self.assertEqual(info_path, files[0]["path"])
            self.assertEqual(info_path, files[0]["infoPath"])
            self.assertEqual(preview_path, files[0]["previewPath"])
            self.assertEqual(root / "tracked.safetensors", files[0]["filePath"])
            self.assertTrue(files[0]["metadataOnly"])

    def test_file_path_points_at_weights_not_the_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            write_json(
                root / "quant.v2.civitai.info",
                {
                    "id": 456,
                    "modelId": 123,
                    "files": [
                        {"name": "notes.zip", "type": "Training Data"},
                        {"name": "Original_Name.GGUF", "type": "Model", "primary": True},
                    ],
                },
            )
            weights = root / "saved.safetensors"
            weights.write_bytes(b"model")

            files = {entry["path"].name: entry for entry in list_model_files({"unet": [root]}, include_sidecar_only=True)}

            self.assertEqual(root / "quant.v2.gguf", files["quant.v2.civitai.info"]["filePath"])
            self.assertEqual(weights, files["saved.safetensors"]["filePath"])

    def test_saved_results_are_not_held_to_the_sidecar_size_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "last_check.json"
            write_json(cache_path, {"items": ["x" * 64]})
            with patch("comfy_updater.sidecar._MAX_JSON_BYTES", 16):
                self.assertIsNone(read_json(cache_path))
                self.assertEqual({"items": ["x" * 64]}, read_data_file(cache_path))

    def test_the_files_listed_are_rglobs_in_the_same_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir).resolve()
            root, elsewhere = tmp / "loras", tmp / "elsewhere"
            for name in (
                "b.safetensors", "A.SafeTensors", "a2.civitai.info", "Z.CIVITAI.INFO", "a.preview.png", "a.txt",
                "x.safetensors.part", ".safetensors", ".hidden/h.safetensors", "Pony/b.ckpt", "Pony/A.pt",
                "Pony/deep/er/c.gguf", "ill/a.safetensors", "ill 2/a.safetensors", "ill.v2/a.safetensors",
                "folder.safetensors/in it.safetensors", "\u00c9t\u00e9/\u00e9.safetensors", "empty/readme.md",
            ):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
            (elsewhere / "sub").mkdir(parents=True)
            (elsewhere / "far.safetensors").write_bytes(b"x")
            (elsewhere / "sub" / "farther.safetensors").write_bytes(b"x")
            junction = self._try(self._junction, elsewhere, root / "junction")
            self._try(self._junction, tmp / "gone", root / "dead junction")
            links = self._try(os.symlink, elsewhere, root / "linked folder", target_is_directory=True)
            self._try(os.symlink, elsewhere / "far.safetensors", root / "linked.safetensors")
            self._try(os.symlink, tmp / "gone.safetensors", root / "broken.safetensors")

            listed = [
                (entry["path"], entry["modelType"])
                for entry in list_model_files({"lora": [root, root / "Pony"], "unet": [root / "Pony"]})
            ]
            expected = [
                (path, model_type)
                for model_type, top in (("lora", root), ("lora", root / "Pony"), ("unet", root / "Pony"))
                for path in sorted(top.rglob("*"), key=path_resolver._listing_order)
                if path.is_file() and path.suffix.lower() in SUPPORTED_MODEL_EXTENSIONS
            ]
            self.assertEqual(expected, listed)
            self.assertEqual([str(path) for path, _type in expected], [str(path) for path, _type in listed])
            names = {path.relative_to(root).as_posix() for path, _type in listed}
            self.assertIn("folder.safetensors/in it.safetensors", names)
            self.assertEqual(junction, "junction/sub/farther.safetensors" in names)
            self.assertEqual(links, "linked.safetensors" in names)
            self.assertFalse(names & {"linked folder/far.safetensors", "broken.safetensors", "folder.safetensors"})

    @staticmethod
    def _junction(target: Path, link: Path) -> None:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))

    @staticmethod
    def _try(make, *args, **kwargs) -> bool:
        """Make a link where this system can (junctions on Windows, symbolic links with the right to)."""
        try:
            make(*args, **kwargs)
        except (ImportError, OSError, NotImplementedError):
            return False
        return True

    def test_sidecar_only_discovery_can_be_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            write_json(root / "tracked.civitai.info", {"id": 456, "modelId": 123})

            files = list_model_files({"lora": [root]}, include_sidecar_only=False)

            self.assertEqual([], files)

    def test_invalid_sidecars_and_preview_only_files_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "broken.civitai.info").write_text("{", encoding="utf-8")
            (root / "binary.civitai.info").write_bytes(b"{\x8f}")
            write_json(root / "missing-version.civitai.info", {"modelId": 123})
            write_json(root / "missing-model.civitai.info", {"id": 456})
            (root / "preview.preview.png").write_bytes(b"preview")
            warnings = []

            files = list_model_files(
                {"checkpoint": [root]}, include_sidecar_only=True, sidecar_warnings=warnings
            )

            self.assertEqual([], files)
            self.assertEqual(
                {SIDECAR_ERROR_INVALID_ENCODING, SIDECAR_ERROR_INVALID_JSON},
                {warning["code"] for warning in warnings},
            )

    def test_non_object_json_sidecar_is_classified_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "list.civitai.info").write_text('[{"id": 456}]', encoding="utf-8")
            (root / "string.civitai.info").write_text('"just text"', encoding="utf-8")
            warnings = []

            files = list_model_files(
                {"lora": [root]}, include_sidecar_only=True, sidecar_warnings=warnings
            )

            self.assertEqual([], files)
            self.assertEqual(2, len(warnings))
            self.assertEqual(
                {SIDECAR_ERROR_INVALID_JSON},
                {warning["code"] for warning in warnings},
            )

    def test_legacy_unicode_sidecars_are_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            payload = '{"id": 456, "modelId": 123}'
            for index, encoding in enumerate(("utf-8-sig", "utf-16", "utf-32")):
                (root / f"tracked-{index}.civitai.info").write_text(payload, encoding=encoding)

            files = list_model_files({"lora": [root]}, include_sidecar_only=True)

            self.assertEqual(3, len(files))

    def test_oversized_sidecar_is_classified(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            info_path = Path(tmpdir) / "oversized.civitai.info"
            write_json(info_path, {"id": 456, "modelId": 123})

            with patch("comfy_updater.sidecar._MAX_JSON_BYTES", info_path.stat().st_size - 1):
                payload, error = read_json_diagnostic(info_path)

            self.assertIsNone(payload)
            self.assertEqual(SIDECAR_ERROR_TOO_LARGE, error)

    def test_misnamed_safetensors_sidecar_has_actionable_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            info_path = root / "model.civitai.info"
            header = b'{"tensor":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'
            info_path.write_bytes(len(header).to_bytes(8, "little") + header + b"\x00\x00\x00\x00")
            warnings = []

            files = list_model_files(
                {"checkpoint": [root]}, include_sidecar_only=True, sidecar_warnings=warnings
            )

            self.assertEqual([], files)
            self.assertEqual(1, len(warnings))
            self.assertEqual(SIDECAR_ERROR_SAFETENSORS, warnings[0]["code"])
            self.assertEqual(".safetensors", warnings[0]["suggestedExtension"])
            self.assertIn("Rename", warnings[0]["message"])

    def test_physical_weight_suppresses_matching_sidecar_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_path = root / "nested.name.safetensors"
            info_path = root / "nested.name.civitai.info"
            model_path.write_bytes(b"model")
            write_json(info_path, {"id": 456, "modelId": 123})

            files = list_model_files({"checkpoint": [root]}, include_sidecar_only=True)

            self.assertEqual(1, len(files))
            self.assertEqual(model_path, files[0]["path"])
            self.assertEqual(info_path, files[0]["infoPath"])
            self.assertFalse(files[0]["metadataOnly"])

    def test_files_are_listed_in_name_order_whatever_order_the_folder_lists_them(self) -> None:
        # Only NTFS lists a folder by name: ext4 lists it in hash order, exFAT and network
        # shares in their own. The listing must not depend on it.
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "sub").mkdir()
            (root / "Sub2").mkdir()
            for name in ("b.safetensors", "A.safetensors", "c.safetensors", "sub/a.safetensors", "Sub2/z.safetensors"):
                (root / name).write_bytes(b"weights")
            write_json(root / "x.civitai.info", {"id": 2, "modelId": 1})
            write_json(root / "sub" / "y.civitai.info", {"id": 4, "modelId": 3})
            real_rglob = Path.rglob

            def backwards_rglob(self, pattern):
                return iter(sorted(real_rglob(self, pattern), key=lambda path: str(path).lower(), reverse=True))

            with patch.object(Path, "rglob", backwards_rglob):
                files = list_model_files({"lora": [root]}, include_sidecar_only=True)

            self.assertEqual(
                [entry["path"].relative_to(root).as_posix() for entry in files],
                [
                    "A.safetensors", "b.safetensors", "c.safetensors", "sub/a.safetensors", "Sub2/z.safetensors",
                    "x.civitai.info", "sub/y.civitai.info",
                ],
            )


class WriteJsonTemporaryFileTests(unittest.TestCase):
    def test_a_write_leaves_no_temporary_file_beside_the_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "a.civitai.info"
            write_json(target, {"id": 1})
            self.assertEqual(["a.civitai.info"], sorted(path.name for path in Path(tmpdir).iterdir()))

    def test_a_failed_write_leaves_no_temporary_file_and_keeps_the_old_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "a.civitai.info"
            write_json(target, {"id": 1})
            with patch("comfy_updater.sidecar.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    write_json(target, {"id": 2})
            self.assertEqual(["a.civitai.info"], sorted(path.name for path in Path(tmpdir).iterdir()))
            self.assertEqual({"id": 1}, read_json(target))

    def test_two_writes_to_one_path_do_not_share_a_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "a.civitai.info"
            opened: list[str] = []
            real_open = open

            def recording_open(file, *args, **kwargs):
                opened.append(Path(file).name)
                return real_open(file, *args, **kwargs)

            with patch("comfy_updater.sidecar.open", recording_open, create=True):
                write_json(target, {"id": 1})
                write_json(target, {"id": 2})

            self.assertEqual(2, len(opened))
            self.assertEqual(2, len(set(opened)))
            self.assertTrue(all(name != "a.civitai.info" and name.endswith(".tmp") for name in opened))


if __name__ == "__main__":
    unittest.main()
