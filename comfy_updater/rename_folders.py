"""Files filed under the wrong base: move them to the folder their base lives in.

A library kept in one folder per base (``loras/pony``, ``loras/ill``...) shows it
in the files themselves: most files in ``pony`` end in ``(pony)``. A base's home
is the folder that holds most of its files, where that base is also most of
what the folder holds. A file whose Civitai base has a home elsewhere, and that
sits in another base's home, moves there. Files in folders that are no base's
home (the root folder, a folder of one's own trainings) never move.

Folders follow tags in a library kept one folder per tag (a "tag library": a
parent folder where at least half the homes are named after their tag, new or
old). There a home not named after its tag moves to the folder of that name
beside it (``loras/zit`` -> ``loras/z-image-turbo``) with every file the dry run
lists in it, the files the renamer does not name included, and a file whose tag
has no home gets a folder of its tag beside its home (a split). Such a folder
may not exist yet; the apply creates it. Elsewhere the user's own folder names
are never changed.
"""

from __future__ import annotations

import copy
import os
from collections import Counter
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from .naming_check import needs_review
from .naming_scheme import bare_name, parse_stem
from .path_identity import path_key

NAMED = ("change", "unchanged")
FOLDER_FLAGS = {"exists", "collision"}

# A base's home holds at least this many of its files, and this share of them;
# the base is at least this share of what the folder holds.
MIN_FILES = 3
MIN_SHARE_OF_BASE = 0.6
MIN_SHARE_OF_FOLDER = 0.5

# An unnamed row that moves with its folder keeps its own fields here, so planning again can
# restore it whatever happened to it since (a model edit re-assembles "change" rows).
BEFORE_MOVE = "beforeMove"
_UNNAMED_FIELDS = ("status", "reason", "newStem", "parts", "changed", "flags", "selected", "beforeKeep")


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _name(folder: str) -> str:
    """A folder's own name, lowercased: a folder is named after a tag whatever the case."""
    return os.path.basename(os.path.normpath(str(folder))).lower()


def _root_keys(roots: Iterable) -> Set[str]:
    return {path_key(_norm(str(root))) for root in roots if str(root)}


def _may_leave(folder: str, target: str, roots: Set[str]) -> bool:
    """Whether a tag folder's files may go from ``folder`` to the new ``target`` folder: never out of a
    model root itself, never to a folder outside every root. Anything goes when no roots are known."""
    if not roots:
        return True
    if path_key(_norm(folder)) in roots:
        return False
    here = path_key(_norm(target))
    return any(here == top or here.startswith(top.rstrip(os.sep) + os.sep) for top in roots)


def _code(row: dict) -> str:
    """The base code a row ends up with: the new name's, or its current name's when it keeps it."""
    if row.get("status") in NAMED:
        return str((row.get("parts") or {}).get("base") or "")
    return parse_stem(str(row.get("oldStem") or "")).base


def home_folders(rows: Iterable[dict]) -> Dict[Tuple[str, str], str]:
    """{(parent folder, base code): the folder that is that base's home there}."""
    by_base: Dict[Tuple[str, str], Counter] = {}
    by_folder: Dict[str, Counter] = {}
    paths: Dict[str, str] = {}
    for row in rows:
        folder = str(row.get("folder") or "")
        code = _code(row)
        if not folder or not code:
            continue
        key = _norm(folder)
        paths.setdefault(key, folder)
        parent = _norm(os.path.dirname(folder))
        by_base.setdefault((parent, code), Counter())[key] += 1
        by_folder.setdefault(key, Counter())[code] += 1
    homes: Dict[Tuple[str, str], str] = {}
    for (parent, code), folders in by_base.items():
        folder, count = folders.most_common(1)[0]
        total = sum(folders.values())
        held = by_folder[folder]
        if count < MIN_FILES or count / total < MIN_SHARE_OF_BASE:
            continue
        if held[code] / sum(held.values()) < MIN_SHARE_OF_FOLDER:
            continue
        homes[(parent, code)] = paths[folder]
    return homes


