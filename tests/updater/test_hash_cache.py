"""The file hashes kept between runs: what is read again, what is saved when, and what is forgotten."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from comfy_updater import hashing, updater_service
from comfy_updater.config_store import ConfigStore
from comfy_updater.hashing import HASHES_FILENAME, HashCache, HashingCancelled, sha256_file
from comfy_updater.jobs import JobControl
from comfy_updater.path_identity import path_key
from comfy_updater.updater_service import UpdaterService


class _Reply:
    ok = False
    headers: dict = {}

    def __init__(self, status: int) -> None:
        self.status_code = status
        self.reason = "Reason"


class HashCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.data = self.tmp / "data"
        self.models = self.tmp / "models"
        self.models.mkdir()
        self.hashed: list[str] = []

    # --- a scan ---------------------------------------------------------------

    def scan(self, status: int = 401, *, control=None, **payload):
        """Fetch Metadata while Civitai answers ``status`` to everything."""
        store = ConfigStore(self.data)
        store.update({
            "useComfyPaths": False, "useExtraModelPaths": False, "customPaths": {"lora": [str(self.models)]},
            "requestDelayMs": 0, "maxRetries": 0, "fallbackHuggingFace": [],
        })

        def hash_file(path, *args, **kwargs):
            self.hashed.append(path.name)
            return sha256_file(path, *args, **kwargs)

        with mock.patch.object(updater_service, "sha256_file", side_effect=hash_file), \
                mock.patch.object(requests.Session, "get", lambda *_, **__: _Reply(status)), \
                mock.patch("builtins.print"):
            return UpdaterService(store).run_scan(
                {"modelTypes": ["lora"], **payload}, lambda *_: None, control=control
            )

    def write(self, *names: str) -> None:
        for name in names:
            path = self.models / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())

    def kept(self) -> dict:
        return json.loads((self.data / HASHES_FILENAME).read_text(encoding="utf-8"))["files"]

    def kept_names(self) -> list[str]:
        return sorted(Path(path).name for path in self.kept())

    def test_a_scan_civitai_refused_does_not_read_the_files_again(self) -> None:
        self.write("a.safetensors", "b.safetensors")
        _summary, items = self.scan(401)
        self.assertEqual(["error", "error"], [item["status"] for item in items])
        self.assertEqual(["a.safetensors", "b.safetensors"], self.hashed)
        # Nothing beside the models says Civitai doesn't know them.
        self.assertEqual(["a.safetensors", "b.safetensors"], sorted(p.name for p in self.models.iterdir()))

        _summary, items = self.scan(404)
        self.assertEqual(["not_found", "not_found"], [item["status"] for item in items])
        self.assertEqual(["a.safetensors", "b.safetensors"], self.hashed)
        info = json.loads((self.models / "a.civitai.info").read_text(encoding="utf-8"))
        self.assertEqual(
            sha256_file(self.models / "a.safetensors"), info["files"][0]["hashes"]["SHA256"].lower()
        )

    def test_a_changed_file_is_read_again(self) -> None:
        self.write("a.safetensors", "b.safetensors", "c.safetensors")
        self.scan()
        a, b = self.models / "a.safetensors", self.models / "b.safetensors"
        old = b.stat()
        a.write_bytes(b"longer than it was")
        os.utime(b, ns=(old.st_atime_ns, old.st_mtime_ns + 2_000_000_000))  # the same size
        self.hashed.clear()
        self.scan()
        self.assertEqual(["a.safetensors", "b.safetensors"], self.hashed)
        self.assertEqual(sha256_file(a), self.kept()[path_key(str(a))][2])

    def test_force_rehash_reads_every_file_and_keeps_the_new_hash(self) -> None:
        self.write("a.safetensors")
        self.scan()
        path = self.data / HASHES_FILENAME
        path.write_text(path.read_text(encoding="utf-8").replace(sha256_file(self.models / "a.safetensors"), "0" * 64))
        self.hashed.clear()
        self.scan(forceRehash=True)
        self.assertEqual(["a.safetensors"], self.hashed)
        self.scan()
        self.assertEqual(["a.safetensors"], self.hashed)
        self.assertEqual(sha256_file(self.models / "a.safetensors"), next(iter(self.kept().values()))[2])

    def test_a_stopped_or_failed_run_keeps_what_it_hashed(self) -> None:
        self.write("a.safetensors", "b.safetensors", "c.safetensors")
        control = JobControl("job")
        real = HashCache.sha256

        def stop_at_b(cache, path, compute, **kwargs):
            if path.name == "b.safetensors":
                control.cancel()
                raise HashingCancelled("x")
            return real(cache, path, compute, **kwargs)

        with mock.patch.object(HashCache, "sha256", stop_at_b):
            self.scan(control=control)
        self.assertEqual(["a.safetensors"], self.kept_names())

        def fail_at_c(cache, path, compute, **kwargs):
            if path.name == "c.safetensors":
                raise KeyboardInterrupt
            return real(cache, path, compute, **kwargs)

        with mock.patch.object(HashCache, "sha256", fail_at_c), self.assertRaises(KeyboardInterrupt):
            self.scan()
        self.assertEqual(["a.safetensors", "b.safetensors"], self.kept_names())

    def test_a_folder_that_cannot_be_written_does_not_fail_the_run(self) -> None:
        self.write("a.safetensors")
        with mock.patch.object(hashing, "write_json", side_effect=PermissionError(13, "denied")):
            summary, items = self.scan(404)
        self.assertEqual((1, "not_found"), (summary["notFound"], items[0]["status"]))

    # --- saving ---------------------------------------------------------------

    def test_hashes_are_saved_in_batches(self) -> None:
        self.write(*(f"{n}.safetensors" for n in range(10)))
        clock = mock.Mock(monotonic=mock.Mock(side_effect=[0.0, *([1.0] * 100)]))
        with mock.patch.object(hashing, "time", clock), \
                mock.patch.object(hashing, "write_json", wraps=hashing.write_json) as write:
            cache = HashCache(self.data)
            for n in range(9):
                cache.sha256(self.models / f"{n}.safetensors", lambda: "a" * 64)
            self.assertEqual(0, write.call_count)
            clock.monotonic.side_effect = [1.0 + hashing.SAVE_SECONDS] * 100
            cache.sha256(self.models / "9.safetensors", lambda: "a" * 64)
            self.assertEqual(1, write.call_count)
            cache.save()  # nothing new since
            self.assertEqual(1, write.call_count)
        self.assertEqual(10, len(self.kept()))

    def test_two_users_of_the_file_keep_each_others_hashes(self) -> None:
        self.write("a.safetensors", "b.safetensors")
        scan, dialog = HashCache(self.data), HashCache(self.data)
        scan.sha256(self.models / "a.safetensors", lambda: "a" * 64)
        dialog.sha256(self.models / "b.safetensors", lambda: "b" * 64)
        dialog.save()
        scan.save()
        self.assertEqual(["a.safetensors", "b.safetensors"], self.kept_names())

    def test_a_broken_file_is_an_empty_one(self) -> None:
        self.write("a.safetensors")
        self.data.mkdir()
        for text in ("{not json", "[]", '{"files": 5}', '{"files": {"x": 1, "y": [1, 2], "z": [1, 2, 3]}}'):
            with self.subTest(text):
                (self.data / HASHES_FILENAME).write_text(text, encoding="utf-8")
                cache = HashCache(self.data)
                self.assertEqual("a" * 64, cache.sha256(self.models / "a.safetensors", lambda: "a" * 64))
                cache.save()
                self.assertEqual(["a.safetensors"], self.kept_names())

    # --- forgetting -----------------------------------------------------------

    def test_a_deleted_file_is_forgotten_at_the_next_run(self) -> None:
        self.write("a.safetensors", "pony/b.safetensors", "pony/c.safetensors")
        self.scan()
        (self.models / "a.safetensors").unlink()
        self.scan()
        self.assertEqual(["b.safetensors", "c.safetensors"], self.kept_names())
        self.write("d.safetensors")
        shutil.rmtree(self.models / "pony")
        self.scan()
        self.assertEqual(["d.safetensors"], self.kept_names())

    def test_a_drive_that_is_not_there_keeps_its_hashes(self) -> None:
        self.write("a.safetensors")
        self.scan()
        away = self.tmp / "away"
        self.models.rename(away)
        self.scan()
        self.assertEqual(["a.safetensors"], self.kept_names())
        self.models.mkdir()  # the empty folder an unmounted drive leaves
        self.scan()
        self.assertEqual(["a.safetensors"], self.kept_names())
        self.models.rmdir()
        away.rename(self.models)
        self.hashed.clear()
        self.scan()
        self.assertEqual([], self.hashed)

    def test_a_linked_folder_whose_drive_is_not_there_keeps_its_hashes(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        self.write("a.safetensors")
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(elsewhere), str(self.models / "link"))
            else:
                os.symlink(elsewhere, self.models / "link", target_is_directory=True)
        except (ImportError, AttributeError, OSError, NotImplementedError):
            self.skipTest("this system makes no folder links here")
        linked = self.models / "link" / "sub" / "far.safetensors"
        linked.parent.mkdir()
        linked.write_bytes(b"far")
        cache = HashCache(self.data)
        for path in (self.models / "a.safetensors", linked):
            cache.sha256(path, lambda: "a" * 64)

        elsewhere.rename(self.tmp / "unplugged")
        cache.prune([self.models], [self.models / "a.safetensors"])
        cache.save()
        self.assertEqual(["a.safetensors", "far.safetensors"], self.kept_names())

        (self.tmp / "unplugged").rename(elsewhere)
        linked.unlink()
        cache.prune([self.models], [self.models / "a.safetensors"])
        cache.save()
        self.assertEqual(["a.safetensors"], self.kept_names())


if __name__ == "__main__":
    unittest.main()
