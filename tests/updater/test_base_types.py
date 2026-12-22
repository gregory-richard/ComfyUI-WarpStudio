from __future__ import annotations

from pathlib import Path

from comfy_updater import naming_scheme
from comfy_updater.base_types import (
    UNKNOWN_FAMILY,
    all_types,
    base_written_in,
    family_sort_key,
    group_label,
    is_sdxl_based,
    tag_for_label,
    type_by_tag,
    type_of,
    type_payload,
)
from comfy_updater.fallback_hf import HF_BASE_NAMES, MALCOLMREY_REPOS

# One Civitai base model name per line, in the order of Civitai's `baseModelRecords`.
CIVITAI_NAMES = Path(__file__).with_name("data") / "civitai_base_models.txt"

# Every released tag, one "tag<TAB>label" per line: a tag names files and folders in users'
# libraries, so changing one is a re-sort for everybody. Add a line for a new type; never change a tag.
RELEASED_TAGS = Path(__file__).with_name("data") / "base_type_tags.txt"

# Civitai's crossEcosystemRules that carry LoRAs for generation, as (LoRA's base, model's base).
# The SD 1 -> SDXL rules carry textual inversions only and are left out.
CIVITAI_LORA_RULES = [
    ("SDXL 1.0", "Pony"), ("Pony", "SDXL 1.0"),
    ("SDXL 1.0", "Illustrious"), ("Illustrious", "SDXL 1.0"),
    ("SDXL 1.0", "NoobAI"), ("NoobAI", "SDXL 1.0"),
    ("Pony", "Illustrious"), ("Illustrious", "Pony"),
    ("Pony", "NoobAI"), ("NoobAI", "Pony"),
    ("Illustrious", "NoobAI"), ("NoobAI", "Illustrious"),
    ("Flux.1 D", "Flux.1 Krea"), ("Flux.1 Krea", "Flux.1 D"),
    ("Wan Video 2.2 T2V-A14B", "Wan Video 14B t2v"),
    ("Wan Video 2.2 I2V-A14B", "Wan Video 14B t2v"),
    ("Wan Video 2.2 TI2V-5B", "Wan Video 14B t2v"),
    ("Wan Video 2.2 T2V-A14B", "Wan Video 14B i2v 480p"),
    ("Wan Video 2.2 I2V-A14B", "Wan Video 14B i2v 480p"),
    ("Wan Video 2.2 TI2V-5B", "Wan Video 14B i2v 480p"),
    ("Wan Video 2.2 T2V-A14B", "Wan Video 14B i2v 720p"),
    ("Wan Video 2.2 I2V-A14B", "Wan Video 14B i2v 720p"),
    ("Wan Video 2.2 TI2V-5B", "Wan Video 14B i2v 720p"),
    ("Wan Video 14B t2v", "Wan Video 2.2 T2V-A14B"),
    ("Wan Video 14B i2v 480p", "Wan Video 2.2 T2V-A14B"),
    ("Wan Video 14B i2v 720p", "Wan Video 2.2 T2V-A14B"),
    ("Wan Video 14B t2v", "Wan Video 2.2 I2V-A14B"),
    ("Wan Video 14B i2v 480p", "Wan Video 2.2 I2V-A14B"),
    ("Wan Video 14B i2v 720p", "Wan Video 2.2 I2V-A14B"),
    ("Wan Video 14B t2v", "Wan Video 2.2 TI2V-5B"),
    ("Wan Video 14B i2v 480p", "Wan Video 2.2 TI2V-5B"),
    ("Wan Video 14B i2v 720p", "Wan Video 2.2 TI2V-5B"),
    ("Wan Video 14B i2v 480p", "Wan Video 14B i2v 720p"),
    ("Wan Video 14B i2v 720p", "Wan Video 14B i2v 480p"),
    ("ZImageBase", "ZImageTurbo"),
    ("Flux.2 Klein 4B-base", "Flux.2 Klein 4B"),
    ("Flux.2 Klein 9B-base", "Flux.2 Klein 9B"),
    ("Flux.3 Klein-base", "Flux.3 Klein"),
    ("AuraFlow", "Pony V7"),
    ("LTXV 2.3", "LTXV 2.5"),
]


def lora_fits(lora_tag, model_tag):
    """Whether a LoRA of one type works on a model of another, by the table's crossovers."""
    lora_type, model_type = type_by_tag(lora_tag), type_by_tag(model_tag)
    return lora_type is model_type or lora_type.tag in model_type.lora_from


def _civitai_names():
    lines = CIVITAI_NAMES.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip()]


def test_every_civitai_base_maps_to_exactly_one_type():
    names = _civitai_names()
    assert len(names) == 124 and len(set(names)) == 124
    for name in names:
        found = type_of(name)
        assert found is not None, name
        assert name in found.bases, name  # found by its own name, not a lookalike
    listed = [base for base_type in all_types() for base in base_type.bases]
    assert len(listed) == len(set(listed))


