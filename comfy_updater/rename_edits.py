"""Editing a finished dry run: what the user decided for a model or a file, and its rows rebuilt from it. No AI."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Iterable

from .naming_check import base_named_by, base_vocabulary, name_check_flags, needs_review, users_own_words, xl_is_base
from .naming_scheme import NameParts, assemble, format_part, parse_stem
from .path_identity import path_key
from .rename_folders import OWN_NAME_REASONS, plan_moves, recheck_folder_flags, restore_moved_rows
from .renamer import (
    _changed,
    _disk_stems,
    _mark_version_clashes,
    _names_from_files,
    _parts_flags,
    keep_own_names,
    mark_tag_choices,
    title_clash_models,
)

NAMED_STATUSES = ("change", "unchanged")
# Flags recomputed on every re-assembly.
_RECOMPUTED_FLAG_KINDS = {
    # from the parts themselves
    "empty", "forbidden", "separator", "non-ascii", "reserved", "trailing", "base-word", "version-format",
    "type-word", "base-number", "creator-in-title", "title-in-version", "noise-word",
    # from the folder the file is in or goes to
    "exists", "collision",
    # clashes with the model's other versions, or with another model's title
    "version-clash", "title-clash",
    # (older dry runs flagged files that kept their download name; no longer)
    "official-file",
}
# Where the creator came from: dropped once the user decides the creator.
_MAKER_FLAGS = {"maker-from-description", "maker-not-in-description", "creator-from-file-name", "maker-unknown"}
_ASSEMBLED_KEYS = ("newStem", "newFolder", "parts", "changed", "flags", "status")


# --- what may be decided, and remembering it ---------------------------------------


def _decision_problem(payload: dict, model_rows: list) -> str:
    """A decision's ids must belong to that model's rows in the dry run."""
    if payload.get("askAgain") is True:
        return ""
    file_keys = {str(row.get("fileKey")) for row in model_rows}
    version_ids = {str(row.get("versionId")) for row in model_rows}
    if "fileKey" in payload and payload["fileKey"] not in file_keys:
        return "That fileKey is not one of this model's rows."
    if "versionId" in payload and payload["versionId"] not in version_ids:
        return "That versionId is not one of this model's rows."
    if "version" in payload and not (payload.get("fileKey") or payload.get("versionId")):
        return "A version needs a versionId or fileKey."
    if "keep" in payload and not payload.get("fileKey"):
        return "Keep needs a fileKey."
    return ""


def _tag_problem(payload: dict, file_rows: list, old_codes: dict) -> str:
    """A choice for a file must name a file of the dry run that keeps its own name and ends in an old code
    two types shared, and one of the tags that code became ("" keeps it as it is)."""
    if not file_rows:
        return "That fileKey is not one of this dry run's rows."
    if payload.get("askAgain") is True:
        return ""
    if "tag" not in payload:
        return "A tag (or \"\" to keep the file as it is) is required."
    for row in file_rows:
        if row.get("reason") not in OWN_NAME_REASONS:
            return "Only a file that keeps its own name takes a tag you pick."
        code = parse_stem(str(row.get("oldStem") or "")).base.lower()
        tags = {format_part(str(tag)) for tag in old_codes.get(code) or ()}
        if len(tags) < 2:
            return "Its name ends in no old code of more than one base type."
        if payload["tag"] and format_part(payload["tag"]) not in tags:
            return f'"{payload["tag"]}" is not one of the tags "{code}" became: {", ".join(sorted(tags))}.'
    return ""


def save_decision(decisions, payload: dict, model_rows: list[dict]) -> None:
    """Remember one edit of the Rename panel (a normalised decision payload) for the model of ``model_rows``.

    A file whose own name an Apply kept (``DecisionStore.lock_own_names``) takes the name
    you type for its model, its version or itself from then on.
    """
    model_id = str(payload.get("modelId") or "")
    if payload.get("askAgain") is True:
        decisions.ask_again(
            model_id,
            sorted({str(row.get("versionId")) for row in model_rows}),
            sorted({str(row.get("fileKey")) for row in model_rows}),
        )
        return
    yours: set = set()
    if "title" in payload or "creator" in payload:
        decisions.set_model(model_id, title=payload.get("title"), creator=payload.get("creator"))
        yours.update(str(row.get("fileKey")) for row in model_rows)
    if "version" in payload:
        if payload.get("fileKey"):
            decisions.set_file(payload["fileKey"], version=payload["version"])
            yours.add(str(payload["fileKey"]))
        else:
            decisions.set_version(payload["versionId"], payload["version"])
            yours.update(
                str(row.get("fileKey")) for row in model_rows if str(row.get("versionId")) == str(payload["versionId"])
            )
    if "keep" in payload:
        decisions.set_file(payload["fileKey"], keep=payload["keep"])
    decisions.forget_own_names(sorted(yours))


def save_tag_decision(decisions, payload: dict) -> None:
    """Remember your choice for a file whose name ends in an old code two types shared (a payload
    ``_tag_problem`` passed): the tag you picked, "" to keep it as it is, or Ask again to forget it."""
    if payload.get("askAgain") is True:
        decisions.forget_tag(payload["fileKey"])
    else:
        decisions.set_file(payload["fileKey"], tag=format_part(payload["tag"]))


# --- the rows, rebuilt ------------------------------------------------------------


def reassemble_rows(
    rows: list[dict],
    decisions,
    base_codes,
    folder_listing: dict,
    *,
    model_id: str,
    asked_again: bool = False,
    roots: Iterable = (),
) -> list[dict]:
    """Rebuild one model's rows from their parts and the saved decisions; no AI.

    ``rows`` is the whole dry run (its dicts are updated in place, so the job keeps
    the result); ``folder_listing`` maps each lowercased folder of the model to the
    lowercased stems on disk there; ``roots`` are the model roots, which no tag
    folder moves or leaves (``plan_moves``). Collisions and existing names are rechecked for
    every row in those folders, version clashes for the model's rows, and title
    clashes for every row. Returns the model's rows plus every other row whose
    name, flags or selection changed (other models' rows in the same folders, or
    of the same creator and title).
    """
    model_id = str(model_id)
    mine = [row for row in rows if str(row.get("modelId")) == model_id]
    before = {id(row): _row_state(row) for row in rows}
    folders = _folders_of(mine)
    # Files that only go along with their folder are what the dry run listed until planned again
    # below: a kept file is kept (and can be un-kept), an unnamed one is not re-assembled.
    moved_before = restore_moved_rows(rows)
    model_decision = decisions.model(model_id)
    for row in mine:
        status = row.get("status")
        if status in NAMED_STATUSES or (status == "kept" and row.get("reason") in ("kept-by-you", "dry-run-again")):
            _reassemble_row(row, model_decision, decisions, base_codes)
        if asked_again and row.get("status") in NAMED_STATUSES and "ask-again" not in row["flags"]:
            # The AI names it afresh on the next dry run.
            row["flags"].append("ask-again")
    _mark_version_clashes(mine)

    def decided(row: dict) -> bool:
        return (
            "title" in model_decision
            or "creator" in model_decision
            or decisions.file(row.get("fileKey") or "").get("version") is not None
            or decisions.version(row.get("versionId") or "") is not None
        )

    # Versions still alike: the user's own names, as on the dry run.
    _names_from_files(mine, decided)
    keep_own_names(mine, lambda row: decisions.file(row.get("fileKey") or "").get("ownName") is True)
    # Before the moves: a file that only goes along with its folder keeps its name, so no title clash.
    _recheck_title_clashes(rows, decisions)
    mark_tag_choices(mine, decisions)
    return _replan(rows, mine, folders, folder_listing, base_codes, roots, moved_before, before)


def retag_rows(
    rows: list[dict], decisions, base_codes, folder_listing: dict, *, file_key: str, roots: Iterable = ()
) -> list[dict]:
    """Plan the dry run again after your choice for one file whose name ends in an old code two types
    shared (``save_tag_decision``): the tag you picked, kept as it is, or asked again. Like
    ``reassemble_rows``, for that file's rows; returns them plus every other row that changed."""
    mine = [row for row in rows if str(row.get("fileKey") or "") == file_key]
    folders = _folders_of(mine)
    before = {id(row): _row_state(row) for row in rows}
    moved_before = restore_moved_rows(rows)
    mark_tag_choices(mine, decisions)
    return _replan(rows, mine, folders, folder_listing, base_codes, roots, moved_before, before)


