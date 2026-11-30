"""A model's companion files: what travels with it when it is moved or deleted."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from comfy_updater.model_files import is_companion, stem_files

COMPANIONS = (
    "x.civitai.info",
    "x.preview.png",
    "x.preview.JPG",
    "x.preview.jpeg",
    "x.preview.webp",
    "x.preview.gif",
    "x.json",
    "x.metadata.json",
    "x.yaml",
    "x.yml",
    "x.txt",
    "x.png",
    "x.jpg",
    "x.webp",
    "x.preview.mp4",
    "x.webm",
    "x.sha256",
)
# Anything else that only shares the name: a program, a script, a shortcut, an unknown file.
STRANGERS = ("x.cmd", "x.bat", "x.exe", "x.lnk", "x.ps1", "x.vbs", "x.js", "x.url", "x.scr", "x.zip", "x.html", "x.hta")


class CompanionTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_info_previews_and_plain_data_files_are_companions(self) -> None:
        for name in COMPANIONS:
            with self.subTest(name=name):
                self.assertTrue(is_companion(name))

    def test_programs_shortcuts_and_unknown_files_are_not(self) -> None:
        for name in STRANGERS:
            with self.subTest(name=name):
                self.assertFalse(is_companion(name))

    def test_stem_files_leaves_files_that_only_share_the_name(self) -> None:
        (self.root / "x.safetensors").write_bytes(b"w")
        for name in COMPANIONS + STRANGERS:
            (self.root / name).write_bytes(b"1")

        files = stem_files(self.root / "x.safetensors")

        self.assertEqual(self.root / "x.safetensors", files[0])
        self.assertEqual(sorted(COMPANIONS, key=str.lower), [p.name for p in files[1:]])


if __name__ == "__main__":
    unittest.main()
