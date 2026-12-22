"""Detect an old WarpPipe or Civitai Updater that is still active.

Those packages attach to the same node types and panel as Warp Studio, so while
one of them is active Warp Studio switches itself off. The goodbye releases
(WarpPipe 5.1.0, Civitai Updater 1.10.0) switch themselves off instead and are
not counted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

GOODBYE_VERSIONS = {"warppipe": (5, 1, 0), "civitai-updater": (1, 10, 0)}
DISPLAY = {"warppipe": "WarpPipe", "civitai-updater": "Civitai Updater"}
# WarpPipe's project names before it became "warppipe" (renamed 2026-02-09).
PROJECT_ALIASES = {"warp-pipe-comfyui": "warppipe", "comfyui-warppipe": "warppipe"}


@dataclass(frozen=True)
class OldPackage:
    name: str
    version: str
    path: Path


def _project_values(folder: Path) -> dict:
    """The name and/or version found in the [project] table (missing keys absent)."""
    try:
        text = (folder / "pyproject.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    table = re.search(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL)
    if not table:
        return {}
    values = {}
    for key in ("name", "version"):
        found = re.search(rf"^\s*{key}\s*=\s*[\"']([^\"']*)[\"']", table.group(1), re.MULTILINE)
        if found:
            values[key] = found.group(1)
    return values


def read_project(folder: Path) -> tuple[str, str] | None:
    """Name and version from the [project] table of folder/pyproject.toml."""
    values = _project_values(folder)
    if "name" in values and "version" in values:
        return values["name"], values["version"]
    return None


def version_tuple(version: str) -> tuple[int, int, int]:
    parts = []
    for piece in version.strip().split("."):
        leading = re.match(r"\d+", piece)
        if not leading:
            break
        parts.append(int(leading.group()))
    parts = [*parts, 0, 0, 0][:3]
    return parts[0], parts[1], parts[2]


def _old_package(folder: Path) -> OldPackage | None:
    """The old package a folder holds; None for another package or a goodbye release."""
    values = _project_values(folder)
    if "name" not in values:
        # No readable project name: recognise a clone by its files.
        if (folder / "warp_pipe.py").is_file():
            return OldPackage("warppipe", "unknown", folder)
        if (folder / "comfy_updater" / "plugin.py").is_file():
            return OldPackage("civitai-updater", "unknown", folder)
        return None
    # Lowercased like migration._project_name: "WarpPipe" is still warppipe.
    name = values["name"].strip().lower()
    name = PROJECT_ALIASES.get(name, name)
    version = values.get("version", "")
    if name in GOODBYE_VERSIONS and version_tuple(version) < GOODBYE_VERSIONS[name]:
        return OldPackage(name, version, folder)
    return None


def find_active_old_packages(custom_node_dirs: list[Path], own_root: Path) -> list[OldPackage]:
    try:
        own = own_root.resolve()
    except OSError:
        own = own_root
    found = []
    for directory in map(Path, custom_node_dirs):
        if not directory.is_dir():
            continue
        for child in sorted(directory.iterdir()):
            if child.name.startswith(".") or child.name.endswith(".disabled"):
                continue
            if not child.is_dir():
                continue
            try:
                if child.resolve() == own:
                    continue
            except OSError:
                continue
            package = _old_package(child)
            if package is not None:
                found.append(package)
    return found


def stand_down_message(found: list[OldPackage]) -> str:
    names = [
        DISPLAY.get(p.name, p.name)
        if p.version == "unknown"
        else f"{DISPLAY.get(p.name, p.name)} {p.version}"
        for p in found
    ]
    if len(names) == 1:
        subject, rest = names[0], "it"
        verb = "is"
    else:
        subject, rest = " and ".join(names), "them"
        verb = "are"
    # Never "remove": uninstalling Civitai Updater before Warp Studio has started
    # once deletes the updater data kept in its package folder.
    return (
        f"Warp Studio is installed but switched off, because {subject} {verb} still "
        f"installed. Update {rest} in the Manager, or disable {rest} there, then restart."
    )