def _old_tags(rows: Iterable[dict]) -> Dict[str, str]:
    """{normalised folder: the tag most of its files' current names end in}."""
    counts: Dict[str, Counter] = {}
    for row in rows:
        folder = str(row.get("folder") or "")
        code = parse_stem(str(row.get("oldStem") or "")).base
        if folder and code:
            counts.setdefault(_norm(folder), Counter())[code] += 1
    return {folder: counter.most_common(1)[0][0] for folder, counter in counts.items()}


def tag_libraries(homes: dict, rows: List[dict]) -> Set[str]:
    """The normalised parent folders kept one folder per tag.

    At least half their homes (``home_folders``) are named, in any case, after
    their new tag or after the tag most of their files' current names end in.
    """
    old = _old_tags(rows)
    named: Dict[str, Dict[str, bool]] = {}
    for (parent, code), home in homes.items():
        key = _norm(home)
        tags = {tag.lower() for tag in (code, old.get(key, "")) if tag}
        folders = named.setdefault(parent, {})
        folders[key] = folders.get(key, False) or _name(home) in tags
    return {parent for parent, folders in named.items() if 2 * sum(folders.values()) >= len(folders)}


class _Layout(NamedTuple):
    """What the rows say about their folders."""

    homes: Dict[Tuple[str, str], str]  # home_folders
    libraries: Set[str]  # tag_libraries
    home_keys: Set[str]  # the home folders, normalised
    live_keys: Set[str]  # the home folders holding a named row of their tag (see _live), normalised
    moving: Dict[str, str]  # tag_folder_moves
    roots: Set[str]  # the model roots, by _root_keys


def _live(homes: dict, rows: List[dict]) -> Set[Tuple[str, str]]:
    """(normalised home folder, tag) of the homes holding a named row of their tag.

    A tag that only the files the renamer does not name still end in (a stale
    one, from before the tags changed) names no folder.
    """
    named = {(_norm(str(row.get("folder") or "")), _code(row)) for row in rows if row.get("status") in NAMED}
    return {(_norm(home), code) for (_parent, code), home in homes.items() if (_norm(home), code) in named}


def _layout(rows: List[dict], roots: Iterable) -> _Layout:
    homes = home_folders(rows)
    libraries = tag_libraries(homes, rows)
    live = _live(homes, rows)
    home_keys = {_norm(home) for home in homes.values()}
    tops = _root_keys(roots)
    moving = _folder_moves(homes, libraries, home_keys, live, tops)
    return _Layout(homes, libraries, home_keys, {key for key, _tag in live}, moving, tops)


def _free_target(folder: str, target: str, home_keys: Set[str], roots: Set[str]) -> bool:
    """Whether files may go from ``folder`` to a new tag folder ``target``: never into a home (every
    folder that moves is one), never out of a model root, never outside them all."""
    return _norm(target) not in home_keys and _may_leave(folder, target, roots)


def _folder_moves(
    homes: dict, libraries: Set[str], home_keys: Set[str], live: Set[Tuple[str, str]], roots: Set[str]
) -> Dict[str, str]:
    codes: Dict[str, List[str]] = {}
    paths: Dict[str, str] = {}
    for (parent, code), home in homes.items():
        if parent in libraries:
            codes.setdefault(_norm(home), []).append(code)
            paths.setdefault(_norm(home), home)
    moves: Dict[str, str] = {}
    for key, found in codes.items():
        if len(found) != 1:
            continue  # the home of two tags evenly: neither names it
        code = found[0]
        if (key, code) not in live or _name(paths[key]) == code.lower() or not bare_name(code):
            continue
        home = os.path.normpath(paths[key])
        target = os.path.join(os.path.dirname(home), code)
        if _free_target(home, target, home_keys, roots):
            moves[key] = target
    return moves


