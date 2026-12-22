"""Choose source: the same file found by its hash on Civitai and Hugging Face, and linking one."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable, Optional

from aiohttp import web

from . import source_links
from .check_records import LAST_CHECK_FILENAME, cached_check_items, update_check_records
from .civitai_client import CivitaiRequestError
from .fallback_http import FallbackHttp
from .hashing import HashCache, HashingCancelled, sha256_file
from .jobs import (
    JOB_NOT_FOUND_ERROR,
    JOB_RUNNING_ERROR,
    NOT_IN_RESULTS_ERROR,
    job_entry,
    same_path,
    short_error,
)
from .model_files import MODEL_FOLDER_KEYS, folder_roots, resolve_name
from .routes_shared import (
    UNKNOWN_KIND_ERROR,
    add_routes,
    in_held_thread,
    read_body,
    refused,
    this_pc_only,
    while_waited_for,
)
from .sidecar import info_sidecar_path, preview_sidecar_path, read_data_file, read_json
from .updater_service import UpdaterService, client_from_settings

SOURCE_HOLD = "link-source"
# ComfyUI's folder names, as the check's model types.
_TYPE_OF_KIND = {"loras": "lora", "embeddings": "embedding", "checkpoints": "checkpoint", "diffusion_models": "unet"}


def _register_source_routes(routes, config_store, job_manager) -> None:
    here = SourceRoutes(config_store, job_manager)
    add_routes(
        routes,
        ("post", "/warp-studio/updater/sources/find", this_pc_only(here.find)),
        ("post", "/warp-studio/updater/sources/link", this_pc_only(here.link)),
    )


class SourceRoutes:
    def __init__(self, config_store, job_manager) -> None:
        self.config_store = config_store
        self.job_manager = job_manager

    async def find(self, request):
        # The same file on Civitai and Hugging Face, by its SHA256: the card's Source dialog.
        named = await asyncio.to_thread(self._source_file, await read_body(request))
        if isinstance(named, web.Response):
            return named
        path, _item = named
        try:
            with while_waited_for(request) as unwanted:
                return web.json_response(await asyncio.to_thread(self._matches, path, unwanted))
        except HashingCancelled:
            return refused(409, "Stopped")  # nobody reads it
        except OSError as exc:
            return refused(500, short_error(f"{path.name} could not be read: {exc}"))
        except CivitaiRequestError as exc:
            return refused(502, str(exc))

    async def link(self, request):
        # Write the chosen listing into the file's info file, once it is checked to hold the file.
        payload = await read_body(request)
        named = await asyncio.to_thread(self._source_file, payload)
        if isinstance(named, web.Response):
            return named
        path, item = named
        url = payload.get("url")
        target = source_links.parse_source_url(url if isinstance(url, str) else "")
        if target is None:
            return refused(400, "Paste a link to a Civitai model or version, or a Hugging Face repo or file.")
        # No check or rename may rewrite or move the file while its info file is written.
        hold = self.job_manager.hold(SOURCE_HOLD)
        if hold is None:
            return refused(409, JOB_RUNNING_ERROR)
        with hold:
            try:
                fresh = await in_held_thread(hold, lambda: self._write_link(path, item, target, url.strip()))
            except source_links.LinkRefused as exc:
                return refused(400, str(exc))
            except OSError as exc:
                return refused(500, short_error(f"The source could not be saved: {exc}"))
            except CivitaiRequestError as exc:
                return refused(502, str(exc))
        return web.json_response({"item": fresh})

    def _source_file(self, payload: dict) -> tuple[Path, dict] | web.Response:
        """The weights a sources request names with their check row, or why there are none.

        A card of Updates or Issues names a file its job listed (jobId, path); a
        Gallery card names it as the library does (name, kind), found only inside
        ComfyUI's folders for that kind, as Delete finds it.
        """
        name = payload.get("name")
        if isinstance(name, str) and name.strip():
            return self._library_file(name.strip(), payload.get("kind") or "loras")
        job_id, wanted = payload.get("jobId"), payload.get("path")
        if not isinstance(job_id, str) or not job_id.strip() or not isinstance(wanted, str) or not wanted.strip():
            return refused(400, "A listed file (jobId and path) or a library file (name and kind) is required")
        return self._listed_file(job_id.strip(), wanted)

    def _library_file(self, name: str, kind: str) -> tuple[Path, dict] | web.Response:
        if kind not in MODEL_FOLDER_KEYS:
            return refused(400, UNKNOWN_KIND_ERROR)
        path = resolve_name(folder_roots(kind), name)
        if path is None:
            return refused(404, "No such model file in ComfyUI's folders.")
        rows = cached_check_items(read_data_file(self.config_store.data_dir / LAST_CHECK_FILENAME))
        item = next((row for row in rows if same_path(str(row.get("modelPath") or ""), str(path))), None)
        return path, item or {"modelType": _TYPE_OF_KIND.get(kind, kind)}

    def _listed_file(self, job_id: str, wanted: str) -> tuple[Path, dict] | web.Response:
        job = self.job_manager.get(job_id)
        if job is None:
            return refused(404, JOB_NOT_FOUND_ERROR)
        entry = job_entry(job, wanted)
        if entry is None:
            return refused(400, NOT_IN_RESULTS_ERROR)
        listed, item = entry
        path = Path(item.get("filePath") or listed)
        if item.get("archived") or item.get("metadataOnly") or item.get("deleted") or not path.is_file():
            return refused(400, "Only a model file on this drive can get a source.")
        return path, item

    def _matches(self, path: Path, unwanted: Callable[[], bool]) -> dict:
        """The listings on Civitai and Hugging Face that hold this file."""
        info = read_json(info_sidecar_path(path))
        sha = _file_sha(path, self.config_store.data_dir, unwanted)
        config = self.config_store.get()
        client = client_from_settings(config, should_stop=unwanted)
        http = _sources_http(config, unwanted)
        terms = source_links.search_terms(path.name, info)
        on_civitai = source_links.civitai_matches(client, sha, terms)
        descriptions = []
        for model_id in dict.fromkeys(match["modelId"] for match in on_civitai):
            try:
                model = client.get_model(model_id)
            except CivitaiRequestError:
                continue  # only its links to Hugging Face are missed
            if isinstance(model, dict) and isinstance(model.get("description"), str):
                descriptions.append(model["description"])
        repos = source_links.hf_repo_guesses(http, terms, descriptions, config.get("fallbackHuggingFace") or [])
        on_hf = source_links.hf_matches(http, sha, repos)
        matches = source_links.as_payload(source_links.mark_current(on_civitai + on_hf, info))
        return {"sha256": sha, "matches": matches, "searched": {"names": terms, "repos": repos}}

    def _write_link(self, path: Path, item: dict, target, url: str) -> dict:
        """Write the listing into the file's info file; returns the file's check row as it is now."""
        sha = _file_sha(path, self.config_store.data_dir)
        config = self.config_store.get()
        client = client_from_settings(config)
        source_links.write_link(
            client=client, http=_sources_http(config), target=target, sha=sha, url=url,
            info_path=info_sidecar_path(path), preview_path=preview_sidecar_path(path), file_name=path.name,
        )
        fresh = UpdaterService(self.config_store).check_one(client, path, str(item.get("modelType") or ""))
        # A link is no download: the row keeps its check's stamp, or Updates says Downloaded.
        if item.get("lastCheckedAt"):
            fresh["lastCheckedAt"] = item["lastCheckedAt"]
        update_check_records(self.job_manager, self.config_store.data_dir, remove=[], add=[fresh])
        return fresh


def _sources_http(config: dict, should_stop=None) -> FallbackHttp:
    return FallbackHttp(timeout_seconds=int(config.get("requestTimeoutSeconds", 30)), should_stop=should_stop)


def _file_sha(path: Path, data_dir: Path, should_stop: Optional[Callable[[], bool]] = None) -> str:
    """The file's real SHA256, not its info file's: what a link is checked against.

    Kept with the checks' hashes: the Source dialog finds, then links, without hashing twice.
    """
    hashes = HashCache(data_dir)
    sha = hashes.sha256(path, lambda: sha256_file(path, should_stop=should_stop))
    hashes.save()
    return sha
