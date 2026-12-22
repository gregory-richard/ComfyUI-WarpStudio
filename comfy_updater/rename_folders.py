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

A re-sort that only partly happened (rows left unticked, a locked file, a
stopped apply, an old folder an unarchive made again) is finished by the next
plan, though the old folder may be no home any more: in a tag library, a folder
named after an old tag of its files (the tag their current names end in, or the
learned code of their base) sends them where their new tag's files are, and
the files the renamer does not name follow. The rule goes by the folder's name,
so a folder the user named (``GR``) holding files of an old tag stays. A folder
named after a tag some base still carries (``pony``, though NoobAI's old code
was "pony" too) is no old tag's folder, and files in the folder of their own
tag stay there. A home already named after a type's tag never moves as a
whole: when another type is most of it (NoobAI LoRAs in ``pony``), their files
split out to their own tag's folder and the rest stays.

A file that keeps its own name (its release is gone, it is not the release's
main file...) and ends in an old code (``(krea2)``, a code the library learned
before the table) takes the current tag for it when it moves, or sits in a
folder named after a current tag, and that tag is certain: the old code became
exactly one tag, or its own info (the base its sidecar names) names one of the
tags the code became. Everything else in its name stays. An old code two types
shared (``flux2k9b`` was Klein 9B's and 9B-base's) that its own info does not
settle is never guessed, from its folder or its neighbours: the file stays where
it is under its own name, with a "base-unsure" flag for the user to look at,
on every plan, until its name ends in a current tag. In a tag library a file
that keeps its own name and ends in a current tag is filed like a named file
of that tag in its folder (out of a home; a folder of yours holding named files
keeps it), and leaves a folder with no named file that is no home (what an
Apply leaves of an old folder) for its tag's home or a folder of that tag the
rows know of, never a new one. A named file whose info has no base
(found elsewhere) and that goes along with its folder into a folder named after
a current tag takes that tag.

Where a file goes does not depend on whether an earlier dry run renamed it. A
file the renamer does not name that ends in an old code counts for no base when
the homes are found (it says nothing certain about which base it is), and a
folder named after a base's old code is still named after its tag. Such a folder
that would be the home of the one tag its code became, were those files counted
for it, still counts when deciding whether a library is kept one folder per tag. A file that
goes along with its folder but ends in another current tag goes to that tag's
folder instead: a mixed folder splits.
"""

from __future__ import annotations

import copy
import os
from collections import Counter
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from .base_types import type_by_tag, type_of
from .naming_check import needs_review
from .naming_scheme import _BASE_SUFFIX, PART_NAMES, NameParts, assemble, bare_name, format_part, parse_stem
from .path_identity import path_key

NAMED = ("change", "unchanged")
FOLDER_FLAGS = {"exists", "collision"}
# The reason of a model file listed only because its folder moves (no Civitai info: the dry run
# does not cover it otherwise). Such rows go along with their folder but never say where a home is.
UNTRACKED = "no-civitai-info"

# A base's home holds at least this many of its files, and this share of them;
# the base is at least this share of what the folder holds.
MIN_FILES = 3
MIN_SHARE_OF_BASE = 0.6
MIN_SHARE_OF_FOLDER = 0.5

# An unnamed row that moves with its folder keeps its own fields here, so planning again can
# restore it whatever happened to it since (a model edit re-assembles "change" rows).
BEFORE_MOVE = "beforeMove"
_UNNAMED_FIELDS = ("status", "reason", "newStem", "parts", "changed", "flags", "selected", "beforeKeep", "baseTags")
# A named row whose info has no base that took the tag of the folder it moves into keeps its own fields
# here, for the same reason (``_take_folder_tag``). Not ``BEFORE_MOVE``: its name is still a named one.
BEFORE_TAG = "beforeTag"

# Kept rows whose files keep their own names: an old code at the end of the name may give way to the
# current tag (``_new_tag``). Not "kept-by-you": that name is the user's choice.
OWN_NAME_REASONS = frozenset({"not-on-civitai", "release-gone", "not-main-file", "type-mismatch", UNTRACKED})


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _name(folder: str) -> str:
    """A folder's own name, lowercased: a folder is named after a tag whatever the case."""
    return os.path.basename(os.path.normpath(str(folder))).lower()


def _root_keys(roots: Iterable) -> Set[str]:
    return {path_key(_norm(str(root))) for root in roots if str(root)}


def _drive(folder: str) -> Optional[int]:
    """The drive a folder is on (a link counts for the folder it opens), or that of the nearest folder
    above it that exists. None when it cannot be read."""
    path = os.path.abspath(folder)
    while True:
        try:
            return os.stat(path).st_dev
        except FileNotFoundError:
            above = os.path.dirname(path)
            if above == path:
                return None
            path = above
        except OSError:
            return None


