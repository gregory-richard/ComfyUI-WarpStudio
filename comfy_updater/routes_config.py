"""The settings routes: reading them, saving them, and whether the archive drive answers."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from aiohttp import web

from .archive import folder_key, overlaps_model_root, reachable
from .constants import SUPPORTED_MODEL_TYPES
from .path_identity import path_key
from .path_resolver import custom_path_problem
from .request_guard import this_pc_rejection
from .routes_shared import add_routes, archive_folder_of, read_body


def _register_config_routes(routes, config_store, updater_service) -> None:
    here = ConfigRoutes(config_store, updater_service)
    add_routes(
        routes,
        ("get", "/warp-studio/updater/config", here.get),
        ("post", "/warp-studio/updater/config", here.save),
        ("get", "/warp-studio/updater/archive-status", here.archive_status),
    )


class ConfigRoutes:
    def __init__(self, config_store, updater_service) -> None:
        self.config_store = config_store
        self.updater_service = updater_service
        self.archive_probe = ArchiveProbe()

    async def get(self, request):  # noqa: ARG002
        return web.json_response(
            {
                "config": self.config_store.get_public(),
                "supportedModelTypes": list(SUPPORTED_MODEL_TYPES),
                "effectiveRoots": await self._effective_roots(),
            }
        )

    async def save(self, request):
        incoming = _normalize_config_payload(await read_body(request))
        stored = self.config_store.get()
        # The folders decide where files may be written, moved or deleted: from
        # another machine they stay as they are, unread, and the rest is saved.
        elsewhere = _drop_folder_changes(incoming, stored) if this_pc_rejection(request) else []

        def refuse() -> list[str]:
            # Refused folders are left out and reported; the rest of the
            # settings (API key, other paths) are still saved.
            warnings = _drop_refused_custom_paths(incoming, stored.get("customPaths"))
            warnings += _drop_refused_archive_folder(
                incoming, stored.get("archiveFolder", ""), self.updater_service.get_effective_roots()
            )
            return warnings

        # The checks look at the disk, which may be a slow or sleeping drive.
        path_warnings = elsewhere + await asyncio.to_thread(refuse)
        public = self.config_store.update(incoming)
        public["hasApiKey"] = bool(public.get("apiKey", "").strip())
        public["apiKey"] = ""
        return web.json_response(
            {"config": public, "effectiveRoots": await self._effective_roots(), "pathWarnings": path_warnings}
        )

    async def archive_status(self, request):  # noqa: ARG002
        # Read-only: the panel greys out what needs the archive drive while it is offline.
        folder = archive_folder_of(self.config_store)
        return web.json_response({"folder": folder, "reachable": await self.archive_probe.reachable(folder)})

    async def _effective_roots(self) -> dict:
        # A folder on a sleeping or offline drive takes its time to answer.
        return await asyncio.to_thread(self.updater_service.get_effective_roots)


def _as_sent(value):
    return value


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _stripped(value) -> str:
    return _text(value).strip()


def _paths(entries) -> list[str]:
    if isinstance(entries, str):
        raw_parts = entries.replace(";", "\n").splitlines()
        return [item.strip() for item in raw_parts if item.strip()]
    if isinstance(entries, list):
        return [item.strip() for item in entries if isinstance(item, str) and item.strip()]
    return []


# How each setting the panel may send is read; ConfigStore validates and trims further.
_SETTING_READERS = {
    "apiKey": _text,
    "cacheTtlMinutes": _as_sent,
    "requestTimeoutSeconds": _as_sent,
    "maxRetries": _as_sent,
    "requestDelayMs": _as_sent,
    "useComfyPaths": bool,
    "useExtraModelPaths": bool,
    "useCustomPaths": bool,
    "treatSidecarsAsInstalled": bool,
    "matureMode": _as_sent,
    "namingModel": _stripped,
    "namingServerUrl": _stripped,
    "namingServerModel": _stripped,
    "llamaServerPath": _stripped,
    "llamaModelPath": _stripped,
    "fallbackCivarchive": bool,
    "fallbackHuggingFace": _paths,
    "fallbackAiToolkitFolders": _paths,
    "fallbackOwnCreator": _text,
    "archiveFolder": _stripped,
}


def _normalize_config_payload(payload: dict) -> dict:
    incoming = {key: read(payload[key]) for key, read in _SETTING_READERS.items() if key in payload}
    custom = payload.get("customPaths")
    if isinstance(custom, dict):
        # Only normalize the model types the client actually sent —
        # filling in missing types as [] would silently wipe their
        # stored custom paths on every settings sync.
        cleaned = {name: _paths(custom[name]) for name in SUPPORTED_MODEL_TYPES if name in custom}
        if cleaned:
            incoming["customPaths"] = cleaned
    return incoming


FOLDER_SETTINGS = {
    "customPaths": "Custom model folders",
    "archiveFolder": "The archive folder",
    "fallbackAiToolkitFolders": "The ai-toolkit folders",
    # A program to start, and where questions are sent: like the folders, only this PC decides.
    "namingServerUrl": "The local AI server's address",
    "llamaServerPath": "The llama.cpp program",
    "llamaModelPath": "The llama.cpp model",
}


def _folder_setting_key(value):
    """A folder setting as the drive sees it: order, case on Windows and trailing separators don't count."""
    if isinstance(value, str):
        return folder_key(value.strip()) if value.strip() else ""
    if isinstance(value, list):
        return sorted(folder_key(item.strip()) for item in value if isinstance(item, str) and item.strip())
    if isinstance(value, dict):
        keys = {str(name): _folder_setting_key(entries) for name, entries in value.items()}
        return {name: entries for name, entries in keys.items() if entries}
    return None