def _folders_of(rows: list[dict]) -> set:
    """The folders these rows are in and move into, by ``path_key``."""
    folders = {path_key(str(row.get("folder") or "")) for row in rows}
    return folders | {path_key(str(row["newFolder"])) for row in rows if row.get("newFolder")}


def _replan(rows, mine, folders, folder_listing, base_codes, roots, earlier, before) -> list[dict]:
    """Plan the moves again (a base that changed moves the file as on the dry run), recheck the names in
    the folders of ``mine`` and where they go; return ``mine`` and every other row that changed."""
    plan_moves(
        rows, roots=[str(root) for root in roots], learned=base_codes.raw_codes(), earlier=earlier,
        old_codes=base_codes.old_codes(),
    )
    for row in mine:
        target = str(row.get("newFolder") or "")
        if target:
            folders.add(path_key(target))
            if path_key(target) not in folder_listing:
                folder_listing[path_key(target)] = _disk_stems(Path(target))
    recheck_folder_flags(rows, folders, folder_listing)
    mine_ids = {id(row) for row in mine}
    return [
        row for row in rows
        if id(row) in mine_ids or (id(row) in before and before[id(row)] != _row_state(row))
    ]


def _row_state(row: dict) -> tuple:
    return (row.get("newStem"), row.get("status"), row.get("selected"), tuple(row.get("flags") or ()))