class _Reach:
    """Where a folder's files may go."""

    def __init__(self, roots: Iterable) -> None:
        self._roots = _root_keys(roots)
        self._drives: Dict[str, Optional[int]] = {}

    def same_drive(self, folder: str, target: str) -> bool:
        """No file can be renamed from one drive to another (a folder may be a link to one)."""
        for path in (folder, target):
            if _norm(path) not in self._drives:
                self._drives[_norm(path)] = _drive(path)
        here, there = self._drives[_norm(folder)], self._drives[_norm(target)]
        return here is None or there is None or here == there

    def allows(self, folder: str, target: str) -> bool:
        """Whether a tag folder's files may go from ``folder`` to the new ``target`` folder: never out of a
        model root itself, never to a folder outside every root (anything goes when no roots are known),
        never to another drive."""
        if self._roots:
            here = path_key(_norm(target))
            if path_key(_norm(folder)) in self._roots:
                return False
            if not any(here == top or here.startswith(top.rstrip(os.sep) + os.sep) for top in self._roots):
                return False
        return self.same_drive(folder, target)


def _code(row: dict) -> str:
    """The base code a row ends up with: the new name's, or its current name's when it keeps it, as
    names carry it ("(SDXL)" is sdxl)."""
    if row.get("status") in NAMED:
        return str((row.get("parts") or {}).get("base") or "")
    return format_part(parse_stem(str(row.get("oldStem") or "")).base)


def home_folders(rows: Iterable[dict], code_of: Optional[Callable[[dict], str]] = None) -> Dict[Tuple[str, str], str]:
    """{(parent folder, base code): the folder that is that base's home there}. ``code_of`` is the base code
    a row counts for ("" for none), ``_code`` by default."""
    code_of = code_of or _code
    by_base: Dict[Tuple[str, str], Counter] = {}
    by_folder: Dict[str, Counter] = {}
    paths: Dict[str, str] = {}
    for row in rows:
        folder = str(row.get("folder") or "")
        code = code_of(row)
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


def tag_libraries(homes: dict, rows: List[dict], old_names: Optional[Dict[str, Iterable[str]]] = None) -> Set[str]:
    """The normalised parent folders kept one folder per tag.

    At least half their homes (``home_folders``) are named, in any case, after
    their new tag, after the tag most of their files' current names end in, or
    after an old code that became their tag (``old_names``: {old code,
    lowercased: the tags it became, lowercased}). So a folder still named after
    the old code of files an earlier apply renamed but did not move counts.
    """
    old = _old_tags(rows)
    old_names = old_names or {}
    named: Dict[str, Dict[str, bool]] = {}
    for (parent, code), home in homes.items():
        key = _norm(home)
        tags = {tag.lower() for tag in (code, old.get(key, "")) if tag}
        folders = named.setdefault(parent, {})
        was = code.lower() in old_names.get(_name(home), ())
        folders[key] = folders.get(key, False) or _name(home) in tags or was
    return {parent for parent, folders in named.items() if 2 * sum(folders.values()) >= len(folders)}


class _Layout(NamedTuple):
    """What the rows say about their folders."""

    homes: Dict[Tuple[str, str], str]  # home_folders
    libraries: Set[str]  # tag_libraries
    home_keys: Set[str]  # the home folders, normalised
    live_keys: Set[str]  # the home folders holding a named row of their tag (see _live), normalised
    moving: Dict[str, str]  # _folder_moves
    reach: _Reach
    learned: Dict[str, str]  # {base model: its learned code}, the code its files had before the table
    following: Dict[str, str]  # {normalised folder named after an old tag: where its files go} (see _following)
    paths: Dict[str, str]  # {normalised folder: the folder as the rows spell it}, of the files the dry run covers
    old_codes: Dict[str, Dict[str, str]]  # {old code: {tag it became, lowercased: the tag}} (BaseCodeStore.old_codes)
    current: Set[str]  # the tags bases carry now besides the table's, lowercased: the named rows' and old_codes'
    named: Set[str]  # the folders holding a named row, normalised


def _live(homes: dict, rows: List[dict]) -> Set[Tuple[str, str]]:
    """(normalised home folder, tag) of the homes holding a named row of their tag.

    A tag that only the files the renamer does not name still end in (a stale
    one, from before the tags changed) names no folder.
    """
    named = {(_norm(str(row.get("folder") or "")), _code(row)) for row in rows if row.get("status") in NAMED}
    return {(_norm(home), code) for (_parent, code), home in homes.items() if (_norm(home), code) in named}


