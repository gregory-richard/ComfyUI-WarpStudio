"""Civitai's base models, grouped into base types: the models that work together.

A base type is one model design with one text encoder and one VAE, whose LoRAs
load on each other. Civitai records a base model per version ("Flux.1 D",
"SDXL Lightning", "ZImageTurbo"); the type is what the app groups by, matches
LoRAs by, and names folders and file tags after.

The table is researched by hand and ships as ``base_types.json`` beside this
file; nothing is fetched at runtime. Each type's tag is stored there and never
recomputed from its label, so relabelling a type cannot rename anyone's files.
``tag_for_label`` is the rule for new tags only.

A base the table does not know is kept as it is: ``type_of`` returns None and
``group_label`` returns the base's own name.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

UNKNOWN_FAMILY = "Unknown"

_TABLE_PATH = Path(__file__).with_name("base_types.json")

_WHITESPACE = re.compile(r"\s+")
_NOT_IN_TAG = re.compile(r"[^a-z0-9.\-]")
_DASHES = re.compile(r"-{2,}")
_NOT_ALNUM = re.compile(r"[^a-z0-9]")
_NAME_PART = re.compile(r"[a-z]+|\d+(?:\.\d+)*")
_GLUED_NUMBER = re.compile(r"([a-z]{2}\d)(\d)(?![\d.])")  # "ideogram46" for "ideogram4.6"


@dataclass(frozen=True)
class BaseType:
    tag: str
    label: str
    bases: tuple[str, ...]  # Civitai's base model names, exactly as Civitai spells them
    architecture: str  # ComfyUI's model class where one exists; "SDXL" for every SDXL-based type
    text_encoders: tuple[str, ...]
    vae: str
    lora_from: tuple[str, ...]  # tags of the types whose LoRAs partly work on this one
    local: bool  # downloadable weights; False for online-only models


def tag_for_label(label: str) -> str:
    """The tag rule: "Flux.2 Klein 9B" -> "flux.2-klein-9b".

    Lower case, runs of whitespace become "-", only a-z, 0-9, "." and "-" are
    kept, repeated "-" collapse, and "-" and "." are stripped from both ends.
    """
    text = _WHITESPACE.sub("-", label.lower())
    text = _NOT_IN_TAG.sub("", text)
    text = _DASHES.sub("-", text)
    return text.strip("-.")


def _compact(name: str) -> str:
    return _NOT_ALNUM.sub("", name.lower())


def _load(path: Path) -> tuple[BaseType, ...]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return tuple(
        BaseType(
            tag=entry["tag"],
            label=entry["label"],
            bases=tuple(entry["bases"]),
            architecture=entry["architecture"],
            text_encoders=tuple(entry["textEncoders"]),
            vae=entry["vae"],
            lora_from=tuple(entry["loraFrom"]),
            local=bool(entry["local"]),
        )
        for entry in data["types"]
    )


_TYPES = _load(_TABLE_PATH)
_BY_NAME = {base: base_type for base_type in _TYPES for base in base_type.bases}
_BY_COMPACT = {_compact(base): base_type for base_type in _TYPES for base in base_type.bases}
_BY_TAG = {base_type.tag.lower(): base_type for base_type in _TYPES}


def type_of(base_model: str | None) -> BaseType | None:
    """The type of a Civitai base model name, however it is spelled; None if unknown.

    The exact name wins; otherwise names match on their letters and digits
    alone, case ignored, so "FLUX_2_KLEIN_9B_BASE" finds "Flux.2 Klein 9B-base".
    """
    if not isinstance(base_model, str):
        return None
    found = _BY_NAME.get(base_model)
    if found is not None:
        return found
    key = _compact(base_model)
    return _BY_COMPACT.get(key) if key else None


def type_by_tag(tag: str | None) -> BaseType | None:
    """The type a tag names, case ignored; None for a tag the table does not hold."""
    if not isinstance(tag, str):
        return None
    return _BY_TAG.get(tag.lower())


def all_types() -> tuple[BaseType, ...]:
    return _TYPES


def _name_parts(text: str) -> tuple[str, ...]:
    """A name's words and numbers: "Flux.2 Klein 9B" -> flux, 2, klein, 9, b. "4.0" counts as "4"."""
    text = _GLUED_NUMBER.sub(r"\1.\2", text.lower())
    return tuple(re.sub(r"(\.0+)+$", "", part) for part in _NAME_PART.findall(text))