def _reassemble_row(row: dict, model_decision: dict, decisions, base_codes) -> None:
    file_decision = decisions.file(row.get("fileKey") or "")
    if file_decision.get("keep") is True:
        _keep(row)
        return
    if row.get("status") == "kept" and not _unkeep(row):
        return

    parts, decided = _decided_parts(row, model_decision, file_decision, decisions)
    flags = _settle_base_conflicts(row, base_codes)
    base_model = row.get("baseModel") or ""
    code = base_codes.code(base_model) if base_model else None
    if code is not None:
        parts["base"] = format_part(code)
        flags = [flag for flag in flags if flag != "new-base-code"]

    undecided_words = set()
    for name in ("title", "version"):
        if name not in decided:
            undecided_words.update(format_part(str(parts.get(name) or "")).split())
    flags = [flag for flag in flags if not _is_outdated(flag, decided, undecided_words)]

    name_parts = NameParts(
        creator=str(parts.get("creator") or ""),
        title=str(parts.get("title") or ""),
        version=str(parts.get("version") or ""),
        precision=str(parts.get("precision") or ""),
        base=str(parts.get("base") or ""),
    )
    flags += _parts_flags(name_parts)
    flags += users_own_words(
        _name_check_flags(row, name_parts, base_codes), decided, name_parts.title, name_parts.version
    )
    old_stem = str(row.get("oldStem") or "")
    new_stem = assemble(name_parts)
    moves = bool(row.get("newFolder"))
    row.update(
        newStem=new_stem,
        parts=asdict(name_parts),
        changed=_changed(old_stem, name_parts) + (["folder"] if moves else []),
        flags=list(dict.fromkeys(flags)),
        status="unchanged" if new_stem == old_stem and not moves else "change",
        reason="",
    )


def _keep(row: dict) -> None:
    """Keep the file as it is: where it is, under its name."""
    if row.get("status") != "kept":
        # Remembered so "keep" can be undone without asking the AI again.
        row["beforeKeep"] = {key: row.get(key) for key in _ASSEMBLED_KEYS}
    old_stem = str(row.get("oldStem") or "")
    row.update(
        status="kept", reason="kept-by-you", newStem=old_stem, parts=asdict(parse_stem(old_stem)),
        changed=[], flags=[], selected=False,
    )
    row.pop("newFolder", None)