def _as_listed(row: dict) -> dict:
    """A row as the dry run listed it: one an earlier plan moved with its folder, as it was (a copy)."""
    before = row.get(BEFORE_MOVE)
    if not isinstance(before, dict):
        return row
    listed = {key: value for key, value in row.items() if key not in _UNNAMED_FIELDS and key != "newFolder"}
    listed.update(before)
    return listed


def _layout(
    rows: List[dict],
    roots: Iterable,
    learned: Optional[Dict[str, str]] = None,
    old_codes: Optional[Dict[str, Iterable[str]]] = None,
) -> _Layout:
    # The files listed only because their folder moves say nothing about where the homes are.
    tracked = [_as_listed(row) for row in rows if row.get("reason") != UNTRACKED]
    olds = {
        str(code).lower(): {str(tag).lower(): format_part(str(tag)) for tag in tags} for code, tags in (old_codes or {}).items()
    }
    current = {_code(row).lower() for row in tracked if row.get("status") in NAMED and _code(row)}
    current.update(tag for tags in olds.values() for tag in tags)
    # A file the renamer does not name that ends in an old code says nothing certain about its base:
    # counted for one, your own folder of "(zit)" trainings could take the Turbo home from the real one.
    homes = home_folders(tracked, lambda row: "" if row.get("status") not in NAMED and _code(row).lower() in olds else _code(row))
    old_names = {code: set(tags) for code, tags in olds.items()}
    for code, tags in _learned_tags(tracked, dict(learned or {})).items():
        old_names.setdefault(code, set()).update(tags)
    libraries = tag_libraries(_with_old_code_homes(homes, tracked, olds), tracked, old_names)
    live = _live(homes, tracked)
    home_keys = {_norm(home) for home in homes.values()}
    reach = _Reach(roots)
    moving = _folder_moves(homes, libraries, home_keys, live, reach)
    paths: Dict[str, str] = {}
    for row in tracked:  # a folder of files without Civitai info alone follows no tag
        folder = str(row.get("folder") or "")
        if folder:
            paths.setdefault(_norm(folder), folder)
    named = {_norm(str(row.get("folder") or "")) for row in tracked if row.get("status") in NAMED and row.get("folder")}
    layout = _Layout(
        homes, libraries, home_keys, {key for key, _tag in live}, moving, reach, dict(learned or {}), {}, paths,
        olds, current - set(olds), named,
    )
    return layout._replace(following=_following(tracked, layout))


def _with_old_code_homes(homes: dict, rows: List[dict], olds: Dict[str, Dict[str, str]]) -> dict:
    """``homes``, plus the folders named after an old code that would be the home of the one tag it became
    if the files there ending in that code counted for it: for ``tag_libraries`` only.

    Lora\\zit holding two Turbo LoRAs and five of your own "(zit)" trainings is no home (your files count
    for no base), but it still says the library is kept one folder per tag, as it will once the code is
    swapped.
    """

    def code_of(row: dict) -> str:
        code = _code(row)
        tags = olds.get(code.lower()) if row.get("status") not in NAMED else None
        if tags is None:
            return code
        return next(iter(tags.values())) if len(tags) == 1 else ""

    found = dict(homes)
    for (parent, code), home in home_folders(rows, code_of).items():
        if (parent, code) not in found and code.lower() in olds.get(_name(home), {}):
            found[(parent, code)] = home
    return found


def _old_tags_of(row: dict, learned: Dict[str, str]) -> Set[str]:
    """The tags a row's file was filed under, lowercased: the one its current name ends in, and the
    learned code of its base (the tag its files carried before the table gave it a new one)."""
    tags = (parse_stem(str(row.get("oldStem") or "")).base, str(learned.get(str(row.get("baseModel") or "")) or ""))
    return {tag.lower() for tag in tags if tag}


def _learned_tags(rows: List[dict], learned: Dict[str, str]) -> Dict[str, Set[str]]:
    """{learned code, lowercased: the tags the bases that learned it carry now}. A base's tag now is
    its named rows' tag, else the table's, else the learned code itself (a base the table does not
    know keeps it). So a code two types shared ("pony", Pony's and NoobAI's) stands for both."""
    named: Dict[str, str] = {}
    for row in rows:
        code = _code(row) if row.get("status") in NAMED else ""
        if code:
            named.setdefault(str(row.get("baseModel") or ""), code.lower())
    tags: Dict[str, Set[str]] = {}
    for base, old in learned.items():
        if not old:
            continue
        base_type = type_of(base)
        now = named.get(base) or (base_type.tag if base_type else str(old))
        tags.setdefault(str(old).lower(), set()).add(now.lower())
    return tags