def test_tags_are_unique_lowercase_and_valid_names():
    tags = [base_type.tag for base_type in all_types()]
    assert len({tag.lower() for tag in tags}) == len(tags)
    for tag in tags:
        assert tag and tag == tag.lower(), tag
        assert tag_for_label(tag) == tag, tag  # already in the rule's form
        assert naming_scheme.part_problems(naming_scheme.NameParts("creator", "title", base=tag)) == []
        assert naming_scheme.stem_problems(tag) == [], tag
        assert not set(tag) & naming_scheme.FORBIDDEN_CHARS, tag
        assert naming_scheme.bare_name(tag), tag  # a tag is a folder's name too
        assert type_by_tag(tag.upper()) is type_by_tag(tag) is not None


def test_released_tags_never_change():
    released = {}
    for line in RELEASED_TAGS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            tag, label = line.split("\t")
            released[label] = tag
    assert len(released) == 107
    current = {base_type.label: base_type.tag for base_type in all_types()}
    # A label may be added; none released may go or change its tag.
    assert {label: current.get(label) for label in released} == released


def test_tag_rule_examples():
    assert tag_for_label("Z-Image Turbo") == "z-image-turbo"
    assert tag_for_label("Ideogram 4.6") == "ideogram-4.6"
    assert tag_for_label("SDXL") == "sdxl"
    assert tag_for_label("Flux.2 Klein 9B") == "flux.2-klein-9b"
    assert tag_for_label("Illustrious") == "illustrious"
    assert tag_for_label("Wan 2.1 T2V 14B") == "wan-2.1-t2v-14b"
    assert tag_for_label("  A  --  B. ") == "a-b"
    assert tag_for_label("PixArt-α") == "pixart"


def test_lora_from_names_real_types_and_never_itself():
    for base_type in all_types():
        assert base_type.tag not in base_type.lora_from, base_type.tag
        assert len(set(base_type.lora_from)) == len(base_type.lora_from), base_type.tag
        for tag in base_type.lora_from:
            other = type_by_tag(tag)
            assert other is not None and other.tag == tag, (base_type.tag, tag)


def test_decided_splits_and_merges():
    assert len({type_of(n).tag for n in ("Ideogram 4.0", "Ideogram 4.5", "Ideogram 4.6")}) == 3
    assert type_of("NoobAI") != type_of("Pony")
    assert type_of("Flux.1 Kontext") != type_of("Flux.1 D")
    assert type_of("Flux.2 Klein 9B") != type_of("Flux.2 Klein 9B-base")
    assert type_of("ZImageBase") != type_of("ZImageTurbo")
    assert type_of("Flux.1 S") == type_of("Flux.1 D")
    assert type_of("SDXL 1.0") == type_of("SDXL Lightning") == type_of("SDXL Hyper")
    assert type_of("Krea 2") == type_of("Krea 2 Turbo")


def test_distilled_and_base_cross_both_ways():
    pairs = [
        ("ZImageTurbo", "ZImageBase"),
        ("Flux.2 Klein 9B", "Flux.2 Klein 9B-base"),
        ("Flux.2 Klein 4B", "Flux.2 Klein 4B-base"),
        ("Flux.3 Klein", "Flux.3 Klein-base"),
    ]
    for distilled, base in pairs:
        distilled_tag, base_tag = type_of(distilled).tag, type_of(base).tag
        assert distilled_tag != base_tag
        assert lora_fits(distilled_tag, base_tag) is True, distilled
        assert lora_fits(base_tag, distilled_tag) is True, base


def test_decided_one_way_crossovers():
    # Ideogram 4.6 extends ComfyUI's Ideogram4 (adding a reference input), so 4.0 LoRAs load on it;
    # Flux.1 D LoRAs load on Kontext. Neither goes the other way round, and Civitai records neither.
    pairs = [("Ideogram 4.0", "Ideogram 4.6"), ("Flux.1 D", "Flux.1 Kontext")]
    for lora_base, model_base in pairs:
        lora_tag, model_tag = type_of(lora_base).tag, type_of(model_base).tag
        assert lora_fits(lora_tag, model_tag) is True, (lora_base, model_base)
        assert lora_fits(model_tag, lora_tag) is False, (model_base, lora_base)


def test_civitai_crossovers_are_kept():
    wan21, wan22 = type_of("Wan Video 14B t2v").tag, type_of("Wan Video 2.2 T2V-A14B").tag
    assert lora_fits(wan21, wan22) is True
    sdxl, pony = type_of("SDXL 1.0").tag, type_of("Pony").tag
    assert lora_fits(sdxl, pony) is True and lora_fits(pony, sdxl) is True
    assert lora_fits(type_of("Flux.1 D").tag, type_of("Anima").tag) is False
    for lora_base, model_base in CIVITAI_LORA_RULES:
        assert lora_fits(type_of(lora_base).tag, type_of(model_base).tag) is True, (lora_base, model_base)
    # Civitai records Pony V7 taking AuraFlow LoRAs, not the other way round.
    assert lora_fits(type_of("Pony V7").tag, type_of("AuraFlow").tag) is False