def tag_folder_moves(rows: List[dict], *, roots: Iterable = ()) -> Dict[str, str]:
    """{normalised home folder: the folder it moves to} for the homes in a tag library not named after their tag.

    The new folder is the one named after the tag beside the home. Nothing
    moves for a tag that is no plain folder name (``bare_name``), for a tag no
    named row in the home carries (only the renamer's unnamed files still end in
    it), or onto another home. With the model ``roots`` given, a home that is a
    root itself, or whose new folder would be outside every root, moves nothing.
    """
    return _layout(rows, roots).moving


def _named_target(row: dict, folder: str, layout: _Layout) -> str:
    """Where a named row in a home goes: its tag's home, or the folder that home moves to; else, in a
    tag library, the folder named after its tag beside its own (a split). "" when it has none."""
    code = _code(row)
    if not code:
        return ""
    parent = _norm(os.path.dirname(folder))
    home = layout.homes.get((parent, code))
    if home:
        return layout.moving.get(_norm(home), home)
    live = _norm(folder) in layout.live_keys
    if parent in layout.libraries and live and bare_name(code) and _name(folder) != code.lower():
        target = os.path.join(os.path.dirname(os.path.normpath(folder)), code)
        return target if _free_target(folder, target, layout.home_keys, layout.roots) else ""
    return ""


def _restore_unnamed(row: dict) -> Optional[Tuple[str, List[str]]]:
    """Undo an earlier plan's move of an unnamed row with its folder.

    Returns the folder it was moving to and the folder flags ("exists",
    "collision") found for that move since; None for a row that was not moved so.
    """
    before = row.pop(BEFORE_MOVE, None)
    if not isinstance(before, dict):
        return None
    found = [flag for flag in row.get("flags") or [] if flag in FOLDER_FLAGS]
    target = str(row.pop("newFolder", None) or "")
    for key in _UNNAMED_FIELDS:
        if key in before:
            row[key] = before[key]
        else:
            row.pop(key, None)
    return target, found


def restore_moved_rows(rows: Iterable[dict]) -> Dict[int, Tuple[str, List[str]]]:
    """Give the unnamed rows an earlier ``plan_moves`` moved with their folder their own fields back.

    For a caller that changes rows before planning again (a model edit), so it
    sees them as the dry run listed them. Returns, by ``id(row)``, the folder
    each was moving to and the "exists"/"collision" flags found for that move
    since: pass it to ``plan_moves(..., earlier=...)`` so a row moving there
    again keeps them.
    """
    earlier: Dict[int, Tuple[str, List[str]]] = {}
    for row in rows:
        restored = _restore_unnamed(row)
        if restored is not None:
            earlier[id(row)] = restored
    return earlier


def _move_with_folder(row: dict, target: str, folder_flags: List[str]) -> None:
    """An unnamed row moves with its folder under its own name: a "change" of the folder only."""
    row[BEFORE_MOVE] = {key: copy.deepcopy(row[key]) for key in _UNNAMED_FIELDS if key in row}
    flags = list(row.get("flags") or [])
    flags += [flag for flag in folder_flags if flag not in flags]
    row.update(
        newFolder=target,
        status="change",
        newStem=row.get("oldStem"),
        changed=["folder"],
        flags=flags,
        selected=not needs_review(flags),
    )