def _renamed_tags(rows: List[dict], learned: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    """{normalised parent folder: {old tag: new tag}} from the named rows there, for an old tag that
    became exactly one new tag and is no base's tag any more.

    An old tag a named row still carries, or the table's tag of a type, is still a tag ("pony" with
    NoobAI's old code "pony"); one that became two tags (two types that shared it, ``_learned_tags``)
    names neither. Either way a folder of that name is no old tag's folder.
    """
    found: Dict[str, Dict[str, Set[str]]] = {}
    current: Set[str] = set()
    for row in rows:
        code = _code(row).lower() if row.get("status") in NAMED else ""
        folder = str(row.get("folder") or "")
        if not code:
            continue
        current.add(code)
        if not folder:
            continue
        parent = _norm(os.path.dirname(folder))
        for old in _old_tags_of(row, learned):
            found.setdefault(parent, {}).setdefault(old, set()).add(code)
    shared = _learned_tags(rows, learned)
    renamed: Dict[str, Dict[str, str]] = {}
    for parent, tags in found.items():
        for old, new in tags.items():
            new = new | shared.get(old, set())
            if old in current or type_by_tag(old) is not None:
                new = new | {old}  # still the tag of a base, whoever else carried it
            if len(new) == 1 and old not in new:
                renamed.setdefault(parent, {})[old] = next(iter(new))
    return renamed


def _named_for_a_type(folder: str) -> bool:
    """Whether a folder's name is already the tag of a type in the table (``pony``, ``SDXL``), case ignored."""
    return type_by_tag(_name(folder)) is not None


def _new_tag_folder(folder: str, code: str, home_keys: Set[str], reach: _Reach) -> str:
    """The folder named after tag ``code`` beside ``folder``, or "" when files may not go from ``folder``
    to it: never for a tag that is no plain folder name (``bare_name``), never into a home (every folder
    that moves is one), nor where ``_Reach.allows`` says no."""
    if not bare_name(code):
        return ""
    target = os.path.join(os.path.dirname(os.path.normpath(folder)), code)
    return target if _norm(target) not in home_keys and reach.allows(folder, target) else ""


def _home_of(layout: _Layout, folder: str, code: str) -> str:
    """The home of tag ``code`` beside ``folder`` its files may go to, or "": never a folder named after
    another type's tag (NoobAI LoRAs that are most of ``pony`` do not make it theirs to fill)."""
    home = layout.homes.get((_norm(os.path.dirname(folder)), code)) or ""
    if home and _name(home) != code.lower() and _named_for_a_type(home):
        return ""
    return home


def _home_target(layout: _Layout, folder: str, code: str) -> str:
    """The home of tag ``code`` (``_home_of``), or the folder that home moves to; "" without one."""
    home = _home_of(layout, folder, code)
    return layout.moving.get(_norm(home), home) if home else ""


def _tag_target(folder: str, code: str, layout: _Layout) -> str:
    """Where the files of tag ``code`` in ``folder`` go: the tag's home (or the folder that home moves to),
    else the folder named after the tag beside ``folder``. "" when that is ``folder`` itself or may not be
    used, and for a ``folder`` named after ``code``: files in their own tag's folder stay there."""
    if not code or _name(folder) == code.lower():
        return ""
    target = _home_target(layout, folder, code)
    if not target:
        return _new_tag_folder(folder, code, layout.home_keys, layout.reach)
    return target if _norm(target) != _norm(folder) and layout.reach.allows(folder, target) else ""


def _following(rows: List[dict], layout: _Layout) -> Dict[str, str]:
    """{normalised folder: where it goes} for the folders in a tag library named after an old tag that
    became one new tag there, and that are no live home (``_live``): what the renamer does not name in
    them goes where that tag's files go. A folder that moves anyway (``_folder_moves``) is not listed."""
    renamed = _renamed_tags(rows, layout.learned)
    following: Dict[str, str] = {}
    for key, folder in layout.paths.items():
        parent = _norm(os.path.dirname(folder))
        if key in layout.moving or key in layout.live_keys or parent not in layout.libraries:
            continue
        target = _tag_target(folder, renamed.get(parent, {}).get(_name(folder), ""), layout)
        if target:
            following[key] = target
    return following


def _folder_moves(
    homes: dict, libraries: Set[str], home_keys: Set[str], live: Set[Tuple[str, str]], reach: _Reach
) -> Dict[str, str]:
    """{normalised home folder: the folder it moves to} for the homes in a tag library not named after their tag.

    The new folder is the one named after the tag beside the home, where files
    may go there (``_new_tag_folder``). Nothing moves for a home already named
    after a type's tag (``pony`` that is mostly NoobAI files: those split out of
    it), nor for a tag no named row in the home carries (only the renamer's
    unnamed files still end in it).
    """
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
        code, home = found[0], paths[key]
        if (key, code) not in live or _name(home) == code.lower():
            continue
        if _named_for_a_type(home):
            continue  # already named after a type's tag: the other type's files split out of it instead
        target = _new_tag_folder(home, code, home_keys, reach)
        if target:
            moves[key] = target
    return moves


def folder_moves(
    rows: List[dict],
    *,
    roots: Iterable = (),
    learned: Optional[Dict[str, str]] = None,
    old_codes: Optional[Dict[str, Iterable[str]]] = None,
) -> Dict[str, str]:
    """{folder, as the rows spell it: where it goes} for every folder whose files go along as a whole.

    The homes that move (``_folder_moves``), and the folders named after an
    old tag whose files follow their new tag (see ``plan_moves``). ``learned``
    and ``old_codes`` are as for ``plan_moves``.
    """
    layout = _layout(rows, roots, learned, old_codes)
    moves = {**layout.moving, **layout.following}
    return {layout.paths[key]: target for key, target in moves.items() if key in layout.paths}


def _old_tag_target(row: dict, folder: str, layout: _Layout) -> str:
    """Where a named row in a tag library goes from a folder named after one of its old tags (see
    ``_old_tags_of``): where its new tag's files are or will be. "" anywhere else."""
    code = _code(row)
    parent = _norm(os.path.dirname(folder))
    if not code or parent not in layout.libraries or _name(folder) not in _old_tags_of(row, layout.learned):
        return ""
    return _tag_target(folder, code, layout)


def _row_target(row: dict, folder: str, layout: _Layout) -> str:
    """Where a named row's files go, or "" (or its own folder) where they stay."""
    here = _norm(folder)
    target = ""
    if here in layout.home_keys or here in layout.following:
        target = _named_target(row, folder, layout)
    if not target and here not in layout.live_keys:
        # A re-sort that only partly happened: the old tag's folder is no (live) home any more.
        target = _old_tag_target(row, folder, layout)
    return target


def _named_target(row: dict, folder: str, layout: _Layout, code: str = "") -> str:
    """Where a named row in a home goes: its tag's home, or the folder that home moves to; else, in a
    tag library, the folder named after its tag beside its own (a split). "" when it has none, and for
    a row in the folder named after its own tag, which stays there. ``code``: the tag to file it under,
    when not the one it ends up with."""
    code = code or _code(row)
    if not code or _name(folder) == code.lower():
        return ""
    target = _home_target(layout, folder, code)
    if target:
        return target if layout.reach.same_drive(folder, target) else ""
    if _norm(os.path.dirname(folder)) in layout.libraries and _norm(folder) in layout.live_keys:
        return _new_tag_folder(folder, code, layout.home_keys, layout.reach)
    return ""


def _own_fields(row: dict) -> dict:
    """A copy of the fields a plan changes on an unnamed row, for ``_restore_unnamed``."""
    return {key: copy.deepcopy(row[key]) for key in _UNNAMED_FIELDS if key in row}


def _keeps_own_name(row: dict) -> bool:
    """A kept row whose name may take a current tag (``OWN_NAME_REASONS``)."""
    return row.get("status") == "kept" and row.get("reason") in OWN_NAME_REASONS


def _restore_unnamed(row: dict) -> Optional[Tuple[str, List[str], str]]:
    """Undo an earlier plan's move of an unnamed row with its folder (or its new tag).

    Returns the folder it was moving to (or ""), the folder flags ("exists",
    "collision") found for that move since, and the name it was taking; None for
    a row that was not planned so.
    """
    before = row.pop(BEFORE_MOVE, None)
    tagged = row.pop(BEFORE_TAG, None)
    if not isinstance(before, dict):
        before = tagged
    if not isinstance(before, dict):
        return None
    found = [flag for flag in row.get("flags") or [] if flag in FOLDER_FLAGS]
    target = str(row.pop("newFolder", None) or "")
    stem = str(row.get("newStem") or "")
    for key in _UNNAMED_FIELDS:
        if key in before:
            row[key] = before[key]
        else:
            row.pop(key, None)
    return target, found, stem


def restore_moved_rows(rows: Iterable[dict]) -> Dict[int, Tuple[str, List[str], str]]:
    """Give the unnamed rows an earlier ``plan_moves`` moved with their folder (or gave their new tag)
    their own fields back.

    For a caller that changes rows before planning again (a model edit), so it
    sees them as the dry run listed them. Returns, by ``id(row)``, the folder
    each was moving to, the "exists"/"collision" flags found for that move
    since and the name it was taking: pass it to ``plan_moves(..., earlier=...)``
    so a row planned the same way again keeps them.
    """
    earlier: Dict[int, Tuple[str, List[str], str]] = {}
    for row in rows:
        restored = _restore_unnamed(row)
        if restored is not None:
            earlier[id(row)] = restored
    return earlier


def _move_with_folder(row: dict, target: str, folder_flags: List[str], tag: str = "") -> None:
    """An unnamed row moves with its folder (to ``target``, "" for none) under its own name, its old code
    swapped for the current ``tag`` when one is given: a "change" of the folder and the tag only."""
    row[BEFORE_MOVE] = _own_fields(row)
    flags = list(row.get("flags") or [])
    flags += [flag for flag in folder_flags if flag not in flags]
    old = str(row.get("oldStem") or "")
    new = _with_tag(old, tag)
    changed = (["base"] if new != old else []) + (["folder"] if target else [])
    row.update(status="change", newStem=new, changed=changed, flags=flags, selected=not needs_review(flags))
    if target:
        row["newFolder"] = target
    if new != old:
        row["parts"] = dict(row.get("parts") or {}, base=tag)


def _with_tag(stem: str, tag: str) -> str:
    """The stem with the tag in its closing "(...)" replaced, and nothing else; as it is without a new ``tag``."""
    match = _BASE_SUFFIX.match(stem) if tag else None
    return stem[: match.start(2)] + tag + stem[match.end(2):] if match else stem


def _is_tag(name: str, layout: _Layout) -> bool:
    """Whether a name, lowercased, is a tag some base carries now: a type's, or one the rows and the
    learned codes show; never an old code."""
    return name not in layout.old_codes and (name in layout.current or type_by_tag(name) is not None)


def _name_tag(row: dict, layout: _Layout) -> str:
    """The current tag an unnamed row's name ends in, or "" (an old code, or a code no base carries)."""
    tag = format_part(parse_stem(str(row.get("oldStem") or "")).base)
    return tag if tag and _is_tag(tag, layout) else ""


def _old_code_tag(row: dict, layout: _Layout) -> Tuple[str, str]:
    """For a row whose name ends in an old code: (the current tag it stands for, "") when that is certain,
    the code having become one tag, or the row's own info (``infoTag``, the tag of the base its sidecar
    names) naming one of the tags it became; else ("", the code): two types shared it, and nothing says
    which. ("", "") for a name ending in no old code."""
    code = parse_stem(str(row.get("oldStem") or "")).base
    tags = layout.old_codes.get(code.lower())
    if not tags:
        return "", ""
    if len(tags) == 1:
        return next(iter(tags.values())), ""
    info = str(row.get("infoTag") or "").lower()
    return (tags[info], "") if info in tags else ("", code)


def _your_tag(row: dict, layout: _Layout) -> Optional[str]:
    """Your decision for a file whose name ends in an old code two types shared (``tagChoice``, stamped
    from ``DecisionStore.set_file(tag=...)``): the one of the tags that code became you picked, or "" to
    keep it as it is. None without one, or for one that names none of those tags."""
    choice = row.get("tagChoice")
    if not isinstance(choice, str):
        return None
    tags = layout.old_codes.get(parse_stem(str(row.get("oldStem") or "")).base.lower()) or {}
    if len(tags) < 2:
        return None
    return tags.get(choice.lower()) if choice else ""


def _own_tag(row: dict, layout: _Layout) -> str:
    """The current tag an unnamed row's name stands for: the tag it ends in, the one you picked for its
    old code (``_your_tag``), or the one its old code stands for certainly (``_old_code_tag``). "" for a
    code no base carries, or an old code of two tags nothing settles."""
    return _name_tag(row, layout) or _your_tag(row, layout) or _old_code_tag(row, layout)[0]


def _unsure(row: dict, layout: _Layout) -> str:
    """The old code a file that keeps its own name (``OWN_NAME_REASONS``) ends in when two types shared it
    and neither its own info nor you say which, or "". Such a file is held wherever it is
    (``_hold_unsure``): where it sits, and what was applied beside it, say nothing about its type."""
    if not _keeps_own_name(row):
        return ""
    if _your_tag(row, layout) is not None:
        return ""
    return _old_code_tag(row, layout)[1]


def _new_tag(row: dict, folder: str, target: str, layout: _Layout) -> str:
    """The current tag for the old code at the end of an unnamed row's name, or "".

    Only for a file that keeps its own name (``OWN_NAME_REASONS``): the tag you
    picked for it, wherever it is; else only when it moves (to ``target``) or sits in
    a folder named after a current tag, and the tag is certain (``_old_code_tag``).
    """
    if not _keeps_own_name(row):
        return ""
    picked = _your_tag(row, layout)
    if picked:
        return picked
    if not target and not _is_tag(_name(folder), layout):
        return ""
    return _old_code_tag(row, layout)[0]


def _stray_target(row: dict, folder: str, layout: _Layout) -> str:
    """Where a file that keeps its own name (``OWN_NAME_REASONS``) and ends in a current tag goes from a
    folder that does not move, in a library kept one folder per tag: where a named file of that tag in
    the same folder goes, out of a home (``_named_target``). A folder of yours holding named files keeps
    yours too. From a folder that holds no named file and is no home (what an Apply leaves of an old
    folder: a file held there, given its tag since), it goes to its tag's home or a folder named after
    the tag that the rows know of, never to a new one. "" where it stays."""
    if not _keeps_own_name(row):
        return ""
    tag = _name_tag(row, layout) or _your_tag(row, layout) or ""
    parent = _norm(os.path.dirname(folder))
    if not tag or parent not in layout.libraries:
        return ""
    here = _norm(folder)
    if here in layout.home_keys:
        target = _named_target(row, folder, layout, tag)
    elif here in layout.named:
        return ""
    else:
        target = _tag_target(folder, tag, layout)
        if target and not _home_of(layout, folder, tag) and _norm(target) not in layout.paths:
            return ""  # a new folder, for this file alone
    return "" if not target or _norm(target) == here else target


def _hold_unsure(row: dict, code: str, tags: Iterable[str]) -> None:
    """A row whose old ``code`` two types shared, with nothing to say which (``_unsure``): it stays where
    it is under its own name, unticked, flagged for the user, who may pick one of the ``tags`` the code
    became (``baseTags``) or keep it as it is (and restorable like a row that moved with its folder)."""
    row[BEFORE_MOVE] = _own_fields(row)
    flags = list(row.get("flags") or [])
    flags.append(f"base-unsure:{code}")
    row.update(flags=list(dict.fromkeys(flags)), selected=False, baseTags=sorted(tags))


def _take_folder_tag(row: dict, target: str) -> None:
    """A named row whose info has no base goes along with its folder to ``target``, named after a current
    tag: it takes that tag, with a hint saying so (restorable like a move with the folder)."""
    row[BEFORE_TAG] = _own_fields(row)
    tag = format_part(os.path.basename(os.path.normpath(target)))
    parts = dict(row.get("parts") or {}, base=tag)
    new = assemble(NameParts(**{name: str(parts.get(name) or "") for name in PART_NAMES}))
    flags = [flag for flag in row.get("flags") or [] if flag != "empty:base"]
    flags.append("base-from-new-folder")
    changed = [part for part in row.get("changed") or [] if part not in ("base", "folder")]
    if parse_stem(str(row.get("oldStem") or "")).base != tag:
        changed.append("base")
    row.update(
        parts=parts, newStem=new, newFolder=target, changed=changed + ["folder"], flags=list(dict.fromkeys(flags)),
        status="change", selected=not needs_review(flags),
    )


def plan_moves(
    rows: List[dict],
    *,
    roots: Iterable = (),
    learned: Optional[Dict[str, str]] = None,
    earlier: Optional[Dict[int, Tuple[str, List[str], str]]] = None,
    old_codes: Optional[Dict[str, Iterable[str]]] = None,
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
    every root. No file moves to another drive: it takes its new name where it
    is. Planning again first restores the unnamed rows an earlier plan
    moved (``restore_moved_rows``; ``earlier`` is its result when the caller
    restored them already).

    In a tag library, a folder named after an old tag of a named row's file
    (the tag its current name ends in, or ``learned[row["baseModel"]]``, the
    code its base had before the table) is no live home: the row goes where its
    new tag's files are, and the unnamed rows there follow when that old tag
    became one new tag. So a re-sort that only partly happened is finished.

    ``old_codes`` is {old code: the tags it became} (``BaseCodeStore.old_codes``):
    a file that keeps its own name takes the current tag for the old code its
    name ends in where that is certain (``_new_tag``), and is then a "change".
    """
    earlier = {**(earlier or {}), **restore_moved_rows(rows)}
    layout = _layout(rows, roots, learned, old_codes)
    for row in rows:
        moved = bool(row.pop("newFolder", None))
        doubtful = any(str(flag).split(":", 1)[0] == "base-conflict" for flag in row.get("flags") or [])
        if row.get("status") in NAMED:
            _plan_named(row, layout, doubtful, moved)
        elif not doubtful and row.get("status") != "duplicate":
            _plan_unnamed(row, layout, earlier.get(id(row)))


def _along(folder: str, layout: _Layout) -> str:
    """Where a folder's files go as a whole, or ""."""
    return layout.moving.get(_norm(folder)) or layout.following.get(_norm(folder)) or ""


def _plan_unnamed(row: dict, layout: _Layout, earlier: Optional[Tuple[str, List[str], str]]) -> None:
    """The move and the new tag of a row the renamer does not name. ``earlier``: how a plan before this
    one moved it (``_restore_unnamed``)."""
    if _your_tag(row, layout) == "":
        return  # you keep it as it is: where it is, under its name
    unsure = _unsure(row, layout)
    if unsure:
        _hold_unsure(row, unsure, layout.old_codes[unsure.lower()].values())
        return
    folder = str(row.get("folder") or "")
    target = _along(folder, layout)
    if target:
        # Going anyway: to the folder of the tag it stands for, when that is another (a mixed folder splits).
        target = _tag_target(folder, _own_tag(row, layout), layout) or target
    else:
        target = _stray_target(row, folder, layout)
    tag = _new_tag(row, folder, target, layout)
    if not target and not tag:
        return
    folder_flags: List[str] = []
    if earlier is not None:
        old_target, found, old_stem = earlier
        # Folder flags found for this very move still hold; for another target or name they do not apply.
        if _norm(old_target) == _norm(target) and old_stem == _with_tag(str(row.get("oldStem") or ""), tag):
            folder_flags = found
    _move_with_folder(row, target, folder_flags, tag)


def _plan_named(row: dict, layout: _Layout, doubtful: bool, moved: bool) -> None:
    """The move of a named row. ``doubtful``: Civitai may have its base wrong, so it stays; ``moved``: an
    earlier plan moved it."""
    folder = str(row.get("folder") or "")
    if not doubtful and not _code(row) and not row.get("baseModel"):
        # Its info names no base (found elsewhere): a base with no tag yet is not the folder's.
        along = _along(folder, layout)
        if along and _is_tag(_name(along), layout):
            _take_folder_tag(row, along)
            return
    target = "" if doubtful else _row_target(row, folder, layout)
    changed = [part for part in row.get("changed") or [] if part != "folder"]
    if target and _norm(target) != _norm(folder):
        row["newFolder"] = target
        if row.get("status") == "unchanged":
            row["status"] = "change"
            row["selected"] = not needs_review(row.get("flags"))
        row["changed"] = changed + ["folder"]
    elif moved:
        row["changed"] = changed
        if row.get("newStem") == row.get("oldStem"):
            row["status"] = "unchanged"
            row["selected"] = False


def target_folder(row: dict) -> str:
    """Where a row's files end up: its new folder, else the folder it is in."""
    return str(row.get("newFolder") or row.get("folder") or "")


def sure_duplicate(row: dict) -> bool:
    """Whether a row is an extra copy known to be the same file as the one kept (``sameFileBy``): marked for
    the Recycle Bin from the start, so its name counts as free, like that of a file being renamed. Apply
    leaves the row that takes the name alone while the copy is still there."""
    return row.get("status") == "duplicate" and bool(row.get("survivorPath")) and row.get("sameFileBy") in ("file", "hash")


def recheck_folder_flags(rows: List[dict], folders: Set[str], listing: Dict[str, Set[str]]) -> None:
    """Recompute "exists" and "collision" for the named rows that come from or go to these folders.

    ``folders`` and ``listing`` key folders by ``path_key``; ``listing`` holds the
    stems on disk per folder, by ``path_key`` too. A stem on disk counts as free
    when a named row of this dry run takes its file away (renamed or moved), or it
    is a copy marked for the Recycle Bin (``sure_duplicate``).
    """
    named = [row for row in rows if row.get("status") in NAMED]
    leaving: Dict[str, Set[str]] = {}
    by_new: Dict[Tuple[str, str], List[dict]] = {}
    for row in rows:
        if row.get("status") == "change" or sure_duplicate(row):
            source = path_key(str(row.get("folder") or ""))
            leaving.setdefault(source, set()).add(path_key(str(row.get("oldStem") or "")))
    for row in named:
        by_new.setdefault((path_key(target_folder(row)), path_key(str(row.get("newStem") or ""))), []).append(row)
    for row in named:
        target = path_key(target_folder(row))
        if target not in folders and path_key(str(row.get("folder") or "")) not in folders:
            continue
        new = path_key(str(row.get("newStem") or ""))
        flags = [flag for flag in row.get("flags") or [] if flag not in FOLDER_FLAGS]
        if row.get("status") == "change":
            if new in (listing.get(target) or ()) and new not in leaving.get(target, ()):
                flags.append("exists")
            if len(by_new[(target, new)]) > 1:
                flags.append("collision")
        row["flags"] = flags
        row["selected"] = row.get("status") == "change" and not needs_review(flags)