def _drop_folder_changes(incoming: dict, stored: dict) -> list[str]:
    """Remove every folder setting from a request from another machine; a message for each it would change.

    The stored folders stay exactly as they are, even when the request spells them
    another way, and nothing of the request's is looked at on the disk.
    """
    warnings = []
    for name, label in FOLDER_SETTINGS.items():
        if name not in incoming:
            continue
        if _folder_setting_key(incoming.pop(name)) != _folder_setting_key(stored.get(name)):
            warnings.append(f"{label} can only be changed on the PC running ComfyUI.")
    return warnings


def _drop_refused_custom_paths(incoming: dict, stored_paths=None) -> list[str]:
    """Remove newly added custom paths that may not become scan roots.

    Paths already in the stored config are kept as they are: the panel sends
    the whole list on every settings sync, and a folder that went missing (an
    unplugged drive) must not be dropped from it. Scans skip those anyway.
    Returns a message for each removed path.
    """
    custom_paths = incoming.get("customPaths")
    if not isinstance(custom_paths, dict):
        return []
    known = set()
    if isinstance(stored_paths, dict):
        for entries in stored_paths.values():
            if isinstance(entries, list):
                known.update(path_key(str(entry).strip()) for entry in entries)
    warnings = []
    for model_type, entries in custom_paths.items():
        kept = []
        for entry in entries:
            problem = None if path_key(entry.strip()) in known else custom_path_problem(entry)
            if problem:
                warnings.append(f"Custom {model_type} folder {entry} was not saved: {problem}")
            else:
                kept.append(entry)
        custom_paths[model_type] = kept
    return warnings


def _drop_refused_archive_folder(incoming: dict, stored_folder: str = "", model_roots=None) -> list[str]:
    """Remove a newly set archive folder that is not a real, absolute folder apart from the model folders.

    ``model_roots`` are the effective roots by type: an archive that is one of
    them, lies inside one or holds one would be written to. Like the custom
    paths, the stored value is kept as it is: the panel sends every setting on
    each sync, and an archive drive that is unplugged must not be forgotten.
    An empty value (no archive) is always allowed.
    """
    folder = incoming.get("archiveFolder")
    if not isinstance(folder, str) or not folder.strip():
        return []
    # Compared as the saved archive results are, so "Z:\models\" is still "Z:\models".
    stored = str(stored_folder or "").strip()
    if stored and folder_key(folder.strip()) == folder_key(stored):
        return []
    problem = custom_path_problem(folder)
    if not problem and model_roots and overlaps_model_root(folder, model_roots):
        problem = "it overlaps a model folder."
    if not problem:
        return []
    del incoming["archiveFolder"]
    return [f"Archive folder {folder} was not saved: {problem}"]


ARCHIVE_PROBE_SECONDS = 3.0


class ArchiveProbe:
    """Whether the archive folder answers, asked off the event loop within a time limit.

    A network drive that sleeps or is unplugged can take long to answer: past the
    limit it counts as offline. A probe still running is shared, not started again,
    so a panel that asks often never stacks threads behind a silent drive.
    """

    def __init__(self, *, seconds: float = ARCHIVE_PROBE_SECONDS) -> None:
        self.seconds = seconds
        self._running: dict[str, asyncio.Future] = {}

    async def reachable(self, folder: str) -> bool:
        if not folder:
            return False
        loop = asyncio.get_running_loop()
        key = os.path.normcase(folder)
        running = self._running.get(key)
        if running is None or running.done() or running.get_loop() is not loop:
            running = asyncio.ensure_future(asyncio.to_thread(reachable, Path(folder)))
            self._running[key] = running
        try:
            return bool(await asyncio.wait_for(asyncio.shield(running), self.seconds))
        except asyncio.TimeoutError:
            return False