def plan_moves(
    rows: List[dict],
    *,
    skip_flags: Iterable[str] = ("base-conflict",),
    roots: Iterable = (),
    earlier: Optional[Dict[int, Tuple[str, List[str]]]] = None,
) -> None:
    """Set ``newFolder`` on the rows that move (and drop it elsewhere).

    A named row in a home moves to its tag's home when that is another folder;
    in a tag library it goes where its tag's folder is or will be: the new
    folder of a home that moves, or, for a tag with no home, a folder of its
    own beside its home. A home that moves takes along the rows the renamer
    does not name, under their own names; not a duplicate, which is offered
    for the Recycle Bin instead. A row that only moves becomes a "change". A
    row whose base Civitai may have wrong (a ``base-conflict`` flag) stays where
    it is. With the model ``roots`` given, no file leaves a root for a tag folder
    (a root is never a home that moves, nor split) and no tag folder is outside
    every root. Planning again first restores the unnamed rows an earlier plan
    moved (``restore_moved_rows``; ``earlier`` is its result when the caller
    restored them already).
    """
    skip = set(skip_flags)
    earlier = dict(earlier or {})
    earlier.update(restore_moved_rows(rows))
    layout = _layout(rows, roots)
    moving = layout.moving
    for row in rows:
        moved = bool(row.pop("newFolder", None))
        folder = str(row.get("folder") or "")
        here = _norm(folder)
        doubtful = any(str(flag).split(":", 1)[0] in skip for flag in row.get("flags") or [])
        if row.get("status") not in NAMED:
            if here in moving and not doubtful and row.get("status") != "duplicate":
                old_target, found = earlier.get(id(row), ("", []))
                # Folder flags found for this very move still hold; for another target they do not apply.
                same = bool(old_target) and _norm(old_target) == _norm(moving[here])
                _move_with_folder(row, moving[here], found if same else [])
            continue
        target = "" if doubtful or here not in layout.home_keys else _named_target(row, folder, layout)
        if target and _norm(target) != here:
            row["newFolder"] = target
            if row.get("status") == "unchanged":
                row["status"] = "change"
                row["selected"] = not needs_review(row.get("flags"))
            changed = list(row.get("changed") or [])
            if "folder" not in changed:
                changed.append("folder")
            row["changed"] = changed
        elif moved:
            row["changed"] = [part for part in row.get("changed") or [] if part != "folder"]
            if row.get("newStem") == row.get("oldStem"):
                row["status"] = "unchanged"
                row["selected"] = False


def target_folder(row: dict) -> str:
    """Where a row's files end up: its new folder, else the folder it is in."""
    return str(row.get("newFolder") or row.get("folder") or "")


def recheck_folder_flags(rows: List[dict], folders: Set[str], listing: Dict[str, Set[str]]) -> None:
    """Recompute "exists" and "collision" for the named rows that come from or go to these folders.

    ``folders`` and ``listing`` key folders by ``path_key``; ``listing`` holds the
    stems on disk per folder, by ``path_key`` too. A stem on disk counts as free
    when a named row of this dry run takes its file away (renamed or moved).
    """
    named = [row for row in rows if row.get("status") in NAMED]
    leaving: Dict[str, Set[str]] = {}
    by_new: Dict[Tuple[str, str], List[dict]] = {}
    for row in named:
        source = path_key(str(row.get("folder") or ""))
        if row.get("status") == "change":
            leaving.setdefault(source, set()).add(path_key(str(row.get("oldStem") or "")))
        by_new.setdefault((path_key(target_folder(row)), path_key(str(row.get("newStem") or ""))), []).append(row)
    for row in named:
        target = path_key(target_folder(row))
        if target not in folders and path_key(str(row.get("folder") or "")) not in folders:
            continue
        new = path_key(str(row.get("newStem") or ""))
        flags = [flag for flag in row.get("flags") or [] if flag not in FOLDER_FLAGS]
        if row.get("status") == "change":
            on_disk = set(listing.get(target) or ()) - leaving.get(target, set())
            if new in on_disk:
                flags.append("exists")
            if len(by_new[(target, new)]) > 1:
                flags.append("collision")
        row["flags"] = flags
        row["selected"] = row.get("status") == "change" and not needs_review(flags)


def move_target_folders(rows: Iterable[dict]) -> Set[str]:
    """The folders the rows' files move into, by ``path_key``."""
    return {path_key(str(row["newFolder"])) for row in rows if row.get("newFolder")}


