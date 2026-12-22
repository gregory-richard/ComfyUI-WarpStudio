"""One-time copy of WarpPipe's and Civitai Updater's data to Warp Studio's names.

Everything here copies, never moves; never overwrites an existing target and
never deletes. A failed copy is recorded in the report and the marker is not
written, so the next start tries again, for the failed items only.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger("WarpStudio")

SETTING_PREFIXES = (("WarpPipe.", "WarpStudio."), ("CivitaiUpdater.", "WarpStudio.Updater."))
MARKER = Path("warp-studio") / "migrated.json"
# Items finished so far; removed once the marker is written.
PROGRESS = Path("warp-studio") / "migrating.json"

_STUDIO_DIR = "warp-studio"
_USER_FILES = (
    ("warppipe_llm_keys.json", "llm_keys.json"),
    ("warppipe_llm_log.jsonl", "llm_log.jsonl"),
    ("warppipe_hashes.json", "hashes.json"),
)
_OLD_CHATS = "warppipe_prompt_chats.json"
_NEW_CHATS = "warp_studio_prompt_chats.json"
_SETTINGS = "comfy.settings.json"
_OLD_DATA_DIR = ".civitai_updater"


@dataclass
class MigrationReport:
    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _project_name(pyproject: Path) -> str | None:
    try:
        text = pyproject.read_text(encoding="utf-8")
    except OSError:
        return None
    table = re.search(r"^\[project\][ \t]*\r?\n(.*?)(?=^\[|\Z)", text, re.S | re.M)
    if not table:
        return None
    name = re.search(r"^name[ \t]*=[ \t]*[\"']([^\"']+)[\"']", table.group(1), re.M)
    return name.group(1).strip().lower() if name else None


def _failed(report: MigrationReport, action: str, path: Path, exc: Exception) -> None:
    """A step that failed: in the report, so the next start tries it again, and in the log."""
    report.errors.append(f"{path}: {exc}")
    logger.warning("Could not %s %s: %s", action, path, exc)


def _newest_mtime(folder: Path) -> float:
    newest = 0.0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    return newest


def _candidate_children(custom_node_dir: Path) -> list[Path]:
    children: list[Path] = []
    try:
        for child in custom_node_dir.iterdir():
            if not child.is_dir():
                continue
            if child.name == ".disabled":
                children.extend(sub for sub in child.iterdir() if sub.is_dir())
            else:
                children.append(child)
    except OSError:
        pass
    return children


def find_old_updater_data(custom_node_dirs: list[Path], own_root: Path) -> Path | None:
    """The `.civitai_updater` folder of an installed Civitai Updater, if any."""
    try:
        own = own_root.resolve()
    except OSError:
        own = own_root
    found: list[Path] = []
    for directory in custom_node_dirs:
        for child in _candidate_children(Path(directory)):
            try:
                if child.resolve() == own:
                    continue
                if not (child / "comfy_updater" / "plugin.py").is_file():
                    continue
                if _project_name(child / "pyproject.toml") == "warp-studio":
                    continue
                data = child / _OLD_DATA_DIR
                if data.is_dir():
                    found.append(data)
            except OSError:
                continue
    if not found:
        return None
    return max(found, key=_newest_mtime)


def _copy_file(source: Path, target: Path) -> None:
    """Copy through a temp name so a failure never leaves a partial target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".migrating")
    try:
        shutil.copy2(source, temp)
        os.replace(temp, target)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def _has_files(folder: Path) -> bool:
    return any(path.is_file() for path in folder.rglob("*"))


def _copy_one(source: Path, target: Path, report: MigrationReport) -> None:
    if not source.is_file():
        return
    if target.exists():
        report.skipped.append(str(target))
        return
    try:
        _copy_file(source, target)
    except Exception as exc:
        _failed(report, "copy", source, exc)
        return
    report.copied.append(str(target))
    logger.info("Copied %s -> %s", source, target)


def _aside_name(target: Path) -> Path:
    """A free ``.before-migration-<time>`` name beside a folder."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    aside = target.with_name(f"{target.name}.before-migration-{stamp}")
    counter = 1
    while aside.exists():
        counter += 1
        aside = target.with_name(f"{target.name}.before-migration-{stamp}-{counter}")
    return aside


def _copy_tree(source: Path, target: Path) -> None:
    target.mkdir(parents=True)
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_dir():
            (target / relative).mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target / relative)


def _copy_updater_data(source: Path, target: Path, report: MigrationReport) -> None:
    pending = target.with_name(target.name + ".pending")
    if target.exists() and _has_files(target):
        if not pending.exists():
            report.skipped.append(str(target))
            return
        # An earlier copy failed and Warp Studio then wrote fresh defaults here.
        # Keep them aside (never delete) and carry the old data over.
        aside = _aside_name(target)
        try:
            os.replace(target, aside)
        except Exception as exc:
            report.errors.append(f"{target}: {exc}")
            logger.warning("Could not move %s aside: %s", target, exc)
            return
        logger.info("Moved %s aside to %s", target, aside)
    try:
        pending.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        pending.write_text(f"{stamp}\n{source}\n", encoding="utf-8")
    except Exception as exc:
        _failed(report, "write", pending, exc)
        return
    # Copy into a staging folder first: a failure part-way leaves no half-filled
    # target behind, so the next start can try again from scratch.
    staging = target.with_name(target.name + ".migrating")
    try:
        if staging.exists():
            shutil.rmtree(staging)
        _copy_tree(source, staging)
        if target.exists():
            shutil.rmtree(target)  # only ever an existing folder without files
        os.replace(staging, target)
        pending.unlink()
    except Exception as exc:
        _failed(report, "copy", source, exc)
        shutil.rmtree(staging, ignore_errors=True)
        return
    report.copied.append(str(target))
    logger.info("Copied %s -> %s", source, target)


def _new_setting_id(key: str) -> str:
    """Warp Studio's id for a WarpPipe or Civitai Updater setting; "" for any other."""
    for old, new in SETTING_PREFIXES:
        if key.startswith(old):
            return new + key[len(old) :]
    return ""