def test_lookup_tolerates_spelling():
    assert type_of("FLUX_2_KLEIN_9B_BASE") == type_of("Flux.2 Klein 9B-base")
    assert type_of("  sdxl 1.0 ") == type_of("SDXL 1.0")
    assert type_of("Brand New Model 9") is None and type_of("") is None and type_of(None) is None
    for base_type in all_types():
        for base in base_type.bases:
            spelled = " %s " % base.upper().replace(" ", "_").replace(".", "-")
            assert type_of(spelled) == base_type, base  # no two types share a spelling


def test_tags_of_the_users_library():
    expected = {
        "Krea 2": "krea-2",
        "ZImageTurbo": "z-image-turbo",
        "ZImageBase": "z-image-base",
        "Anima": "anima",
        "MOSS Image": "moss-image",
        "Flux.2 Klein 9B": "flux.2-klein-9b",
        "Flux.2 Klein 9B-base": "flux.2-klein-9b-base",
        "Flux.2 Klein 4B": "flux.2-klein-4b",
        "Qwen 2.1": "qwen-2.1",
        "Qwen 2": "qwen-2",
        "Qwen": "qwen",
        "MiniMax H3": "minimax-h3",
        "MiniMax H3 Image": "minimax-h3-image",
        "Illustrious": "illustrious",
        "Flux.1 D": "flux.1",
        "Wan Video 14B t2v": "wan-2.1-t2v-14b",
        "Other": "other",
        "Ideogram 4.0": "ideogram-4.0",
        "Ideogram 4.5": "ideogram-4.5",
        "Ideogram 4.6": "ideogram-4.6",
    }
    assert {base: type_of(base).tag for base in expected} == expected


def test_group_label_and_sort_key():
    assert group_label("ZImageTurbo") == "Z-Image Turbo"
    assert group_label("  Brand New Model 9 ") == "Brand New Model 9"
    assert group_label("") == UNKNOWN_FAMILY
    assert group_label("   ") == UNKNOWN_FAMILY
    assert group_label(None) == UNKNOWN_FAMILY
    families = [UNKNOWN_FAMILY, "Z-Image Turbo", "anima", "SDXL"]
    assert sorted(families, key=family_sort_key) == ["anima", "SDXL", "Z-Image Turbo", UNKNOWN_FAMILY]


def test_sdxl_based():
    for base in ("SDXL 1.0", "Pony", "Illustrious", "NoobAI"):
        assert is_sdxl_based(base) is True, base
    for base in ("Pony V7", "Flux.1 D", "Brand New Model 9", "", None):
        assert is_sdxl_based(base) is False, base


def test_type_payload():
    payload = type_payload(type_of("ZImageBase"))
    assert payload == {"tag": "z-image-base", "label": "Z-Image Base", "loraFrom": ["z-image-turbo"]}
    assert type_payload(None) is None


def test_hugging_face_guesses_name_real_types():
    names = [base for _framework, base in MALCOLMREY_REPOS.values()] + list(HF_BASE_NAMES.values())
    for name in names:
        found = type_of(name)
        assert found is not None and name in found.bases, name


def test_a_version_name_that_writes_a_base_with_its_number_names_it():
    for text, listed, base in (
        ("v1.0 Ideogram4.6", "Other", "Ideogram 4.6"),
        ("Ideogram 4.6 v1.0", "Other", "Ideogram 4.6"),
        ("v1.0 IDEOGRAM 4.6", "Ideogram 4.0", "Ideogram 4.6"),
        ("canon_ideogram46", "Other", "Ideogram 4.6"),
        ("Ideogram4", "Other", "Ideogram 4.0"),
        ("krea2 v1.0", "Flux.1 D", "Krea 2"),
    ):
        assert base_written_in(text, listed) == base, text


def test_a_version_name_that_agrees_with_civitai_or_says_too_little_names_no_base():
    for text, listed in (
        ("v1.0", "Other"),
        ("", "Other"),
        ("Ideogram v4.0", "Other"),  # the model's own version, or the base's: not certain
        ("Ideogram4", "Ideogram 4.6"),  # says less than Civitai does
        ("Flux.1 v2", "Flux.1 Krea"),
        ("Flux.2 Klein 9B v1", "Flux.2 Klein 9B-base"),
        ("Flux.2 Klein 9B base", "Flux.2 Klein 9B"),
        ("Krea 2", "Flux.1 Krea"),  # may well be its second version
        ("Pony v7", "Pony"),
        ("Z-Image Turbo and Krea 2", "ZImageTurbo"),
        ("Krea 2 + Ideogram 4.6", "Other"),
        ("Ideogram 4.6", ""),
    ):
        assert base_written_in(text, listed) == "", text


def test_every_downloadable_base_written_out_never_names_another_than_its_own_type():
    for base_type in all_types():
        for base in base_type.bases if base_type.local else ():
            named = base_written_in(f"{base} v1", "Other")
            assert named == "" or type_of(named) is base_type, base