def _numbered_names() -> tuple[tuple[tuple[str, ...], str, BaseType], ...]:
    """(parts, base, type) of every way to write a downloadable type with its number.

    A number after a "v" is left out: "Pony v7" may be the seventh version of a Pony LoRA.
    """
    names: dict[tuple[str, ...], tuple[str, BaseType]] = {}
    for base_type in _TYPES:
        if not base_type.local or not base_type.bases:
            continue
        for name, base in [*((base, base) for base in base_type.bases),
                           (base_type.label, base_type.bases[0]), (base_type.tag, base_type.bases[0])]:
            parts = _name_parts(name)
            numbers = [at for at, part in enumerate(parts) if part[0].isdigit()]
            if numbers and numbers[0] > 0 and parts[numbers[0] - 1] != "v":
                names.setdefault(parts, (base, base_type))
    return tuple((parts, base, base_type) for parts, (base, base_type) in names.items())


_NUMBERED_NAMES = _numbered_names()


def _places(parts: tuple[str, ...], text: tuple[str, ...]) -> list[tuple[int, int]]:
    """Where ``parts`` stand in ``text``, in a row, as (start, end)."""
    size = len(parts)
    return [(at, at + size) for at in range(len(text) - size + 1) if text[at : at + size] == parts]


def base_written_in(version_name: str, base_model: str) -> str:
    """The base a version's own name writes out with its number, when it is another than Civitai's; else "".

    "v1.0 Ideogram4.6" listed as Other is Ideogram 4.6: an uploader picks "Other" while Civitai
    has no entry for a new base. "" too when the name says two bases, says Civitai's as well,
    or says less than Civitai does ("Flux.1 v2" listed as Flux.1 Krea).
    """
    text = _name_parts(version_name or "")
    if not text or not base_model:
        return ""
    found = [
        (start, end, parts, base, base_type)
        for parts, base, base_type in _NUMBERED_NAMES
        for start, end in _places(parts, text)
        # "Krea 2 1": which of the two numbers is the base's is not certain.
        if not (end < len(text) and text[end].isdigit() and parts[-1].isdigit())
    ]
    # The longest name at a place: "Flux.2 Klein 9B Base", not the "Flux.2 Klein 9B" in it.
    longest = [
        hit for hit in found
        if not any(other[0] <= hit[0] and hit[1] <= other[1] and other[1] - other[0] > hit[1] - hit[0] for other in found)
    ]
    if len({hit[4].tag for hit in longest}) != 1:
        return ""
    _start, _end, parts, base, base_type = max(longest, key=lambda hit: len(hit[2]))
    listed = type_of(base_model)
    if listed is base_type:
        return ""
    names = [base_model, *((listed.label, listed.tag, *listed.bases) if listed else ())]
    own = [_name_parts(name) for name in names]
    if any(_places(name, text) for name in own if name):
        return ""
    if any(all(_says_less(part, name) for part in parts) for name in own):
        return ""
    if len(parts) == 2 and "." not in parts[1] and any(parts[0] in name for name in own):
        return ""  # "Krea 2" listed as Flux.1 Krea: maybe its second version
    return base


def _says_less(part: str, name: tuple[str, ...]) -> bool:
    """Whether a name has the part, or a closer number: "4" for "4.6"."""
    return part in name or (part.isdigit() and any(other.startswith(f"{part}.") for other in name))


def group_label(base_model: str | None) -> str:
    """The group a base model is listed under: its type's label, else its own name."""
    found = type_of(base_model)
    if found is not None:
        return found.label
    value = base_model.strip() if isinstance(base_model, str) else ""
    return value or UNKNOWN_FAMILY


def family_sort_key(family: str) -> tuple[int, str]:
    """Sort families alphabetically but keep the catch-all last."""
    return (1, "") if family == UNKNOWN_FAMILY else (0, family.lower())


def is_sdxl_based(base_model: str | None) -> bool:
    """True when the base model's type is built on SDXL (SDXL, Pony, Illustrious, NoobAI ...)."""
    found = type_of(base_model)
    return found is not None and found.architecture == "SDXL"


def lora_fits(lora_tag: str | None, model_tag: str | None) -> bool | None:
    """Whether a LoRA of one type works on a model of another; None when either type is unknown.

    True for the same type, and for a type whose LoRAs the model's type takes
    in part (a recorded crossover, such as Pony LoRAs on SDXL).
    """
    lora_type = type_by_tag(lora_tag)
    model_type = type_by_tag(model_tag)
    if lora_type is None or model_type is None:
        return None
    return lora_type is model_type or lora_type.tag in model_type.lora_from


def type_payload(base_type: BaseType | None) -> dict | None:
    """What the browser is told about a type."""
    if base_type is None:
        return None
    return {"tag": base_type.tag, "label": base_type.label, "loraFrom": list(base_type.lora_from)}