def _migrate_settings(settings_file: Path, report: MigrationReport) -> None:
    if not settings_file.is_file():
        return
    try:
        settings = json.loads(settings_file.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        _failed(report, "read", settings_file, exc)
        return
    additions = {
        new_key: value
        for key, value in settings.items()
        if (new_key := _new_setting_id(key)) and new_key not in settings
    }
    if not additions:
        return
    temp = settings_file.with_name(settings_file.name + ".migrating")
    try:
        merged = {**settings, **additions}
        temp.write_text(json.dumps(merged, indent=4), encoding="utf-8")
        os.replace(temp, settings_file)
    except Exception as exc:
        _failed(report, "write", settings_file, exc)
        try:
            temp.unlink()
        except OSError:
            pass
        return
    report.copied.append(f"{settings_file} ({len(additions)} settings)")
    logger.info("Added %d Warp Studio setting ids to %s", len(additions), settings_file)


def _load_progress(path: Path) -> set[str] | None:
    """Items finished by an earlier start; None when the file cannot be read."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except OSError:
        return None
    try:
        data = json.loads(text)
        done = data["done"]
        if not isinstance(done, list):
            return None
        return {item for item in done if isinstance(item, str)}
    except (ValueError, KeyError, TypeError):
        return None


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(temp, path)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def migrate(user_dir: Path, custom_node_dirs: list[Path], own_root: Path) -> MigrationReport | None:
    """Copy old data to the new names once. Returns None when already done.

    Progress is kept per item, so a start after a failure retries only the items
    that failed. Redoing a finished one would bring back a file the user has
    deleted since.
    """
    user_dir = Path(user_dir)
    marker = user_dir / MARKER
    if marker.exists():
        # Never parsed: every marker, old or new, means everything is done.
        return None
    progress_file = marker.with_name(PROGRESS.name)
    done = _load_progress(progress_file)
    report = MigrationReport()
    if done is None:
        # Guessing which items finished could copy deleted files back, while
        # skipping them costs nothing: the old data is never touched and nothing
        # is overwritten. So an unreadable record counts as finished.
        logger.warning("Could not read %s; treating the migration as done.", progress_file)
        _write_marker(marker, report)
        return report

    def run(item: str, step) -> None:
        if item in done:
            return
        before = len(report.errors)
        step()
        if len(report.errors) != before:
            return
        done.add(item)
        try:
            _write_atomic(progress_file, {"done": sorted(done)})
        except Exception as exc:
            # Not fatal: the item is simply redone next start.
            logger.warning("Could not write %s: %s", progress_file, exc)

    studio = user_dir / _STUDIO_DIR

    for old_name, new_name in _USER_FILES:
        run(
            f"file:{new_name}",
            lambda o=old_name, n=new_name: _copy_one(user_dir / o, studio / n, report),
        )

    old_updater = find_old_updater_data(list(custom_node_dirs), Path(own_root))
    if old_updater is not None:
        run("updater", lambda: _copy_updater_data(old_updater, studio / "updater", report))

    try:
        users = sorted(
            child
            for child in user_dir.iterdir()
            if child.is_dir() and child.name != _STUDIO_DIR and not child.name.startswith("__")
        )
    except OSError as exc:
        users = []
        report.errors.append(f"{user_dir}: {exc}")
    for user in users:
        run(f"chats:{user.name}", lambda u=user: _copy_one(u / _OLD_CHATS, u / _NEW_CHATS, report))
        run(f"settings:{user.name}", lambda u=user: _migrate_settings(u / _SETTINGS, report))

    if not report.errors:
        _write_marker(marker, report)
    return report


def _write_marker(marker: Path, report: MigrationReport) -> None:
    try:
        _write_atomic(marker, {"migrated_at": time.time(), "report": asdict(report)})
    except Exception as exc:
        _failed(report, "write", marker, exc)
        return
    try:
        marker.with_name(PROGRESS.name).unlink()
    except OSError:
        pass
