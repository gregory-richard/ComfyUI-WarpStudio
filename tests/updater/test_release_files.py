"""The files of a release that Download offers, the user's variant first."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from comfy_updater.release_files import file_problem, owned_file, precision_in_name, release_files


def _file(file_id, name, fp, size_kb, sha="", primary=None, kind="Diffusion Model", scan="Success"):
    return {
        "id": file_id,
        "name": name,
        "type": kind,
        "primary": primary,
        "sizeKB": size_kb,
        "hashes": {"SHA256": sha.upper(), "AutoV2": "ABC"} if sha else {},
        "virusScanResult": scan,
        "pickleScanResult": scan,
        "metadata": {"format": "SafeTensor", "fp": fp},
    }


# Shaped like Civitai's answer for H3 Eros Max: newest version first.
MODEL = {
    "id": 2851079,
    "modelVersions": [
        {
            "id": 3481735,
            "name": "v1.0",
            "files": [
                _file(
                    1,
                    "10Eros_Max_8stepTurbo_v1.0_ref2va_orthfix_int8.safetensors",
                    "int8",
                    19724000,
                    "a1",
                ),
                _file(
                    2,
                    "10Eros_Max_8stepTurbo_v1.0_ref2va_w3_Micro.safetensors",
                    "int4",
                    9760979,
                    "a2",
                ),
                _file(
                    3,
                    "10Eros_Max_8stepTurbo_v1.0_ref2va_orthfix.safetensors",
                    "bf16",
                    39280209,
                    primary=True,
                    scan="Pending",
                ),
                _file(
                    4,
                    "10Eros_Max_8stepTurbo_v1.0_hybrid-int8_HQ.safetensors",
                    "int8",
                    22356639,
                    "a4",
                ),
                _file(5, "10Eros_Max_8stepTurbo_v1.0_hybrid.safetensors", "bf16", 39280257, "a5"),
                _file(6, "training_data.zip", None, 1000, "a6", kind="Training Data"),
            ],
        },
        {
            "id": 3429412,
            "name": "beta7",
            "files": [
                _file(
                    11, "10Eros_Max_h3_8stepTURBO_beta7_int8HQ.safetensors", "int8", 22356592, "b1"
                ),
                _file(
                    12,
                    "10Eros_Max_h3_8stepTURBO_beta7.safetensors",
                    "bf16",
                    39280209,
                    "b2",
                    primary=True,
                ),
                _file(
                    13,
                    "10Eros_Max_h3_8stepTURBO_beta7_fix1_int8.safetensors",
                    "int8",
                    20562233,
                    "b3",
                ),
            ],
        },
        {
            "id": 3393047,
            "name": "beta6",
            "files": [
                _file(
                    21, "10Eros_Max_h3_8stepTURBO_beta6_int8.safetensors", "int8", 21200814, "c1"
                ),
                _file(
                    22,
                    "10Eros_Max_h3_8stepTURBO_beta6_pruned.safetensors",
                    "bf16",
                    39280225,
                    "c2",
                    primary=True,
                ),
            ],
        },
    ],
}



def _without_int8(model: dict) -> dict:
    versions = [{**v, "files": [f for f in v["files"] if f["metadata"]["fp"] != "int8"]} for v in model["modelVersions"]]
    return {**model, "modelVersions": versions}


OWNED = [
    {"versionId": "3393047", "sha256": "c1"},
    {"versionId": "3429412", "sha256": "b1"},
]


class ReleaseFilesTests(unittest.TestCase):
    def test_the_model_files_of_the_release_your_variant_first(self) -> None:
        listed = release_files(MODEL, "3481735", OWNED)
        ids = [f["id"] for f in listed["files"]]
        # The newest file you had was beta7's int8HQ: the int8 HQ file leads; no training data.
        self.assertEqual(["4", "1", "2", "3", "5"], ids)
        self.assertEqual("beta7", listed["like"])
        self.assertEqual([True, False, False, False, False], [f["guess"] for f in listed["files"]])
        first = listed["files"][0]
        self.assertEqual(
            {
                "id": "4",
                "name": "10Eros_Max_8stepTurbo_v1.0_hybrid-int8_HQ.safetensors",
                "short": "hybrid-int8_HQ",
                "fp": "int8",
                "sizeKB": 22356639,
                "primary": False,
                "checked": True,
                "reason": "",
                "guess": True,
            },
            first,
        )

    def test_a_file_civitai_has_not_checked_cannot_be_picked(self) -> None:
        files = {f["id"]: f for f in release_files(MODEL, "3481735", OWNED)["files"]}
        self.assertEqual(
            (False, "Civitai hasn't checked this file yet."),
            (files["3"]["checked"], files["3"]["reason"]),
        )
        model = {
            "modelVersions": [
                {
                    "id": 9,
                    "name": "v1",
                    "files": [
                        _file(1, "a_int8.safetensors", "int8", 10, ""),
                        _file(2, "a_bf16.safetensors", "bf16", 20, "d2", scan="Danger"),
                        _file(3, "a_fp8.safetensors", "fp8", 15, "d3"),
                    ],
                }
            ]
        }
        files = {f["id"]: f for f in release_files(model, "9", [])["files"]}
        self.assertEqual("Civitai lists no SHA-256 for this file.", files["1"]["reason"])
        self.assertEqual("Civitai's scan flagged this file.", files["2"]["reason"])
        self.assertEqual([False, False, True], [files[i]["checked"] for i in ("1", "2", "3")])

    def test_the_guess_is_only_ever_a_file_that_can_be_downloaded(self) -> None:
        owned = [{"versionId": "3429412", "sha256": "b2"}]  # you had beta7's bf16
        listed = release_files(_without_int8(MODEL), "3481735", owned)
        # The bf16 main file has no hash yet: the other bf16 file is the guess.
        self.assertEqual(("5", True), (listed["files"][0]["id"], listed["files"][0]["guess"]))

    def test_without_a_file_you_had_nothing_is_guessed(self) -> None:
        for owned in ([], [{"versionId": "3429412", "sha256": "not-listed"}]):
            listed = release_files(_without_int8(MODEL), "3481735", owned)
            self.assertEqual(["2", "3", "5"], [f["id"] for f in listed["files"]])
            self.assertFalse(any(f["guess"] for f in listed["files"]))
            self.assertEqual("", listed["like"])

    def test_an_int8_file_leads_whatever_you_had(self) -> None:
        # beta7's bf16, and nothing: an int8 file comes first, and isn't said to be like yours.
        for owned in ([{"versionId": "3429412", "sha256": "b2"}], []):
            listed = release_files(MODEL, "3481735", owned)
            first = listed["files"][0]
            self.assertEqual(("int8", True, ""), (first["fp"], first["guess"], listed["like"]))
            self.assertEqual(1, sum(f["guess"] for f in listed["files"]))

    def test_an_int8_file_that_cannot_be_downloaded_does_not_lead(self) -> None:
        files = [
            _file(1, "a_bf16.safetensors", "bf16", 20, "d1", primary=True),
            _file(2, "a_int8.safetensors", "int8", 10, "d2", scan="Danger"),
        ]
        listed = release_files({"modelVersions": [{"id": 9, "name": "v1", "files": files}]}, "9", [])
        self.assertEqual(["1", "2"], [f["id"] for f in listed["files"]])
        self.assertFalse(any(f["guess"] for f in listed["files"]))

    def test_int8_is_read_from_the_name_when_civitai_does_not_say_it(self) -> None:
        def first(name, fp):
            files = [_file(1, "a_bf16.safetensors", "bf16", 20, "d1", primary=True), _file(2, name, fp, 10, "d2")]
            listed = release_files({"modelVersions": [{"id": 9, "name": "v1", "files": files}]}, "9", [])
            return listed["files"][0]["id"]

        for name, fp in (("a_int8.safetensors", None), ("a-INT8HQ.safetensors", "fp16"), ("a.safetensors", "int8")):
            self.assertEqual("2", first(name, fp), name)
        for name in ("a_int80.safetensors", "paint8.safetensors", "a_w3a8.safetensors"):
            self.assertEqual("1", first(name, None), name)

    def test_a_release_whose_files_are_not_typed_as_models_still_lists_its_weights(self) -> None:
        model = {
            "modelVersions": [
                {
                    "id": 9,
                    "name": "beta3",
                    "files": [
                        _file(
                            1, "x_beta3.safetensors", "bf16", 10, "e1", kind="UNet", primary=True
                        ),
                        _file(2, "x_beta3_int8.safetensors", "int8", 5, "e2", kind="UNet"),
                        _file(3, "x_beta3.yaml", None, 1, "e3", kind="Config"),
                    ],
                }
            ]
        }
        listed = release_files(model, "9", [])
        self.assertEqual(
            [("2", "beta3_int8"), ("1", "beta3")], [(f["id"], f["short"]) for f in listed["files"]]
        )

    def test_short_names_cut_the_shared_start_at_a_separator(self) -> None:
        model = {
            "modelVersions": [
                {
                    "id": 9,
                    "name": "v1",
                    "files": [
                        _file(1, "glow_hyb.safetensors", "bf16", 10, "f1"),
                        _file(2, "glow_hybrid_int8.safetensors", "int8", 5, "f2"),
                    ],
                }
            ]
        }
        shorts = [f["short"] for f in release_files(model, "9", [])["files"]]
        self.assertEqual(["hybrid_int8", "hyb"], shorts)
        one = {
            "modelVersions": [
                {"id": 9, "name": "v1", "files": [_file(1, "glow.safetensors", "bf16", 10, "f1")]}
            ]
        }
        self.assertEqual(["glow"], [f["short"] for f in release_files(one, "9", [])["files"]])

    def test_without_a_hash_your_file_is_known_by_its_size(self) -> None:
        # Most files are never hashed: the size on disk names beta7's int8HQ.
        owned = [{"versionId": "3429412", "sha256": "", "sizeKB": 22356592.4, "precision": ""}]
        listed = release_files(MODEL, "3481735", owned)
        self.assertEqual(("4", "beta7"), (listed["files"][0]["id"], listed["like"]))

    def test_a_deleted_file_is_known_by_the_precision_in_its_name(self) -> None:
        # Both of beta7's int8 files could be it: any int8 file of v1.0 is the guess, in Civitai's order.
        owned = [{"versionId": "3429412", "sha256": "", "sizeKB": 0, "precision": "int8"}]
        listed = release_files(MODEL, "3481735", owned)
        self.assertEqual(
            ("1", True, "beta7"),
            (listed["files"][0]["id"], listed["files"][0]["guess"], listed["like"]),
        )
        # beta6 had one int8 file: that file is the reference.
        owned = [{"versionId": "3393047", "sha256": "", "sizeKB": 0, "precision": "int8"}]
        self.assertEqual("beta6", release_files(MODEL, "3481735", owned)["like"])
        # A precision the old version never had names nothing.
        owned = [{"versionId": "3393047", "sha256": "", "sizeKB": 0, "precision": "fp8"}]
        self.assertEqual("", release_files(MODEL, "3481735", owned)["like"])

    def test_precision_in_name_reads_the_end_of_the_version(self) -> None:
        self.assertEqual("int8", precision_in_name("tenstrip - h3 eros max - beta7 int8 (mmh3)"))
        self.assertEqual("bf16", precision_in_name("maker - glow - v2 BF16 (flux1)"))
        self.assertEqual("", precision_in_name("moss - glow - v1 (ill)"))
        self.assertEqual("", precision_in_name("int8"))
        self.assertEqual("nvfp4", precision_in_name("maker - glow - v2 nvfp4 (flux2)"))

    def test_owned_file_reads_what_a_check_row_says_and_the_size_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            weights = Path(tmp) / "tenstrip - h3 eros max - beta7 int8 (mmh3).safetensors"
            weights.write_bytes(b"x" * 2048)
            row = {
                "localVersionId": 3429412,
                "localHash": "ABC",
                "filePath": str(weights),
                "modelPath": str(weights),
            }
            self.assertEqual(
                {"versionId": "3429412", "sha256": "abc", "sizeKB": 2.0, "precision": "int8"},
                owned_file(row),
            )
            # A deleted, archived or info-only row is never looked for on disk.
            for flag in ("deleted", "archived", "metadataOnly"):
                self.assertEqual(0, owned_file(dict(row, **{flag: True}))["sizeKB"], flag)
            gone = dict(row, filePath=str(Path(tmp) / "gone int8.safetensors"))
            self.assertEqual(0, owned_file(gone)["sizeKB"])
            # Rows cached before filePath existed name an info-only file by its info file.
            info = {
                "localVersionId": "1",
                "modelPath": str(Path(tmp) / "a - b - beta7 int8 (mmh3).civitai.info"),
                "metadataOnly": True,
            }
            self.assertEqual("int8", owned_file(info)["precision"])

    def test_without_a_precision_label_the_guess_is_the_most_alike_file(self) -> None:
        # LoRA files rarely carry Civitai's fp label: the name and size of your file still guide.
        model = {
            "modelVersions": [
                {
                    "id": 9,
                    "name": "v2",
                    "files": [
                        _file(1, "glow_v2_rank32.safetensors", None, 50, "g1"),
                        _file(2, "glow_v2_rank16.safetensors", None, 25, "g2"),
                    ],
                },
                {
                    "id": 8,
                    "name": "v1",
                    "files": [_file(3, "glow_v1_rank16.safetensors", None, 25, "h1")],
                },
            ]
        }
        listed = release_files(model, "9", [{"versionId": "8", "sha256": "h1"}])
        self.assertEqual(("2", "v1"), (listed["files"][0]["id"], listed["like"]))

    def test_odd_answers_from_civitai_are_skipped_not_fatal(self) -> None:
        model = {
            "modelVersions": [
                {
                    "id": 9,
                    "name": "v2",
                    "files": [
                        _file(1, "a_int8.safetensors", "int8", 10, "a1", kind=["Model"]),
                        dict(_file(2, "b_int8.safetensors", "int8", 10, "a2"), id=None),
                        _file(3, "c_int8.safetensors", "int8", 10, "a3"),
                        "not a file",
                    ],
                },
                {"id": 8, "name": "v1", "files": 5},
                "not a version",
            ]
        }
        listed = release_files(model, "9", [{"versionId": "8", "sha256": "x", "precision": "int8"}])
        # File 1's type isn't a model type Civitai names, file 2 has no id: only file 3 is listed.
        self.assertEqual(["3"], [f["id"] for f in listed["files"]])

    def test_file_problem_says_why_a_file_cannot_be_downloaded(self) -> None:
        self.assertEqual("", file_problem(_file(1, "a.safetensors", "int8", 1, "a1")))
        self.assertEqual(
            "Civitai's scan flagged this file.",
            file_problem(_file(1, "a.safetensors", "int8", 1, "a1", scan="Danger")),
        )
        self.assertEqual(
            "Civitai hasn't checked this file yet.",
            file_problem(_file(1, "a.safetensors", "int8", 1, "", scan="Pending")),
        )

    def test_an_unknown_release_or_a_malformed_answer_lists_nothing(self) -> None:
        self.assertEqual({"files": [], "like": ""}, release_files(MODEL, "1", OWNED))
        self.assertEqual({"files": [], "like": ""}, release_files({}, "3481735", OWNED))
        self.assertEqual(
            {"files": [], "like": ""}, release_files({"modelVersions": "x"}, "3481735", OWNED)
        )


if __name__ == "__main__":
    unittest.main()