def _unkeep(row: dict) -> bool:
    """Bring back the name the row had before "keep"; False when it never had one."""
    before = row.pop("beforeKeep", None)
    if not isinstance(before, dict):
        # Kept before this dry run, so the AI never named it: the next run will.
        row.update(reason="dry-run-again", selected=False)
        return False
    row.update(before)
    if not row.get("newFolder"):
        row.pop("newFolder", None)
    row["reason"] = ""
    return True


def _decided_parts(row: dict, model_decision: dict, file_decision: dict, decisions) -> tuple[dict, set]:
    """The row's name parts with the user's decisions in them, and which parts those decided."""
    parts = dict(row.get("parts") or {})
    if file_decision.get("ownName") is True:
        # An own name an Apply kept stays (``keep_own_names``): the model's name is not this file's.
        return parts, set()
    yours = {name: model_decision[name] for name in ("creator", "title") if name in model_decision}
    if yours:
        # The model's name is yours now, no longer the file's: Apply locks it as for any name you typed.
        row.pop("nameSource", None)
    version = file_decision.get("version")
    if version is None:
        version = decisions.version(row.get("versionId") or "")
    if version is not None:
        yours["version"] = version
    parts.update((name, format_part(text)) for name, text in yours.items())
    return parts, set(yours)


def _settle_base_conflicts(row: dict, base_codes) -> list[str]:
    """The row's flags. An older dry run flagged a version named for another base; the row now takes that base."""
    flags = list(row.get("flags") or [])
    for flag in list(flags):
        kind, _, word = flag.partition(":")
        if kind != "base-conflict":
            continue
        named = base_named_by(
            word, base_codes.met(), exclude=str(row.get("baseModel") or ""), aliases=base_codes.raw_codes()
        )
        if named:
            row["civitaiBaseModel"] = row.get("baseModel")
            row["baseModel"] = named
            row["baseFrom"] = "version-name"
            flags.remove(flag)
    return flags


def _is_outdated(flag: str, decided: set, undecided_words: set) -> bool:
    """Whether a flag goes: recomputed for the parts as they are now, or settled by what the user decided."""
    kind, _, word = flag.partition(":")
    return (
        kind in _RECOMPUTED_FLAG_KINDS
        or (flag in _MAKER_FLAGS and "creator" in decided)
        or (kind == "glued-name" and "title" in decided)
        or (kind == "invented" and word.lower() not in undecided_words)
        or (flag == "unparsed" and {"title", "version"} <= decided)
    )


def _name_check_flags(row: dict, parts: NameParts, base_codes) -> list:
    """The renamer's base-word and version-format check, on the parts as they are now."""
    base_model = str(row.get("baseModel") or "")
    names = [base_model, parts.base]
    names.extend(name for name in row.get("modelBaseModels") or [] if isinstance(name, str))
    for known, code in base_codes.met().items():
        names.extend((known, code))
    names.extend(base_codes.raw_codes().values())
    return name_check_flags(
        parts.title, parts.version, base_vocabulary(names), xl_base=xl_is_base(base_model), base_model=base_model,
        creator=parts.creator,
    )


def _recheck_title_clashes(rows: list[dict], decisions) -> None:
    """Recompute "title-clash" on every named row, and the selection of rows whose flags changed."""
    clashing = title_clash_models(rows, lambda model_id: "title" in decisions.model(model_id))
    for row in rows:
        if row.get("status") not in NAMED_STATUSES:
            continue
        old = list(row.get("flags") or [])
        flags = [flag for flag in old if flag != "title-clash"]
        if str(row.get("modelId")) in clashing:
            flags.append("title-clash")
        if flags != old:
            row["flags"] = flags
            row["selected"] = row.get("status") == "change" and not needs_review(flags)
