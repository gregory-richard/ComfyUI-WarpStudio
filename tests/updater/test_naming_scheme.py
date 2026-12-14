from __future__ import annotations

import os
import unittest
from pathlib import Path

from comfy_updater.naming_scheme import (
    NameParts,
    assemble,
    bare_name,
    format_part,
    name_tail,
    own_name,
    parse_stem,
    part_problems,
    stem_problems,
    target_path,
)


class NamingSchemeTests(unittest.TestCase):
    def test_assemble_with_version(self) -> None:
        self.assertEqual(
            "tidemint - lumegrid realism - zest preview fix (krea2)",
            assemble(NameParts("tidemint", "lumegrid realism", "zest preview fix", "", "krea2")),
        )

    def test_assemble_with_version_and_precision(self) -> None:
        self.assertEqual(
            "calm_ridge - aura - v4 expanded int8 (krea2)",
            assemble(NameParts("calm_ridge", "aura", "v4 expanded", "int8", "krea2")),
        )

    def test_assemble_without_version_or_precision(self) -> None:
        self.assertEqual(
            "silkthread - nora wrap midi dress (ill)",
            assemble(NameParts("silkthread", "nora wrap midi dress", "", "", "ill")),
        )

    def test_assemble_with_precision_only(self) -> None:
        self.assertEqual(
            "dlrowolleh - solstice - int8 (krea2)",
            assemble(NameParts("dlrowolleh", "solstice", "", "int8", "krea2")),
        )

    def test_format_part_lowercases_trims_and_collapses_spaces(self) -> None:
        self.assertEqual("zest preview", format_part("  Zest   Preview "))

    def test_format_part_keeps_hyphens(self) -> None:
        self.assertEqual("zo-mix", format_part("zo-mix"))

    def test_target_path_keeps_dots_in_stem(self) -> None:
        stem = "black forest labs - flux.1 dev - fp8 (flux1d)"
        self.assertEqual(
            "black forest labs - flux.1 dev - fp8 (flux1d).safetensors",
            target_path(Path("x"), stem, ".safetensors").name,
        )
        self.assertEqual(
            "black forest labs - flux.1 dev - fp8 (flux1d).civitai.info",
            target_path(Path("x"), stem, ".civitai.info").name,
        )

    def test_target_path_refuses_a_name_outside_the_folder(self) -> None:
        folder = Path("models") / "loras"
        for stem in ("..\\..\\x", "../x", "sub/x", "sub\\x", "..", "."):
            with self.subTest(stem=stem):
                with self.assertRaises(ValueError):
                    target_path(folder, stem, "" if stem in ("..", ".") else ".safetensors")
        if os.name == "nt":
            with self.assertRaises(ValueError):
                target_path(folder, "d:x", ".safetensors")  # a drive-relative name, not one in the folder
        self.assertEqual(folder / "a - b (c) v1.5.safetensors", target_path(folder, "a - b (c) v1.5", ".safetensors"))

    def test_parse_stem_with_version(self) -> None:
        self.assertEqual(
            NameParts("naughty_tokens", "sheer clothes", "v2.0", "", "flux1k9b"),
            parse_stem("naughty_tokens - sheer clothes - v2.0 (flux1k9b)"),
        )

    def test_parse_stem_without_version(self) -> None:
        self.assertEqual(
            NameParts("drawixa", "a1", "", "", "anima"),
            parse_stem("drawixa - a1 (anima)"),
        )

    def test_part_problems_separator(self) -> None:
        self.assertEqual(["separator:title"], part_problems(NameParts("a", "b - c", "", "", "x")))

    def test_part_problems_forbidden(self) -> None:
        self.assertEqual(["forbidden:title"], part_problems(NameParts("a", "what?", "", "", "x")))

    def test_part_problems_empty(self) -> None:
        self.assertEqual(["empty:title"], part_problems(NameParts("a", "", "", "", "x")))

    def test_stem_problems_reserved(self) -> None:
        self.assertEqual(["reserved"], stem_problems("nul"))

    def test_stem_problems_trailing(self) -> None:
        self.assertEqual(["trailing"], stem_problems("abc."))

    def test_a_name_windows_would_cut_short_is_no_bare_name(self) -> None:
        # "..." resolves to the folder above, "x." and "x " to "x": a tag folder would land elsewhere.
        for name in (".", "..", "...", "x.", "x..", "x ", "zit. ", "a.safetensors."):
            self.assertFalse(bare_name(name), name)
        for name in ("zit", "z-image-turbo", "flux.2-klein-9b", "sd-3.5-large", ".hidden", "a.safetensors"):
            self.assertTrue(bare_name(name), name)

    def test_stem_problems_clean(self) -> None:
        self.assertEqual([], stem_problems("a - b (x)"))

    def test_own_name_is_the_first_stem_with_a_creator_and_a_title(self) -> None:
        self.assertEqual(
            NameParts("moss", "glow", "xxl", "", "moss"),
            own_name(["glowV2", "moss - glow - xxl (moss)"]),
        )
        self.assertIsNone(own_name(["glowV2", "glow (ill)"]))

    def test_name_tail_is_the_version_and_base_part(self) -> None:
        self.assertEqual("xxl (moss)", name_tail("moss - glow - xxl (moss)"))
        self.assertEqual("(ill)", name_tail("moss - glow (ill)"))
        self.assertEqual("moss - glow", name_tail("moss - glow"))
        self.assertEqual("glowV2", name_tail("glowV2"))

    def test_a_checkpoints_two_part_name_is_model_and_version(self) -> None:
        # Checkpoints and UNets are often named "model - version (base)".
        self.assertEqual("v10 (sd15)", name_tail("cyberrealistic - v10 (sd15)", three_parts=True))
        self.assertEqual("v10", name_tail("cyberrealistic - v10", three_parts=True))
        self.assertEqual("xxl (moss)", name_tail("moss - glow - xxl (moss)", three_parts=True))
        self.assertEqual("glowV2", name_tail("glowV2", three_parts=True))
        self.assertIsNone(own_name(["cyberrealistic - v10 (sd15)"], three_parts=True))
        self.assertEqual(
            NameParts("moss", "glow", "v1", "", "ill"),
            own_name(["cyberrealistic - v10 (sd15)", "moss - glow - v1 (ill)"], three_parts=True),
        )


if __name__ == "__main__":
    unittest.main()
