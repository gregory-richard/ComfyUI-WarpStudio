"""The base type table check: parsing Civitai's constants and comparing (no network)."""

from __future__ import annotations

import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent.parent / "tools"
SAMPLE = HERE / "data" / "civitai_constants_sample.ts"

spec = importlib.util.spec_from_file_location("check_base_types", TOOLS / "check_base_types.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

from comfy_updater import base_types  # noqa: E402


class ParseConstantsTests(unittest.TestCase):
    def test_sample_yields_names_and_ecosystems(self):
        parsed = check.parse_constants(SAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(
            parsed, {"AuraFlow": "AuraFlow", "Flux.1 S": "Flux1", "Flux.1 D": "Flux1"}
        )
        self.assertEqual(list(parsed), ["AuraFlow", "Flux.1 S", "Flux.1 D"])

    def test_text_without_records_is_an_error(self):
        with self.assertRaises(ValueError):
            check.parse_constants("export const nothing = [];")


class CompareTests(unittest.TestCase):
    def _known(self):
        return {b: "X" for t in base_types.all_types() for b in t.bases}

    def test_a_name_the_table_lacks_is_missing_with_a_suggested_tag(self):
        civitai = self._known()
        civitai["Brand New 2.5"] = "BrandNew"
        report = check.compare(civitai)
        self.assertEqual(
            report["missing"],
            [
                {
                    "name": "Brand New 2.5",
                    "ecosystem": "BrandNew",
                    "suggestedTag": base_types.tag_for_label("Brand New 2.5"),
                }
            ],
        )
        self.assertEqual(report["missing"][0]["suggestedTag"], "brand-new-2.5")
        self.assertEqual(report["gone"], [])

    def test_a_table_base_civitai_dropped_is_gone(self):
        civitai = self._known()
        dropped = next(iter(civitai))
        del civitai[dropped]
        report = check.compare(civitai)
        self.assertEqual(report["gone"], [dropped])
        self.assertEqual(report["missing"], [])

    def test_the_table_matches_itself(self):
        self.assertEqual(check.compare(self._known()), {"missing": [], "gone": []})


class CliTests(unittest.TestCase):
    def test_exit_code_is_one_when_something_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "constants.ts"
            source.write_text(
                SAMPLE.read_text(encoding="utf-8").replace("'Flux.1 D'", "'Flux.9 Z'"),
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.object(check, "fetch") as fetch:
                code = check.main(["--source", str(source)])
        fetch.assert_not_called()
        self.assertEqual(code, 1)
        self.assertIn("Flux.9 Z", out.getvalue())
        self.assertIn("flux.9-z", out.getvalue())

    def test_exit_code_is_zero_when_nothing_is_missing(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(["--source", str(SAMPLE)]), 0)

    def test_write_snapshot_lists_the_names_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "names.txt"
            with redirect_stdout(io.StringIO()):
                check.main(["--source", str(SAMPLE), "--write-snapshot", "--snapshot", str(snap)])
            self.assertEqual(snap.read_text(encoding="utf-8"), "AuraFlow\nFlux.1 S\nFlux.1 D\n")


if __name__ == "__main__":
    unittest.main()
